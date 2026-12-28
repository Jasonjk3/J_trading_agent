import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.v1.api.trading_agent_api import get_live_status
from app.v1.crud.trading_agent_crud import get_trading_agents
from app.v1.schemas.trading_agent_schema import StrategyConfigSchema
from app.v1.services.live_trading_scheduler import (
    LiveTradingScheduler,
    get_agent_execution_lock,
)
from app.v1.services.query_contracts import resolve_account_is_sandbox, trading_sandbox_mode
from app.v1.services.trading_agent_service import TradingAgentService
from backtest.virtual_account import VirtualAccount
from models.inner_models.base import Base
from models.inner_models.exchange_account_model import ExchangeAccountModel, ExchangeCode
from models.inner_models.trader_state_model import TraderStateModel
from models.inner_models.trading_agent_model import (
    AgentOperationModel,
    StrategyType,
    TradingAgentModel,
    TradingAgentStatus,
)
from trader.risk_kernel import HardRiskPolicy
from trader.schemas import TraderState, TraderTurn
from trader.state_store import SqlTraderStateStore, TraderStateConflictError


async def _make_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    tables = [
        TradingAgentModel.__table__,
        AgentOperationModel.__table__,
        ExchangeAccountModel.__table__,
        TraderStateModel.__table__,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync_conn: Base.metadata.create_all(sync_conn, tables=tables))
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def test_sync_running_agents_does_not_evict_agents():
    async def _run():
        engine, session_factory = await _make_db()
        try:
            async with session_factory() as session:
                session.add_all([
                    TradingAgentModel(
                        id="a1", user_id="u1", name="Running1",
                        strategy_type=StrategyType.MOMENTUM,
                        status=TradingAgentStatus.RUNNING,
                        strategy_config={"symbols": ["BTCUSDT"]},
                    ),
                    TradingAgentModel(
                        id="a2", user_id="u2", name="Running2",
                        strategy_type=StrategyType.MOMENTUM,
                        status=TradingAgentStatus.RUNNING,
                        strategy_config={"symbols": ["ETHUSDT"]},
                    ),
                    TradingAgentModel(
                        id="a3", user_id="u1", name="Stopped",
                        strategy_type=StrategyType.MOMENTUM,
                        status=TradingAgentStatus.STOPPED,
                        strategy_config={"symbols": ["SOLUSDT"]},
                    ),
                ])
                await session.commit()

                all_running = await get_trading_agents(
                    session=session, user_id=None, status=TradingAgentStatus.RUNNING
                )
                assert {a.id for a in all_running} == {"a1", "a2"}
                # 兼容旧的 user_id="" 调用也应返回全量
                all_running_empty = await get_trading_agents(
                    session=session, user_id="", status=TradingAgentStatus.RUNNING
                )
                assert {a.id for a in all_running_empty} == {"a1", "a2"}

            scheduler = LiveTradingScheduler(db_session_factory=session_factory, is_sandbox=True)
            added_ids = []
            removed_ids = []

            async def fake_add(agent_id, force_reload=False):
                added_ids.append(agent_id)
                scheduler._runners[agent_id] = SimpleNamespace(agent_id=agent_id)
                return True

            async def fake_remove(agent_id):
                removed_ids.append(agent_id)
                scheduler._runners.pop(agent_id, None)
                return True

            scheduler.add_agent = fake_add
            scheduler.remove_agent = fake_remove

            # 第 1 次同步：恢复两个运行中的 Agent
            await scheduler._sync_running_agents()
            assert set(added_ids) == {"a1", "a2"}
            assert removed_ids == []

            # 第 2 次同步（模拟 10 秒后）：严禁驱逐！
            await scheduler._sync_running_agents()
            assert removed_ids == []
            assert scheduler.active_agents == {"a1", "a2"}
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_trading_sandbox_mode_accepts_1_as_sandbox(monkeypatch):
    monkeypatch.setenv("TRADING_SANDBOX_MODE", "1")
    assert trading_sandbox_mode() is True
    monkeypatch.setenv("TRADING_SANDBOX_MODE", "0")
    assert trading_sandbox_mode() is False
    monkeypatch.setenv("TRADING_SANDBOX_MODE", "true")
    assert trading_sandbox_mode() is True
    monkeypatch.setenv("TRADING_SANDBOX_MODE", "false")
    assert trading_sandbox_mode() is False


