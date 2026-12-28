import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.v1.api.trading_account_api import router as trading_account_router
from app.v1.services.order_service import OrderService
from app.v1.services.position_service import PositionService
from app.v1.services.trading_account_service import TradingAccountService
from models.inner_models.exchange_account_model import BindStatus, ExchangeCode


def _make_account(account_id: str, remark: str):
    return SimpleNamespace(
        id=account_id,
        user_id="user-1",
        exchange=ExchangeCode.OKX,
        remark=remark,
        read_only=False,
        enabled=True,
        bind_status=BindStatus.SUCCESS,
        get_api_key_masked=lambda: "****1234",
    )


def test_trading_account_router_registered():
    paths = {getattr(route, "path", None) for route in trading_account_router.routes}
    assert "/trading-accounts/overview" in paths


def test_trading_account_overview_aggregates_and_filters(monkeypatch):
    acc1 = _make_account("acc-1", "OKX 主实盘")
    acc2 = _make_account("acc-2", "OKX 策略号")

    monkeypatch.setattr(
        "app.v1.services.trading_account_service.get_exchange_accounts",
        AsyncMock(return_value=[acc1, acc2]),
    )

    analytics = SimpleNamespace(
        _fetch_account_balance=AsyncMock(
            side_effect=[
                {
                    "totalEqUsd": "1000.00",
                    "balances": [
                        {"currency": "USDT", "available": "800", "frozen": "200", "total": "1000", "eqUsd": "1000"}
                    ],
                    "updatedAt": "2026-11-30T10:00:00",
                },
                {
                    "totalEqUsd": "500.00",
                    "balances": [
                        {"currency": "USDT", "available": "400", "frozen": "100", "total": "500", "eqUsd": "500"}
                    ],
                    "updatedAt": "2026-11-30T10:01:00",
                },
            ]
        ),
        _fetch_positions_history=AsyncMock(
            side_effect=[
                [
                    {"symbol": "BTC-USDT-SWAP", "realizedPnl": "120.50", "fee": "-5.00", "closeTime": "2026-11-28T10:00:00"},
                    {"symbol": "ETH-USDT-SWAP", "realizedPnl": "-20.50", "fee": "-2.00", "closeTime": "2026-11-29T10:00:00"},
                ],
                [
                    {"symbol": "SOL-USDT-SWAP", "realizedPnl": "50.00", "fee": "-3.00", "closeTime": "2026-11-29T12:00:00"},
                ],
            ]
        ),
    )
    position_service = SimpleNamespace(
        _fetch_positions_from_exchange=AsyncMock(
            side_effect=[
                [{"unrealizedPnl": "35.25"}],
                [{"unrealizedPnl": "-5.25"}],
            ]
        )
    )

    service = TradingAccountService(analytics_service=analytics, position_service=position_service)
    result = asyncio.run(service.get_overview(session=None, user_id="user-1", days=30, period="day"))

    assert result["summary"]["totalEqUsd"] == "1500.00"
    assert result["summary"]["totalAvailableUsd"] == "1200.00"
    assert result["summary"]["totalFrozenUsd"] == "300.00"
    assert result["summary"]["totalUnrealizedPnl"] == "30.00"
    assert result["summary"]["recentNetProfit"] == "150.00"
    assert result["summary"]["recentTotalFee"] == "10.00"
    assert result["summary"]["recentTradeCount"] == 3
    assert result["summary"]["winRate"] == "66.7"
    assert result["summary"]["complete"] is True
    assert len(result["accounts"]) == 2
    assert len(result["balances"]) == 1
    assert result["balances"][0]["total"] == "1500"
    assert len(result["profitTrend"]["points"]) == 2
    assert result["profitTrend"]["points"][-1]["cumulative"] == "150.00"


def test_trading_account_overview_single_account_and_partial_failure(monkeypatch):
    acc1 = _make_account("acc-1", "OKX 主实盘")
    acc2 = _make_account("acc-2", "OKX 异常号")

    monkeypatch.setattr(
        "app.v1.services.trading_account_service.get_exchange_accounts",
        AsyncMock(return_value=[acc1, acc2]),
    )

    analytics = SimpleNamespace(
        _fetch_account_balance=AsyncMock(
            side_effect=[
                {
                    "totalEqUsd": "1000.00",
                    "balances": [
                        {"currency": "USDT", "available": "900", "frozen": "100", "total": "1000", "eqUsd": "1000"}
                    ],
                    "updatedAt": "2026-11-30T10:00:00",
                },
                RuntimeError("timeout"),
            ]
        ),
        _fetch_positions_history=AsyncMock(
            side_effect=[
                [{"symbol": "BTC-USDT-SWAP", "realizedPnl": "80.00", "fee": "-1.00", "closeTime": "2026-11-28T10:00:00"}],
                [],
            ]
        ),
    )
    position_service = SimpleNamespace(
        _fetch_positions_from_exchange=AsyncMock(side_effect=[[{"unrealizedPnl": "10.00"}], []])
    )

    service = TradingAccountService(analytics_service=analytics, position_service=position_service)
    result = asyncio.run(
        service.get_overview(
            session=None, user_id="user-1", days=7, period="day", account_id="acc-1"
        )
    )

    assert result["summary"]["totalEqUsd"] == "1000.00"
    assert result["summary"]["recentNetProfit"] == "80.00"
    assert result["summary"]["complete"] is True
    assert len(result["accounts"]) == 2
    assert result["accounts"][1]["error"] == "余额查询失败"


def test_position_and_order_service_account_filter(monkeypatch):
    acc1 = _make_account("acc-1", "账号A")
    acc2 = _make_account("acc-2", "账号B")

    monkeypatch.setattr(
        "app.v1.services.position_service.get_exchange_accounts",
        AsyncMock(return_value=[acc1, acc2]),
    )
    pos_service = PositionService()
    pos_service._fetch_positions_from_exchange = AsyncMock(
        side_effect=lambda acc, sym=None: [
            {
                "id": f"{acc.id}_p1",
                "exchange": "okx",
                "symbol": "BTC-USDT-SWAP",
                "side": "long",
                "quantity": "1",
                "costPrice": "60000",
                "markPrice": "61000",
                "notional": "61000",
                "unrealizedPnl": "1000",
                "unrealizedPnlRate": "1.67",
            }
        ]
    )

    positions, total, _ = asyncio.run(
        pos_service.get_positions(session=None, user_id="user-1", account_id="acc-2")
    )
    assert total == 1
    assert positions[0]["accountId"] == "acc-2"
    assert positions[0]["accountRemark"] == "账号B"

    monkeypatch.setattr(
        "app.v1.services.order_service.get_exchange_accounts",
        AsyncMock(return_value=[acc1, acc2]),
    )
    order_service = OrderService()
    order_service._fetch_orders_from_exchange = AsyncMock(
        side_effect=lambda acc: [
            {
                "id": f"{acc.id}_o1",
                "exchange": "okx",
                "symbol": "BTC-USDT-SWAP",
                "side": "buy",
                "type": "market",
                "quantity": "1",
                "status": "filled",
                "createdAt": "2026-11-30T10:00:00+00:00",
            }
        ]
    )

    orders, order_total, _ = asyncio.run(
        order_service.get_orders(session=None, user_id="user-1", account_id="acc-1")
    )
    assert order_total == 1
    assert orders[0]["accountId"] == "acc-1"
    assert orders[0]["accountRemark"] == "账号A"
