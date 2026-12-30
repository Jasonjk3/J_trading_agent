# -*- coding: utf-8 -*-
"""美股 USDT 永续合约：标的识别与 instId 路由。"""
import asyncio

import pytest

from app.v1.services.deep_research_data import normalize_research_symbol
from app.v1.services.okx_swap_adapter import to_canonical_symbol, to_okx_swap_inst_id
from lib.okx.stock_perps import (
    extract_stock_perp_base,
    is_stock_perp_symbol,
    register_stock_perp_bases,
)
from lib.okx.symbol_utils import normalize_okx_symbol


@pytest.mark.parametrize(
    "raw",
    ["AAPL", "aaplusdt", "AAPLUSDT", "AAPL-USDT", "aapl/usdt", "AAPL-USDT-SWAP"],
)
def test_stock_symbol_routes_to_swap(raw):
    assert normalize_okx_symbol(raw) == "AAPL-USDT-SWAP"


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("BTCUSDT", "BTC-USDT"),
        ("btcusdt", "BTC-USDT"),
        ("BTC-USDT", "BTC-USDT"),
        ("BTC-USDT-SWAP", "BTC-USDT-SWAP"),
        ("ETHUSDC", "ETH-USDC"),
    ],
)
def test_crypto_normalization_unchanged(raw, expected):
    assert normalize_okx_symbol(raw) == expected


def test_non_usdt_quote_not_treated_as_stock():
    assert extract_stock_perp_base("AAPL-USDC") is None
    assert normalize_okx_symbol("AAPL-USDC") == "AAPL-USDC"
    assert not is_stock_perp_symbol("BTCUSDT")


def test_index_and_etf_perps():
    assert normalize_okx_symbol("SPYUSDT") == "SPY-USDT-SWAP"
    assert normalize_okx_symbol("US500USDT") == "US500-USDT-SWAP"
    assert normalize_okx_symbol("QQQ") == "QQQ-USDT-SWAP"


def test_swap_adapter_roundtrip_for_stocks():
    assert to_okx_swap_inst_id("NVDAUSDT") == "NVDA-USDT-SWAP"
    assert to_canonical_symbol("NVDA-USDT-SWAP") == "NVDAUSDT"


def test_deep_research_routes_stocks_to_swap():
    assert normalize_research_symbol("TSLAUSDT") == ("TSLA-USDT-SWAP", "SWAP", "TSLA")
    assert normalize_research_symbol("TSLA-USDT") == ("TSLA-USDT-SWAP", "SWAP", "TSLA")
    # 加密现货逻辑保持不变
    assert normalize_research_symbol("BTCUSDT") == ("BTC-USDT", "SPOT", "BTC")


def test_register_new_listing():
    assert normalize_okx_symbol("ZZTESTUSDT") == "ZZTEST-USDT"
    assert register_stock_perp_bases(["ZZTEST"]) == 1
    assert normalize_okx_symbol("ZZTESTUSDT") == "ZZTEST-USDT-SWAP"


class _FakeApi:
    async def get_instruments(self, inst_type):
        assert inst_type == "SWAP"
        return [
            {"instId": "BTC-USDT-SWAP", "instCategory": "1", "state": "live"},
            {"instId": "AAPL-USDT-SWAP", "instCategory": "3", "state": "live", "lever": "20", "lotSz": "0.01", "minSz": "0.01"},
            {"instId": "ZM-USDT-SWAP", "instCategory": "3", "state": "live", "lever": "20"},
            {"instId": "XAU-USDT-SWAP", "instCategory": "4", "state": "live"},
        ]

    async def get_supported_symbols(self):
        return [{"instId": "BTC-USDT", "baseCcy": "BTC", "quoteCcy": "USDT"}]


class _FakeMarket:
    def __init__(self):
        self.api = _FakeApi()

    async def get_supported_symbols(self):
        return await self.api.get_supported_symbols()


def test_market_service_lists_and_searches_stock_perps(monkeypatch):
    from app.v1.services import market_service as ms

    monkeypatch.setattr(ms, "_STOCK_INSTRUMENTS_CACHE", (0.0, {}))
    svc = ms.MarketService()
    svc._market_service = _FakeMarket()

    items = asyncio.run(svc.list_stock_perps())
    symbols = [i["symbol"] for i in items]
    assert symbols == ["AAPL-USDT-SWAP", "ZM-USDT-SWAP"]  # 热门在前，非股票类被过滤
    assert items[0]["canonical"] == "AAPLUSDT"
    assert items[0]["name"] == "苹果"
    assert items[0]["maxLeverage"] == "20"

    found = asyncio.run(svc.search_symbols("AAPL"))
    assert [f["symbol"] for f in found] == ["AAPL-USDT-SWAP"]
    assert found[0]["assetClass"] == "us_stock"

    by_name = asyncio.run(svc.search_symbols("苹果"))
    assert [f["symbol"] for f in by_name] == ["AAPL-USDT-SWAP"]