def test_live_status_blocks_cross_user_idor_and_validates_exchange_ownership():
    async def _run():
        engine, session_factory = await _make_db()
        try:
            async with session_factory() as session:
                session.add(ExchangeAccountModel(
                    id="ex-user2", user_id="user-2", exchange=ExchangeCode.OKX,
                    api_key="k", api_secret="s", passphrase="p",
                    read_only=False, enabled=True,
                ))
                session.add(TradingAgentModel(
                    id="agent-user1", user_id="user-1", name="Mine",
                    strategy_type=StrategyType.MOMENTUM,
                    status=TradingAgentStatus.RUNNING,
                    strategy_config={"symbols": ["BTCUSDT"], "marginMode": "isolated"},
                ))
                await session.commit()

                service = TradingAgentService()
                # 1) user-1 试图绑定 user-2 的交易所账户必须被拒绝
                with pytest.raises(ValueError, match="不属于当前用户"):
                    await service.create(
                        session=session,
                        user_id="user-1",
                        name="StealAccount",
                        exchange_account_id="ex-user2",
                    )

                # 2) user-2 访问 user-1 的 /live-status 必须返回 NOT_FOUND（阻止 IDOR）
                import json
                resp_forbidden = await get_live_status(
                    agent_id="agent-user1",
                    session=session,
                    current_user=SimpleNamespace(id="user-2"),
                    service=service,
                )
                forbidden_body = json.loads(resp_forbidden.body.decode("utf-8"))
                assert forbidden_body.get("code") != 200

                # 3) user-1 自己访问正常返回环境与保证金模式
                resp_ok = await get_live_status(
                    agent_id="agent-user1",
                    session=session,
                    current_user=SimpleNamespace(id="user-1"),
                    service=service,
                )
                ok_body = json.loads(resp_ok.body.decode("utf-8"))
                assert ok_body.get("code") == 200
                assert ok_body["data"]["marginMode"] == "isolated"
                assert ok_body["data"]["environment"] in {"sandbox", "live"}
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_stop_with_close_positions_executes_without_scheduler_and_reports_errors(monkeypatch):
    async def _run():
        engine, session_factory = await _make_db()
        try:
            async with session_factory() as session:
                session.add(ExchangeAccountModel(
                    id="ex-1", user_id="user-1", exchange=ExchangeCode.OKX,
                    api_key="k", api_secret="s", passphrase="p",
                    read_only=False, enabled=True,
                ))
                session.add(TradingAgentModel(
                    id="agent-stop-1", user_id="user-1", name="StopClose",
                    exchange_account_id="ex-1",
                    strategy_type=StrategyType.MOMENTUM,
                    status=TradingAgentStatus.RUNNING,
                    strategy_config={"symbols": ["BTCUSDT"]},
                ))
                await session.commit()

                called = {"cancel": 0, "close": 0}

                class FakeExecutor:
                    async def cancel_all_pending_orders(self, symbol):
                        called["cancel"] += 1
                        return []

                    async def close_all_positions(self, symbol):
                        called["close"] += 1
                        return [], ["平仓 BTCUSDT(long) 失败: exchange timeout"]

                    async def save_runtime_state(self, s):
                        return None

                import app.v1.services.live_trading_executor as lte
                async def fake_create(*args, **kwargs):
                    return FakeExecutor()

                monkeypatch.setattr(lte, "create_live_executor", fake_create)

                service = TradingAgentService()
                ok, msg = await service.stop(
                    session=session,
                    agent_id="agent-stop-1",
                    user_id="user-1",
                    close_positions=True,
                )
                # 即使调度器未运行，仍必须执行撤单与平仓，且失败时不能伪报成功
                assert called["cancel"] == 1
                assert called["close"] == 1
                assert ok is False
                assert "平仓未完全成功" in msg
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_sql_trader_state_store_enforces_optimistic_locking():
    async def _run():
        engine, session_factory = await _make_db()
        try:
            store = SqlTraderStateStore(session_factory, agent_id="agent-opt")
            s0 = TraderState(session_id="live:agent-opt", revision=1)
            await store.save(s0, expected_revision=0)

            s2 = s0.model_copy(update={"revision": 2})
            await store.save(s2, expected_revision=1)

            # 模拟另一个并发协程基于旧 revision=1 尝试写入 revision=2 -> 必须抛出冲突异常
            stale = s0.model_copy(update={"revision": 2})
            with pytest.raises(TraderStateConflictError):
                await store.save(stale, expected_revision=1)
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_hard_risk_policy_schema_rejects_invalid_bounds():
    with pytest.raises(ValueError, match="minOrderNotionalUSDT"):
        StrategyConfigSchema(
            symbols=["BTCUSDT"],
            hardRiskPolicy={
                "minOrderNotionalUSDT": 500,
                "maxOrderNotionalUSDT": 100,
            },
        )
    valid = StrategyConfigSchema(
        symbols=["BTCUSDT"],
        marginMode="isolated",
        hardRiskPolicy={"maxRiskPerTradePct": 0.5, "maxPortfolioRiskPct": 1.5, "killSwitch": True},
    )
    assert valid.marginMode == "isolated"
    assert valid.hardRiskPolicy.killSwitch is True


