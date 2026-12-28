"""实盘交易轨迹与复盘模块回归测试。"""
import asyncio
from datetime import datetime
from decimal import Decimal
from unittest.mock import AsyncMock

from fastapi import FastAPI
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from app.v1 import v1_router
from app.v1.api.trade_trajectory_api import router as trajectory_router
from app.v1.schemas.trade_trajectory_schema import (
    GeneratePeriodicAiReportRequest,
    GenerateTradeAiReviewRequest,
    SyncTradeTrajectoryRequest,
    UpsertPeriodicReviewRequest,
    UpsertTradeReviewRequest,
)
from app.v1.services.trade_review_ai_service import (
    TradeReviewAiService,
    build_periodic_report_prompt,
    build_trade_review_prompt,
)
from app.v1.services.trade_trajectory_analytics import (
    build_attribution_report,
    build_trade_episodes,
    choose_replay_interval,
    resolve_period_window,
)
from app.v1.services.trade_trajectory_service import (
    EMOTION_PRESETS,
    TradeTrajectoryService,
    infer_trade_action,
    normalize_okx_fill,
)
from core.infrastructure.database.schema_compatibility import (
    ensure_trade_trajectory_schema,
)
from models.inner_models.base import Base
from models.inner_models.backtest_model import HistoricalKlineModel
from models.inner_models.exchange_account_model import (
    BindStatus,
    ExchangeAccountModel,
    ExchangeCode,
)
from models.inner_models.trader_state_model import (
    TraderExecutionEventModel,
    TraderOrderProposalModel,
    TraderTurnModel,
)
from models.inner_models.trading_agent_model import (
    AgentOperationModel,
    OperationResult,
    OperationType,
    StrategyType,
    TradingAgentModel,
    TradingAgentStatus,
)


class _SyncToAsyncConnection:
    """将同步 SQLAlchemy Connection 适配为 AsyncEngine.begin() 接口用于测试。"""

    def __init__(self, sync_conn):
        self._conn = sync_conn

    async def run_sync(self, fn):
        return fn(self._conn)


class _SyncToAsyncBegin:
    def __init__(self, sync_engine):
        self._ctx = sync_engine.begin()

    async def __aenter__(self):
        return _SyncToAsyncConnection(self._ctx.__enter__())

    async def __aexit__(self, exc_type, exc, tb):
        return self._ctx.__exit__(exc_type, exc, tb)


class _SyncToAsyncEngine:
    def __init__(self, sync_engine):
        self._engine = sync_engine

    def begin(self):
        return _SyncToAsyncBegin(self._engine)


class _SyncToAsyncSession:
    """将真实同步 SQLite Session 适配为 AsyncSession，用于快速可靠的真实 SQL 测试。"""

    def __init__(self, sync_session):
        self._s = sync_session

    def add(self, instance):
        return self._s.add(instance)

    def add_all(self, instances):
        return self._s.add_all(instances)

    async def execute(self, statement, *args, **kwargs):
        return self._s.execute(statement, *args, **kwargs)

    async def commit(self):
        self._s.commit()

    async def refresh(self, instance):
        self._s.refresh(instance)

    async def delete(self, instance):
        self._s.delete(instance)


def test_trade_trajectory_routes_registered():
    paths = {route.path for route in trajectory_router.routes}
    assert "/trade-trajectory/accounts" in paths
    assert "/trade-trajectory/sync" in paths
    assert "/trade-trajectory/timeline" in paths
    assert "/trade-trajectory/review-presets" in paths
    assert "/trade-trajectory/trades/{trade_id}" in paths
    assert "/trade-trajectory/trades/{trade_id}/review" in paths

    app = FastAPI()
    app.include_router(v1_router)
    openapi_paths = set(app.openapi()["paths"].keys())
    assert "/v1/trade-trajectory/accounts" in openapi_paths
    assert "/v1/trade-trajectory/sync" in openapi_paths
    assert "/v1/trade-trajectory/timeline" in openapi_paths
    assert "/v1/trade-trajectory/review-presets" in openapi_paths
    assert "/v1/trade-trajectory/trades/{trade_id}" in openapi_paths
    assert "/v1/trade-trajectory/trades/{trade_id}/review" in openapi_paths
    assert "/v1/trade-trajectory/episodes" in openapi_paths
    assert "/v1/trade-trajectory/kline-replay" in openapi_paths
    assert "/v1/trade-trajectory/periodic-reviews/workspace" in openapi_paths
    assert "/v1/trade-trajectory/periodic-reviews" in openapi_paths
    assert "/v1/trade-trajectory/periodic-reviews/{review_id}" in openapi_paths
    assert "/v1/trade-trajectory/trades/{trade_id}/ai-review" in openapi_paths
    assert "/v1/trade-trajectory/periodic-reviews/ai-report" in openapi_paths
    assert "/v1/trade-trajectory/attribution" in openapi_paths


def test_schemas_validation():
    req = SyncTradeTrajectoryRequest(instTypes=["swap", "SPOT", "swap"])
    assert req.instTypes == ["SWAP", "SPOT"]

    with pytest.raises(ValidationError):
        SyncTradeTrajectoryRequest(instTypes=["INVALID"])

    review = UpsertTradeReviewRequest(
        rating=5,
        emotion="CALM",
        positiveTags=[" 顺势交易 ", "顺势交易", ""],
        negativeTags=["追涨杀跌"],
    )
    assert review.emotion == "calm"
    assert review.positiveTags == ["顺势交易"]

    with pytest.raises(ValidationError):
        UpsertTradeReviewRequest(rating=6)

    with pytest.raises(ValidationError):
        UpsertTradeReviewRequest(emotion="unknown_mood")


