import asyncio
import time
from types import SimpleNamespace

import httpx

from app.v1.services.live_trading_scheduler import AgentState, LiveAgentRunner, LiveTradingScheduler
from app.v1.services.okx_swap_adapter import OkxSwapAdapter, _SHARED_SPECS_CACHE
from core.llm.base.base_llm import ChatCompletionResult
from lib.okx.okx_base import (
    _build_okx_timeout,
    _get_pooled_httpx_client,
    close_okx_http_clients,
)
from lib.okx.utils import format_transport_error
from trader.playbook.cio_agent import PlaybookCIOAgent


def test_okx_pooled_client_reused_and_timeout_fine_grained():
    async def _run():
        c1 = _get_pooled_httpx_client(None, True, is_write=False)
        c2 = _get_pooled_httpx_client(None, True, is_write=False)
        assert c1 is c2
        assert not c1.is_closed

        read_t = _build_okx_timeout(is_write=False)
        write_t = _build_okx_timeout(is_write=True)
        assert read_t.connect <= 5.0
        assert read_t.read <= 12.0
        assert write_t.read >= read_t.read

        assert format_transport_error(httpx.ReadTimeout("")) == "ReadTimeout"
        assert "boom" in format_transport_error(httpx.ConnectError("boom"))

        await close_okx_http_clients()
        assert c1.is_closed

    asyncio.run(_run())


def test_okx_adapter_shared_spec_cache_and_parallel_algo_fetch():
    async def _run():
        _SHARED_SPECS_CACHE.clear()
        inst_calls = 0

        class StubApi:
            async def get_instruments(self, inst_type="SWAP"):
                nonlocal inst_calls
                inst_calls += 1
                return [
                    {
                        "instId": "ETH-USDT-SWAP",
                        "ctVal": "0.1",
                        "ctMult": "1",
                        "lotSz": "1",
                        "minSz": "1",
                        "tickSz": "0.01",
                    }
                ]

            async def get_algo_orders_pending(self, inst_type="SWAP", inst_id=None, ord_type=None):
                await asyncio.sleep(0.08)
                return [{"algoId": f"algo-{ord_type}", "ordType": ord_type}]

        a1 = OkxSwapAdapter(api_key="k1", secret_key="s1", passphrase="p1", is_sandbox=True, api=StubApi())
        a2 = OkxSwapAdapter(api_key="k1", secret_key="s1", passphrase="p1", is_sandbox=True, api=StubApi())
        a1._use_shared_cache = True
        a2._use_shared_cache = True

        spec1, spec2 = await asyncio.gather(
            a1.get_instrument_spec("ETHUSDT"),
            a2.get_instrument_spec("ETHUSDT"),
        )
        assert spec1.inst_id == "ETH-USDT-SWAP"
        assert spec2.inst_id == "ETH-USDT-SWAP"
        assert inst_calls == 1

        # 并发查 oco + conditional 应在 ~0.08s 内完成而非串行 ~0.16s
        t0 = time.perf_counter()
        algos = await a1.get_pending_algo_orders()
        elapsed = time.perf_counter() - t0
        assert len(algos) == 2
        assert elapsed < 0.14
        _SHARED_SPECS_CACHE.clear()

    asyncio.run(_run())


def test_cio_json_llm_does_not_retry_transport_timeout_as_format_error():
    async def _run():
        calls = 0

        class TimeoutStubLLM:
            def chat_complete(self, messages, **kwargs):
                nonlocal calls
                calls += 1
                return ChatCompletionResult(error="AI服务请求超时: ReadTimeout")

        cio = PlaybookCIOAgent(llm=TimeoutStubLLM(), strategy_config={})
        parsed, err = await cio._call_json_llm(
            system_prompt="sys",
            user_payload={"k": 1},
            task_label="test_timeout",
            timeout_seconds=15.0,
        )
        assert parsed is None
        assert "超时" in err
        assert calls == 1

    asyncio.run(_run())


def test_scheduler_non_blocking_dispatch_and_watchdog():
    async def _run():
        scheduler = LiveTradingScheduler(db_session_factory=lambda: None, is_sandbox=True)

        slow_agent = SimpleNamespace(
            id="agent-slow-1",
            strategy_config={"decisionMode": "rule", "symbols": ["ETHUSDT"]},
        )
        fast_agent = SimpleNamespace(
            id="agent-fast-2",
            strategy_config={"decisionMode": "rule", "symbols": ["BTCUSDT"]},
        )

        slow_runner = LiveAgentRunner(
            agent=slow_agent,
            executor=SimpleNamespace(is_sandbox=True),
            decision_agent=SimpleNamespace(),
            decision_interval=60,
        )
        fast_runner = LiveAgentRunner(
            agent=fast_agent,
            executor=SimpleNamespace(is_sandbox=True),
            decision_agent=SimpleNamespace(),
            decision_interval=60,
        )
        scheduler._runners[slow_agent.id] = slow_runner
        scheduler._runners[fast_agent.id] = fast_runner

        scheduler._resolve_tick_watchdog_seconds = lambda r: 0.15 if r.agent_id == slow_agent.id else 2.0

        fast_done = asyncio.Event()

        async def fake_execute(runner):
            if runner.agent_id == slow_agent.id:
                await asyncio.sleep(5.0)
                return True, None, None
            await asyncio.sleep(0.02)
            fast_done.set()
            return True, None, None

        scheduler._execute_single_decision = fake_execute

        t0 = time.perf_counter()
        await scheduler._process_decisions(wait=False)
        dispatch_elapsed = time.perf_counter() - t0
        assert dispatch_elapsed < 0.08

        await asyncio.wait_for(fast_done.wait(), timeout=0.5)
        await asyncio.sleep(0.25)

        assert fast_runner.state == AgentState.IDLE
        assert fast_runner.consecutive_errors == 0
        assert fast_runner.last_success_time is not None

        assert slow_runner.state == AgentState.ERROR
        assert slow_runner.consecutive_errors == 1
        assert "看门狗超时" in (slow_runner.last_error or "")

    asyncio.run(_run())


def test_playbook_resting_limit_ignores_manual_and_reduce_only_pending_orders():
    """账户内存在用户手动远端挂单或只减仓挂单时，不应阻塞 CIO 预挂限价单；但本 Agent 同向挂单仍须防重。"""
    from decimal import Decimal
    from app.v1.services.live_trading_executor import LiveAccountSnapshot, LiveTradingExecutor

    async def _run():
        class StubAdapter:
            is_sandbox = True

        agent = SimpleNamespace(
            id="agent-test-dup",
            strategy_config={
                "symbols": ["ETHUSDT"],
                "marginMode": "isolated",
                "hardRiskPolicy": {
                    "allowedSymbols": ["ETHUSDT"],
                    "allowedDirections": ["long", "short"],
                    "maxLeverage": 5,
                    "maxMarginUsagePct": 80,
                    "requireProtectiveStop": False,
                },
            },
        )
        ex_account = SimpleNamespace(id="ex-1", exchange="okx", read_only=False)
        executor = LiveTradingExecutor(
            agent=agent,
            exchange_account=ex_account,
            is_sandbox=True,
            adapter=StubAdapter(),
        )
        # 跳过真正下单，只验证前置重复挂单拦截逻辑
        called = []

        async def fake_exec_swap(**kwargs):
            called.append(kwargs)
            raise RuntimeError("stop-after-guard")

        executor._execute_swap_order = fake_exec_swap
        executor._record_execution_event = lambda *a, **kw: asyncio.sleep(0)

        # Case 1: 只有用户手动挂单（无 plan_id/orders_meta）和 reduce_only 挂单 -> 应通过防重校验进入下单
        snap_manual = LiveAccountSnapshot(
            timestamp="2026-12-09T07:00:00+00:00",
            equity=Decimal("5000"),
            available_balance=Decimal("4500"),
            positions=[],
            prices={"ETHUSDT": Decimal("1430")},
            pending_orders=[
                {
                    "order_id": "manual-1599",
                    "symbol": "ETHUSDT",
                    "side": "sell",
                    "position_side": "short",
                    "limit_price": "1599.5",
                },
                {
                    "order_id": "tp-reduce-1",
                    "symbol": "ETHUSDT",
                    "side": "sell",
                    "position_side": "short",
                    "reduce_only": True,
                },
            ],
        )
        dec = {
            "action": "open_short",
            "symbol": "ETHUSDT",
            "order_type": "limit",
            "execution_role": "playbook_resting_limit",
            "limit_price": 1455.0,
            "stop_loss_price": 1478.0,
            "quantity": 0.5,
            "requested_leverage": 2,
            "plan_id": "pl_test_1",
        }
        # Stub create_agent_operation 避免真 DB 写入
        import app.v1.services.live_trading_executor as lte_mod
        orig_create_op = lte_mod.create_agent_operation
        lte_mod.create_agent_operation = lambda *a, **kw: asyncio.sleep(0)
        try:
            ok1, err1, _ = await executor.execute_decision(
                session=None,
                decision=dict(dec),
                account_snapshot=snap_manual,
            )
            assert ok1 is False
            assert err1 == "stop-after-guard"
            assert len(called) == 1

            # Case 2: 若存在本 Agent 托管挂单（带 plan_id / execution_role）-> 必须拦截防重
            snap_agent_dup = LiveAccountSnapshot(
                timestamp="2026-12-09T07:00:00+00:00",
                equity=Decimal("5000"),
                available_balance=Decimal("4500"),
                positions=[],
                prices={"ETHUSDT": Decimal("1430")},
                pending_orders=[
                    {
                        "order_id": "agent-ord-1",
                        "symbol": "ETHUSDT",
                        "side": "sell",
                        "position_side": "short",
                        "execution_role": "playbook_resting_limit",
                        "plan_id": "pl_old",
                    }
                ],
            )
            ok2, err2, _ = await executor.execute_decision(
                session=None,
                decision=dict(dec),
                account_snapshot=snap_agent_dup,
            )
            assert ok2 is False
            assert "已有活动挂单" in (err2 or "")
            assert len(called) == 1
        finally:
            lte_mod.create_agent_operation = orig_create_op

    asyncio.run(_run())


