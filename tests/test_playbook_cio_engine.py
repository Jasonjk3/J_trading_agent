"""计划驱动 CIO 交易 Agent（Playbook v2）端到端测试。"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Dict, List
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.v1.services.live_trading_executor import LiveAccountSnapshot, LiveTradingExecutor
from app.v1.services.okx_swap_adapter import SwapOrderExecutionResult
from backtest.backtest_engine import BacktestConfig, BacktestEngine, KlineData
from core.llm.base.base_llm import ChatCompletionResult
from models.inner_models.base import Base
from models.inner_models.trader_playbook_model import (
    TraderDirectiveModel,
    TraderLessonModel,
    TraderPlaybookModel,
    TraderPostMortemModel,
)
from trader.playbook import (
    ActionPlanItem,
    CommitteeDirective,
    InMemoryPlaybookStore,
    PlaybookCIOAgent,
    PlaybookCoordinator,
    PlaybookWatcher,
    ScaleInStep,
    SqlPlaybookStore,
    TraderLesson,
    compute_capital_snapshot,
)
from trader.risk_kernel import HardRiskPolicy


class ScriptedCIOLLM:
    """可编程假 LLM：根据任务类型返回严格 JSON，并统计调用次数。"""

    model_name = "scripted-cio-v1"
    api_url = "local"

    def __init__(self, responses: Dict[str, Any]) -> None:
        self.responses = responses
        self.calls: List[str] = []
        self.payloads: List[Dict[str, Any]] = []

    def chat_complete(self, messages, tools=None, tool_choice=None, response_format=None):
        sys_msg = messages[0]["content"]
        user_msg = json.loads(messages[1]["content"])
        self.payloads.append(user_msg)

        if "入场终审官" in sys_msg:
            kind = "confirm"
        elif "持仓风控复核官" in sys_msg:
            kind = "position_guard"
        elif "预挂单风控复核官" in sys_msg:
            kind = "prefill"
        elif "交易复盘官" in sys_msg:
            kind = "post_mortem"
        else:
            kind = "draft"
        self.calls.append(kind)

        resp = self.responses[kind]
        if callable(resp):
            body = resp(user_msg, len(self.calls))
        elif isinstance(resp, list):
            body = resp.pop(0) if len(resp) > 1 else resp[0]
        else:
            body = resp
        return ChatCompletionResult(content=json.dumps(body, ensure_ascii=False))


def _dummy_account(equity: float = 1000.0, balance: float = 1000.0, peak: float = 1000.0, positions=None):
    pos_list = list(positions or [])
    return SimpleNamespace(
        equity=Decimal(str(equity)),
        balance=Decimal(str(balance)),
        peak_equity=Decimal(str(peak)),
        leverage=Decimal("2"),
        get_all_positions=lambda: pos_list,
        get_position=lambda sym, side=None: next(
            (
                p for p in pos_list
                if p.symbol == sym and (side is None or p.side == side)
            ),
            None,
        ),
    )


def _bar(ts: datetime, o: float, h: float, low: float, c: float) -> KlineData:
    return KlineData(
        timestamp=ts,
        open=Decimal(str(o)),
        high=Decimal(str(h)),
        low=Decimal(str(low)),
        close=Decimal(str(c)),
        volume=Decimal("1000"),
        quote_volume=Decimal("10000000"),
    )


def test_capital_snapshot_four_postures():
    cfg = {
        "initialCapital": 1000,
        "targetProfit": {"type": "percentage", "value": 10},  # 目标 +100 USDT
        "hardRiskPolicy": {"maxDrawdownPct": 8, "maxRiskPerTradePct": 1.0, "maxMarginUsagePct": 50},
    }
    policy = HardRiskPolicy.from_strategy_config(cfg)

    # 1. 正常累积期（盈利 20%，未达 80%）
    s1 = compute_capital_snapshot(_dummy_account(equity=1020, balance=1020, peak=1020), cfg, policy)
    assert s1["capital_posture"] == "normal_accumulation"
    assert s1["goal_progress_pct"] == 20.0
    assert s1["recommended_cash_reserve_pct"] == 40.0

    # 2. 利润保护期（>=80% 目标）
    s2 = compute_capital_snapshot(_dummy_account(equity=1085, balance=1085, peak=1085), cfg, policy)
    assert s2["capital_posture"] == "profit_protection"
    assert s2["goal_progress_pct"] == 85.0
    assert s2["recommended_cash_reserve_pct"] == 55.0
    assert s2["recommended_max_single_trade_risk_pct"] == 0.6

    # 3. 已达标守盈期（>=100% 目标）
    s3 = compute_capital_snapshot(_dummy_account(equity=1120, balance=1120, peak=1120), cfg, policy)
    assert s3["capital_posture"] == "goal_achieved"
    assert s3["goal_progress_pct"] == 120.0
    assert s3["recommended_cash_reserve_pct"] == 75.0
    assert s3["recommended_max_single_trade_risk_pct"] == 0.35

    # 4. 回撤防御期（回撤 >= 50% max_drawdown_pct = 4%）
    s4 = compute_capital_snapshot(_dummy_account(equity=955, balance=955, peak=1000), cfg, policy)
    assert s4["capital_posture"] == "defensive_drawdown"
    assert s4["drawdown_pct"] == 4.5
    assert s4["recommended_cash_reserve_pct"] == 60.0
    assert s4["recommended_max_single_trade_risk_pct"] == 0.5


def test_mutual_exclusion_zero_token_watcher_posture_transition_and_directives():
    async def exercise():
        store = InMemoryPlaybookStore()
        cfg = {
            "symbols": ["BTCUSDT"],
            "initialCapital": 1000,
            "targetProfit": {"type": "percentage", "value": 10},
            "maxLeverage": 5,
            "maxOrderAmount": 800,
            "maxPositionRatio": 60,
            "traderConfig": {
                "executionMode": "live",
                "tacticalReviewHours": 12,
                "strategicReviewDays": 7,
            },
            "hardRiskPolicy": {
                "allowedSymbols": ["BTCUSDT"],
                "maxRiskPerTradePct": 1.0,
                "maxPortfolioRiskPct": 3.0,
                "maxDrawdownPct": 10.0,
                "maxMarginUsagePct": 60.0,
                "maxLeverage": 5.0,
            },
        }
        llm = ScriptedCIOLLM({
            "draft": {
                "revision_summary": "初始双情景作战计划：回踩低吸 vs 突破追多",
                "capital_plan": {
                    "cash_reserve_pct": 40,
                    "deployable_margin_usdt": 500,
                    "max_single_trade_risk_pct": 1.0,
                    "goal_strategy_note": "保留 40% 现金缓冲，聚焦 BTC 高赔率机会",
                    "symbol_budgets": [{"symbol": "BTCUSDT", "max_margin_usdt": 400, "max_risk_pct": 1.0}],
                },
                "strategic_view": {
                    "bias": "bullish",
                    "macro_narrative": "周线多头结构完好",
                    "key_supports": [95.0],
                    "key_resistances": [115.0],
                },
                "tactical_view": {"regime": "trend", "summary": "等待回踩 98-100 或突破 106"},
                "action_plans": [
                    {
                        "symbol": "BTCUSDT",
                        "scenario_group": "BTCUSDT:main",
                        "scenario_name": "情景A-回踩做多",
                        "direction": "long",
                        "trigger_type": "pullback_zone",
                        "entry_zone_low": 98.0,
                        "entry_zone_high": 100.0,
                        "risk_pct_equity": 1.0,
                        "requested_leverage": 2.0,
                        "stop_loss_price": 95.0,
                        "tp1_price": 106.0,
                        "tp2_price": 112.0,
                        "invalidation_price": 94.0,
                        "thesis": "回踩支撑位",
                    },
                    {
                        "symbol": "BTCUSDT",
                        "scenario_group": "BTCUSDT:main",
                        "scenario_name": "情景B-突破做多",
                        "direction": "long",
                        "trigger_type": "breakout_above",
                        "entry_zone_low": 106.0,
                        "entry_zone_high": 107.0,
                        "risk_pct_equity": 1.0,
                        "requested_leverage": 2.0,
                        "stop_loss_price": 102.0,
                        "tp1_price": 112.0,
                        "tp2_price": 118.0,
                        "invalidation_price": 94.0,
                        "thesis": "放量突破追多",
                    },
                ],
            },
            "confirm": {"decision": "execute", "reason": "支撑有效，按计划执行做多"},
            "post_mortem": {"discipline_score": 5, "summary": "ok", "lesson_updates": []},
        })

        cio = PlaybookCIOAgent(llm=llm, strategy_config=cfg)
        coord = PlaybookCoordinator(
            agent_id="agent-1",
            session_id="live:agent-1",
            store=store,
            cio_agent=cio,
            strategy_config=cfg,
        )
        t0 = datetime(2026, 3, 1, 0, 0, tzinfo=timezone.utc)
        acct = _dummy_account(equity=1000, balance=1000, peak=1000)

        # 第 1 步：尚无计划表 -> 调用 CIO 制定 v1（1 次 LLM）
        snap0 = SimpleNamespace(timestamp=t0, prices={"BTCUSDT": Decimal("103")}, klines={})
        out1 = await coord.step(snapshot=snap0, account=acct, now=t0)
        assert out1.replanned is True
        assert out1.llm_calls_made == 1
        assert out1.playbook is not None and out1.playbook.version == 1
        assert len(out1.playbook.action_plans) == 2

        # 第 2 步：无聊区间价格 103.5（既未回踩也未突破）-> 0 Token 跳过！
        snap1 = SimpleNamespace(timestamp=t0 + timedelta(minutes=30), prices={"BTCUSDT": Decimal("103.5")}, klines={})
        out2 = await coord.step(snapshot=snap1, account=acct, now=t0 + timedelta(minutes=30))
        assert out2.llm_calls_made == 0
        assert out2.decisions == []

        # 人工暂停情景 B -> 再恢复
        plan_b = next(p for p in out1.playbook.action_plans if "情景B" in p.scenario_name)
        paused_pb = await coord.apply_plan_manual_action(plan_id=plan_b.plan_id, action="pause")
        assert next(p for p in paused_pb.action_plans if p.plan_id == plan_b.plan_id).status == "paused"
        resumed_pb = await coord.apply_plan_manual_action(plan_id=plan_b.plan_id, action="resume")
        assert next(p for p in resumed_pb.action_plans if p.plan_id == plan_b.plan_id).status == "watching"

        # 第 3 步：价格回踩到 99 -> 触发情景 A -> 1 次快速终审确认 -> 生成做多决策
        snap2 = SimpleNamespace(timestamp=t0 + timedelta(hours=1), prices={"BTCUSDT": Decimal("99")}, klines={})
        out3 = await coord.step(snapshot=snap2, account=acct, now=t0 + timedelta(hours=1))
        assert out3.llm_calls_made == 1
        assert len(out3.decisions) == 1
        dec = out3.decisions[0]
        assert dec["action"] == "open_long"
        plan_a_id = dec["plan_id"]

        # 成交回报 -> 情景 A 变为 in_position，且同组互斥情景 B 自动 voided！
        filled_pb = await coord.mark_plan_filled(
            plan_id=plan_a_id, entry_price=99.0, entry_quantity=dec["quantity"], as_of=t0 + timedelta(hours=1)
        )
        assert filled_pb is not None
        st_a = next(p for p in filled_pb.action_plans if p.plan_id == plan_a_id)
        st_b = next(p for p in filled_pb.action_plans if p.plan_id == plan_b.plan_id)
        assert st_a.status == "in_position"
        assert st_b.status == "voided"
        assert "互斥情景自动作废" in (st_b.status_reason or "")

        # 第 4 步：投委会下达指令 + 盈利跃迁至 1090 (>=80% profit_protection) -> 自动触发 v2 重估且保留在持仓计划！
        await store.save_directive(
            CommitteeDirective(agent_id="agent-1", content="本周禁止开空单，严格守盈")
        )
        pos_open = SimpleNamespace(
            symbol="BTCUSDT",
            side="long",
            quantity=Decimal(str(dec["quantity"])),
            entry_price=Decimal("99"),
            leverage=Decimal("2"),
            margin_used=Decimal("100"),
            unrealized_pnl=Decimal("90"),
            trade_plan={"stop_loss_price": 95.0},
        )
        acct_profit = _dummy_account(equity=1090, balance=990, peak=1090, positions=[pos_open])
        snap3 = SimpleNamespace(timestamp=t0 + timedelta(hours=2), prices={"BTCUSDT": Decimal("104")}, klines={})
        out4 = await coord.step(snapshot=snap3, account=acct_profit, now=t0 + timedelta(hours=2))
        assert out4.replanned is True
        assert out4.playbook is not None and out4.playbook.version == 2
        assert out4.playbook.capital_plan.capital_posture == "profit_protection"
        # 现金缓冲在利润保护期强制 >= 55%
        assert out4.playbook.capital_plan.cash_reserve_pct >= 55.0
        # 投委会指令已注入 LLM prompt 并记录快照
        assert "本周禁止开空单，严格守盈" in out4.playbook.active_directives_snapshot
        # 正在持仓的计划 A 必须完整保留，不得在重估时丢失
        assert any(p.plan_id == plan_a_id and p.status == "in_position" for p in out4.playbook.action_plans)

    asyncio.run(exercise())




def test_live_executor_tp1_reduce_moves_sl_to_breakeven_on_okx():
    async def exercise():
        adapter = SimpleNamespace(
            place_swap_order=AsyncMock(
                return_value=SwapOrderExecutionResult(
                    status="submitted",
                    order_id="ord-tp1",
                    cl_ord_id="cl-tp1",
                    symbol="BTCUSDT",
                    inst_id="BTC-USDT-SWAP",
                    contracts=Decimal("5"),
                    base_quantity=Decimal("0.05"),
                    avg_price=Decimal("106"),
                    raw={},
                )
            ),
            get_swap_positions=AsyncMock(
                return_value=[
                    SimpleNamespace(
                        symbol="BTCUSDT",
                        inst_id="BTC-USDT-SWAP",
                        side="long",
                        contracts=Decimal("5"),
                        base_quantity=Decimal("0.05"),
                        entry_price=Decimal("100"),
                        mark_price=Decimal("106"),
                        unrealized_pnl=Decimal("0.3"),
                        unrealized_pnl_ratio=Decimal("0.06"),
                        margin=Decimal("2.5"),
                        leverage=Decimal("2"),
                        mgn_mode="isolated",
                        raw={},
                    )
                ]
            ),
            replace_protective_algo_orders=AsyncMock(
                return_value=SimpleNamespace(
                    algo_id="algo-be-1",
                    algo_cl_ord_id="cl-be-1",
                    symbol="BTCUSDT",
                    inst_id="BTC-USDT-SWAP",
                    position_side="long",
                    contracts=Decimal("5"),
                    stop_loss_price=Decimal("100.08"),
                    take_profit_price=Decimal("112"),
                    raw={},
                )
            ),
        )
        agent = SimpleNamespace(
            id="agent-tp1",
            strategy_config={
                "symbols": ["BTCUSDT"],
                "marginMode": "isolated",
                "maxLeverage": 5,
                "hardRiskPolicy": {"allowedSymbols": ["BTCUSDT"]},
            },
        )
        exchange_acc = SimpleNamespace(exchange="okx")
        executor = LiveTradingExecutor(agent, exchange_acc, is_sandbox=True, adapter=adapter)
        executor._positions_meta["BTCUSDT:long"] = {
            "symbol": "BTCUSDT",
            "side": "long",
            "stop_loss_price": 95.0,
            "take_profit_price": 112.0,
            "algo_id": "algo-old-1",
        }
        # 桩掉 DB 操作以纯测执行器保护单替换逻辑
        executor.load_runtime_state = AsyncMock()
        executor.save_runtime_state = AsyncMock()
        executor._record_execution_event = AsyncMock()

        from app.v1.services import live_trading_executor as lte_mod

        orig_create_op = lte_mod.create_agent_operation
        lte_mod.create_agent_operation = AsyncMock()
        try:
            snap = LiveAccountSnapshot(
                timestamp=datetime.now(timezone.utc),
                prices={"BTCUSDT": Decimal("106")},
                equity=Decimal("1000"),
                available_balance=Decimal("900"),
                peak_equity=Decimal("1000"),
                positions=[{
                    "symbol": "BTCUSDT",
                    "instId": "BTC-USDT-SWAP",
                    "side": "long",
                    "quantity": "0.10",
                    "contracts": "10",
                    "avgPx": "100",
                    "margin": "5",
                    "lever": "2",
                    "upl": "0.6",
                }],
            )
            decision = {
                "action": "reduce_long",
                "symbol": "BTCUSDT",
                "quantity": 0.05,
                "order_type": "market",
                "reason": "触发 TP1 自动减半仓并移保本止损",
                "move_sl_to_breakeven": True,
                "breakeven_sl_price": 100.08,
                "tp2_price": 112.0,
            }
            ok, err, _ = await executor.execute_decision(AsyncMock(), decision, snap)
            assert ok is True and err is None
            adapter.replace_protective_algo_orders.assert_awaited_once()
            kwargs = adapter.replace_protective_algo_orders.await_args.kwargs
            assert kwargs["contracts"] == Decimal("5")
            assert kwargs["stop_loss_price"] == Decimal("100.08")
            assert kwargs["take_profit_price"] == Decimal("112")
            assert kwargs["old_algo_ids"] == ["algo-old-1"]
            assert executor._positions_meta["BTCUSDT:long"]["breakeven_moved"] is True
            assert executor._positions_meta["BTCUSDT:long"]["stop_loss_price"] == 100.08
        finally:
            lte_mod.create_agent_operation = orig_create_op

    asyncio.run(exercise())


def test_sql_playbook_store_roundtrip(tmp_path):
    async def exercise():
        db_url = f"sqlite+aiosqlite:///{tmp_path / 'playbook_test.db'}"
        engine = create_async_engine(db_url)
        tables = [
            TraderPlaybookModel.__table__,
            TraderPostMortemModel.__table__,
            TraderLessonModel.__table__,
            TraderDirectiveModel.__table__,
        ]
        async with engine.begin() as conn:
            await conn.run_sync(lambda sc: Base.metadata.create_all(sc, tables=tables))

        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        store = SqlPlaybookStore(factory)

        from trader.playbook.schemas import TradePostMortem, TradingPlaybook

        pb = TradingPlaybook(agent_id="ag1", session_id="live:ag1", version=1, revision_summary="首版计划")
        await store.save_playbook(pb)
        loaded = await store.get_latest_playbook("live:ag1")
        assert loaded is not None and loaded.version == 1 and loaded.revision_summary == "首版计划"

        await store.save_directive(CommitteeDirective(agent_id="ag1", content="只做多"))
        dirs = await store.list_directives("ag1", only_active=True)
        assert len(dirs) == 1 and dirs[0].content == "只做多"

        ls = TraderLesson(agent_id="ag1", title="纪律1", rule_text="遵守止损", pinned=True, source="human")
        await store.upsert_lesson(ls)
        lessons = await store.list_lessons("ag1", only_enabled=True)
        assert len(lessons) == 1 and lessons[0].pinned is True

        pm = TradePostMortem(
            agent_id="ag1", session_id="live:ag1", symbol="BTCUSDT", side="long",
            realized_pnl=25.5, outcome="win", summary="计划执行完美",
        )
        await store.save_post_mortem(pm)
        pms = await store.list_post_mortems("ag1")
        assert len(pms) == 1 and pms[0].realized_pnl == 25.5

        await engine.dispose()

    asyncio.run(exercise())


def test_backtest_engine_end_to_end_playbook_lifecycle():
    """完整历史回测闭环：制定计划 -> 0 Token 等待 -> 回踩终审开仓 -> TP1 减半移保本 -> TP2 全平 -> 自动复盘提炼经验。"""
    async def exercise():
        t0 = datetime(2026, 2, 1, 0, 0)
        # 构造 10 根 1H K 线：
        # bar 0 (pre-start): close=103
        # bar 1 (start, h1): 盘整 close=103 -> 制定 v1 计划（0 成交）
        # bar 2 (h2): 盘整 close=102.5 -> 0 Token 跳过
        # bar 3 (h3): 回踩至 low=98.5, close=99.0 -> bar 4 开盘信号看到回踩入场区 -> 终审开多！
        # bar 4 (h4): open=99.5, high=101, low=99, close=100.5 -> 多单成交于 99.5
        # bar 5 (h5): 拉升 high=106.5, close=106.0 -> bar 6 信号看到触及 TP1=106 -> 0 Token 自动减仓 50% + 移保本止损！
        # bar 6 (h6): open=106.0, high=107, low=105, close=106.5 -> 减仓成交 + 剩余仓位 SL 已移至 ~99.58
        # bar 7 (h7): 继续大涨 high=113, close=112.5 -> bar 8 信号看到触及 TP2=112 -> 0 Token 自动全平！
        # bar 8 (h8): open=112.5, high=113, low=112, close=112.5 -> 全平成交
        # bar 9 (h9): 检测到持仓已平仓 -> 自动复盘 + 提炼经验 + 重估 v2！
        bars = [
            _bar(t0 + timedelta(hours=0), 102, 104, 102, 103),
            _bar(t0 + timedelta(hours=1), 103, 104, 102, 103),
            _bar(t0 + timedelta(hours=2), 103, 103.5, 102, 102.5),
            _bar(t0 + timedelta(hours=3), 102.5, 102.5, 98.5, 99.0),
            _bar(t0 + timedelta(hours=4), 99.5, 101.0, 99.0, 100.5),
            _bar(t0 + timedelta(hours=5), 100.5, 106.5, 100.0, 106.0),
            _bar(t0 + timedelta(hours=6), 106.0, 107.0, 105.0, 106.5),
            _bar(t0 + timedelta(hours=7), 106.5, 113.0, 106.0, 112.5),
            _bar(t0 + timedelta(hours=8), 112.5, 113.0, 112.0, 112.5),
            _bar(t0 + timedelta(hours=9), 112.5, 113.0, 112.0, 112.5),
        ]

        strategy_cfg = {
            "symbols": ["BTCUSDT"],
            "decisionMode": "trader",
            "initialCapital": 1000,
            "targetProfit": {"type": "percentage", "value": 10},
            "maxLeverage": 5,
            "leverage": 2,
            "maxOrderAmount": 800,
            "maxPositionRatio": 80,
            "maxDailyTrades": 50,
            "traderConfig": {
                "executionMode": "live",
                "usePlaybook": True,
                "autoLearnLessons": True,
                "tacticalReviewHours": 24,
                "strategicReviewDays": 7,
                "defaultTp1CloseRatio": 0.5,
                "moveSlToBreakevenOnTp1": True,
            },
            "hardRiskPolicy": {
                "allowedSymbols": ["BTCUSDT"],
                "maxRiskPerTradePct": 2.0,
                "maxPortfolioRiskPct": 5.0,
                "maxDrawdownPct": 15.0,
                "maxMarginUsagePct": 80.0,
                "maxLeverage": 5.0,
            },
        }
        llm = ScriptedCIOLLM({
            "draft": [
                {
                    "revision_summary": "首版回测作战计划：回踩 98-100 做多，TP1=106 减半移保本，TP2=112 全平",
                    "capital_plan": {
                        "cash_reserve_pct": 40,
                        "deployable_margin_usdt": 500,
                        "max_single_trade_risk_pct": 2.0,
                        "goal_strategy_note": "稳健建仓",
                    },
                    "strategic_view": {"bias": "bullish", "macro_narrative": "上升趋势"},
                    "tactical_view": {"regime": "trend", "summary": "回踩做多"},
                    "action_plans": [{
                        "symbol": "BTCUSDT",
                        "scenario_group": "BTCUSDT:bt",
                        "scenario_name": "回踩做多",
                        "direction": "long",
                        "trigger_type": "pullback_zone",
                        "entry_zone_low": 98.0,
                        "entry_zone_high": 100.0,
                        "risk_pct_equity": 2.0,
                        "requested_leverage": 2.0,
                        "stop_loss_price": 95.0,
                        "tp1_price": 106.0,
                        "tp1_close_ratio": 0.5,
                        "move_sl_to_breakeven_on_tp1": True,
                        "tp2_price": 112.0,
                        "invalidation_price": 94.0,
                        "thesis": "回踩关键支撑",
                    }],
                },
                {
                    "revision_summary": "盈利落袋后转为守盈观望",
                    "capital_plan": {
                        "cash_reserve_pct": 60,
                        "deployable_margin_usdt": 300,
                        "max_single_trade_risk_pct": 1.0,
                    },
                    "strategic_view": {"bias": "neutral", "macro_narrative": "高位等待回踩"},
                    "tactical_view": {"regime": "range", "summary": "空仓等待"},
                    "action_plans": [],
                },
            ],
            "confirm": {"decision": "execute", "reason": "回踩企稳，执行计划做多"},
            "post_mortem": {
                "discipline_score": 5,
                "plan_adherence": "followed",
                "summary": "严格执行回踩建仓、TP1 减半保本与 TP2 全平，获利丰厚。",
                "what_went_well": ["全程无情绪化干扰，完整吃下趋势段"],
                "what_went_wrong": [],
                "improvement_action": "继续保持回踩入场纪律",
                "lesson_updates": [{
                    "op": "add",
                    "title": "回踩支撑叠加分批止盈提升盈亏比",
                    "rule_text": "趋势多头优先等回踩入场，TP1 减半后移保本可安心博弈 TP2",
                    "category": "exit",
                    "confidence": 0.85,
                }],
            },
        })

        store = InMemoryPlaybookStore()
        cio = PlaybookCIOAgent(llm=llm, strategy_config=strategy_cfg)
        coord = PlaybookCoordinator(
            agent_id="bt-agent-1",
            session_id="backtest:bt-1",
            store=store,
            cio_agent=cio,
            strategy_config=strategy_cfg,
        )

        bt_config = BacktestConfig(
            start_time=t0 + timedelta(hours=1),
            end_time=t0 + timedelta(hours=9),
            initial_capital=Decimal("1000"),
            symbols=["BTCUSDT"],
            interval="1h",
            maker_fee=Decimal("0"),
            taker_fee=Decimal("0"),
            slippage=Decimal("0"),
            market_impact_bps=Decimal("0"),
            impact_volatility_weight=Decimal("0"),
            strategy_config=strategy_cfg,
        )
        engine = BacktestEngine(bt_config, playbook_coordinator=coord)
        engine.load_klines("BTCUSDT", bars)
        result = await engine.run()

        actions = [t.action for t in result.trades]
        assert actions == ["open_long", "reduce_long", "close_long"]
        assert result.statistics["finalCapital"] > 1000.0
        assert len(result.post_mortems) == 1
        assert result.post_mortems[0]["outcome"] == "win"
        # AI 禁止自动改写经验库（防幻觉污染），仅保留复盘报告供人工查阅
        assert len(result.lessons_learned) == 0
        assert len(result.playbook_history) == 2
        # 9 根回测 K 线全程只调用了 4 次 LLM（首版规划 + 1 次入场终审 + 1 次平仓复盘 + 1 次平仓后重估），其余全 0 Token！
        assert result.statistics["playbookSummary"]["barsEvaluated"] == 9
        assert result.statistics["playbookSummary"]["llmCallsMade"] == 4
        assert llm.calls == ["draft", "confirm", "post_mortem", "draft"]

    asyncio.run(exercise())


def test_tactical_replan_splits_from_strategic_and_fetches_live_web_news():
    """验证：1) 做计划前必查联网资讯并落盘；2) 短期战术更新走轻量 Prompt 继承长期战略以省 Token；3) 零 Token 守望不联网。"""

    class CaptureLLM:
        def __init__(self):
            self.captured: list[tuple[str, dict]] = []

        def chat_complete(self, messages, **kwargs):
            sys_msg = messages[0]["content"]
            usr_msg = json.loads(messages[1]["content"])
            self.captured.append((sys_msg, usr_msg))
            scope = usr_msg["review_scope"]
            if scope == "strategic":
                payload = {
                    "revision_summary": f"战略版({len(self.captured)})：结合最新联网资讯规划",
                    "capital_plan": {
                        "cash_reserve_pct": 45.0,
                        "deployable_margin_usdt": 400.0,
                        "max_single_trade_risk_pct": 0.5,
                        "goal_strategy_note": "稳健累积",
                    },
                    "strategic_view": {
                        "horizon": "1w-1M",
                        "bias": "bullish",
                        "macro_narrative": f"长期宏观叙事 v{len(self.captured)}（参考联网资讯）",
                        "key_supports": [88000.0],
                        "key_resistances": [105000.0],
                        "target_range": "88000-105000",
                        "positioning_bias": "回踩做多为主",
                    },
                    "tactical_view": {
                        "horizon": "1d-3d",
                        "regime": "range",
                        "summary": f"短期战术 v{len(self.captured)}",
                        "key_catalysts": ["BTC ETF 净流入"],
                    },
                    "action_plans": [],
                }
            else:
                # 短期战术模式：不输出 strategic_view
                payload = {
                    "revision_summary": f"轻量战术更新 v{len(self.captured)}",
                    "capital_plan": {
                        "cash_reserve_pct": 50.0,
                        "deployable_margin_usdt": 350.0,
                        "max_single_trade_risk_pct": 0.4,
                        "goal_strategy_note": "轻量战术维护",
                    },
                    "tactical_view": {
                        "horizon": "1d-3d",
                        "regime": "transition",
                        "summary": "短期震荡观察最新宏观快讯",
                        "key_catalysts": ["美联储最新讲话"],
                    },
                    "action_plans": [],
                }
            return SimpleNamespace(content=json.dumps(payload, ensure_ascii=False), error=None)

    async def exercise():
        from backtest.virtual_account import VirtualAccount

        news_calls: list[tuple[list[str], str]] = []

        async def fake_news_fetcher(symbols, scope):
            news_calls.append((list(symbols), scope))
            return {
                "fetched_at": "2026-12-04T03:00:00+00:00",
                "scope": scope,
                "sources_succeeded": ["PANews", "华尔街见闻"],
                "sources_failed": {},
                "items": [
                    {
                        "title": "BTC 现货 ETF 单日净流入 5 亿美元",
                        "source": "PANews",
                        "published_at": "2026-12-04 02:55 UTC",
                        "url": "https://example.com/1",
                        "summary": "机构资金持续流入。",
                        "category": "crypto",
                    }
                ],
                "digest_text": "[2026-12-04 02:55 UTC][PANews] BTC 现货 ETF 单日净流入 5 亿美元",
            }

        cfg = {
            "symbols": ["BTCUSDT"],
            "initialCapital": 5000.0,
            "targetProfit": {"type": "percentage", "value": 50.0},
            "traderConfig": {
                "usePlaybook": True,
                "executionMode": "live",
                "tacticalReviewHours": 6,
                "strategicReviewDays": 7,
                "enableWebNewsForPlaybook": True,
            },
        }
        llm = CaptureLLM()
        store = InMemoryPlaybookStore()
        cio = PlaybookCIOAgent(llm=llm, strategy_config=cfg)
        coord = PlaybookCoordinator(
            agent_id="split-agent",
            session_id="live:split-agent",
            store=store,
            cio_agent=cio,
            strategy_config=cfg,
            news_fetcher=fake_news_fetcher,
        )

        account = _dummy_account(equity=5000, balance=5000, peak=5000)
        t0 = datetime(2026, 12, 4, 0, 0, tzinfo=timezone.utc)
        snap = SimpleNamespace(timestamp=t0, prices={"BTCUSDT": Decimal("92000")}, klines={})

        # 1) 首次规划 -> strategic + 必查联网资讯
        out1 = await coord.step(snapshot=snap, account=account, now=t0)
        assert out1.replanned is True
        assert out1.llm_calls_made == 1
        assert news_calls == [(["BTCUSDT"], "strategic")]
        pb1 = out1.playbook
        assert pb1 is not None
        assert pb1.last_update_scope == "strategic"
        assert len(pb1.news_references) == 1
        assert pb1.web_news_sources == ["PANews", "华尔街见闻"]
        assert "BTC 现货 ETF" in llm.captured[0][1]["live_web_news"]

        # 2) 1 小时后 -> 零 Token 守望，不调 LLM 也不联网
        out2 = await coord.step(snapshot=snap, account=account, now=t0 + timedelta(hours=1))
        assert out2.replanned is False
        assert out2.llm_calls_made == 0
        assert len(news_calls) == 1

        # 3) 7 小时后 -> 短期战术 6h 到期，但长期战略 7d 未到期 -> 走轻量 Tactical Prompt
        out3 = await coord.step(snapshot=snap, account=account, now=t0 + timedelta(hours=7))
        assert out3.replanned is True
        assert out3.llm_calls_made == 1
        assert news_calls[-1] == (["BTCUSDT"], "tactical")
        pb2 = out3.playbook
        assert pb2 is not None
        assert pb2.last_update_scope == "tactical"
        # 验证短期 Prompt 严禁重复输出 strategic_view，且只传压缩的 strategic_anchor
        tactical_sys, tactical_usr = llm.captured[1]
        assert '"strategic_view": {' not in tactical_sys
        assert "strategic_anchor" in tactical_usr["previous_playbook"]
        assert "macro_narrative" not in tactical_usr["previous_playbook"]["strategic_anchor"]
        # 长期战略叙述与战略更新时间/下次复核时间严格继承不变！
        assert pb2.strategic_view.macro_narrative == pb1.strategic_view.macro_narrative
        assert pb2.strategic_view.updated_at == pb1.strategic_view.updated_at
        assert pb2.next_strategic_review_at == pb1.next_strategic_review_at
        assert pb2.tactical_view.updated_at > pb1.tactical_view.updated_at

        # 4) 8 天后 -> 长期战略 7d 到期 -> 走全量 Strategic Prompt 更新长期战略
        out4 = await coord.step(snapshot=snap, account=account, now=t0 + timedelta(days=8))
        assert out4.replanned is True
        assert news_calls[-1] == (["BTCUSDT"], "strategic")
        pb3 = out4.playbook
        assert pb3 is not None
        assert pb3.last_update_scope == "strategic"
        assert pb3.strategic_view.macro_narrative != pb1.strategic_view.macro_narrative
        assert pb3.next_strategic_review_at > pb1.next_strategic_review_at

    asyncio.run(exercise())


def test_live_news_fetcher_parses_rss_and_wallstreetcn_with_fallback(monkeypatch):
    import httpx
    from trader.playbook.live_news_fetcher import fetch_live_web_news

    rss_sample = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>BTC 突破关键阻力位，ETF 资金流入创新高</title>
        <link>https://news.example/btc</link>
        <description>&lt;p&gt;比特币放量上涨，机构买盘强劲。&lt;/p&gt;</description>
        <pubDate>Fri, 04 Dec 2026 03:00:00 GMT</pubDate>
      </item>
      <item>
        <title>无关小币种新闻</title>
        <link>https://news.example/other</link>
        <description>普通动态</description>
        <pubDate>Fri, 04 Dec 2026 02:00:00 GMT</pubDate>
      </item>
    </channel></rss>"""

    wscn_sample = {
        "code": 20000,
        "data": {
            "items": [
                {
                    "title": "美联储官宣维持利率不变",
                    "content_text": "美联储 FOMC 会议声明偏鸽派，风险资产走强。",
                    "display_time": 1796353200,
                    "uri": "https://wallstreetcn.com/livenews/1",
                }
            ]
        },
    }

    class FakeResp:
        def __init__(self, status_code, text="", json_data=None):
            self.status_code = status_code
            self.text = text
            self._json = json_data

        def json(self):
            return self._json

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            if "panewslab" in url:
                return FakeResp(200, text=rss_sample)
            if "awtmt.com" in url:
                return FakeResp(200, json_data=wscn_sample)
            raise httpx.ConnectTimeout("simulated timeout")

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    async def exercise():
        res = await fetch_live_web_news(["BTCUSDT", "ETHUSDT"], scope="tactical")
        assert "PANews" in res["sources_succeeded"]
        assert "华尔街见闻" in res["sources_succeeded"]
        assert "CoinDesk" in res["sources_failed"]
        assert len(res["items"]) >= 2
        titles = [i["title"] for i in res["items"]]
        assert any("BTC" in t for t in titles)
        assert any("美联储" in t for t in titles)
        assert "BTC" in res["digest_text"]

    asyncio.run(exercise())


def test_fixed_daily_tactical_review_times_utc8_triggers_on_exact_slots():
    """验证每日固定北京时间时刻（02:00 / 08:00 / 20:00）的下次计算与零重复触发。"""
    from trader.playbook.schemas import (
        TradingPlaybook,
        TacticalHorizonView,
        compute_next_tactical_review_at,
    )
    from trader.playbook.watcher import PlaybookWatcher

    tz8 = timezone(timedelta(hours=8))
    trader_cfg = {
        "tacticalReviewMode": "fixed_times",
        "tacticalReviewTimes": ["20:00", "08:00", "02:00"],
        "tacticalReviewTimezoneOffsetHours": 8,
    }

    # 北京时间 15:24 -> 下一个固定时刻应为当天 20:00 (UTC 12:00)
    t_1524 = datetime(2026, 12, 4, 15, 24, tzinfo=tz8).astimezone(timezone.utc)
    next1 = compute_next_tactical_review_at(t_1524, trader_cfg)
    assert next1.astimezone(tz8) == datetime(2026, 12, 4, 20, 0, tzinfo=tz8)

    # 北京时间 20:00:05 刚跑完 -> 下一个固定时刻应为次日 02:00
    t_2000 = datetime(2026, 12, 4, 20, 0, 5, tzinfo=tz8).astimezone(timezone.utc)
    next2 = compute_next_tactical_review_at(t_2000, trader_cfg)
    assert next2.astimezone(tz8) == datetime(2026, 12, 5, 2, 0, tzinfo=tz8)

    # Watcher 验证：15:24 刚更新 -> 19:59 不触发 -> 20:00:10 触发 -> 更新后 20:00:40 不重复触发
    watcher = PlaybookWatcher()
    pb = TradingPlaybook(
        agent_id="a1",
        session_id="live:a1",
        version=1,
        tactical_view=TacticalHorizonView(updated_at=t_1524),
        as_of=t_1524,
        next_tactical_review_at=next1,
        next_strategic_review_at=t_1524 + timedelta(days=7),
    )
    snap = SimpleNamespace(timestamp=t_1524, prices={"ETHUSDT": Decimal("1560")})
    acct = _dummy_account(equity=5000, balance=5000, peak=5000)
    cap = {"capital_posture": "normal_accumulation", "goal_progress_pct": 0.0}

    res_before = watcher.evaluate(
        playbook=pb,
        snapshot=snap,
        account=acct,
        capital_snapshot=cap,
        now=datetime(2026, 12, 4, 19, 59, 30, tzinfo=tz8).astimezone(timezone.utc),
        trader_config=trader_cfg,
    )
    assert res_before.needs_replan is False

    res_hit = watcher.evaluate(
        playbook=pb,
        snapshot=snap,
        account=acct,
        capital_snapshot=cap,
        now=datetime(2026, 12, 4, 20, 0, 10, tzinfo=tz8).astimezone(timezone.utc),
        trader_config=trader_cfg,
    )
    assert res_hit.needs_replan is True
    assert res_hit.replan_scope == "tactical"
    assert any("20:00" in r for r in res_hit.replan_reasons)

    # 模拟 20:00:10 更新完后的下一拍 20:00:40 -> 不重复触发
    pb_after = pb.model_copy(
        update={
            "tactical_view": TacticalHorizonView(updated_at=t_2000),
            "as_of": t_2000,
            "next_tactical_review_at": next2,
        }
    )
    res_after = watcher.evaluate(
        playbook=pb_after,
        snapshot=snap,
        account=acct,
        capital_snapshot=cap,
        now=datetime(2026, 12, 4, 20, 0, 40, tzinfo=tz8).astimezone(timezone.utc),
        trader_config=trader_cfg,
    )
    assert res_after.needs_replan is False






def test_macro_calendar_dual_source_parsing_filtering_and_dedup():
    """验证华尔街见闻日历 + ForexFactory 双源解析、噪声过滤、同槽位去重与北京时间倒计时格式化。"""
    from trader.playbook.live_news_fetcher import (
        _merge_macro_calendar_events,
        _parse_forexfactory_calendar,
        _parse_wallstreetcn_calendar,
        format_macro_events_for_prompt,
    )

    # 当前北京时间 2026-12-04 17:30 -> UTC 09:30
    now_utc = datetime(2026, 12, 4, 9, 30, tzinfo=timezone.utc)
    nfp_utc = datetime(2026, 12, 4, 13, 30, tzinfo=timezone.utc)  # 北京时间 21:30（4 小时后）
    cpi_utc = datetime(2026, 12, 5, 13, 30, tzinfo=timezone.utc)  # 次日 21:30

    wscn_payload = {
        "data": {
            "items": [
                {
                    "id": 1001,
                    "public_date": int(nfp_utc.timestamp()),
                    "country": "美国",
                    "country_id": "US",
                    "title": "11月非农就业人口变动(万人)",
                    "importance": 3,
                    "calendar_type": "FD",
                    "unit": "万人",
                    "forecast": "9",
                    "previous": "16.5",
                    "actual": "",
                    "deleted_at": 0,
                },
                {
                    "id": 1002,
                    "public_date": int(nfp_utc.timestamp()),
                    "country": "美国",
                    "country_id": "US",
                    "title": "11月失业率",
                    "importance": 3,
                    "calendar_type": "FD",
                    "unit": "%",
                    "forecast": "4.1",
                    "previous": "4.1",
                    "actual": "",
                    "deleted_at": 0,
                },
                {
                    # 与加密无关的中国航展 3 星事件应被过滤
                    "id": 1003,
                    "public_date": int(cpi_utc.timestamp()),
                    "country": "中国",
                    "country_id": "CN",
                    "title": "第十六届中国航展开幕",
                    "importance": 3,
                    "calendar_type": "FE",
                    "deleted_at": 0,
                },
                {
                    # 美国非关键规则变更 3 星 FE 事件不应误判为 Tier-1 高危自动撤单事件
                    "id": 1004,
                    "public_date": int(cpi_utc.timestamp()),
                    "country": "美国",
                    "country_id": "US",
                    "title": "美股进入每天23小时交易时代",
                    "importance": 3,
                    "calendar_type": "FE",
                    "deleted_at": 0,
                },
            ]
        }
    }
    ff_payload = [
        {
            # 与 WSCN 同 US:2026-12-04T13:30Z 槽位重叠，应被去重不重复展示
            "title": "Non-Farm Employment Change",
            "country": "USD",
            "date": "2026-12-04T08:30:00-05:00",
            "impact": "High",
            "forecast": "90K",
            "previous": "165K",
        },
        {
            # WSCN 缺失的次日 CPI 槽位，应由 ForexFactory 自动补齐
            "title": "Core CPI m/m",
            "country": "USD",
            "date": "2026-12-05T08:30:00-05:00",
            "impact": "High",
            "forecast": "0.3%",
            "previous": "0.3%",
        },
    ]

    wscn_ev = _parse_wallstreetcn_calendar(wscn_payload, now_utc=now_utc)
    ff_ev = _parse_forexfactory_calendar(ff_payload, now_utc=now_utc)
    merged = _merge_macro_calendar_events(wscn_ev, ff_ev)

    titles = [e["title"] for e in merged]
    assert any("非农" in t for t in titles)
    assert any("失业率" in t for t in titles)
    assert not any("航展" in t for t in titles)
    # WSCN 已覆盖的 2026-12-04 21:30 槽位不应被英文 Non-Farm 重复添加
    assert not any("Non-Farm Employment Change" in t for t in titles)
    # 2026-12-05 13:30 UTC 槽位已有 WSCN 美股规则变更，换一个不重叠时间测试 FF 补齐也确保过滤正确
    nfp_item = next(e for e in merged if "非农" in e["title"])
    assert nfp_item["is_tier1_crypto_event"] is True
    assert nfp_item["release_time_bj"] == "2026-12-04 21:30 北京时间"
    rule_item = next(e for e in merged if "23小时" in e["title"])
    assert rule_item["is_tier1_crypto_event"] is False

    digest = format_macro_events_for_prompt(merged, now=now_utc)
    assert "【高危 ★★★】" in digest
    assert "距今 4小时0分" in digest
    assert "预期: 9万人" in digest




def test_multi_tf_market_overview_numerical_features():
    from trader.playbook.market_overview import build_multi_tf_market_overview

    t0 = datetime(2026, 12, 5, 0, 0, tzinfo=timezone.utc)

    def _gen_bars(count: int, step_min: int, base: float = 1500.0):
        bars = []
        price = base
        for i in range(count):
            delta = 6.0 if (i % 7) < 4 else -4.5
            o = price
            c = max(100.0, price + delta)
            h = max(o, c) + 8.0
            l = min(o, c) - 6.0
            v = 100.0 + (i % 10) * 15.0
            bars.append(
                SimpleNamespace(
                    timestamp=t0 + timedelta(minutes=step_min * i),
                    open=Decimal(str(round(o, 2))),
                    high=Decimal(str(round(h, 2))),
                    low=Decimal(str(round(l, 2))),
                    close=Decimal(str(round(c, 2))),
                    volume=Decimal(str(round(v, 2))),
                )
            )
            price = c
        return bars

    bars_4h = _gen_bars(60, 240, 1480.0)
    bars_1h = _gen_bars(70, 60, 1520.0)
    last_px = bars_1h[-1].close
    snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=70),
        prices={"ETHUSDT": last_px},
        klines={"ETHUSDT": bars_1h},
        multi_tf_klines={"ETHUSDT": {"4h": bars_4h, "1h": bars_1h}},
    )

    overview = build_multi_tf_market_overview(snap, ["ETHUSDT"])
    eth = overview["ETHUSDT"]
    assert "timeframes" in eth
    assert set(eth["timeframes"].keys()) == {"4h", "1h"}
    tf_1h = eth["timeframes"]["1h"]
    assert tf_1h["ema20"] is not None
    assert tf_1h["ema50"] is not None
    assert tf_1h["rsi14"] is not None
    assert tf_1h["atr14"] is not None and tf_1h["atr14"] > 0
    assert tf_1h["last_candle_shape"] != ""
    assert len(eth["recent_5_bars"]) == 5




def test_post_mortem_reconciles_with_okx_closed_position_on_delayed_detection():
    """验证平仓延迟数小时后才检测到时，复盘严格采用 OKX 真实平仓均价、含费净盈亏、ROE 与真实持仓时长。"""
    from trader.playbook.coordinator import match_exchange_closed_position
    from trader.playbook.schemas import ActionPlanItem, TradingPlaybook

    # 模拟用户截图真实案例：12/07 17:06 开多 @ 1494，19:46 已在 1470 止损（含费净亏 -20.78，ROE -3.35%），
    # 但后台挂机直到 5 小时后的 12/08 01:02 才检测到仓位消失（此时现价已跌到 1442）。
    t_open = datetime(2026, 12, 7, 9, 6, tzinfo=timezone.utc)
    t_close_real = datetime(2026, 12, 7, 11, 46, tzinfo=timezone.utc)
    t_detected_late = datetime(2026, 12, 7, 17, 2, tzinfo=timezone.utc)

    okx_rows = [
        {
            "instId": "ETH-USDT-SWAP",
            "posId": "okx-shared-net-pos-id",
            "direction": "long",
            "openAvgPx": "1494",
            "closeAvgPx": "1470",
            "pnl": "-19.92",
            "realizedPnl": "-20.78",
            "pnlRatio": "-0.0335",
            "fee": "-0.858054",
            "fundingFee": "0",
            "type": "2",
            "cTime": str(int(t_open.timestamp() * 1000)),
            "uTime": str(int(t_close_real.timestamp() * 1000)),
        },
        {
            "instId": "ETH-USDT-SWAP",
            "posId": "okx-shared-net-pos-id",
            "direction": "short",
            "openAvgPx": "1433.11",
            "closeAvgPx": "1448.2",
            "pnl": "-12.63",
            "realizedPnl": "-13.84",
            "pnlRatio": "-0.0231",
            "fee": "-1.2058",
            "type": "2",
            "cTime": str(int((t_detected_late + timedelta(hours=8)).timestamp() * 1000)),
            "uTime": str(int((t_detected_late + timedelta(hours=12)).timestamp() * 1000)),
        },
    ]

    # 先匹配第二笔空单，再把其 match_key 加入去重集合，验证同 posId 的多单仍能准确匹配
    matched_short = match_exchange_closed_position(
        okx_rows,
        symbol="ETHUSDT",
        side="short",
        entry_price=1433.11,
        entry_time=t_detected_late + timedelta(hours=8),
        closed_before=t_detected_late + timedelta(hours=12),
    )
    assert matched_short is not None
    assert matched_short["realized_pnl"] == -13.84

    matched = match_exchange_closed_position(
        okx_rows,
        symbol="ETHUSDT",
        side="long",
        entry_price=1494.0,
        entry_time=t_open,
        closed_before=t_detected_late,
        exclude_pos_ids=[matched_short["match_key"]],
    )
    assert matched is not None
    assert matched["pos_id"] == "okx-shared-net-pos-id"
    assert matched["match_key"] != matched_short["match_key"]
    assert matched["exit_price"] == 1470.0
    assert matched["realized_pnl"] == -20.78
    assert matched["return_pct"] == -3.35
    assert matched["holding_hours"] == 2.67

    async def exercise():
        class StubReviewLLM:
            def chat_complete(self, messages, **kwargs):
                from core.llm.base.base_llm import ChatCompletionResult
                return ChatCompletionResult(
                    content=json.dumps({
                        "discipline_score": 4,
                        "plan_adherence": "followed",
                        "summary": "止损严格在 1470 执行，控制了单笔亏损",
                        "what_went_well": ["严格止损"],
                        "what_went_wrong": [],
                        "improvement_action": "继续保持",
                        "lesson_updates": [],
                    }, ensure_ascii=False),
                    error=None,
                )

        cio = PlaybookCIOAgent(llm=StubReviewLLM(), strategy_config={"symbols": ["ETHUSDT"]})
        plan = ActionPlanItem(
            symbol="ETHUSDT",
            scenario_group="ETHUSDT:long",
            scenario_name="回踩做多",
            direction="long",
            entry_zone_low=1490.0,
            entry_zone_high=1498.0,
            risk_pct_equity=0.5,
            requested_leverage=2.0,
            stop_loss_price=1470.0,
            tp1_price=1530.0,
            tp2_price=1560.0,
            invalidation_price=1468.0,
            entry_price=1494.0,
            entry_time=t_open,
            entry_quantity=0.83,
            closed_price=1442.0,
            closed_at=t_detected_late,
            realized_pnl=-42.82,
            status="completed",
        )
        pb = TradingPlaybook(agent_id="a1", session_id="live:a1", version=10)
        review, _, _ = await cio.review_closed_trade(
            closed_plan=plan,
            playbook=pb,
            existing_lessons=[],
            as_of=t_detected_late,
            exchange_metrics=matched,
        )
        assert review.exit_price == 1470.0
        assert review.realized_pnl == -20.78
        assert review.return_pct == -3.35
        assert review.holding_hours == 2.67
        assert review.created_at == t_close_real

    asyncio.run(exercise())








def test_entry_confirmation_wait_defers_until_candle_close_without_premature_order():
    """验证入场终审 wait 暂缓观察：注入历史 entry 纪律 -> 返回 wait_for_timeframe_close='1h' -> 期间0Token不挂单 -> 1H收线准时复核成交。"""
    async def exercise():
        store = InMemoryPlaybookStore()
        await store.upsert_lesson(
            TraderLesson(
                agent_id="wait-agent",
                title="破位回抽需等待区间内确认",
                rule_text="首次触碰入场区视为确认不足，需等待 1H 收线确认拒绝形态后再执行。",
                category="entry",
                pinned=True,
                enabled=True,
                source="human",
            )
        )
        cfg = {
            "symbols": ["ETHUSDT"],
            "initialCapital": 5000,
            "targetProfit": {"type": "percentage", "value": 20},
            "maxLeverage": 5,
            "traderConfig": {
                "executionMode": "live",
                "entryExecutionStyle": "watcher_confirm",
                "tacticalReviewHours": 12,
                "strategicReviewDays": 7,
                "enableWebNewsForPlaybook": False,
            },
            "hardRiskPolicy": {
                "allowedSymbols": ["ETHUSDT"],
                "maxRiskPerTradePct": 1.0,
                "maxLeverage": 5.0,
            },
        }
        llm = ScriptedCIOLLM({
            "draft": {
                "revision_summary": "反抽 1437-1447 做空计划",
                "capital_plan": {"cash_reserve_pct": 45, "deployable_margin_usdt": 1500, "max_single_trade_risk_pct": 0.5},
                "strategic_view": {"bias": "bearish", "macro_narrative": "空头排列"},
                "tactical_view": {"regime": "range", "summary": "等反抽确认做空"},
                "action_plans": [
                    {
                        "symbol": "ETHUSDT",
                        "scenario_group": "ETHUSDT:short",
                        "scenario_name": "反抽阻力带做空",
                        "direction": "short",
                        "trigger_type": "pullback_zone",
                        "entry_zone_low": 1437.0,
                        "entry_zone_high": 1447.0,
                        "order_type": "market",
                        "risk_pct_equity": 0.5,
                        "requested_leverage": 2.0,
                        "stop_loss_price": 1464.0,
                        "tp1_price": 1415.0,
                        "tp2_price": 1392.0,
                        "invalidation_price": 1467.0,
                        "thesis": "反抽 4H EMA20 阻力带做空",
                    }
                ],
            },
            "confirm": [
                {
                    "decision": "wait",
                    "wait_for_timeframe_close": "1h",
                    "reason": "首次触碰 1440 尚无上影拒绝线，遵照历史纪律等待本根 1H 收盘确认",
                },
                {
                    "decision": "execute",
                    "reason": "1H 收出长上影拒绝阴线，确认受阻，立即入场做空",
                },
            ],
            "post_mortem": {},
        })
        coord = PlaybookCoordinator(
            agent_id="wait-agent",
            session_id="live:wait-agent",
            store=store,
            cio_agent=PlaybookCIOAgent(llm=llm, strategy_config=cfg),
            strategy_config=cfg,
        )
        acct = _dummy_account(equity=5000, balance=5000, peak=5000)
        t0 = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)

        # 10:00 生成计划（现价 1415，未进区）
        out0 = await coord.step(
            snapshot=SimpleNamespace(timestamp=t0, prices={"ETHUSDT": Decimal("1415")}, klines={}),
            account=acct,
            now=t0,
        )
        assert out0.replanned is True and out0.llm_calls_made == 1

        # 10:12 现价首次冲入 1440 -> 唤醒入场终审 -> 返回 wait (等到 11:00 UTC 1H 收线)
        t_touch = datetime(2026, 12, 10, 10, 12, tzinfo=timezone.utc)
        out1 = await coord.step(
            snapshot=SimpleNamespace(timestamp=t_touch, prices={"ETHUSDT": Decimal("1440")}, klines={}),
            account=acct,
            now=t_touch,
        )
        assert out1.llm_calls_made == 1
        assert out1.decisions == []
        assert any(ev["type"] == "entry_deferred" for ev in out1.events)
        # 验证入场终审确实收到了用户的置顶 entry 经验纪律
        confirm_payload = llm.payloads[-1]
        assert any("破位回抽需等待区间内确认" in ls["title"] for ls in confirm_payload["lessons_learned"])
        plan_after_wait = out1.playbook.action_plans[0]
        assert plan_after_wait.status == "watching"
        assert plan_after_wait.entry_wait_count == 1
        assert plan_after_wait.entry_defer_until == datetime(2026, 12, 10, 11, 0, tzinfo=timezone.utc)

        # 10:35 现价仍在 1442 区间内 -> 处于暂缓窗口内，必须 0 Token 静默！
        t_mid = datetime(2026, 12, 10, 10, 35, tzinfo=timezone.utc)
        out2 = await coord.step(
            snapshot=SimpleNamespace(timestamp=t_mid, prices={"ETHUSDT": Decimal("1442")}, klines={}),
            account=acct,
            now=t_mid,
        )
        assert out2.llm_calls_made == 0
        assert out2.decisions == []

        # 11:00:05 1H K线收线完毕，现价 1441 -> 自动再次唤醒入场终审 -> 批准 execute 下达空单！
        t_close = datetime(2026, 12, 10, 11, 0, 5, tzinfo=timezone.utc)
        out3 = await coord.step(
            snapshot=SimpleNamespace(timestamp=t_close, prices={"ETHUSDT": Decimal("1441")}, klines={}),
            account=acct,
            now=t_close,
        )
        assert out3.llm_calls_made == 1
        assert len(out3.decisions) == 1
        assert out3.decisions[0]["action"] == "open_short"

    asyncio.run(exercise())




def test_playbook_service_human_wakeup_trigger_crud_and_preserved_on_replan():
    """验证人工通过 PlaybookService 创建/取消唤醒哨兵，且人工未到期哨兵在 AI 重估时自动保留。"""
    from app.v1.services.playbook_service import PlaybookService
    from models.inner_models.trading_agent_model import TradingAgentModel
    from models.inner_models.user_model import UserModel

    async def exercise():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
        async with engine.begin() as conn:
            await conn.run_sync(
                lambda sync_conn: Base.metadata.create_all(
                    sync_conn,
                    tables=[
                        UserModel.__table__,
                        TradingAgentModel.__table__,
                        TraderPlaybookModel.__table__,
                        TraderDirectiveModel.__table__,
                        TraderLessonModel.__table__,
                        TraderPostMortemModel.__table__,
                    ],
                )
            )
        session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

        cfg = {"symbols": ["ETHUSDT"], "initialCapital": 5000, "targetProfit": {"type": "percentage", "value": 20}}
        store = SqlPlaybookStore(session_factory)
        t0 = datetime.now(timezone.utc)

        async with session_factory() as session:
            session.add(UserModel(id="u-trig", username="trig_user", email="t@example.com", password_hash="x"))
            session.add(TradingAgentModel(id="ag-trig", user_id="u-trig", name="Sentinel Agent", strategy_config=cfg))
            await session.commit()

        llm = ScriptedCIOLLM({
            "draft": [
                {
                    "revision_summary": "初始计划",
                    "capital_plan": {"cash_reserve_pct": 50, "deployable_margin_usdt": 1000, "max_single_trade_risk_pct": 0.5},
                    "strategic_view": {"bias": "bearish", "macro_narrative": "空头"},
                    "tactical_view": {"regime": "range", "summary": "观望"},
                    "action_plans": [],
                },
                {
                    "revision_summary": "第二次战术重估",
                    "capital_plan": {"cash_reserve_pct": 50, "deployable_margin_usdt": 1000, "max_single_trade_risk_pct": 0.5},
                    "tactical_view": {"regime": "range", "summary": "继续观望"},
                    "action_plans": [],
                    "wakeup_triggers": [
                        {"kind": "scheduled_time", "wake_after_minutes": 45, "label": "AI 45分钟后复查"}
                    ],
                },
            ],
            "confirm": {},
            "post_mortem": {},
        })
        cio = PlaybookCIOAgent(llm=llm, strategy_config=cfg)
        pb1 = await cio.draft_or_revise_playbook(
            agent_id="ag-trig",
            session_id="live:ag-trig",
            previous_playbook=None,
            snapshot=SimpleNamespace(timestamp=t0, prices={"ETHUSDT": Decimal("1410")}, klines={}),
            account=_dummy_account(equity=5000, balance=5000, peak=5000),
            capital_snapshot=compute_capital_snapshot(_dummy_account(equity=5000, balance=5000, peak=5000), cfg),
            symbols=["ETHUSDT"],
            directives=[],
            lessons=[],
            as_of=t0,
        )
        await store.save_playbook(pb1)

        svc = PlaybookService()
        async with session_factory() as session:
            ok, msg, pb_dict = await svc.create_wakeup_trigger(
                session,
                "ag-trig",
                "u-trig",
                payload={
                    "kind": "breakout_retest",
                    "purpose": "replan",
                    "symbol": "ETH/USDT",  # 自动归一化为 ETHUSDT
                    "break_direction": "below",
                    "break_level": 1395.0,
                    "retest_zone_low": 1394.0,
                    "retest_zone_high": 1400.0,
                    "expires_hours": 12,
                },
            )
            assert ok is True, msg
            assert pb_dict is not None and len(pb_dict["wakeup_triggers"]) == 1
            human_trig_id = pb_dict["wakeup_triggers"][0]["trigger_id"]
            assert pb_dict["wakeup_triggers"][0]["symbol"] == "ETHUSDT"
            assert pb_dict["wakeup_triggers"][0]["source"] == "human"

        # AI 执行新一轮战术重估：人工创建的未到期哨兵必须被完整保留，并与 AI 新哨兵合并！
        prev_loaded = await store.get_latest_playbook("live:ag-trig")
        pb2 = await cio.draft_or_revise_playbook(
            agent_id="ag-trig",
            session_id="live:ag-trig",
            previous_playbook=prev_loaded,
            snapshot=SimpleNamespace(timestamp=t0 + timedelta(minutes=10), prices={"ETHUSDT": Decimal("1409")}, klines={}),
            account=_dummy_account(equity=5000, balance=5000, peak=5000),
            capital_snapshot=compute_capital_snapshot(_dummy_account(equity=5000, balance=5000, peak=5000), cfg),
            symbols=["ETHUSDT"],
            directives=[],
            lessons=[],
            scope="tactical",
            as_of=t0 + timedelta(minutes=10),
        )
        await store.save_playbook(pb2)
        assert len(pb2.wakeup_triggers) == 2
        assert any(wt.trigger_id == human_trig_id and wt.source == "human" for wt in pb2.wakeup_triggers)
        assert any(wt.kind == "scheduled_time" and wt.source == "ai" for wt in pb2.wakeup_triggers)

        # 人工取消该哨兵
        async with session_factory() as session:
            ok_c, _, pb_after_cancel = await svc.cancel_wakeup_trigger(
                session, "ag-trig", "u-trig", trigger_id=human_trig_id
            )
            assert ok_c is True and pb_after_cancel is not None
            cancelled = next(w for w in pb_after_cancel["wakeup_triggers"] if w["trigger_id"] == human_trig_id)
            assert cancelled["status"] == "cancelled"

        await engine.dispose()

    asyncio.run(exercise())


def test_goal_profit_roadmap_stages_dynamic_prompt_and_plan_economics():
    """验证目标盈利五阶段路线图、Prompt 去小额锚定动态量级、以及单笔计划预期收益与目标贡献度核算。"""
    cfg = {
        "symbols": ["ETHUSDT"],
        "initialCapital": 5000,
        "targetProfit": {"type": "fixed", "value": 5000},
        "tradingStyle": "balanced",
        "tradingCycle": "medium_term",
        "maxPositionRatio": 30,
        "maxLeverage": 5,
    }
    policy = HardRiskPolicy.from_strategy_config(cfg)

    # 1. 筑底安全垫期 (0.3%) —— 即使已持有在仓仓位占用大量保证金，总规划仍严格收敛在低频大波段（<=8波，绝不拆成25波）
    s_found = compute_capital_snapshot(_dummy_account(equity=5015, balance=4600, peak=5015), cfg, policy)
    rm_found = s_found["goal_roadmap"]
    assert rm_found["stage"] == "foundation"
    assert rm_found["next_milestone_pct"] == 25.0
    assert rm_found["next_milestone_profit_usdt"] == 1250.0
    assert rm_found["target_margin_range_usdt"][1] > 1000.0
    assert 2 <= rm_found["planned_waves_to_goal"] <= 8
    assert rm_found["target_profit_per_wave_usdt"] >= 500.0

    open_pos = SimpleNamespace(symbol="ETHUSDT", side="short", quantity=Decimal("2.8"), margin_used=Decimal("1400"))
    s_in_pos = compute_capital_snapshot(
        _dummy_account(equity=4975, balance=3534, peak=5015, positions=[open_pos]), cfg, policy
    )
    assert 2 <= s_in_pos["goal_roadmap"]["planned_waves_to_goal"] <= 8
    assert s_in_pos["goal_roadmap"]["target_profit_per_wave_usdt"] >= 500.0

    # 验证备选情景触发失效价时，只要同标的主力挂单仍健康，不频繁触发全表重估
    from trader.playbook.schemas import TradingPlaybook

    t_now = datetime(2026, 12, 11, 8, 0, tzinfo=timezone.utc)
    dual_pb = TradingPlaybook(
        agent_id="lowfreq-1",
        session_id="live:lowfreq-1",
        version=1,
        as_of=t_now - timedelta(hours=1),
        next_tactical_review_at=t_now + timedelta(hours=4),
        next_strategic_review_at=t_now + timedelta(days=5),
        action_plans=[
            ActionPlanItem(
                symbol="ETHUSDT",
                scenario_group="ETHUSDT:main",
                scenario_name="主力反抽空单",
                direction="short",
                trigger_type="pullback_zone",
                entry_zone_low=1459.0,
                entry_zone_high=1466.0,
                risk_pct_equity=1.5,
                requested_leverage=3.0,
                stop_loss_price=1481.0,
                tp1_price=1425.0,
                tp2_price=1350.0,
                invalidation_price=1485.0,
                status="order_resting",
                resting_order_id="ord-main-1",
                resting_order_price=1462.5,
            ),
            ActionPlanItem(
                symbol="ETHUSDT",
                scenario_group="ETHUSDT:main",
                scenario_name="备选破位空单",
                direction="short",
                trigger_type="breakdown_below",
                entry_zone_low=1428.0,
                entry_zone_high=1435.0,
                risk_pct_equity=1.2,
                requested_leverage=3.0,
                stop_loss_price=1443.0,
                tp1_price=1400.0,
                tp2_price=1350.0,
                invalidation_price=1445.0,
                status="watching",
            ),
        ],
    )
    w_res = PlaybookWatcher().evaluate(
        playbook=dual_pb,
        snapshot=SimpleNamespace(timestamp=t_now, prices={"ETHUSDT": Decimal("1448.0")}, klines={}),
        account=_dummy_account(equity=5000, balance=5000, peak=5000),
        capital_snapshot=s_found,
        now=t_now,
        pending_orders=[{"order_id": "ord-main-1", "symbol": "ETHUSDT"}],
    )
    assert w_res.updated_playbook.action_plans[1].status == "invalidated"
    assert w_res.updated_playbook.action_plans[0].status == "watching"

    # 2. 主趋势推进期 (40%)
    s_acc = compute_capital_snapshot(_dummy_account(equity=7000, balance=6500, peak=7000), cfg, policy)
    assert s_acc["goal_roadmap"]["stage"] == "acceleration"
    assert s_acc["goal_roadmap"]["next_milestone_pct"] == 60.0

    # 3. 稳健推进期 (70%)
    s_steady = compute_capital_snapshot(_dummy_account(equity=8500, balance=8000, peak=8500), cfg, policy)
    assert s_steady["goal_roadmap"]["stage"] == "steady_push"
    assert s_steady["goal_roadmap"]["next_milestone_pct"] == 80.0

    # 4. 临门锁盈冲刺期 (85%，仅剩 750 U)
    s_sprint = compute_capital_snapshot(_dummy_account(equity=9250, balance=9000, peak=9250), cfg, policy)
    rm_sprint = s_sprint["goal_roadmap"]
    assert rm_sprint["stage"] == "sprint_lock"
    assert rm_sprint["next_milestone_pct"] == 100.0
    assert rm_sprint["planned_waves_to_goal"] <= 2
    assert rm_sprint["target_leverage_range"][1] < rm_found["target_leverage_range"][1]

    # 5. 已达标守盈期 (105%)
    s_done = compute_capital_snapshot(_dummy_account(equity=10250, balance=10000, peak=10250), cfg, policy)
    assert s_done["goal_roadmap"]["stage"] == "goal_achieved"
    assert s_done["goal_roadmap"]["planned_waves_to_goal"] == 0

    # 6. 回撤修复期
    s_dd = compute_capital_snapshot(_dummy_account(equity=4700, balance=4700, peak=5000), cfg, policy)
    assert s_dd["goal_roadmap"]["stage"] == "drawdown_recovery"

    # 7. 验证 CIO Prompt 消除 300.0 小额硬编码锚定，且自动核算单笔计划保证金/止损/盈利与目标贡献度
    captured_sys: List[str] = []
    captured_usr: List[Dict[str, Any]] = []

    class CaptureGoalLLM:
        model_name = "capture-goal-v1"
        api_url = "local"

        def chat_complete(self, messages, **kwargs):
            captured_sys.append(messages[0]["content"])
            captured_usr.append(json.loads(messages[1]["content"]))
            body = {
                "revision_summary": "围绕 5000 U 目标盈利布局筑底主力波段空单",
                "capital_plan": {
                    "cash_reserve_pct": 40.0,
                    "deployable_margin_usdt": 1350.0,
                    "max_single_trade_risk_pct": 2.0,
                    "goal_strategy_note": "授权保证金内主力推进 25% 里程碑",
                    "goal_roadmap_note": "首波瞄准 +150U~220U 建立首批安全垫",
                    "symbol_budgets": [{"symbol": "ETHUSDT", "max_margin_usdt": 1350.0, "max_risk_pct": 2.0}],
                },
                "strategic_view": {"bias": "bearish", "macro_narrative": "空头主趋势"},
                "tactical_view": {"regime": "trend", "summary": "反抽阻力做空吃主波段"},
                "action_plans": [
                    {
                        "symbol": "ETHUSDT",
                        "scenario_group": "ETHUSDT:goal_main",
                        "scenario_name": "反抽主力波段做空",
                        "goal_role": "筑底建安全垫",
                        "direction": "short",
                        "trigger_type": "pullback_zone",
                        "entry_zone_low": 1440.0,
                        "entry_zone_high": 1450.0,
                        "order_type": "limit",
                        "risk_pct_equity": 2.0,
                        "requested_leverage": 3.0,
                        "stop_loss_price": 1475.0,
                        "tp1_price": 1400.0,
                        "tp1_close_ratio": 0.5,
                        "move_sl_to_breakeven_on_tp1": True,
                        "tp2_price": 1345.0,
                        "invalidation_price": 1480.0,
                        "thesis": "顺主趋势吃足波段推进目标",
                    }
                ],
            }
            return ChatCompletionResult(content=json.dumps(body, ensure_ascii=False))

    async def exercise():
        cio = PlaybookCIOAgent(llm=CaptureGoalLLM(), strategy_config=cfg)
        t0 = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)
        pb = await cio.draft_or_revise_playbook(
            agent_id="goal-agent",
            session_id="live:goal-agent",
            previous_playbook=None,
            snapshot=SimpleNamespace(timestamp=t0, prices={"ETHUSDT": Decimal("1420")}, klines={}),
            account=_dummy_account(equity=5015, balance=4600, peak=5015),
            capital_snapshot=s_found,
            symbols=["ETHUSDT"],
            directives=[],
            lessons=[],
            as_of=t0,
        )
        # Prompt 里的示例 deployable_margin_usdt 必须动态放大到当前账户量级，而非写死 300.0
        assert '"deployable_margin_usdt": 300.0' not in captured_sys[0]
        assert f'"deployable_margin_usdt": {round(rm_found["target_margin_range_usdt"][1], 1)}' in captured_sys[0]
        assert captured_usr[0]["trading_cycle"] == "medium_term"
        assert captured_usr[0]["capital_snapshot"]["goal_roadmap"]["stage"] == "foundation"

        assert pb.capital_plan.goal_stage == "foundation"
        assert pb.capital_plan.next_milestone_profit_usdt == 1250.0
        assert "安全垫" in pb.capital_plan.goal_roadmap_note
        assert len(pb.action_plans) == 1
        p = pb.action_plans[0]
        assert p.goal_role == "筑底建安全垫"
        # 1350 U * 3x = 4050 U 名义仓位，入场中值 1445 -> qty ≈ 2.8027 ETH
        # 止损距离 30 -> 预计亏 ≈ 84.08 U；TP1(+45)*0.5 + TP2(+100)*0.5 = +72.5 -> 预计赚 ≈ 203.2 U (+4.06% 目标贡献)
        assert p.estimated_margin_usdt == pytest.approx(1350.0, rel=1e-2)
        assert p.estimated_risk_usdt == pytest.approx(84.08, rel=1e-2)
        assert p.estimated_profit_usdt == pytest.approx(203.2, rel=1e-2)
        assert p.goal_contribution_pct == pytest.approx(4.06, rel=1e-2)

    asyncio.run(exercise())


def test_missed_execution_live_overdue_detection_event_dedup_and_ack():
    """验证实时逾期/未挂单巡检、历史拦截事件去重落库、已读确认以及跨价跳过事件。"""
    from app.v1.services.missed_execution_service import (
        MissedExecutionService,
        map_coordinator_event_to_missed,
        record_missed_execution_event,
    )
    from models.inner_models.trader_state_model import TraderEventModel
    from models.inner_models.trading_agent_model import TradingAgentModel, TradingAgentStatus
    from models.inner_models.user_model import UserModel
    from trader.playbook.schemas import TradingPlaybook, WakeupTrigger

    async def exercise():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
        async with engine.begin() as conn:
            await conn.run_sync(
                lambda sync_conn: Base.metadata.create_all(
                    sync_conn,
                    tables=[
                        UserModel.__table__,
                        TradingAgentModel.__table__,
                        TraderPlaybookModel.__table__,
                        TraderEventModel.__table__,
                    ],
                )
            )
        session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

        now_utc = datetime.now(timezone.utc)
        cfg = {
            "symbols": ["ETHUSDT"],
            "initialCapital": 5000,
            "targetProfit": {"type": "fixed", "value": 5000},
            "traderConfig": {"entryExecutionStyle": "resting_limit", "executionMode": "live"},
        }
        pb = TradingPlaybook(
            agent_id="ag-missed",
            session_id="live:ag-missed",
            version=12,
            as_of=now_utc - timedelta(hours=6),
            next_tactical_review_at=now_utc - timedelta(hours=2, minutes=30),  # 08:00 已逾期 2h30m
            next_strategic_review_at=now_utc + timedelta(days=3),
            action_plans=[
                ActionPlanItem(
                    symbol="ETHUSDT",
                    scenario_group="ETHUSDT:short",
                    scenario_name="反抽阻力做空",
                    direction="short",
                    trigger_type="pullback_zone",
                    entry_zone_low=1440.0,
                    entry_zone_high=1450.0,
                    risk_pct_equity=1.0,
                    requested_leverage=2.0,
                    stop_loss_price=1470.0,
                    tp1_price=1400.0,
                    tp2_price=1350.0,
                    invalidation_price=1475.0,
                    created_at=now_utc - timedelta(minutes=30),
                    status="watching",
                )
            ],
            wakeup_triggers=[
                WakeupTrigger(
                    kind="scheduled_time",
                    purpose="replan",
                    label="10:10 定时复查",
                    wake_at=now_utc - timedelta(minutes=20),
                    status="watching",
                    created_at=now_utc - timedelta(hours=1),
                )
            ],
        )

        async with session_factory() as session:
            session.add(UserModel(id="u-m1", username="m_user", email="m@example.com", password_hash="x"))
            session.add(
                TradingAgentModel(
                    id="ag-missed",
                    user_id="u-m1",
                    name="Missed Test Agent",
                    status=TradingAgentStatus.STOPPED,
                    strategy_config=cfg,
                )
            )
            session.add(
                TraderPlaybookModel(
                    playbook_id=pb.playbook_id,
                    agent_id="ag-missed",
                    session_id="live:ag-missed",
                    version=pb.version,
                    as_of=pb.as_of.replace(tzinfo=None),
                    playbook_json=pb.model_dump(mode="json"),
                )
            )
            # 同一风控拦截事件 30 分钟内重复上报两次 -> 去重仅写入 1 条
            mapped = map_coordinator_event_to_missed(
                {
                    "type": "entry_risk_rejected",
                    "symbol": "ETHUSDT",
                    "plan_id": pb.action_plans[0].plan_id,
                    "reason": "超出最大保证金使用率 30%",
                },
                now_utc=now_utc - timedelta(minutes=5),
            )
            assert mapped is not None
            id1 = await record_missed_execution_event(
                session, agent_id="ag-missed", occurred_at=now_utc - timedelta(minutes=5), **mapped
            )
            id2 = await record_missed_execution_event(
                session, agent_id="ag-missed", occurred_at=now_utc - timedelta(minutes=2), **mapped
            )
            assert id1 is not None and id2 is None
            await session.commit()

            svc = MissedExecutionService()
            found, data = await svc.list_missed_executions(session, "ag-missed", "u-m1", now_utc=now_utc)
            assert found is True
            items = data["items"]
            summary = data["summary"]
            # 2 条实时未落地（战术重估逾期 + 定时哨兵逾期）+ 1 条去重后的历史触价入场风控拦截
            assert summary["total"] == 3
            assert summary["unreadAlertCount"] == 3
            assert summary["overdueCount"] == 2
            assert summary["blockedCount"] == 1
            titles = [it["title"] for it in items]
            assert any("定时战术重估已逾期" in t for t in titles)
            assert any("定时唤醒哨兵已逾期" in t for t in titles)
            assert any("触价入场被风控硬拦截" in t for t in titles)

            # 全部标为已读后，未读数归零
            ok_ack, _, updated = await svc.acknowledge_missed_executions(
                session, "ag-missed", "u-m1", ack_all=True
            )
            assert ok_ack is True and updated == 3
            _, data_after = await svc.list_missed_executions(session, "ag-missed", "u-m1", now_utc=now_utc)
            assert data_after["summary"]["unreadTotal"] == 0
            assert data_after["summary"]["unreadAlertCount"] == 0

        await engine.dispose()

    asyncio.run(exercise())


def test_scale_in_schema_validation_and_inverse_pyramid_ordering():
    # 1. 严禁浮亏补仓：做空滚仓触发价高于入场下沿直接校验失败
    with pytest.raises(ValueError, match="严禁浮亏补仓"):
        ActionPlanItem(
            symbol="ETHUSDT",
            direction="short",
            entry_zone_low=1695.0,
            entry_zone_high=1715.0,
            risk_pct_equity=15.0,
            requested_leverage=5.0,
            stop_loss_price=1782.0,
            tp1_price=1308.0,
            tp2_price=1276.0,
            tp3_price=1252.0,
            invalidation_price=1782.0,
            scale_in_steps=[
                ScaleInStep(trigger_price=1730.0, size_ratio_to_initial=0.75, trailing_stop_loss_price=1750.0)
            ],
        )

    # 2. 合法做空三阶滚仓 + 三梯队止盈：自动按从高到低排序并编号 step_index=1, 2
    plan = ActionPlanItem(
        symbol="ETHUSDT",
        direction="short",
        entry_zone_low=1695.0,
        entry_zone_high=1715.0,
        risk_pct_equity=15.4,
        requested_leverage=5.0,
        stop_loss_price=1782.0,
        tp1_price=1308.0,
        tp1_close_ratio=0.30,
        tp2_price=1276.0,
        tp2_close_ratio=0.50,
        tp3_price=1252.0,
        invalidation_price=1782.0,
        scale_in_steps=[
            ScaleInStep(trigger_price=1395.0, size_ratio_to_initial=0.625, trailing_stop_loss_price=1485.0),
            ScaleInStep(trigger_price=1575.0, size_ratio_to_initial=0.875, trailing_stop_loss_price=1635.0),
        ],
    )
    assert [s.trigger_price for s in plan.scale_in_steps] == [1575.0, 1395.0]
    assert [s.step_index for s in plan.scale_in_steps] == [1, 2]


def test_native_floating_profit_pyramiding_eth_short_full_lifecycle():
    """端到端验证 ETH 4,000U -> 10,000U 三阶倒金字塔浮盈滚仓 + 零本金风险移损 + 三梯队止盈全闭环。"""
    from backtest.virtual_account import VirtualAccount

    async def exercise():
        store = InMemoryPlaybookStore()
        cfg = {
            "symbols": ["ETHUSDT"],
            "initialCapital": 4000,
            "targetProfit": {"type": "fixed", "value": 6000},
            "maxLeverage": 8,
            "maxPositionRatio": 90,
            "traderConfig": {
                "executionMode": "live",
                "tacticalReviewHours": 72,
                "strategicReviewDays": 14,
                "enableMacroCalendarGuard": False,
                "enableWebNewsForPlaybook": False,
            },
            "hardRiskPolicy": {
                "allowedSymbols": ["ETHUSDT"],
                "maxRiskPerTradePct": 16.0,
                "maxPortfolioRiskPct": 20.0,
                "maxDrawdownPct": 25.0,
                "maxMarginUsagePct": 90.0,
                "maxLeverage": 8.0,
            },
        }
        llm = ScriptedCIOLLM({
            "draft": {
                "revision_summary": "ETH 1695-1715 三阶倒金字塔浮盈滚仓做空计划",
                "capital_plan": {
                    "cash_reserve_pct": 10.0,
                    "deployable_margin_usdt": 3600.0,
                    "max_single_trade_risk_pct": 15.4,
                    "symbol_budgets": [{"symbol": "ETHUSDT", "max_margin_usdt": 3600.0, "max_risk_pct": 15.4}],
                },
                "strategic_view": {
                    "bias": "bearish",
                    "macro_narrative": "高利率压制，反弹 1705 日线 EMA50 遇阻做空",
                    "falsification_price": 1850.0,
                    "exhaustion_zone_low": 1150.0,
                    "exhaustion_zone_high": 1220.0,
                    "key_supports": [1302.0, 1242.0],
                    "key_resistances": [1703.0, 1782.0],
                },
                "tactical_view": {"regime": "trend", "summary": "1695-1715 空单三阶滚仓"},
                "action_plans": [
                    {
                        "symbol": "ETHUSDT",
                        "scenario_group": "ETHUSDT:roll_short",
                        "scenario_name": "ETH三阶倒金字塔做空滚仓",
                        "direction": "short",
                        "trigger_type": "pullback_zone",
                        "entry_zone_low": 1695.0,
                        "entry_zone_high": 1715.0,
                        "order_type": "market",
                        "risk_pct_equity": 15.4,
                        "requested_leverage": 8.0,
                        "stop_loss_price": 1782.0,
                        "tp1_price": 1308.0,
                        "tp1_close_ratio": 0.30,
                        "move_sl_to_breakeven_on_tp1": True,
                        "tp2_price": 1276.0,
                        "tp2_close_ratio": 0.50,
                        "tp3_price": 1252.0,
                        "invalidation_price": 1782.0,
                        "expires_hours": 168,
                        "scale_in_steps": [
                            {
                                "trigger_price": 1575.0,
                                "size_ratio_to_initial": 0.875,
                                "trailing_stop_loss_price": 1635.0,
                                "min_floating_profit_pct": 3.0,
                                "require_confirmation": False,
                                "note": "一滚：跌破 4H EMA200 1583 入真空区",
                            },
                            {
                                "trigger_price": 1395.0,
                                "size_ratio_to_initial": 0.625,
                                "trailing_stop_loss_price": 1485.0,
                                "min_floating_profit_pct": 5.0,
                                "require_confirmation": False,
                                "note": "二滚：击穿 POC 与 1401 三重底",
                            },
                        ],
                    }
                ],
                "wakeup_triggers": [],
            },
            "confirm": {"decision": "execute", "reason": "触达 1705 供给区，执行首仓"},
            "post_mortem": {"discipline_score": 5, "plan_adherence": "followed", "summary": "完美执行滚仓"},
        })

        cio = PlaybookCIOAgent(llm=llm, strategy_config=cfg)
        coord = PlaybookCoordinator(
            agent_id="ag-eth-roll",
            session_id="sess-eth-roll",
            store=store,
            cio_agent=cio,
            strategy_config=cfg,
        )
        account = VirtualAccount(
            initial_capital=Decimal("4000"),
            maker_fee=Decimal("0.04"),
            taker_fee=Decimal("0.04"),
            slippage=Decimal("0"),
            leverage=Decimal("5"),
        )
        t0 = datetime(2026, 12, 23, 1, 0, tzinfo=timezone.utc)

        def _snap(px: float, ts: datetime):
            account.update_positions_pnl({"ETHUSDT": Decimal(str(px))})
            return SimpleNamespace(
                timestamp=ts,
                prices={"ETHUSDT": Decimal(str(px))},
                klines={"ETHUSDT": [_bar(ts, px, px, px, px)]},
                multi_tf_klines={},
                current_bars={"ETHUSDT": _bar(ts, px, px, px, px)},
            )

        # 1) 制定初始计划（1500 观望）
        out0 = await coord.step(snapshot=_snap(1500.0, t0), account=account, now=t0)
        assert out0.replanned is True
        assert len(out0.playbook.action_plans[0].scale_in_steps) == 2

        # 2) 反弹触达 1705 -> 首仓开空 (~8 ETH @ 1705, SL=1782)
        t1 = t0 + timedelta(hours=1)
        out1 = await coord.step(snapshot=_snap(1705.0, t1), account=account, now=t1)
        assert len(out1.decisions) == 1
        d1 = out1.decisions[0]
        assert d1["action"] == "open_short"
        assert 7.8 <= d1["quantity"] <= 8.2
        trade1 = account.open_short("ETHUSDT", Decimal(str(d1["quantity"])), Decimal("1705"), t1, leverage=Decimal("8"))
        assert trade1 is not None
        account.get_position("ETHUSDT").trade_plan = d1["trade_plan"]
        await coord.mark_plan_filled(
            plan_id=d1["plan_id"],
            entry_price=1705.0,
            entry_quantity=float(trade1.quantity),
            as_of=t1,
        )

        # 3) 逆势浮亏到 1740 -> 严禁滚仓（0 decisions, 0 LLM calls）
        t2 = t1 + timedelta(hours=1)
        out2 = await coord.step(snapshot=_snap(1740.0, t2), account=account, now=t2)
        assert out2.decisions == []
        assert out2.llm_calls_made == 0

        # 4) 跌至 1575 -> 自动触发第 1 阶浮盈滚仓（add_short +7 ETH，SL 收紧至 <= 1635，零本金风险，0 LLM calls）
        t3 = t2 + timedelta(hours=2)
        out3 = await coord.step(snapshot=_snap(1575.0, t3), account=account, now=t3)
        assert out3.llm_calls_made == 0
        assert len(out3.decisions) == 1
        d_roll1 = out3.decisions[0]
        assert d_roll1["action"] == "add_short"
        assert d_roll1["execution_role"] == "playbook_scale_in"
        assert 6.8 <= d_roll1["quantity"] <= 7.2
        assert d_roll1["stop_loss_price"] <= 1635.0
        trade_r1 = account.open_short("ETHUSDT", Decimal(str(d_roll1["quantity"])), Decimal("1575"), t3, leverage=Decimal("8"))
        assert trade_r1 is not None
        pos_r1 = account.get_position("ETHUSDT")
        pos_r1.trade_plan = d_roll1["trade_plan"]
        pb_after_r1 = await coord.mark_scale_in_filled(
            plan_id=d_roll1["plan_id"],
            step_id=d_roll1["scale_in_step_id"],
            fill_price=1575.0,
            fill_quantity=float(trade_r1.quantity),
            new_avg_entry_price=float(pos_r1.entry_price),
            new_total_quantity=float(pos_r1.quantity),
            applied_stop_loss=d_roll1["stop_loss_price"],
            as_of=t3,
        )
        p_r1 = pb_after_r1.action_plans[0]
        assert p_r1.scale_in_count == 1
        assert p_r1.breakeven_moved is True
        assert p_r1.current_stop_loss < p_r1.entry_price  # 零本金风险锁仓验证

        # 5) 砸穿 POC 至 1395 -> 自动触发第 2 阶浮盈滚仓（add_short +5 ETH，SL 压至 <= 1485）
        t4 = t3 + timedelta(hours=2)
        out4 = await coord.step(snapshot=_snap(1395.0, t4), account=account, now=t4)
        assert out4.llm_calls_made == 0
        assert len(out4.decisions) == 1
        d_roll2 = out4.decisions[0]
        assert d_roll2["action"] == "add_short"
        assert 4.8 <= d_roll2["quantity"] <= 5.2
        assert d_roll2["stop_loss_price"] <= 1485.0
        trade_r2 = account.open_short("ETHUSDT", Decimal(str(d_roll2["quantity"])), Decimal("1395"), t4, leverage=Decimal("8"))
        assert trade_r2 is not None
        pos_r2 = account.get_position("ETHUSDT")
        pos_r2.trade_plan = d_roll2["trade_plan"]
        pb_after_r2 = await coord.mark_scale_in_filled(
            plan_id=d_roll2["plan_id"],
            step_id=d_roll2["scale_in_step_id"],
            fill_price=1395.0,
            fill_quantity=float(trade_r2.quantity),
            new_avg_entry_price=float(pos_r2.entry_price),
            new_total_quantity=float(pos_r2.quantity),
            applied_stop_loss=d_roll2["stop_loss_price"],
            as_of=t4,
        )
        p_r2 = pb_after_r2.action_plans[0]
        assert p_r2.scale_in_count == 2
        assert 19.5 <= p_r2.entry_quantity <= 20.5
        assert p_r2.current_stop_loss <= 1485.0

        # 6) 触及 TP1 (1308) -> 减仓 30%，且严禁把已锁利润止损 1485 放松回均价保本位！
        t5 = t4 + timedelta(hours=2)
        out5 = await coord.step(snapshot=_snap(1308.0, t5), account=account, now=t5)
        tp1_dec = next((d for d in out5.decisions if d.get("action") == "reduce_short"), None)
        assert tp1_dec is not None
        assert tp1_dec["breakeven_sl_price"] <= 1485.0  # 绝不放松已锁利润止损
        account.close_short("ETHUSDT", Decimal(str(tp1_dec["quantity"])), Decimal("1308"), t5)

        # 7) 触及 TP2 (1276) -> 减余仓 50%，并保留尾仓冲刺 TP3 (1252)
        t6 = t5 + timedelta(hours=1)
        out6 = await coord.step(snapshot=_snap(1276.0, t6), account=account, now=t6)
        tp2_dec = next((d for d in out6.decisions if d.get("action") == "reduce_short"), None)
        assert tp2_dec is not None
        assert tp2_dec["tp2_price"] == 1252.0
        account.close_short("ETHUSDT", Decimal(str(tp2_dec["quantity"])), Decimal("1276"), t6)

        # 8) 触及 TP3 (1252) -> 终极全平，净值突破 9,900+ USDT（达标 10,000U 级别）
        t7 = t6 + timedelta(hours=1)
        out7 = await coord.step(snapshot=_snap(1252.0, t7), account=account, now=t7)
        tp3_dec = next((d for d in out7.decisions if d.get("action") == "close_short"), None)
        assert tp3_dec is not None
        account.close_short("ETHUSDT", Decimal(str(tp3_dec["quantity"])), Decimal("1252"), t7)
        assert account.get_position("ETHUSDT") is None
        assert float(account.equity) >= 9900.0

    asyncio.run(exercise())


def test_scale_in_skipped_inside_exhaustion_zone():
    """战略末端衰竭区内严禁继续滚仓追尾单，Watcher 自动标记 skipped。"""
    watcher = PlaybookWatcher()
    now = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
    plan = ActionPlanItem(
        symbol="ETHUSDT",
        direction="short",
        entry_zone_low=1695.0,
        entry_zone_high=1715.0,
        risk_pct_equity=10.0,
        requested_leverage=5.0,
        stop_loss_price=1782.0,
        tp1_price=1250.0,
        invalidation_price=1782.0,
        status="in_position",
        entry_price=1705.0,
        entry_quantity=8.0,
        initial_entry_quantity=8.0,
        current_stop_loss=1782.0,
        scale_in_steps=[
            ScaleInStep(trigger_price=1350.0, size_ratio_to_initial=0.5, trailing_stop_loss_price=1500.0)
        ],
    )
    from trader.playbook.schemas import StrategicHorizonView, TradingPlaybook

    pb = TradingPlaybook(
        agent_id="ag-ex",
        session_id="s-ex",
        strategic_view=StrategicHorizonView(
            bias="bearish",
            exhaustion_zone_low=1280.0,
            exhaustion_zone_high=1380.0,
        ),
        action_plans=[plan],
        as_of=now,
        next_tactical_review_at=now + timedelta(hours=12),
        next_strategic_review_at=now + timedelta(days=7),
    )
    pos = SimpleNamespace(symbol="ETHUSDT", side="short", quantity=Decimal("8"), entry_price=Decimal("1705"), unrealized_pnl=Decimal("2840"), raw={})
    acc = _dummy_account(equity=6840.0, balance=5000.0, peak=6840.0, positions=[pos])
    snap = SimpleNamespace(timestamp=now, prices={"ETHUSDT": Decimal("1340")}, current_bars={})
    res = watcher.evaluate(
        playbook=pb,
        snapshot=snap,
        account=acc,
        capital_snapshot={"capital_posture": "normal_accumulation", "goal_progress_pct": 40.0},
        now=now,
    )
    assert res.scale_in_triggers == []
    assert res.updated_playbook.action_plans[0].scale_in_steps[0].status == "skipped"
    assert "衰竭区" in (res.updated_playbook.action_plans[0].scale_in_steps[0].status_reason or "")


def test_live_executor_add_short_updates_combined_sl_and_prevents_be_loosening():
    """验证实盘执行器处理 add_short 滚仓时，按交易所合并总仓位重挂更紧止损并锁死 breakeven_moved=True。"""

    async def exercise():
        agent = SimpleNamespace(
            id="ag-live-roll",
            user_id="u-live-roll",
            strategy_config={
                "symbols": ["ETHUSDT"],
                "marginMode": "cross",
                "initialCapital": 4000,
                "maxLeverage": 5,
                "maxPositionRatio": 90,
                "hardRiskPolicy": {
                    "allowedSymbols": ["ETHUSDT"],
                    "maxRiskPerTradePct": 15.0,
                    "maxPortfolioRiskPct": 20.0,
                    "maxDrawdownPct": 25.0,
                    "maxMarginUsagePct": 90.0,
                    "maxLeverage": 5.0,
                },
            },
        )
        adapter = SimpleNamespace(
            get_swap_positions=AsyncMock(
                return_value=[
                    SimpleNamespace(
                        symbol="ETHUSDT",
                        side="short",
                        contracts=Decimal("150"),  # 15 ETH (0.1 ETH/张)
                        base_quantity=Decimal("15"),
                        entry_price=Decimal("1644.33"),
                        mgn_mode="cross",
                    )
                ]
            ),
            replace_protective_algo_orders=AsyncMock(
                return_value=SimpleNamespace(
                    algo_id="algo-new-1635",
                    algo_cl_ord_id="cl-new-1635",
                    stop_loss_price=Decimal("1635"),
                    take_profit_price=Decimal("1252"),
                    to_dict=lambda: {
                        "algo_id": "algo-new-1635",
                        "stop_loss_price": 1635.0,
                        "take_profit_price": 1252.0,
                    },
                )
            ),
            cancel_all_algo_orders=AsyncMock(return_value=[]),
        )
        exchange_acc = SimpleNamespace(exchange="okx")
        executor = LiveTradingExecutor(agent, exchange_acc, is_sandbox=True, adapter=adapter)
        executor._positions_meta["ETHUSDT:short"] = {
            "symbol": "ETHUSDT",
            "side": "short",
            "stop_loss_price": 1782.0,
            "algo_id": "algo-old-1782",
            "algo_ids": ["algo-old-1782"],
        }
        executor.load_runtime_state = AsyncMock()
        executor.save_runtime_state = AsyncMock()
        executor._record_execution_event = AsyncMock()
        executor._execute_swap_order = AsyncMock(
            return_value=SwapOrderExecutionResult(
                status="filled",
                order_id="ord-add-1",
                cl_ord_id="cl-add-1",
                symbol="ETHUSDT",
                inst_id="ETH-USDT-SWAP",
                contracts=Decimal("70"),
                base_quantity=Decimal("7"),
                avg_price=Decimal("1575"),
                raw={},
            )
        )

        from app.v1.services import live_trading_executor as lte_mod

        orig_create_op = lte_mod.create_agent_operation
        lte_mod.create_agent_operation = AsyncMock()
        try:
            snapshot = LiveAccountSnapshot(
                timestamp=datetime.now(timezone.utc),
                equity=Decimal("5040"),
                available_balance=Decimal("2312"),
                peak_equity=Decimal("5040"),
                prices={"ETHUSDT": Decimal("1575")},
                positions=[
                    {
                        "symbol": "ETHUSDT",
                        "instId": "ETH-USDT-SWAP",
                        "side": "short",
                        "quantity": "8.0",
                        "contracts": "80",
                        "avgPx": "1705.0",
                        "margin": "2728.0",
                        "lever": "5.0",
                        "upl": "1040.0",
                        "trade_plan": {"stop_loss_price": 1782.0},
                    }
                ],
                pending_orders=[],
            )

            decision = {
                "action": "add_short",
                "symbol": "ETHUSDT",
                "quantity": 7.0,
                "order_type": "market",
                "leverage": 5.0,
                "requested_leverage": 5.0,
                "stop_loss_price": 1635.0,
                "take_profit_price": 1252.0,
                "execution_role": "playbook_scale_in",
                "scale_in_step_id": "si_test_1",
                "plan_id": "pl_eth_roll",
                "reason": "一滚加空 7 ETH 并锁止损 1635",
                "trade_plan": {
                    "plan_id": "pl_eth_roll",
                    "stop_loss_price": 1635.0,
                    "take_profit_price": 1252.0,
                    "tp1_price": 1308.0,
                    "tp2_price": 1276.0,
                    "tp3_price": 1252.0,
                    "tp1_close_ratio": 0.30,
                    "move_sl_to_breakeven_on_tp1": True,
                },
            }

            ok, err, res = await executor.execute_decision(
                session=AsyncMock(),
                decision=decision,
                account_snapshot=snapshot,
            )

            assert ok is True, f"add_short failed: {err}"
            assert res is not None
            assert res["positionAvgPx"] == 1644.33
            assert res["positionTotalQty"] == 15.0
            # 必须按合并后的全仓 150 张（15 ETH）重挂保护性止损，并撤销旧止损 algo-old-1782
            adapter.replace_protective_algo_orders.assert_awaited_once()
            call_kwargs = adapter.replace_protective_algo_orders.call_args.kwargs
            assert call_kwargs["contracts"] == Decimal("150")
            assert call_kwargs["stop_loss_price"] == Decimal("1635")
            assert call_kwargs["take_profit_price"] == Decimal("1252")
            assert call_kwargs["old_algo_ids"] == ["algo-old-1782"]
            # 止损 1635 已优于合并均价保本线 (1644.33 * 0.9988 = 1642.36)，必须锁定 breakeven_moved=True 防后续放松
            meta = executor._positions_meta["ETHUSDT:short"]
            assert meta["breakeven_moved"] is True
            assert meta["stop_loss_price"] == 1635.0
        finally:
            lte_mod.create_agent_operation = orig_create_op

    asyncio.run(exercise())


def test_position_guard_injects_protective_orders_and_strips_resting_order_id():
    """验证 position_guard 复核会注入真实交易所保护单状态，并剥离易误导的 resting_order_id 字段。"""
    from trader.playbook.schemas import ActionPlanItem, TradingPlaybook, WakeupTrigger

    captured: list[dict] = []

    class CapturingGuardLLM:
        def chat_complete(self, messages, **kwargs):
            from core.llm.base.base_llm import ChatCompletionResult

            captured.append({"messages": messages})
            return ChatCompletionResult(
                content=json.dumps({"decision": "hold", "reason": "交易所硬止损已生效，继续持有"}, ensure_ascii=False),
                error=None,
            )

    async def exercise():
        cio = PlaybookCIOAgent(llm=CapturingGuardLLM(), strategy_config={"symbols": ["ETHUSDT"]})
        plan = ActionPlanItem(
            symbol="ETHUSDT",
            scenario_group="ETHUSDT:long",
            scenario_name="回踩支撑做多",
            direction="long",
            entry_zone_low=1498.0,
            entry_zone_high=1506.0,
            risk_pct_equity=0.5,
            requested_leverage=3.0,
            stop_loss_price=1487.5,
            tp1_price=1530.0,
            tp2_price=1560.0,
            invalidation_price=1487.5,
            status="in_position",
            resting_order_id=None,
        )
        position = SimpleNamespace(
            symbol="ETHUSDT",
            side="long",
            quantity=Decimal("4.29"),
            entry_price=Decimal("1504.8"),
            mark_price=Decimal("1491.0"),
            unrealized_pnl=Decimal("-59.2"),
            leverage=3,
            trade_plan={
                "stop_loss_price": 1487.5,
                "take_profit_price": 1560.0,
                "tp1_price": 1530.0,
                "tp2_price": 1560.0,
                "algo_id": "algo-sl-1",
                "algo_ids": ["algo-sl-1", "algo-tp-1"],
                "native_split_tp": True,
                "tp1_natively_filled": False,
                "breakeven_moved": False,
            },
        )
        trig = WakeupTrigger(
            symbol="ETHUSDT",
            kind="price_cross",
            purpose="position_guard",
            label="跌破结构防守线检查",
            direction="below",
            target_price=1492.0,
            triggered_reason="价格跌破 1492",
        )
        pb = TradingPlaybook(agent_id="a1", session_id="live:a1", version=1)
        snap = SimpleNamespace(timestamp=datetime(2026, 12, 23, 1, 0, tzinfo=timezone.utc), prices={"ETHUSDT": Decimal("1491.0")}, klines={})
        res = await cio.review_active_position(
            trigger=trig,
            plan=plan,
            position=position,
            playbook=pb,
            snapshot=snap,
            account=_dummy_account(),
            capital_snapshot={"current_equity_usdt": 5000.0},
            directives=[],
            lessons=[],
        )
        assert res.decision == "hold"
        assert len(captured) == 1
        sys_msg = captured[0]["messages"][0]["content"]
        user_payload = json.loads(captured[0]["messages"][1]["content"])
        assert "protective_orders" in sys_msg
        prot = user_payload["position"]["protective_orders"]
        assert prot["has_exchange_protective_stop"] is True
        assert prot["stop_loss_price"] == 1487.5
        assert prot["algo_id"] == "algo-sl-1"
        assert prot["algo_ids"] == ["algo-sl-1", "algo-tp-1"]
        assert prot["native_split_tp"] is True
        assert "resting_order_id" not in user_payload["linked_plan"]
        assert "resting_order_price" not in user_payload["linked_plan"]

    asyncio.run(exercise())


def test_entry_adjust_widening_sl_synchronizes_invalidation_price():
    """验证入场终审 adjust 放宽硬止损时，同步更新 invalidation_price，避免旧失效价卡在更窄处过早触发 position_guard。"""
    from trader.playbook.watcher import PlaybookWatcher

    async def exercise():
        store = InMemoryPlaybookStore()
        cfg = {
            "symbols": ["ETHUSDT"],
            "initialCapital": 5000,
            "targetProfit": {"type": "percentage", "value": 20},
            "maxLeverage": 5,
            "traderConfig": {
                "executionMode": "live",
                "entryExecutionStyle": "watcher_confirm",
                "tacticalReviewHours": 12,
                "strategicReviewDays": 7,
                "enableWebNewsForPlaybook": False,
            },
            "hardRiskPolicy": {
                "allowedSymbols": ["ETHUSDT"],
                "maxRiskPerTradePct": 1.0,
                "maxLeverage": 5.0,
            },
        }
        llm = ScriptedCIOLLM({
            "draft": {
                "revision_summary": "回踩 1498-1506 做多",
                "capital_plan": {"cash_reserve_pct": 40, "deployable_margin_usdt": 2000, "max_single_trade_risk_pct": 0.8},
                "strategic_view": {"bias": "bullish", "macro_narrative": "多头结构"},
                "tactical_view": {"regime": "trend_up", "summary": "回踩支撑做多"},
                "action_plans": [
                    {
                        "symbol": "ETHUSDT",
                        "scenario_group": "ETHUSDT:long",
                        "scenario_name": "回踩支撑做多",
                        "direction": "long",
                        "trigger_type": "pullback_zone",
                        "entry_zone_low": 1498.0,
                        "entry_zone_high": 1506.0,
                        "order_type": "market",
                        "risk_pct_equity": 0.8,
                        "requested_leverage": 3.0,
                        "stop_loss_price": 1492.0,
                        "tp1_price": 1530.0,
                        "tp2_price": 1560.0,
                        "invalidation_price": 1492.0,
                        "thesis": "回踩 1500 支撑做多",
                    }
                ],
            },
            "confirm": [
                {
                    "decision": "adjust",
                    "adjusted_stop_loss_price": 1487.5,
                    "reason": "放宽止损至 1487.5 防 1490 插针洗盘",
                }
            ],
            "post_mortem": {},
        })
        coord = PlaybookCoordinator(
            agent_id="adj-sl-agent",
            session_id="live:adj-sl-agent",
            store=store,
            cio_agent=PlaybookCIOAgent(llm=llm, strategy_config=cfg),
            strategy_config=cfg,
        )
        acct = _dummy_account(equity=5000, balance=5000, peak=5000)
        t0 = datetime(2026, 12, 23, 1, 0, tzinfo=timezone.utc)

        # 1) 生成初始计划（SL=1492, invalidation=1492）
        await coord.step(
            snapshot=SimpleNamespace(timestamp=t0, prices={"ETHUSDT": Decimal("1520")}, klines={}),
            account=acct,
            now=t0,
        )
        # 2) 价格回踩至 1504.8 触发终审 -> adjust 放宽止损至 1487.5
        t1 = t0 + timedelta(minutes=10)
        out1 = await coord.step(
            snapshot=SimpleNamespace(timestamp=t1, prices={"ETHUSDT": Decimal("1504.8")}, klines={}),
            account=acct,
            now=t1,
        )
        assert len(out1.decisions) == 1
        assert float(out1.decisions[0]["stop_loss_price"]) == 1487.5

        pb = await store.get_latest_playbook("live:adj-sl-agent")
        assert pb is not None
        plan = pb.action_plans[0]
        assert plan.stop_loss_price == 1487.5
        assert plan.invalidation_price == 1487.5

        # 3) 模拟已持仓，价格跌至 1490（低于旧失效价 1492，但高于新止损/失效价 1487.5）-> 不得误触 position_guard
        plan.status = "in_position"
        plan.entry_price = 1504.8
        plan.entry_time = t1
        pos_acct = _dummy_account(
            equity=4940,
            balance=4940,
            peak=5000,
            positions=[
                SimpleNamespace(
                    symbol="ETHUSDT",
                    side="long",
                    quantity=Decimal("4.0"),
                    entry_price=Decimal("1504.8"),
                    mark_price=Decimal("1490.0"),
                    unrealized_pnl=Decimal("-59.2"),
                    leverage=3,
                )
            ],
        )
        watcher = PlaybookWatcher()
        w_res = watcher.evaluate(
            playbook=pb,
            snapshot=SimpleNamespace(timestamp=t1 + timedelta(minutes=20), prices={"ETHUSDT": Decimal("1490.0")}, klines={}),
            account=pos_acct,
            capital_snapshot={"capital_posture": "normal_accumulation", "goal_progress_pct": 0.0},
            now=t1 + timedelta(minutes=20),
            trader_config=cfg["traderConfig"],
        )
        assert w_res.position_guard_triggers == []

    asyncio.run(exercise())


def test_post_mortem_execution_legs_and_recent_performance_feedback_closed_loop():
    """验证平仓复盘传入真实分笔明细，且下一轮规划自动注入近绩连损与多空抽风反馈闭环。"""
    from trader.playbook.schemas import ActionPlanItem, TradePostMortem, TradingPlaybook

    captured_draft_payloads: list[dict] = []
    captured_pm_payloads: list[dict] = []

    class CapturingLoopLLM:
        def chat_complete(self, messages, **kwargs):
            from core.llm.base.base_llm import ChatCompletionResult

            sys_text = messages[0]["content"]
            payload = json.loads(messages[1]["content"])
            if "复盘官" in sys_text:
                captured_pm_payloads.append(payload)
                return ChatCompletionResult(
                    content=json.dumps({
                        "discipline_score": 4,
                        "plan_adherence": "followed",
                        "summary": "分批止盈后余仓止损",
                        "what_went_well": ["按计划分批止盈"],
                        "what_went_wrong": [],
                        "improvement_action": "继续保持",
                        "lesson_updates": [],
                    }, ensure_ascii=False),
                    error=None,
                )
            captured_draft_payloads.append(payload)
            return ChatCompletionResult(
                content=json.dumps({
                    "revision_summary": "连损降温观望",
                    "capital_plan": {"cash_reserve_pct": 70, "deployable_margin_usdt": 1000, "max_single_trade_risk_pct": 0.5},
                    "strategic_view": {"bias": "neutral", "macro_narrative": "震荡区间"},
                    "tactical_view": {"regime": "range", "summary": "连损后暂停频繁开单"},
                    "action_plans": [],
                    "wakeup_triggers": [],
                }, ensure_ascii=False),
                error=None,
            )

    async def exercise():
        store = InMemoryPlaybookStore()
        t_base = datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc)
        # 写入 3 笔连续亏损（含多空双向抽风）
        for idx, (side, pnl) in enumerate([("long", -30.0), ("short", -45.0), ("long", -40.0)]):
            await store.save_post_mortem(
                TradePostMortem(
                    agent_id="loop-agent",
                    session_id="live:loop-agent",
                    playbook_id="pb-old",
                    playbook_version=idx + 1,
                    action_plan_id=f"p-{idx}",
                    symbol="ETHUSDT",
                    side=side,
                    planned_entry=1500.0,
                    actual_entry=1501.0,
                    planned_sl=1485.0 if side == "long" else 1515.0,
                    exit_price=1485.0 if side == "long" else 1515.0,
                    realized_pnl=pnl,
                    return_pct=-2.0,
                    holding_hours=1.5,
                    discipline_score=3,
                    plan_adherence="followed",
                    outcome="loss",
                    summary=f"第 {idx + 1} 笔 {side} 震荡打损",
                    improvement_action="等待 4H 收盘确认",
                    created_at=t_base + timedelta(hours=idx * 4),
                )
            )

        cfg = {
            "symbols": ["ETHUSDT"],
            "initialCapital": 5000,
            "targetProfit": {"type": "percentage", "value": 20},
            "maxLeverage": 5,
            "traderConfig": {"enableWebNewsForPlaybook": False},
        }
        cio = PlaybookCIOAgent(llm=CapturingLoopLLM(), strategy_config=cfg)

        # 1) 验证 review_closed_trade 传入分笔明细与 exec_type
        plan = ActionPlanItem(
            symbol="ETHUSDT",
            scenario_group="ETHUSDT:short",
            scenario_name="反抽做空",
            direction="short",
            entry_zone_low=1500.0,
            entry_zone_high=1510.0,
            order_type="market",
            risk_pct_equity=0.5,
            requested_leverage=3.0,
            stop_loss_price=1525.0,
            tp1_price=1480.0,
            tp2_price=1450.0,
            invalidation_price=1525.0,
            entry_price=1505.0,
            entry_time=t_base,
            closed_price=1498.0,
            closed_at=t_base + timedelta(hours=2),
            realized_pnl=12.5,
            status="completed",
        )
        pb = TradingPlaybook(agent_id="loop-agent", session_id="live:loop-agent", version=5)
        await cio.review_closed_trade(
            closed_plan=plan,
            playbook=pb,
            existing_lessons=[],
            exchange_metrics={
                "open_avg_price": 1505.0,
                "exit_price": 1498.0,
                "realized_pnl": 12.5,
                "return_pct": 1.2,
                "holding_hours": 2.0,
                "entry_exec_type": "T",
                "has_partial_exits": True,
                "execution_legs": [
                    {"action": "open_short", "exec_type": "T", "price": 1505.0, "contracts": 30.0, "realized_pnl": 0.0},
                    {"action": "close_short", "exec_type": "T", "price": 1480.0, "contracts": 15.0, "realized_pnl": 37.5},
                    {"action": "close_short", "exec_type": "T", "price": 1516.0, "contracts": 15.0, "realized_pnl": -16.5},
                ],
            },
        )
        assert len(captured_pm_payloads) == 1
        em = captured_pm_payloads[0]["execution_metrics"]
        assert em["planned_order_type"] == "market"
        assert em["entry_exec_type"] == "T"
        assert em["has_partial_exits"] is True
        assert len(em["execution_legs"]) == 3

        # 2) 验证 coordinator 制定计划时自动从 store 拉取近期复盘并注入 recent_performance_feedback
        coord = PlaybookCoordinator(
            agent_id="loop-agent",
            session_id="live:loop-agent",
            store=store,
            cio_agent=cio,
            strategy_config=cfg,
        )
        await coord.step(
            snapshot=SimpleNamespace(timestamp=t_base + timedelta(hours=20), prices={"ETHUSDT": Decimal("1500")}, klines={}),
            account=_dummy_account(),
            now=t_base + timedelta(hours=20),
        )
        assert len(captured_draft_payloads) == 1
        fb = captured_draft_payloads[0]["recent_performance_feedback"]
        assert fb is not None
        assert fb["sample_size"] == 3
        assert fb["consecutive_losses"] == 3
        assert fb["whipsaw_detected"] is True
        assert fb["net_realized_pnl_usdt"] == -115.0
        assert fb["risk_guardrail_note"] is not None and "连续亏损 3 笔" in fb["risk_guardrail_note"]
        assert len(fb["recent_reviews"]) == 3

    asyncio.run(exercise())


def test_p1_in_position_freezes_routine_tactical_replan_and_tightens_tier1_macro():
    """P1-1：验证在仓静守冻结常规战术重估、收紧美国四大一级宏观事件白名单及安全默认配置。"""
    from app.v1.schemas.trading_agent_schema import TraderConfigSchema
    from trader.playbook.live_news_fetcher import _is_tier1_macro_event
    from trader.playbook.schemas import (
        ActionPlanItem,
        CapitalAllocationPlan,
        SymbolCapitalBudget,
        TacticalHorizonView,
        TradingPlaybook,
    )
    from trader.playbook.watcher import PlaybookWatcher

    # 1. 默认配置升级校验
    tc = TraderConfigSchema()
    assert tc.tacticalReviewMode == "fixed_times"
    assert tc.tacticalReviewTimes == ["08:05", "20:05"]
    assert tc.freezeTacticalReplanInPosition is True
    assert tc.requireCandleCloseForPositionGuard is True
    assert tc.postConfirmOrderStyle == "maker_pullback"

    # 2. 宏观一级白名单仅保留美国 NFP/失业率、CPI、PCE、FOMC/鲍威尔
    assert _is_tier1_macro_event("US", "美国11月季调后非农就业人口", 3) is True
    assert _is_tier1_macro_event("US", "US Core CPI m/m", 3) is True
    assert _is_tier1_macro_event("US", "美国核心PCE物价指数年率", 2) is True
    assert _is_tier1_macro_event("US", "美联储主席鲍威尔召开新闻发布会", 3, calendar_type="FE") is True
    assert _is_tier1_macro_event("US", "特朗普宣布新关税政策", 3, calendar_type="FE") is False
    assert _is_tier1_macro_event("US", "美国当周初请失业金人数", 3, calendar_type="FD") is False
    assert _is_tier1_macro_event("US", "美国零售销售月率", 3, calendar_type="FD") is False
    assert _is_tier1_macro_event("JP", "日本央行利率决议", 3, calendar_type="FE") is False
    assert _is_tier1_macro_event("EU", "欧元区CPI年率", 3, calendar_type="FD") is False

    # 3. 单标的持仓且已挂硬止损时，到达常规战术复核点应静守冻结重估（0 Token）
    t0 = datetime(2026, 12, 23, 1, 0, tzinfo=timezone.utc)
    pb = TradingPlaybook(
        agent_id="p1-freeze",
        session_id="live:p1-freeze",
        version=5,
        as_of=t0,
        tactical_view=TacticalHorizonView(updated_at=t0),
        next_tactical_review_at=t0 + timedelta(hours=4),
        next_strategic_review_at=t0 + timedelta(days=7),
        capital_plan=CapitalAllocationPlan(
            symbol_budgets=[SymbolCapitalBudget(symbol="ETHUSDT", max_margin_usdt=1500.0, max_risk_pct=1.0)]
        ),
        action_plans=[
            ActionPlanItem(
                symbol="ETHUSDT",
                scenario_group="ETHUSDT:short",
                direction="short",
                entry_zone_low=1500.0,
                entry_zone_high=1510.0,
                risk_pct_equity=1.0,
                requested_leverage=3.0,
                stop_loss_price=1540.0,
                tp1_price=1460.0,
                tp2_price=1400.0,
                invalidation_price=1540.0,
                status="in_position",
                entry_price=1505.0,
                current_stop_loss=1540.0,
            )
        ],
    )
    pos = SimpleNamespace(
        symbol="ETHUSDT",
        side="short",
        quantity=Decimal("2.0"),
        entry_price=Decimal("1505.0"),
        mark_price=Decimal("1495.0"),
        unrealized_pnl=Decimal("20.0"),
        leverage=3,
        trade_plan={"stop_loss_price": 1540.0, "native_split_tp": True},
    )
    acct = _dummy_account(equity=5020, balance=4000, peak=5020, positions=[pos])
    snap = SimpleNamespace(timestamp=t0 + timedelta(hours=6), prices={"ETHUSDT": Decimal("1495.0")}, klines={})
    watcher = PlaybookWatcher()

    res_frozen = watcher.evaluate(
        playbook=pb,
        snapshot=snap,
        account=acct,
        capital_snapshot={"capital_posture": "normal_accumulation", "goal_progress_pct": 0.0},
        now=t0 + timedelta(hours=6),
        tactical_review_hours=4,
        trader_config={"freezeTacticalReplanInPosition": True},
    )
    assert res_frozen.needs_replan is False

    # 显式关闭冻结时仍按常规周期触发
    res_unfrozen = watcher.evaluate(
        playbook=pb,
        snapshot=snap,
        account=acct,
        capital_snapshot={"capital_posture": "normal_accumulation", "goal_progress_pct": 0.0},
        now=t0 + timedelta(hours=6),
        tactical_review_hours=4,
        trader_config={"freezeTacticalReplanInPosition": False},
    )
    assert res_unfrozen.needs_replan is True


def test_p1_position_guard_requires_htf_candle_close_and_atr_swing_stop_buffer():
    """P1-2：验证 TP1 前盘中毛刺禁止唤醒/执行 position_guard 割肉，且 4H 摆动池外侧 0.5×ATR 防扫损缓冲生效。"""
    from trader.playbook.cio_agent import _apply_atr_and_swing_stop_buffer
    from trader.playbook.schemas import ActionPlanItem, TradingPlaybook, WakeupTrigger
    from trader.playbook.watcher import PlaybookWatcher

    # 1. 复现 V6 操作4：做空 SL=1574 贴在 4H 摆动前高 1589.54 内侧，1H ATR=15 -> 自动外推至 1589.54 + 7.5 = 1597.04
    buffered_sl = _apply_atr_and_swing_stop_buffer(
        stop_loss=1574.0,
        direction="short",
        entry_low=1545.0,
        entry_high=1560.0,
        symbol_overview={
            "timeframes": {
                "1h": {"atr14": 15.0},
                "4h": {"swing_resistances": [1589.54, 1650.0]},
            }
        },
    )
    assert buffered_sl == pytest.approx(1597.04, rel=1e-4)

    # 2. 持仓未达 TP1：盘中价格刺破 1492，但最近已收盘 1H K 线收在 1500（未实体击穿）-> Watcher 禁止触发 position_guard
    t_now = datetime(2026, 12, 23, 5, 30, tzinfo=timezone.utc)
    pb = TradingPlaybook(
        agent_id="p1-guard",
        session_id="live:p1-guard",
        version=1,
        as_of=t_now - timedelta(hours=1),
        next_tactical_review_at=t_now + timedelta(hours=8),
        next_strategic_review_at=t_now + timedelta(days=7),
        action_plans=[
            ActionPlanItem(
                symbol="ETHUSDT",
                scenario_group="ETHUSDT:long",
                direction="long",
                entry_zone_low=1500.0,
                entry_zone_high=1508.0,
                risk_pct_equity=1.0,
                requested_leverage=3.0,
                stop_loss_price=1480.0,
                tp1_price=1540.0,
                tp2_price=1580.0,
                invalidation_price=1492.0,
                status="in_position",
                entry_price=1504.0,
                current_stop_loss=1480.0,
            )
        ],
    )
    pos = SimpleNamespace(
        symbol="ETHUSDT",
        side="long",
        quantity=Decimal("2.0"),
        entry_price=Decimal("1504.0"),
        mark_price=Decimal("1490.0"),
        unrealized_pnl=Decimal("-28.0"),
        leverage=3,
        trade_plan={"stop_loss_price": 1480.0},
    )
    acct = _dummy_account(equity=4972, balance=4000, peak=5000, positions=[pos])
    watcher = PlaybookWatcher()

    # 已收盘 1H bar (04:00-05:00) 收在 1500 > 1492；当前 05:00 bar 尚未收盘
    snap_wick = SimpleNamespace(
        timestamp=t_now,
        prices={"ETHUSDT": Decimal("1490.0")},
        multi_tf_klines={
            "ETHUSDT": {
                "1h": [
                    _bar(datetime(2026, 12, 23, 4, 0, tzinfo=timezone.utc), 1506, 1508, 1496, 1500),
                    _bar(datetime(2026, 12, 23, 5, 0, tzinfo=timezone.utc), 1500, 1501, 1489, 1490),
                ]
            }
        },
        klines={},
    )
    w_wick = watcher.evaluate(
        playbook=pb,
        snapshot=snap_wick,
        account=acct,
        capital_snapshot={"capital_posture": "normal_accumulation", "goal_progress_pct": 0.0},
        now=t_now,
        trader_config={"requireCandleCloseForPositionGuard": True},
    )
    assert w_wick.position_guard_triggers == []

    # 3. 1H 真正收盘在 1489 <= 1492 -> 放行 position_guard 且标记为 candle_close
    t_after_close = datetime(2026, 12, 23, 6, 1, tzinfo=timezone.utc)
    snap_closed_break = SimpleNamespace(
        timestamp=t_after_close,
        prices={"ETHUSDT": Decimal("1489.0")},
        multi_tf_klines={
            "ETHUSDT": {
                "1h": [
                    _bar(datetime(2026, 12, 23, 5, 0, tzinfo=timezone.utc), 1500, 1501, 1488, 1489),
                ]
            }
        },
        klines={},
    )
    w_closed = watcher.evaluate(
        playbook=pb,
        snapshot=snap_closed_break,
        account=acct,
        capital_snapshot={"capital_posture": "normal_accumulation", "goal_progress_pct": 0.0},
        now=t_after_close,
        trader_config={"requireCandleCloseForPositionGuard": True},
    )
    assert len(w_closed.position_guard_triggers) == 1
    assert w_closed.position_guard_triggers[0].kind == "candle_close"
    assert w_closed.position_guard_triggers[0].timeframe == "1h"

    # 4. 纵深防御：即使外部塞入一条盘中 price_cross 持仓哨兵，TP1 前 coordinator 依然硬拦截 close/reduce
    async def exercise_coord_block():
        store = InMemoryPlaybookStore()
        pb_with_trig = pb.model_copy(deep=True)
        pb_with_trig.wakeup_triggers.append(
            WakeupTrigger(
                symbol="ETHUSDT",
                kind="price_cross",
                purpose="position_guard",
                direction="below",
                target_price=1492.0,
                linked_plan_id=pb_with_trig.action_plans[0].plan_id,
                label="盘中测试哨兵",
                status="watching",
            )
        )
        await store.save_playbook(pb_with_trig)

        class PanicCloseLLM:
            def chat_complete(self, messages, **kwargs):
                from core.llm.base.base_llm import ChatCompletionResult

                return ChatCompletionResult(
                    content=json.dumps({"decision": "close", "reason": "盘中跌破恐慌平仓"}, ensure_ascii=False),
                    error=None,
                )

        cfg = {
            "symbols": ["ETHUSDT"],
            "initialCapital": 5000,
            "traderConfig": {
                "executionMode": "live",
                "requireCandleCloseForPositionGuard": True,
                "enableWebNewsForPlaybook": False,
            },
        }
        coord = PlaybookCoordinator(
            agent_id="p1-guard",
            session_id="live:p1-guard",
            store=store,
            cio_agent=PlaybookCIOAgent(llm=PanicCloseLLM(), strategy_config=cfg),
            strategy_config=cfg,
        )
        # 模拟 watcher 返回一条原始 price_cross position_guard
        orig_eval = coord.watcher.evaluate
        forced_trig = pb_with_trig.wakeup_triggers[0].model_copy(deep=True)
        forced_trig.status = "triggered"

        def _fake_eval(**kwargs):
            r = orig_eval(**kwargs)
            r.position_guard_triggers = [forced_trig]
            return r

        coord.watcher.evaluate = _fake_eval  # type: ignore[method-assign]
        out = await coord.step(snapshot=snap_wick, account=acct, now=t_now)
        assert out.decisions == []
        assert any(ev.get("type") == "position_guard_intraday_exit_blocked" for ev in out.events)

    asyncio.run(exercise_coord_block())


def test_p1_no_goal_quota_nudge_and_directive_policy_conflict_detection():
    """P1-3：验证移除主观盈利波段催单配额，并在人工指令与 hardRiskPolicy 冲突时自动注入冲突告警与缩量标注。"""
    from trader.playbook.schemas import ActionPlanItem, CapitalAllocationPlan, CommitteeDirective, TradingPlaybook

    captured: list[tuple[str, dict]] = []

    class CaptureP13LLM:
        def chat_complete(self, messages, **kwargs):
            from core.llm.base.base_llm import ChatCompletionResult

            captured.append((messages[0]["content"], json.loads(messages[1]["content"])))
            return ChatCompletionResult(
                content=json.dumps({
                    "revision_summary": "检测到硬风控与指令冲突，保持空仓等待确认",
                    "capital_plan": {"cash_reserve_pct": 50, "deployable_margin_usdt": 1500, "max_single_trade_risk_pct": 1.0},
                    "strategic_view": {"bias": "neutral"},
                    "tactical_view": {"regime": "range", "summary": "观望"},
                    "action_plans": [],
                    "wakeup_triggers": [],
                }, ensure_ascii=False),
                error=None,
            )

    async def exercise():
        cfg = {
            "symbols": ["ETHUSDT"],
            "initialCapital": 5000,
            "targetProfit": {"type": "fixed", "value": 5000},
            "maxLeverage": 5,
            "hardRiskPolicy": {
                "allowedSymbols": ["ETHUSDT"],
                "maxRiskPerTradePct": 1.0,
                "maxLeverage": 5.0,
                "maxMarginUsagePct": 30.0,
            },
            "traderConfig": {"enableWebNewsForPlaybook": False},
        }
        cio = PlaybookCIOAgent(llm=CaptureP13LLM(), strategy_config=cfg)
        t0 = datetime(2026, 12, 23, 1, 0, tzinfo=timezone.utc)
        directive = CommitteeDirective(
            agent_id="p13-agent",
            content="激进执行：单笔止损风险 10%，开 10x 杠杆，保证金 3000U 满仓狙击",
        )
        cap_snap = {
            "current_equity_usdt": 5000.0,
            "available_balance_usdt": 5000.0,
            "target_profit_usdt": 5000.0,
            "current_profit_usdt": 0.0,
            "goal_progress_pct": 0.0,
            "remaining_profit_usdt": 5000.0,
            "capital_posture": "normal_accumulation",
        }
        await cio.draft_or_revise_playbook(
            agent_id="p13-agent",
            session_id="live:p13-agent",
            previous_playbook=None,
            snapshot=SimpleNamespace(timestamp=t0, prices={"ETHUSDT": Decimal("1500")}, klines={}),
            account=_dummy_account(equity=5000, balance=5000, peak=5000),
            capital_snapshot=cap_snap,
            symbols=["ETHUSDT"],
            directives=[directive],
            lessons=[],
            as_of=t0,
        )
        assert len(captured) == 1
        sys_txt, usr_payload = captured[0]
        assert "规划分约" not in sys_txt
        assert "每波必赚" not in sys_txt or "严禁为了" in sys_txt
        rm = usr_payload["capital_snapshot"]["goal_roadmap"]
        assert "stage" in rm
        assert "planned_waves_to_goal" not in rm
        assert "target_profit_per_wave_usdt" not in rm
        conflicts = usr_payload["directive_policy_conflicts"]
        assert len(conflicts) >= 2
        assert any("maxLeverage" in c for c in conflicts)
        assert any("maxRiskPerTradePct" in c for c in conflicts)

        # 验证 _build_entry_decision 遭遇硬风控大幅缩量时显式写入 risk_clamp_warning
        coord = PlaybookCoordinator(
            agent_id="p13-agent",
            session_id="live:p13-agent",
            store=InMemoryPlaybookStore(),
            cio_agent=cio,
            strategy_config=cfg,
        )
        pb = TradingPlaybook(
            agent_id="p13-agent",
            session_id="live:p13-agent",
            version=1,
            capital_plan=CapitalAllocationPlan(
                cash_reserve_pct=20.0,
                deployable_margin_usdt=2000.0,
                max_single_trade_risk_pct=10.0,
            ),
        )
        plan = ActionPlanItem(
            symbol="ETHUSDT",
            scenario_group="ETHUSDT:long",
            direction="long",
            entry_zone_low=1495.0,
            entry_zone_high=1505.0,
            risk_pct_equity=8.0,
            requested_leverage=5.0,
            stop_loss_price=1450.0,
            tp1_price=1560.0,
            invalidation_price=1450.0,
        )
        dec = coord._build_entry_decision(
            plan=plan,
            playbook=pb,
            snapshot=SimpleNamespace(timestamp=t0, prices={"ETHUSDT": Decimal("1500")}, klines={}),
            account=_dummy_account(equity=5000, balance=5000, peak=5000),
            capital_snapshot=cap_snap,
            confirm_reason="测试硬风控缩量标记",
        )
        assert dec is not None
        assert dec.get("risk_clamp_warning") is not None
        assert "maxRiskPerTradePct" in dec["risk_clamp_warning"]

    asyncio.run(exercise())


def test_p1_post_confirm_maker_pullback_limit_order_and_resting_lifecycle():
    """P1-4：验证入场终审通过后自动下短效 post_only Maker 回抽限价单，及 order_resting 存续/成交/过期撤单状态机。"""
    from trader.playbook.watcher import PlaybookWatcher

    async def exercise():
        store = InMemoryPlaybookStore()
        cfg = {
            "symbols": ["ETHUSDT"],
            "initialCapital": 5000,
            "targetProfit": {"type": "percentage", "value": 20},
            "maxLeverage": 5,
            "traderConfig": {
                "executionMode": "live",
                "entryExecutionStyle": "watcher_confirm",
                "postConfirmOrderStyle": "maker_pullback",
                "postConfirmPullbackRatio": 0.4,
                "postConfirmLimitExpireMinutes": 45,
                "usePostOnlyForPullback": True,
                "enableWebNewsForPlaybook": False,
            },
            "hardRiskPolicy": {
                "allowedSymbols": ["ETHUSDT"],
                "maxRiskPerTradePct": 1.0,
                "maxLeverage": 5.0,
            },
        }
        llm = ScriptedCIOLLM({
            "draft": {
                "revision_summary": "回踩 1495-1510 做多",
                "capital_plan": {"cash_reserve_pct": 40, "deployable_margin_usdt": 2000, "max_single_trade_risk_pct": 1.0},
                "strategic_view": {"bias": "bullish"},
                "tactical_view": {"regime": "trend", "summary": "确认后回抽挂单做多"},
                "action_plans": [
                    {
                        "symbol": "ETHUSDT",
                        "scenario_group": "ETHUSDT:long",
                        "scenario_name": "右侧确认回抽做多",
                        "direction": "long",
                        "trigger_type": "pullback_zone",
                        "entry_zone_low": 1495.0,
                        "entry_zone_high": 1510.0,
                        "order_type": "market",
                        "risk_pct_equity": 1.0,
                        "requested_leverage": 3.0,
                        "stop_loss_price": 1475.0,
                        "tp1_price": 1550.0,
                        "tp2_price": 1600.0,
                        "invalidation_price": 1475.0,
                    }
                ],
            },
            "confirm": {"decision": "execute", "reason": "15m 强阳确认，回抽 40% 挂 Maker 单入场"},
            "post_mortem": {},
        })
        coord = PlaybookCoordinator(
            agent_id="p14-maker",
            session_id="live:p14-maker",
            store=store,
            cio_agent=PlaybookCIOAgent(llm=llm, strategy_config=cfg),
            strategy_config=cfg,
        )
        acct = _dummy_account(equity=5000, balance=5000, peak=5000)
        t0 = datetime(2026, 12, 23, 1, 0, tzinfo=timezone.utc)

        # 1) 生成初始计划
        await coord.step(
            snapshot=SimpleNamespace(timestamp=t0, prices={"ETHUSDT": Decimal("1525")}, klines={}),
            account=acct,
            now=t0,
        )
        # 2) 15m 阳线收在 1510（open=1490 -> 40% 回撤位 = 1502.0），现价 1508 -> 触发终审 -> 生成 post_only Maker 单
        t1 = t0 + timedelta(minutes=15)
        snap_confirm = SimpleNamespace(
            timestamp=t1,
            prices={"ETHUSDT": Decimal("1508.0")},
            multi_tf_klines={
                "ETHUSDT": {
                    "15m": [_bar(t0, 1490.0, 1511.0, 1489.0, 1510.0)],
                }
            },
            klines={},
        )
        out1 = await coord.step(snapshot=snap_confirm, account=acct, now=t1)
        assert len(out1.decisions) == 1
        dec = out1.decisions[0]
        assert dec["order_type"] == "post_only"
        assert dec["execution_role"] == "playbook_post_confirm_limit"
        assert dec["limit_price"] == pytest.approx(1502.0, rel=1e-4)
        assert dec["limit_price"] < 1508.0
        exp_dt = datetime.fromisoformat(dec["expires_at"])
        assert abs((exp_dt - (t1 + timedelta(minutes=45))).total_seconds()) < 2.0

        # 3) 调度器回调 mark_plan_pullback_limit_submitted -> 状态置为 order_resting
        pb_rest = await coord.mark_plan_pullback_limit_submitted(
            plan_id=dec["plan_id"],
            order_id="okx-maker-1",
            limit_price=dec["limit_price"],
            quantity=dec["quantity"],
            as_of=t1,
        )
        assert pb_rest is not None
        assert pb_rest.action_plans[0].status == "order_resting"
        assert pb_rest.action_plans[0].resting_order_id == "okx-maker-1"

        watcher = PlaybookWatcher()
        # 4) 挂单仍存活在 pending_orders 中 -> 保持 order_resting，不重复触发入场也不重置为 watching
        w_live = watcher.evaluate(
            playbook=pb_rest,
            snapshot=snap_confirm,
            account=acct,
            capital_snapshot={"capital_posture": "normal_accumulation", "goal_progress_pct": 0.0},
            now=t1 + timedelta(minutes=5),
            pending_orders=[{"order_id": "okx-maker-1", "symbol": "ETHUSDT"}],
        )
        assert w_live.updated_playbook.action_plans[0].status == "order_resting"
        assert w_live.entry_triggers == []

        # 5) 45 分钟后超时撤单（pending_orders 已空且无持仓）-> 平滑恢复 watching
        w_expired = watcher.evaluate(
            playbook=pb_rest,
            snapshot=SimpleNamespace(timestamp=t1 + timedelta(minutes=50), prices={"ETHUSDT": Decimal("1520")}, klines={}),
            account=acct,
            capital_snapshot={"capital_posture": "normal_accumulation", "goal_progress_pct": 0.0},
            now=t1 + timedelta(minutes=50),
            pending_orders=[],
        )
        assert w_expired.updated_playbook.action_plans[0].status == "watching"
        assert w_expired.updated_playbook.action_plans[0].resting_order_id is None

    asyncio.run(exercise())


def test_backtest_engine_supports_post_only_maker_pullback_limit_full_lifecycle():
    """验证 BacktestEngine 完整兼容 P1-4 post_only 短效 Maker 回抽限价单：挂单 -> 存续不重发 -> 后续 Bar 触价以 Maker 成交并转 in_position。"""
    from backtest.backtest_engine import BacktestConfig, BacktestEngine, KlineData

    async def exercise():
        store = InMemoryPlaybookStore()
        cfg = {
            "symbols": ["ETHUSDT"],
            "initialCapital": 1000,
            "targetProfit": {"type": "percentage", "value": 20},
            "maxLeverage": 5,
            "traderConfig": {
                "executionMode": "live",
                "entryExecutionStyle": "watcher_confirm",
                "postConfirmOrderStyle": "maker_pullback",
                "postConfirmPullbackRatio": 0.4,
                "postConfirmLimitExpireMinutes": 45,
                "usePostOnlyForPullback": True,
                "tacticalReviewHours": 24,
                "strategicReviewDays": 7,
                "enableWebNewsForPlaybook": False,
            },
            "hardRiskPolicy": {
                "allowedSymbols": ["ETHUSDT"],
                "maxRiskPerTradePct": 2.0,
                "maxLeverage": 5.0,
            },
        }
        llm = ScriptedCIOLLM({
            "draft": {
                "revision_summary": "回踩 1495-1510 做多",
                "capital_plan": {"cash_reserve_pct": 40, "deployable_margin_usdt": 600, "max_single_trade_risk_pct": 2.0},
                "strategic_view": {"bias": "bullish"},
                "tactical_view": {"regime": "trend", "summary": "确认后挂 Maker 回抽单做多"},
                "action_plans": [
                    {
                        "symbol": "ETHUSDT",
                        "scenario_group": "ETHUSDT:long",
                        "scenario_name": "回踩确认做多",
                        "direction": "long",
                        "trigger_type": "pullback_zone",
                        "entry_zone_low": 1495.0,
                        "entry_zone_high": 1510.0,
                        "order_type": "market",
                        "risk_pct_equity": 2.0,
                        "requested_leverage": 3.0,
                        "stop_loss_price": 1470.0,
                        "tp1_price": 1550.0,
                        "tp2_price": 1600.0,
                        "invalidation_price": 1470.0,
                    }
                ],
            },
            "confirm": {"decision": "execute", "reason": "15m 强阳确认，挂 40% 回抽 Maker 单"},
            "post_mortem": {},
        })
        coord = PlaybookCoordinator(
            agent_id="bt-maker",
            session_id="backtest:bt-maker",
            store=store,
            cio_agent=PlaybookCIOAgent(llm=llm, strategy_config=cfg),
            strategy_config=cfg,
        )

        t0 = datetime(2026, 12, 23, 0, 0)
        # 5 根 15m K 线：
        # bar 0 (00:00): 1525（预热/初始建计划，不触区）
        # bar 1 (00:15): 强阳 1490->1510（收盘触及入场区 [1495, 1510]）
        # bar 2 (00:30): open=1510, low=1506, high=1514, close=1512（bar 1 刚收盘 -> 提交 post_only @ 1502.0，本根未成交）
        # bar 3 (00:45): open=1512, low=1505, high=1515, close=1513（未回抽到 1502 -> 挂单继续存活，不重复终审）
        # bar 4 (01:00): open=1513, low=1500, high=1514, close=1508（下探 1500 触及 1502 -> 以 Maker 成交并自动转 in_position！）
        bars = [
            KlineData(t0, Decimal("1526"), Decimal("1528"), Decimal("1522"), Decimal("1525"), Decimal("5000")),
            KlineData(t0 + timedelta(minutes=15), Decimal("1490"), Decimal("1511"), Decimal("1489"), Decimal("1510"), Decimal("5000")),
            KlineData(t0 + timedelta(minutes=30), Decimal("1510"), Decimal("1514"), Decimal("1506"), Decimal("1512"), Decimal("5000")),
            KlineData(t0 + timedelta(minutes=45), Decimal("1512"), Decimal("1515"), Decimal("1505"), Decimal("1513"), Decimal("5000")),
            KlineData(t0 + timedelta(minutes=60), Decimal("1513"), Decimal("1514"), Decimal("1500"), Decimal("1508"), Decimal("5000")),
        ]
        bt_cfg = BacktestConfig(
            start_time=t0 + timedelta(minutes=15),
            end_time=t0 + timedelta(minutes=60),
            initial_capital=Decimal("1000"),
            symbols=["ETHUSDT"],
            interval="15m",
            maker_fee=Decimal("0.02"),
            taker_fee=Decimal("0.05"),
            slippage=Decimal("0"),
            market_impact_bps=Decimal("0"),
            strategy_config=cfg,
        )
        engine = BacktestEngine(config=bt_cfg, playbook_coordinator=coord)
        engine.load_klines("ETHUSDT", bars)
        res = await engine.run()

        # 确认只调用 2 次 LLM（1 次 draft + 1 次 confirm，挂单存续期间 0 重复终审）
        assert engine._playbook_llm_calls == 2
        # 确认通过 pending_order_fill 以 Maker 价 1502.0 成交（而不是在 1510 市价吃单；回测结束平仓会额外记第 2 笔 close）
        open_trades = [t for t in res.trades if t.action == "open_long"]
        assert len(open_trades) == 1
        tr = open_trades[0]
        assert float(tr.price) == pytest.approx(1502.0, rel=1e-4)
        # Maker 手续费率 0.02%（而非 Taker 0.05%）
        expected_maker_fee = float(tr.amount) * 0.0002
        assert float(tr.fee) == pytest.approx(expected_maker_fee, rel=1e-3)
        # Playbook 计划已从 order_resting 推进至 in_position，且挂单队列已清空
        latest_pb = await store.get_latest_playbook("backtest:bt-maker")
        assert latest_pb is not None
        assert latest_pb.action_plans[0].status == "in_position"
        assert latest_pb.action_plans[0].entry_price == pytest.approx(1502.0, rel=1e-4)
        assert engine.pending_orders == {}

        # 验证 livePreview.playbook 完整导出给前端回测作战台
        live_preview = engine.build_live_preview()
        pb_preview = live_preview.get("playbook")
        assert pb_preview is not None
        assert pb_preview["enabled"] is True
        assert pb_preview["version"] == 1
        assert pb_preview["llmCallsMade"] == 2
        assert pb_preview["barsEvaluated"] >= 3
        assert pb_preview["postConfirmOrderStyle"] == "maker_pullback"
        assert pb_preview["strategicBias"] == "bullish"
        assert pb_preview["tacticalRegime"] == "trend"
        assert len(pb_preview["actionPlans"]) == 1
        assert pb_preview["actionPlans"][0]["status"] == "in_position"
        assert pb_preview["actionPlans"][0]["entry_price"] == pytest.approx(1502.0, rel=1e-4)

        # 验证 CRUD 轻量快照恢复不会丢失 playbook / balance / lastAction
        from app.v1.crud.backtest_crud import _build_compact_progress_snapshot

        compact = _build_compact_progress_snapshot({
            "snapshot_current_step": 4,
            "snapshot_total_steps": 4,
            "preview_equity": live_preview["equity"],
            "preview_balance": live_preview["balance"],
            "preview_last_action": live_preview["lastAction"],
            "preview_playbook": live_preview["playbook"],
        })
        assert compact["livePreview"]["playbook"]["version"] == 1
        assert compact["livePreview"]["playbook"]["llmCallsMade"] == 2
        assert compact["livePreview"]["balance"] == pytest.approx(live_preview["balance"], rel=1e-6)

    asyncio.run(exercise())


def test_volatility_shock_and_breaking_news_interrupts():
    """验证 0-Token 异常波动紧急唤醒与突发快讯唤醒：空仓瞬醒、冷却防抖、在仓普通波动静守、极端黑天鹅打破静守。"""
    from trader.playbook.schemas import (
        ActionPlanItem,
        CapitalAllocationPlan,
        StrategicHorizonView,
        SymbolCapitalBudget,
        TacticalHorizonView,
        TradingPlaybook,
    )

    t0 = datetime(2026, 12, 23, 1, 0, tzinfo=timezone.utc)
    watcher = PlaybookWatcher()
    positions_map: Dict[str, Any] = {}
    acct = SimpleNamespace(
        equity=Decimal("1000"),
        balance=Decimal("1000"),
        positions=positions_map,
        get_position=lambda sym, side=None: positions_map.get(sym),
        get_all_positions=lambda: list(positions_map.values()),
    )
    cap_snap = {"capital_posture": "normal_accumulation", "goal_progress_pct": 0.0}
    trader_cfg = {
        "tacticalReviewMode": "fixed_times",
        "tacticalReviewTimes": ["08:05", "20:05"],
        "tacticalReviewTimezoneOffsetHours": 8,
        "freezeTacticalReplanInPosition": True,
        "enableVolatilityShockWakeup": True,
        "volatilityShockAtrMultiplier": 2.8,
        "volatilityShockMinMovePct": 3.0,
        "volatilityShockCooldownMinutes": 60,
    }

    pb = TradingPlaybook(
        agent_id="ag-vol",
        session_id="sess-vol",
        version=1,
        as_of=t0,
        next_tactical_review_at=t0 + timedelta(hours=12),
        next_strategic_review_at=t0 + timedelta(days=7),
        capital_plan=CapitalAllocationPlan(
            initial_capital_usdt=1000.0,
            current_equity_usdt=1000.0,
            available_balance_usdt=1000.0,
            capital_posture="normal_accumulation",
            symbol_budgets=[SymbolCapitalBudget(symbol="ETHUSDT", max_margin_usdt=600.0, max_risk_pct=2.0)],
        ),
        strategic_view=StrategicHorizonView(bias="bullish", updated_at=t0),
        tactical_view=TacticalHorizonView(regime="range", summary="等待回踩 1500", updated_at=t0),
        action_plans=[
            ActionPlanItem(
                plan_id="pl-flat",
                symbol="ETHUSDT",
                direction="long",
                entry_zone_low=1480.0,
                entry_zone_high=1510.0,
                risk_pct_equity=2.0,
                stop_loss_price=1440.0,
                tp1_price=1600.0,
                invalidation_price=1440.0,
                status="watching",
            )
        ],
    )

    # 构造 10 根平稳 1H 基线 K 线（每根振幅 ~15U ≈ 0.9%，ATR ≈ 15U）
    base_bars = [
        {"open": 1700.0, "high": 1708.0, "low": 1693.0, "close": 1701.0}
        for _ in range(10)
    ]

    def _mk_snap(last_bar: dict, cur_px: float, ts: datetime):
        return SimpleNamespace(
            timestamp=ts,
            prices={"ETHUSDT": Decimal(str(cur_px))},
            klines={"ETHUSDT": base_bars + [last_bar]},
            multi_tf_klines={"ETHUSDT": {"1h": base_bars + [last_bar]}},
        )

    # 1) 普通平稳波动 (+0.5%, ~0.6×ATR) -> 保持零 Token 静默
    r_calm = watcher.evaluate(
        playbook=pb,
        snapshot=_mk_snap({"open": 1700.0, "high": 1710.0, "low": 1696.0, "close": 1708.0}, 1708.0, t0 + timedelta(minutes=30)),
        account=acct,
        capital_snapshot=cap_snap,
        now=t0 + timedelta(minutes=30),
        trader_config=trader_cfg,
    )
    assert r_calm.needs_replan is False

    # 2) 空仓突发急拉 +3.5% (+60U = 4×ATR，未触达入场区也未触达证伪线) -> 立即触发异常波动紧急唤醒！
    r_shock = watcher.evaluate(
        playbook=r_calm.updated_playbook,
        snapshot=_mk_snap({"open": 1700.0, "high": 1762.0, "low": 1698.0, "close": 1760.0}, 1760.0, t0 + timedelta(minutes=45)),
        account=acct,
        capital_snapshot=cap_snap,
        now=t0 + timedelta(minutes=45),
        trader_config=trader_cfg,
    )
    assert r_shock.needs_replan is True
    assert any("异常波动紧急唤醒" in reason for reason in r_shock.replan_reasons)
    assert r_shock.updated_playbook.last_volatility_shock_alert_at == t0 + timedelta(minutes=45)

    # 3) 15 分钟后再次异动 -> 处于 60 分钟冷却期内，不重复刷屏
    r_cd = watcher.evaluate(
        playbook=r_shock.updated_playbook,
        snapshot=_mk_snap({"open": 1700.0, "high": 1770.0, "low": 1698.0, "close": 1768.0}, 1768.0, t0 + timedelta(minutes=60)),
        account=acct,
        capital_snapshot=cap_snap,
        now=t0 + timedelta(minutes=60),
        trader_config=trader_cfg,
    )
    assert r_cd.needs_replan is False

    # 4) 切入有硬止损保护的持仓态 + 冷却期过后：普通 3.5% 波动保持静守，不恐慌打断持仓
    pb_in_pos = r_shock.updated_playbook.model_copy(deep=True)
    pb_in_pos.action_plans[0].status = "in_position"
    pb_in_pos.action_plans[0].entry_price = 1700.0
    pb_in_pos.action_plans[0].current_stop_loss = 1580.0
    pb_in_pos.action_plans[0].tp1_price = 1850.0
    acct.positions["ETHUSDT"] = SimpleNamespace(
        symbol="ETHUSDT", side="long", quantity=Decimal("0.5"), entry_price=Decimal("1700")
    )
    r_pos_calm = watcher.evaluate(
        playbook=pb_in_pos,
        snapshot=_mk_snap({"open": 1700.0, "high": 1760.0, "low": 1695.0, "close": 1758.0}, 1758.0, t0 + timedelta(minutes=120)),
        account=acct,
        capital_snapshot=cap_snap,
        now=t0 + timedelta(minutes=120),
        trader_config=trader_cfg,
    )
    assert r_pos_calm.needs_replan is False

    # 5) 顺势大涨 +5.5%（多单浮盈加速）不打断止盈计划；仅极端逆向黑天鹅暴跌 -5.5% 才强制打破静守紧急唤醒！
    r_favorable = watcher.evaluate(
        playbook=pb_in_pos,
        snapshot=_mk_snap({"open": 1700.0, "high": 1796.0, "low": 1698.0, "close": 1795.0}, 1795.0, t0 + timedelta(minutes=122)),
        account=acct,
        capital_snapshot=cap_snap,
        now=t0 + timedelta(minutes=122),
        trader_config=trader_cfg,
    )
    assert r_favorable.needs_replan is False

    r_black_swan = watcher.evaluate(
        playbook=pb_in_pos,
        snapshot=_mk_snap({"open": 1700.0, "high": 1702.0, "low": 1604.0, "close": 1605.0}, 1605.0, t0 + timedelta(minutes=125)),
        account=acct,
        capital_snapshot=cap_snap,
        now=t0 + timedelta(minutes=125),
        trader_config=trader_cfg,
    )
    assert r_black_swan.needs_replan is True
    assert any("极端黑天鹅波动紧急唤醒" in reason for reason in r_black_swan.replan_reasons)

    # 6) 空仓收到突发快讯 (has_new_news=True) -> 立刻触发应急战术重估，且带 30 分钟防抖冷却
    acct.positions.clear()
    r_news = watcher.evaluate(
        playbook=pb,
        snapshot=_mk_snap({"open": 1700.0, "high": 1708.0, "low": 1696.0, "close": 1704.0}, 1704.0, t0 + timedelta(minutes=20)),
        account=acct,
        capital_snapshot=cap_snap,
        now=t0 + timedelta(minutes=20),
        has_new_news=True,
        trader_config=trader_cfg,
    )
    assert r_news.needs_replan is True
    assert any("资讯" in reason for reason in r_news.replan_reasons)
    r_news_cd = watcher.evaluate(
        playbook=r_news.updated_playbook,
        snapshot=_mk_snap({"open": 1700.0, "high": 1708.0, "low": 1696.0, "close": 1704.0}, 1704.0, t0 + timedelta(minutes=30)),
        account=acct,
        capital_snapshot=cap_snap,
        now=t0 + timedelta(minutes=30),
        has_new_news=True,
        trader_config=trader_cfg,
    )
    assert r_news_cd.needs_replan is False


def test_backtest_engine_checkpoint_export_and_resume_with_resting_maker_order():
    """端到端验证回测断点恢复：模拟后端在 Maker 回抽挂单存续中途重启 -> 新引擎从 checkpoint 恢复 -> 零重复 LLM 调用且原挂单无缝成交。"""
    from backtest.backtest_engine import BacktestConfig, BacktestEngine, KlineData
    from app.v1.crud.backtest_crud import _build_compact_progress_snapshot

    async def exercise():
        cfg = {
            "symbols": ["ETHUSDT"],
            "initialCapital": 1000,
            "targetProfit": {"type": "percentage", "value": 20},
            "maxLeverage": 5,
            "traderConfig": {
                "executionMode": "live",
                "entryExecutionStyle": "watcher_confirm",
                "postConfirmOrderStyle": "maker_pullback",
                "postConfirmPullbackRatio": 0.4,
                "postConfirmLimitExpireMinutes": 45,
                "usePostOnlyForPullback": True,
                "tacticalReviewHours": 24,
                "strategicReviewDays": 7,
                "enableWebNewsForPlaybook": False,
            },
            "hardRiskPolicy": {
                "allowedSymbols": ["ETHUSDT"],
                "maxRiskPerTradePct": 2.0,
                "maxLeverage": 5.0,
            },
        }
        script = {
            "draft": {
                "revision_summary": "回踩 1495-1510 做多",
                "capital_plan": {"cash_reserve_pct": 40, "deployable_margin_usdt": 600, "max_single_trade_risk_pct": 2.0},
                "strategic_view": {"bias": "bullish"},
                "tactical_view": {"regime": "trend", "summary": "确认后挂 Maker 回抽单做多"},
                "action_plans": [
                    {
                        "symbol": "ETHUSDT",
                        "scenario_group": "ETHUSDT:long",
                        "scenario_name": "回踩确认做多",
                        "direction": "long",
                        "trigger_type": "pullback_zone",
                        "entry_zone_low": 1495.0,
                        "entry_zone_high": 1510.0,
                        "order_type": "market",
                        "risk_pct_equity": 2.0,
                        "requested_leverage": 3.0,
                        "stop_loss_price": 1470.0,
                        "tp1_price": 1550.0,
                        "tp2_price": 1600.0,
                        "invalidation_price": 1470.0,
                    }
                ],
            },
            "confirm": {"decision": "execute", "reason": "15m 强阳确认，挂 40% 回抽 Maker 单"},
            "post_mortem": {},
        }
        t0 = datetime(2026, 12, 23, 0, 0)
        bars = [
            KlineData(t0, Decimal("1526"), Decimal("1528"), Decimal("1522"), Decimal("1525"), Decimal("5000")),
            KlineData(t0 + timedelta(minutes=15), Decimal("1490"), Decimal("1511"), Decimal("1489"), Decimal("1510"), Decimal("5000")),
            KlineData(t0 + timedelta(minutes=30), Decimal("1510"), Decimal("1514"), Decimal("1506"), Decimal("1512"), Decimal("5000")),
            KlineData(t0 + timedelta(minutes=45), Decimal("1512"), Decimal("1515"), Decimal("1505"), Decimal("1513"), Decimal("5000")),
            KlineData(t0 + timedelta(minutes=60), Decimal("1513"), Decimal("1514"), Decimal("1500"), Decimal("1508"), Decimal("5000")),
        ]
        bt_cfg = BacktestConfig(
            start_time=t0 + timedelta(minutes=15),
            end_time=t0 + timedelta(minutes=60),
            initial_capital=Decimal("1000"),
            symbols=["ETHUSDT"],
            interval="15m",
            maker_fee=Decimal("0.02"),
            taker_fee=Decimal("0.05"),
            slippage=Decimal("0"),
            market_impact_bps=Decimal("0"),
            strategy_config=cfg,
        )

        # 阶段 1：运行至第 2 步（刚刚提交 post_only Maker 回抽挂单 @ 1502）后导出断点并模拟进程中断
        saved_checkpoint: Dict[str, Any] = {}
        store1 = InMemoryPlaybookStore()
        llm1 = ScriptedCIOLLM(script)
        coord1 = PlaybookCoordinator(
            agent_id="bt-resume",
            session_id="backtest:bt-resume",
            store=store1,
            cio_agent=PlaybookCIOAgent(llm=llm1, strategy_config=cfg),
            strategy_config=cfg,
        )
        engine1_holder: Dict[str, BacktestEngine] = {}

        async def _progress_cb(progress: int, cur_ts: datetime, msg: str, detail: Optional[Dict[str, Any]] = None):
            if detail and detail.get("currentStep") == 2:
                saved_checkpoint.update(
                    engine1_holder["eng"].export_checkpoint(
                        next_time=datetime.fromisoformat(str(detail["nextTime"])),
                        current_step=2,
                    )
                )
                engine1_holder["eng"].cancel()

        engine1 = BacktestEngine(config=bt_cfg, progress_callback=_progress_cb, playbook_coordinator=coord1)
        engine1_holder["eng"] = engine1
        engine1.load_klines("ETHUSDT", bars)
        await engine1.run()

        assert saved_checkpoint["current_step"] == 2
        assert len(saved_checkpoint["pending_orders"]) == 1
        assert saved_checkpoint["playbook_state"]["llm_calls"] == 2

        # 验证 CRUD 轻量快照能正确标出 hasCheckpoint 与 checkpointStep
        compact = _build_compact_progress_snapshot({"snapshot_checkpoint_step": saved_checkpoint["current_step"]})
        assert compact["hasCheckpoint"] is True
        assert compact["checkpointStep"] == 2

        # 阶段 2：模拟重启后的全新内存引擎 + 全新 InMemoryPlaybookStore，从断点恢复跑完剩余 Bar
        store2 = InMemoryPlaybookStore()
        llm2 = ScriptedCIOLLM(script)
        coord2 = PlaybookCoordinator(
            agent_id="bt-resume",
            session_id="backtest:bt-resume",
            store=store2,
            cio_agent=PlaybookCIOAgent(llm=llm2, strategy_config=cfg),
            strategy_config=cfg,
        )
        engine2 = BacktestEngine(config=bt_cfg, playbook_coordinator=coord2)
        engine2.load_klines("ETHUSDT", bars)
        res2 = await engine2.run(resume_checkpoint=saved_checkpoint)

        # 重启后的新引擎在后续 Bar 上 0 额外 LLM 调用，累计仍为 2 次
        assert llm2.calls == []
        assert engine2._playbook_llm_calls == 2
        # 恢复出的 Maker 挂单在第 4 步以 1502.0 精确成交并推进至 in_position
        open_trades = [t for t in res2.trades if t.action == "open_long"]
        assert len(open_trades) == 1
        assert float(open_trades[0].price) == pytest.approx(1502.0, rel=1e-4)
        latest_pb = await store2.get_latest_playbook("backtest:bt-resume")
        assert latest_pb is not None
        assert latest_pb.action_plans[0].status == "in_position"
        assert latest_pb.action_plans[0].entry_price == pytest.approx(1502.0, rel=1e-4)
        # 权益曲线完整连续覆盖全部 4 个回测步点（断点前 2 步 + 恢复后 2 步）
        assert len(res2.equity_curve) == 4

    asyncio.run(exercise())


def test_watcher_entry_check_without_linked_plan_never_falls_through_to_replan():
    """P0 回归：entry_check 哨兵遗漏 linked_plan_id 时自动回绑 watching 计划，且绝不落入全量 replan 刷版。"""
    from trader.playbook.schemas import TradingPlaybook, WakeupTrigger

    t0 = datetime(2026, 12, 1, 5, 0, tzinfo=timezone.utc)
    plan = ActionPlanItem(
        plan_id="plan-eth-long",
        symbol="ETHUSDT",
        scenario_name="回踩做多",
        direction="long",
        trigger_type="pullback_zone",
        entry_zone_low=1678.0,
        entry_zone_high=1684.0,
        stop_loss_price=1660.0,
        tp1_price=1722.0,
        tp2_price=1750.0,
        invalidation_price=1655.0,
        risk_pct_equity=2.0,
        requested_leverage=3.0,
        status="watching",
    )
    # 故意不填 linked_plan_id，复现真实回测中 AI 漏绑引发同 K 线双调 LLM 的故障
    trig = WakeupTrigger(
        trigger_id="trig-entry-unlinked",
        kind="price_cross",
        purpose="entry_check",
        symbol="ETHUSDT",
        direction="below",
        target_price=1685.0,
        linked_plan_id=None,
        label="回踩确认哨兵",
        one_shot=True,
    )
    pb = TradingPlaybook(
        playbook_id="pb-entry-check",
        session_id="test:entry-check",
        agent_id="agent-1",
        version=1,
        as_of=t0 - timedelta(hours=1),
        next_tactical_review_at=t0 + timedelta(hours=12),
        next_strategic_review_at=t0 + timedelta(days=7),
        action_plans=[plan],
        wakeup_triggers=[trig],
    )
    watcher = PlaybookWatcher()
    acct = _dummy_account(equity=100, balance=100, peak=100, positions=[])
    cap_snap = {"capital_posture": "normal_accumulation", "goal_progress_pct": 0.0}
    snap = SimpleNamespace(
        timestamp=t0,
        prices={"ETHUSDT": Decimal("1682.0")},
        current_bars={
            "ETHUSDT": SimpleNamespace(
                open=Decimal("1688.0"),
                high=Decimal("1690.0"),
                low=Decimal("1680.0"),
                close=Decimal("1682.0"),
            )
        },
        klines={},
    )

    res = watcher.evaluate(playbook=pb, snapshot=snap, account=acct, capital_snapshot=cap_snap, now=t0)
    # 1) 应自动回绑并仅触发 1 次入场终审，严禁落入 needs_replan！
    assert len(res.entry_triggers) == 1
    assert res.entry_triggers[0].plan_id == "plan-eth-long"
    assert res.needs_replan is False
    assert res.replan_reasons == []
    assert res.updated_playbook.wakeup_triggers[0].linked_plan_id == "plan-eth-long"

    # 2) 若场上已无 watching 计划（例如已成交进入 in_position），遗漏绑定的 entry_check 也不得触发 replan
    pb_in_pos = pb.model_copy(deep=True)
    pb_in_pos.action_plans[0].status = "in_position"
    pb_in_pos.action_plans[0].entry_price = 1682.0
    pb_in_pos.action_plans[0].current_stop_loss = 1660.0
    pb_in_pos.wakeup_triggers[0].status = "watching"
    pb_in_pos.wakeup_triggers[0].linked_plan_id = None
    pos_open = SimpleNamespace(
        symbol="ETHUSDT",
        side="long",
        quantity=Decimal("0.1"),
        entry_price=Decimal("1682.0"),
        mark_price=Decimal("1682.0"),
        unrealized_pnl=Decimal("0"),
        leverage=3,
        trade_plan={"stop_loss_price": 1660.0},
    )
    acct_in_pos = _dummy_account(equity=100, balance=80, peak=100, positions=[pos_open])
    res2 = watcher.evaluate(playbook=pb_in_pos, snapshot=snap, account=acct_in_pos, capital_snapshot=cap_snap, now=t0)
    assert res2.needs_replan is False
    assert res2.replan_reasons == []
    assert res2.entry_triggers == []


def test_watcher_replan_sentinel_suppressed_in_protected_position():
    """P0 回归：在仓且已具硬止损保护时（freezeTacticalReplanInPosition=True），屏蔽常规 AI replan 哨兵防盘中刷版。"""
    from trader.playbook.schemas import TradingPlaybook, WakeupTrigger

    t0 = datetime(2026, 12, 1, 16, 0, tzinfo=timezone.utc)
    plan = ActionPlanItem(
        plan_id="plan-hold-long",
        symbol="ETHUSDT",
        scenario_name="顺势多单",
        direction="long",
        trigger_type="pullback_zone",
        entry_zone_low=1680.0,
        entry_zone_high=1685.0,
        stop_loss_price=1660.0,
        current_stop_loss=1660.0,
        tp1_price=1722.0,
        tp2_price=1750.0,
        invalidation_price=1655.0,
        risk_pct_equity=2.0,
        requested_leverage=3.0,
        status="in_position",
        entry_price=1683.0,
    )
    trig = WakeupTrigger(
        trigger_id="trig-replan-mid",
        kind="price_cross",
        purpose="replan",
        symbol="ETHUSDT",
        direction="above",
        target_price=1690.0,
        label="盘中中继观察位",
        one_shot=True,
    )
    pb = TradingPlaybook(
        playbook_id="pb-freeze-replan",
        session_id="test:freeze-replan",
        agent_id="agent-1",
        version=4,
        as_of=t0 - timedelta(hours=1),
        next_tactical_review_at=t0 + timedelta(hours=12),
        next_strategic_review_at=t0 + timedelta(days=7),
        action_plans=[plan],
        wakeup_triggers=[trig],
    )
    watcher = PlaybookWatcher()
    pos_open = SimpleNamespace(
        symbol="ETHUSDT",
        side="long",
        quantity=Decimal("0.1"),
        entry_price=Decimal("1683.0"),
        mark_price=Decimal("1695.0"),
        unrealized_pnl=Decimal("1.2"),
        leverage=3,
        trade_plan={"stop_loss_price": 1660.0},
    )
    acct = _dummy_account(equity=101, balance=80, peak=101, positions=[pos_open])
    cap_snap = {"capital_posture": "normal_accumulation", "goal_progress_pct": 0.0}
    snap = SimpleNamespace(
        timestamp=t0,
        prices={"ETHUSDT": Decimal("1695.0")},
        current_bars={
            "ETHUSDT": SimpleNamespace(
                open=Decimal("1686.0"),
                high=Decimal("1698.0"),
                low=Decimal("1685.0"),
                close=Decimal("1695.0"),
            )
        },
        klines={},
    )

    # 开启在仓静守时：常规 replan 哨兵被静默消费，不刷版
    res_frozen = watcher.evaluate(
        playbook=pb,
        snapshot=snap,
        account=acct,
        capital_snapshot=cap_snap,
        now=t0,
        trader_config={"freezeTacticalReplanInPosition": True},
    )
    assert res_frozen.needs_replan is False
    assert res_frozen.replan_reasons == []
    assert "在仓静守期" in (res_frozen.updated_playbook.wakeup_triggers[0].triggered_reason or "")

    # 若用户显式关闭在仓静守，则 replan 哨兵按原样触发
    res_unfrozen = watcher.evaluate(
        playbook=pb,
        snapshot=snap,
        account=acct,
        capital_snapshot=cap_snap,
        now=t0,
        trader_config={"freezeTacticalReplanInPosition": False},
    )
    assert res_unfrozen.needs_replan is True
    assert any("AI 唤醒哨兵触发" in r for r in res_unfrozen.replan_reasons)


def test_backtest_playbook_auto_tp_fills_at_trigger_price_with_maker_fee():
    """P0 回归：回测中 TP1 盘中刺破目标位后收长上影回落时，按预设 trigger_price 0 滑点 + Maker 费率精准成交。"""

    async def exercise():
        t0 = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
        bars = [
            KlineData(t0, Decimal("1685"), Decimal("1690"), Decimal("1680"), Decimal("1682"), Decimal("5000")),
            # Step 1 (01:00): 看到 00:00 价 1682 落入 1678-1684 区间，确认后以 01:00 开盘价 1682 市价开多
            KlineData(t0 + timedelta(hours=1), Decimal("1682"), Decimal("1700"), Decimal("1680"), Decimal("1698"), Decimal("5000")),
            # Step 2 (02:00): 本根 K 线盘中冲高至 1726 触及 TP1=1722，但收盘回落至 1715.46！
            KlineData(t0 + timedelta(hours=2), Decimal("1698"), Decimal("1726"), Decimal("1696"), Decimal("1715.46"), Decimal("5000")),
            # Step 3 (03:00): 下一根开盘价为 1715.46（远低于 TP1=1722）；旧引擎错误按 1715.46 成交，新引擎应按 1722.0 + Maker 成交
            KlineData(t0 + timedelta(hours=3), Decimal("1715.46"), Decimal("1720"), Decimal("1710"), Decimal("1718"), Decimal("5000")),
        ]
        cfg = {
            "symbols": ["ETHUSDT"],
            "decisionMode": "trader",
            "initialCapital": 1000,
            "maxLeverage": 5,
            "leverage": 3,
            "maxOrderAmount": 800,
            "maxPositionRatio": 80,
            "maxDailyTrades": 50,
            "traderConfig": {
                "executionMode": "live",
                "usePlaybook": True,
                "enablePostConfirmPullbackLimit": False,
                "freezeTacticalReplanInPosition": True,
                "tacticalReviewHours": 24,
                "strategicReviewDays": 7,
            },
            "hardRiskPolicy": {
                "allowedSymbols": ["ETHUSDT"],
                "maxRiskPerTradePct": 2.0,
                "maxPortfolioRiskPct": 5.0,
                "maxDrawdownPct": 15.0,
                "maxMarginUsagePct": 80.0,
                "maxLeverage": 5.0,
            },
        }
        llm = ScriptedCIOLLM({
            "draft": [{
                "revision_summary": "回踩 1678-1684 做多，TP1=1722 减仓 40%",
                "capital_plan": {"cash_reserve_pct": 40, "deployable_margin_usdt": 500, "max_single_trade_risk_pct": 2.0},
                "strategic_view": {"bias": "bullish", "macro_narrative": "上升"},
                "tactical_view": {"regime": "trend", "summary": "回踩多"},
                "action_plans": [{
                    "symbol": "ETHUSDT",
                    "scenario_group": "ETHUSDT:tp1",
                    "scenario_name": "回踩做多",
                    "direction": "long",
                    "trigger_type": "pullback_zone",
                    "entry_zone_low": 1678.0,
                    "entry_zone_high": 1684.0,
                    "risk_pct_equity": 2.0,
                    "requested_leverage": 3.0,
                    "stop_loss_price": 1660.0,
                    "tp1_price": 1722.0,
                    "tp1_close_ratio": 0.4,
                    "move_sl_to_breakeven_on_tp1": True,
                    "tp2_price": 1760.0,
                    "invalidation_price": 1655.0,
                    "thesis": "回踩支撑",
                }],
            }],
            "confirm": {"decision": "execute", "reason": "企稳做多"},
        })
        store = InMemoryPlaybookStore()
        coord = PlaybookCoordinator(
            agent_id="bt-tp1-limit",
            session_id="backtest:bt-tp1-limit",
            store=store,
            cio_agent=PlaybookCIOAgent(llm=llm, strategy_config=cfg),
            strategy_config=cfg,
        )
        bt_cfg = BacktestConfig(
            start_time=t0 + timedelta(hours=1),
            end_time=t0 + timedelta(hours=3),
            initial_capital=Decimal("1000"),
            symbols=["ETHUSDT"],
            interval="1h",
            maker_fee=Decimal("0.02"),
            taker_fee=Decimal("0.05"),
            slippage=Decimal("0.05"),
            market_impact_bps=Decimal("2"),
            strategy_config=cfg,
        )
        engine = BacktestEngine(bt_cfg, playbook_coordinator=coord)
        engine.load_klines("ETHUSDT", bars)
        res = await engine.run()

        tp1_trades = [t for t in res.trades if t.action == "reduce_long"]
        assert len(tp1_trades) == 1
        # 严格按 TP1 目标价 1722.0 成交（而非下根开盘价 1715.46），且按 0.02% Maker 费率扣费、0 滑点！
        assert float(tp1_trades[0].price) == pytest.approx(1722.0, abs=1e-4)
        expected_maker_fee = float(tp1_trades[0].amount) * 0.0002
        assert float(tp1_trades[0].fee) == pytest.approx(expected_maker_fee, rel=1e-3)

    asyncio.run(exercise())


def test_p0a_neutral_strategic_falsification_upgrades_to_strategic_replan():
    """P0-A 回归：bias=neutral 震荡战略下，价格击穿 falsification_price(1570) 必须强制升级 replan_scope='strategic'。"""
    from trader.playbook.schemas import TradingPlaybook

    t0 = datetime(2026, 12, 3, 18, 0, tzinfo=timezone.utc)
    pb = TradingPlaybook(
        playbook_id="pb-neutral-falsif",
        session_id="test:neutral-falsif",
        agent_id="agent-1",
        version=1,
        as_of=t0 - timedelta(hours=48),
        next_tactical_review_at=t0 + timedelta(hours=12),
        next_strategic_review_at=t0 + timedelta(days=5),
        strategic_view={
            "bias": "neutral",
            "key_supports": [1602.8, 1586.5, 1570.0],
            "key_resistances": [1657.0, 1691.45, 1710.0],
            "falsification_price": 1570.0,
            "falsification_condition": "跌破 1570 确认区间失守，强制升级全量战略重审",
        },
        action_plans=[],
    )
    watcher = PlaybookWatcher()
    acct = _dummy_account(equity=100, balance=100, peak=100, positions=[])
    cap_snap = {"capital_posture": "normal_accumulation", "goal_progress_pct": 0.0}

    # 1) 区间内（1620）不应触发战略证伪
    snap_inside = SimpleNamespace(timestamp=t0, prices={"ETHUSDT": Decimal("1620.0")}, klines={})
    res_in = watcher.evaluate(playbook=pb, snapshot=snap_inside, account=acct, capital_snapshot=cap_snap, now=t0)
    assert res_in.needs_replan is False

    # 2) 跌破 1570 开关（1530.94）-> 强制升级 strategic 全量战略重审！
    snap_down = SimpleNamespace(timestamp=t0, prices={"ETHUSDT": Decimal("1530.94")}, klines={})
    res_down = watcher.evaluate(playbook=pb, snapshot=snap_down, account=acct, capital_snapshot=cap_snap, now=t0)
    assert res_down.needs_replan is True
    assert res_down.replan_scope == "strategic"
    assert any("战略证伪硬开关 1570.0" in r for r in res_down.replan_reasons)

    # 3) 向上突破最高战略阻力 1710 * 1.01 = 1727.1 -> 同样强制升级 strategic！
    snap_up = SimpleNamespace(timestamp=t0, prices={"ETHUSDT": Decimal("1735.0")}, klines={})
    res_up = watcher.evaluate(playbook=pb, snapshot=snap_up, account=acct, capital_snapshot=cap_snap, now=t0)
    assert res_up.needs_replan is True
    assert res_up.replan_scope == "strategic"


def test_p0a_backtest_engine_injects_zero_lookahead_multi_tf_klines():
    """P0-A 回归：回测引擎无前视聚合 1h/4h/1d 多周期 K 线，让 market_overview 与防扫损缓冲器真实生效。"""
    from trader.playbook.market_overview import build_multi_tf_market_overview

    t0 = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
    # 构造 120 根 1H K 线（5 天），最后一根刻意做极端拉升以验证零前视泄漏
    bars = []
    for i in range(120):
        px = Decimal("1700") - Decimal(str(i))
        if i == 119:
            px = Decimal("9999")  # 当前执行 Bar（绝不能泄露到多周期信号快照！）
        bars.append(
            KlineData(
                timestamp=t0 + timedelta(hours=i),
                open=px,
                high=px + Decimal("5"),
                low=px - Decimal("5"),
                close=px,
                volume=Decimal("1000"),
            )
        )
    bt_cfg = BacktestConfig(
        start_time=t0 + timedelta(hours=96),
        end_time=t0 + timedelta(hours=119),
        initial_capital=Decimal("1000"),
        symbols=["ETHUSDT"],
        interval="1h",
        strategy_config={"symbols": ["ETHUSDT"], "decisionMode": "trader"},
    )
    engine = BacktestEngine(bt_cfg)
    engine.load_klines("ETHUSDT", bars)
    snap = engine._build_snapshot(t0 + timedelta(hours=119))
    assert snap is not None
    mtf = engine._build_playbook_multi_tf_klines(snap)
    assert "ETHUSDT" in mtf
    assert set(mtf["ETHUSDT"].keys()) >= {"1h", "4h", "1d"}
    # 零前视校验：1h/4h/1d 任何周期都不允许出现 execution bar 的 9999 价格
    for tf, tf_bars in mtf["ETHUSDT"].items():
        assert all(b.high < Decimal("5000") for b in tf_bars), f"lookahead leak in {tf}"

    snap.multi_tf_klines = mtf
    ov = build_multi_tf_market_overview(snap, ["ETHUSDT"])
    tfs = ov["ETHUSDT"]["timeframes"]
    assert "1h" in tfs and "4h" in tfs and "1d" in tfs
    assert (tfs["1h"].get("atr14") or 0) > 0


def test_p0b_confirm_adjust_blocks_inward_sl_tightening_and_enforces_better_maker_limit():
    """P0-B 回归：复现 Trade #4（原 SL=1458，终审试图砍窄到 1443 且现价已跌出 1402 下沿）-> 锁定原防扫损止损并抬升 Maker 挂单价。"""

    async def exercise():
        store = InMemoryPlaybookStore()
        cfg = {
            "symbols": ["ETHUSDT"],
            "decisionMode": "trader",
            "initialCapital": 100,
            "maxLeverage": 10,
            "traderConfig": {
                "executionMode": "live",
                "usePlaybook": True,
                "postConfirmOrderStyle": "maker_pullback",
                "postConfirmPullbackRatio": 0.4,
                "usePostOnlyForPullback": True,
            },
            "hardRiskPolicy": {
                "allowedSymbols": ["ETHUSDT"],
                "maxRiskPerTradePct": 2.0,
                "maxPortfolioRiskPct": 5.0,
                "maxDrawdownPct": 20.0,
                "maxMarginUsagePct": 80.0,
                "maxLeverage": 10.0,
            },
        }
        llm = ScriptedCIOLLM({
            "draft": {
                "revision_summary": "反弹 1402-1428 做空，结构止损 1458，TP2=1323",
                "capital_plan": {"cash_reserve_pct": 40.0, "deployable_margin_usdt": 60.0, "max_single_trade_risk_pct": 2.0},
                "strategic_view": {"bias": "bearish", "macro_narrative": "空头趋势"},
                "tactical_view": {"regime": "trend", "summary": "反抽做空"},
                "action_plans": [{
                    "symbol": "ETHUSDT",
                    "scenario_group": "ETHUSDT:short_p0b",
                    "scenario_name": "共振阻力做空",
                    "direction": "short",
                    "trigger_type": "pullback_zone",
                    "entry_zone_low": 1402.0,
                    "entry_zone_high": 1428.0,
                    "order_type": "market",
                    "risk_pct_equity": 1.8,
                    "requested_leverage": 4.0,
                    "stop_loss_price": 1458.0,
                    "tp1_price": 1365.0,
                    "tp2_price": 1323.0,
                    "invalidation_price": 1458.0,
                    "thesis": "阻力带做空",
                }],
            },
            "confirm": [{
                "decision": "adjust",
                "adjusted_stop_loss_price": 1443.0,  # 试图为了凑赔率向内砍窄止损！必须被代码层硬拦截
                "reason": "试图砍窄止损到 1443 凑赔率",
            }],
            "post_mortem": {},
        })
        coord = PlaybookCoordinator(
            agent_id="p0b-agent",
            session_id="live:p0b-agent",
            store=store,
            cio_agent=PlaybookCIOAgent(llm=llm, strategy_config=cfg),
            strategy_config=cfg,
        )
        acct = _dummy_account(equity=100, balance=100, peak=100)
        t0 = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
        await coord.step(
            snapshot=SimpleNamespace(timestamp=t0, prices={"ETHUSDT": Decimal("1391.41")}, klines={}),
            account=acct,
            now=t0,
        )

        # 复现 16:00 K 线冲高 1413.5 后跌回 1397.54（跌出 1402 下沿）触发终审
        t1 = t0 + timedelta(hours=2)
        bar_16 = SimpleNamespace(
            open=Decimal("1402.0"),
            high=Decimal("1413.5"),
            low=Decimal("1392.04"),
            close=Decimal("1397.54"),
            volume=Decimal("16154"),
        )
        out1 = await coord.step(
            snapshot=SimpleNamespace(
                timestamp=t1,
                prices={"ETHUSDT": Decimal("1397.54")},
                current_bars={"ETHUSDT": bar_16},
                klines={"ETHUSDT": [bar_16]},
            ),
            account=acct,
            now=t1,
        )
        assert len(out1.decisions) == 1
        dec = out1.decisions[0]
        # 1) 防扫损结构止损严格锁定在 1458.0，绝不被砍窄到 1443.0！
        assert float(dec["stop_loss_price"]) == pytest.approx(1458.0, abs=1e-4)
        # 2) Maker 挂单必须抬升到区间 35% 以上（>= 1402 + 0.35*26 = 1411.1），严禁在最差底沿 1402 劣价成交！
        assert float(dec["limit_price"]) >= 1411.1 - 1e-4

    asyncio.run(exercise())


def test_p0c_watching_plan_shields_against_premature_minor_replan_sentinel():
    """P0-C 回归：复现 v33->v34，刚制定不足 90 分钟且主计划仍在 watching 时，次要 price_cross replan 哨兵不得推翻好单。"""
    from trader.playbook.schemas import TradingPlaybook, WakeupTrigger

    t0 = datetime(2026, 12, 5, 21, 0, tzinfo=timezone.utc)
    plan = ActionPlanItem(
        plan_id="plan-v33-short",
        symbol="ETHUSDT",
        scenario_name="浅反抽做空",
        direction="short",
        trigger_type="pullback_zone",
        entry_zone_low=1335.0,
        entry_zone_high=1355.0,
        stop_loss_price=1405.0,
        tp1_price=1265.0,
        tp2_price=1190.0,
        invalidation_price=1405.0,
        risk_pct_equity=1.5,
        requested_leverage=3.0,
        status="watching",
    )
    trig = WakeupTrigger(
        trigger_id="trig-minor-low",
        kind="price_cross",
        purpose="replan",
        symbol="ETHUSDT",
        direction="below",
        target_price=1262.0,
        label="跌破前低观察",
        one_shot=True,
    )
    pb = TradingPlaybook(
        playbook_id="pb-v33",
        session_id="test:v33",
        agent_id="agent-1",
        version=33,
        as_of=t0,
        next_tactical_review_at=t0 + timedelta(hours=12),
        next_strategic_review_at=t0 + timedelta(days=7),
        action_plans=[plan],
        wakeup_triggers=[trig],
    )
    watcher = PlaybookWatcher()
    acct = _dummy_account(equity=100, balance=100, peak=100, positions=[])
    cap_snap = {"capital_posture": "normal_accumulation", "goal_progress_pct": 0.0}
    snap = SimpleNamespace(
        timestamp=t0 + timedelta(minutes=60),
        prices={"ETHUSDT": Decimal("1295.54")},
        current_bars={
            "ETHUSDT": SimpleNamespace(
                open=Decimal("1282.0"),
                high=Decimal("1310.0"),
                low=Decimal("1243.0"),
                close=Decimal("1295.54"),
            )
        },
        klines={},
    )

    # 仅过 60 分钟（< 90 分钟保护窗口）：次要 replan 哨兵被屏蔽，保护 v33 1335-1355 主计划！
    res_60m = watcher.evaluate(
        playbook=pb,
        snapshot=snap,
        account=acct,
        capital_snapshot=cap_snap,
        now=t0 + timedelta(minutes=60),
    )
    assert res_60m.needs_replan is False
    assert res_60m.replan_reasons == []
    assert "防频繁刷版自毁好单" in (res_60m.updated_playbook.wakeup_triggers[0].triggered_reason or "")

    # 超过 90 分钟窗口（如 120 分钟后）：允许正常触发 replan
    res_120m = watcher.evaluate(
        playbook=pb,
        snapshot=snap,
        account=acct,
        capital_snapshot=cap_snap,
        now=t0 + timedelta(minutes=120),
    )
    assert res_120m.needs_replan is True
    assert any("AI 唤醒哨兵触发" in r for r in res_120m.replan_reasons)


def test_dual_brain_planner_executor_routing_and_4h_prompt():
    """方案 B 回归：验证双脑路由（主脑只做 4H+ 主计划、小脑只做盘中终审/防守）与分项计数。"""

    async def exercise():
        planner_llm = ScriptedCIOLLM({
            "draft": {
                "revision_summary": "4H阻力带主波段做空计划",
                "capital_plan": {"cash_reserve_pct": 40.0, "deployable_margin_usdt": 60.0, "max_single_trade_risk_pct": 2.0},
                "strategic_view": {
                    "bias": "bearish",
                    "falsification_price": 1665.0,
                    "macro_narrative": "4H/1D空头主波段",
                },
                "tactical_view": {"regime": "trend", "summary": "锚定4H摆动阻力做空"},
                "action_plans": [{
                    "symbol": "ETHUSDT",
                    "scenario_group": "ETHUSDT:4h_short",
                    "scenario_name": "4H主波段做空",
                    "direction": "short",
                    "trigger_type": "pullback_zone",
                    "entry_zone_low": 1520.0,
                    "entry_zone_high": 1545.0,
                    "stop_loss_price": 1588.0,
                    "tp1_price": 1455.0,
                    "tp2_price": 1360.0,
                    "invalidation_price": 1588.0,
                    "risk_pct_equity": 2.0,
                    "requested_leverage": 4.0,
                    "thesis": "4H大波段空头结构",
                }],
            },
        })
        executor_llm = ScriptedCIOLLM({
            "confirm": {"decision": "execute", "reason": "Checklist通过，执行主脑4H空单"},
        })
        captured_planner_sys: List[str] = []
        orig_planner_chat = planner_llm.chat_complete

        def _spy_planner_chat(messages, *args, **kwargs):
            captured_planner_sys.append(messages[0]["content"])
            return orig_planner_chat(messages, *args, **kwargs)

        planner_llm.chat_complete = _spy_planner_chat  # type: ignore[method-assign]

        cfg = {
            "symbols": ["ETHUSDT"],
            "decisionMode": "trader",
            "initialCapital": 100,
            "maxLeverage": 5,
            "traderConfig": {"executionMode": "live", "usePlaybook": True},
        }
        cio = PlaybookCIOAgent(
            llm=executor_llm,
            planner_llm=planner_llm,
            planner_model_name="claude-opus-4",
            executor_model_name="deepseek-chat",
            strategy_config=cfg,
        )
        t0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
        acct = _dummy_account(equity=100, balance=100, peak=100)
        cap_snap = compute_capital_snapshot(acct, cfg)
        snap = SimpleNamespace(timestamp=t0, prices={"ETHUSDT": Decimal("1500.0")}, klines={})

        pb = await cio.draft_or_revise_playbook(
            agent_id="dual-1",
            session_id="live:dual-1",
            previous_playbook=None,
            snapshot=snap,
            account=acct,
            capital_snapshot=cap_snap,
            symbols=["ETHUSDT"],
            directives=[],
            lessons=[],
            scope="strategic",
            as_of=t0,
        )
        assert planner_llm.calls == ["draft"]
        assert executor_llm.calls == []
        assert cio.planner_calls_made == 1
        assert cio.executor_calls_made == 0
        assert pb.planner_model_name == "claude-opus-4"
        assert pb.author_source == "ai_planner"
        assert captured_planner_sys and "4H 级别以上的高价值大波段" in captured_planner_sys[0]

        # 触发入场终审 -> 必须路由给小脑 executor_llm，不得惊动主脑 planner_llm！
        confirm = await cio.confirm_entry_trigger(
            plan=pb.action_plans[0],
            playbook=pb,
            snapshot=SimpleNamespace(timestamp=t0 + timedelta(hours=2), prices={"ETHUSDT": Decimal("1530.0")}, klines={}),
            account=acct,
            capital_snapshot=cap_snap,
            directives=[],
            lessons=[],
            as_of=t0 + timedelta(hours=2),
        )
        assert confirm.decision == "execute"
        assert planner_llm.calls == ["draft"]
        assert executor_llm.calls == ["confirm"]
        assert cio.planner_calls_made == 1
        assert cio.executor_calls_made == 1

    asyncio.run(exercise())


def test_manual_lock_suppresses_auto_replan_and_breaches_on_falsification():
    """方案 B 回归：人工主计划锁定时屏蔽定时/资讯自动重规划；击穿证伪价时按策略执行撤单暂停或自动移交主脑。"""

    async def exercise():
        from trader.playbook.schemas import TradingPlaybook

        t0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
        base_pb = TradingPlaybook(
            playbook_id="pb-manual-lock",
            session_id="live:ml-agent",
            agent_id="ml-agent",
            version=1,
            author_source="manual_json",
            planner_model_name="Claude Opus (Manual)",
            manual_lock=True,
            manual_lock_breach_policy="alert_and_pause",
            as_of=t0 - timedelta(days=2),
            next_tactical_review_at=t0 - timedelta(hours=1),  # 已严重逾期，非锁定态必触发 replan
            next_strategic_review_at=t0 - timedelta(hours=1),
            strategic_view={
                "bias": "bearish",
                "falsification_price": 1665.0,
                "falsification_condition": "4H站上1665空头证伪",
            },
            action_plans=[
                ActionPlanItem(
                    plan_id="pl-watch-1",
                    symbol="ETHUSDT",
                    scenario_name="4H阻力做空",
                    direction="short",
                    trigger_type="pullback_zone",
                    entry_zone_low=1520.0,
                    entry_zone_high=1545.0,
                    stop_loss_price=1680.0,
                    tp1_price=1455.0,
                    tp2_price=1360.0,
                    invalidation_price=1680.0,
                    risk_pct_equity=2.0,
                    requested_leverage=3.0,
                    status="watching",
                ),
                ActionPlanItem(
                    plan_id="pl-rest-1",
                    symbol="ETHUSDT",
                    scenario_name="预挂单",
                    direction="short",
                    trigger_type="pullback_zone",
                    entry_zone_low=1550.0,
                    entry_zone_high=1560.0,
                    stop_loss_price=1685.0,
                    tp1_price=1460.0,
                    tp2_price=1360.0,
                    invalidation_price=1685.0,
                    risk_pct_equity=2.0,
                    requested_leverage=3.0,
                    status="order_resting",
                    resting_order_id="ord-rest-99",
                    resting_order_price=1555.0,
                    resting_order_placed_at=t0 - timedelta(minutes=10),
                ),
            ],
        )

        # 1) 正常锁定期（价格 1500 未击穿 1665）：尽管定时复核已逾期且有新资讯，仍严格屏蔽自动 replan！
        watcher = PlaybookWatcher()
        acct = _dummy_account(equity=100, balance=100, peak=100)
        cap_snap = {"capital_posture": "normal_accumulation", "goal_progress_pct": 0.0}
        res_normal = watcher.evaluate(
            playbook=base_pb,
            snapshot=SimpleNamespace(timestamp=t0, prices={"ETHUSDT": Decimal("1500.0")}, klines={}),
            account=acct,
            capital_snapshot=cap_snap,
            now=t0,
            has_new_news=True,
        )
        assert res_normal.needs_replan is False
        assert res_normal.manual_lock_breached is False

        # 2) alert_and_pause 模式下击穿证伪价 1670 -> 撤除预挂单、暂停 watching 计划、绝不自动调主脑重规划！
        store1 = InMemoryPlaybookStore()
        await store1.save_playbook(base_pb.model_copy(deep=True))
        planner_spy = ScriptedCIOLLM({"draft": {}})
        cfg = {"symbols": ["ETHUSDT"], "decisionMode": "trader", "initialCapital": 100, "traderConfig": {"executionMode": "live"}}
        coord1 = PlaybookCoordinator(
            agent_id="ml-agent",
            session_id="live:ml-agent",
            store=store1,
            cio_agent=PlaybookCIOAgent(llm=planner_spy, strategy_config=cfg),
            strategy_config=cfg,
        )
        step1 = await coord1.step(
            snapshot=SimpleNamespace(timestamp=t0, prices={"ETHUSDT": Decimal("1670.0")}, klines={}),
            account=acct,
            now=t0,
            pending_orders=[{"orderId": "ord-rest-99", "symbol": "ETHUSDT", "price": 1555.0}],
        )
        assert planner_spy.calls == []
        assert step1.replanned is False
        assert any(d.get("action") == "cancel_order" and d.get("order_id") == "ord-rest-99" for d in step1.decisions)
        assert any(ev.get("type") == "manual_lock_breached_paused" for ev in step1.events)
        assert step1.playbook is not None
        assert step1.playbook.manual_lock_breached_at is not None
        st_map = {p.plan_id: p.status for p in step1.playbook.action_plans}
        assert st_map["pl-rest-1"] == "voided"
        assert st_map["pl-watch-1"] == "paused"

        # 3) auto_handover_planner 模式下击穿证伪价 1670 -> 自动解锁并移交主脑执行全量战略重审！
        pb_handover = base_pb.model_copy(deep=True)
        pb_handover.manual_lock_breach_policy = "auto_handover_planner"
        store2 = InMemoryPlaybookStore()
        await store2.save_playbook(pb_handover)
        planner_handover = ScriptedCIOLLM({
            "draft": {
                "revision_summary": "证伪后主脑接管转看多",
                "capital_plan": {"cash_reserve_pct": 40.0, "deployable_margin_usdt": 60.0, "max_single_trade_risk_pct": 2.0},
                "strategic_view": {"bias": "bullish", "falsification_price": 1580.0, "macro_narrative": "空头证伪转多"},
                "tactical_view": {"regime": "transition", "summary": "等待回踩确认"},
                "action_plans": [],
            }
        })
        coord2 = PlaybookCoordinator(
            agent_id="ml-agent",
            session_id="live:ml-agent",
            store=store2,
            cio_agent=PlaybookCIOAgent(llm=planner_handover, strategy_config=cfg),
            strategy_config=cfg,
        )
        step2 = await coord2.step(
            snapshot=SimpleNamespace(timestamp=t0, prices={"ETHUSDT": Decimal("1670.0")}, klines={}),
            account=acct,
            now=t0,
            pending_orders=[{"orderId": "ord-rest-99", "symbol": "ETHUSDT", "price": 1555.0}],
        )
        assert planner_handover.calls == ["draft"]
        assert step2.replanned is True
        assert any(ev.get("type") == "manual_lock_breached_handover" for ev in step2.events)
        assert step2.playbook is not None
        assert step2.playbook.manual_lock is False
        assert step2.playbook.strategic_view.bias == "bullish"

    asyncio.run(exercise())


def test_manual_playbook_json_parse_helper():
    """方案 B 回归：验证外部顶级模型带 Markdown 代码块的 JSON 粘贴解析。"""
    from app.v1.services.playbook_service import PlaybookService

    raw = '```json\n{"revision_summary": "4H主空", "strategic_view": {"bias": "bearish", "falsification_price": 1665}, "action_plans": []}\n```'
    parsed, err = PlaybookService._parse_manual_payload({"raw_json": raw, "manual_lock": True})
    assert err is None
    assert parsed is not None
    assert parsed["author_source"] == "manual_json"
    assert parsed["manual_lock"] is True
    assert parsed["strategic_view"]["falsification_price"] == 1665


def test_sniper_3d_sizing_formula_and_1d_counter_trend_downgrade():
    """V8 极简狙击：验证 R_final = R_base × M_trend × M_capital 三维公式、1D 逆势客观降级、连损 0.5× 及保护期禁逆势。"""
    from trader.playbook.sniper_sizing import evaluate_sniper_3d_sizing

    ov_1d_bear = {"timeframes": {"1d": {"ema_alignment": "bearish"}}}

    # 1) 顺 1D 空头做空 -> A级 1.0x，满上限 5x，TP1>=35%，允许滚仓
    d_a = evaluate_sniper_3d_sizing(
        direction="short",
        base_risk_pct=2.0,
        max_leverage=5.0,
        capital_posture="normal_accumulation",
        declared_alignment="with_macro",
        symbol_overview=ov_1d_bear,
        consecutive_losses=0,
        rr_to_tp2=2.8,
    )
    assert d_a.grade_code == "A"
    assert d_a.effective_risk_pct == 2.0
    assert d_a.effective_leverage_cap == 5.0
    assert d_a.min_tp1_close_ratio == 0.35
    assert d_a.allow_scale_in is True
    assert d_a.blocked_reason is None

    # 2) 1D 明确空头但 AI 声称顺势做多 -> 客观 1D 交叉核验强制降级为 C级·逆大势半仓修复（0.5x、3x、TP1>=60%）
    d_c = evaluate_sniper_3d_sizing(
        direction="long",
        base_risk_pct=2.0,
        max_leverage=5.0,
        capital_posture="normal_accumulation",
        declared_alignment="with_macro",
        symbol_overview=ov_1d_bear,
        consecutive_losses=0,
        rr_to_tp2=2.4,
    )
    assert d_c.grade_code == "C"
    assert d_c.trend_alignment == "counter_macro"
    assert d_c.auto_downgraded_from_1d is True
    assert d_c.effective_risk_pct == 1.0
    assert d_c.effective_leverage_cap == 3.0
    assert d_c.min_tp1_close_ratio == 0.60
    assert d_c.allow_scale_in is False
    assert d_c.blocked_reason is None

    # 3) 逆大势修复单若至 TP2 不足 2.0R -> 直接拦截放弃
    d_c_low_rr = evaluate_sniper_3d_sizing(
        direction="long",
        base_risk_pct=2.0,
        max_leverage=5.0,
        capital_posture="normal_accumulation",
        declared_alignment="counter_macro",
        symbol_overview=ov_1d_bear,
        rr_to_tp2=1.6,
    )
    assert d_c_low_rr.blocked_reason is not None and "2.0R" in d_c_low_rr.blocked_reason

    # 4) 临门锁盈期（profit_protection）严禁逆大势 C 级单
    d_c_prot = evaluate_sniper_3d_sizing(
        direction="long",
        base_risk_pct=2.0,
        max_leverage=5.0,
        capital_posture="profit_protection",
        declared_alignment="counter_macro",
        symbol_overview=ov_1d_bear,
        rr_to_tp2=3.0,
    )
    assert d_c_prot.blocked_reason is not None and "profit_protection" in d_c_prot.blocked_reason

    # 5) 大区间边界 B级 (0.75x) + 连损 2 笔止血 (0.5x) -> 2.0% × 0.75 × 0.5 = 0.75%，杠杆封顶 3x
    d_b_loss = evaluate_sniper_3d_sizing(
        direction="long",
        base_risk_pct=2.0,
        max_leverage=5.0,
        capital_posture="normal_accumulation",
        declared_alignment="range_boundary",
        symbol_overview={"timeframes": {"1d": {"ema_alignment": "mixed"}}},
        consecutive_losses=2,
        rr_to_tp2=2.5,
    )
    assert d_b_loss.grade_code == "B"
    assert d_b_loss.effective_risk_pct == 0.75
    assert d_b_loss.effective_leverage_cap == 3.0
    assert d_b_loss.min_tp1_close_ratio == 0.50


def test_sniper_mode_backtest_direct_limit_fill_zero_confirm_zero_postmortem():
    """V8 极简狙击端到端回测：验证直挂 Maker 限价单、精确中值成交、TP1/TP2 闭环，且全程 0 次入场终审与 0 次 LLM 复盘。"""
    from backtest.backtest_engine import BacktestConfig, BacktestEngine, KlineData

    async def exercise():
        t0 = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
        bars = [
            # Warmup bar (t0 - 1h): 使 t0 首拍具备已收盘历史 K 线
            KlineData(timestamp=t0 - timedelta(hours=1), open=Decimal("1505"), high=Decimal("1510"), low=Decimal("1498"), close=Decimal("1500"), volume=Decimal("900")),
            # Bar 0 (t0): 现价 1500 -> 主脑制定 1520-1540 做空狙击卡，当拍立即挂出 1530 Maker 限价单
            KlineData(timestamp=t0, open=Decimal("1500"), high=Decimal("1505"), low=Decimal("1495"), close=Decimal("1500"), volume=Decimal("1000")),
            # Bar 1 (t0+1h): 反抽至 1535 -> 精准成交 1530 Maker 限价空单
            KlineData(timestamp=t0 + timedelta(hours=1), open=Decimal("1500"), high=Decimal("1535"), low=Decimal("1498"), close=Decimal("1515"), volume=Decimal("1200")),
            # Bar 2 (t0+2h): 下破至 1450 -> 触发 TP1(1460) 分批止盈 + 移保本
            KlineData(timestamp=t0 + timedelta(hours=2), open=Decimal("1515"), high=Decimal("1518"), low=Decimal("1450"), close=Decimal("1455"), volume=Decimal("1500")),
            # Bar 3 (t0+3h): 续跌至 1370 -> 触发 TP2(1380) 全平止盈
            KlineData(timestamp=t0 + timedelta(hours=3), open=Decimal("1455"), high=Decimal("1460"), low=Decimal("1370"), close=Decimal("1375"), volume=Decimal("1800")),
            # Bar 4 (t0+4h): 平仓后确认 0 LLM post_mortem 并记录确定性 recent_trade_outcomes
            KlineData(timestamp=t0 + timedelta(hours=4), open=Decimal("1375"), high=Decimal("1385"), low=Decimal("1370"), close=Decimal("1380"), volume=Decimal("900")),
        ]

        sniper_llm = ScriptedCIOLLM({
            "draft": {
                "revision_summary": "4H 阻力带 1520-1540 顺势狙击空单",
                "capital_plan": {
                    "cash_reserve_pct": 20.0,
                    "deployable_margin_usdt": 800.0,
                    "max_single_trade_risk_pct": 2.0,
                    "symbol_budgets": [{"symbol": "ETHUSDT", "max_margin_usdt": 800.0, "max_risk_pct": 2.0}],
                },
                "strategic_view": {
                    "bias": "bearish",
                    "falsification_price": 1650.0,
                    "key_supports": [1380.0],
                    "key_resistances": [1540.0],
                },
                "tactical_view": {"regime": "trend", "summary": "反抽 1530 挂空，TP2 看 1380"},
                "action_plans": [
                    {
                        "symbol": "ETHUSDT",
                        "scenario_group": "ETHUSDT:sniper",
                        "scenario_name": "4H阻力带直挂空",
                        "direction": "short",
                        "macro_1d_trend": "bearish",
                        "trend_alignment": "with_macro",
                        "trigger_type": "pullback_zone",
                        "entry_zone_low": 1520.0,
                        "entry_zone_high": 1540.0,
                        "risk_pct_equity": 2.0,
                        "requested_leverage": 4.0,
                        "stop_loss_price": 1580.0,
                        "tp1_price": 1460.0,
                        "tp1_close_ratio": 0.4,
                        "move_sl_to_breakeven_on_tp1": True,
                        "tp2_price": 1380.0,
                        "invalidation_price": 1580.0,
                        "cancel_if_price": 1440.0,
                        "expires_hours": 48,
                        "thesis": "顺势 4H 阻力直挂 Maker 空单",
                    }
                ],
                "wakeup_triggers": [],
            }
        })

        strategy_cfg = {
            "symbols": ["ETHUSDT"],
            "decisionMode": "trader",
            "initialCapital": 1000,
            "maxLeverage": 5,
            "traderConfig": {
                "executionMode": "live",
                "sniperMode": True,
                "dynamicTp2Trailing": False,
                "baseRiskPerTradePct": 2.0,
                "enableAntiStopHuntBuffer": False,
                "enableWebNewsForPlaybook": False,
                "enableVolatilityShockWakeup": False,
                "tacticalReviewHours": 24,
            },
        }
        store = InMemoryPlaybookStore()
        cio = PlaybookCIOAgent(llm=sniper_llm, strategy_config=strategy_cfg)
        coord = PlaybookCoordinator(
            agent_id="sniper-bt",
            session_id="bt:sniper-bt",
            store=store,
            cio_agent=cio,
            strategy_config=strategy_cfg,
        )
        bt_cfg = BacktestConfig(
            symbols=["ETHUSDT"],
            start_time=t0,
            end_time=t0 + timedelta(hours=4),
            interval="1h",
            initial_capital=Decimal("1000"),
            strategy_config=strategy_cfg,
        )
        engine = BacktestEngine(bt_cfg, playbook_coordinator=coord)
        engine.load_klines("ETHUSDT", bars)
        await engine.run()

        # 关键断言：0 次入场终审 (confirm)、0 次盘中护仓、0 次 LLM 复盘 (post_mortem)！
        assert "confirm" not in sniper_llm.calls
        assert "post_mortem" not in sniper_llm.calls
        assert "position_guard" not in sniper_llm.calls
        assert sniper_llm.calls.count("draft") >= 1

        # 验证真实发生：1) 1530 精准 Maker 成交 2) TP1(1460) 减仓 3) TP2(1380) 全平止盈
        assert len(engine.account.trades) >= 3
        open_tr = engine.account.trades[0]
        assert open_tr.action == "open_short"
        assert float(open_tr.price) == pytest.approx(1530.0, abs=0.5)
        assert float(engine.account.equity) > 1000.0

        latest_pb = await store.get_latest_playbook("bt:sniper-bt")
        assert latest_pb is not None
        assert len(latest_pb.recent_trade_outcomes) >= 1
        assert float(latest_pb.recent_trade_outcomes[-1]["realized_pnl"]) > 0

    asyncio.run(exercise())


def test_sniper_mode_cancel_if_price_cancels_unfilled_resting_order():
    """V8 极简狙击：验证未成交预挂单在行情先触及 cancel_if_price 时 0-Token 自动撤单作废并唤醒重规划。"""
    from trader.playbook.schemas import (
        CapitalAllocationPlan,
        StrategicHorizonView,
        SymbolCapitalBudget,
        TacticalHorizonView,
        TradingPlaybook,
    )

    t0 = datetime(2026, 12, 10, 8, 0, tzinfo=timezone.utc)
    resting_short = ActionPlanItem(
        plan_id="pl-sniper-rest",
        symbol="ETHUSDT",
        scenario_group="ETHUSDT:sniper",
        scenario_name="等待反抽1535做空",
        direction="short",
        trigger_type="pullback_zone",
        entry_zone_low=1525.0,
        entry_zone_high=1545.0,
        order_type="limit",
        risk_pct_equity=2.0,
        requested_leverage=4.0,
        stop_loss_price=1590.0,
        tp1_price=1455.0,
        tp2_price=1360.0,
        invalidation_price=1590.0,
        cancel_if_price=1450.0,
        status="order_resting",
        resting_order_id="ord-sniper-1",
        resting_order_price=1535.0,
        resting_order_placed_at=t0 - timedelta(hours=1),
        created_at=t0 - timedelta(hours=1),
        expires_at=t0 + timedelta(hours=36),
    )
    pb = TradingPlaybook(
        agent_id="sniper-cxl",
        session_id="live:sniper-cxl",
        version=1,
        capital_plan=CapitalAllocationPlan(
            cash_reserve_pct=20.0,
            deployable_margin_usdt=80.0,
            max_single_trade_risk_pct=2.0,
            symbol_budgets=[SymbolCapitalBudget(symbol="ETHUSDT", max_margin_usdt=80.0, max_risk_pct=2.0)],
        ),
        strategic_view=StrategicHorizonView(bias="bearish", falsification_price=1665.0),
        tactical_view=TacticalHorizonView(regime="trend", summary="等待反抽 1535 空"),
        action_plans=[resting_short],
        as_of=t0 - timedelta(hours=1),
        next_tactical_review_at=t0 + timedelta(hours=12),
    )

    watcher = PlaybookWatcher()
    res = watcher.evaluate(
        playbook=pb,
        snapshot=SimpleNamespace(timestamp=t0, prices={"ETHUSDT": Decimal("1445.0")}, klines={}),
        account=_dummy_account(equity=100, balance=100, peak=100),
        capital_snapshot={"capital_posture": "normal_accumulation", "goal_progress_pct": 0.0},
        now=t0,
        trader_config={"sniperMode": True, "minInvalidationReplanMinutes": 0},
        pending_orders=[{"orderId": "ord-sniper-1", "symbol": "ETHUSDT", "price": 1535.0}],
    )
    assert len(res.cancel_order_actions) == 1
    assert res.cancel_order_actions[0]["order_id"] == "ord-sniper-1"
    assert res.updated_playbook is not None
    assert res.updated_playbook.action_plans[0].status == "invalidated"
    assert "未成交作废价" in (res.updated_playbook.action_plans[0].status_reason or "")
    assert res.needs_replan is True


def test_v8_postmortem_four_bug_fixes_regression():
    """V8 复盘 4 项底层 Bug 回归：
    1) 防扫损缓冲器绝不跨多个历史阶梯摆动高低点级联外推；
    2) 极简狙击 cancel_if_price 自动留足 1.5×1H ATR 防瀑布刷版呼吸带；
    3) 回测 playbook_resting_limit 预挂单尊重 48h 有效期不被 6h 截断；
    4) cancel_order 写入 cancelled 审计状态 + symbolPrices.startPrice 排除 30 天预热 K 线。
    """
    from backtest.backtest_engine import BacktestConfig, BacktestEngine, KlineData
    from trader.playbook.cio_agent import _apply_atr_and_swing_stop_buffer
    from trader.playbook.schemas import CapitalAllocationPlan, SymbolCapitalBudget

    # 1) 防扫损非级联验证：复现 74e373e9 v9 (SL=1612, 1H ATR=30, 4H 历史阶梯前高 [1625, 1665, 1698, 1726])
    sl_short = _apply_atr_and_swing_stop_buffer(
        stop_loss=1612.0,
        direction="short",
        entry_low=1510.0,
        entry_high=1550.0,
        symbol_overview={
            "timeframes": {
                "1h": {"atr14": 30.0},
                "4h": {"swing_resistances": [1625.0, 1665.0, 1698.0, 1726.0]},
            }
        },
    )
    # 仅越过紧邻 1625 (+15 = 1640)，绝不能级联跳到 1680 / 1713 / 1741！
    assert sl_short == pytest.approx(1640.0, abs=0.01)

    sl_long = _apply_atr_and_swing_stop_buffer(
        stop_loss=1530.0,
        direction="long",
        entry_low=1560.0,
        entry_high=1590.0,
        symbol_overview={
            "timeframes": {
                "1h": {"atr14": 30.0},
                "4h": {"swing_supports": [1518.0, 1480.0, 1440.0, 1400.0]},
            }
        },
    )
    assert sl_long == pytest.approx(1503.0, abs=0.01)

    # 2) cancel_if_price 防瀑布刷版呼吸带验证（现价 1410, ATR=30, AI 设过近 1395 -> 自动外推至 1365）
    cio = PlaybookCIOAgent(
        llm=ScriptedCIOLLM({}),
        strategy_config={
            "symbols": ["ETHUSDT"],
            "maxLeverage": 5,
            "traderConfig": {"sniperMode": True, "baseRiskPerTradePct": 2.0, "enableAntiStopHuntBuffer": False},
        },
    )
    t0 = datetime(2026, 12, 5, 8, 0, tzinfo=timezone.utc)
    cap_plan = CapitalAllocationPlan(
        cash_reserve_pct=20.0,
        deployable_margin_usdt=80.0,
        max_single_trade_risk_pct=2.0,
        symbol_budgets=[SymbolCapitalBudget(symbol="ETHUSDT", max_margin_usdt=80.0, max_risk_pct=2.0)],
    )
    sanitized_p = cio._sanitize_action_plan(
        raw_item={
            "symbol": "ETHUSDT",
            "direction": "short",
            "macro_1d_trend": "bearish",
            "trend_alignment": "with_macro",
            "trigger_type": "pullback_zone",
            "entry_zone_low": 1510.0,
            "entry_zone_high": 1550.0,
            "stop_loss_price": 1612.0,
            "tp1_price": 1410.0,
            "tp2_price": 1310.0,
            "invalidation_price": 1612.0,
            "cancel_if_price": 1395.0,
        },
        capital_plan=cap_plan,
        now_utc=t0,
        default_expires_hours=48,
        default_tp1_ratio=0.4,
        default_be_on_tp1=True,
        symbol_overview={
            "current_price": 1410.0,
            "timeframes": {"1h": {"atr14": 30.0, "close": 1410.0}, "1d": {"ema_alignment": "bearish"}},
        },
        sniper_mode=True,
        base_risk_pct=2.0,
    )
    assert sanitized_p is not None
    assert sanitized_p.cancel_if_price == pytest.approx(1365.0, abs=0.01)

    # 3) BacktestEngine 48h 狙击挂单不被 6h 截断 + 4) warmup K 线不污染 symbolPrices.startPrice + cancel_order 状态为 cancelled
    async def exercise_bt():
        bt_start = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
        bt_end = bt_start + timedelta(hours=10)
        cfg = {
            "symbols": ["ETHUSDT"],
            "decisionMode": "trader",
            "initialCapital": 100,
            "maxLeverage": 5,
            "traderConfig": {
                "executionMode": "live",
                "sniperMode": True,
                "baseRiskPerTradePct": 2.0,
                "enableAntiStopHuntBuffer": False,
                "enableWebNewsForPlaybook": False,
                "enableVolatilityShockWakeup": False,
                "tacticalReviewHours": 48,
            },
        }
        llm = ScriptedCIOLLM({
            "draft": {
                "revision_summary": "挂 1726 远端空单",
                "capital_plan": {
                    "cash_reserve_pct": 20.0,
                    "deployable_margin_usdt": 80.0,
                    "max_single_trade_risk_pct": 2.0,
                    "symbol_budgets": [{"symbol": "ETHUSDT", "max_margin_usdt": 80.0, "max_risk_pct": 2.0}],
                },
                "strategic_view": {"bias": "bearish", "falsification_price": 1850.0},
                "tactical_view": {"regime": "trend", "summary": "等反抽 1726 空"},
                "action_plans": [
                    {
                        "symbol": "ETHUSDT",
                        "scenario_group": "ETHUSDT:sniper",
                        "scenario_name": "4H阻力挂空",
                        "direction": "short",
                        "macro_1d_trend": "bearish",
                        "trend_alignment": "with_macro",
                        "trigger_type": "pullback_zone",
                        "entry_zone_low": 1716.0,
                        "entry_zone_high": 1736.0,
                        "stop_loss_price": 1770.0,
                        "tp1_price": 1612.0,
                        "tp2_price": 1540.0,
                        "invalidation_price": 1770.0,
                        "cancel_if_price": 1550.0,
                        "expires_hours": 48,
                        "thesis": "顺势 4H 阻力挂空",
                    }
                ],
                "wakeup_triggers": [],
            }
        })
        store = InMemoryPlaybookStore()
        coord = PlaybookCoordinator(
            agent_id="fix-bt",
            session_id="bt:fix-bt",
            store=store,
            cio_agent=PlaybookCIOAgent(llm=llm, strategy_config=cfg),
            strategy_config=cfg,
        )
        engine = BacktestEngine(
            BacktestConfig(
                symbols=["ETHUSDT"],
                start_time=bt_start,
                end_time=bt_end,
                interval="1h",
                initial_capital=Decimal("100"),
                strategy_config=cfg,
            ),
            playbook_coordinator=coord,
        )
        # 校验普通限价单仍按 6h 封顶，而 playbook_resting_limit 完整保留 48h
        req_48h = bt_start + timedelta(hours=48)
        assert engine._normalize_pending_order_expiry(bt_start, req_48h) == bt_start + timedelta(hours=6)
        assert engine._normalize_pending_order_expiry(
            bt_start, req_48h, execution_role="playbook_resting_limit"
        ) == req_48h

        # 构造 30 天前预热 bar（价格 2249.92）+ 10 小时回测窗口（1634.45 起，第 9h 跌穿 1550 触发撤单）
        bars = [
            KlineData(
                timestamp=bt_start - timedelta(days=30),
                open=Decimal("2249.92"),
                high=Decimal("2260.0"),
                low=Decimal("2240.0"),
                close=Decimal("2249.92"),
                volume=Decimal("500"),
            ),
            KlineData(
                timestamp=bt_start - timedelta(hours=1),
                open=Decimal("1635.0"),
                high=Decimal("1640.0"),
                low=Decimal("1630.0"),
                close=Decimal("1634.45"),
                volume=Decimal("1000"),
            ),
        ]
        for h in range(11):
            px = Decimal("1540.0") if h == 9 else Decimal("1634.45")
            bars.append(
                KlineData(
                    timestamp=bt_start + timedelta(hours=h),
                    open=px,
                    high=px + Decimal("5"),
                    low=px - Decimal("5"),
                    close=px,
                    volume=Decimal("1000"),
                )
            )
        engine.load_klines("ETHUSDT", bars)
        res = await engine.run()

        # 0h~8h 期间 48h 挂单应持续存活，绝不在第 6h 被强制过期重挂（全窗口在第 9h 撤单前仅提交 1 次！）
        pre_cxl_submits = [
            d for d in engine.decision_log
            if d.get("action") == "open_short" and d.get("timestamp", "") < (bt_start + timedelta(hours=9)).isoformat()
        ]
        assert len(pre_cxl_submits) == 1

        # 第 9h 触及 cancel_if_price=1550 触发的 cancel_order 审计状态应为 cancelled 而非 pending
        cxl_decs = [d for d in engine.decision_log if d.get("action") == "cancel_order"]
        assert len(cxl_decs) >= 1
        assert (cxl_decs[0].get("execution_result") or {}).get("status") == "cancelled"

        # symbolPrices.startPrice 必须为窗口起始价 1634.45，绝不能被 30 天前预热价 2249.92 污染
        assert res.statistics["symbolPrices"]["ETHUSDT"]["startPrice"] == pytest.approx(1634.45, abs=0.5)

    asyncio.run(exercise_bt())


def test_backtest_pending_limit_fill_no_same_bar_tp1_breakeven_self_stop():
    """回归 f635c20a 2026-12-03 21:00 Bug：
    限价挂单在 Bar T 成交的当拍及次拍回看 Bar T 时，严禁用开仓前 K 线/盘中预成交低点误触 TP1 移保本并被同高点自杀扫保本；
    同时保留入场当根原始硬止损保护，且后续真实跌破 TP1 与回抽保本均正常生效。
    """
    from backtest.backtest_engine import BacktestConfig, BacktestEngine, KlineData

    async def exercise():
        t0 = datetime(2026, 12, 3, 20, 0, tzinfo=timezone.utc)
        strategy_cfg = {
            "symbols": ["ETHUSDT"],
            "decisionMode": "trader",
            "initialCapital": 1000,
            "maxLeverage": 5,
            "traderConfig": {
                "executionMode": "live",
                "sniperMode": True,
                "baseRiskPerTradePct": 2.0,
                "enableAntiStopHuntBuffer": False,
                "enableWebNewsForPlaybook": False,
                "enableVolatilityShockWakeup": False,
                "tacticalReviewHours": 24,
            },
        }
        draft_payload = {
            "revision_summary": "4H 阻力 1556 狙击空单，TP1=1510，SL=1590",
            "capital_plan": {
                "cash_reserve_pct": 20.0,
                "deployable_margin_usdt": 800.0,
                "max_single_trade_risk_pct": 2.0,
                "symbol_budgets": [{"symbol": "ETHUSDT", "max_margin_usdt": 800.0, "max_risk_pct": 2.0}],
            },
            "strategic_view": {
                "bias": "bearish",
                "falsification_price": 1700.0,
                "key_supports": [1440.0],
                "key_resistances": [1560.0],
            },
            "tactical_view": {"regime": "trend", "summary": "反抽 1556 挂空，TP1 1510，TP2 1440"},
            "action_plans": [
                {
                    "symbol": "ETHUSDT",
                    "scenario_group": "ETHUSDT:sniper",
                    "scenario_name": "4H阻力1556直挂空",
                    "direction": "short",
                    "macro_1d_trend": "bearish",
                    "trend_alignment": "with_macro",
                    "trigger_type": "pullback_zone",
                    "entry_zone_low": 1552.0,
                    "entry_zone_high": 1560.0,
                    "risk_pct_equity": 2.0,
                    "requested_leverage": 4.0,
                    "stop_loss_price": 1590.0,
                    "tp1_price": 1510.0,
                    "tp1_close_ratio": 0.4,
                    "move_sl_to_breakeven_on_tp1": True,
                    "tp2_price": 1440.0,
                    "invalidation_price": 1595.0,
                    "cancel_if_price": 1420.0,
                    "expires_hours": 48,
                    "thesis": "顺势阻力挂空",
                }
            ],
            "wakeup_triggers": [],
        }

        # --- 场景 1：复现 2026-12-03 21:00 大阳反抽成交空单，验证当拍及次拍不误触 TP1/自杀保本，后续真实 TP1 与保本正常 ---
        bars = [
            # Warmup (19:00)
            KlineData(t0 - timedelta(hours=1), Decimal("1525"), Decimal("1530"), Decimal("1515"), Decimal("1520"), Decimal("1000")),
            # Bar 0 (20:00): 下探 1505 / 收 1509.99（低于 TP1=1510！），本拍提交 1556 Maker 限价空单
            KlineData(t0, Decimal("1520"), Decimal("1525"), Decimal("1505"), Decimal("1509.99"), Decimal("1000")),
            # Bar 1 (21:00): 复现 f635c20a 成交 K 线：O=1509.99, L=1507.0, H=1556.98, C=1548.94 -> 1556 限价空单成交！
            # 旧 Bug 会在这里用 Bar 0 (1505) 误触 TP1=1510 并把 SL 移到 1554.60，随即被同根 H=1556.98 自杀扫损！
            KlineData(t0 + timedelta(hours=1), Decimal("1509.99"), Decimal("1556.98"), Decimal("1507.0"), Decimal("1548.94"), Decimal("1500")),
            # Bar 2 (22:00): 价格在 1545-1560 震荡（从未再下破 1510），此时 prev_closed_bar=Bar 1 (L=1507<=1510)，
            # 也绝不能用 Bar 1 预成交低点 1507 误触延迟 TP1 或被 H=1560 扫保本！
            KlineData(t0 + timedelta(hours=2), Decimal("1548.94"), Decimal("1560.0"), Decimal("1545.0"), Decimal("1552.0"), Decimal("1200")),
            # Bar 3 (23:00): 入场后首次真实下跌至 L=1504.0 <= TP1(1510.0)
            KlineData(t0 + timedelta(hours=3), Decimal("1552.0"), Decimal("1555.0"), Decimal("1504.0"), Decimal("1520.0"), Decimal("1600")),
            # Bar 4 (00:00): 观测到 Bar 3 真实触及 TP1 -> 按 1510 减仓 40% 并移余仓 SL 至保本价 (~1554.75)
            KlineData(t0 + timedelta(hours=4), Decimal("1520.0"), Decimal("1530.0"), Decimal("1515.0"), Decimal("1525.0"), Decimal("1000")),
            # Bar 5 (01:00): 反抽至 H=1558.0 >= 保本 SL -> 正常触发余仓保本平仓
            KlineData(t0 + timedelta(hours=5), Decimal("1525.0"), Decimal("1558.0"), Decimal("1520.0"), Decimal("1550.0"), Decimal("1100")),
        ]
        store = InMemoryPlaybookStore()
        coord = PlaybookCoordinator(
            agent_id="sniper-same-bar-tp1",
            session_id="bt:sniper-same-bar-tp1",
            store=store,
            cio_agent=PlaybookCIOAgent(llm=ScriptedCIOLLM({"draft": draft_payload}), strategy_config=strategy_cfg),
            strategy_config=strategy_cfg,
        )
        engine = BacktestEngine(
            BacktestConfig(
                symbols=["ETHUSDT"],
                start_time=t0,
                end_time=t0 + timedelta(hours=5),
                interval="1h",
                initial_capital=Decimal("1000"),
                strategy_config=strategy_cfg,
            ),
            playbook_coordinator=coord,
        )
        engine.load_klines("ETHUSDT", bars)
        res = await engine.run()

        actions_by_ts = [(t.timestamp, t.action, float(t.price)) for t in res.trades]
        # 严格校验三笔成交的精确时点与动作：
        # 1) 21:00 只有 open_short @ 1556，绝无同拍 TP1 / 同拍自杀止损
        # 2) 22:00 零成交（不误用 Bar 1 预成交低点 1507 触发延迟 TP1）
        # 3) 00:00 才因 Bar 3 真实下探 1504 触发 reduce_short @ 1510
        # 4) 01:00 反抽 1558 正常触发余仓保本止损 close_short
        assert len(actions_by_ts) == 3, f"unexpected trades: {actions_by_ts}"
        assert actions_by_ts[0][0] == t0 + timedelta(hours=1)
        assert actions_by_ts[0][1] == "open_short"
        assert actions_by_ts[0][2] == pytest.approx(1556.0, abs=0.5)

        assert actions_by_ts[1][0] == t0 + timedelta(hours=4)
        assert actions_by_ts[1][1] == "reduce_short"
        assert actions_by_ts[1][2] == pytest.approx(1510.0, abs=0.5)

        assert actions_by_ts[2][0] == t0 + timedelta(hours=5)
        assert actions_by_ts[2][1] == "close_short"
        assert actions_by_ts[2][2] == pytest.approx(1554.75, abs=2.0)

        # --- 场景 2：限价成交当根若真实暴拉击穿原始硬止损 1590（H=1595），原始硬止损仍保守生效 ---
        bars_hard_sl = [
            KlineData(t0 - timedelta(hours=1), Decimal("1525"), Decimal("1530"), Decimal("1515"), Decimal("1520"), Decimal("1000")),
            KlineData(t0, Decimal("1520"), Decimal("1525"), Decimal("1505"), Decimal("1509.99"), Decimal("1000")),
            KlineData(t0 + timedelta(hours=1), Decimal("1509.99"), Decimal("1595.0"), Decimal("1507.0"), Decimal("1592.0"), Decimal("2000")),
        ]
        store2 = InMemoryPlaybookStore()
        coord2 = PlaybookCoordinator(
            agent_id="sniper-same-bar-sl",
            session_id="bt:sniper-same-bar-sl",
            store=store2,
            cio_agent=PlaybookCIOAgent(llm=ScriptedCIOLLM({"draft": draft_payload}), strategy_config=strategy_cfg),
            strategy_config=strategy_cfg,
        )
        engine2 = BacktestEngine(
            BacktestConfig(
                symbols=["ETHUSDT"],
                start_time=t0,
                end_time=t0 + timedelta(hours=1),
                interval="1h",
                initial_capital=Decimal("1000"),
                strategy_config=strategy_cfg,
            ),
            playbook_coordinator=coord2,
        )
        engine2.load_klines("ETHUSDT", bars_hard_sl)
        res2 = await engine2.run()
        actions2 = [(t.action, float(t.price)) for t in res2.trades]
        assert len(actions2) == 2, f"unexpected hard-sl trades: {actions2}"
        assert actions2[0][0] == "open_short"
        assert actions2[1][0] == "close_short"
        assert actions2[1][1] >= 1590.0

    asyncio.run(exercise())


def test_v8_1_four_system_patches_regression():
    """V8.1 全面回归：
    1) TP1 保本解锁护栏：sniperMode 下 >1.50R 的贪婪 TP1 自动拉回 1.15R（同时不改动 <=1.50R 的合理 TP1）；
    2) 100U 小账户防死锁：defensive_drawdown + 连损 2 笔不叠乘成 0.25×，且小账户略低于 10U 名义额在硬风控内自动兜底放行；
    3) 资金姿态防抖：defensive_drawdown 迟滞带 (50% 进 / 35% 出) + sniperMode 持仓期屏蔽浮盈亏引起的姿态重规划（达标 100% 除外）；
    4) 同价预挂单原单续存：定时复核输出同价/同止损计划时零撤单重挂，且后续触价正常成交并绑定新版计划。
    """
    from backtest.backtest_engine import BacktestConfig, BacktestEngine, KlineData
    from trader.playbook.schemas import (
        ActionPlanItem,
        CapitalAllocationPlan,
        StrategicHorizonView,
        TacticalHorizonView,
        TradingPlaybook,
    )
    from trader.playbook.sniper_sizing import evaluate_sniper_3d_sizing

    now = datetime(2026, 12, 19, 9, 0, tzinfo=timezone.utc)

    # --- 1) TP1 保本解锁护栏 ---
    cio_cfg = {
        "symbols": ["ETHUSDT"],
        "initialCapital": 100,
        "maxLeverage": 5,
        "traderConfig": {
            "sniperMode": True,
            "enableAntiStopHuntBuffer": False,
        },
        "hardRiskPolicy": {
            "allowedSymbols": ["ETHUSDT"],
            "maxRiskPerTradePct": 2.0,
            "maxLeverage": 5.0,
            "minOrderNotional": 10.0,
        },
    }
    cio = PlaybookCIOAgent(llm=ScriptedCIOLLM({}), strategy_config=cio_cfg)
    cap_plan = CapitalAllocationPlan(
        capital_posture="normal_accumulation",
        cash_reserve_pct=20.0,
        deployable_margin_usdt=80.0,
        max_single_trade_risk_pct=2.0,
    )
    # 复现 Neon v11: entry=1490, SL=1554 (64点), 原 TP1=1358 (2.06R > 1.50R) -> 自动校准至 1.15R = 1416.4
    plan_greedy = cio._sanitize_action_plan(
        raw_item={
            "symbol": "ETHUSDT",
            "scenario_group": "ETHUSDT:sniper",
            "scenario_name": "Neon v11 贪婪TP1",
            "direction": "short",
            "macro_1d_trend": "bearish",
            "trend_alignment": "with_macro",
            "trigger_type": "pullback_zone",
            "entry_zone_low": 1482.0,
            "entry_zone_high": 1498.0,
            "stop_loss_price": 1554.0,
            "tp1_price": 1358.0,
            "tp1_close_ratio": 0.4,
            "move_sl_to_breakeven_on_tp1": True,
            "tp2_price": 1258.0,
            "invalidation_price": 1554.0,
        },
        capital_plan=cap_plan,
        now_utc=now,
        default_expires_hours=48,
        default_tp1_ratio=0.4,
        default_be_on_tp1=True,
        sniper_mode=True,
        base_risk_pct=2.0,
    )
    assert plan_greedy is not None
    assert plan_greedy.tp1_price == pytest.approx(1490.0 - 64.0 * 1.15, abs=0.05)
    assert plan_greedy.tp2_price == pytest.approx(1258.0, abs=0.05)

    # 合理 1.25R TP1 不被改动
    plan_ok = cio._sanitize_action_plan(
        raw_item={
            "symbol": "ETHUSDT",
            "scenario_group": "ETHUSDT:sniper",
            "scenario_name": "务实TP1",
            "direction": "short",
            "macro_1d_trend": "bearish",
            "trend_alignment": "with_macro",
            "trigger_type": "pullback_zone",
            "entry_zone_low": 1496.0,
            "entry_zone_high": 1508.0,
            "stop_loss_price": 1546.0,
            "tp1_price": 1452.0,  # 50/44 = 1.14R <= 1.50R
            "tp1_close_ratio": 0.4,
            "move_sl_to_breakeven_on_tp1": True,
            "tp2_price": 1388.0,
            "invalidation_price": 1546.0,
        },
        capital_plan=cap_plan,
        now_utc=now,
        default_expires_hours=48,
        default_tp1_ratio=0.4,
        default_be_on_tp1=True,
        sniper_mode=True,
        base_risk_pct=2.0,
    )
    assert plan_ok is not None
    assert plan_ok.tp1_price == pytest.approx(1452.0, abs=0.05)

    # --- 2) 100U 小账户防死锁：不双重叠乘 + 最小名义额安全兜底 ---
    dir_dd_loss = evaluate_sniper_3d_sizing(
        direction="long",
        base_risk_pct=2.0,
        max_leverage=5.0,
        capital_posture="defensive_drawdown",
        declared_alignment="range_boundary",
        symbol_overview={"timeframes": {"1d": {"ema_alignment": "mixed"}}},
        consecutive_losses=2,
        rr_to_tp2=2.7,
    )
    assert dir_dd_loss.capital_multiplier == 0.5  # 严禁叠乘成 0.25
    assert dir_dd_loss.effective_risk_pct == 0.75  # 2.0 * 0.75 * 0.5 = 0.75%（而非 0.375%）

    # 即使风险被压低至 0.375%（算得名义额 7.48U < 10U），在硬风控 maxRiskPerTradePct=2% 内应安全抬升至 ~10.2U 通过 RiskKernel
    coord_small = PlaybookCoordinator(
        agent_id="small-100u",
        session_id="bt:small-100u",
        store=InMemoryPlaybookStore(),
        cio_agent=cio,
        strategy_config=cio_cfg,
    )
    acct_95 = _dummy_account(equity=95.89, balance=95.89, peak=100.0)
    pb_small = TradingPlaybook(
        agent_id="small-100u",
        session_id="bt:small-100u",
        version=12,
        capital_plan=CapitalAllocationPlan(
            capital_posture="defensive_drawdown",
            cash_reserve_pct=60.0,
            deployable_margin_usdt=38.0,
            max_single_trade_risk_pct=1.0,
        ),
        as_of=now,
    )
    plan_small = ActionPlanItem(
        symbol="ETHUSDT",
        scenario_group="ETHUSDT:sniper",
        scenario_name="100U宽止损回踩多",
        direction="long",
        trigger_type="pullback_zone",
        entry_zone_low=1465.0,
        entry_zone_high=1485.0,
        order_type="limit",
        risk_pct_equity=0.375,
        requested_leverage=3.0,
        stop_loss_price=1404.0,
        tp1_price=1562.0,
        tp2_price=1658.0,
        invalidation_price=1404.0,
    )
    cap_snap_95 = compute_capital_snapshot(acct_95, cio_cfg, coord_small.policy)
    cand_small = coord_small._build_entry_decision(
        plan=plan_small,
        playbook=pb_small,
        snapshot=SimpleNamespace(timestamp=now, prices={"ETHUSDT": Decimal("1543.0")}, klines={}),
        account=acct_95,
        capital_snapshot=cap_snap_95,
        confirm_reason="test small account",
        force_limit_price=1475.0,
        override_order_type="limit",
    )
    assert cand_small is not None
    assert cand_small["quantity"] * 1475.0 >= 10.0
    rk_eval = coord_small.risk_kernel.evaluate(cand_small, acct_95, {"ETHUSDT": Decimal("1543.0")})
    assert rk_eval.approved is True

    # --- 3) 资金姿态迟滞带 + sniperMode 持仓静默 ---
    hyst_cfg = {
        "initialCapital": 100,
        "targetProfit": {"type": "fixed", "value": 500},
        "hardRiskPolicy": {"maxDrawdownPct": 8.0},
    }
    # 4.1% 回撤 (>= 4.0% = 50%×8%) -> 进入 defensive_drawdown
    snap_enter = compute_capital_snapshot(
        _dummy_account(equity=95.9, balance=95.9, peak=100.0),
        hyst_cfg,
        previous_posture="normal_accumulation",
    )
    assert snap_enter["capital_posture"] == "defensive_drawdown"
    # 修复至 3.5% 回撤（仍在 2.8%~4.0% 迟滞带内）-> 保持 defensive_drawdown，不仰卧起坐
    snap_hold_dd = compute_capital_snapshot(
        _dummy_account(equity=96.5, balance=96.5, peak=100.0),
        hyst_cfg,
        previous_posture="defensive_drawdown",
    )
    assert snap_hold_dd["capital_posture"] == "defensive_drawdown"
    # 修复至 2.5% 回撤 (< 2.8% = 35%×8%) -> 正式退出防御期
    snap_exit_dd = compute_capital_snapshot(
        _dummy_account(equity=97.5, balance=97.5, peak=100.0),
        hyst_cfg,
        previous_posture="defensive_drawdown",
    )
    assert snap_exit_dd["capital_posture"] == "normal_accumulation"

    # sniperMode 持仓中，普通姿态变化不触发重规划，但 goal_achieved 仍立即唤醒
    w = PlaybookWatcher()
    open_pos = SimpleNamespace(
        symbol="ETHUSDT",
        side="short",
        quantity=Decimal("0.05"),
        entry_price=Decimal("1527.0"),
        leverage=Decimal("5"),
        margin_used=Decimal("15.27"),
        unrealized_pnl=Decimal("-0.5"),
        trade_plan={"stop_loss_price": 1556.0},
    )
    pb_in_pos = TradingPlaybook(
        agent_id="sniper-hyst",
        session_id="bt:sniper-hyst",
        version=12,
        capital_plan=CapitalAllocationPlan(capital_posture="normal_accumulation"),
        strategic_view=StrategicHorizonView(bias="bearish", falsification_price=1600.0),
        tactical_view=TacticalHorizonView(updated_at=now),
        action_plans=[
            ActionPlanItem(
                symbol="ETHUSDT",
                scenario_group="ETHUSDT:sniper",
                direction="short",
                risk_pct_equity=2.0,
                entry_zone_low=1514.0,
                entry_zone_high=1540.0,
                stop_loss_price=1556.0,
                current_stop_loss=1556.0,
                tp1_price=1470.0,
                tp2_price=1418.0,
                invalidation_price=1556.0,
                status="in_position",
                entry_price=1527.0,
                entry_quantity=0.05,
                entry_time=now - timedelta(hours=2),
            )
        ],
        as_of=now,
        next_tactical_review_at=now + timedelta(hours=12),
        next_strategic_review_at=now + timedelta(days=7),
    )
    acct_in_pos = _dummy_account(equity=95.5, balance=80.0, peak=100.0, positions=[open_pos])
    res_silent = w.evaluate(
        playbook=pb_in_pos,
        snapshot=SimpleNamespace(timestamp=now + timedelta(hours=1), prices={"ETHUSDT": Decimal("1530.0")}, klines={}),
        account=acct_in_pos,
        capital_snapshot={"capital_posture": "defensive_drawdown", "goal_progress_pct": -0.9},
        now=now + timedelta(hours=1),
        trader_config={"sniperMode": True, "enableVolatilityShockWakeup": False},
    )
    assert res_silent.needs_replan is False

    res_goal = w.evaluate(
        playbook=pb_in_pos,
        snapshot=SimpleNamespace(timestamp=now + timedelta(hours=1), prices={"ETHUSDT": Decimal("1530.0")}, klines={}),
        account=acct_in_pos,
        capital_snapshot={"capital_posture": "goal_achieved", "goal_progress_pct": 100.5},
        now=now + timedelta(hours=1),
        trader_config={"sniperMode": True, "enableVolatilityShockWakeup": False},
    )
    assert res_goal.needs_replan is True

    # --- 4) 同价预挂单原单续存（Keep-In-Place）端到端验证 ---
    async def exercise_keep_in_place():
        t0 = datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc)
        same_plan_draft = {
            "revision_summary": "维持 1536 顺势高空狙击单",
            "capital_plan": {
                "cash_reserve_pct": 20.0,
                "deployable_margin_usdt": 80.0,
                "max_single_trade_risk_pct": 2.0,
                "symbol_budgets": [{"symbol": "ETHUSDT", "max_margin_usdt": 80.0, "max_risk_pct": 2.0}],
            },
            "strategic_view": {"bias": "bearish", "falsification_price": 1600.0, "key_supports": [1408.0], "key_resistances": [1544.0]},
            "tactical_view": {"regime": "range", "summary": "维持 1536 挂空"},
            "action_plans": [
                {
                    "symbol": "ETHUSDT",
                    "scenario_group": "ETHUSDT:sniper",
                    "scenario_name": "4H阻力1536顺势空",
                    "direction": "short",
                    "macro_1d_trend": "bearish",
                    "trend_alignment": "with_macro",
                    "trigger_type": "pullback_zone",
                    "entry_zone_low": 1528.0,
                    "entry_zone_high": 1544.0,
                    "risk_pct_equity": 2.0,
                    "requested_leverage": 5.0,
                    "stop_loss_price": 1572.0,
                    "tp1_price": 1490.0,
                    "tp1_close_ratio": 0.4,
                    "move_sl_to_breakeven_on_tp1": True,
                    "tp2_price": 1408.0,
                    "invalidation_price": 1572.0,
                    "cancel_if_price": 1410.0,
                    "expires_hours": 48,
                    "thesis": "共振强压顺势空",
                }
            ],
            "wakeup_triggers": [],
        }
        bt_strategy_cfg = {
            "symbols": ["ETHUSDT"],
            "decisionMode": "trader",
            "initialCapital": 100,
            "maxLeverage": 5,
            "traderConfig": {
                "executionMode": "live",
                "sniperMode": True,
                "baseRiskPerTradePct": 2.0,
                "enableAntiStopHuntBuffer": False,
                "enableWebNewsForPlaybook": False,
                "enableVolatilityShockWakeup": False,
                "tacticalReviewHours": 1,  # 1 小时后强制触发 v2 复核
            },
        }
        store_k = InMemoryPlaybookStore()
        coord_k = PlaybookCoordinator(
            agent_id="sniper-keep",
            session_id="bt:sniper-keep",
            store=store_k,
            cio_agent=PlaybookCIOAgent(
                llm=ScriptedCIOLLM({"draft": [same_plan_draft, same_plan_draft]}),
                strategy_config=bt_strategy_cfg,
            ),
            strategy_config=bt_strategy_cfg,
        )
        bars_k = [
            KlineData(t0 - timedelta(hours=1), Decimal("1485"), Decimal("1490"), Decimal("1475"), Decimal("1480"), Decimal("1000")),
            # t0 (v1): 首次提交 1536 限价空单
            KlineData(t0, Decimal("1480"), Decimal("1488"), Decimal("1470"), Decimal("1475"), Decimal("1000")),
            # t0+1h (v2): 触发定时复核，输出完全相同的 1536/SL=1572 计划 -> 原单续存，0 撤单 0 重挂！
            KlineData(t0 + timedelta(hours=1), Decimal("1475"), Decimal("1490"), Decimal("1472"), Decimal("1485"), Decimal("1000")),
            # t0+2h: 反抽冲高至 1542 -> 复用的原挂单精准成交并绑定到 v2 计划！
            KlineData(t0 + timedelta(hours=2), Decimal("1485"), Decimal("1542"), Decimal("1482"), Decimal("1530"), Decimal("1500")),
        ]
        engine_k = BacktestEngine(
            BacktestConfig(
                symbols=["ETHUSDT"],
                start_time=t0,
                end_time=t0 + timedelta(hours=2),
                interval="1h",
                initial_capital=Decimal("100"),
                strategy_config=bt_strategy_cfg,
            ),
            playbook_coordinator=coord_k,
        )
        engine_k.load_klines("ETHUSDT", bars_k)
        res_k = await engine_k.run()

        # 断言 v1 + v2 全程：0 次撤单、仅 1 次挂单提交，且发出 sniper_resting_limit_reused 事件
        cancel_decs = [d for d in engine_k.decision_log if d.get("action") == "cancel_order"]
        submit_decs = [
            d for d in engine_k.decision_log
            if d.get("action") == "open_short" and (d.get("execution_result") or {}).get("status") == "submitted"
        ]
        assert len(cancel_decs) == 0, f"expected 0 cancels, got {cancel_decs}"
        assert len(submit_decs) == 1, f"expected 1 submission, got {len(submit_decs)}"
        assert any(ev.get("type") == "sniper_resting_limit_reused" for ev in engine_k._playbook_events)

        # 断言复用的原单在 t0+2h 正常成交且 v2 计划同步推进为 in_position（末尾自动结算平仓不影响开仓校验）
        open_trades_k = [t for t in res_k.trades if t.action == "open_short"]
        assert len(open_trades_k) == 1
        assert float(open_trades_k[0].price) == pytest.approx(1536.0, abs=0.5)
        latest_pb_k = await store_k.get_latest_playbook("bt:sniper-keep")
        assert latest_pb_k is not None and latest_pb_k.version == 2
        assert latest_pb_k.action_plans[0].status == "in_position"

    asyncio.run(exercise_keep_in_place())


def test_v8_1_1_dual_side_range_straddle_oco_and_keep_on_empty_plans():
    """V8.1.1 微瑕收口回归：
    1) 震荡区间允许同一标的上下沿双挂（同 scenario_group 相反方向），t0 当拍同时挂出空单+多单；
    2) t0+1h 复核时模型摘要声明“维持现有双边挂单”但输出 action_plans: []，自动整组续存 0 撤单 0 重挂；
    3) t0+2h 上沿空单率先成交后，自动 OCO 互斥撤除下沿反向多单，挂单池归零。
    """
    from backtest.backtest_engine import BacktestConfig, BacktestEngine, KlineData

    async def exercise():
        t0 = datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc)
        draft_v1_straddle = {
            "revision_summary": "4H 1412-1535 区间震荡，上下沿同时双挂 Maker 限价单",
            "capital_plan": {
                "cash_reserve_pct": 20.0,
                "deployable_margin_usdt": 80.0,
                "max_single_trade_risk_pct": 2.0,
                "symbol_budgets": [{"symbol": "ETHUSDT", "max_margin_usdt": 80.0, "max_risk_pct": 2.0}],
            },
            "strategic_view": {"bias": "neutral", "falsification_price": 1580.0, "key_supports": [1412.0], "key_resistances": [1535.0]},
            "tactical_view": {"regime": "range", "summary": "上下沿双挂等边界触发"},
            "action_plans": [
                {
                    "symbol": "ETHUSDT",
                    "scenario_group": "ETHUSDT:sniper",
                    "scenario_name": "上沿阻力挂空",
                    "direction": "short",
                    "macro_1d_trend": "range",
                    "trend_alignment": "range_boundary",
                    "trigger_type": "pullback_zone",
                    "entry_zone_low": 1520.0,
                    "entry_zone_high": 1535.0,
                    "risk_pct_equity": 1.5,
                    "requested_leverage": 4.0,
                    "stop_loss_price": 1562.0,
                    "tp1_price": 1488.0,
                    "tp1_close_ratio": 0.5,
                    "move_sl_to_breakeven_on_tp1": True,
                    "tp2_price": 1420.0,
                    "invalidation_price": 1562.0,
                    "cancel_if_price": 1410.0,
                    "expires_hours": 48,
                    "thesis": "区间上沿挂空",
                },
                {
                    "symbol": "ETHUSDT",
                    "scenario_group": "ETHUSDT:sniper",
                    "scenario_name": "下沿支撑挂多",
                    "direction": "long",
                    "macro_1d_trend": "range",
                    "trend_alignment": "range_boundary",
                    "trigger_type": "pullback_zone",
                    "entry_zone_low": 1412.0,
                    "entry_zone_high": 1425.0,
                    "risk_pct_equity": 1.5,
                    "requested_leverage": 4.0,
                    "stop_loss_price": 1388.0,
                    "tp1_price": 1455.0,
                    "tp1_close_ratio": 0.5,
                    "move_sl_to_breakeven_on_tp1": True,
                    "tp2_price": 1515.0,
                    "invalidation_price": 1388.0,
                    "cancel_if_price": 1545.0,
                    "expires_hours": 48,
                    "thesis": "区间下沿挂多",
                },
            ],
            "wakeup_triggers": [],
        }
        draft_v2_keep_empty = {
            "revision_summary": "维持现有双边挂单，现价居中不开新仓",
            "capital_plan": {
                "cash_reserve_pct": 20.0,
                "deployable_margin_usdt": 80.0,
                "max_single_trade_risk_pct": 2.0,
                "symbol_budgets": [{"symbol": "ETHUSDT", "max_margin_usdt": 80.0, "max_risk_pct": 2.0}],
            },
            "strategic_view": {"bias": "neutral", "falsification_price": 1580.0, "key_supports": [1412.0], "key_resistances": [1535.0]},
            "tactical_view": {"regime": "range", "summary": "现价居中，保留现有上下沿双边挂单"},
            "action_plans": [],
            "wakeup_triggers": [],
        }
        cfg = {
            "symbols": ["ETHUSDT"],
            "decisionMode": "trader",
            "initialCapital": 100,
            "maxLeverage": 5,
            "traderConfig": {
                "executionMode": "live",
                "sniperMode": True,
                "baseRiskPerTradePct": 2.0,
                "enableAntiStopHuntBuffer": False,
                "enableWebNewsForPlaybook": False,
                "enableVolatilityShockWakeup": False,
                "tacticalReviewHours": 1,
            },
        }
        store = InMemoryPlaybookStore()
        coord = PlaybookCoordinator(
            agent_id="sniper-straddle",
            session_id="bt:sniper-straddle",
            store=store,
            cio_agent=PlaybookCIOAgent(
                llm=ScriptedCIOLLM({"draft": [draft_v1_straddle, draft_v2_keep_empty]}),
                strategy_config=cfg,
            ),
            strategy_config=cfg,
        )
        bars = [
            KlineData(t0 - timedelta(hours=1), Decimal("1480"), Decimal("1485"), Decimal("1470"), Decimal("1475"), Decimal("1000")),
            # t0 (v1): 同时挂出 1527.5 空单 + 1418.5 多单
            KlineData(t0, Decimal("1475"), Decimal("1488"), Decimal("1468"), Decimal("1478"), Decimal("1000")),
            # t0+1h (v2): 定时复核摘要声明“维持”但 action_plans=[] -> 两笔挂单整组原单续存，0 撤单 0 重挂
            KlineData(t0 + timedelta(hours=1), Decimal("1478"), Decimal("1492"), Decimal("1470"), Decimal("1486"), Decimal("1000")),
            # t0+2h: 上冲 1532 -> 上沿空单 @ 1527.5 成交，并自动 OCO 撤除下沿 1418.5 多单！
            KlineData(t0 + timedelta(hours=2), Decimal("1486"), Decimal("1532"), Decimal("1482"), Decimal("1520"), Decimal("1500")),
        ]
        engine = BacktestEngine(
            BacktestConfig(
                symbols=["ETHUSDT"],
                start_time=t0,
                end_time=t0 + timedelta(hours=2),
                interval="1h",
                initial_capital=Decimal("100"),
                strategy_config=cfg,
            ),
            playbook_coordinator=coord,
        )
        engine.load_klines("ETHUSDT", bars)
        res = await engine.run()

        # 1) t0 当拍即挂出 1 空 + 1 多，且 v2 复核期间 0 撤单 0 重挂
        submits = [
            d for d in engine.decision_log
            if d.get("action") in {"open_short", "open_long"}
            and (d.get("execution_result") or {}).get("status") == "submitted"
        ]
        assert len(submits) == 2, f"expected 2 straddle submits, got {submits}"
        assert {d["action"] for d in submits} == {"open_short", "open_long"}
        assert all(d.get("timestamp", "").startswith("2026-12-14T00:00:00") for d in submits)

        cancel_decs = [d for d in engine.decision_log if d.get("action") == "cancel_order"]
        assert len(cancel_decs) == 0, f"v2 should inherit both resting orders without cancelling, got {cancel_decs}"

        inherited_evs = [
            ev for ev in engine._playbook_events
            if ev.get("type") == "sniper_resting_limit_reused" and ev.get("inherited_on_empty_plans")
        ]
        assert len(inherited_evs) == 2

        # 2) t0+2h 上沿空单成交，且同组下沿多单被 OCO 自动撤销（pending_orders 清空，plan 状态分别为 in_position / voided）
        open_shorts = [t for t in res.trades if t.action == "open_short"]
        assert len(open_shorts) == 1
        assert float(open_shorts[0].price) == pytest.approx(1527.5, abs=0.5)
        assert len(engine.pending_orders) == 0
        latest_pb = await store.get_latest_playbook("bt:sniper-straddle")
        assert latest_pb is not None and latest_pb.version == 2
        st_by_dir = {p.direction: p.status for p in latest_pb.action_plans}
        assert st_by_dir == {"short": "in_position", "long": "voided"}

    asyncio.run(exercise())


def test_v8_2_four_tier_trading_style_effective_leverage_and_liq_guard():
    """V8.2 四档实际杠杆风格（保守≤1x / 平衡0~5x / 激进5~10x / 超激进≥20x且≤maxLeverage）全链路回归测试。"""
    from types import SimpleNamespace
    from app.v1.schemas.trading_agent_schema import StrategyConfigSchema
    from trader.playbook.schemas import CapitalAllocationPlan, StrategicHorizonView, TacticalHorizonView, TradingPlaybook
    from trader.playbook.sniper_sizing import evaluate_sniper_3d_sizing, resolve_style_effective_leverage
    from trader.risk_kernel import RiskKernel

    # 1) Pydantic 校验：ultra_aggressive 要求 maxLeverage >= 20
    with pytest.raises(ValueError, match="20x"):
        StrategyConfigSchema(tradingStyle="ultra_aggressive", maxLeverage=10)
    ok_ultra = StrategyConfigSchema(tradingStyle="ultra_aggressive", maxLeverage=25)
    assert ok_ultra.maxLeverage == 25.0

    # 2) 四档实际杠杆精确映射
    # 保守：≤ 1x
    assert resolve_style_effective_leverage(trading_style="conservative", max_leverage=1, trend_multiplier=1.0, capital_multiplier=1.0)[:2] == (1.0, 1.0)
    assert resolve_style_effective_leverage(trading_style="conservative", max_leverage=1, trend_multiplier=0.75, capital_multiplier=1.0)[:2] == (0.75, 1.0)
    assert resolve_style_effective_leverage(trading_style="conservative", max_leverage=1, trend_multiplier=0.5, capital_multiplier=1.0)[:2] == (0.5, 1.0)

    # 平衡：0 ~ 5x
    assert resolve_style_effective_leverage(trading_style="balanced", max_leverage=10, trend_multiplier=1.0, capital_multiplier=1.0)[:2] == (5.0, 6.0)
    assert resolve_style_effective_leverage(trading_style="balanced", max_leverage=10, trend_multiplier=0.75, capital_multiplier=1.0)[:2] == (3.75, 5.0)
    assert resolve_style_effective_leverage(trading_style="balanced", max_leverage=10, trend_multiplier=0.5, capital_multiplier=1.0)[:2] == (2.5, 3.0)

    # 激进：5 ~ 10x
    assert resolve_style_effective_leverage(trading_style="aggressive", max_leverage=15, trend_multiplier=1.0, capital_multiplier=1.0)[:2] == (10.0, 12.0)
    assert resolve_style_effective_leverage(trading_style="aggressive", max_leverage=15, trend_multiplier=0.75, capital_multiplier=1.0)[:2] == (7.5, 9.0)
    assert resolve_style_effective_leverage(trading_style="aggressive", max_leverage=15, trend_multiplier=0.5, capital_multiplier=1.0)[:2] == (5.0, 6.0)

    # 超激进：≥ 20x 且严格 ≤ maxLeverage
    assert resolve_style_effective_leverage(trading_style="ultra_aggressive", max_leverage=25, trend_multiplier=1.0, capital_multiplier=1.0)[:2] == (25.0, 25.0)
    assert resolve_style_effective_leverage(trading_style="ultra_aggressive", max_leverage=25, trend_multiplier=0.75, capital_multiplier=1.0)[:2] == (22.5, 25.0)
    assert resolve_style_effective_leverage(trading_style="ultra_aggressive", max_leverage=25, trend_multiplier=0.5, capital_multiplier=1.0)[:2] == (20.0, 24.0)
    assert resolve_style_effective_leverage(trading_style="ultra_aggressive", max_leverage=20, trend_multiplier=1.0, capital_multiplier=1.0)[:2] == (20.0, 20.0)

    # 3) CIO + Coordinator + RiskKernel 端到端 100U 名义价值 & 防爆仓止损护栏验证
    now = datetime(2026, 12, 26, 8, 0, tzinfo=timezone.utc)
    acct_100 = _dummy_account(equity=100.0, balance=100.0, peak=100.0)
    snap_1600 = SimpleNamespace(prices={"ETHUSDT": 1600.0}, multi_tf_klines={}, klines={})
    cap_plan = CapitalAllocationPlan(
        current_equity_usdt=100.0,
        available_balance_usdt=100.0,
        capital_posture="normal_accumulation",
        cash_reserve_pct=40.0,
        deployable_margin_usdt=60.0,
        max_single_trade_risk_pct=2.0,
    )

    def _run_case(style: str, max_lev: float, alignment: str, raw_sl: float = 1660.0):
        cfg = {
            "symbols": ["ETHUSDT"],
            "tradingStyle": style,
            "initialCapital": 100.0,
            "maxLeverage": max_lev,
            "maxPositionRatio": 60.0,  # 验证即使遗留 60% 也不会在 sniperMode 下截断目标实际杠杆
            "traderConfig": {
                "sniperMode": True,
                "enableAntiStopHuntBuffer": False,
            },
            "hardRiskPolicy": {
                "allowedSymbols": ["ETHUSDT"],
                "maxDrawdownPct": 15.0,
            },
        }
        cio = PlaybookCIOAgent(llm=ScriptedCIOLLM({}), strategy_config=cfg)
        plan = cio._sanitize_action_plan(
            raw_item={
                "symbol": "ETHUSDT",
                "scenario_group": "ETHUSDT:sniper",
                "scenario_name": f"{style}-{alignment}",
                "direction": "short",
                "macro_1d_trend": "bearish" if alignment == "with_macro" else "range",
                "trend_alignment": alignment,
                "trigger_type": "pullback_zone",
                "entry_zone_low": 1595.0,
                "entry_zone_high": 1605.0,
                "stop_loss_price": raw_sl,
                "tp1_price": 1530.0,
                "tp1_close_ratio": 0.4,
                "move_sl_to_breakeven_on_tp1": True,
                "tp2_price": 1440.0,
                "invalidation_price": raw_sl,
            },
            capital_plan=cap_plan,
            now_utc=now,
            default_expires_hours=48,
            default_tp1_ratio=0.4,
            default_be_on_tp1=True,
            sniper_mode=True,
            base_risk_pct=2.0,
        )
        assert plan is not None
        coord = PlaybookCoordinator(
            agent_id=f"ag-{style}",
            session_id=f"bt:{style}",
            store=InMemoryPlaybookStore(),
            cio_agent=cio,
            strategy_config=cfg,
        )
        pb = TradingPlaybook(
            agent_id=f"ag-{style}",
            session_id=f"bt:{style}",
            version=1,
            capital_plan=cap_plan,
            strategic_view=StrategicHorizonView(bias="bearish"),
            tactical_view=TacticalHorizonView(regime="trend"),
            action_plans=[plan],
        )
        dec = coord._build_entry_decision(
            plan=plan,
            playbook=pb,
            snapshot=snap_1600,
            account=acct_100,
            capital_snapshot={"current_equity_usdt": 100.0, "available_balance_usdt": 100.0},
            confirm_reason="test",
            force_limit_price=1600.0,
        )
        assert dec is not None
        rk = RiskKernel.from_strategy_config(cfg)
        ev = rk.evaluate(dec, acct_100, {"ETHUSDT": 1600.0})
        assert ev.approved, f"{style} rejected by RiskKernel: {ev.violations}"
        approved_qty = float(ev.approved_decision["quantity"])
        actual_eff_lev = (approved_qty * 1600.0) / 100.0
        return plan, ev.approved_decision, actual_eff_lev

    # 保守 A级 -> 实际杠杆 ≤ 1.0x（留 5% 缓冲 = 0.95x）
    p_cons, d_cons, eff_cons = _run_case("conservative", 1.0, "with_macro", raw_sl=1628.0)
    assert p_cons.target_effective_leverage == 1.0
    assert d_cons["leverage"] == 1.0
    assert 0.90 <= eff_cons <= 1.01

    # 平衡 A级 (maxLev=10, 窄止损 1.0%) -> 实际杠杆 = 5.0x，逐仓自动设 6x（亏损 5.0% <= 6% 封顶）
    p_bal, d_bal, eff_bal = _run_case("balanced", 10.0, "with_macro", raw_sl=1616.0)
    assert p_bal.target_effective_leverage == 5.0
    assert d_bal["leverage"] == 6.0
    assert eff_bal == pytest.approx(5.0, abs=0.05)

    # 平衡 A级遇到 2.5% 宽止损 (1640.0) -> 自动在 0~5x 区间内柔降至 2.0x，不篡改结构止损且单笔亏损 <= 5.1%
    p_bal_wide, _, eff_bal_wide = _run_case("balanced", 10.0, "with_macro", raw_sl=1640.0)
    assert p_bal_wide.stop_loss_price == pytest.approx(1640.0, abs=1e-4)
    assert eff_bal_wide == pytest.approx(2.0, abs=0.05)
    assert eff_bal_wide * ((p_bal_wide.stop_loss_price - 1600.0) / 1600.0) * 100.0 <= 5.1

    # 激进 A级 (maxLev=15, 窄止损 1.0%) -> 实际杠杆 = 10.0x，逐仓自动设 12x（亏损 10.0% <= 10% 封顶）
    p_agg, d_agg, eff_agg = _run_case("aggressive", 15.0, "with_macro", raw_sl=1616.0)
    assert p_agg.target_effective_leverage == 10.0
    assert d_agg["leverage"] == 12.0
    assert eff_agg == pytest.approx(10.0, abs=0.05)

    # V8.3 宽止损单笔亏损封顶：激进 (10x) 遇到 4.0% 宽止损 (1664.0) 时自动柔降杠杆至 <=5x（实际亏损 <=10.1%，绝不炸 40%+）
    p_agg_wide, d_agg_wide, eff_agg_wide = _run_case("aggressive", 15.0, "with_macro", raw_sl=1664.0)
    assert p_agg_wide.target_effective_leverage <= 5.0
    assert eff_agg_wide <= 5.05
    actual_wide_loss_pct = eff_agg_wide * ((p_agg_wide.stop_loss_price - 1600.0) / 1600.0) * 100.0
    assert actual_wide_loss_pct <= 10.1, f"wide SL aggressive loss {actual_wide_loss_pct:.2f}% must be capped <= 10%"

    # V8.2.2 方案 B（纯 AI 主脑 + 纯物理风控）：
    # 1) 1D EMA 空头下，主脑自主决定逆势左侧限价抄底/反转（哪怕 rr<2.0 或处于保护期）不再被代码硬拦截，而是用仓位下沿控险
    d_counter_allowed = evaluate_sniper_3d_sizing(
        direction="long",
        base_risk_pct=2.0,
        max_leverage=15.0,
        capital_posture="profit_protection",
        declared_alignment="counter_macro",
        declared_macro_1d_trend="bearish",
        symbol_overview={"timeframes": {"1d": {"ema_alignment": "bearish"}}},
        rr_to_tp2=1.7,
        trading_style="aggressive",
        order_type="limit",
        trigger_type="pullback_zone",
    )
    assert d_counter_allowed.blocked_reason is None
    assert d_counter_allowed.target_effective_leverage == 5.0  # C级/保护期自然落到风格下沿

    # 2) 主脑在底部反转时声明 with_macro，不被滞后 1D EMA 强行降级覆盖
    d_reversal_respected = evaluate_sniper_3d_sizing(
        direction="long",
        base_risk_pct=2.0,
        max_leverage=15.0,
        capital_posture="normal_accumulation",
        declared_alignment="with_macro",
        declared_macro_1d_trend="bullish",
        symbol_overview={"timeframes": {"1d": {"ema_alignment": "bearish"}}},
        rr_to_tp2=2.8,
        trading_style="aggressive",
        order_type="limit",
        trigger_type="pullback_zone",
    )
    assert d_reversal_respected.blocked_reason is None
    assert d_reversal_respected.auto_downgraded_from_1d is False
    assert d_reversal_respected.trend_alignment == "with_macro"
    assert d_reversal_respected.target_effective_leverage == 10.0

    # 3) 纯 AI 模式下原样保留主脑的原始结构 SL / TP1(>1.5R) / tp1_close_ratio（不被 ATR 缓冲或 1.15R 强改）
    pure_cfg = {
        "symbols": ["ETHUSDT"],
        "tradingStyle": "balanced",
        "initialCapital": 100.0,
        "maxLeverage": 10.0,
        "traderConfig": {"sniperMode": True, "enableAntiStopHuntBuffer": True},
        "hardRiskPolicy": {"allowedSymbols": ["ETHUSDT"], "maxDrawdownPct": 20.0},
    }
    pure_cio = PlaybookCIOAgent(llm=ScriptedCIOLLM({}), strategy_config=pure_cfg)
    pure_plan = pure_cio._sanitize_action_plan(
        raw_item={
            "symbol": "ETHUSDT",
            "scenario_group": "ETHUSDT:sniper",
            "scenario_name": "纯AI自定义结构",
            "direction": "short",
            "macro_1d_trend": "bearish",
            "trend_alignment": "with_macro",
            "trigger_type": "pullback_zone",
            "entry_zone_low": 1595.0,
            "entry_zone_high": 1605.0,
            "stop_loss_price": 1616.0,  # 1.0% SL（5x 仅 5.0% 亏损，严格低于平衡 6% 上限）
            "tp1_price": 1560.0,        # 2.5R (> 1.50R)，纯AI模式应原样保留，不拉回 1.15R
            "tp1_close_ratio": 0.3,     # 原样保留 30%，不强改 35%/60%
            "move_sl_to_breakeven_on_tp1": True,
            "tp2_price": 1500.0,
            "invalidation_price": 1616.0,
        },
        capital_plan=cap_plan,
        now_utc=now,
        default_expires_hours=48,
        default_tp1_ratio=0.5,
        default_be_on_tp1=True,
        symbol_overview={
            "timeframes": {
                "1h": {"atr14": 45.0},
                "4h": {"swing_resistances": [1625.0]},
                "1d": {"ema_alignment": "bullish"},
            }
        },
        sniper_mode=True,
        base_risk_pct=2.0,
    )
    assert pure_plan is not None
    assert pure_plan.stop_loss_price == pytest.approx(1616.0, abs=1e-4)  # 未被 ATR/摆动池外推
    assert pure_plan.tp1_price == pytest.approx(1560.0, abs=1e-4)        # 未被 1.15R 强改
    assert pure_plan.tp1_close_ratio == pytest.approx(0.3, abs=1e-4)     # 未被强改 min_tp1_ratio
    assert pure_plan.trend_alignment == "with_macro"                     # 未被 1D EMA 覆盖

    # 超激进 B级 (maxLev=25) -> 实际杠杆 = 22.5x，且原本 6% 宽止损(1696) 被防爆仓护栏自动拉回至安全强平带内侧（≈2.8% ≈ 1644.8）
    p_ult, d_ult, eff_ult = _run_case("ultra_aggressive", 25.0, "range_boundary", raw_sl=1696.0)
    assert p_ult.target_effective_leverage == 22.5
    assert d_ult["leverage"] == 25.0
    assert 20.0 <= eff_ult <= 25.0
    est_liq_dist_25x = (1.0 / 25.0) - 0.005  # 3.5%
    actual_sl_dist = (p_ult.stop_loss_price - 1600.0) / 1600.0
    assert actual_sl_dist < est_liq_dist_25x * 0.85, f"25x SL {p_ult.stop_loss_price} ({actual_sl_dist:.3%}) must be strictly inside liq distance"
    assert p_ult.stop_loss_price > p_ult.entry_zone_high

    # V8.2.1 硬回撤熔断空仓静默：回撤 12% >= maxDrawdownPct 8% 且空仓 -> 0 次 LLM 调用、自动撤销挂单并发射 replan_skipped_max_drawdown
    async def _check_dd_freeze():
        dd_cfg = {
            "symbols": ["ETHUSDT"],
            "tradingStyle": "aggressive",
            "initialCapital": 100.0,
            "maxLeverage": 15.0,
            "traderConfig": {"sniperMode": True, "executionMode": "live"},
            "hardRiskPolicy": {"allowedSymbols": ["ETHUSDT"], "maxDrawdownPct": 8.0},
        }
        dd_llm = ScriptedCIOLLM({"draft": {"revision_summary": "should never be called", "action_plans": []}})
        dd_store = InMemoryPlaybookStore()
        dd_cio = PlaybookCIOAgent(llm=dd_llm, strategy_config=dd_cfg)
        dd_coord = PlaybookCoordinator(
            agent_id="ag-dd-freeze",
            session_id="bt:dd-freeze",
            store=dd_store,
            cio_agent=dd_cio,
            strategy_config=dd_cfg,
        )
        resting_plan = p_agg.model_copy(deep=True)
        resting_plan.status = "order_resting"
        resting_plan.resting_order_id = "ord-dd-1"
        resting_plan.resting_order_price = 1600.0
        resting_plan.resting_order_quantity = 0.5
        resting_plan.expires_at = now + timedelta(hours=24)
        dd_pb = TradingPlaybook(
            agent_id="ag-dd-freeze",
            session_id="bt:dd-freeze",
            version=1,
            capital_plan=cap_plan,
            strategic_view=StrategicHorizonView(bias="bearish"),
            tactical_view=TacticalHorizonView(regime="trend"),
            action_plans=[resting_plan],
            next_tactical_review_at=now - timedelta(minutes=5),  # 故意设为已到定时复核时刻
        )
        await dd_store.save_playbook(dd_pb)
        acct_dd = _dummy_account(equity=88.0, balance=88.0, peak=100.0)
        res = await dd_coord.step(
            snapshot=snap_1600,
            account=acct_dd,
            now=now,
        )
        assert dd_llm.calls == [], f"expected 0 LLM calls during max_drawdown freeze, got {dd_llm.calls}"
        assert any(ev.get("type") == "replan_skipped_max_drawdown" for ev in res.events)
        assert any(d.get("action") == "cancel_order" and d.get("order_id") == "ord-dd-1" for d in res.decisions)
        latest = await dd_store.get_latest_playbook("bt:dd-freeze")
        assert latest is not None and latest.action_plans[0].status == "paused"

    asyncio.run(_check_dd_freeze())


def test_v8_2_llm_zero_token_freeze_guards():
    """验证防空烧 LLM 护栏：Kill Switch / 余额不足最小下单额 / cancel_if_price 防抖 / 狙击在仓屏蔽数据后与战略周期重估。"""
    from types import SimpleNamespace
    from trader.playbook.schemas import (
        ActionPlanItem,
        CapitalAllocationPlan,
        StrategicHorizonView,
        TacticalHorizonView,
        TradingPlaybook,
    )
    from trader.playbook.watcher import PlaybookWatcher

    now = datetime(2026, 12, 29, 4, 0, tzinfo=timezone.utc)
    snap_1600 = SimpleNamespace(prices={"ETHUSDT": 1600.0}, multi_tf_klines={}, klines={})
    cap_plan = CapitalAllocationPlan(
        current_equity_usdt=100.0,
        available_balance_usdt=100.0,
        capital_posture="normal_accumulation",
        cash_reserve_pct=40.0,
        deployable_margin_usdt=60.0,
        max_single_trade_risk_pct=2.0,
        symbol_budgets=[{"symbol": "ETHUSDT", "max_margin_usdt": 60.0, "max_risk_pct": 2.0}],
    )

    async def _run():
        # 1) killSwitch=True -> 0 次 LLM 调用、自动撤单并发射 replan_skipped_kill_switch
        ks_cfg = {
            "symbols": ["ETHUSDT"],
            "tradingStyle": "balanced",
            "initialCapital": 100.0,
            "maxLeverage": 10.0,
            "traderConfig": {"sniperMode": True, "executionMode": "live"},
            "hardRiskPolicy": {"allowedSymbols": ["ETHUSDT"], "killSwitch": True},
        }
        ks_llm = ScriptedCIOLLM({"draft": {"revision_summary": "should never run", "action_plans": []}})
        ks_store = InMemoryPlaybookStore()
        ks_coord = PlaybookCoordinator(
            agent_id="ag-ks",
            session_id="bt:ks",
            store=ks_store,
            cio_agent=PlaybookCIOAgent(llm=ks_llm, strategy_config=ks_cfg),
            strategy_config=ks_cfg,
        )
        resting = ActionPlanItem(
            plan_id="pl_ks_1",
            symbol="ETHUSDT",
            direction="short",
            entry_zone_low=1595.0,
            entry_zone_high=1605.0,
            risk_pct_equity=2.0,
            requested_leverage=5.0,
            stop_loss_price=1630.0,
            invalidation_price=1630.0,
            status="order_resting",
            resting_order_id="ord-ks-1",
            resting_order_price=1600.0,
            resting_order_quantity=0.1,
            expires_at=now + timedelta(hours=24),
        )
        await ks_store.save_playbook(
            TradingPlaybook(
                agent_id="ag-ks",
                session_id="bt:ks",
                version=1,
                capital_plan=cap_plan,
                strategic_view=StrategicHorizonView(bias="bearish"),
                tactical_view=TacticalHorizonView(regime="trend"),
                action_plans=[resting],
                next_tactical_review_at=now - timedelta(minutes=5),
            )
        )
        res_ks = await ks_coord.step(snapshot=snap_1600, account=_dummy_account(equity=100.0, balance=100.0, peak=100.0), now=now)
        assert ks_llm.calls == []
        assert any(ev.get("type") == "replan_skipped_kill_switch" for ev in res_ks.events)
        assert any(d.get("action") == "cancel_order" and d.get("order_id") == "ord-ks-1" for d in res_ks.decisions)

        # 2) 余额不足最小下单额 (0.5U * 10x = 5U < 10U) -> 0 次 LLM 调用、发射 replan_skipped_insufficient_funds
        low_cfg = {
            "symbols": ["ETHUSDT"],
            "tradingStyle": "balanced",
            "initialCapital": 100.0,
            "maxLeverage": 10.0,
            "minOrderAmount": 10.0,
            "traderConfig": {"sniperMode": True, "executionMode": "live"},
            "hardRiskPolicy": {"allowedSymbols": ["ETHUSDT"], "minOrderNotionalUSDT": 10.0},
        }
        low_llm = ScriptedCIOLLM({"draft": {"revision_summary": "should never run", "action_plans": []}})
        low_store = InMemoryPlaybookStore()
        low_coord = PlaybookCoordinator(
            agent_id="ag-low",
            session_id="bt:low",
            store=low_store,
            cio_agent=PlaybookCIOAgent(llm=low_llm, strategy_config=low_cfg),
            strategy_config=low_cfg,
        )
        res_low = await low_coord.step(snapshot=snap_1600, account=_dummy_account(equity=0.5, balance=0.5, peak=0.5), now=now)
        assert low_llm.calls == []
        assert any(ev.get("type") == "replan_skipped_insufficient_funds" for ev in res_low.events)

    asyncio.run(_run())

    watcher = PlaybookWatcher()
    # 3) cancel_if_price 在计划制定后 5 分钟内触发（默认防抖 15 分钟）-> 撤单作废但不立刻刷版重规划
    cancel_plan = ActionPlanItem(
        plan_id="pl_cif_db",
        symbol="ETHUSDT",
        direction="short",
        entry_zone_low=1640.0,
        entry_zone_high=1660.0,
        risk_pct_equity=2.0,
        requested_leverage=5.0,
        stop_loss_price=1690.0,
        invalidation_price=1690.0,
        cancel_if_price=1605.0,
        status="order_resting",
        resting_order_id="ord-cif-1",
        resting_order_price=1650.0,
        resting_order_quantity=0.1,
        expires_at=now + timedelta(hours=24),
    )
    pb_cif = TradingPlaybook(
        agent_id="ag-cif",
        session_id="bt:cif",
        version=1,
        as_of=now - timedelta(minutes=5),
        capital_plan=cap_plan,
        strategic_view=StrategicHorizonView(bias="bearish"),
        tactical_view=TacticalHorizonView(regime="trend", updated_at=now - timedelta(minutes=5)),
        action_plans=[cancel_plan],
        next_tactical_review_at=now + timedelta(hours=6),
        next_strategic_review_at=now + timedelta(days=5),
    )
    w_cif = watcher.evaluate(
        playbook=pb_cif,
        snapshot=snap_1600,
        account=_dummy_account(equity=100.0, balance=100.0, peak=100.0),
        capital_snapshot={"capital_posture": "normal_accumulation"},
        now=now,
        trader_config={"sniperMode": True, "minInvalidationReplanMinutes": 15, "enableVolatilityShockWakeup": False},
        pending_orders=[{"order_id": "ord-cif-1"}],
    )
    assert len(w_cif.cancel_order_actions) == 1
    assert w_cif.needs_replan is False

    # 4) 极简狙击在仓保护期：屏蔽「宏观数据公布后重估」和「到期定期战略复核」
    in_pos_plan = ActionPlanItem(
        plan_id="pl_inpos",
        symbol="ETHUSDT",
        direction="short",
        entry_zone_low=1640.0,
        entry_zone_high=1660.0,
        risk_pct_equity=2.0,
        requested_leverage=5.0,
        stop_loss_price=1690.0,
        current_stop_loss=1690.0,
        invalidation_price=1690.0,
        status="in_position",
        entry_price=1650.0,
        entry_quantity=0.1,
    )
    open_pos = SimpleNamespace(symbol="ETHUSDT", side="short", quantity=Decimal("0.1"), entry_price=Decimal("1650"), margin_used=Decimal("33"))
    acct_pos = SimpleNamespace(
        equity=Decimal("105"),
        balance=Decimal("72"),
        peak_equity=Decimal("105"),
        get_all_positions=lambda: [open_pos],
        get_position=lambda sym, side=None: open_pos if sym == "ETHUSDT" else None,
    )
    pb_inpos = TradingPlaybook(
        agent_id="ag-pos",
        session_id="bt:pos",
        version=2,
        as_of=now - timedelta(hours=2),
        capital_plan=cap_plan,
        strategic_view=StrategicHorizonView(bias="bearish", falsification_price=1800.0, updated_at=now - timedelta(days=8)),
        tactical_view=TacticalHorizonView(regime="trend", updated_at=now - timedelta(hours=2)),
        action_plans=[in_pos_plan],
        next_tactical_review_at=now - timedelta(minutes=10),
        next_strategic_review_at=now - timedelta(minutes=10),
    )
    w_pos = watcher.evaluate(
        playbook=pb_inpos,
        snapshot=snap_1600,
        account=acct_pos,
        capital_snapshot={"capital_posture": "normal_accumulation"},
        now=now,
        trader_config={"sniperMode": True, "freezeTacticalReplanInPosition": True, "enableMacroCalendarGuard": True, "enableVolatilityShockWakeup": False},
        macro_events=[{"title": "US CPI", "country": "US", "is_tier1_crypto_event": True, "timestamp": int((now - timedelta(minutes=25)).timestamp())}],
    )
    assert w_pos.needs_replan is False, f"expected silence while protected in position, got {w_pos.replan_reasons}"


def test_v8_2_realized_peak_prevents_floating_giveback_false_drawdown_meltdown():
    """复现 d39a597f：盈利空单浮盈冲高 +41% 后 TP1 减仓 + 尾仓保本离场（净赚 +14.5%），
    报表 MaxDD 仍如实记为 ~19%，但硬风控回撤锚定 peak_realized_equity (<1%)，绝不误触发 8% 熔断；
    若后续真实亏损跌破已实现高水位 8%+，则照常触发 max_drawdown_reached。
    """
    from backtest.virtual_account import VirtualAccount
    from trader.playbook.schemas import compute_capital_snapshot
    from trader.risk_kernel import RiskKernel

    t0 = datetime(2026, 12, 15, 20, 0, tzinfo=timezone.utc)
    acct = VirtualAccount(initial_capital=Decimal("10000"), leverage=Decimal("8"), maker_fee=Decimal("0.0002"), taker_fee=Decimal("0.0005"), slippage=Decimal("0"))
    # 1) 1406 开空 46.16 ETH（名义 ~64,900 U）
    acct.execute_market_order("ETHUSDT", "sell", Decimal("46.16"), Decimal("1406"), t0, trade_type="open", leverage=Decimal("8"), liquidity="maker")
    assert acct.peak_realized_equity == Decimal("10000")

    # 2) 暴跌至 1315 -> 动态权益冲高至 ~14,187 U，但已实现高水位仍为 10,000 U
    acct.update_positions_pnl({"ETHUSDT": Decimal("1315")})
    assert acct.peak_equity > Decimal("14000")
    assert acct.peak_realized_equity == Decimal("10000")

    # 3) TP1 @ 1325 减仓 40%（18.464 ETH）落袋 ~1,490 U -> peak_realized_equity 抬升至 ~11,470 U
    acct.execute_market_order("ETHUSDT", "buy", Decimal("18.464"), Decimal("1325"), t0 + timedelta(hours=28), trade_type="close", leverage=Decimal("8"), liquidity="maker")
    assert acct.peak_realized_equity > Decimal("11400")

    # 4) V 反至 1406 保本平掉剩 60% 尾仓（27.696 ETH）-> 账户净值 ~11,454 U（净赚 +14.5%）
    acct.execute_market_order("ETHUSDT", "buy", Decimal("27.696"), Decimal("1406"), t0 + timedelta(hours=41), trade_type="close", leverage=Decimal("8"), liquidity="taker")
    acct.update_positions_pnl({"ETHUSDT": Decimal("1406")})

    # 报表 MaxDD 如实记录浮盈回吐 ~19%
    assert float(acct.max_drawdown) > 15.0
    assert float(acct.equity) > 11400.0

    # 但风控回撤与资金姿态基于 peak_realized_equity 计算，回撤 < 1%，绝不误杀盈利账户！
    cfg = {
        "symbols": ["ETHUSDT"],
        "tradingStyle": "aggressive",
        "initialCapital": 10000.0,
        "maxLeverage": 15.0,
        "traderConfig": {"sniperMode": True},
        "hardRiskPolicy": {"allowedSymbols": ["ETHUSDT"], "maxDrawdownPct": 8.0},
    }
    cap_snap = compute_capital_snapshot(acct, cfg)
    assert cap_snap["drawdown_pct"] < 1.0
    assert cap_snap["capital_posture"] != "defensive_drawdown"

    rk = RiskKernel.from_strategy_config(cfg)
    ev_ok = rk.evaluate(
        {
            "action": "open_long",
            "symbol": "ETHUSDT",
            "quantity": 10.0,
            "leverage": 6.0,
            "requested_leverage": 6.0,
            "stop_loss_price": 1370.0,
        },
        acct,
        {"ETHUSDT": Decimal("1406")},
    )
    assert ev_ok.approved, f"profitable account must NOT be locked by floating giveback: {ev_ok.violations}"

    # 5) 若后续发生真实亏损（余额/净值从 11,470 跌至 10,200，真实回撤 ~11% > 8%），必须照常触发 max_drawdown_reached！
    acct.balance = Decimal("10200")
    ev_rej = rk.evaluate(
        {
            "action": "open_long",
            "symbol": "ETHUSDT",
            "quantity": 10.0,
            "leverage": 6.0,
            "requested_leverage": 6.0,
            "stop_loss_price": 1370.0,
        },
        acct,
        {"ETHUSDT": Decimal("1406")},
    )
    assert not ev_rej.approved
    assert any(v.code == "max_drawdown_reached" for v in ev_rej.violations)


def test_v8_2_lightweight_model_momentum_structure_and_anti_anchoring_bias_reset():
    """验证 V8.2 轻量级模型优化：4H 动量反转结构识别、同向连损统计、旧偏见清零与去偏 Prompt。"""
    from trader.playbook.cio_agent import PlaybookCIOAgent, _compute_same_direction_loss_streak
    from trader.playbook.market_overview import summarize_timeframe_bars
    from trader.playbook.schemas import StrategicHorizonView, TacticalHorizonView, TradingPlaybook

    def _make_bars(prices: list[float]) -> list[dict]:
        bars = []
        base_ts = 1765000000000
        for i, c in enumerate(prices):
            o = prices[i - 1] if i > 0 else c
            bars.append({
                "timestamp": base_ts + i * 4 * 3600 * 1000,
                "open": o,
                "high": max(o, c) + 2.0,
                "low": min(o, c) - 2.0,
                "close": c,
                "volume": 1000.0,
            })
        return bars

    # 1a) 4H 急跌后暴力 V 反：EMA20 < EMA50 仍滞后偏空，但 momentum_structure 必须识别出 bullish_reclaim
    down_prices = [1650.0 - i * 6.5 for i in range(54)]  # 1650 -> ~1305.5
    v_rebound_prices = down_prices + [1330.0, 1365.0, 1400.0, 1430.0, 1455.0, 1480.0]
    summary_up = summarize_timeframe_bars(_make_bars(v_rebound_prices), live_price=1480.0)
    assert summary_up["ema20"] < summary_up["ema50"]
    assert summary_up["ema_alignment"] in ("bearish", "bearish_bias", "mixed")
    assert summary_up["momentum_structure"] == "bullish_reclaim"
    assert summary_up["change_6_bars_pct"] > 1.5
    assert summary_up["price_vs_ema50_pct"] is not None and summary_up["price_vs_ema50_pct"] > 0

    # 1b) 对称验证：4H 急涨后放量破位下跌 -> bearish_breakdown
    up_prices = [1300.0 + i * 6.5 for i in range(54)]  # 1300 -> ~1644.5
    dump_prices = up_prices + [1615.0, 1580.0, 1545.0, 1515.0, 1485.0, 1460.0]
    summary_dn = summarize_timeframe_bars(_make_bars(dump_prices), live_price=1460.0)
    assert summary_dn["ema20"] > summary_dn["ema50"]
    assert summary_dn["momentum_structure"] == "bearish_breakdown"
    assert summary_dn["change_6_bars_pct"] < -1.5
    assert summary_dn["price_vs_ema50_pct"] is not None and summary_dn["price_vs_ema50_pct"] < 0

    # 2) 同向连损统计 helper
    streak_2_shorts = _compute_same_direction_loss_streak(
        recent_trade_outcomes=[
            {"direction": "long", "realized_pnl": 120.0, "exit_price": 1320.0},
            {"direction": "short", "realized_pnl": -80.0, "exit_price": 1357.0},
            {"direction": "short", "realized_pnl": -95.0, "exit_price": 1427.1},
        ]
    )
    assert streak_2_shorts == {"direction": "short", "count": 2, "stop_prices": [1357.0, 1427.1]}

    streak_mixed = _compute_same_direction_loss_streak(
        recent_trade_outcomes=[
            {"direction": "short", "realized_pnl": -50.0, "exit_price": 1350.0},
            {"direction": "long", "realized_pnl": -60.0, "exit_price": 1330.0},
        ]
    )
    assert streak_mixed == {"direction": "long", "count": 1, "stop_prices": [1330.0]}

    streak_reset_by_win = _compute_same_direction_loss_streak(
        recent_trade_outcomes=[
            {"direction": "short", "realized_pnl": -50.0, "exit_price": 1350.0},
            {"direction": "short", "realized_pnl": -60.0, "exit_price": 1400.0},
            {"direction": "long", "realized_pnl": 40.0, "exit_price": 1450.0},
        ]
    )
    assert streak_reset_by_win is None

    # 3) 端到端验证 CIO Prompt 去偏与 prev_summary 旧偏见清零（不篡改原 previous_playbook）
    captured: list[dict] = []

    class CapturingCIOLLM:
        def chat_complete(self, messages, **kwargs):
            from core.llm.base.base_llm import ChatCompletionResult

            captured.append({"messages": messages})
            return ChatCompletionResult(
                content=json.dumps(
                    {
                        "revision_summary": "连损空头后清零偏见，暂空仓观望等待 4H 确认",
                        "capital_plan": {
                            "cash_reserve_pct": 100.0,
                            "deployable_margin_usdt": 10000.0,
                            "max_single_trade_risk_pct": 12.0,
                            "symbol_budgets": [],
                        },
                        "strategic_view": {
                            "horizon": "1D-1W",
                            "bias": "neutral",
                            "falsification_price": 1500.0,
                            "falsification_condition": "放量突破站稳 1500",
                            "key_supports": [1400.0],
                            "key_resistances": [1500.0],
                            "positioning_bias": "暂空仓观望",
                        },
                        "tactical_view": {
                            "horizon": "4H-3D",
                            "regime": "transition",
                            "summary": "V 反修复后暂观望",
                            "report_md": "4H 出现 bullish_reclaim，空仓观察。",
                            "key_catalysts": [],
                        },
                        "action_plans": [],
                        "wakeup_triggers": [],
                    },
                    ensure_ascii=False,
                ),
                error=None,
            )

    async def exercise():
        cfg = {
            "symbols": ["ETHUSDT"],
            "tradingStyle": "balanced",
            "initialCapital": 10000.0,
            "maxLeverage": 30.0,
            "traderConfig": {
                "sniperMode": True,
                "enableWebNewsForPlaybook": False,
                "enableMacroCalendarForPlaybook": False,
            },
        }
        cio = PlaybookCIOAgent(llm=CapturingCIOLLM(), strategy_config=cfg)
        prev_pb = TradingPlaybook(
            agent_id="a-v82",
            session_id="bt:v82",
            version=5,
            strategic_view=StrategicHorizonView(
                bias="bearish",
                positioning_bias="顺 1D 空头主空",
                report_md="旧版空头论述",
                macro_narrative="旧版宏观空头叙事",
            ),
            tactical_view=TacticalHorizonView(
                summary="旧版战术看空摘要",
                report_md="旧版战术看空报告",
            ),
            recent_trade_outcomes=[
                {"symbol": "ETHUSDT", "direction": "short", "realized_pnl": -80.0, "exit_price": 1357.0},
                {"symbol": "ETHUSDT", "direction": "short", "realized_pnl": -95.0, "exit_price": 1427.1},
            ],
        )
        snap = SimpleNamespace(
            timestamp=datetime(2026, 12, 20, 4, 0, tzinfo=timezone.utc),
            prices={"ETHUSDT": Decimal("1480.0")},
            klines={"ETHUSDT": _make_bars(v_rebound_prices)},
            multi_tf_klines={"ETHUSDT": {"4h": _make_bars(v_rebound_prices)}},
        )
        await cio.draft_or_revise_playbook(
            agent_id="a-v82",
            session_id="bt:v82",
            scope="tactical",
            trigger_reason="连损后重估",
            snapshot=snap,
            account=_dummy_account(),
            capital_snapshot={
                "current_equity_usdt": 10000.0,
                "recommended_max_single_trade_risk_pct": 2.0,
                "goal_roadmap": {"target_equity_usdt": 20000.0},
            },
            symbols=["ETHUSDT"],
            directives=[],
            lessons=[],
            previous_playbook=prev_pb,
            as_of=datetime(2026, 12, 20, 4, 0, tzinfo=timezone.utc),
        )
        assert len(captured) == 1
        sys_prompt = captured[0]["messages"][0]["content"]
        user_payload = json.loads(captured[0]["messages"][1]["content"])

        assert "bullish_reclaim" in sys_prompt
        assert "反死多 / 死空锚定" in sys_prompt
        assert "顺 1D 空头逢 4H 阻力主空" not in sys_prompt
        assert '"max_single_trade_risk_pct": 5.0' in sys_prompt
        assert '"risk_pct_equity": 5.0' in sys_prompt

        assert "goal_roadmap" not in user_payload["capital_snapshot"]
        assert "recommended_max_single_trade_risk_pct" not in user_payload["capital_snapshot"]

        fb = user_payload["recent_performance_feedback"]
        assert fb["same_direction_consecutive_losses"] == {
            "direction": "short",
            "count": 2,
            "stop_prices": [1357.0, 1427.1],
        }
        assert "bias_reset_warning" in fb
        assert "1357.0" in fb["bias_reset_warning"] and "1427.1" in fb["bias_reset_warning"]

        pp = user_payload["previous_playbook"]
        assert pp["strategic_anchor"]["bias"] == "neutral_reset_after_consecutive_same_side_losses"
        assert pp["strategic_anchor"]["report_md_excerpt"] == ""
        assert pp["prev_tactical_summary"] == ""

        # 原 previous_playbook 对象绝不被就地篡改
        assert prev_pb.strategic_view.bias == "bearish"
        assert prev_pb.tactical_view.summary == "旧版战术看空摘要"

    asyncio.run(exercise())


def test_v8_3_zone_rejection_breakout_close_and_style_loss_cap_on_market_fill():
    """验证 V8.3 P0+P1：3根K线形态+ATR乖离度、1H 右侧受阻/企稳确认、1H 实体突破防假突破、以及市价右侧成交时的风格单笔亏损硬封顶。"""
    from trader.playbook.cio_agent import PlaybookCIOAgent
    from trader.playbook.coordinator import PlaybookCoordinator
    from trader.playbook.market_overview import summarize_timeframe_bars
    from trader.playbook.schemas import (
        ActionPlanItem,
        CapitalAllocationPlan,
        StrategicHorizonView,
        TacticalHorizonView,
        TradingPlaybook,
    )
    from trader.playbook.watcher import PlaybookWatcher

    t0 = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)

    def _bar(ts: datetime, o: float, h: float, l: float, c: float, v: float = 1000.0) -> dict:
        return {"timestamp": ts, "open": o, "high": h, "low": l, "close": c, "volume": v}

    # 1) market_overview 输出 atr_distance_from_ema20 与 recent_3_candles
    seed_bars = [_bar(t0 - timedelta(hours=30 - i), 1460.0, 1465.0, 1455.0, 1460.0, 1000.0) for i in range(28)]
    seed_bars.extend([
        _bar(t0 - timedelta(hours=2), 1460.0, 1474.8, 1453.2, 1458.95, 1600.0),
        _bar(t0 - timedelta(hours=1), 1458.95, 1465.8, 1437.1, 1448.56, 2000.0),
    ])
    ov = summarize_timeframe_bars(seed_bars, live_price=1448.56)
    assert ov["atr_distance_from_ema20"] is not None
    assert isinstance(ov["recent_3_candles"], list) and len(ov["recent_3_candles"]) == 3
    assert "long_upper_wick" in ov["recent_3_candles"][1]

    watcher = PlaybookWatcher()
    base_hist = [_bar(t0 - timedelta(hours=25 - i), 1450.0, 1455.0, 1445.0, 1450.0, 1000.0) for i in range(24)]

    # 2a) zone_rejection 做空：放量光头大阳暴力穿透阻力带（12/17 02:00 / 19:00 场景）-> 严禁触发！
    short_plan = ActionPlanItem(
        symbol="ETHUSDT",
        scenario_group="ETHUSDT:sniper",
        scenario_name="4H 阻力带右侧滞涨空",
        direction="short",
        trigger_type="zone_rejection",
        entry_zone_low=1468.0,
        entry_zone_high=1482.0,
        order_type="market",
        risk_pct_equity=6.0,
        requested_leverage=4.0,
        target_effective_leverage=3.5,
        stop_loss_price=1499.0,
        tp1_price=1432.0,
        tp2_price=1380.0,
        invalidation_price=1499.0,
        created_at=t0,
    )
    bull_blowthrough_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"ETHUSDT": Decimal("1478.0")},
        multi_tf_klines={"ETHUSDT": {"1h": base_hist + [_bar(t0, 1454.0, 1481.0, 1453.0, 1478.0, 2200.0)]}},
        klines={},
    )
    ok_blow, _ = watcher._evaluate_zone_rejection_entry(short_plan, bull_blowthrough_snap, t0 + timedelta(hours=1))
    assert ok_blow is False

    # 2b) zone_rejection 做空：经典射击之星（刺入 1468-1482 收长上影 1465.0，实际 RR1=0.97R / RR2=2.50R）-> 立即右侧确认触发！
    shooting_star_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"ETHUSDT": Decimal("1465.0")},
        multi_tf_klines={"ETHUSDT": {"1h": base_hist + [_bar(t0, 1464.0, 1481.5, 1462.5, 1465.0, 1200.0)]}},
        klines={},
    )
    ok_star, reason_star = watcher._evaluate_zone_rejection_entry(short_plan, shooting_star_snap, t0 + timedelta(hours=1))
    assert ok_star is True and "长上影滞涨" in reason_star

    # 2c) 新鲜度防重触发：若该射击之星在 plan.created_at 之前就已收盘（close_dt == created_at），绝不触发！
    stale_star_snap = SimpleNamespace(
        timestamp=t0,
        prices={"ETHUSDT": Decimal("1465.0")},
        multi_tf_klines={"ETHUSDT": {"1h": base_hist + [_bar(t0 - timedelta(hours=1), 1464.0, 1481.5, 1462.5, 1465.0, 1200.0)]}},
        klines={},
    )
    ok_stale, _ = watcher._evaluate_zone_rejection_entry(short_plan, stale_star_snap, t0)
    assert ok_stale is False

    # 2d) 剩余空间校验：若当根直接砸穿 TP1（1445）收在 1435 -> 不追已走完的空单！
    past_tp1_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"ETHUSDT": Decimal("1435.0")},
        multi_tf_klines={"ETHUSDT": {"1h": base_hist + [_bar(t0, 1472.0, 1475.0, 1432.0, 1435.0, 2000.0)]}},
        klines={},
    )
    ok_past_tp1, _ = watcher._evaluate_zone_rejection_entry(short_plan, past_tp1_snap, t0 + timedelta(hours=1))
    assert ok_past_tp1 is False

    # 3) zone_rejection 做多：拒绝 12/18 07:00 光脚大阴线接飞刀，确认长下影企稳针
    long_plan = ActionPlanItem(
        symbol="ETHUSDT",
        scenario_group="ETHUSDT:sniper",
        scenario_name="4H 支撑带右侧企稳多",
        direction="long",
        trigger_type="zone_rejection",
        entry_zone_low=1448.0,
        entry_zone_high=1462.0,
        order_type="market",
        risk_pct_equity=6.0,
        requested_leverage=4.0,
        target_effective_leverage=3.5,
        stop_loss_price=1418.0,
        tp1_price=1505.0,
        tp2_price=1560.0,
        invalidation_price=1418.0,
        created_at=t0,
    )
    falling_knife_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"ETHUSDT": Decimal("1437.79")},
        multi_tf_klines={"ETHUSDT": {"1h": base_hist + [_bar(t0, 1474.01, 1474.46, 1430.09, 1437.79, 2100.0)]}},
        klines={},
    )
    ok_knife, _ = watcher._evaluate_zone_rejection_entry(long_plan, falling_knife_snap, t0 + timedelta(hours=1))
    assert ok_knife is False

    pin_bottom_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"ETHUSDT": Decimal("1466.0")},
        multi_tf_klines={"ETHUSDT": {"1h": base_hist + [_bar(t0, 1468.0, 1470.0, 1446.0, 1466.0, 1500.0)]}},
        klines={},
    )
    ok_pin, reason_pin = watcher._evaluate_zone_rejection_entry(long_plan, pin_bottom_snap, t0 + timedelta(hours=1))
    assert ok_pin is True and "长下影企稳" in reason_pin

    # 4) breakout_above 1H 实体收盘防假突破：拒绝长上影假突破，放行强阳实体突破
    brk_plan = ActionPlanItem(
        symbol="ETHUSDT",
        scenario_group="ETHUSDT:brk",
        scenario_name="4H 放量上破",
        direction="long",
        trigger_type="breakout_above",
        entry_zone_low=1460.0,
        entry_zone_high=1465.0,
        order_type="market",
        risk_pct_equity=6.0,
        requested_leverage=4.0,
        target_effective_leverage=3.5,
        stop_loss_price=1425.0,
        tp1_price=1545.0,
        tp2_price=1620.0,
        invalidation_price=1425.0,
        created_at=t0,
    )
    fakeout_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"ETHUSDT": Decimal("1462.0")},
        multi_tf_klines={"ETHUSDT": {"1h": base_hist + [_bar(t0, 1452.0, 1495.0, 1450.0, 1462.0, 1800.0)]}},
        klines={},
    )
    ok_fake, _ = watcher._evaluate_breakout_close_entry(brk_plan, fakeout_snap, t0 + timedelta(hours=1), 1462.0, 1450.0, 1495.0)
    assert ok_fake is False

    clean_brk_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"ETHUSDT": Decimal("1482.0")},
        multi_tf_klines={"ETHUSDT": {"1h": base_hist + [_bar(t0, 1458.0, 1485.0, 1456.0, 1482.0, 2000.0)]}},
        klines={},
    )
    ok_brk, reason_brk = watcher._evaluate_breakout_close_entry(brk_plan, clean_brk_snap, t0 + timedelta(hours=1), 1482.0, 1456.0, 1485.0)
    assert ok_brk is True and "1H 实体收盘上破确认" in reason_brk

    # 5) Coordinator 市价右侧成交动态封顶校验：即使成交价 1458.95 距止损 1499.0 宽达 2.75%（原计划 mid=1475 仅 1.63%），
    # balanced 风格下实际本金亏损依然严格锁死 <= 6.0%！
    cfg_bal = {
        "symbols": ["ETHUSDT"],
        "tradingStyle": "balanced",
        "initialCapital": 10000.0,
        "maxLeverage": 10.0,
        "traderConfig": {"sniperMode": True},
        "hardRiskPolicy": {"allowedSymbols": ["ETHUSDT"], "maxDrawdownPct": 20.0},
    }
    cio = PlaybookCIOAgent(llm=ScriptedCIOLLM({}), strategy_config=cfg_bal)
    coord = PlaybookCoordinator(
        agent_id="ag-v83",
        session_id="bt:v83",
        store=InMemoryPlaybookStore(),
        cio_agent=cio,
        strategy_config=cfg_bal,
    )
    pb = TradingPlaybook(
        agent_id="ag-v83",
        session_id="bt:v83",
        version=1,
        capital_plan=CapitalAllocationPlan(cash_reserve_pct=20.0, deployable_margin_usdt=8000.0, max_single_trade_risk_pct=6.0),
        strategic_view=StrategicHorizonView(bias="bearish"),
        tactical_view=TacticalHorizonView(regime="trend"),
        action_plans=[short_plan],
    )
    dec = coord._build_entry_decision(
        plan=short_plan,
        playbook=pb,
        snapshot=shooting_star_snap,
        account=_dummy_account(),
        capital_snapshot={"current_equity_usdt": 10000.0, "available_balance_usdt": 10000.0},
        confirm_reason=reason_star,
        override_order_type="market",
    )
    assert dec is not None
    actual_loss_at_sl = float(dec["quantity"]) * (short_plan.stop_loss_price - 1465.0)
    assert actual_loss_at_sl <= 500.5, f"balanced market fill SL loss {actual_loss_at_sl:.2f}U must be <= 500U (5%)"

    # 6) V8.3.1 回归护栏：
    # 6a) 防飞离结构带追高 / 剩余 TP1 空间不足倒挂（复现 56e9cf14 第 9 笔 v22: zone=[1500,1522], TP1=1562, c=1561.85）
    chase_long_plan = ActionPlanItem(
        symbol="ETHUSDT",
        scenario_group="ETHUSDT:sniper",
        scenario_name="回踩1500-1522多",
        direction="long",
        trigger_type="zone_rejection",
        entry_zone_low=1500.0,
        entry_zone_high=1522.0,
        order_type="market",
        risk_pct_equity=6.0,
        requested_leverage=3.0,
        stop_loss_price=1474.0,
        tp1_price=1562.0,
        tp2_price=1638.0,
        invalidation_price=1474.0,
        created_at=t0,
    )
    chase_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=2),
        prices={"ETHUSDT": Decimal("1561.85")},
        multi_tf_klines={
            "ETHUSDT": {
                "1h": base_hist
                + [
                    _bar(t0, 1515.83, 1565.67, 1514.63, 1543.44, 1500.0),
                    _bar(t0 + timedelta(hours=1), 1543.18, 1574.19, 1540.41, 1561.85, 1940.0),
                ]
            }
        },
        klines={},
    )
    ok_chase, _ = watcher._evaluate_zone_rejection_entry(chase_long_plan, chase_snap, t0 + timedelta(hours=2))
    assert ok_chase is False

    # 6b) 防缩量芝麻十字星误触发长上影（复现 56e9cf14 第 5 笔 v15: vol=0.40x, 振幅 9.17 U = 0.65%）
    micro_short_plan = ActionPlanItem(
        symbol="ETHUSDT",
        scenario_group="ETHUSDT:sniper",
        scenario_name="反抽阻力空",
        direction="short",
        trigger_type="zone_rejection",
        entry_zone_low=1378.0,
        entry_zone_high=1414.0,
        order_type="market",
        risk_pct_equity=6.0,
        requested_leverage=3.0,
        stop_loss_price=1436.0,
        tp1_price=1320.0,
        tp2_price=1250.0,
        invalidation_price=1436.0,
        created_at=t0,
    )
    micro_doji_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"ETHUSDT": Decimal("1397.05")},
        multi_tf_klines={
            "ETHUSDT": {
                "1h": base_hist + [_bar(t0, 1397.24, 1402.50, 1393.33, 1397.05, 400.0)]
            }
        },
        klines={},
    )
    ok_micro, _ = watcher._evaluate_zone_rejection_entry(micro_short_plan, micro_doji_snap, t0 + timedelta(hours=1))
    assert ok_micro is False


def test_v8_4_dynamic_tp2_trailing_and_exhaustion_exit():
    """验证 V8.4 0-Token TP1 后 4H 结构追踪止损 + TP2 动态利润地板延展 + 1H 右侧衰竭全平。"""
    from backtest.virtual_account import VirtualAccount
    from trader.playbook.cio_agent import PlaybookCIOAgent
    from trader.playbook.coordinator import PlaybookCoordinator
    from trader.playbook.schemas import (
        ActionPlanItem,
        CapitalAllocationPlan,
        StrategicHorizonView,
        TacticalHorizonView,
        TradingPlaybook,
    )
    from trader.playbook.watcher import PlaybookWatcher
    from trader.risk_kernel import RiskKernel

    t0 = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)

    def _bar(ts: datetime, o: float, h: float, l: float, c: float, v: float = 1000.0) -> dict:
        return {"timestamp": ts, "open": o, "high": h, "low": l, "close": c, "volume": v}

    cfg = {
        "symbols": ["ETHUSDT"],
        "tradingStyle": "balanced",
        "initialCapital": 10000.0,
        "maxLeverage": 10.0,
        "traderConfig": {"sniperMode": True, "dynamicTp2Trailing": True},
        "hardRiskPolicy": {"allowedSymbols": ["ETHUSDT"], "maxDrawdownPct": 20.0},
    }
    cio = PlaybookCIOAgent(llm=ScriptedCIOLLM({}), strategy_config=cfg)
    coord = PlaybookCoordinator(
        agent_id="ag-v84",
        session_id="bt:v84",
        store=InMemoryPlaybookStore(),
        cio_agent=cio,
        strategy_config=cfg,
    )
    plan = ActionPlanItem(
        symbol="ETHUSDT",
        scenario_group="ETHUSDT:sniper",
        scenario_name="4H 回踩多",
        direction="long",
        trigger_type="zone_rejection",
        entry_zone_low=1424.0,
        entry_zone_high=1434.0,
        order_type="market",
        risk_pct_equity=6.0,
        requested_leverage=4.0,
        target_effective_leverage=3.0,
        stop_loss_price=1390.0,
        tp1_price=1472.0,
        tp1_close_ratio=0.4,
        move_sl_to_breakeven_on_tp1=True,
        tp2_price=1498.0,
        invalidation_price=1390.0,
        created_at=t0,
    )
    pb = TradingPlaybook(
        agent_id="ag-v84",
        session_id="bt:v84",
        version=1,
        capital_plan=CapitalAllocationPlan(cash_reserve_pct=20.0, deployable_margin_usdt=8000.0, max_single_trade_risk_pct=6.0),
        strategic_view=StrategicHorizonView(bias="bullish"),
        tactical_view=TacticalHorizonView(regime="trend"),
        action_plans=[plan],
    )

    # 1) _build_entry_decision 远端兜底止盈自动外延一倍波段（1429 -> 1498，wave=69 => safety=1567）
    entry_snap = SimpleNamespace(timestamp=t0, prices={"ETHUSDT": Decimal("1429.0")}, klines={})
    dec_entry = coord._build_entry_decision(
        plan=plan,
        playbook=pb,
        snapshot=entry_snap,
        account=_dummy_account(),
        capital_snapshot={"current_equity_usdt": 10000.0, "available_balance_usdt": 10000.0},
        confirm_reason="test",
        override_order_type="market",
    )
    assert dec_entry is not None
    assert dec_entry["take_profit_price"] == pytest.approx(1567.0, abs=1e-4)
    assert dec_entry["trade_plan"]["dynamic_tp2_trailing"] is True
    assert dec_entry["trade_plan"]["tp2_price"] == pytest.approx(1498.0, abs=1e-4)

    # 构造持仓
    acct = VirtualAccount(initial_capital=Decimal("10000"))
    acct.open_long("ETHUSDT", Decimal("15"), Decimal("1429"), t0, leverage=Decimal("4"))
    pos = acct.get_position("ETHUSDT")
    pos.trade_plan = dict(dec_entry["trade_plan"])
    plan.status = "in_position"
    plan.entry_price = 1429.0
    plan.entry_time = t0
    plan.entry_quantity = 15.0
    plan.current_stop_loss = 1390.0

    watcher = PlaybookWatcher()

    # 2) TP1 触达（1474）：减仓 40%，保本上移，tp2_price 保持远端兜底 1567（绝不封顶全平）
    tp1_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=2),
        prices={"ETHUSDT": Decimal("1474.0")},
        current_bars={"ETHUSDT": SimpleNamespace(timestamp=t0 + timedelta(hours=1), open=1450.0, high=1475.0, low=1448.0, close=1474.0)},
        multi_tf_klines={"ETHUSDT": {"1h": [_bar(t0 + timedelta(hours=1), 1450.0, 1475.0, 1448.0, 1474.0)], "4h": []}},
        klines={},
    )
    res_tp1 = watcher.evaluate(
        playbook=pb,
        snapshot=tp1_snap,
        account=acct,
        capital_snapshot={"current_equity_usdt": 10675.0},
        now=t0 + timedelta(hours=2),
        active_directives=[],
        has_new_news=False,
        trader_config=cfg["traderConfig"],
    )
    assert len(res_tp1.auto_actions) == 1
    assert res_tp1.auto_actions[0]["kind"] == "tp1_partial_close"
    assert res_tp1.auto_actions[0]["tp2_price"] == pytest.approx(1567.0, abs=0.02)
    pb = res_tp1.updated_playbook
    assert pb.action_plans[0].status == "tp1_hit"
    assert pb.action_plans[0].current_stop_loss > 1429.0

    # 3) TP1 后新收 4H 结构低点上抬 -> 发出 update_protection 棘轮上移止损（且 RiskKernel 放行）
    hist_1h = [_bar(t0 - timedelta(hours=22 - i), 1430.0 + i * 2.0, 1434.0 + i * 2.0, 1428.0 + i * 2.0, 1432.0 + i * 2.0) for i in range(22)]
    hist_1h.append(_bar(t0 + timedelta(hours=3), 1474.0, 1492.0, 1472.0, 1490.0))
    bars_4h_up = [_bar(t0, 1430.0, 1492.0, 1462.0, 1490.0)]  # close_dt = t0 + 4h
    trail_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=4),
        prices={"ETHUSDT": Decimal("1490.0")},
        current_bars={"ETHUSDT": SimpleNamespace(timestamp=t0 + timedelta(hours=3), open=1474.0, high=1492.0, low=1472.0, close=1490.0)},
        multi_tf_klines={"ETHUSDT": {"1h": hist_1h, "4h": bars_4h_up}},
        klines={},
    )
    res_trail = watcher.evaluate(
        playbook=pb,
        snapshot=trail_snap,
        account=acct,
        capital_snapshot={"current_equity_usdt": 10900.0},
        now=t0 + timedelta(hours=4),
        active_directives=[],
        has_new_news=False,
        trader_config=cfg["traderConfig"],
    )
    upd_acts = [a for a in res_trail.auto_actions if a["kind"] == "trailing_stop_update"]
    assert len(upd_acts) == 1
    sl_after_4h = upd_acts[0]["stop_loss_price"]
    assert sl_after_4h > pb.action_plans[0].current_stop_loss
    assert sl_after_4h < 1490.0
    rk = RiskKernel.from_strategy_config(cfg)
    ev_upd = rk.evaluate(coord._build_auto_exit_decision(upd_acts[0], res_trail.updated_playbook), acct, {"ETHUSDT": Decimal("1490.0")})
    assert ev_upd.approved
    pb = res_trail.updated_playbook

    # 4) 触达 TP2（1498 -> 拉升到 1540）：不直接全平，而是激活 tp2_trailing_activated 并瞬间抬锁至 TP2 地板（>= 1498*0.994 = 1489.01）
    tp2_run_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=6),
        prices={"ETHUSDT": Decimal("1540.0")},
        current_bars={"ETHUSDT": SimpleNamespace(timestamp=t0 + timedelta(hours=5), open=1500.0, high=1545.0, low=1498.0, close=1540.0)},
        multi_tf_klines={
            "ETHUSDT": {
                "1h": hist_1h + [_bar(t0 + timedelta(hours=5), 1500.0, 1545.0, 1498.0, 1540.0, 1800.0)],
                "4h": bars_4h_up,
            }
        },
        klines={},
    )
    res_tp2 = watcher.evaluate(
        playbook=pb,
        snapshot=tp2_run_snap,
        account=acct,
        capital_snapshot={"current_equity_usdt": 11600.0},
        now=t0 + timedelta(hours=6),
        active_directives=[],
        has_new_news=False,
        trader_config=cfg["traderConfig"],
    )
    assert all(a["kind"] != "tp2_full_close" and a["kind"] != "tp2_dynamic_exit" for a in res_tp2.auto_actions)
    assert res_tp2.updated_playbook.action_plans[0].tp2_trailing_activated is True
    assert res_tp2.updated_playbook.action_plans[0].current_stop_loss >= round(1498.0 * 0.994, 4)
    pb = res_tp2.updated_playbook

    # 5) 激活 TP2 后出现 1H 放量长上影滞涨衰竭 -> 立即发出 tp2_dynamic_exit 右侧全平（trigger_price=None）
    exh_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=7),
        prices={"ETHUSDT": Decimal("1548.0")},
        current_bars={"ETHUSDT": SimpleNamespace(timestamp=t0 + timedelta(hours=6), open=1545.0, high=1588.0, low=1542.0, close=1548.0)},
        multi_tf_klines={
            "ETHUSDT": {
                "1h": hist_1h
                + [
                    _bar(t0 + timedelta(hours=5), 1500.0, 1545.0, 1498.0, 1540.0, 1800.0),
                    _bar(t0 + timedelta(hours=6), 1545.0, 1588.0, 1542.0, 1548.0, 2200.0),
                ],
                "4h": bars_4h_up,
            }
        },
        klines={},
    )
    res_exh = watcher.evaluate(
        playbook=pb,
        snapshot=exh_snap,
        account=acct,
        capital_snapshot={"current_equity_usdt": 11700.0},
        now=t0 + timedelta(hours=7),
        active_directives=[],
        has_new_news=False,
        trader_config=cfg["traderConfig"],
    )
    exh_acts = [a for a in res_exh.auto_actions if a["kind"] == "tp2_dynamic_exit"]
    assert len(exh_acts) == 1
    assert exh_acts[0]["action"] == "close_long"
    assert exh_acts[0]["trigger_price"] is None


def test_v8_4_goal_achieved_fee_buffer_and_same_bar_dedup():
    """验证 goal_achieved 达标全平扣减预估平仓手续费缓冲防擦边秒平，且与同拍 TP1 减仓自动去重防冲突。"""
    from backtest.virtual_account import VirtualAccount
    from trader.playbook.cio_agent import PlaybookCIOAgent
    from trader.playbook.coordinator import PlaybookCoordinator
    from trader.playbook.schemas import (
        ActionPlanItem,
        CapitalAllocationPlan,
        StrategicHorizonView,
        TacticalHorizonView,
        TradingPlaybook,
    )

    async def exercise():
        t0 = datetime(2026, 12, 18, 6, 0, tzinfo=timezone.utc)
        cfg = {
            "symbols": ["ETHUSDT"],
            "tradingStyle": "balanced",
            "initialCapital": 10000.0,
            "targetProfit": {"type": "percentage", "value": 10.0},
            "maxLeverage": 5.0,
            "traderConfig": {
                "sniperMode": True,
                "flattenOnGoalAchieved": True,
                "freezeTacticalReplanInPosition": True,
                "enableWebNewsForPlaybook": False,
                "enableVolatilityShockWakeup": False,
                "tacticalReviewHours": 24,
            },
            "hardRiskPolicy": {"allowedSymbols": ["ETHUSDT"], "maxDrawdownPct": 32.0},
        }
        store = InMemoryPlaybookStore()
        cio = PlaybookCIOAgent(
            llm=ScriptedCIOLLM({
                "draft": {
                    "revision_summary": "达标边界观测",
                    "capital_plan": {"cash_reserve_pct": 60.0, "deployable_margin_usdt": 4000.0, "max_single_trade_risk_pct": 6.0},
                    "strategic_view": {"bias": "bearish"},
                    "tactical_view": {"regime": "trend", "summary": "继续持有"},
                    "action_plans": [],
                    "wakeup_triggers": [],
                }
            }),
            strategy_config=cfg,
        )
        coord = PlaybookCoordinator(
            agent_id="ag-ga",
            session_id="bt:ga",
            store=store,
            cio_agent=cio,
            strategy_config=cfg,
        )
        plan = ActionPlanItem(
            symbol="ETHUSDT",
            scenario_group="ETHUSDT:sniper",
            scenario_name="空单达标去重",
            direction="short",
            trigger_type="zone_rejection",
            entry_zone_low=1490.0,
            entry_zone_high=1500.0,
            order_type="market",
            risk_pct_equity=6.0,
            requested_leverage=5.0,
            stop_loss_price=1516.0,
            tp1_price=1452.0,
            tp1_close_ratio=0.4,
            move_sl_to_breakeven_on_tp1=True,
            tp2_price=1420.0,
            invalidation_price=1516.0,
            status="in_position",
            entry_price=1491.4,
            entry_time=t0,
            entry_quantity=15.0,
            current_stop_loss=1516.0,
        )
        pb = TradingPlaybook(
            agent_id="ag-ga",
            session_id="bt:ga",
            version=1,
            capital_plan=CapitalAllocationPlan(
                capital_posture="profit_protection",
                initial_capital_usdt=10000.0,
                current_equity_usdt=10900.0,
                available_balance_usdt=5000.0,
                target_profit_usdt=1000.0,
                target_profit_pct=10.0,
                cash_reserve_pct=40.0,
                deployable_margin_usdt=5000.0,
                max_single_trade_risk_pct=6.0,
            ),
            strategic_view=StrategicHorizonView(bias="bearish"),
            tactical_view=TacticalHorizonView(regime="trend"),
            action_plans=[plan],
        )
        await store.save_playbook(pb)

        # Case A: 账面刚摸 11,005（未扣平仓成本 $21.58，平后净值仅 $10,983 < $11,000）-> 严禁擦边秒平！
        acct_edge = VirtualAccount(initial_capital=Decimal("10000"))
        acct_edge.open_short("ETHUSDT", Decimal("15"), Decimal("1491.4"), t0, leverage=Decimal("5"))
        # 调高 balance 使 equity = 11005 @ price=1439 (uPnL ≈ +786)
        acct_edge.update_positions_pnl({"ETHUSDT": Decimal("1439")})
        acct_edge.balance += Decimal("11005") - acct_edge.equity
        acct_edge.update_positions_pnl({"ETHUSDT": Decimal("1439")})
        snap_edge = SimpleNamespace(
            timestamp=t0 + timedelta(hours=2),
            prices={"ETHUSDT": Decimal("1439")},
            current_bars={"ETHUSDT": SimpleNamespace(timestamp=t0 + timedelta(hours=1), open=1470.0, high=1472.0, low=1438.0, close=1439.0)},
            multi_tf_klines={},
            klines={},
        )
        # 确保 tp1/tp2 不干扰 Case A（保持 tp2 < tp1 满足短单校验）
        pb.action_plans[0].tp1_price = 1400.0
        pb.action_plans[0].tp2_price = 1350.0
        await store.save_playbook(pb)
        out_edge = await coord.step(snapshot=snap_edge, account=acct_edge, now=t0 + timedelta(hours=2))
        assert not any(d.get("source") == "playbook_goal_lockout" for d in out_edge.decisions)
        assert not any(e.get("type") == "goal_achieved_lockout_activated" for e in out_edge.events)

        # Case B: 独立新 store，账面稳达 11,050（扣预估平仓成本 ~$21.58 后仍 >= 11,000）且同拍触发 TP1(1452)
        # -> 仅发射 close_short（playbook_goal_lockout），自动跳过同标的 reduce_short（tp1_partial_close）！
        store_b = InMemoryPlaybookStore()
        coord_b = PlaybookCoordinator(
            agent_id="ag-ga",
            session_id="bt:ga-b",
            store=store_b,
            cio_agent=cio,
            strategy_config=cfg,
        )
        pb_b = pb.model_copy(deep=True)
        pb_b.session_id = "bt:ga-b"
        pb_b.action_plans[0].tp1_price = 1452.0
        pb_b.action_plans[0].tp2_price = 1420.0
        pb_b.action_plans[0].status = "in_position"
        pb_b.capital_plan.capital_posture = "profit_protection"
        await store_b.save_playbook(pb_b)
        acct_clear = VirtualAccount(initial_capital=Decimal("10000"))
        acct_clear.open_short("ETHUSDT", Decimal("15"), Decimal("1491.4"), t0, leverage=Decimal("5"))
        acct_clear.update_positions_pnl({"ETHUSDT": Decimal("1439")})
        acct_clear.balance += Decimal("11050") - acct_clear.equity
        acct_clear.update_positions_pnl({"ETHUSDT": Decimal("1439")})
        out_clear = await coord_b.step(snapshot=snap_edge, account=acct_clear, now=t0 + timedelta(hours=2))
        assert [d["action"] for d in out_clear.decisions] == ["close_short"]
        assert out_clear.decisions[0]["source"] == "playbook_goal_lockout"
        assert any(e.get("type") == "goal_achieved_lockout_activated" for e in out_clear.events)

    asyncio.run(exercise())


def test_v8_5_real_rr_gate_impulse_filter_and_scaled_style_loss_cap():
    """验证 V8.5 手术1+2：真实盈亏比/追单门禁、统一振幅量能质检、弱量反向长影过滤、及动态缩放风格亏损上限。"""
    from trader.playbook.cio_agent import PlaybookCIOAgent
    from trader.playbook.coordinator import PlaybookCoordinator
    from trader.playbook.schemas import (
        ActionPlanItem,
        CapitalAllocationPlan,
        StrategicHorizonView,
        TacticalHorizonView,
        TradingPlaybook,
    )
    from trader.playbook.sniper_sizing import resolve_effective_style_loss_cap_pct
    from trader.playbook.watcher import PlaybookWatcher

    t0 = datetime(2026, 12, 18, 0, 0, tzinfo=timezone.utc)

    def _bar(ts: datetime, o: float, h: float, l: float, c: float, v: float = 1000.0) -> dict:
        return {"timestamp": ts, "open": o, "high": h, "low": l, "close": c, "volume": v}

    watcher = PlaybookWatcher()
    base_hist = [_bar(t0 - timedelta(hours=25 - i), 1480.0, 1485.0, 1475.0, 1480.0, 1000.0) for i in range(24)]

    # 1) 追单导致偏离区外 > max_chase_dist / 真实 RR1 < 0.70 / RR2 < 1.65 -> 全部拒绝（复现 RT13 / RT15）
    rt13_long = ActionPlanItem(
        symbol="ETHUSDT",
        scenario_group="ETHUSDT:sniper",
        scenario_name="RT13 回踩多",
        direction="long",
        trigger_type="zone_rejection",
        entry_zone_low=1515.0,
        entry_zone_high=1533.0,
        order_type="market",
        risk_pct_equity=5.0,
        requested_leverage=3.0,
        stop_loss_price=1497.5,
        tp1_price=1572.0,
        tp2_price=1650.0,
        invalidation_price=1497.5,
        created_at=t0,
    )
    rt13_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=2),
        prices={"ETHUSDT": Decimal("1548.2")},
        multi_tf_klines={
            "ETHUSDT": {
                "1h": base_hist
                + [
                    _bar(t0, 1525.0, 1545.0, 1522.0, 1543.7, 1300.0),
                    _bar(t0 + timedelta(hours=1), 1543.7, 1553.8, 1543.3, 1548.2, 1300.0),
                ]
            }
        },
        klines={},
    )
    assert watcher._evaluate_zone_rejection_entry(rt13_long, rt13_snap, t0 + timedelta(hours=2))[0] is False

    # 区内但实际 RR1 < 0.70（例如 c=1455, SL=1511, TP1=1425 -> actRR1=0.54R）-> 拒绝
    low_rr1_short = ActionPlanItem(
        symbol="ETHUSDT",
        scenario_group="ETHUSDT:sniper",
        scenario_name="低RR1反抽空",
        direction="short",
        trigger_type="zone_rejection",
        entry_zone_low=1454.0,
        entry_zone_high=1470.0,
        order_type="market",
        risk_pct_equity=5.0,
        requested_leverage=3.0,
        stop_loss_price=1511.0,
        tp1_price=1425.0,
        tp2_price=1360.0,
        invalidation_price=1511.0,
        created_at=t0,
    )
    low_rr1_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"ETHUSDT": Decimal("1455.3")},
        multi_tf_klines={"ETHUSDT": {"1h": base_hist + [_bar(t0, 1461.0, 1472.0, 1451.0, 1455.3, 1680.0)]}},
        klines={},
    )
    assert watcher._evaluate_zone_rejection_entry(low_rr1_short, low_rr1_snap, t0 + timedelta(hours=1))[0] is False

    # 2) 反包缩量（vol=0.45x，复现 RT02 / RT04）、小振幅（range=0.77%，复现 RT09）、弱量收阳上影（vol=0.85x, uw=53%，复现 RT01）-> 全部拒绝
    valid_short = ActionPlanItem(
        symbol="ETHUSDT",
        scenario_group="ETHUSDT:sniper",
        scenario_name="标准阻力空",
        direction="short",
        trigger_type="zone_rejection",
        entry_zone_low=1490.0,
        entry_zone_high=1510.0,
        order_type="market",
        risk_pct_equity=5.0,
        requested_leverage=3.0,
        stop_loss_price=1530.0,
        tp1_price=1455.0,
        tp2_price=1400.0,
        invalidation_price=1530.0,
        created_at=t0,
    )
    # 2a) 缩量阴线反包 (vol=0.45x)
    low_vol_engulf = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"ETHUSDT": Decimal("1494.0")},
        multi_tf_klines={"ETHUSDT": {"1h": base_hist + [_bar(t0, 1510.0, 1512.0, 1492.0, 1494.0, 450.0)]}},
        klines={},
    )
    assert watcher._evaluate_zone_rejection_entry(valid_short, low_vol_engulf, t0 + timedelta(hours=1))[0] is False

    # 2b) 小振幅放量反包 (range=6.0 < 0.75 * ATR(10.0) = 7.5)
    small_rng_engulf = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"ETHUSDT": Decimal("1496.5")},
        multi_tf_klines={"ETHUSDT": {"1h": base_hist + [_bar(t0, 1501.0, 1502.0, 1496.0, 1496.5, 1400.0)]}},
        klines={},
    )
    assert watcher._evaluate_zone_rejection_entry(valid_short, small_rng_engulf, t0 + timedelta(hours=1))[0] is False

    # 2c) 弱量反向长上影 (vol=0.85x, c>o, upper_ratio=8.5/16=53% < 55%)
    weak_opp_wick = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"ETHUSDT": Decimal("1496.5")},
        multi_tf_klines={"ETHUSDT": {"1h": base_hist + [_bar(t0, 1492.0, 1505.0, 1489.0, 1496.5, 850.0)]}},
        klines={},
    )
    assert watcher._evaluate_zone_rejection_entry(valid_short, weak_opp_wick, t0 + timedelta(hours=1))[0] is False

    # 3) 优质放量真拒绝（vol=2.17x, range=1.89%, 区内成交, actRR1=1.01R, actRR2=2.50R）-> 正常放行（复现 RT10）
    rt10_good_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"ETHUSDT": Decimal("1492.5")},
        multi_tf_klines={"ETHUSDT": {"1h": base_hist + [_bar(t0, 1481.0, 1508.4, 1480.2, 1492.5, 2170.0)]}},
        klines={},
    )
    ok_rt10, tag_rt10 = watcher._evaluate_zone_rejection_entry(valid_short, rt10_good_snap, t0 + timedelta(hours=1))
    assert ok_rt10 is True and "放量长上影滞涨" in tag_rt10

    # 4) 动态缩放单笔最大亏损上限校验
    assert resolve_effective_style_loss_cap_pct("balanced", 1.0) == 5.0
    assert resolve_effective_style_loss_cap_pct("balanced", 0.75) == 3.75
    assert resolve_effective_style_loss_cap_pct("balanced", 0.5) == 2.5
    assert resolve_effective_style_loss_cap_pct("balanced", 0.375) == 1.88
    assert resolve_effective_style_loss_cap_pct("balanced", 0.25) == 1.5
    assert resolve_effective_style_loss_cap_pct("conservative", 0.25) == 1.0
    assert resolve_effective_style_loss_cap_pct("aggressive", 0.25) == 3.0
    assert resolve_effective_style_loss_cap_pct("ultra_aggressive", 0.5) is None

    # Coordinator _build_entry_decision 严格执行防御期 B 级（0.375x -> 1.88%）与正常 A 级（1.0x -> 5.0%）封顶
    cfg_bal = {
        "symbols": ["ETHUSDT"],
        "tradingStyle": "balanced",
        "initialCapital": 10000.0,
        "maxLeverage": 5.0,
        "traderConfig": {"sniperMode": True},
        "hardRiskPolicy": {"allowedSymbols": ["ETHUSDT"], "maxDrawdownPct": 32.0},
    }
    cio = PlaybookCIOAgent(llm=ScriptedCIOLLM({}), strategy_config=cfg_bal)
    coord = PlaybookCoordinator(
        agent_id="ag-v85",
        session_id="bt:v85",
        store=InMemoryPlaybookStore(),
        cio_agent=cio,
        strategy_config=cfg_bal,
    )
    def_b_plan = valid_short.model_copy(
        update={
            "applied_risk_multiplier": 0.375,
            "target_effective_leverage": 1.88,
            "requested_leverage": 3.0,
            "stop_loss_price": 1540.0,
        }
    )
    norm_a_plan = valid_short.model_copy(
        update={
            "applied_risk_multiplier": 1.0,
            "target_effective_leverage": 5.0,
            "requested_leverage": 5.0,
            "stop_loss_price": 1540.0,
        }
    )
    pb_v85 = TradingPlaybook(
        agent_id="ag-v85",
        session_id="bt:v85",
        version=1,
        capital_plan=CapitalAllocationPlan(
            capital_posture="defensive_drawdown",
            cash_reserve_pct=20.0,
            deployable_margin_usdt=8000.0,
            max_single_trade_risk_pct=5.0,
        ),
        strategic_view=StrategicHorizonView(bias="bearish"),
        tactical_view=TacticalHorizonView(regime="range"),
        action_plans=[def_b_plan, norm_a_plan],
    )
    snap_px = SimpleNamespace(timestamp=t0 + timedelta(hours=1), prices={"ETHUSDT": Decimal("1492.5")}, klines={})
    dec_def_b = coord._build_entry_decision(
        plan=def_b_plan,
        playbook=pb_v85,
        snapshot=snap_px,
        account=_dummy_account(),
        capital_snapshot={"current_equity_usdt": 10000.0, "available_balance_usdt": 10000.0},
        confirm_reason="test-def-b",
        override_order_type="market",
    )
    assert dec_def_b is not None
    loss_def_b = float(dec_def_b["quantity"]) * (1540.0 - 1492.5)
    assert loss_def_b == pytest.approx(188.0, abs=0.5)

    dec_norm_a = coord._build_entry_decision(
        plan=norm_a_plan,
        playbook=pb_v85,
        snapshot=snap_px,
        account=_dummy_account(),
        capital_snapshot={"current_equity_usdt": 10000.0, "available_balance_usdt": 10000.0},
        confirm_reason="test-norm-a",
        override_order_type="market",
    )
    assert dec_norm_a is not None
    loss_norm_a = float(dec_norm_a["quantity"]) * (1540.0 - 1492.5)
    assert loss_norm_a == pytest.approx(500.0, abs=0.5)

    # CIOAgent 规划期在防御期 B 级下优先降杠杆（可降至 0.25x），保持原 4H 结构止损不被挤进噪点
    raw_cio_plan = {
        "symbol": "ETHUSDT",
        "scenario_group": "ETHUSDT:sniper",
        "scenario_name": "防御期 B 级反抽空",
        "direction": "short",
        "trigger_type": "zone_rejection",
        "entry_zone_low": 1490.0,
        "entry_zone_high": 1510.0,
        "order_type": "market",
        "stop_loss_price": 1560.0,
        "tp1_price": 1420.0,
        "tp2_price": 1340.0,
        "invalidation_price": 1560.0,
        "trend_alignment": "range_boundary",
        "macro_1d_trend": "range",
    }
    cap_def = CapitalAllocationPlan(
        capital_posture="defensive_drawdown",
        cash_reserve_pct=20.0,
        deployable_margin_usdt=8000.0,
        max_single_trade_risk_pct=5.0,
    )
    built_def_b = cio._sanitize_action_plan(
        raw_item=raw_cio_plan,
        capital_plan=cap_def,
        now_utc=t0,
        default_expires_hours=48,
        default_tp1_ratio=0.4,
        default_be_on_tp1=True,
        symbol_overview={"price": 1485.0, "timeframes": {"1d": {"ema_alignment": "mixed"}}},
        sniper_mode=True,
        base_risk_pct=5.0,
        consecutive_losses=0,
        macro_1d_bias_fallback="range",
    )
    assert built_def_b is not None
    assert built_def_b.applied_risk_multiplier == pytest.approx(0.375, abs=1e-3)
    assert built_def_b.stop_loss_price == pytest.approx(1560.0, abs=1e-4)
    assert built_def_b.target_effective_leverage is not None and built_def_b.target_effective_leverage < 0.50
    implied_cio_loss_pct = built_def_b.target_effective_leverage * (abs(1500.0 - 1560.0) / 1500.0) * 100.0
    assert implied_cio_loss_pct <= 1.88 + 0.05


def test_v8_6_doji_rejection_breakout_gate_and_dual_track_oco():
    """验证 V8.6：对称十字陀螺/弱量反向长影拦截、突破放量与盈亏比门禁、以及双轨 OCO 互不误打断重规划。"""
    from trader.playbook.schemas import (
        ActionPlanItem,
        CapitalAllocationPlan,
        StrategicHorizonView,
        TacticalHorizonView,
        TradingPlaybook,
    )
    from trader.playbook.watcher import PlaybookWatcher

    t0 = datetime(2026, 12, 12, 0, 0, tzinfo=timezone.utc)

    def _bar(ts: datetime, o: float, h: float, l: float, c: float, v: float = 1000.0) -> dict:
        return {"timestamp": ts, "open": o, "high": h, "low": l, "close": c, "volume": v}

    watcher = PlaybookWatcher()
    base_hist = [_bar(t0 - timedelta(hours=25 - i), 1440.0, 1445.0, 1435.0, 1440.0, 1000.0) for i in range(24)]

    short_plan = ActionPlanItem(
        symbol="ETHUSDT",
        scenario_group="ETHUSDT:sniper",
        scenario_name="4H 阻力空",
        direction="short",
        trigger_type="zone_rejection",
        entry_zone_low=1442.0,
        entry_zone_high=1465.0,
        order_type="market",
        risk_pct_equity=5.0,
        requested_leverage=3.0,
        stop_loss_price=1490.0,
        tp1_price=1406.0,
        tp2_price=1332.0,
        invalidation_price=1490.0,
        created_at=t0,
    )

    # 1) 复现 RT03 对称十字陀螺（uw=44%, lw=41%, vol=1.70x）-> 必须拒绝！
    rt03_doji = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"ETHUSDT": Decimal("1442.24")},
        multi_tf_klines={"ETHUSDT": {"1h": base_hist + [_bar(t0, 1439.72, 1449.59, 1432.76, 1442.24, 1700.0)]}},
        klines={},
    )
    assert watcher._evaluate_zone_rejection_entry(short_plan, rt03_doji, t0 + timedelta(hours=1))[0] is False

    # 2) 复现 RT04 弱量收阳长上影（vol=0.89x, c>o, uw=62%）-> 必须拒绝！
    rt04_weak_bull_wick = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"ETHUSDT": Decimal("1445.0")},
        multi_tf_klines={"ETHUSDT": {"1h": base_hist + [_bar(t0, 1441.0, 1456.0, 1439.5, 1445.0, 890.0)]}},
        klines={},
    )
    assert watcher._evaluate_zone_rejection_entry(short_plan, rt04_weak_bull_wick, t0 + timedelta(hours=1))[0] is False

    # 3) 放量净长上影（vol=1.38x, uw=55%, lw=14%）-> 正常放行！
    clean_high_vol_wick = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"ETHUSDT": Decimal("1445.0")},
        multi_tf_klines={"ETHUSDT": {"1h": base_hist + [_bar(t0, 1441.0, 1460.0, 1438.0, 1445.0, 1380.0)]}},
        klines={},
    )
    ok_clean, tag_clean = watcher._evaluate_zone_rejection_entry(short_plan, clean_high_vol_wick, t0 + timedelta(hours=1))
    assert ok_clean is True and "放量长上影滞涨" in tag_clean

    # 4) breakout_close 放量与真实盈亏比门禁（breakdown_below）
    brk_short = ActionPlanItem(
        symbol="ETHUSDT",
        scenario_group="ETHUSDT:sniper",
        scenario_name="4H 放量下破接力",
        direction="short",
        trigger_type="breakdown_below",
        entry_zone_low=1410.0,
        entry_zone_high=1420.0,
        order_type="market",
        risk_pct_equity=5.0,
        requested_leverage=3.0,
        stop_loss_price=1455.0,
        tp1_price=1375.0,
        tp2_price=1320.0,
        invalidation_price=1455.0,
        created_at=t0,
    )
    # 4a) 缩量假突破 (vol=0.80x) -> 拒绝
    low_vol_brk = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"ETHUSDT": Decimal("1412.0")},
        multi_tf_klines={"ETHUSDT": {"1h": base_hist + [_bar(t0, 1425.0, 1426.0, 1410.0, 1412.0, 800.0)]}},
        klines={},
    )
    assert watcher._evaluate_breakout_close_entry(brk_short, low_vol_brk, t0 + timedelta(hours=1), 1412.0, 1410.0, 1426.0)[0] is False

    # 4b) 追飞低赔率 (c=1395, SL=1455 -> dist=60, TP2=1320 -> RR2=1.25R < 1.40R) -> 拒绝
    low_rr_brk = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"ETHUSDT": Decimal("1395.0")},
        multi_tf_klines={"ETHUSDT": {"1h": base_hist + [_bar(t0, 1422.0, 1424.0, 1393.0, 1395.0, 1800.0)]}},
        klines={},
    )
    assert watcher._evaluate_breakout_close_entry(brk_short, low_rr_brk, t0 + timedelta(hours=1), 1395.0, 1393.0, 1424.0)[0] is False

    # 4c) 放量好赔率实体下破 (vol=1.60x, c=1412, SL=1455 -> dist=43, TP1=1375 -> RR1=0.86R, TP2=1320 -> RR2=2.14R) -> 放行
    good_brk = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"ETHUSDT": Decimal("1412.0")},
        multi_tf_klines={"ETHUSDT": {"1h": base_hist + [_bar(t0, 1426.0, 1427.0, 1409.0, 1412.0, 1600.0)]}},
        klines={},
    )
    ok_gbrk, tag_gbrk = watcher._evaluate_breakout_close_entry(brk_short, good_brk, t0 + timedelta(hours=1), 1412.0, 1409.0, 1427.0)
    assert ok_gbrk is True and "1H 实体收盘下破确认" in tag_gbrk

    # 5) 双轨 OCO 护栏：同 scenario_group 下 A 轨 zone_rejection 触及 cancel_if_price(1425)，
    # B 轨 breakdown_below(1410-1420) 同拍触发 -> 不提前触发 needs_replan，B 轨进入 direct_market_entries！
    track_a = short_plan.model_copy(
        update={
            "plan_id": "plan-a-rej",
            "entry_zone_low": 1445.0,
            "entry_zone_high": 1465.0,
            "cancel_if_price": 1425.0,
            "invalidation_price": 1490.0,
        }
    )
    track_b = brk_short.model_copy(update={"plan_id": "plan-b-brk"})
    pb_dual = TradingPlaybook(
        agent_id="ag-dual",
        session_id="bt:dual",
        version=1,
        as_of=t0,
        next_tactical_review_at=t0 + timedelta(hours=12),
        next_strategic_review_at=t0 + timedelta(days=7),
        capital_plan=CapitalAllocationPlan(cash_reserve_pct=20.0, deployable_margin_usdt=8000.0, max_single_trade_risk_pct=5.0),
        strategic_view=StrategicHorizonView(bias="bearish"),
        tactical_view=TacticalHorizonView(regime="trend"),
        action_plans=[track_a, track_b],
    )
    res_dual = watcher.evaluate(
        playbook=pb_dual,
        snapshot=good_brk,
        account=_dummy_account(),
        capital_snapshot={"current_equity_usdt": 10000.0, "capital_posture": "normal_accumulation"},
        now=t0 + timedelta(hours=1),
        trader_config={"sniperMode": True, "enableVolatilityShockWakeup": False},
    )
    assert res_dual.needs_replan is False
    assert [p.plan_id for p in res_dual.direct_market_entries] == ["plan-b-brk"]
    upd_a = next(p for p in res_dual.updated_playbook.action_plans if p.plan_id == "plan-a-rej")
    assert upd_a.status == "invalidated"


def test_v8_7_4h_breathing_trailing_stop_and_breakout_tp2_gate():
    """验证 V8.7：TP1 后 4H 近3根趋势呼吸追踪不洗飞主浪，以及突破单解除错位 RR1 限制（复现 RT01 与 v63）。"""
    from backtest.virtual_account import VirtualAccount
    from trader.playbook.schemas import (
        ActionPlanItem,
        CapitalAllocationPlan,
        StrategicHorizonView,
        TacticalHorizonView,
        TradingPlaybook,
    )
    from trader.playbook.watcher import PlaybookWatcher

    t0 = datetime(2026, 12, 4, 6, 0, tzinfo=timezone.utc)

    def _bar(ts: datetime, o: float, h: float, l: float, c: float, v: float = 1000.0) -> dict:
        return {"timestamp": ts, "open": o, "high": h, "low": l, "close": c, "volume": v}

    watcher = PlaybookWatcher()
    acct = VirtualAccount(initial_capital=Decimal("10000"))
    acct.open_short("ETHUSDT", Decimal("8"), Decimal("1636"), t0, leverage=Decimal("3"))

    plan = ActionPlanItem(
        symbol="ETHUSDT",
        scenario_group="ETHUSDT:sniper",
        scenario_name="RT01 4H 主跌浪空",
        direction="short",
        trigger_type="zone_rejection",
        entry_zone_low=1635.0,
        entry_zone_high=1660.0,
        order_type="market",
        risk_pct_equity=5.0,
        requested_leverage=3.0,
        stop_loss_price=1675.0,
        current_stop_loss=1634.85,
        breakeven_moved=True,
        tp1_price=1560.0,
        tp1_close_ratio=0.4,
        tp1_executed_at=t0 + timedelta(hours=8),
        tp2_price=1420.0,
        invalidation_price=1675.0,
        status="tp1_hit",
        entry_price=1636.0,
        entry_quantity=8.0,
        entry_time=t0,
        created_at=t0 - timedelta(hours=2),
    )
    pb = TradingPlaybook(
        agent_id="ag-v87",
        session_id="bt:v87",
        version=1,
        as_of=t0,
        next_tactical_review_at=t0 + timedelta(hours=24),
        next_strategic_review_at=t0 + timedelta(days=7),
        capital_plan=CapitalAllocationPlan(cash_reserve_pct=20.0, deployable_margin_usdt=8000.0, max_single_trade_risk_pct=5.0),
        strategic_view=StrategicHorizonView(bias="bearish"),
        tactical_view=TacticalHorizonView(regime="trend"),
        action_plans=[plan],
    )

    # 1a) RT01 正常反抽至 1567（高于 TP1=1560，未延续下破）：绝不收紧止损到 1597，保留 1634.85 保护主跌浪！
    bars_4h_bounce = [
        _bar(t0 + timedelta(hours=2), 1633.0, 1651.0, 1545.0, 1555.0),
        _bar(t0 + timedelta(hours=6), 1555.0, 1589.6, 1535.0, 1569.0),
        _bar(t0 + timedelta(hours=10), 1569.0, 1575.0, 1550.0, 1567.0),
    ]
    bounce_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=14),
        prices={"ETHUSDT": Decimal("1567.2")},
        current_bars={"ETHUSDT": SimpleNamespace(timestamp=t0 + timedelta(hours=13), open=1569.0, high=1573.0, low=1562.0, close=1567.2)},
        multi_tf_klines={"ETHUSDT": {"1h": [], "4h": bars_4h_bounce}},
        klines={},
    )
    res_bounce = watcher.evaluate(
        playbook=pb,
        snapshot=bounce_snap,
        account=acct,
        capital_snapshot={"current_equity_usdt": 10500.0},
        now=t0 + timedelta(hours=14),
        trader_config={"sniperMode": True, "dynamicTp2Trailing": True},
    )
    assert not any(a["kind"] == "trailing_stop_update" for a in res_bounce.auto_actions)
    assert res_bounce.updated_playbook.action_plans[0].current_stop_loss == pytest.approx(1634.85, abs=1e-4)

    # 1b) 价格延续跌破 TP1 至 1490，近 3 根 4H 高点下移至 [1589, 1564, 1530] -> 稳健下移止损且留足 0.60×4H ATR 呼吸位
    bars_4h_ext = [
        _bar(t0 + timedelta(hours=6), 1585.0, 1589.0, 1545.0, 1558.0),
        _bar(t0 + timedelta(hours=10), 1558.0, 1564.0, 1515.0, 1525.0),
        _bar(t0 + timedelta(hours=14), 1525.0, 1530.0, 1485.0, 1490.0),
    ]
    # ATR(4H) = avg(49, 45) = 47 -> cand_sl = 1589 + 0.60*47 = 1617.2
    ext_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=18),
        prices={"ETHUSDT": Decimal("1490.0")},
        current_bars={"ETHUSDT": SimpleNamespace(timestamp=t0 + timedelta(hours=17), open=1510.0, high=1512.0, low=1488.0, close=1490.0)},
        multi_tf_klines={"ETHUSDT": {"1h": [], "4h": bars_4h_ext}},
        klines={},
    )
    res_ext = watcher.evaluate(
        playbook=pb,
        snapshot=ext_snap,
        account=acct,
        capital_snapshot={"current_equity_usdt": 11100.0},
        now=t0 + timedelta(hours=18),
        trader_config={"sniperMode": True, "dynamicTp2Trailing": True},
    )
    upd_acts = [a for a in res_ext.auto_actions if a["kind"] == "trailing_stop_update"]
    assert len(upd_acts) == 1
    assert upd_acts[0]["stop_loss_price"] == pytest.approx(1589.0 + 0.60 * 47.0, abs=0.2)
    assert upd_acts[0]["stop_loss_price"] < 1634.85

    # 2) 复现 v63 突破浪：breakout_above [1508.4, 1514.0], SL=1480, TP1=1540, TP2=1610，
    # 1H 放量实体大阳收在 1528.14（距近端 TP1 仅 0.25R，但未打穿 TP1 且 TP2=1.70R >= 1.40R）-> 正常放行！
    t_brk = datetime(2026, 12, 19, 0, 0, tzinfo=timezone.utc)
    v63_brk = ActionPlanItem(
        symbol="ETHUSDT",
        scenario_group="ETHUSDT:sniper",
        scenario_name="v63 放量突破",
        direction="long",
        trigger_type="breakout_above",
        entry_zone_low=1508.4,
        entry_zone_high=1514.0,
        order_type="market",
        risk_pct_equity=5.0,
        requested_leverage=3.0,
        stop_loss_price=1480.0,
        tp1_price=1540.0,
        tp2_price=1610.0,
        invalidation_price=1480.0,
        created_at=t_brk,
    )
    hist_v63 = [_bar(t_brk - timedelta(hours=24 - i), 1495.0, 1502.0, 1490.0, 1498.0, 1000.0) for i in range(24)]
    v63_snap = SimpleNamespace(
        timestamp=t_brk + timedelta(hours=6),
        prices={"ETHUSDT": Decimal("1528.14")},
        multi_tf_klines={"ETHUSDT": {"1h": hist_v63 + [_bar(t_brk + timedelta(hours=5), 1499.03, 1540.0, 1493.45, 1528.14, 2000.0)]}},
        klines={},
    )
    ok_v63, tag_v63 = watcher._evaluate_breakout_close_entry(v63_brk, v63_snap, t_brk + timedelta(hours=6), 1528.14, 1493.45, 1540.0)
    assert ok_v63 is True and "1H 实体收盘上破确认" in tag_v63


def test_v8_8_atr_normalized_multi_asset_gold_and_touched_now_unlock():
    """验证 V8.8：1H ATR 全资产归一化（救活黄金 XAUTUSDT）与 touched_now 强拒绝解锁（保留隔拍追单拦截）。"""
    from backtest.virtual_account import VirtualAccount
    from trader.playbook.schemas import (
        ActionPlanItem,
        CapitalAllocationPlan,
        StrategicHorizonView,
        TacticalHorizonView,
        TradingPlaybook,
    )
    from trader.playbook.watcher import PlaybookWatcher

    t0 = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)

    def _bar(ts: datetime, o: float, h: float, l: float, c: float, v: float = 1000.0) -> dict:
        return {"timestamp": ts, "open": o, "high": h, "low": l, "close": c, "volume": v}

    watcher = PlaybookWatcher()

    # 1) 黄金 XAUTUSDT 低波动适配：价格 3650，1H ATR ≈ 9.0 U (0.25%)
    gold_hist = [_bar(t0 - timedelta(hours=24 - i), 3648.0, 3654.0, 3645.0, 3649.0, 1000.0) for i in range(24)]
    gold_short = ActionPlanItem(
        symbol="XAUTUSDT",
        scenario_group="XAUTUSDT:sniper",
        scenario_name="黄金 4H 阻力空",
        direction="short",
        trigger_type="zone_rejection",
        entry_zone_low=3650.0,
        entry_zone_high=3658.0,
        order_type="market",
        risk_pct_equity=5.0,
        requested_leverage=3.0,
        stop_loss_price=3670.0,
        tp1_price=3634.0,
        tp2_price=3610.0,
        invalidation_price=3670.0,
        created_at=t0,
    )
    # 1a) 振幅 9.0 U (0.25% >= 0.75 * 9.0)、TP1 距离 14.5 U (0.40% >= 0.50 * 9.0) -> 黄金正常触发！
    gold_ok_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"XAUTUSDT": Decimal("3648.5")},
        multi_tf_klines={"XAUTUSDT": {"1h": gold_hist + [_bar(t0, 3654.0, 3657.0, 3648.0, 3648.5, 1200.0)]}},
        klines={},
    )
    ok_g, tag_g = watcher._evaluate_zone_rejection_entry(gold_short, gold_ok_snap, t0 + timedelta(hours=1))
    assert ok_g is True and "阴线受阻反包" in tag_g

    # 1b) 振幅 5.0 U (< 0.75 * 9.0 = 6.75 U) 黄金小噪点 -> 依然拦截！
    gold_noise_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"XAUTUSDT": Decimal("3650.0")},
        multi_tf_klines={"XAUTUSDT": {"1h": gold_hist + [_bar(t0, 3653.5, 3654.5, 3649.5, 3650.0, 1200.0)]}},
        klines={},
    )
    assert watcher._evaluate_zone_rejection_entry(gold_short, gold_noise_snap, t0 + timedelta(hours=1))[0] is False

    # 1c) 黄金低波动突破单 (range=9.0 U = 0.25% >= 0.70 * 9.0) -> 正常触发！
    gold_brk = ActionPlanItem(
        symbol="XAUTUSDT",
        scenario_group="XAUTUSDT:sniper",
        scenario_name="黄金 1H 放量上破",
        direction="long",
        trigger_type="breakout_above",
        entry_zone_low=3652.0,
        entry_zone_high=3656.0,
        order_type="market",
        risk_pct_equity=5.0,
        requested_leverage=3.0,
        stop_loss_price=3638.0,
        tp1_price=3670.0,
        tp2_price=3695.0,
        invalidation_price=3638.0,
        created_at=t0,
    )
    gold_brk_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"XAUTUSDT": Decimal("3658.0")},
        multi_tf_klines={"XAUTUSDT": {"1h": gold_hist + [_bar(t0, 3650.0, 3659.0, 3650.0, 3658.0, 1400.0)]}},
        klines={},
    )
    ok_gb, tag_gb = watcher._evaluate_breakout_close_entry(gold_brk, gold_brk_snap, t0 + timedelta(hours=1), 3658.0, 3650.0, 3659.0)
    assert ok_gb is True and "1H 实体收盘上破确认" in tag_gb

    # 2) touched_now 强拒绝解锁 vs touched_prev 隔拍追单拦截（ETH ATR ≈ 15.0 U）
    eth_hist = [_bar(t0 - timedelta(hours=24 - i), 1810.0, 1820.0, 1805.0, 1811.0, 1000.0) for i in range(24)]
    eth_short = ActionPlanItem(
        symbol="ETHUSDT",
        scenario_group="ETHUSDT:sniper",
        scenario_name="ETH 11月阻力空",
        direction="short",
        trigger_type="zone_rejection",
        entry_zone_low=1812.0,
        entry_zone_high=1830.0,
        order_type="market",
        risk_pct_equity=5.0,
        requested_leverage=3.0,
        stop_loss_price=1850.0,
        tp1_price=1750.0,
        tp2_price=1650.0,
        invalidation_price=1850.0,
        created_at=t0,
    )
    # 2a) 当根刺入 1812-1830 并强拒绝收在 1801.0（偏离下沿 11 U = 0.61% <= max(18*0.85=15.3, 1.25*15=18.75)），vol=0.95x -> 放行！
    touched_now_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"ETHUSDT": Decimal("1801.0")},
        multi_tf_klines={"ETHUSDT": {"1h": eth_hist + [_bar(t0, 1818.0, 1820.0, 1800.0, 1801.0, 950.0)]}},
        klines={},
    )
    ok_tn, tag_tn = watcher._evaluate_zone_rejection_entry(eth_short, touched_now_snap, t0 + timedelta(hours=1))
    assert ok_tn is True and "阴线受阻反包" in tag_tn

    # 2a-weak) V8.9 缩量假反包拦截：同形态但 vol=0.75x (< 0.90x 底线) -> 拒绝！
    weak_vol_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"ETHUSDT": Decimal("1801.0")},
        multi_tf_klines={"ETHUSDT": {"1h": eth_hist + [_bar(t0, 1818.0, 1820.0, 1800.0, 1801.0, 750.0)]}},
        klines={},
    )
    assert watcher._evaluate_zone_rejection_entry(eth_short, weak_vol_snap, t0 + timedelta(hours=1))[0] is False

    # 2a-be) V8.9 TP1 保本成本缓冲 0.16%（覆盖真实 Taker 止损手续费 + 滑点）
    assert PlaybookWatcher.BREAKEVEN_FEE_BUFFER_RATIO == 0.0016
    be_acct = VirtualAccount(initial_capital=Decimal("10000"))
    be_acct.open_long("XAUUSDT", Decimal("1"), Decimal("3600"), t0, leverage=Decimal("3"))
    be_plan = ActionPlanItem(
        symbol="XAUUSDT",
        scenario_group="XAUUSDT:sniper",
        scenario_name="黄金 TP1 保本缓冲",
        direction="long",
        status="in_position",
        trigger_type="zone_rejection",
        entry_zone_low=3595.0,
        entry_zone_high=3605.0,
        entry_price=3600.0,
        entry_quantity=1.0,
        order_type="market",
        risk_pct_equity=5.0,
        requested_leverage=3.0,
        stop_loss_price=3570.0,
        current_stop_loss=3570.0,
        tp1_price=3630.0,
        tp2_price=3680.0,
        invalidation_price=3570.0,
        move_sl_to_breakeven_on_tp1=True,
        created_at=t0,
    )
    be_pb = TradingPlaybook(
        agent_id="a-v89",
        session_id="s-v89",
        version=1,
        as_of=t0,
        next_tactical_review_at=t0 + timedelta(hours=24),
        next_strategic_review_at=t0 + timedelta(days=7),
        strategic_view=StrategicHorizonView(bias="bullish"),
        tactical_view=TacticalHorizonView(regime="trend"),
        capital_plan=CapitalAllocationPlan(
            cash_reserve_pct=20.0,
            deployable_margin_usdt=8000.0,
            max_single_trade_risk_pct=5.0,
        ),
        action_plans=[be_plan],
    )
    be_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=1),
        prices={"XAUUSDT": Decimal("3631.0")},
        current_bars={"XAUUSDT": SimpleNamespace(high=Decimal("3632.0"), low=Decimal("3620.0"), close=Decimal("3631.0"))},
        multi_tf_klines={},
        klines={},
    )
    be_res = watcher.evaluate(
        playbook=be_pb,
        snapshot=be_snap,
        account=be_acct,
        capital_snapshot={"current_equity_usdt": 10000.0},
        now=t0 + timedelta(hours=1),
    )
    tp1_actions = [a for a in be_res.auto_actions if a.get("action") == "reduce_long"]
    assert len(tp1_actions) == 1
    be_entry_px = float(be_acct.get_position("XAUUSDT").entry_price)
    assert tp1_actions[0]["breakeven_sl_price"] == round(be_entry_px * 1.0016, 6)

    # 2b) 隔拍追单（prev碰区，当根未碰区，收在 1801.0 偏离下沿 11 U > max(18*0.45=8.1, 0.55*15=8.25)）-> 拦截！
    touched_prev_chase = SimpleNamespace(
        timestamp=t0 + timedelta(hours=2),
        prices={"ETHUSDT": Decimal("1801.0")},
        multi_tf_klines={
            "ETHUSDT": {
                "1h": eth_hist
                + [
                    _bar(t0, 1814.0, 1818.0, 1807.0, 1808.0, 1000.0),
                    _bar(t0 + timedelta(hours=1), 1808.0, 1808.2, 1800.0, 1801.0, 1200.0),
                ]
            }
        },
        klines={},
    )
    assert watcher._evaluate_zone_rejection_entry(eth_short, touched_prev_chase, t0 + timedelta(hours=2))[0] is False

    # 3) 黄金低波动 TP2 动态延展衰竭全平（total=9.5 U = 0.26% >= 0.90 * 9.0 U = 8.1 U）
    acct_g = VirtualAccount(initial_capital=Decimal("10000"))
    acct_g.open_long("XAUTUSDT", Decimal("2"), Decimal("3620"), t0, leverage=Decimal("3"))
    g_long_plan = ActionPlanItem(
        symbol="XAUTUSDT",
        scenario_group="XAUTUSDT:sniper",
        scenario_name="黄金多头追踪",
        direction="long",
        trigger_type="zone_rejection",
        entry_zone_low=3615.0,
        entry_zone_high=3625.0,
        order_type="market",
        risk_pct_equity=5.0,
        requested_leverage=3.0,
        stop_loss_price=3600.0,
        current_stop_loss=3646.0,
        breakeven_moved=True,
        tp1_price=3640.0,
        tp1_executed_at=t0 + timedelta(hours=2),
        tp2_price=3650.0,
        tp2_trailing_activated=True,
        invalidation_price=3600.0,
        status="tp1_hit",
        entry_price=3620.0,
        entry_quantity=2.0,
        entry_time=t0,
        created_at=t0 - timedelta(hours=1),
    )
    pb_g = TradingPlaybook(
        agent_id="ag-gold",
        session_id="bt:gold",
        version=1,
        as_of=t0,
        next_tactical_review_at=t0 + timedelta(hours=24),
        next_strategic_review_at=t0 + timedelta(days=7),
        capital_plan=CapitalAllocationPlan(cash_reserve_pct=20.0, deployable_margin_usdt=8000.0, max_single_trade_risk_pct=5.0),
        strategic_view=StrategicHorizonView(bias="bullish"),
        tactical_view=TacticalHorizonView(regime="trend"),
        action_plans=[g_long_plan],
    )
    g_exh_snap = SimpleNamespace(
        timestamp=t0 + timedelta(hours=4),
        prices={"XAUTUSDT": Decimal("3652.0")},
        current_bars={"XAUTUSDT": SimpleNamespace(timestamp=t0 + timedelta(hours=3), open=3651.0, high=3660.0, low=3650.5, close=3652.0)},
        multi_tf_klines={
            "XAUTUSDT": {
                "1h": gold_hist + [_bar(t0 + timedelta(hours=3), 3651.0, 3660.0, 3650.5, 3652.0, 1200.0)],
                "4h": [],
            }
        },
        klines={},
    )
    res_g_exh = watcher.evaluate(
        playbook=pb_g,
        snapshot=g_exh_snap,
        account=acct_g,
        capital_snapshot={"current_equity_usdt": 10064.0},
        now=t0 + timedelta(hours=4),
        trader_config={"sniperMode": True, "dynamicTp2Trailing": True},
    )
    assert any(a["kind"] == "tp2_dynamic_exit" for a in res_g_exh.auto_actions)
