def test_infer_action_and_normalize_okx_fill():
    assert infer_trade_action("buy", "long", "SWAP") == "open_long"
    assert infer_trade_action("sell", "long", "SWAP") == "close_long"
    assert infer_trade_action("sell", "short", "SWAP") == "open_short"
    assert infer_trade_action("buy", "short", "SWAP") == "close_short"
    assert infer_trade_action("buy", None, "SPOT") == "buy"
    assert infer_trade_action("sell", "net", "SWAP", Decimal("12.5")) == "close_long"

    account = ExchangeAccountModel(
        id="acc-1",
        user_id="user-1",
        exchange=ExchangeCode.OKX,
        remark="OKX 主账户",
        api_key="enc_key",
        api_secret="enc_sec",
        passphrase="enc_pass",
        bind_status=BindStatus.SUCCESS,
        enabled=True,
    )
    fill = {
        "instId": "BTC-USDT-SWAP",
        "instType": "SWAP",
        "tradeId": "okx-trade-1001",
        "ordId": "okx-ord-9001",
        "side": "sell",
        "posSide": "long",
        "execType": "T",
        "fillPx": "95000.5",
        "fillSz": "2",
        "fee": "-1.25",
        "feeCcy": "USDT",
        "fillPnl": "320.5",
        "ts": "1764297600000",
    }
    normalized = normalize_okx_fill(account, fill)
    assert normalized is not None
    assert normalized["action"] == "close_long"
    assert normalized["amount"] == Decimal("190001.00000000")
    assert normalized["realized_pnl"] == Decimal("320.5")
    assert normalized["fee"] == Decimal("-1.25")
    assert normalized["external_trade_id"] == "okx-trade-1001"


def test_end_to_end_sync_timeline_and_review_flow():
    sync_engine = create_engine("sqlite:///:memory:")
    base_tables = [
        ExchangeAccountModel.__table__,
        TradingAgentModel.__table__,
        AgentOperationModel.__table__,
        TraderTurnModel.__table__,
        TraderOrderProposalModel.__table__,
        TraderExecutionEventModel.__table__,
    ]
    Base.metadata.create_all(sync_engine, tables=base_tables)

    async def _run():
        # 验证 schema_compatibility 幂等建表
        async_engine = _SyncToAsyncEngine(sync_engine)
        assert await ensure_trade_trajectory_schema(async_engine) is True
        assert await ensure_trade_trajectory_schema(async_engine) is True
        table_names = set(inspect(sync_engine).get_table_names())
        assert "account_trade_records" in table_names
        assert "trade_reviews" in table_names
        assert "periodic_reviews" in table_names

        SessionLocal = sessionmaker(bind=sync_engine, expire_on_commit=False)
        with SessionLocal() as raw_session:
            session = _SyncToAsyncSession(raw_session)

            # 创建实盘账户、绑定 Agent、操作记录与交易员决策回合
            acc = ExchangeAccountModel(
                id="acc-live-1",
                user_id="user-1",
                exchange=ExchangeCode.OKX,
                remark="OKX 实盘主号",
                api_key="1234567890",
                api_secret="secret",
                passphrase="pass",
                bind_status=BindStatus.SUCCESS,
                enabled=True,
            )
            agent = TradingAgentModel(
                id="agent-1",
                user_id="user-1",
                name="趋势追踪员",
                strategy_type=StrategyType.MOMENTUM,
                exchange_account_id="acc-live-1",
                status=TradingAgentStatus.RUNNING,
            )
            op = AgentOperationModel(
                id="op-1",
                agent_id="agent-1",
                type=OperationType.CLOSE_LONG,
                symbol="BTC-USDT-SWAP",
                side="sell",
                quantity="1",
                price="96000",
                reason="日线突破前高后量能衰减，按计划止盈离场",
                result=OperationResult.SUCCESS,
                chain_of_thought=["观察15m顶背离", "跌破短期趋势线", "执行止盈平多"],
                order_id="ord-agent-1",
            )
            turn = TraderTurnModel(
                decision_id="dec-1",
                session_id="sess-1",
                as_of=datetime(2026, 11, 27, 10, 0, 0),
                status="completed",
                turn_json={"market_thesis": "高位震荡转弱，锁定利润", "summary": "止盈平多"},
            )
            proposal = TraderOrderProposalModel(
                proposal_id="prop-1",
                decision_id="dec-1",
                session_id="sess-1",
                status="approved",
                commit_status="submitted",
                proposal_json={},
                as_of=datetime(2026, 11, 27, 10, 0, 0),
            )
            exec_event = TraderExecutionEventModel(
                id="exec-1",
                proposal_id="prop-1",
                exchange_order_id="ord-agent-1",
                event_type="filled",
                payload_json={},
                occurred_at=datetime(2026, 11, 27, 10, 1, 0),
            )
            session.add_all([acc, agent, op, turn, proposal, exec_event])
            await session.commit()

            service = TradeTrajectoryService()
            mock_fills = [
                {
                    "instId": "BTC-USDT-SWAP",
                    "instType": "SWAP",
                    "tradeId": "t-1",
                    "ordId": "ord-agent-1",
                    "side": "sell",
                    "posSide": "long",
                    "execType": "T",
                    "fillPx": "96000",
                    "fillSz": "1",
                    "fee": "-2.5",
                    "feeCcy": "USDT",
                    "fillPnl": "450.25",
                    "ts": "1764208860000",
                },
                {
                    "instId": "ETH-USDT-SWAP",
                    "instType": "SWAP",
                    "tradeId": "t-2",
                    "ordId": "ord-manual-2",
                    "side": "buy",
                    "posSide": "short",
                    "execType": "M",
                    "fillPx": "3450",
                    "fillSz": "5",
                    "fee": "-1.5",
                    "feeCcy": "USDT",
                    "fillPnl": "-120.0",
                    "ts": "1764212460000",
                },
            ]
            service._fetch_fills_from_exchange = AsyncMock(return_value=(mock_fills, []))

            # 首次同步
            sync_res = await service.sync_exchange_trades(session=session, user_id="user-1")
            assert sync_res["insertedCount"] == 2
            assert sync_res["updatedCount"] == 0

            # 二次同步应幂等更新而非重复插入
            sync_res2 = await service.sync_exchange_trades(session=session, user_id="user-1")
            assert sync_res2["insertedCount"] == 0
            assert sync_res2["updatedCount"] == 2

            # 查询时间轴 & KPI
            timeline = await service.get_timeline(session=session, user_id="user-1")
            assert timeline["total"] == 2
            assert timeline["summary"]["winCount"] == 1
            assert timeline["summary"]["lossCount"] == 1
            assert timeline["summary"]["winRate"] == 50.0
            assert timeline["summary"]["totalRealizedPnl"] == "330.25"
            assert timeline["summary"]["totalFee"] == "4"
            assert timeline["summary"]["reviewedCount"] == 0

            # 验证 Agent 关联自动生效
            btc_item = next(i for i in timeline["list"] if i["symbol"] == "BTC-USDT-SWAP")
            assert btc_item["source"] == "agent"
            assert btc_item["agentContext"] is not None
            assert btc_item["agentContext"]["agentName"] == "趋势追踪员"
            assert btc_item["agentContext"]["marketThesis"] == "高位震荡转弱，锁定利润"

            eth_item = next(i for i in timeline["list"] if i["symbol"] == "ETH-USDT-SWAP")
            assert eth_item["source"] == "manual"
            assert eth_item["agentContext"] is None

            # 编写复盘（含自定义标签）
            saved_review = await service.upsert_review(
                session=session,
                user_id="user-1",
                trade_id=eth_item["id"],
                rating=2,
                emotion="fomo",
                positive_tags=["及时纠错"],
                negative_tags=["扛单抱侥幸", "自定义教训"],
                entry_reason="逆势猜顶做空",
                content_md="### 反思\n没有等趋势破坏就提前摸顶。",
                improvement_action="必须等待 15m 结构破坏确认后再进场",
            )
            assert saved_review["rating"] == 2
            assert saved_review["emotion"] == "fomo"

            # 按复盘状态和自定义标签筛选
            reviewed_tl = await service.get_timeline(
                session=session,
                user_id="user-1",
                review_status="reviewed",
                tag="自定义教训",
            )
            assert reviewed_tl["total"] == 1
            assert reviewed_tl["list"][0]["id"] == eth_item["id"]
            assert reviewed_tl["summary"]["reviewCompletionRate"] == 100.0

            # 预设应包含历史自定义标签
            presets = await service.get_review_presets(session=session, user_id="user-1")
            assert "自定义教训" in presets["customNegativeTags"]

            # 账户概览统计应反映轨迹数与复盘数
            accounts_opt = await service.get_account_options(session=session, user_id="user-1")
            assert len(accounts_opt) == 1
            assert accounts_opt[0]["tradeCount"] == 2
            assert accounts_opt[0]["reviewedCount"] == 1
            assert accounts_opt[0]["linkedAgents"][0]["name"] == "趋势追踪员"

            # 单笔详情包含完整思维链与 rawPayload
            detail = await service.get_trade_detail(session=session, user_id="user-1", trade_id=btc_item["id"])
            assert detail is not None
            assert len(detail["agentContext"]["chainOfThought"]) == 3
            assert detail["rawPayload"]["tradeId"] == "t-1"

            # 其他用户不能访问或复盘
            assert await service.get_trade_detail(session=session, user_id="user-other", trade_id=eth_item["id"]) is None
            with pytest.raises(ValueError):
                await service.upsert_review(
                    session=session,
                    user_id="user-other",
                    trade_id=eth_item["id"],
                    rating=5,
                    emotion=None,
                    positive_tags=[],
                    negative_tags=[],
                    entry_reason=None,
                    content_md=None,
                    improvement_action=None,
                )

            # 删除复盘
            assert await service.delete_review(session=session, user_id="user-1", trade_id=eth_item["id"]) is True
            after_del = await service.get_timeline(session=session, user_id="user-1", review_status="reviewed")
            assert after_del["total"] == 0

    try:
        asyncio.run(_run())
    finally:
        sync_engine.dispose()