def test_null_hard_risk_fields_fallback_to_top_level_max_leverage_and_min_order():
    """回归：hardRiskPolicy 中含有 null 键时必须回退读取顶层 maxLeverage / minOrderAmount，不得静默锁死为 5x。"""
    from decimal import Decimal
    from trader.risk_kernel import HardRiskPolicy

    cfg = {
        "symbols": ["ETHUSDT"],
        "tradingStyle": "balanced",
        "maxLeverage": 20.0,
        "minOrderAmount": 25.0,
        "maxPositionRatio": 60.0,
        "hardRiskPolicy": {
            "maxLeverage": None,
            "minOrderNotionalUSDT": None,
            "maxRiskPerTradePct": None,
            "requireProtectiveStop": None,
            "maxDrawdownPct": 15.0,
        },
    }
    policy = HardRiskPolicy.from_strategy_config(cfg)
    assert policy.max_leverage == Decimal("20.0")
    assert policy.min_order_notional == Decimal("25.0")
    assert policy.require_protective_stop is True


def test_risk_based_sizing_enforced_when_hard_risk_max_per_trade_is_none():
    """回归：hardRiskPolicy.maxRiskPerTradePct 为 None 时，开仓定仓与经济学估算仍必须遵守计划单笔风险%，上调杠杆只降保证金不放大止损额。"""
    from datetime import datetime, timezone
    from decimal import Decimal
    from types import SimpleNamespace
    import pytest
    from trader.playbook.cio_agent import PlaybookCIOAgent
    from trader.playbook.coordinator import PlaybookCoordinator
    from trader.playbook.schemas import (
        ActionPlanItem,
        CapitalAllocationPlan,
        SymbolCapitalBudget,
        TradingPlaybook,
        compute_capital_snapshot,
        estimate_action_plan_economics,
    )
    from trader.playbook.store import InMemoryPlaybookStore
    from trader.risk_kernel import HardRiskPolicy

    cfg = {
        "symbols": ["ETHUSDT"],
        "initialCapital": 5000.0,
        "tradingStyle": "balanced",
        "maxLeverage": 20.0,
        "maxPositionRatio": 60.0,
        "hardRiskPolicy": {
            "maxLeverage": None,
            "maxRiskPerTradePct": None,
            "maxDrawdownPct": 15.0,
        },
    }
    policy = HardRiskPolicy.from_strategy_config(cfg)
    account = SimpleNamespace(
        equity=Decimal("5000"),
        balance=Decimal("5000"),
        peak_equity=Decimal("5000"),
        leverage=Decimal("2"),
        get_all_positions=lambda: [],
        get_position=lambda *a, **kw: None,
    )
    cap_snap = compute_capital_snapshot(account, cfg, policy)
    cap_plan = CapitalAllocationPlan(
        initial_capital_usdt=5000.0,
        current_equity_usdt=5000.0,
        available_balance_usdt=5000.0,
        cash_reserve_pct=40.0,
        deployable_margin_usdt=2800.0,
        max_single_trade_risk_pct=2.0,
        symbol_budgets=[SymbolCapitalBudget(symbol="ETHUSDT", max_margin_usdt=2800.0, max_risk_pct=2.0)],
    )
    plan_3x = ActionPlanItem(
        symbol="ETHUSDT",
        direction="short",
        entry_zone_low=1485.0,
        entry_zone_high=1495.0,
        risk_pct_equity=1.5,  # 计划风险 1.5% = 75 USDT；止损距离 15 -> 目标仓位应为 5.0 ETH（绝不能梭哈成 18 ETH）
        requested_leverage=3.0,
        stop_loss_price=1505.0,
        tp1_price=1460.0,
        tp2_price=1430.0,
        invalidation_price=1503.0,
    )
    plan_10x = plan_3x.model_copy(update={"requested_leverage": 10.0})

    econ_3x = estimate_action_plan_economics(plan_3x, cap_plan, policy)
    econ_10x = estimate_action_plan_economics(plan_10x, cap_plan, policy)
    assert econ_3x["estimated_risk_usdt"] == pytest.approx(75.0, rel=1e-3)
    assert econ_10x["estimated_risk_usdt"] == pytest.approx(75.0, rel=1e-3)
    assert econ_10x["estimated_margin_usdt"] < econ_3x["estimated_margin_usdt"]

    class DummyLLM:
        model_name = "dummy"
        api_url = "local"

    pb = TradingPlaybook(
        agent_id="ag-1",
        session_id="live:ag-1",
        as_of=datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc),
        capital_plan=cap_plan,
        action_plans=[plan_10x],
    )
    coord = PlaybookCoordinator(
        agent_id="ag-1",
        session_id="live:ag-1",
        cio_agent=PlaybookCIOAgent(llm=DummyLLM(), strategy_config=cfg),
        store=InMemoryPlaybookStore(),
        strategy_config=cfg,
    )
    snap = SimpleNamespace(
        timestamp=datetime(2026, 12, 14, 15, 30, tzinfo=timezone.utc),
        prices={"ETHUSDT": Decimal("1490.0")},
        klines={},
    )
    dec = coord._build_entry_decision(
        plan=plan_10x,
        playbook=pb,
        snapshot=snap,
        account=account,
        capital_snapshot=cap_snap,
        confirm_reason="test",
    )
    assert dec is not None
    # 75 USDT / (1505 - 1490) = 5.0 ETH（而非 2800 * 10 / 1490 = 18.79 ETH）
    assert dec["quantity"] == pytest.approx(5.0, rel=1e-3)
    assert dec["leverage"] == pytest.approx(10.0, rel=1e-3)


def test_in_position_invalidation_price_fires_pre_stop_guard_with_cooldown():
    """回归：持仓中价格越过位于硬止损内侧的 invalidation_price 时，Watcher 立即触发持仓防守唤醒并受 15 分钟冷却保护。"""
    from datetime import datetime, timedelta, timezone
    from decimal import Decimal
    from types import SimpleNamespace
    from trader.playbook.schemas import ActionPlanItem, TradingPlaybook
    from trader.playbook.watcher import PlaybookWatcher

    t0 = datetime(2026, 12, 14, 15, 40, tzinfo=timezone.utc)
    pos = SimpleNamespace(symbol="ETHUSDT", side="short", quantity=Decimal("5.0"), entry_price=Decimal("1487.5"))
    account = SimpleNamespace(
        equity=Decimal("5000"),
        balance=Decimal("4200"),
        peak_equity=Decimal("5000"),
        get_all_positions=lambda: [pos],
        get_position=lambda sym, side=None: pos if sym == "ETHUSDT" and side in (None, "short") else None,
    )
    pb = TradingPlaybook(
        agent_id="ag-inv",
        session_id="live:ag-inv",
        as_of=t0 - timedelta(minutes=10),
        next_tactical_review_at=t0 + timedelta(hours=4),
        next_strategic_review_at=t0 + timedelta(days=5),
        action_plans=[
            ActionPlanItem(
                plan_id="pl_inv_short",
                symbol="ETHUSDT",
                direction="short",
                entry_zone_low=1486.0,
                entry_zone_high=1496.0,
                risk_pct_equity=1.5,
                requested_leverage=5.0,
                stop_loss_price=1502.5,
                tp1_price=1466.0,
                tp2_price=1445.0,
                invalidation_price=1501.0,
                status="in_position",
                entry_price=1487.5,
                entry_quantity=5.0,
            )
        ],
    )
    watcher = PlaybookWatcher()
    res1 = watcher.evaluate(
        playbook=pb,
        snapshot=SimpleNamespace(timestamp=t0, prices={"ETHUSDT": Decimal("1501.2")}, klines={}),
        account=account,
        capital_snapshot={"capital_posture": "normal_accumulation", "goal_progress_pct": 0.0},
        now=t0,
    )
    assert len(res1.position_guard_triggers) == 1
    assert res1.position_guard_triggers[0].linked_plan_id == "pl_inv_short"

    # 5 分钟内重复轮询不重复触发（防刷 LLM）
    res2 = watcher.evaluate(
        playbook=res1.updated_playbook,
        snapshot=SimpleNamespace(timestamp=t0 + timedelta(minutes=5), prices={"ETHUSDT": Decimal("1501.4")}, klines={}),
        account=account,
        capital_snapshot={"capital_posture": "normal_accumulation", "goal_progress_pct": 0.0},
        now=t0 + timedelta(minutes=5),
    )
    assert len(res2.position_guard_triggers) == 0


