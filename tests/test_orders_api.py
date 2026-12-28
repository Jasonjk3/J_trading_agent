#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
订单与成交记录 API 单元测试
"""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
from fastapi import FastAPI

from app.v1 import v1_router
from app.public.dependencies.auth import get_current_user
from app.public.dependencies.database import get_db_session
from app.v1.services import order_service as order_service_module
from app.v1.services.order_service import OrderService
from models.inner_models.exchange_account_model import ExchangeCode


def _make_test_app() -> FastAPI:
    app = FastAPI()
    app.include_router(v1_router)

    async def _fake_user():
        return SimpleNamespace(id="user-1", username="tester")

    async def _fake_session():
        yield AsyncMock()

    app.dependency_overrides[get_current_user] = _fake_user
    app.dependency_overrides[get_db_session] = _fake_session
    return app


def _get(app: FastAPI, url: str) -> httpx.Response:
    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.get(url)

    return asyncio.run(_run())


def test_get_orders_returns_empty_when_no_accounts(monkeypatch):
    monkeypatch.setattr(
        order_service_module,
        "get_exchange_accounts",
        AsyncMock(return_value=[]),
    )

    resp = _get(_make_test_app(), "/v1/orders?page=1&pageSize=10")
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == 200
    assert body["data"]["list"] == []
    assert body["data"]["total"] == 0


def test_get_orders_normalizes_filters_deduplicates_and_paginates(monkeypatch):
    fake_account = SimpleNamespace(
        id="acc-1",
        exchange=ExchangeCode.OKX,
        api_key="enc-key",
        api_secret="enc-secret",
        passphrase="enc-pass",
    )
    monkeypatch.setattr(
        order_service_module,
        "get_exchange_accounts",
        AsyncMock(return_value=[fake_account]),
    )

    fake_okx_client = SimpleNamespace(
        get_orders_pending=AsyncMock(
            return_value=[
                {
                    "ordId": "1001",
                    "instId": "BTC-USDT-SWAP",
                    "side": "buy",
                    "ordType": "limit",
                    "sz": "0.1",
                    "accFillSz": "0",
                    "px": "65000",
                    "avgPx": "",
                    "fee": "0",
                    "state": "live",
                    "cTime": "1732900000000",
                    "uTime": "1732900000000",
                }
            ]
        ),
        get_orders_history=AsyncMock(
            return_value=[
                {
                    "ordId": "1002",
                    "instId": "ETH-USDT-SWAP",
                    "side": "sell",
                    "ordType": "market",
                    "sz": "2",
                    "accFillSz": "2",
                    "px": "",
                    "avgPx": "3200",
                    "fee": "-1.28",
                    "state": "filled",
                    "cTime": "1732903600000",
                    "uTime": "1732903601000",
                }
            ]
        ),
        get_orders_history_archive=AsyncMock(
            return_value=[
                # Duplicate of 1002 with older uTime should be ignored
                {
                    "ordId": "1002",
                    "instId": "ETH-USDT-SWAP",
                    "side": "sell",
                    "ordType": "market",
                    "sz": "2",
                    "accFillSz": "1",
                    "px": "",
                    "avgPx": "3200",
                    "fee": "-0.64",
                    "state": "partially_filled",
                    "cTime": "1732903600000",
                    "uTime": "1732903600500",
                }
            ]
        ),
    )

    monkeypatch.setattr(OrderService, "_build_okx_client", lambda self, acc: fake_okx_client)

    app = _make_test_app()
    resp = _get(app, "/v1/orders?page=1&pageSize=10")
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == 200
    assert body["data"]["total"] == 2
    items = body["data"]["list"]
    # Sorted descending by createdAt: 1002 then 1001
    assert items[0]["id"] == "acc-1_1002"
    assert items[0]["status"] == "filled"
    assert items[0]["type"] == "market"
    assert items[0]["amount"] == "6400"
    assert items[0]["fee"] == "1.28"
    assert items[1]["id"] == "acc-1_1001"
    assert items[1]["status"] == "pending"
    assert items[1]["type"] == "limit"

    # Filter by symbol & status
    resp_filtered = _get(app, "/v1/orders?symbol=btc&status=pending&page=1&pageSize=10")
    assert resp_filtered.status_code == 200
    filtered_data = resp_filtered.json()["data"]
    assert filtered_data["total"] == 1
    assert filtered_data["list"][0]["symbol"] == "BTC-USDT-SWAP"


def test_get_trades_normalizes_and_filters(monkeypatch):
    fake_account = SimpleNamespace(
        id="acc-1",
        exchange=ExchangeCode.OKX,
        api_key="enc-key",
        api_secret="enc-secret",
        passphrase="enc-pass",
    )
    monkeypatch.setattr(
        order_service_module,
        "get_exchange_accounts",
        AsyncMock(return_value=[fake_account]),
    )

    fake_okx_client = SimpleNamespace(
        get_fills=AsyncMock(
            return_value=[
                {
                    "tradeId": "t-1",
                    "ordId": "1002",
                    "instId": "ETH-USDT-SWAP",
                    "side": "sell",
                    "fillSz": "2",
                    "fillPx": "3200",
                    "fee": "-1.28",
                    "ts": "1732903601000",
                }
            ]
        ),
        get_fills_history=AsyncMock(return_value=[]),
    )

    monkeypatch.setattr(OrderService, "_build_okx_client", lambda self, acc: fake_okx_client)

    resp = _get(_make_test_app(), "/v1/trades?page=1&pageSize=10")
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == 200
    assert body["data"]["total"] == 1
    item = body["data"]["list"][0]
    assert item["id"] == "acc-1_t-1"
    assert item["orderId"] == "1002"
    assert item["symbol"] == "ETH-USDT-SWAP"
    assert item["amount"] == "6400"
    assert item["fee"] == "1.28"