def test_phase2_analytics_episodes_and_period_windows():
    # 周期窗口解析
    dk, dlabel, dstart, dend = resolve_period_window("daily", "2026-11-28")
    assert dk == "2026-11-28"
    assert dstart == datetime(2026, 11, 28, 0, 0, 0)
    assert dend == datetime(2026, 11, 28, 23, 59, 59)
    assert "2026" in dlabel

    wk, _, wstart, wend = resolve_period_window("weekly", "2026-W48")
    assert wk == "2026-W48"
    assert wstart.weekday() == 0
    assert wend.weekday() == 6

    mk, _, mstart, mend = resolve_period_window("monthly", "2026-11")
    assert mk == "2026-11"
    assert mstart == datetime(2026, 11, 1, 0, 0, 0)
    assert mend == datetime(2026, 11, 30, 23, 59, 59)

    with pytest.raises(ValueError):
        resolve_period_window("weekly", "2026-99")

    # 周期复盘 Schema 校验
    pr = UpsertPeriodicReviewRequest(periodType="WEEKLY", periodKey="2026-W48", rating=4)
    assert pr.periodType == "weekly"
    with pytest.raises(ValidationError):
        UpsertPeriodicReviewRequest(periodType="yearly", periodKey="2026")

    # K线周期自适应选择
    assert choose_replay_interval(datetime(2026, 11, 28, 10, 0), datetime(2026, 11, 28, 12, 0), "auto") == "5m"
    assert choose_replay_interval(datetime(2026, 11, 28, 10, 0), datetime(2026, 11, 29, 0, 0), "auto") == "15m"
    assert choose_replay_interval(datetime(2026, 11, 20, 10, 0), datetime(2026, 11, 24, 10, 0), "auto") == "1h"
    assert choose_replay_interval(datetime(2026, 11, 1, 10, 0), datetime(2026, 11, 20, 10, 0), "auto") == "4h"
    assert choose_replay_interval(datetime(2026, 11, 28, 10, 0), datetime(2026, 11, 28, 12, 0), "1h") == "1h"

    # 回合聚合状态机：开多1 -> 加多1 -> 平多2（完整闭合） + 开空1（持仓中）
    base = {
        "exchangeAccountId": "acc-1",
        "accountRemark": "OKX 主号",
        "exchange": "okx",
        "instType": "SWAP",
        "feeCcy": "USDT",
        "source": "manual",
        "reviewed": False,
        "review": None,
        "agentContext": None,
    }
    trades = [
        {**base, "id": "1", "externalTradeId": "e1", "symbol": "BTC-USDT-SWAP", "action": "open_long", "side": "buy", "price": "90000", "quantity": "1", "amount": "90000", "fee": "-1", "realizedPnl": "0", "executedAt": "2026-11-27T10:00:00"},
        {**base, "id": "2", "externalTradeId": "e2", "symbol": "BTC-USDT-SWAP", "action": "open_long", "side": "buy", "price": "92000", "quantity": "1", "amount": "92000", "fee": "-1", "realizedPnl": "0", "executedAt": "2026-11-27T11:00:00"},
        {**base, "id": "3", "externalTradeId": "e3", "symbol": "BTC-USDT-SWAP", "action": "close_long", "side": "sell", "price": "95000", "quantity": "2", "amount": "190000", "fee": "-2", "realizedPnl": "8000", "executedAt": "2026-11-27T13:00:00", "reviewed": True, "review": {"positiveTags": ["顺势交易"], "negativeTags": []}},
        {**base, "id": "4", "externalTradeId": "e4", "symbol": "ETH-USDT-SWAP", "action": "open_short", "side": "sell", "price": "3500", "quantity": "3", "amount": "10500", "fee": "-0.5", "realizedPnl": "0", "executedAt": "2026-11-27T14:00:00"},
    ]
    episodes = build_trade_episodes(trades)
    assert len(episodes) == 2

    btc_ep = next(e for e in episodes if e["symbol"] == "BTC-USDT-SWAP")
    assert btc_ep["status"] == "closed"
    assert btc_ep["direction"] == "long"
    assert btc_ep["entryAvgPrice"] == "91000"
    assert btc_ep["exitAvgPrice"] == "95000"
    assert btc_ep["maxPositionQty"] == "2"
    assert btc_ep["realizedPnl"] == "8000"
    assert btc_ep["feeTotal"] == "4"
    assert btc_ep["holdSeconds"] == 3 * 3600
    assert btc_ep["tradeCount"] == 3
    assert btc_ep["reviewedCount"] == 1
    assert btc_ep["allReviewed"] is False
    assert btc_ep["positiveTags"] == ["顺势交易"]

    eth_ep = next(e for e in episodes if e["symbol"] == "ETH-USDT-SWAP")
    assert eth_ep["status"] == "open"
    assert eth_ep["direction"] == "short"
    assert eth_ep["remainingQty"] == "3"