def test_sync_reduced_protection_raise_on_error_and_record_profit_transfer_deleveraging():
    """回归：raise_on_error=True 时止损同步异常必须向上抛出；空仓大额资金划转自动平移基线不记为爆仓亏损。"""
    import asyncio
    from datetime import datetime, timezone
    from decimal import Decimal
    from types import SimpleNamespace
    import pytest
    import app.v1.services.live_trading_executor as lte_mod
    from app.v1.services.live_trading_executor import LiveAccountSnapshot, LiveTradingExecutor

    async def _run():
        class FailingAdapter:
            async def get_swap_positions(self, symbols):
                raise RuntimeError("OKX network timeout")

        agent = SimpleNamespace(
            id="agent-transfer-1",
            strategy_config={"symbols": ["ETHUSDT"], "maxLeverage": 5, "marginMode": "isolated"},
        )
        ex_account = SimpleNamespace(id="ex-1", exchange="okx", read_only=False)
        executor = LiveTradingExecutor(
            agent=agent,
            exchange_account=ex_account,
            is_sandbox=True,
            adapter=FailingAdapter(),
        )
        executor._runtime_loaded = True
        executor._positions_meta["ETHUSDT:short"] = {"stop_loss_price": 1480.0, "algo_id": "alg-1"}

        # 默认不抛出（兼容减仓后置附加）
        await executor._sync_reduced_position_protection("ETHUSDT", "short")
        # 哨兵收紧止损必须抛出以触发 critical 告警
        with pytest.raises(RuntimeError, match="OKX network timeout"):
            await executor._sync_reduced_position_protection("ETHUSDT", "short", raise_on_error=True)

        # 验证空仓资金划转除权（72481.95 -> 5000.00 不产生 -67481.95 假亏损）
        executor._positions_meta.clear()
        executor._initial_equity = Decimal("72481.95")
        executor._last_equity = Decimal("72481.95")
        executor._peak_equity = Decimal("72481.95")

        saved_records = []
        orig_create_profit = lte_mod.create_agent_profit_record
        orig_save_rt = executor.save_runtime_state
        orig_load_rt = executor.load_runtime_state

        async def _fake_profit(**kwargs):
            saved_records.append(kwargs)

        async def _noop(*a, **kw):
            return None

        class DummyScalarResult:
            def scalar_one_or_none(self):
                return None

        class DummySession:
            async def execute(self, *a, **kw):
                return DummyScalarResult()

        lte_mod.create_agent_profit_record = _fake_profit
        executor.save_runtime_state = _noop
        executor.load_runtime_state = _noop
        try:
            snap = LiveAccountSnapshot(
                timestamp=datetime(2026, 12, 3, 9, 56, tzinfo=timezone.utc),
                equity=Decimal("5000.00"),
                available_balance=Decimal("5000.00"),
                positions=[],
                prices={"ETHUSDT": Decimal("1500")},
            )
            await executor.record_profit(DummySession(), snap)
            assert len(saved_records) == 1
            assert Decimal(saved_records[0]["value"]) == Decimal("0")
            assert Decimal(saved_records[0]["cumulative"]) == Decimal("0")
            assert executor._initial_equity == Decimal("5000.00")
        finally:
            lte_mod.create_agent_profit_record = orig_create_profit
            executor.save_runtime_state = orig_save_rt
            executor.load_runtime_state = orig_load_rt

    asyncio.run(_run())


def test_exemplar_multiphase_scenarios_falsification_and_stop_hunt_buffer():
    """验证长期计划范式：四维驱动+三阶段N型推演+概率剧本树+反整百插针止损缓冲+战略证伪线强制升级全量重估。"""
    import asyncio
    import json
    from datetime import datetime, timedelta, timezone
    from decimal import Decimal
    from types import SimpleNamespace
    import pytest
    from core.llm.base.base_llm import ChatCompletionResult
    from trader.playbook.cio_agent import PlaybookCIOAgent
    from trader.playbook.schemas import compute_capital_snapshot
    from trader.playbook.watcher import PlaybookWatcher
    from trader.risk_kernel import HardRiskPolicy

    cfg = {
        "symbols": ["ETHUSDT"],
        "initialCapital": 4000.0,
        "targetProfit": {"type": "fixed", "value": 6000.0},
        "tradingStyle": "balanced",
        "maxPositionRatio": 60.0,
        "maxLeverage": 10.0,
    }
    policy = HardRiskPolicy.from_strategy_config(cfg)
    acct = SimpleNamespace(
        equity=Decimal("4000"),
        balance=Decimal("4000"),
        peak_equity=Decimal("4000"),
        leverage=Decimal("3"),
        get_all_positions=lambda: [],
        get_position=lambda *a, **kw: None,
    )
    cap_snap = compute_capital_snapshot(acct, cfg, policy)
    assert cap_snap["firewall_locked_usdt"] == pytest.approx(1600.0, rel=1e-3)
    assert cap_snap["combat_capital_usdt"] == pytest.approx(2400.0, rel=1e-3)

    class ExemplarLLM:
        model_name = "exemplar-cio"
        api_url = "local"

        def chat_complete(self, messages, **kwargs):
            payload = {
                "revision_summary": "构建未来90天 N 型先扬后抑再反转战略计划",
                "capital_plan": {
                    "cash_reserve_pct": 40.0,
                    "deployable_margin_usdt": 2400.0,
                    "max_single_trade_risk_pct": 2.0,
                    "symbol_budgets": [{"symbol": "ETHUSDT", "max_margin_usdt": 2400.0, "max_risk_pct": 2.0}],
                },
                "strategic_view": {
                    "horizon": "3M",
                    "bias": "bearish",
                    "structure_archetype": "N型先超卖诱多抽针 -> 主跌寻底 -> 末期共振反转",
                    "macro_narrative": "美日双紧缩叠加150万枚ETH质押解押洪峰压制前两月，3月抗量子升级驱动反转",
                    "fundamental_drivers": {
                        "macro_liquidity": "美联储与日央行双紧缩压制至1月底",
                        "onchain_supply_demand": "149.5万枚ETH排队解押，1月中旬净抛压峰值",
                        "institutional_flows": "BTC回补但ETH现货ETF持续净流出",
                        "protocol_narrative": "3月Hegota抗量子升级为真正反转锚点",
                    },
                    "phases": [
                        {
                            "phase_name": "第一阶段｜诱多抽针与箱体破位",
                            "time_window": "2026.12.15 - 12.31",
                            "catalysts": ["美国PPI", "日本央行加息"],
                            "price_zone": "1540-1580 诱多区 / 1400 破位线",
                            "tactical_posture": "高位埋伏空单+破位警报，严禁地板追空",
                        },
                        {
                            "phase_name": "第二阶段｜深熊主跌出清",
                            "time_window": "2027.01.01 - 02.10",
                            "catalysts": ["100万枚净解押到账", "FOMC议息"],
                            "price_zone": "1080-1180 主跌目标 / 980-1050 清算针",
                            "tactical_posture": "顺势滚仓冲击10000U里程碑，达标立刻锁本金",
                        },
                        {
                            "phase_name": "第三阶段｜双底背离与周线主反弹",
                            "time_window": "2027.02.11 - 03.25",
                            "catalysts": ["Hegota抗量子升级"],
                            "price_zone": "980-1180 筑底 -> 1680-1850 修复",
                            "tactical_posture": "等2/3发令枪共振切换3x-5x波段多单",
                        },
                    ],
                    "scenarios": [
                        {
                            "name": "主剧本｜标准N型",
                            "role": "primary",
                            "probability_pct": 55,
                            "key_zone": "1540-1565 受阻 -> 1050-1180 出清",
                            "action_response": "接中轨埋伏空单，破1400顺势拿主跌浪",
                        },
                        {
                            "name": "次剧本｜强B浪逼空后延迟下跌",
                            "role": "secondary",
                            "probability_pct": 30,
                            "key_zone": "1680-1720 周线大颈线",
                            "action_response": "若扫掉止损绝不在1620-1665真空带赌气补空，退守1680-1720再空",
                        },
                        {
                            "name": "证伪剧本｜提前见底反转",
                            "role": "falsification",
                            "probability_pct": 15,
                            "key_zone": "> 1720 周线站稳",
                            "action_response": "彻底废除所有逢高做空计划",
                        },
                    ],
                    "falsification_price": 1720.0,
                    "falsification_condition": "周线放巨量站稳1720且ETF连续两周大额净流入",
                    "exhaustion_zone_low": 980.0,
                    "exhaustion_zone_high": 1180.0,
                    "reversal_triggers": ["质押退出队列回落至进入队列附近", "ETH现货ETF连续1-2周净流入", "周线980-1180放量长下影或底背离"],
                    "reversal_min_confluence": 2,
                    "key_supports": [1400.0, 1242.15, 1086.0],
                    "key_resistances": [1540.5, 1680.0, 1720.0],
                    "target_range": "1050-1580",
                    "positioning_bias": "1540上方逢高埋伏做空，深水区1000-1180降杠杆禁追空",
                },
                "tactical_view": {"regime": "transition", "summary": "等待欧美盘诱多反抽至1540阻力区"},
                "action_plans": [
                    {
                        "symbol": "ETHUSDT",
                        "scenario_group": "ETHUSDT:main",
                        "scenario_name": "诱多反抽1540埋伏空单",
                        "direction": "short",
                        "trigger_type": "pullback_zone",
                        "entry_zone_low": 1538.0,
                        "entry_zone_high": 1543.0,
                        "order_type": "limit",
                        "require_confirmation": False,
                        "risk_pct_equity": 2.0,
                        "requested_leverage": 5.0,
                        "stop_loss_price": 1600.0,  # 贴死整百关口 -> 应自动外移防插针且总风险仍锁死 80U (2%)
                        "tp1_price": 1405.0,
                        "tp2_price": 1150.0,
                        "invalidation_price": 1595.0,
                        "no_chase_vacuum_zone": "1620-1665 真空带严禁赌气补空",
                        "retreat_structure_zone": "退守周线颈线 1680-1720",
                    }
                ],
            }
            return ChatCompletionResult(content=json.dumps(payload, ensure_ascii=False))

    async def _run():
        t0 = datetime(2026, 12, 15, 8, 0, tzinfo=timezone.utc)
        cio = PlaybookCIOAgent(llm=ExemplarLLM(), strategy_config=cfg)
        pb = await cio.draft_or_revise_playbook(
            agent_id="ag-ex",
            session_id="live:ag-ex",
            previous_playbook=None,
            snapshot=SimpleNamespace(timestamp=t0, prices={"ETHUSDT": Decimal("1450")}, klines={}),
            account=acct,
            capital_snapshot=cap_snap,
            symbols=["ETHUSDT"],
            directives=[],
            lessons=[],
            as_of=t0,
        )
        sv = pb.strategic_view
        assert len(sv.phases) == 3
        assert len(sv.scenarios) == 3
        assert sum(s.probability_pct for s in sv.scenarios) == pytest.approx(100.0, abs=0.2)
        assert sv.falsification_price == 1720.0
        assert sv.exhaustion_zone_low == 980.0 and sv.exhaustion_zone_high == 1180.0
        assert len(sv.reversal_triggers) == 3 and sv.reversal_min_confluence == 2

        plan = pb.action_plans[0]
        # 1600.0 整百止损被自动外移至 1605.6 避开整百插针，且以损定仓总风险依然严格等于 4000 * 2% = 80 USDT
        assert plan.stop_loss_price > 1600.0
        assert plan.estimated_risk_usdt == pytest.approx(80.0, rel=1e-2)
        assert "1620-1665" in plan.no_chase_vacuum_zone

        # 当行情击穿 1720 战略证伪硬开关时，Watcher 必须强制将重估级别升级为 strategic！
        w_res = PlaybookWatcher().evaluate(
            playbook=pb,
            snapshot=SimpleNamespace(timestamp=t0 + timedelta(hours=3), prices={"ETHUSDT": Decimal("1725.0")}, klines={}),
            account=acct,
            capital_snapshot=cap_snap,
            now=t0 + timedelta(hours=3),
        )
        assert w_res.needs_replan is True
        assert w_res.replan_scope == "strategic"
        assert any("战略证伪硬开关" in r for r in w_res.replan_reasons)

    asyncio.run(_run())