def test_okx_swap_adapter_clamps_stock_leverage():
    from decimal import Decimal
    from app.v1.services.okx_swap_adapter import OkxSwapAdapter

    calls = []

    class _MockApi:
        async def get_instruments(self, inst_type):
            return [
                {
                    "instId": "AAPL-USDT-SWAP",
                    "instCategory": "3",
                    "ctVal": "1",
                    "ctMult": "1",
                    "lotSz": "0.01",
                    "minSz": "0.01",
                    "tickSz": "0.01",
                    "ctValCcy": "AAPL",
                    "settleCcy": "USDT",
                    "lever": "20",
                    "state": "live",
                }
            ]

        async def get_account_config(self):
            return {"posMode": "long_short_mode"}

        async def set_leverage(self, inst_id, lever, mgn_mode, pos_side=None):
            calls.append((inst_id, lever, mgn_mode, pos_side))
            return {"instId": inst_id, "lever": lever}

    adapter = OkxSwapAdapter(api_key="k", secret_key="s", passphrase="p", api=_MockApi())
    asyncio.run(adapter.ensure_leverage("AAPLUSDT", Decimal("30"), margin_mode="isolated", position_side="long"))
    assert calls == [("AAPL-USDT-SWAP", "20", "isolated", "long")]


def test_manual_trading_search_instruments_stock_perps(monkeypatch):
    from app.v1.services.manual_trading_service import ManualTradingService

    class _MockClient:
        async def get_instruments(self, inst_type):
            return [
                {"instId": "AAOI-USDT-SWAP", "instType": "SWAP", "instCategory": "3", "ctValCcy": "AAOI", "settleCcy": "USDT", "lever": "20", "state": "live"},
                {"instId": "BTC-USDT-SWAP", "instType": "SWAP", "instCategory": "1", "ctValCcy": "BTC", "settleCcy": "USDT", "lever": "100", "state": "live"},
                {"instId": "AAPL-USDT-SWAP", "instType": "SWAP", "instCategory": "3", "ctValCcy": "AAPL", "settleCcy": "USDT", "lever": "20", "state": "live"},
                {"instId": "NVDA-USDT-SWAP", "instType": "SWAP", "instCategory": "3", "ctValCcy": "NVDA", "settleCcy": "USDT", "lever": "50", "state": "live"},
            ]

    svc = ManualTradingService()

    async def _fake_get_account(session, user_id, account_id):
        return object()

    monkeypatch.setattr(svc, "_get_account", _fake_get_account)
    monkeypatch.setattr(svc, "_build_okx_client", lambda account: _MockClient())

    # 无关键词时，热门加密与热门美股排在前面
    all_rows = asyncio.run(svc.search_instruments(None, "u1", "a1", "SWAP"))
    assert [r["instId"] for r in all_rows] == [
        "BTC-USDT-SWAP",
        "AAPL-USDT-SWAP",
        "NVDA-USDT-SWAP",
        "AAOI-USDT-SWAP",
    ]
    assert all_rows[1]["assetClass"] == "us_stock"
    assert all_rows[1]["name"] == "苹果"
    assert all_rows[1]["baseCcy"] == "AAPL"
    assert all_rows[1]["quoteCcy"] == "USDT"
    assert all_rows[1]["maxLeverage"] == "20"

    # 按中文名称搜索
    cn_rows = asyncio.run(svc.search_instruments(None, "u1", "a1", "SWAP", keyword="英伟达"))
    assert [r["instId"] for r in cn_rows] == ["NVDA-USDT-SWAP"]

    # 按“美股”关键词搜索
    stock_rows = asyncio.run(svc.search_instruments(None, "u1", "a1", "SWAP", keyword="美股"))
    assert {r["instId"] for r in stock_rows} == {"AAPL-USDT-SWAP", "NVDA-USDT-SWAP", "AAOI-USDT-SWAP"}


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("XAU", "XAU-USDT-SWAP"),
        ("xauusdt", "XAU-USDT-SWAP"),
        ("XAUUSDT", "XAU-USDT-SWAP"),
        ("XAU-USDT", "XAU-USDT-SWAP"),
        ("xau/usdt", "XAU-USDT-SWAP"),
        ("XAU-USDT-SWAP", "XAU-USDT-SWAP"),
        ("XAGUSDT", "XAG-USDT-SWAP"),
        ("CLUSDT", "CL-USDT-SWAP"),
        # 现货代币与非 USDT 计价必须保持原路由，绝不误映射为不存在的 SWAP
        ("XAUTUSDT", "XAUT-USDT"),
        ("PAXGUSDT", "PAXG-USDT"),
        ("XAU-USDC", "XAU-USDC"),
    ],
)
def test_commodity_symbol_routes_to_swap(raw, expected):
    assert normalize_okx_symbol(raw) == expected