def test_agent_execution_lock_is_shared_per_agent_id():
    l1 = get_agent_execution_lock("agent-A")
    l2 = get_agent_execution_lock("agent-A")
    l3 = get_agent_execution_lock("agent-B")
    assert l1 is l2
    assert l1 is not l3


def test_resolve_account_is_sandbox_prioritizes_account_over_global_env(monkeypatch):
    monkeypatch.setenv("TRADING_SANDBOX_MODE", "false")
    assert resolve_account_is_sandbox(SimpleNamespace(is_sandbox=True)) is True
    assert resolve_account_is_sandbox(SimpleNamespace(is_sandbox=False)) is False
    assert resolve_account_is_sandbox(SimpleNamespace()) is False

    monkeypatch.setenv("TRADING_SANDBOX_MODE", "true")
    assert resolve_account_is_sandbox(SimpleNamespace(is_sandbox=False)) is False
    assert resolve_account_is_sandbox(SimpleNamespace(is_sandbox=True)) is True
    assert resolve_account_is_sandbox(None) is True
    assert resolve_account_is_sandbox(None, fallback=False) is False


def test_simultaneous_live_and_sandbox_agents_in_same_process(monkeypatch):
    async def _run():
        import json
        from app.v1.services.live_trading_executor import create_live_executor

        monkeypatch.setenv("TRADING_SANDBOX_MODE", "false")
        engine, session_factory = await _make_db()
        try:
            async with session_factory() as session:
                live_acc = ExchangeAccountModel(
                    id="ex-live", user_id="user-1", exchange=ExchangeCode.OKX,
                    api_key="k-live", api_secret="s-live", passphrase="p-live",
                    read_only=False, is_sandbox=False, enabled=True,
                )
                sandbox_acc = ExchangeAccountModel(
                    id="ex-sandbox", user_id="user-1", exchange=ExchangeCode.OKX,
                    api_key="k-sb", api_secret="s-sb", passphrase="p-sb",
                    read_only=False, is_sandbox=True, enabled=True,
                )
                agent_live = TradingAgentModel(
                    id="agent-live", user_id="user-1", name="Live CIO",
                    exchange_account_id="ex-live",
                    strategy_type=StrategyType.MOMENTUM,
                    status=TradingAgentStatus.RUNNING,
                    strategy_config={"symbols": ["BTCUSDT"]},
                )
                agent_sandbox = TradingAgentModel(
                    id="agent-sandbox", user_id="user-1", name="Sandbox CIO",
                    exchange_account_id="ex-sandbox",
                    strategy_type=StrategyType.MOMENTUM,
                    status=TradingAgentStatus.RUNNING,
                    strategy_config={"symbols": ["ETHUSDT"]},
                )
                session.add_all([live_acc, sandbox_acc, agent_live, agent_sandbox])
                await session.commit()

                # 即使外部传了相反的 fallback，也必须严格遵循各自绑定账号的 is_sandbox
                exec_live = await create_live_executor(session, agent_live, is_sandbox=True)
                exec_sandbox = await create_live_executor(session, agent_sandbox, is_sandbox=False)
                assert exec_live is not None and exec_live.is_sandbox is False
                assert exec_sandbox is not None and exec_sandbox.is_sandbox is True

                # 同一进程下 /live-status 分别准确返回 live 与 sandbox
                service = TradingAgentService()
                resp_live = await get_live_status(
                    agent_id="agent-live",
                    session=session,
                    current_user=SimpleNamespace(id="user-1"),
                    service=service,
                )
                resp_sandbox = await get_live_status(
                    agent_id="agent-sandbox",
                    session=session,
                    current_user=SimpleNamespace(id="user-1"),
                    service=service,
                )
                body_live = json.loads(resp_live.body.decode("utf-8"))
                body_sandbox = json.loads(resp_sandbox.body.decode("utf-8"))
                assert body_live["data"]["environment"] == "live"
                assert body_sandbox["data"]["environment"] == "sandbox"
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_exchange_account_verify_uses_account_is_sandbox(monkeypatch):
    async def _run():
        from app.v1.services.exchange_account_service import ExchangeAccountService
        import lib.okx.okx_api as okx_api_mod

        monkeypatch.setenv("TRADING_SANDBOX_MODE", "false")
        seen_sandbox_flags = []

        class FakeApiService:
            def __init__(self, API_KEY, SECRET_KEY, PASSPHRASE, IS_SANDBOX=True):
                seen_sandbox_flags.append((API_KEY, IS_SANDBOX))

            async def get_account_balance(self):
                return {"code": "0", "data": []}

        monkeypatch.setattr(okx_api_mod, "ApiService", FakeApiService)

        engine, session_factory = await _make_db()
        try:
            async with session_factory() as session:
                session.add_all([
                    ExchangeAccountModel(
                        id="acc-sb", user_id="u1", exchange=ExchangeCode.OKX,
                        api_key="key-sb", api_secret="sec", passphrase="pass",
                        is_sandbox=True, enabled=True,
                    ),
                    ExchangeAccountModel(
                        id="acc-live", user_id="u1", exchange=ExchangeCode.OKX,
                        api_key="key-live", api_secret="sec", passphrase="pass",
                        is_sandbox=False, enabled=True,
                    ),
                ])
                await session.commit()

                svc = ExchangeAccountService()
                ok_sb, _ = await svc.verify(session, "acc-sb", "u1")
                ok_live, _ = await svc.verify(session, "acc-live", "u1")
                assert ok_sb is True
                assert ok_live is True
                assert seen_sandbox_flags == [("key-sb", True), ("key-live", False)]
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_ensure_exchange_account_sandbox_schema_adds_missing_column():
    async def _run():
        from sqlalchemy import text
        from core.infrastructure.database.schema_compatibility import (
            ensure_exchange_account_sandbox_schema,
        )

        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        try:
            async with engine.begin() as conn:
                await conn.execute(text(
                    "CREATE TABLE exchange_accounts ("
                    "id VARCHAR(36) PRIMARY KEY, "
                    "read_only BOOLEAN NOT NULL DEFAULT 0"
                    ")"
                ))
            await ensure_exchange_account_sandbox_schema(engine)
            # 重复执行必须幂等不报错
            await ensure_exchange_account_sandbox_schema(engine)

            async with engine.begin() as conn:
                cols = (await conn.execute(text("PRAGMA table_info(exchange_accounts)"))).fetchall()
                col_names = {row[1] for row in cols}
                assert "is_sandbox" in col_names
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_okx_market_service_works_without_api_keys_for_public_endpoints(monkeypatch):
    async def _run():
        import httpx
        from lib.okx.okx_market_service import OkxMarketService

        for key in ("OKX_API_KEY", "OKX_SECRET_KEY", "OKX_PASSPHRASE", "OKX_IS_SANDBOX"):
            monkeypatch.delenv(key, raising=False)

        svc = OkxMarketService()
        assert svc.api_key == ""
        assert svc.is_sandbox is False

        captured_headers = {}

        class FakeResponse:
            status_code = 200

            def json(self):
                return {"code": "0", "data": [{"instId": "BTC-USDT", "last": "90000"}]}

        class FakeAsyncClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def get(self, url, headers=None):
                captured_headers.update(headers or {})
                return FakeResponse()

        monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)

        ticker = await svc.get_ticker("BTC-USDT")
        assert ticker["last"] == "90000"
        assert "OK-ACCESS-KEY" not in captured_headers
        assert "OK-ACCESS-SIGN" not in captured_headers
        assert "x-simulated-trading" not in captured_headers

        # 私有接口在无密钥时必须明确报错
        with pytest.raises(Exception, match="需要提供 API_KEY"):
            await svc.api.get_account_balance()

    asyncio.run(_run())


