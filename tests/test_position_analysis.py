"""持仓分析（Position Analysis）与一键策略止盈止损后端完整回归测试。"""
import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI
import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from app.v1 import v1_router
from app.v1.schemas.manual_trading_schema import PlacePositionTpSlRequest
from app.v1.services.manual_trading_service import ManualTradingService
from app.v1.services.position_analysis_quant import (
    build_analyzed_position,
    build_correlation_matrix,
    build_portfolio_kpis_and_health,
    build_protection_plans,
    compute_history_insights,
    compute_mfe_mae,
    compute_stress_test,
    map_timeframes_to_position,
)
from app.v1.services.position_analysis_service import PositionAnalysisService
from core.infrastructure.database.schema_compatibility import ensure_position_analysis_schema
from models.inner_models.base import Base
from models.inner_models.exchange_account_model import BindStatus, ExchangeCode
from models.inner_models.position_analysis_model import PositionAnalysisReportModel


class _SyncToAsyncConnection:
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
    def __init__(self, sync_session):
        self._s = sync_session

    def add(self, instance):
        return self._s.add(instance)

    async def execute(self, statement, *args, **kwargs):
        return self._s.execute(statement, *args, **kwargs)

    async def commit(self):
        self._s.commit()

    async def refresh(self, instance):
        self._s.refresh(instance)

    async def delete(self, instance):
        self._s.delete(instance)


def _make_bars(end_price: float = 96000.0, step: float = 80.0, count: int = 80):
    base = datetime.now() - timedelta(hours=count)
    bars = []
    start = end_price - step * count
    for i in range(count):
        open_px = max(1.0, start + i * step)
        close_px = max(1.0, open_px + step * (0.8 if i % 3 else -0.3))
        bars.append(
            {
                "time": (base + timedelta(hours=i)).isoformat(),
                "open": round(open_px, 2),
                "high": round(max(open_px, close_px) * 1.008, 2),
                "low": round(min(open_px, close_px) * 0.992, 2),
                "close": round(close_px, 2),
                "volume": 1500.0 + i * 10.0,
            }
        )
    return bars


def test_routes_registered():
    app = FastAPI()
    app.include_router(v1_router)
    paths = set(app.openapi()["paths"].keys())
    expected = {
        "/v1/position-analysis/portfolio",
        "/v1/position-analysis/stress-test",
        "/v1/position-analysis/position-detail",
        "/v1/position-analysis/history-insights",
        "/v1/position-analysis/ai-diagnose",
        "/v1/position-analysis/reports",
        "/v1/position-analysis/reports/{report_id}",
        "/v1/manual-trading/algo-orders",
    }
    assert expected.issubset(paths)


def test_ensure_position_analysis_schema_idempotent():
    sync_engine = create_engine("sqlite:///:memory:")
    async_engine = _SyncToAsyncEngine(sync_engine)
    ok = asyncio.run(ensure_position_analysis_schema(async_engine))
    assert ok is True
    assert "position_analysis_reports" in inspect(sync_engine).get_table_names()
    # 再次执行保持幂等
    assert asyncio.run(ensure_position_analysis_schema(async_engine)) is True