def test_deep_research_routes_commodities_to_swap():
    assert normalize_research_symbol("XAUUSDT") == ("XAU-USDT-SWAP", "SWAP", "XAU")
    assert normalize_research_symbol("XAU-USDT") == ("XAU-USDT-SWAP", "SWAP", "XAU")
    assert normalize_research_symbol("XAGUSDT") == ("XAG-USDT-SWAP", "SWAP", "XAG")
    assert normalize_research_symbol("XAUTUSDT") == ("XAUT-USDT", "SPOT", "XAUT")


def test_market_service_lists_and_searches_commodity_perps(monkeypatch):
    from app.v1.services import market_service as ms

    class _CommodityFakeApi:
        async def get_instruments(self, inst_type):
            assert inst_type == "SWAP"
            return [
                {"instId": "BTC-USDT-SWAP", "instCategory": "1", "state": "live"},
                {"instId": "AAPL-USDT-SWAP", "instCategory": "3", "state": "live", "lever": "20"},
                {"instId": "XAG-USDT-SWAP", "instCategory": "4", "state": "live", "lever": "100"},
                {"instId": "XAU-USDT-SWAP", "instCategory": "4", "state": "live", "lever": "100", "lotSz": "1", "minSz": "1"},
            ]

        async def get_supported_symbols(self):
            return [{"instId": "BTC-USDT", "baseCcy": "BTC", "quoteCcy": "USDT"}]

    class _CommodityFakeMarket:
        def __init__(self):
            self.api = _CommodityFakeApi()

        async def get_supported_symbols(self):
            return await self.api.get_supported_symbols()

    monkeypatch.setattr(ms, "_STOCK_INSTRUMENTS_CACHE", (0.0, {}))
    monkeypatch.setattr(ms, "_COMMODITY_INSTRUMENTS_CACHE", (0.0, {}))
    svc = ms.MarketService()
    svc._market_service = _CommodityFakeMarket()

    # list_stock_perps 必须继续排除大宗商品永续
    stock_items = asyncio.run(svc.list_stock_perps())
    assert [i["symbol"] for i in stock_items] == ["AAPL-USDT-SWAP"]

    comm_items = asyncio.run(svc.list_commodity_perps())
    assert [i["symbol"] for i in comm_items] == ["XAU-USDT-SWAP", "XAG-USDT-SWAP"]
    assert comm_items[0]["canonical"] == "XAUUSDT"
    assert comm_items[0]["name"] == "黄金"
    assert comm_items[0]["maxLeverage"] == "100"

    by_code = asyncio.run(svc.search_symbols("XAU"))
    assert [f["symbol"] for f in by_code] == ["XAU-USDT-SWAP"]
    assert by_code[0]["assetClass"] == "commodity"
    assert by_code[0]["instType"] == "SWAP"

    by_cn = asyncio.run(svc.search_symbols("黄金"))
    assert [f["symbol"] for f in by_cn] == ["XAU-USDT-SWAP"]


def test_manual_trading_search_instruments_commodity_perps(monkeypatch):
    from app.v1.services.manual_trading_service import ManualTradingService

    class _MockClient:
        async def get_instruments(self, inst_type):
            return [
                {"instId": "AAPL-USDT-SWAP", "instType": "SWAP", "instCategory": "3", "ctValCcy": "AAPL", "settleCcy": "USDT", "lever": "20", "state": "live"},
                {"instId": "XAU-USDT-SWAP", "instType": "SWAP", "instCategory": "4", "ctValCcy": "XAU", "settleCcy": "USDT", "lever": "100", "state": "live"},
                {"instId": "BTC-USDT-SWAP", "instType": "SWAP", "instCategory": "1", "ctValCcy": "BTC", "settleCcy": "USDT", "lever": "100", "state": "live"},
            ]

    svc = ManualTradingService()

    async def _fake_get_account(session, user_id, account_id):
        return object()

    monkeypatch.setattr(svc, "_get_account", _fake_get_account)
    monkeypatch.setattr(svc, "_build_okx_client", lambda account: _MockClient())

    all_rows = asyncio.run(svc.search_instruments(None, "u1", "a1", "SWAP"))
    assert [r["instId"] for r in all_rows] == [
        "BTC-USDT-SWAP",
        "XAU-USDT-SWAP",
        "AAPL-USDT-SWAP",
    ]
    assert all_rows[1]["assetClass"] == "commodity"
    assert all_rows[1]["name"] == "黄金"

    cn_rows = asyncio.run(svc.search_instruments(None, "u1", "a1", "SWAP", keyword="黄金"))
    assert [r["instId"] for r in cn_rows] == ["XAU-USDT-SWAP"]