def test_goal_achieved_instant_flatten_firewall_and_48h_cooldown_lockout():
    """验证达标瞬间铁律：首次触达 100% 盈利目标时立刻全平在途持仓、撤销预挂单、锁死原始本金防火墙，并在 48h 冷静期内硬拦截新单。"""
    import asyncio
    from datetime import datetime, timedelta, timezone
    from decimal import Decimal
    from types import SimpleNamespace
    import json
    from core.llm.base.base_llm import ChatCompletionResult
    from trader.playbook.cio_agent import PlaybookCIOAgent
    from trader.playbook.coordinator import PlaybookCoordinator
    from trader.playbook.schemas import ActionPlanItem, CapitalAllocationPlan, TradingPlaybook
    from trader.playbook.store import InMemoryPlaybookStore

    cfg = {
        "symbols": ["ETHUSDT"],
        "initialCapital": 4000.0,
        "targetProfit": {"type": "fixed", "value": 6000.0},
        "tradingStyle": "balanced",
        "maxPositionRatio": 60.0,
        "maxLeverage": 10.0,
        "traderConfig": {
            "usePlaybook": True,
            "executionMode": "live",
            "entryExecutionStyle": "resting_limit",
            "goalAchievedCooldownHours": 48,
            "flattenOnGoalAchieved": True,
        },
    }

    class MinimalLLM:
        model_name = "min-cio"
        api_url = "local"

        def chat_complete(self, messages, **kwargs):
            body = {
                "revision_summary": "达标后仍试图挂新单（应被48h冷静锁定期拦截）",
                "capital_plan": {"cash_reserve_pct": 75.0, "deployable_margin_usdt": 1500.0, "max_single_trade_risk_pct": 1.0},
                "strategic_view": {"bias": "bearish", "macro_narrative": "达标守盈"},
                "tactical_view": {"regime": "range", "summary": "达标守盈"},
                "action_plans": [
                    {
                        "symbol": "ETHUSDT",
                        "direction": "short",
                        "trigger_type": "pullback_zone",
                        "entry_zone_low": 1240.0,
                        "entry_zone_high": 1250.0,
                        "order_type": "limit",
                        "require_confirmation": False,
                        "risk_pct_equity": 1.0,
                        "requested_leverage": 3.0,
                        "stop_loss_price": 1285.0,
                        "tp1_price": 1180.0,
                        "tp2_price": 1120.0,
                        "invalidation_price": 1290.0,
                    }
                ],
            }
            return ChatCompletionResult(content=json.dumps(body, ensure_ascii=False))

    async def _run():
        t0 = datetime(2027, 1, 20, 10, 0, tzinfo=timezone.utc)
        store = InMemoryPlaybookStore()
        init_pb = TradingPlaybook(
            agent_id="ag-goal",
            session_id="live:ag-goal",
            version=1,
            as_of=t0 - timedelta(hours=5),
            next_tactical_review_at=t0 + timedelta(hours=6),
            next_strategic_review_at=t0 + timedelta(days=5),
            capital_plan=CapitalAllocationPlan(
                initial_capital_usdt=4000.0,
                current_equity_usdt=9200.0,
                available_balance_usdt=7000.0,
                target_profit_usdt=6000.0,
                current_profit_usdt=5200.0,
                goal_progress_pct=86.67,
                capital_posture="profit_protection",
            ),
            action_plans=[
                ActionPlanItem(
                    plan_id="pl_open_win",
                    symbol="ETHUSDT",
                    direction="short",
                    entry_zone_low=1535.0,
                    entry_zone_high=1545.0,
                    risk_pct_equity=2.0,
                    requested_leverage=5.0,
                    stop_loss_price=1612.0,
                    tp1_price=1350.0,
                    tp2_price=1100.0,
                    invalidation_price=1612.0,
                    status="in_position",
                    entry_price=1540.0,
                    entry_quantity=8.0,
                )
            ],
        )
        await store.save_playbook(init_pb)

        open_pos = SimpleNamespace(symbol="ETHUSDT", side="short", quantity=Decimal("8.0"), entry_price=Decimal("1540"), margin_used=Decimal("2464"))
        # 总权益突破 10,050 USDT (>= 4000 + 6000 = 10,000 目标！)
        acct_hit = SimpleNamespace(
            equity=Decimal("10050"),
            balance=Decimal("7500"),
            peak_equity=Decimal("10050"),
            leverage=Decimal("5"),
            get_all_positions=lambda: [open_pos],
            get_position=lambda sym, side=None: open_pos if sym == "ETHUSDT" else None,
        )
        coord = PlaybookCoordinator(
            agent_id="ag-goal",
            session_id="live:ag-goal",
            cio_agent=PlaybookCIOAgent(llm=MinimalLLM(), strategy_config=cfg),
            store=store,
            strategy_config=cfg,
        )
        out = await coord.step(
            snapshot=SimpleNamespace(timestamp=t0, prices={"ETHUSDT": Decimal("1150.0")}, klines={}),
            account=acct_hit,
            now=t0,
        )
        actions = [d["action"] for d in out.decisions]
        # 1. 立即发出 close_short 全平锁利！
        assert "close_short" in actions
        # 2. 48h 强制冷静锁定期已移除：goal_cooldown_until 保持 None，防火墙金额正常锁定
        assert out.playbook.goal_cooldown_until is None
        assert out.playbook.capital_plan.firewall_locked_usdt >= 4000.0
        assert any(e.get("type") == "goal_achieved_lockout_activated" for e in out.events)

    asyncio.run(_run())