def test_phase2_end_to_end_episodes_kline_and_periodic_review():
    sync_engine = create_engine("sqlite:///:memory:")
    base_tables = [
        ExchangeAccountModel.__table__,
        TradingAgentModel.__table__,
        AgentOperationModel.__table__,
        TraderTurnModel.__table__,
        TraderOrderProposalModel.__table__,
        TraderExecutionEventModel.__table__,
    ]
    Base.metadata.create_all(sync_engine, tables=base_tables)

    async def _run():
        await ensure_trade_trajectory_schema(_SyncToAsyncEngine(sync_engine))
        SessionLocal = sessionmaker(bind=sync_engine, expire_on_commit=False)

        with SessionLocal() as raw_session:
            session = _SyncToAsyncSession(raw_session)
            acc = ExchangeAccountModel(
                id="acc-p2",
                user_id="user-p2",
                exchange=ExchangeCode.OKX,
                remark="OKX 二期账户",
                api_key="1234567890",
                api_secret="sec",
                passphrase="pass",
                bind_status=BindStatus.SUCCESS,
                enabled=True,
            )
            session.add(acc)
            await session.commit()

            service = TradeTrajectoryService()
            # 2026-11-27（属于 2026-W48，2026-11）两笔构成一个完整做多回合
            ts_open = int(datetime(2026, 11, 27, 10, 0, 0).timestamp() * 1000)
            ts_close = int(datetime(2026, 11, 27, 12, 30, 0).timestamp() * 1000)
            ts_loss = int(datetime(2026, 11, 27, 15, 0, 0).timestamp() * 1000)
            mock_fills = [
                {
                    "instId": "BTC-USDT-SWAP",
                    "instType": "SWAP",
                    "tradeId": "p2-1",
                    "ordId": "o-1",
                    "side": "buy",
                    "posSide": "long",
                    "fillPx": "90000",
                    "fillSz": "1",
                    "fee": "-1.0",
                    "feeCcy": "USDT",
                    "fillPnl": "0",
                    "ts": str(ts_open),
                },
                {
                    "instId": "BTC-USDT-SWAP",
                    "instType": "SWAP",
                    "tradeId": "p2-2",
                    "ordId": "o-2",
                    "side": "sell",
                    "posSide": "long",
                    "fillPx": "93000",
                    "fillSz": "1",
                    "fee": "-1.0",
                    "feeCcy": "USDT",
                    "fillPnl": "3000",
                    "ts": str(ts_close),
                },
                {
                    "instId": "ETH-USDT-SWAP",
                    "instType": "SWAP",
                    "tradeId": "p2-3",
                    "ordId": "o-3",
                    "side": "buy",
                    "posSide": "short",
                    "fillPx": "3400",
                    "fillSz": "2",
                    "fee": "-0.5",
                    "feeCcy": "USDT",
                    "fillPnl": "-400",
                    "ts": str(ts_loss),
                },
            ]
            service._fetch_fills_from_exchange = AsyncMock(return_value=(mock_fills, []))
            await service.sync_exchange_trades(session=session, user_id="user-p2")

            # 1. 回合聚合接口验证
            ep_res = await service.get_episodes(session=session, user_id="user-p2")
            assert ep_res["total"] == 2
            assert ep_res["summary"]["closedEpisodes"] == 2
            assert ep_res["summary"]["winCount"] == 1
            assert ep_res["summary"]["lossCount"] == 1
            assert ep_res["summary"]["totalRealizedPnl"] == "2600"

            btc_ep = next(e for e in ep_res["list"] if e["symbol"] == "BTC-USDT-SWAP")
            assert btc_ep["holdSeconds"] == 9000
            assert btc_ep["entryAvgPrice"] == "90000"
            assert btc_ep["exitAvgPrice"] == "93000"

            # 2. K 线回放接口验证（使用真实 HistoricalKlineModel 对象映射）
            import backtest.kline_fetcher as kline_fetcher_mod

            orig_ensure = kline_fetcher_mod.ensure_and_get_klines
            kline_fetcher_mod.ensure_and_get_klines = AsyncMock(
                return_value=[
                    HistoricalKlineModel(
                        exchange="okx",
                        symbol="BTC-USDT-SWAP",
                        interval="5m",
                        timestamp=datetime(2026, 11, 27, 9, 55, 0),
                        open_price=Decimal("89500"),
                        high_price=Decimal("90200"),
                        low_price=Decimal("89400"),
                        close_price=Decimal("90000"),
                        volume=Decimal("120"),
                    ),
                    HistoricalKlineModel(
                        exchange="okx",
                        symbol="BTC-USDT-SWAP",
                        interval="5m",
                        timestamp=datetime(2026, 11, 27, 12, 30, 0),
                        open_price=Decimal("92500"),
                        high_price=Decimal("93600"),
                        low_price=Decimal("92200"),
                        close_price=Decimal("93100"),
                        volume=Decimal("200"),
                    ),
                ]
            )
            try:
                replay = await service.get_kline_replay(
                    session=session,
                    user_id="user-p2",
                    trade_ids=[t["id"] for t in btc_ep["trades"]],
                    interval="auto",
                )
            finally:
                kline_fetcher_mod.ensure_and_get_klines = orig_ensure
            assert replay["symbol"] == "BTC-USDT-SWAP"
            assert replay["interval"] == "5m"
            assert len(replay["markers"]) == 2
            assert replay["windowHigh"] == "93600"
            assert replay["windowLow"] == "89400"
            assert replay["warning"] is None

            # 3. 周期复盘工作台 + 写入 + 归档列表 + 删除
            ws_before = await service.get_periodic_review_workspace(
                session=session,
                user_id="user-p2",
                period_type="weekly",
                period_key="2026-W48",
            )
            assert ws_before["stats"]["totalTrades"] == 3
            assert ws_before["stats"]["totalRealizedPnl"] == "2600"
            assert len(ws_before["topWinners"]) == 1
            assert len(ws_before["topLosers"]) == 1
            assert len(ws_before["symbolBreakdown"]) == 2
            assert ws_before["review"] is None

            saved = await service.upsert_periodic_review(
                session=session,
                user_id="user-p2",
                period_type="weekly",
                period_key="2026-W48",
                account_id=None,
                title="第 48 周实盘复盘",
                rating=4,
                highlights="BTC 顺势单拿住了主升段",
                mistakes="ETH 逆势猜顶止损略慢",
                content_md="### 周总结\n整体正收益。",
                next_plan="下周禁止逆势摸顶",
            )
            assert saved["rating"] == 4
            assert saved["summarySnapshot"]["totalRealizedPnl"] == "2600"

            ws_after = await service.get_periodic_review_workspace(
                session=session,
                user_id="user-p2",
                period_type="weekly",
                period_key="2026-W48",
            )
            assert ws_after["review"] is not None
            assert ws_after["review"]["title"] == "第 48 周实盘复盘"

            archived = await service.list_periodic_reviews(session=session, user_id="user-p2", period_type="weekly")
            assert archived["total"] == 1
            assert archived["list"][0]["accountRemark"] == "全部实盘账户"

            # 跨用户隔离
            assert await service.delete_periodic_review(session=session, user_id="other", review_id=saved["id"]) is False
            assert await service.delete_periodic_review(session=session, user_id="user-p2", review_id=saved["id"]) is True
            archived_after = await service.list_periodic_reviews(session=session, user_id="user-p2")
            assert archived_after["total"] == 0

    try:
        asyncio.run(_run())
    finally:
        sync_engine.dispose()