def test_is_db_disconnect_error_detects_winerror_121_and_mysql_2013():
    from sqlalchemy.exc import OperationalError
    from core.infrastructure.database.async_database import is_db_disconnect_error

    orig_2013 = Exception(
        2013,
        "Lost connection to MySQL server during query ([WinError 121] 信号灯超时时间已到)",
    )
    sa_err = OperationalError("SELECT 1", {}, orig_2013)
    assert is_db_disconnect_error(sa_err) is True

    orig_2006 = Exception(2006, "MySQL server has gone away")
    assert is_db_disconnect_error(orig_2006) is True
    assert is_db_disconnect_error(ConnectionResetError("WinError 10054")) is True
    assert is_db_disconnect_error(ValueError("invalid strategy config")) is False


def test_dispose_engine_safely_supports_sessionmaker_and_bound_method():
    async def _run():
        from sqlalchemy.orm import sessionmaker
        from core.infrastructure.database.async_database import dispose_engine_safely

        class FakeEngine:
            def __init__(self):
                self.dispose_calls = 0

            async def dispose(self):
                self.dispose_calls += 1

        engine_a = FakeEngine()
        factory_a = sessionmaker(bind=engine_a)
        assert await dispose_engine_safely(factory_a, min_interval_sec=60.0) is True
        assert engine_a.dispose_calls == 1
        # 冷却期内重复调用应被限流，避免并发风暴
        assert await dispose_engine_safely(factory_a, min_interval_sec=60.0) is False
        assert engine_a.dispose_calls == 1

        # 支持传入 AsyncDatabase.get_session 绑定方法
        class FakeDb:
            def __init__(self):
                self.engine = FakeEngine()

            def get_session(self):
                return None

        fake_db = FakeDb()
        assert await dispose_engine_safely(fake_db.get_session, min_interval_sec=60.0) is True
        assert fake_db.engine.dispose_calls == 1

    asyncio.run(_run())