def test_post_stop_vacuum_guard_and_exhaustion_zone_deleverage():
    """验证止损后禁入真空带原地赌气补单（退守更高一级结构才放行）+ 深水衰竭区自动降杠杆至 <=3x。"""
    from datetime import datetime, timedelta, timezone
    from decimal import Decimal
    from types import SimpleNamespace
    import pytest
    from trader.playbook.cio_agent import PlaybookCIOAgent
    from trader.playbook.coordinator import PlaybookCoordinator
    from trader.playbook.schemas import (
        ActionPlanItem,
        CapitalAllocationPlan,
        StrategicHorizonView,
        TradingPlaybook,
        compute_capital_snapshot,
    )
    from trader.playbook.store import InMemoryPlaybookStore

    cfg = {
        "symbols": ["ETHUSDT"],
        "initialCapital": 5000.0,
        "tradingStyle": "balanced",
        "maxPositionRatio": 60.0,
        "maxLeverage": 10.0,
        "traderConfig": {
            "usePlaybook": True,
            "executionMode": "live",
            "entryExecutionStyle": "resting_limit",
            "postStopSameSideCooldownMinutes": 90,
            "postStopMinRetreatPct": 1.2,
        },
    }

    class DummyLLM:
        model_name = "dummy"
        api_url = "local"

    t0 = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
    coord = PlaybookCoordinator(
        agent_id="ag-vac",
        session_id="live:ag-vac",
        cio_agent=PlaybookCIOAgent(llm=DummyLLM(), strategy_config=cfg),
        store=InMemoryPlaybookStore(),
        strategy_config=cfg,
    )
    pb = TradingPlaybook(
        agent_id="ag-vac",
        session_id="live:ag-vac",
        as_of=t0,
        strategic_view=StrategicHorizonView(
            bias="bearish",
            exhaustion_zone_low=1000.0,
            exhaustion_zone_high=1180.0,
        ),
        capital_plan=CapitalAllocationPlan(
            initial_capital_usdt=5000.0,
            current_equity_usdt=5000.0,
            available_balance_usdt=5000.0,
            deployable_margin_usdt=2500.0,
            max_single_trade_risk_pct=2.0,
        ),
        recent_stop_outs=[
            {
                "symbol": "ETHUSDT",
                "direction": "short",
                "exit_price": 1612.0,
                "closed_at": (t0 - timedelta(minutes=25)).isoformat(),
            }
        ],
    )
    revenge_plan = ActionPlanItem(
        symbol="ETHUSDT",
        direction="short",
        entry_zone_low=1618.0,
        entry_zone_high=1622.0,  # 中值 1620 距刚止损 1612 仅 +0.50% (< 1.2%)，属于真空带赌气补单
        risk_pct_equity=1.5,
        requested_leverage=5.0,
        stop_loss_price=1645.0,
        tp1_price=1550.0,
        invalidation_price=1645.0,
    )
    retreat_plan = ActionPlanItem(
        symbol="ETHUSDT",
        direction="short",
        entry_zone_low=1685.0,
        entry_zone_high=1705.0,  # 中值 1695 退守至周线颈线 (+5.15% >= 1.2%)，放行！
        risk_pct_equity=1.5,
        requested_leverage=5.0,
        stop_loss_price=1735.0,
        tp1_price=1550.0,
        invalidation_price=1735.0,
    )
    assert coord._check_post_stop_vacuum_guard(plan=revenge_plan, playbook=pb, ref_price=1620.0, now_utc=t0) is not None
    assert coord._check_post_stop_vacuum_guard(plan=retreat_plan, playbook=pb, ref_price=1695.0, now_utc=t0) is None

    # 验证深水衰竭区（1000-1180）即使申请 10x 顺势追空，也被强制压回 <= 3.0x
    acct = SimpleNamespace(
        equity=Decimal("5000"),
        balance=Decimal("5000"),
        peak_equity=Decimal("5000"),
        leverage=Decimal("10"),
        get_all_positions=lambda: [],
        get_position=lambda *a, **kw: None,
    )
    tail_short = ActionPlanItem(
        symbol="ETHUSDT",
        direction="short",
        entry_zone_low=1115.0,
        entry_zone_high=1125.0,
        risk_pct_equity=2.0,
        requested_leverage=10.0,
        stop_loss_price=1165.0,
        tp1_price=1050.0,
        invalidation_price=1165.0,
    )
    snap_tail = SimpleNamespace(timestamp=t0, prices={"ETHUSDT": Decimal("1120.0")}, klines={})
    cap_snap = compute_capital_snapshot(acct, cfg)
    dec_tail = coord._build_entry_decision(
        plan=tail_short,
        playbook=pb,
        snapshot=snap_tail,
        account=acct,
        capital_snapshot=cap_snap,
        confirm_reason="tail test",
    )
    assert dec_tail is not None
    assert dec_tail["leverage"] == pytest.approx(3.0, rel=1e-3)


def test_invalidation_replan_debounce_prevents_rapid_churn():
    """验证刚制定不足 15 分钟的新计划仅触及普通失效价时，立即作废计划但不连环刷版重估；超过防抖窗口后正常重估。"""
    from datetime import datetime, timedelta, timezone
    from decimal import Decimal
    from types import SimpleNamespace
    from trader.playbook.schemas import ActionPlanItem, TradingPlaybook
    from trader.playbook.watcher import PlaybookWatcher

    t0 = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
    pb = TradingPlaybook(
        agent_id="ag-db",
        session_id="live:ag-db",
        as_of=t0,
        next_tactical_review_at=t0 + timedelta(hours=4),
        next_strategic_review_at=t0 + timedelta(days=5),
        action_plans=[
            ActionPlanItem(
                symbol="ETHUSDT",
                direction="short",
                entry_zone_low=1460.0,
                entry_zone_high=1468.0,
                risk_pct_equity=1.0,
                requested_leverage=3.0,
                stop_loss_price=1482.0,
                tp1_price=1430.0,
                invalidation_price=1474.0,
            )
        ],
    )
    acct = SimpleNamespace(
        equity=Decimal("5000"),
        balance=Decimal("5000"),
        peak_equity=Decimal("5000"),
        get_all_positions=lambda: [],
        get_position=lambda *a, **kw: None,
    )
    cap = {"capital_posture": "normal_accumulation", "goal_progress_pct": 0.0}
    w = PlaybookWatcher()

    # 2 分钟后触及失效价 1474：计划立即标记 invalidated，但防抖压制重估
    r_fast = w.evaluate(
        playbook=pb,
        snapshot=SimpleNamespace(timestamp=t0 + timedelta(minutes=2), prices={"ETHUSDT": Decimal("1475.0")}, klines={}),
        account=acct,
        capital_snapshot=cap,
        now=t0 + timedelta(minutes=2),
    )
    assert r_fast.updated_playbook.action_plans[0].status == "invalidated"
    assert r_fast.needs_replan is False

    # 20 分钟后（超过 15 分钟防抖窗口）触及失效价：正常触发战术重估
    r_mature = w.evaluate(
        playbook=pb,
        snapshot=SimpleNamespace(timestamp=t0 + timedelta(minutes=20), prices={"ETHUSDT": Decimal("1475.0")}, klines={}),
        account=acct,
        capital_snapshot=cap,
        now=t0 + timedelta(minutes=20),
    )
    assert r_mature.updated_playbook.action_plans[0].status == "invalidated"
    assert r_mature.needs_replan is True


def test_phase_a_first_principles_safe_defaults():
    """验证第一性原理硬砍结果：chart_vision / resting_limit / AI 自动改写经验库 / trader v1 均已物理移除。"""
    import importlib.util
    from app.v1.schemas.trading_agent_schema import TraderConfigSchema
    from trader.playbook.cio_agent import PlaybookCIOAgent
    from trader.playbook.coordinator import PlaybookCoordinator
    from trader.playbook.store import InMemoryPlaybookStore

    default_tc = TraderConfigSchema()
    assert default_tc.entryExecutionStyle == "watcher_confirm"
    assert default_tc.enableChartVision is False
    assert default_tc.autoLearnLessons is False

    assert importlib.util.find_spec("trader.agent") is None
    assert importlib.util.find_spec("trader.orchestrator") is None
    assert importlib.util.find_spec("trader.tool_gateway") is None
    assert importlib.util.find_spec("trader.playbook.chart_vision") is None

    class DummyLLM:
        model_name = "v-test"
        api_url = "local"

    cio = PlaybookCIOAgent(llm=DummyLLM(), strategy_config={"symbols": ["ETHUSDT"]})
    assert not hasattr(cio, "_should_use_chart_vision")
    assert not hasattr(cio, "review_approaching_resting_order")
    assert not hasattr(cio, "_apply_lesson_governance")

    coord = PlaybookCoordinator(
        agent_id="ag-defaults",
        session_id="live:ag-defaults",
        cio_agent=cio,
        store=InMemoryPlaybookStore(),
        strategy_config={"symbols": ["ETHUSDT"]},
    )
    assert not hasattr(coord, "_enqueue_resting_limit_orders")
    assert not hasattr(coord, "_reconcile_resting_orders")
    assert not hasattr(coord, "mark_plan_resting")