def test_phase3_schemas_and_attribution_engine():
    req1 = GenerateTradeAiReviewRequest(llmModelId=3, saveToReview=True)
    assert req1.llmModelId == 3
    req2 = GeneratePeriodicAiReportRequest(periodType="MONTHLY", periodKey="2026-11")
    assert req2.periodType == "monthly"

    with pytest.raises(ValidationError):
        GeneratePeriodicAiReportRequest(periodType="invalid", periodKey="2026-11")

    items = [
        {
            "id": "a1",
            "symbol": "BTC-USDT-SWAP",
            "action": "close_long",
            "source": "manual",
            "realizedPnl": "-600",
            "fee": "-2",
            "executedAt": "2026-11-26T22:15:00",
            "review": {
                "rating": 2,
                "emotion": "fomo",
                "positiveTags": [],
                "negativeTags": ["扛单抱侥幸", "追涨杀跌"],
            },
        },
        {
            "id": "a2",
            "symbol": "ETH-USDT-SWAP",
            "action": "close_short",
            "source": "manual",
            "realizedPnl": "-200",
            "fee": "-1",
            "executedAt": "2026-11-26T22:40:00",
            "review": {
                "rating": 1,
                "emotion": "revenge",
                "positiveTags": [],
                "negativeTags": ["扛单抱侥幸"],
            },
        },
        {
            "id": "a3",
            "symbol": "BTC-USDT-SWAP",
            "action": "close_long",
            "source": "agent",
            "realizedPnl": "1200",
            "fee": "-1.5",
            "executedAt": "2026-11-27T10:30:00",
            "review": {
                "rating": 5,
                "emotion": "calm",
                "positiveTags": ["顺势交易", "严格止损"],
                "negativeTags": [],
            },
        },
    ]

    report = build_attribution_report(items, EMOTION_PRESETS)
    assert report["overview"]["totalTrades"] == 3
    assert report["overview"]["reviewedCount"] == 3
    assert report["overview"]["topLossTag"]["tag"] == "扛单抱侥幸"
    assert report["overview"]["topLossTag"]["lossAmount"] == "800"
    assert report["overview"]["topProfitTag"]["tag"] == "顺势交易"
    assert report["overview"]["bestHour"]["hour"] == 10
    assert report["overview"]["worstHour"]["hour"] == 22

    # 手工 vs AI Agent 对比
    manual_src = next(s for s in report["sourceComparison"] if s["source"] == "manual")
    agent_src = next(s for s in report["sourceComparison"] if s["source"] == "agent")
    assert manual_src["totalPnl"] == "-800"
    assert manual_src["winRate"] == 0.0
    assert agent_src["totalPnl"] == "1200"
    assert agent_src["winRate"] == 100.0

    # 评分关联
    star5 = next(r for r in report["ratingBreakdown"] if r["rating"] == 5)
    assert star5["count"] == 1
    assert star5["avgPnl"] == "1200"