def test_is_db_lock_timeout_error_and_save_runtime_state_skips_noop_update():
    async def _run():
        from decimal import Decimal
        from sqlalchemy import select
        from sqlalchemy.exc import OperationalError
        from core.infrastructure.database.async_database import is_db_lock_timeout_error
        from app.v1.services.live_trading_executor import LiveTradingExecutor
        from models.inner_models.trader_state_model import TraderLiveRuntimeModel

        orig_1205 = Exception(1205, "Lock wait timeout exceeded; try restarting transaction")
        assert is_db_lock_timeout_error(OperationalError("UPDATE ...", {}, orig_1205)) is True
        orig_1213 = Exception(1213, "Deadlock found when trying to get lock")
        assert is_db_lock_timeout_error(orig_1213) is True
        assert is_db_lock_timeout_error(ValueError("other error")) is False

        engine, session_factory = await _make_db()
        try:
            async with engine.begin() as conn:
                await conn.run_sync(TraderLiveRuntimeModel.__table__.create, checkfirst=True)
            agent = TradingAgentModel(
                id="agent-lock-check",
                user_id="user-1",
                name="LockTest",
                exchange_account_id="ex-1",
                strategy_type=StrategyType.MOMENTUM,
                status=TradingAgentStatus.RUNNING,
                strategy_config={"symbols": ["ETHUSDT"]},
            )
            executor = LiveTradingExecutor(
                agent=agent,
                exchange_account=SimpleNamespace(id="ex-1", exchange="okx", is_sandbox=True, read_only=False),
                adapter=SimpleNamespace(),
                is_sandbox=True,
            )
            executor._peak_equity = Decimal("5000")
            executor._initial_equity = Decimal("5000")
            executor._last_equity = Decimal("5000")

            async with session_factory() as session:
                await executor.save_runtime_state(session)
                await session.commit()

            async with session_factory() as session:
                row_before = (
                    await session.execute(
                        select(TraderLiveRuntimeModel).where(
                            TraderLiveRuntimeModel.agent_id == "agent-lock-check"
                        )
                    )
                ).scalar_one()
                first_updated_at = row_before.updated_at

            # 没有任何字段变更时，save_runtime_state 必须跳过 UPDATE（不刷新 updated_at，不持行锁）
            await asyncio.sleep(0.02)
            async with session_factory() as session:
                await executor.save_runtime_state(session)
                await session.commit()

            async with session_factory() as session:
                row_after = (
                    await session.execute(
                        select(TraderLiveRuntimeModel).where(
                            TraderLiveRuntimeModel.agent_id == "agent-lock-check"
                        )
                    )
                ).scalar_one()
                assert row_after.updated_at == first_updated_at

            # 字段变更后才真正触发 UPDATE
            executor._peak_equity = Decimal("5100")
            await asyncio.sleep(0.02)
            async with session_factory() as session:
                await executor.save_runtime_state(session)
                await session.commit()

            async with session_factory() as session:
                row_changed = (
                    await session.execute(
                        select(TraderLiveRuntimeModel).where(
                            TraderLiveRuntimeModel.agent_id == "agent-lock-check"
                        )
                    )
                ).scalar_one()
                assert Decimal(str(row_changed.peak_equity)) == Decimal("5100")
                assert row_changed.updated_at != first_updated_at
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_uncapped_risk_and_max_order_policy_allows_margin_and_leverage_sizing():
    """验证取消单笔最大风险比例、组合最大风险与单笔最大下单金额后，仅受总保证金占用与最大杠杆约束。"""
    from decimal import Decimal
    from trader.risk_kernel import HardRiskPolicy, RiskKernel

    cfg = {
        "symbols": ["ETHUSDT"],
        "minOrderAmount": 10,
        "maxPositionRatio": 60,
        "maxLeverage": 10,
        "tradingStyle": "balanced",
        "hardRiskPolicy": {
            "maxDrawdownPct": 15,
            "requireProtectiveStop": True,
            "killSwitch": False,
        },
    }
    schema_obj = StrategyConfigSchema.model_validate(cfg)
    assert schema_obj.maxOrderAmount is None

    policy = HardRiskPolicy.from_strategy_config(cfg)
    assert policy.max_risk_per_trade_pct is None
    assert policy.max_portfolio_risk_pct is None
    assert policy.max_order_notional is None
    assert policy.max_order_margin is None
    assert policy.max_leverage == Decimal("10")

    # 权益 5000，总保证金上限 60% = 3000，杠杆 5x -> 最多可开 15000 USDT 名义价值（不再被 0.5% 风险或 1000 保证金截断）
    account = SimpleNamespace(
        equity=Decimal("5000"),
        balance=Decimal("5000"),
        peak_equity=Decimal("5000"),
        leverage=Decimal("5"),
        get_all_positions=lambda: [],
        get_position=lambda *a, **kw: None,
    )
    kernel = RiskKernel(policy)
    res = kernel.evaluate(
        {
            "action": "open_long",
            "symbol": "ETHUSDT",
            "quantity": 5.0,
            "order_type": "market",
            "requested_leverage": 5.0,
            "stop_loss_price": 1400.0,
        },
        account,
        {"ETHUSDT": Decimal("1500")},
    )
    assert res.approved is True
    assert res.approved_decision is not None
    # 5 ETH * 1500 = 7500 USDT，保证金 1500 USDT (30% <= 60%)，全额通过无缩量
    assert Decimal(str(res.approved_decision["quantity"])) == Decimal("5")
    assert res.approved_decision["leverage"] == 5.0