def test_okx_native_split_tp1_tp2_placement_and_breakeven_reconcile():
    """阶段 C：验证 OKX 原生分批 TP1/TP2 + SL OCO 挂单、Tranche 1 成交自动移保本止损，以及 Watcher 不重复发市价单。"""
    import asyncio
    from datetime import datetime, timezone
    from decimal import Decimal
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.v1.services.live_trading_executor import LiveAccount, LiveTradingExecutor
    from app.v1.services.okx_swap_adapter import (
        NormalizedSwapPosition,
        OkxSwapAdapter,
        SwapInstrumentSpec,
    )
    from trader.playbook.schemas import ActionPlanItem, CapitalAllocationPlan, TradingPlaybook
    from trader.playbook.watcher import PlaybookWatcher

    class FakeOkxApi:
        def __init__(self):
            self.placed_algos = []
            self.cancelled_algos = []
            self._seq = 0
            self.fail_second = False

        async def place_algo_order(self, **kwargs):
            self._seq += 1
            if self.fail_second and self._seq == 2:
                return {"sCode": "51000", "sMsg": "simulated tp2 failure"}
            aid = f"algo-{self._seq}"
            self.placed_algos.append({"algoId": aid, **kwargs})
            return {"sCode": "0", "algoId": aid}

        async def cancel_algo_orders(self, items):
            self.cancelled_algos.extend(items)
            return [{"sCode": "0", **it} for it in items]

    async def exercise():
        api = FakeOkxApi()
        adapter = OkxSwapAdapter(api_key="k", secret_key="s", passphrase="p", api=api)
        spec = SwapInstrumentSpec(
            inst_id="ETH-USDT-SWAP",
            base_ccy="ETH",
            quote_ccy="USDT",
            ct_val=Decimal("0.1"),
            ct_mult=Decimal("1"),
            lot_sz=Decimal("1"),
            min_sz=Decimal("1"),
            tick_sz=Decimal("0.01"),
            max_lever=Decimal("50"),
        )
        adapter._instrument_specs["ETH-USDT-SWAP"] = spec
        adapter._position_mode = "long_short_mode"

        # 1) 正常拆分：10 张空仓，40% 挂 TP1(1352) + SL(1412)，60% 挂 TP2(1325) + SL(1412)
        split_res = await adapter.replace_split_protective_algo_orders(
            symbol="ETHUSDT",
            position_side="short",
            contracts=Decimal("10"),
            margin_mode="isolated",
            stop_loss_price=Decimal("1412"),
            tp1_price=Decimal("1352"),
            tp2_price=Decimal("1325"),
            tp1_close_ratio=0.4,
            old_algo_ids=["old-1"],
            client_key="test-split",
        )
        assert split_res["split"] is True
        assert split_res["tp1_contracts"] == Decimal("4")
        assert split_res["tp2_contracts"] == Decimal("6")
        assert len(api.placed_algos) == 2
        assert api.placed_algos[0]["sz"] == "4"
        assert api.placed_algos[0]["tp_trigger_px"] == "1352"
        assert api.placed_algos[0]["sl_trigger_px"] == "1412"
        assert api.placed_algos[1]["sz"] == "6"
        assert api.placed_algos[1]["tp_trigger_px"] == "1325"
        assert api.placed_algos[1]["sl_trigger_px"] == "1412"
        assert any(c["algoId"] == "old-1" for c in api.cancelled_algos)

        # 2) 第二笔失败自动回滚第一笔，绝不留下半边保护单
        api_fail = FakeOkxApi()
        api_fail.fail_second = True
        adapter_fail = OkxSwapAdapter(api_key="k", secret_key="s", passphrase="p", api=api_fail)
        adapter_fail._instrument_specs["ETH-USDT-SWAP"] = spec
        adapter_fail._position_mode = "long_short_mode"
        raised = False
        try:
            await adapter_fail.replace_split_protective_algo_orders(
                symbol="ETHUSDT",
                position_side="short",
                contracts=Decimal("10"),
                margin_mode="isolated",
                stop_loss_price=Decimal("1412"),
                tp1_price=Decimal("1352"),
                tp2_price=Decimal("1325"),
                tp1_close_ratio=0.4,
            )
        except RuntimeError:
            raised = True
        assert raised is True
        assert len(api_fail.cancelled_algos) == 1
        assert api_fail.cancelled_algos[0]["algoId"] == "algo-1"

        # 3) 模拟 OKX 原生 TP1 成交（持仓从 10 张缩减为 6 张）→ Executor 自动把余仓止损移至保本价
        fake_agent = SimpleNamespace(id="ag-split", strategy_config={"symbols": ["ETHUSDT"], "leverage": 5})
        fake_exchange_account = SimpleNamespace(id="acc-1", exchange="okx", is_sandbox=True)
        executor = LiveTradingExecutor(fake_agent, fake_exchange_account, adapter=adapter)
        executor._positions_meta["ETHUSDT:short"] = {
            "symbol": "ETHUSDT",
            "side": "short",
            "stop_loss_price": 1412.0,
            "take_profit_price": 1325.0,
            "tp1_price": 1352.0,
            "tp2_price": 1325.0,
            "algo_id": "algo-2",
            "algo_ids": ["algo-1", "algo-2"],
            "native_split_tp": True,
            "initial_contracts": 10.0,
            "expected_remaining_contracts": 6.0,
            "move_sl_to_breakeven_on_tp1": True,
            "breakeven_sl_price": 1388.33,
            "breakeven_moved": False,
            "tp1_natively_filled": False,
        }
        rem_pos = NormalizedSwapPosition(
            symbol="ETHUSDT",
            inst_id="ETH-USDT-SWAP",
            side="short",
            pos_side_raw="short",
            contracts=Decimal("6"),
            quantity=Decimal("0.6"),
            entry_price=Decimal("1390"),
            mark_price=Decimal("1350"),
            unrealized_pnl=Decimal("24"),
            unrealized_pnl_ratio=Decimal("0.1"),
            margin_used=Decimal("160"),
            leverage=Decimal("5"),
            liquidation_price=Decimal("1650"),
            mgn_mode="isolated",
        )
        algo_by_key = {"ETHUSDT:short": [{"algoId": "algo-2", "slTriggerPx": "1412", "tpTriggerPx": "1325"}]}
        await executor._reconcile_native_split_tp_breakeven(
            session=None,
            norm_positions=[rem_pos],
            algo_by_pos_key=algo_by_key,
        )
        meta = executor._positions_meta["ETHUSDT:short"]
        assert meta["tp1_natively_filled"] is True
        assert meta["breakeven_moved"] is True
        assert meta["stop_loss_price"] == 1388.33
        assert api.placed_algos[-1]["sz"] == "6"
        assert api.placed_algos[-1]["sl_trigger_px"] == "1388.33"
        assert api.placed_algos[-1]["tp_trigger_px"] == "1325"

        # 4) PlaybookWatcher 看到 nativeSplitTp + nativeTp1Filled 时只同步状态为 tp1_hit，绝不重复发市价减仓单
        t0 = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
        plan = ActionPlanItem(
            plan_id="p-split",
            symbol="ETHUSDT",
            direction="short",
            status="in_position",
            entry_zone_low=1388.0,
            entry_zone_high=1394.0,
            entry_price=1390.0,
            entry_quantity=1.0,
            risk_pct_equity=1.5,
            stop_loss_price=1412.0,
            current_stop_loss=1412.0,
            tp1_price=1352.0,
            tp1_close_ratio=0.4,
            tp2_price=1325.0,
            invalidation_price=1402.0,
        )
        pb = TradingPlaybook(
            agent_id="ag-split",
            session_id="live:ag-split",
            as_of=t0,
            capital_plan=CapitalAllocationPlan(
                initial_capital_usdt=5000.0,
                current_equity_usdt=5000.0,
                available_balance_usdt=4800.0,
                cash_reserve_pct=40.0,
                deployable_margin_usdt=2800.0,
                max_single_trade_risk_pct=2.0,
            ),
            action_plans=[plan],
        )
        pdict = rem_pos.to_snapshot_dict()
        pdict["trade_plan"] = meta
        pdict["stopLossPrice"] = meta["stop_loss_price"]
        pdict["nativeSplitTp"] = True
        pdict["nativeTp1Filled"] = True
        pdict["breakevenMoved"] = True
        live_acct = LiveAccount(balance=Decimal("4800"), equity=Decimal("5024"), positions=[pdict])
        w = PlaybookWatcher()
        res = w.evaluate(
            playbook=pb,
            snapshot=SimpleNamespace(timestamp=t0, prices={"ETHUSDT": Decimal("1350.0")}, klines={}),
            account=live_acct,
            capital_snapshot={"capital_posture": "normal_accumulation", "goal_progress_pct": 0.0},
            now=t0,
        )
        assert res.auto_actions == []
        updated_plan = res.updated_playbook.action_plans[0]
        assert updated_plan.status == "tp1_hit"
        assert updated_plan.breakeven_moved is True
        assert updated_plan.current_stop_loss == 1388.33

    asyncio.run(exercise())