def test_phase3_end_to_end_ai_review_and_attribution():
    sync_engine = create_engine("sqlite:///:memory:")
    base_tables = [
        ExchangeAccountModel.__table__,
        TradingAgentModel.__table__,
        AgentOperationModel.__table__,
        TraderTurnModel.__table__,
        TraderOrderProposalModel.__table__,
        TraderExecutionEventModel.__table__,
    ]
    Base.metadata.create_all(sync_engine, tables=base_tables)

    class _FakeLLM:
        def __init__(self):
            self.prompts = []

        async def ainvoke(self, prompt: str):
            self.prompts.append(prompt)
            return "### 1. 执行与时机评估\n测试 AI 诊断输出。\n### 4. 下次可执行改进清单\n- 严格止损。"

    async def _run():
        await ensure_trade_trajectory_schema(_SyncToAsyncEngine(sync_engine))
        SessionLocal = sessionmaker(bind=sync_engine, expire_on_commit=False)

        with SessionLocal() as raw_session:
            session = _SyncToAsyncSession(raw_session)
            acc = ExchangeAccountModel(
                id="acc-p3",
                user_id="user-p3",
                exchange=ExchangeCode.OKX,
                remark="OKX 三期账户",
                api_key="1234567890",
                api_secret="sec",
                passphrase="pass",
                bind_status=BindStatus.SUCCESS,
                enabled=True,
            )
            session.add(acc)
            await session.commit()

            traj_service = TradeTrajectoryService()
            ts1 = int(datetime(2026, 11, 27, 10, 0, 0).timestamp() * 1000)
            ts2 = int(datetime(2026, 11, 27, 22, 0, 0).timestamp() * 1000)
            mock_fills = [
                {
                    "instId": "BTC-USDT-SWAP",
                    "instType": "SWAP",
                    "tradeId": "p3-1",
                    "ordId": "p3-o1",
                    "side": "sell",
                    "posSide": "long",
                    "fillPx": "94000",
                    "fillSz": "1",
                    "fee": "-1.2",
                    "feeCcy": "USDT",
                    "fillPnl": "850",
                    "ts": str(ts1),
                },
                {
                    "instId": "ETH-USDT-SWAP",
                    "instType": "SWAP",
                    "tradeId": "p3-2",
                    "ordId": "p3-o2",
                    "side": "buy",
                    "posSide": "short",
                    "fillPx": "3500",
                    "fillSz": "2",
                    "fee": "-0.8",
                    "feeCcy": "USDT",
                    "fillPnl": "-300",
                    "ts": str(ts2),
                },
            ]
            traj_service._fetch_fills_from_exchange = AsyncMock(return_value=(mock_fills, []))
            traj_service._load_replay_klines = AsyncMock(
                return_value=[
                    {"time": "2026-11-27T09:45:00", "open": 93000, "high": 94800, "low": 92800, "close": 94000, "volume": 100}
                ]
            )
            await traj_service.sync_exchange_trades(session=session, user_id="user-p3")

            tl = await traj_service.get_timeline(session=session, user_id="user-p3")
            btc_trade = next(t for t in tl["list"] if t["symbol"] == "BTC-USDT-SWAP")
            eth_trade = next(t for t in tl["list"] if t["symbol"] == "ETH-USDT-SWAP")

            # 先给亏损单写手工复盘，便于归因看板统计
            await traj_service.upsert_review(
                session=session,
                user_id="user-p3",
                trade_id=eth_trade["id"],
                rating=2,
                emotion="fomo",
                positive_tags=[],
                negative_tags=["追涨杀跌"],
                entry_reason="追空情绪单",
                content_md="以后不追单",
                improvement_action="回踩确认再开仓",
            )

            # 1. 单笔 AI 复盘诊断并持久化
            fake_llm = _FakeLLM()
            ai_service = TradeReviewAiService(trajectory_service=traj_service)
            ai_service._resolve_llm = AsyncMock(return_value=(fake_llm, "DeepSeek-V3"))

            ai_trade_res = await ai_service.generate_trade_ai_review(
                session=session,
                user_id="user-p3",
                trade_id=btc_trade["id"],
                save_to_review=True,
            )
            assert ai_trade_res["modelName"] == "DeepSeek-V3"
            assert "测试 AI 诊断输出" in ai_trade_res["aiReviewMd"]
            assert ai_trade_res["review"] is not None
            assert ai_trade_res["review"]["aiModelName"] == "DeepSeek-V3"
            assert "94800" in fake_llm.prompts[0]  # 窗口最高价已注入 Prompt

            detail = await traj_service.get_trade_detail(session=session, user_id="user-p3", trade_id=btc_trade["id"])
            assert detail["review"]["aiReviewMd"] == ai_trade_res["aiReviewMd"]

            # 1b. 若 LLM 返回错误文本，应拦截报错而不覆盖数据库中的 AI 复盘
            class _ErrorLLM:
                async def ainvoke(self, prompt: str):
                    return "AI服务请求失败，已重试3次: 403 Client Error: Forbidden"

            ai_service._resolve_llm = AsyncMock(return_value=(_ErrorLLM(), "Broken-Model"))
            with pytest.raises(ValueError, match="AI服务请求失败"):
                await ai_service.generate_trade_ai_review(
                    session=session,
                    user_id="user-p3",
                    trade_id=btc_trade["id"],
                    save_to_review=True,
                )
            detail_after_err = await traj_service.get_trade_detail(
                session=session, user_id="user-p3", trade_id=btc_trade["id"]
            )
            assert detail_after_err["review"]["aiReviewMd"] == ai_trade_res["aiReviewMd"]

            # 2. 周期 AI 复盘报告并持久化
            ai_service._resolve_llm = AsyncMock(return_value=(fake_llm, "DeepSeek-V3"))
            ai_period_res = await ai_service.generate_periodic_ai_report(
                session=session,
                user_id="user-p3",
                period_type="weekly",
                period_key="2026-W48",
                save_to_review=True,
            )
            assert ai_period_res["modelName"] == "DeepSeek-V3"
            assert ai_period_res["review"]["aiSummaryMd"] == ai_period_res["aiSummaryMd"]

            ws = await traj_service.get_periodic_review_workspace(
                session=session,
                user_id="user-p3",
                period_type="weekly",
                period_key="2026-W48",
            )
            assert ws["review"]["aiSummaryMd"] == ai_period_res["aiSummaryMd"]

            # 3. 归因看板接口端到端验证
            attr = await traj_service.get_attribution_report(session=session, user_id="user-p3")
            assert attr["overview"]["totalTrades"] == 2
            assert attr["overview"]["topLossTag"]["tag"] == "追涨杀跌"
            assert attr["overview"]["topLossTag"]["lossAmount"] == "300"
            assert attr["overview"]["bestHour"]["hour"] == 10
            assert attr["overview"]["worstHour"]["hour"] == 22

    try:
        asyncio.run(_run())
    finally:
        sync_engine.dispose()