def test_market_service_swap_and_sandbox_isolation_for_kline_and_indicators(monkeypatch):
    """验证 MarketService 支持 SWAP 永续合约映射、实盘/模拟盘环境隔离及跳过实盘缓存。"""
    from app.v1.services.market_service import MarketService

    async def _run():
        svc = MarketService()
        assert svc._resolve_okx_inst_id("ETHUSDT", inst_type=None) == "ETH-USDT"
        assert svc._resolve_okx_inst_id("ETHUSDT", inst_type="SPOT") == "ETH-USDT"
        assert svc._resolve_okx_inst_id("ETHUSDT", inst_type="SWAP") == "ETH-USDT-SWAP"
        assert svc._resolve_okx_inst_id("ETH-USDT-SWAP", inst_type="SWAP") == "ETH-USDT-SWAP"

        calls = []
        cache_called = {"count": 0}

        class FakeOkxMarket:
            def __init__(self, *, is_sandbox: bool):
                self.is_sandbox = is_sandbox

            async def get_candlesticks(self, inst_id: str, bar: str, limit: int):
                calls.append(("candles", self.is_sandbox, inst_id, bar, limit))
                px = "1513.69" if self.is_sandbox else "1489.94"
                return [["1797235200000", "1485.0", px, "1482.5", "1486.0", "100"]]

            async def get_ticker(self, inst_id: str):
                calls.append(("ticker", self.is_sandbox, inst_id))
                px = "1505.06" if self.is_sandbox else "1486.00"
                return {
                    "last": px,
                    "open24h": "1470.00",
                    "high24h": "1513.69" if self.is_sandbox else "1489.94",
                    "low24h": "1450.00",
                    "volCcy24h": "99999",
                    "ts": "1797235302000",
                }

        fake_by_env = {True: FakeOkxMarket(is_sandbox=True), False: FakeOkxMarket(is_sandbox=False)}
        monkeypatch.setattr(svc, "_get_market_service", lambda is_sandbox=None: fake_by_env[bool(is_sandbox)])

        async def _fake_cache(*args, **kwargs):
            cache_called["count"] += 1
            return []

        monkeypatch.setattr(svc, "_get_kline_from_cache", _fake_cache)

        dummy_session = object()
        sb_bars = await svc.get_kline(
            "ETHUSDT", "15m", limit=10, session=dummy_session, inst_type="SWAP", is_sandbox=True
        )
        live_bars = await svc.get_kline(
            "ETHUSDT", "15m", limit=10, session=dummy_session, inst_type="SWAP", is_sandbox=False
        )
        assert cache_called["count"] == 0, "SWAP 与模拟盘行情必须跳过实盘历史缓存"
        assert sb_bars[0]["high"] == "1513.69"
        assert live_bars[0]["high"] == "1489.94"
        assert ("candles", True, "ETH-USDT-SWAP", "15m", 10) in calls
        assert ("candles", False, "ETH-USDT-SWAP", "15m", 10) in calls

        sb_ind = await svc.get_indicators(
            "ETHUSDT", "15m", session=dummy_session, inst_type="SWAP", is_sandbox=True
        )
        live_ind = await svc.get_indicators(
            "ETHUSDT", "15m", session=dummy_session, inst_type="SWAP", is_sandbox=False
        )
        assert sb_ind["instId"] == "ETH-USDT-SWAP"
        assert sb_ind["instType"] == "SWAP"
        assert sb_ind["environment"] == "sandbox"
        assert sb_ind["high24h"] == "1513.69"
        assert live_ind["environment"] == "live"
        assert live_ind["high24h"] == "1489.94"

    asyncio.run(_run())