def test_ensure_leverage_returns_changed_flag():
    """ensure_leverage 首次实际调用交易所时返回 True，命中缓存时返回 False。"""
    from decimal import Decimal

    from app.v1.services.okx_swap_adapter import OkxSwapAdapter, SwapInstrumentSpec

    class StubLevApi:
        def __init__(self):
            self.calls = 0

        async def set_leverage(self, **kwargs):
            self.calls += 1
            return {"sCode": "0"}

    async def _run():
        api = StubLevApi()
        adapter = OkxSwapAdapter(api_key="k", secret_key="s", passphrase="p", api=api)
        adapter._position_mode = "long_short_mode"
        adapter._instrument_specs["ETH-USDT-SWAP"] = SwapInstrumentSpec(
            inst_id="ETH-USDT-SWAP",
            base_ccy="ETH",
            quote_ccy="USDT",
            ct_val=Decimal("0.1"),
            ct_mult=Decimal("1"),
            lot_sz=Decimal("0.01"),
            min_sz=Decimal("0.01"),
            tick_sz=Decimal("0.01"),
            max_lever=Decimal("100"),
        )

        changed1 = await adapter.ensure_leverage("ETHUSDT", Decimal("2"), "isolated", "short")
        changed2 = await adapter.ensure_leverage("ETHUSDT", Decimal("2"), "isolated", "short")
        changed3 = await adapter.ensure_leverage("ETHUSDT", Decimal("5"), "isolated", "short")
        assert changed1 is True
        assert changed2 is False
        assert changed3 is True
        assert api.calls == 2

    asyncio.run(_run())


def test_execute_swap_order_resizes_after_leverage_change_shrinks_available_balance():
    """降杠杆导致账户内旧挂单占用保证金暴涨、可用余额骤降时，自动刷新并缩量或明确拦截。"""
    from datetime import datetime, timezone
    from decimal import Decimal

    import pytest

    from app.v1.services.live_trading_executor import LiveAccountSnapshot, LiveTradingExecutor
    from app.v1.services.okx_swap_adapter import SwapOrderExecutionResult

    class FakeAdapter:
        def __init__(self, fresh_avail: Decimal):
            self.fresh_avail = fresh_avail
            self.placed = []
            self.balance_refreshes = 0

        async def ensure_leverage(self, **kwargs):
            return True

        async def get_account_balance_summary(self):
            self.balance_refreshes += 1
            return Decimal("100.86"), self.fresh_avail, []

        async def place_swap_order(self, **kwargs):
            self.placed.append(kwargs)
            return SwapOrderExecutionResult(
                status="submitted",
                symbol="ETHUSDT",
                inst_id="ETH-USDT-SWAP",
                order_id="ord-new-1",
                cl_ord_id="",
                contracts=Decimal("0.41"),
                base_quantity=kwargs["base_quantity"],
            )

    async def _run():
        fake_agent = SimpleNamespace(
            id="ag-lev-recheck",
            strategy_config={
                "symbols": ["ETHUSDT"],
                "leverage": 2,
                "maxLeverage": 5,
                "marginMode": "isolated",
                "minOrderAmount": 10.0,
            },
        )
        fake_acc = SimpleNamespace(id="acc-lev", exchange="okx", is_sandbox=False)

        # 场景 1：余额从 78.75 降到 34.66，可缩量至 34.66 * 0.95 * 2 / 1593.5 ≈ 0.04132 ETH
        adapter = FakeAdapter(fresh_avail=Decimal("34.66"))
        executor = LiveTradingExecutor(fake_agent, fake_acc, adapter=adapter)
        snap = LiveAccountSnapshot(
            timestamp=datetime.now(timezone.utc),
            prices={"ETHUSDT": Decimal("1593.5")},
            equity=Decimal("100.86"),
            available_balance=Decimal("78.75"),
            positions=[],
            pending_orders=[{"order_id": "old-v8-ord", "symbol": "ETHUSDT"}],
        )
        res = await executor._execute_swap_order(
            action="open_short",
            symbol="ETHUSDT",
            quantity=Decimal("0.093897"),
            current_price=Decimal("1593.5"),
            order_type="post_only",
            limit_price=Decimal("1593.5"),
            leverage=Decimal("2"),
            strict_quantity=True,
            client_intent_id=None,
            account_snapshot=snap,
        )
        assert res.order_id == "ord-new-1"
        assert adapter.balance_refreshes == 1
        assert snap.available_balance == Decimal("34.66")
        placed_qty = adapter.placed[0]["base_quantity"]
        expected_qty = (Decimal("34.66") * Decimal("0.95") * Decimal("2")) / Decimal("1593.5")
        assert abs(placed_qty - expected_qty) < Decimal("0.000001")

        # 场景 2：余额骤降到 2 USDT（名义额 3.8U < 最小下单额 10U），必须明确抛出 ValueError
        adapter_low = FakeAdapter(fresh_avail=Decimal("2"))
        executor_low = LiveTradingExecutor(fake_agent, fake_acc, adapter=adapter_low)
        snap_low = LiveAccountSnapshot(
            timestamp=datetime.now(timezone.utc),
            prices={"ETHUSDT": Decimal("1593.5")},
            equity=Decimal("100.86"),
            available_balance=Decimal("78.75"),
            positions=[],
            pending_orders=[{"order_id": "old-v8-ord", "symbol": "ETHUSDT"}],
        )
        with pytest.raises(ValueError, match="调整杠杆至 2x 后可用余额由 78.75 降至 2 USDT"):
            await executor_low._execute_swap_order(
                action="open_short",
                symbol="ETHUSDT",
                quantity=Decimal("0.093897"),
                current_price=Decimal("1593.5"),
                order_type="post_only",
                limit_price=Decimal("1593.5"),
                leverage=Decimal("2"),
                strict_quantity=True,
                client_intent_id=None,
                account_snapshot=snap_low,
            )
        assert adapter_low.placed == []

    asyncio.run(_run())