def test_quant_risk_correlation_and_stress_test():
    btc_raw = {
        "id": "acc1_p1",
        "accountId": "acc1",
        "accountRemark": "OKX 主账户",
        "exchange": "okx",
        "symbol": "BTC-USDT-SWAP",
        "instType": "SWAP",
        "side": "long",
        "quantity": "0.5",
        "costPrice": "94000",
        "markPrice": "96000",
        "notional": "48000",
        "unrealizedPnl": "1000",
        "unrealizedPnlRate": "20.8",
        "lever": "10",
        "mgnMode": "cross",
        "liqPx": "84000",
        "imr": "4800",
        "fee": "-24",
        "fundingFee": "-30",
        "adl": "2",
        "openedAt": (datetime.now() - timedelta(hours=30)).isoformat(),
    }
    eth_raw = {
        "id": "acc1_p2",
        "accountId": "acc1",
        "accountRemark": "OKX 主账户",
        "exchange": "okx",
        "symbol": "ETH-USDT-SWAP",
        "instType": "SWAP",
        "side": "long",
        "quantity": "10",
        "costPrice": "3400",
        "markPrice": "3300",
        "notional": "33000",
        "unrealizedPnl": "-1000",
        "unrealizedPnlRate": "-45.4",
        "lever": "15",
        "mgnMode": "isolated",
        "liqPx": "3120",
        "imr": "2200",
        "fee": "-18",
        "fundingFee": "-40",
        "adl": "4",
        "openedAt": (datetime.now() - timedelta(hours=50)).isoformat(),
    }
    algos = [
        {
            "algoId": "a1",
            "instId": "BTC-USDT-SWAP",
            "posSide": "long",
            "side": "sell",
            "ordType": "oco",
            "tpTriggerPx": 102000.0,
            "slTriggerPx": 93000.0,
            "sz": 0.5,
            "createdAt": datetime.now().isoformat(),
        }
    ]

    btc = build_analyzed_position(btc_raw, 30000.0, algos, 0.01, 3.0, 82, "aligned", 1.0)
    eth = build_analyzed_position(eth_raw, 30000.0, algos, 0.02, 4.5, 32, "counter", 1.3)

    assert btc["hasStopLoss"] is True
    assert btc["riskAtStopUsd"] == 500.0
    assert btc["trueBreakevenPrice"] > btc["costPrice"]
    assert eth["hasStopLoss"] is False
    assert eth["riskLevel"] == "critical"
    assert eth["liqBufferAtr"] is not None and eth["liqBufferAtr"] < 1.8

    # 相关性检测（相同序列相关性 = 1.0，应触发同向高相关预警）
    ret_seq = [0.01, -0.02, 0.015, 0.008, -0.012, 0.02, -0.005, 0.011]
    corr = build_correlation_matrix([btc, eth], {"BTC-USDT-SWAP": ret_seq, "ETH-USDT-SWAP": ret_seq})
    assert len(corr["highRiskPairs"]) == 1

    accounts = [{"accountId": "acc1", "totalEqUsd": 30000.0, "availableUsd": 22000.0}]
    kpis, health = build_portfolio_kpis_and_health(accounts, [btc, eth], corr)
    assert kpis["unprotectedCount"] == 1
    assert 0 <= health["total"] <= 100
    assert len(health["dimensions"]) == 5

    # 压力测试：-10% 下 BTC 触发止损截断、ETH 裸仓触及强平
    stress = compute_stress_test([btc, eth], 30000.0, 7000.0, btc_shock_pct=-10.0, respect_stop_loss=True)
    by_id = {i["positionId"]: i for i in stress["impacts"]}
    assert by_id["acc1_p1"]["triggeredStatus"] == "stop_loss"
    assert by_id["acc1_p2"]["triggeredStatus"] == "liquidation"
    assert stress["stopLossCount"] == 1
    assert stress["liquidationCount"] == 1

    # MFE/MAE + Protection Plans + Timeframe alignment
    mfe = compute_mfe_mae(btc, _make_bars(96000.0, 40.0, 36))
    assert mfe["mfePnlUsd"] >= btc["unrealizedPnl"]
    plans = build_protection_plans(
        btc,
        30000.0,
        {"strongResistance": [99000.0, 103000.0], "strongSupport": [93500.0, 91000.0]},
    )
    assert any(p["key"] == "breakeven" for p in plans)
    mapped_tfs, score, status = map_timeframes_to_position(
        [{"timeframe": "1d", "bias": "bullish"}, {"timeframe": "4h", "bias": "strong_bullish"}],
        "long",
    )
    assert status == "aligned" and score >= 75 and len(mapped_tfs) == 2