def test_okx_swap_contract_size_normalization_and_oco_sl_agent_attribution():
    """验证 OKX SWAP 合约面值换算（ctVal * ctMult）及交易所原生触发 OCO 止损平仓单的 Agent 归因回链。"""
    acc = ExchangeAccountModel(
        id="acc-ctval",
        user_id="user-ctval",
        exchange=ExchangeCode.OKX,
        remark="OKX 实盘",
        api_key="k",
        api_secret="s",
        passphrase="p",
        bind_status=BindStatus.SUCCESS,
        enabled=True,
    )

    # 1. 验证 ETH-USDT-SWAP（0.1 ETH/张）与 BTC-USDT-SWAP（0.01 BTC/张）合约面值换算
    eth_fill = {
        "instId": "ETH-USDT-SWAP",
        "instType": "SWAP",
        "tradeId": "eth-1",
        "ordId": "ord-eth-1",
        "side": "buy",
        "posSide": "long",
        "execType": "T",
        "fillPx": "1504.8",
        "fillSz": "42.92",
        "fee": "-3.2293",
        "feeCcy": "USDT",
        "fillPnl": "0",
        "ts": "1735000000000",
    }
    norm_eth = normalize_okx_fill(acc, eth_fill, contract_size=Decimal("0.1"))
    assert norm_eth is not None
    assert norm_eth["quantity"] == Decimal("4.29200000")
    assert norm_eth["amount"] == Decimal("6458.60160000")

    btc_fill = {
        "instId": "BTC-USDT-SWAP",
        "instType": "SWAP",
        "tradeId": "btc-1",
        "ordId": "ord-btc-1",
        "side": "sell",
        "posSide": "short",
        "execType": "T",
        "fillPx": "90000",
        "fillSz": "5",
        "fee": "-2.25",
        "feeCcy": "USDT",
        "fillPnl": "0",
        "ts": "1735000000000",
    }
    norm_btc = normalize_okx_fill(acc, btc_fill, contract_size=Decimal("0.01"))
    assert norm_btc is not None
    assert norm_btc["quantity"] == Decimal("0.05000000")
    assert norm_btc["amount"] == Decimal("4500.00000000")

    # 2. 端到端验证交易所原生触发的 OCO 止损平仓单（ordId 不在 AgentOperationModel 中）正确归因给 Agent，
    # 且不误归因无关手工单或 Agent 之后的新手工开平仓单。
    sync_engine = create_engine("sqlite:///:memory:")
    base_tables = [
        ExchangeAccountModel.__table__,
        TradingAgentModel.__table__,
        AgentOperationModel.__table__,
        TraderTurnModel.__table__,
        TraderOrderProposalModel.__table__,
        TraderExecutionEventModel.__table__,
    ]
    Base.metadata.create_all(sync_engine, tables=base_tables)

    async def _run():
        await ensure_trade_trajectory_schema(_SyncToAsyncEngine(sync_engine))
        SessionLocal = sessionmaker(bind=sync_engine, expire_on_commit=False)

        with SessionLocal() as raw_session:
            session = _SyncToAsyncSession(raw_session)
            account = ExchangeAccountModel(
                id="acc-v6",
                user_id="user-v6",
                exchange=ExchangeCode.OKX,
                remark="V6 实盘账户",
                api_key="1234567890",
                api_secret="sec",
                passphrase="pass",
                bind_status=BindStatus.SUCCESS,
                enabled=True,
            )
            agent = TradingAgentModel(
                id="agent-v6",
                user_id="user-v6",
                name="V6测试",
                exchange_account_id="acc-v6",
            )
            t_open = datetime(2026, 12, 22, 10, 0, 0)
            t_oco_sl = datetime(2026, 12, 22, 11, 30, 0)
            t_manual_sol = datetime(2026, 12, 22, 12, 0, 0)
            t_manual_eth_open = datetime(2026, 12, 22, 14, 0, 0)
            t_manual_eth_close = datetime(2026, 12, 22, 15, 0, 0)

            op_open = AgentOperationModel(
                id="op-v6-open",
                agent_id="agent-v6",
                type=OperationType.OPEN_SHORT,
                symbol="ETHUSDT",
                side="sell",
                quantity="4.0",
                price="1500",
                order_id="ord-agent-open-1",
                created_at=t_open,
            )
            session.add_all([account, agent, op_open])
            await session.commit()

            service = TradeTrajectoryService()
            mock_fills = [
                # Agent 开空（精确命中 order_id）
                {
                    "instId": "ETH-USDT-SWAP",
                    "instType": "SWAP",
                    "tradeId": "f-open-1",
                    "ordId": "ord-agent-open-1",
                    "side": "sell",
                    "posSide": "short",
                    "execType": "T",
                    "fillPx": "1500",
                    "fillSz": "40",
                    "ctVal": "0.1",
                    "ctMult": "1",
                    "fee": "-3.0",
                    "feeCcy": "USDT",
                    "fillPnl": "0",
                    "ts": str(int(t_open.timestamp() * 1000)),
                },
                # 交易所原生触发的 OCO 止损平空（ordId 全新，必须通过回链归属 agent-v6）
                {
                    "instId": "ETH-USDT-SWAP",
                    "instType": "SWAP",
                    "tradeId": "f-oco-sl-1",
                    "ordId": "ord-okx-oco-sl-999",
                    "side": "buy",
                    "posSide": "short",
                    "execType": "T",
                    "fillPx": "1512",
                    "fillSz": "40",
                    "ctVal": "0.1",
                    "ctMult": "1",
                    "fee": "-3.024",
                    "feeCcy": "USDT",
                    "fillPnl": "-48.0",
                    "ts": str(int(t_oco_sl.timestamp() * 1000)),
                },
                # 无关标的的手工平多（无 Agent 开仓，必须保持 manual）
                {
                    "instId": "SOL-USDT-SWAP",
                    "instType": "SWAP",
                    "tradeId": "f-manual-sol",
                    "ordId": "ord-manual-sol-1",
                    "side": "sell",
                    "posSide": "long",
                    "execType": "T",
                    "fillPx": "120",
                    "fillSz": "10",
                    "fee": "-0.5",
                    "feeCcy": "USDT",
                    "fillPnl": "15.0",
                    "ts": str(int(t_manual_sol.timestamp() * 1000)),
                },
                # Agent 止损之后，用户自己手工新开空并平空 ETH（必须保持 manual，不能被更早的 Agent 开仓抢占）
                {
                    "instId": "ETH-USDT-SWAP",
                    "instType": "SWAP",
                    "tradeId": "f-manual-eth-open",
                    "ordId": "ord-manual-eth-open",
                    "side": "sell",
                    "posSide": "short",
                    "execType": "M",
                    "fillPx": "1520",
                    "fillSz": "10",
                    "ctVal": "0.1",
                    "ctMult": "1",
                    "fee": "-0.3",
                    "feeCcy": "USDT",
                    "fillPnl": "0",
                    "ts": str(int(t_manual_eth_open.timestamp() * 1000)),
                },
                {
                    "instId": "ETH-USDT-SWAP",
                    "instType": "SWAP",
                    "tradeId": "f-manual-eth-close",
                    "ordId": "ord-manual-eth-close",
                    "side": "buy",
                    "posSide": "short",
                    "execType": "T",
                    "fillPx": "1510",
                    "fillSz": "10",
                    "ctVal": "0.1",
                    "ctMult": "1",
                    "fee": "-0.75",
                    "feeCcy": "USDT",
                    "fillPnl": "10.0",
                    "ts": str(int(t_manual_eth_close.timestamp() * 1000)),
                },
            ]
            service._fetch_fills_from_exchange = AsyncMock(return_value=(mock_fills, []))
            await service.sync_exchange_trades(session=session, user_id="user-v6")

            tl = await service.get_timeline(session=session, user_id="user-v6", page_size=20)
            by_ext = {item["externalTradeId"]: item for item in tl["list"]}

            assert by_ext["f-open-1"]["source"] == "agent"
            assert by_ext["f-open-1"]["agentContext"]["agentId"] == "agent-v6"
            assert by_ext["f-open-1"]["quantity"] == "4"
            assert by_ext["f-open-1"]["amount"] == "6000"

            assert by_ext["f-oco-sl-1"]["source"] == "agent"
            assert by_ext["f-oco-sl-1"]["agentContext"]["agentId"] == "agent-v6"
            assert by_ext["f-oco-sl-1"]["quantity"] == "4"
            assert by_ext["f-oco-sl-1"]["amount"] == "6048"

            assert by_ext["f-manual-sol"]["source"] == "manual"
            assert by_ext["f-manual-sol"]["agentContext"] is None

            assert by_ext["f-manual-eth-open"]["source"] == "manual"
            assert by_ext["f-manual-eth-close"]["source"] == "manual"
            assert by_ext["f-manual-eth-close"]["agentContext"] is None

    try:
        asyncio.run(_run())
    finally:
        sync_engine.dispose()