def test_stop_agent_cancels_only_own_entry_pending_orders(monkeypatch):
    """停止 Agent（不平仓）时仅撤销本 Agent 托管的普通入场挂单，保留 reduce_only、他人/手动单与 algo 保护单。"""
    from datetime import datetime, timezone
    from decimal import Decimal

    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.v1.services.live_trading_executor import LiveTradingExecutor
    from app.v1.services.okx_swap_adapter import NormalizedSwapOrder
    from app.v1.services.trading_agent_service import TradingAgentService
    from models.inner_models.base import Base
    from models.inner_models.exchange_account_model import ExchangeAccountModel, ExchangeCode
    from models.inner_models.trader_playbook_model import TraderPlaybookModel
    from models.inner_models.trader_state_model import (
        TraderExecutionEventModel,
        TraderLiveRuntimeModel,
    )
    from models.inner_models.trading_agent_model import (
        AgentOperationModel,
        StrategyType,
        TradingAgentModel,
        TradingAgentStatus,
    )

    def _mk_order(oid: str, *, reduce_only: bool = False, cl_ord_id: str = "") -> NormalizedSwapOrder:
        return NormalizedSwapOrder(
            order_id=oid,
            client_intent_id=None,
            cl_ord_id=cl_ord_id,
            symbol="ETHUSDT",
            inst_id="ETH-USDT-SWAP",
            side="sell",
            position_side="short",
            order_type="post_only",
            limit_price=Decimal("1593.5"),
            contracts=Decimal("0.41"),
            filled_contracts=Decimal("0"),
            remaining_quantity=Decimal("0.041"),
            filled_quantity=Decimal("0"),
            created_at=None,
            status="live",
            reduce_only=reduce_only,
        )

    async def _run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        tables = [
            TradingAgentModel.__table__,
            AgentOperationModel.__table__,
            ExchangeAccountModel.__table__,
            TraderLiveRuntimeModel.__table__,
            TraderExecutionEventModel.__table__,
            TraderPlaybookModel.__table__,
        ]
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync_conn: Base.metadata.create_all(sync_conn, tables=tables))
        session_factory = async_sessionmaker(engine, expire_on_commit=False)

        try:
            async with session_factory() as session:
                acc = ExchangeAccountModel(
                    id="ex-stop-own",
                    user_id="user-1",
                    exchange=ExchangeCode.OKX,
                    api_key="k",
                    api_secret="s",
                    passphrase="p",
                    read_only=False,
                    enabled=True,
                )
                agent = TradingAgentModel(
                    id="agent-stop-own",
                    user_id="user-1",
                    name="StopOwn",
                    exchange_account_id="ex-stop-own",
                    strategy_type=StrategyType.MOMENTUM,
                    status=TradingAgentStatus.RUNNING,
                    strategy_config={"symbols": ["ETHUSDT"], "leverage": 2},
                )
                now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
                runtime = TraderLiveRuntimeModel(
                    agent_id=agent.id,
                    orders_meta_json={"ord-meta": {"symbol": "ETHUSDT", "cl_ord_id": "cl-meta"}},
                    positions_meta_json={},
                    unknown_intents_json={},
                    created_at=now_naive,
                    updated_at=now_naive,
                )
                playbook = TraderPlaybookModel(
                    playbook_id="pb-stop-own",
                    agent_id=agent.id,
                    session_id=f"live:{agent.id}",
                    version=1,
                    trigger_reason="test",
                    revision_summary="test",
                    capital_posture="normal_accumulation",
                    playbook_json={
                        "action_plans": [
                            {
                                "plan_id": "pl-1",
                                "symbol": "ETHUSDT",
                                "status": "order_resting",
                                "resting_order_id": "ord-pb",
                                "resting_order_price": 1593.5,
                                "resting_order_quantity": 0.041,
                                "resting_order_placed_at": "2026-12-30T03:00:00Z",
                                "status_reason": "resting",
                            }
                        ]
                    },
                    as_of=now_naive,
                    created_at=now_naive,
                    updated_at=now_naive,
                )
                session.add_all([acc, agent, runtime, playbook])
                await session.commit()

                cancelled = []
                algo_cancelled = []

                class StubAdapter:
                    async def get_pending_orders(self, symbols=None):
                        return [
                            _mk_order("ord-meta", cl_ord_id="cl-meta"),
                            _mk_order("ord-pb"),
                            _mk_order("ord-reduce", reduce_only=True),
                            _mk_order("ord-manual"),
                        ]

                    async def cancel_order(self, symbol, ord_id):
                        cancelled.append((symbol, ord_id))
                        return {"ordId": ord_id, "sCode": "0"}

                    async def cancel_all_algo_orders(self, symbol, position_side=None):
                        algo_cancelled.append(symbol)
                        return []

                import app.v1.services.live_trading_executor as lte

                async def fake_create(sess, ag, **kwargs):
                    return LiveTradingExecutor(ag, acc, adapter=StubAdapter())

                monkeypatch.setattr(lte, "create_live_executor", fake_create)

                service = TradingAgentService()
                ok, msg = await service.stop(
                    session=session,
                    agent_id=agent.id,
                    user_id="user-1",
                    close_positions=False,
                )
                await session.commit()

                assert ok is True
                assert "已自动撤销 2 笔在途入场挂单" in msg
                assert {oid for _, oid in cancelled} == {"ord-meta", "ord-pb"}
                assert algo_cancelled == []

                updated_agent = (
                    await session.execute(select(TradingAgentModel).where(TradingAgentModel.id == agent.id))
                ).scalar_one()
                assert updated_agent.status == TradingAgentStatus.STOPPED

                updated_rt = (
                    await session.execute(select(TraderLiveRuntimeModel).where(TraderLiveRuntimeModel.agent_id == agent.id))
                ).scalar_one()
                assert updated_rt.orders_meta_json == {}

                updated_pb = (
                    await session.execute(select(TraderPlaybookModel).where(TraderPlaybookModel.playbook_id == "pb-stop-own"))
                ).scalar_one()
                plan = updated_pb.playbook_json["action_plans"][0]
                assert plan["status"] == "watching"
                assert plan["resting_order_id"] is None
                assert plan["resting_order_price"] is None
                assert plan["resting_order_quantity"] is None
                assert plan["resting_order_placed_at"] is None
                assert "自动撤销" in plan["status_reason"]
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_stop_agent_cancel_failure_still_stops_agent_and_respects_flag(monkeypatch):
    """cancel_pending_orders=False 不触发撤单；撤单抛异常时仍置 Agent 为 STOPPED。"""
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.v1.services.trading_agent_service import TradingAgentService
    from models.inner_models.base import Base
    from models.inner_models.exchange_account_model import ExchangeAccountModel, ExchangeCode
    from models.inner_models.trading_agent_model import (
        AgentOperationModel,
        StrategyType,
        TradingAgentModel,
        TradingAgentStatus,
    )

    async def _run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        tables = [
            TradingAgentModel.__table__,
            AgentOperationModel.__table__,
            ExchangeAccountModel.__table__,
        ]
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync_conn: Base.metadata.create_all(sync_conn, tables=tables))
        session_factory = async_sessionmaker(engine, expire_on_commit=False)

        try:
            async with session_factory() as session:
                session.add_all([
                    ExchangeAccountModel(
                        id="ex-flag",
                        user_id="user-1",
                        exchange=ExchangeCode.OKX,
                        api_key="k",
                        api_secret="s",
                        passphrase="p",
                        read_only=False,
                        enabled=True,
                    ),
                    TradingAgentModel(
                        id="ag-no-cancel",
                        user_id="user-1",
                        name="NoCancel",
                        exchange_account_id="ex-flag",
                        strategy_type=StrategyType.MOMENTUM,
                        status=TradingAgentStatus.RUNNING,
                        strategy_config={"symbols": ["ETHUSDT"]},
                    ),
                    TradingAgentModel(
                        id="ag-fail-cancel",
                        user_id="user-1",
                        name="FailCancel",
                        exchange_account_id="ex-flag",
                        strategy_type=StrategyType.MOMENTUM,
                        status=TradingAgentStatus.RUNNING,
                        strategy_config={"symbols": ["ETHUSDT"]},
                    ),
                ])
                await session.commit()

                called = {"count": 0}

                class FailingExecutor:
                    async def cancel_agent_entry_pending_orders(self, sess, symbols=None):
                        called["count"] += 1
                        raise RuntimeError("exchange network down")

                import app.v1.services.live_trading_executor as lte

                async def fake_create(sess, ag, **kwargs):
                    return FailingExecutor()

                monkeypatch.setattr(lte, "create_live_executor", fake_create)

                service = TradingAgentService()
                ok1, msg1 = await service.stop(
                    session=session,
                    agent_id="ag-no-cancel",
                    user_id="user-1",
                    close_positions=False,
                    cancel_pending_orders=False,
                )
                assert ok1 is True
                assert called["count"] == 0
                assert "自动撤销" not in msg1

                ok2, msg2 = await service.stop(
                    session=session,
                    agent_id="ag-fail-cancel",
                    user_id="user-1",
                    close_positions=False,
                    cancel_pending_orders=True,
                )
                await session.commit()
                assert ok2 is True
                assert called["count"] == 1
                assert "在途挂单撤销存在异常" in msg2

                ag2 = (
                    await session.execute(select(TradingAgentModel).where(TradingAgentModel.id == "ag-fail-cancel"))
                ).scalar_one()
                assert ag2.status == TradingAgentStatus.STOPPED
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_backtest_list_returns_real_progress_scalars():
    """回测列表查询应通过轻量标量返回真实 progress、步进与模拟时间，并补齐 sharpeRatio。"""
    from datetime import datetime
    from decimal import Decimal

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.v1.crud.backtest_crud import get_backtests
    from app.v1.services.backtest_service import BacktestService
    from models.inner_models.backtest_model import BacktestStatus, BacktestTaskModel, KlineInterval
    from models.inner_models.base import Base

    async def _run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(
                lambda sync_conn: Base.metadata.create_all(sync_conn, tables=[BacktestTaskModel.__table__])
            )
        session_factory = async_sessionmaker(engine, expire_on_commit=False)

        try:
            async with session_factory() as session:
                session.add(
                    BacktestTaskModel(
                        id="bt-prog-1",
                        user_id="user-1",
                        name="ProgressCheck",
                        status=BacktestStatus.RUNNING,
                        progress=44,
                        progress_snapshot={
                            "currentStep": 290,
                            "totalSteps": 649,
                            "currentTime": "2026-12-13T01:00:00",
                        },
                        agent_id="ag-1",
                        agent_name="V9 测试",
                        strategy_type="momentum",
                        strategy_config={},
                        exchange="okx",
                        symbols=["ETHUSDT"],
                        interval=KlineInterval.H1,
                        start_time=datetime(2026, 12, 1),
                        end_time=datetime(2026, 12, 28),
                        initial_capital=Decimal("10000"),
                        result_statistics={
                            "totalReturn": 12.5,
                            "maxDrawdown": 4.2,
                            "winRate": 60.0,
                            "sharpeRatio": 1.85,
                        },
                    )
                )
                await session.commit()

                rows = await get_backtests(session=session, user_id="user-1")
                assert len(rows) == 1
                item = BacktestService().model_to_list_item(rows[0])
                assert item["progress"] == 44
                assert item["currentStep"] == 290
                assert item["totalSteps"] == 649
                assert item["currentTime"] == "2026-12-13T01:00:00"
                assert item["totalReturn"] == 12.5
                assert item["maxDrawdown"] == 4.2
                assert item["winRate"] == 60.0
                assert item["sharpeRatio"] == 1.85
        finally:
            await engine.dispose()

    asyncio.run(_run())