def test_history_insights_disposition_effect():
    now = datetime.now()
    history = [
        {"id": "1", "symbol": "BTC-USDT-SWAP", "side": "long", "lever": "5", "pnl": "500", "pnlRate": "20", "closeType": "manual", "openTime": (now - timedelta(hours=30)).isoformat(), "closeTime": (now - timedelta(hours=20)).isoformat()},
        {"id": "2", "symbol": "ETH-USDT-SWAP", "side": "long", "lever": "15", "pnl": "-800", "pnlRate": "-55", "closeType": "liquidation", "openTime": (now - timedelta(hours=80)).isoformat(), "closeTime": (now - timedelta(hours=30)).isoformat()},
    ]
    res = compute_history_insights(history, days=30)
    assert res["totalClosed"] == 2
    assert res["winRatePct"] == 50.0
    assert res["avgLossHoldHours"] == 50.0
    assert res["avgWinHoldHours"] == 10.0
    assert res["dispositionRatio"] == 5.0
    assert res["abnormalCloseCount"] == 1
    assert res["abnormalCloseLossUsd"] == -800.0


def test_service_ai_diagnosis_persistence_and_user_isolation():
    sync_engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(sync_engine, tables=[PositionAnalysisReportModel.__table__])
    SessionLocal = sessionmaker(bind=sync_engine)
    raw_session = SessionLocal()
    session = _SyncToAsyncSession(raw_session)

    fake_account = SimpleNamespace(
        id="acc-1",
        exchange=ExchangeCode.OKX,
        remark="OKX 测试主账号",
        read_only=False,
        enabled=True,
        bind_status=BindStatus.SUCCESS,
    )

    mock_pos_svc = MagicMock()
    mock_pos_svc._fetch_positions_from_exchange = AsyncMock(
        return_value=[
            {
                "id": "acc-1_pos1",
                "exchange": "okx",
                "symbol": "BTC-USDT-SWAP",
                "instType": "SWAP",
                "side": "long",
                "quantity": "0.2",
                "costPrice": "94000",
                "markPrice": "96500",
                "notional": "19300",
                "unrealizedPnl": "500",
                "unrealizedPnlRate": "25.9",
                "lever": "10",
                "mgnMode": "cross",
                "liqPx": "83500",
                "imr": "1930",
                "openedAt": (datetime.now() - timedelta(hours=20)).isoformat(),
            }
        ]
    )
    mock_pos_svc.fetch_protection_orders_from_exchange = AsyncMock(return_value=[])

    mock_ana_svc = MagicMock()
    mock_ana_svc._fetch_account_balance = AsyncMock(
        return_value={"totalEqUsd": "20000", "balances": [{"currency": "USDT", "available": "18000", "frozen": "2000", "total": "20000", "eqUsd": "20000"}]}
    )

    mock_okx_pub = MagicMock()
    mock_okx_pub.get_candlesticks = AsyncMock(return_value=_make_bars(96500.0, 50.0, 60))
    mock_okx_pub.get_funding_rate = AsyncMock(return_value={"fundingRate": "0.0001"})
    mock_okx_pub.get_ticker = AsyncMock(return_value={"last": "96800", "open24h": "95000", "high24h": "97200", "low24h": "94500"})
    mock_okx_pub.get_open_interest = AsyncMock(return_value={"oiUsd": "18000000000"})
    mock_okx_pub.get_oi_volume_history = AsyncMock(return_value=[])
    mock_okx_pub.get_long_short_ratio = AsyncMock(return_value=[])
    mock_okx_pub.get_orderbook = AsyncMock(return_value={"bids": [["96799", "10"]], "asks": [["96801", "8"]]})
    mock_okx_pub.get_index_ticker = AsyncMock(return_value={"idxPx": "96780"})

    service = PositionAnalysisService(
        position_service=mock_pos_svc,
        analytics_service=mock_ana_svc,
        okx_public_client=mock_okx_pub,
    )

    fake_llm = MagicMock()
    fake_llm.ainvoke = AsyncMock(
        return_value=json.dumps(
            {
                "executiveSummary": "BTC 多单盈利但未挂止损，建议立刻设置保本止损。",
                "verdictAction": "SET_PROTECTION",
                "verdictLabel": "补设保本止损",
                "urgency": "high",
                "confidence": 88,
                "supportingPoints": [{"title": "顺势浮盈", "detail": "多周期趋势向上", "dimension": "technical"}],
                "riskPoints": [{"title": "无止损保护", "detail": "建议补设交易所止损单", "dimension": "risk"}],
                "suggestedSlPrice": 94300.0,
                "suggestedTpPrices": [101000.0],
                "suggestedReducePct": None,
                "playbooks": [
                    {
                        "condition": "立即风控",
                        "triggerPrice": "94300",
                        "action": "设置条件止损",
                        "sizeSuggestion": "100%",
                        "rationale": "锁定利润",
                    }
                ],
                "riskWarnings": ["避免无止损过夜"],
            },
            ensure_ascii=False,
        )
    )

    async def _run():
        with patch("app.v1.services.position_analysis_service.get_exchange_accounts", new=AsyncMock(return_value=[fake_account])), \
             patch("app.v1.services.position_analysis_service.fetch_relevant_news_items", new=AsyncMock(return_value=[])), \
             patch("app.v1.services.position_analysis_service.resolve_default_llm", new=AsyncMock(return_value=(fake_llm, None, "DeepSeek-Test"))):
            # 验证单仓深度分析端到端链路（含 collect_market_and_derivatives_snapshot 参数校验）
            pos_detail = await service.get_position_detail(
                session=session,
                user_id="user-a",
                account_id="acc-1",
                symbol="BTC-USDT-SWAP",
                side="long",
            )
            assert pos_detail["position"]["symbol"] == "BTC-USDT-SWAP"
            assert len(pos_detail["timeframes"]) == 4
            assert len(pos_detail["protectionPlans"]) >= 3
            assert pos_detail["klineSeries"]["1h"]

            report = await service.create_and_run_ai_diagnosis(
                session=session,
                user_id="user-a",
                scope="portfolio",
                mode="standard",
            )
            assert report["status"] == "completed"
            assert report["structured"]["verdictAction"] == "SET_PROTECTION"
            assert report["llmModelName"] == "DeepSeek-Test"

            listed = await service.list_reports(session=session, user_id="user-a")
            assert listed["total"] == 1

            # 跨用户隔离校验
            other_detail = await service.get_report_detail(session=session, user_id="user-b", report_id=report["id"])
            assert other_detail is None
            assert await service.delete_report(session=session, user_id="user-b", report_id=report["id"]) is False
            assert await service.delete_report(session=session, user_id="user-a", report_id=report["id"]) is True

    asyncio.run(_run())
    raw_session.close()


def test_manual_trading_place_position_tpsl():
    svc = ManualTradingService()
    fake_account = SimpleNamespace(
        id="acc-1",
        exchange=ExchangeCode.OKX,
        enabled=True,
        bind_status=BindStatus.SUCCESS,
        read_only=False,
    )
    fake_client = MagicMock()
    fake_client.get_account_positions = AsyncMock(
        return_value=[{"instId": "BTC-USDT-SWAP", "pos": "0.5", "posSide": "long", "mgnMode": "cross"}]
    )
    fake_client.place_algo_order = AsyncMock(return_value={"algoId": "algo-9988", "sCode": "0", "sMsg": ""})

    req = PlacePositionTpSlRequest(
        accountId="acc-1",
        symbol="BTC-USDT-SWAP",
        side="long",
        ordType="oco",
        tpTriggerPx=102000.0,
        slTriggerPx=94000.0,
        coveragePct=100,
        sz=0.5,
    )

    async def _run():
        with patch.object(svc, "_get_account", new=AsyncMock(return_value=fake_account)), \
             patch.object(svc, "_build_okx_client", return_value=fake_client):
            res = await svc.place_position_tpsl(session=MagicMock(), user_id="u1", request=req)
            assert res["algoId"] == "algo-9988"
            assert res["order"]["ordType"] == "oco"
            fake_client.place_algo_order.assert_awaited_once()
            call_kwargs = fake_client.place_algo_order.call_args.kwargs
            assert call_kwargs["side"] == "sell"
            assert call_kwargs["reduce_only"] is True
            assert call_kwargs["tp_ord_px"] == "-1"
            assert call_kwargs["sl_ord_px"] == "-1"

    asyncio.run(_run())
