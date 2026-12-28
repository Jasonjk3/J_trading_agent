#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
机会分析与全局自选升级单元测试
"""
from datetime import datetime, timedelta
from typing import Any, Dict, List
import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.v1.services.market_service import MarketService, normalize_watchlist_symbol
from app.v1.services.opportunity_analysis_service import OpportunityAnalysisService
from app.v1.services.opportunity_scanner import OpportunityScanner
from core.infrastructure.database.schema_compatibility import ensure_opportunity_and_watchlist_schema
from models.inner_models.base import Base
from models.inner_models.favorite_symbol_model import FavoriteSymbolModel
from models.inner_models.news_intelligence_model import (
    NewsIntelligenceAgentModel,
    NewsIntelligenceAgentStatus,
    NewsIntelligenceItemModel,
)
from models.inner_models.opportunity_analysis_model import OpportunityScanRunModel


def _make_bars(
    start_price: float,
    count: int = 80,
    drift: float = 0.004,
    vol_base: float = 1000.0,
    last_vol_mult: float = 2.4,
    squeeze: bool = False,
) -> List[Dict[str, Any]]:
    bars: List[Dict[str, Any]] = []
    price = start_price
    t0 = datetime.now() - timedelta(hours=count * 4)
    for i in range(count):
        if squeeze and i >= count - 20:
            step = 0.0002 * (1 if i % 2 == 0 else -1)
            spread = 0.0005
        else:
            step = drift if i >= count - 18 else (0.001 if i % 2 == 0 else -0.0008)
            spread = 0.012 if not squeeze else 0.025
        open_p = price
        close_p = max(0.01, open_p * (1.0 + step))
        high_p = max(open_p, close_p) * (1.0 + spread)
        low_p = min(open_p, close_p) * (1.0 - spread)
        vol = vol_base * (last_vol_mult if i >= count - 3 else 1.0)
        bars.append({
            "time": (t0 + timedelta(hours=i * 4)).isoformat(),
            "open": round(open_p, 4),
            "high": round(high_p, 4),
            "low": round(low_p, 4),
            "close": round(close_p, 4),
            "volume": round(vol, 2),
        })
        price = close_p
    return bars


class _FakeMarketService(MarketService):
    def __init__(self, swap_map: Dict[str, Dict[str, Any]], spot_map: Dict[str, Dict[str, Any]]):
        super().__init__()
        self._swap_map = swap_map
        self._spot_map = spot_map

    async def get_all_tickers_map(self, inst_type: str = "SWAP", force_refresh: bool = False):
        return self._swap_map if inst_type.upper() == "SWAP" else self._spot_map


class _FakeOkxClient:
    def __init__(self, klines_by_symbol: Dict[str, List[Dict[str, Any]]], funding_by_symbol: Dict[str, float]):
        self._klines = klines_by_symbol
        self._funding = funding_by_symbol

    async def get_candlesticks(self, inst_id: str, bar: str, limit: int = 96):
        return self._klines.get(inst_id, _make_bars(100.0))

    async def get_funding_rate(self, inst_id: str):
        if inst_id in self._funding:
            return {"fundingRate": str(self._funding[inst_id])}
        return {"fundingRate": "0.0001"}

    async def get_open_interest(self, inst_id: str):
        return {"oiCcy": "150000"}


class _FakeLlm:
    async def ainvoke(self, prompt: str):
        return (
            '{"marketTheme": "结构轮动偏多，强势加密与美股永续领涨。",'
            '"topPicks": [{"symbol": "SOL-USDT-SWAP", "action": "做多观察", "conviction": "高",'
            '"reason": "4H放量突破且跑赢BTC，负费率具逼空弹性。", "riskNote": "跌破失效位止损"}],'
            '"riskWarnings": ["注意美股盘前波动放大"]}'
        )


def test_normalize_watchlist_symbol():
    assert normalize_watchlist_symbol("BTC-USDT-SWAP")["instType"] == "SWAP"
    assert normalize_watchlist_symbol("BTC-USDT-SWAP")["assetClass"] == "crypto"
    assert normalize_watchlist_symbol("BTC-USDT")["instType"] == "SPOT"
    assert normalize_watchlist_symbol("BTCUSDT", inst_type="SWAP")["symbol"] == "BTC-USDT-SWAP"
    nvda = normalize_watchlist_symbol("NVDA-USDT-SWAP")
    assert nvda["assetClass"] == "us_stock"
    assert nvda["instType"] == "SWAP"
    assert nvda["canonicalSymbol"] == "NVDAUSDT"


def test_schema_compatibility_upgrades_legacy_favorites_table():
    async def _run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "CREATE TABLE favorite_symbols ("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                    "user_id VARCHAR(36) NOT NULL, "
                    "symbol VARCHAR(50) NOT NULL, "
                    "name VARCHAR(20), "
                    "sort_order INTEGER NOT NULL DEFAULT 0, "
                    "created_at DATETIME NOT NULL)"
                )
            )
        ok = await ensure_opportunity_and_watchlist_schema(engine)
        assert ok is True
        async with engine.begin() as conn:
            cols = {row[1] for row in (await conn.execute(text("PRAGMA table_info(favorite_symbols)"))).fetchall()}
            assert {"group_name", "pinned", "bias", "added_price", "target_entry_low", "thesis", "asset_class", "inst_type"} <= cols
            tables = {row[0] for row in (await conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))).fetchall()}
            assert "opportunity_scan_runs" in tables
        await engine.dispose()

    asyncio.run(_run())


def test_watchlist_enriched_and_batch_operations():
    async def _run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(
                lambda sync_conn: Base.metadata.create_all(
                    sync_conn,
                    tables=[FavoriteSymbolModel.__table__],
                )
            )

        session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        swap_map = {
            "SOL-USDT-SWAP": {"instId": "SOL-USDT-SWAP", "last": "152.0", "open24h": "140.0", "high24h": "155.0", "low24h": "139.0", "volCcy24h": "2500000"},
            "NVDA-USDT-SWAP": {"instId": "NVDA-USDT-SWAP", "last": "135.0", "open24h": "130.0", "high24h": "136.0", "low24h": "129.0", "volCcy24h": "50000"},
        }
        spot_map = {
            "BTC-USDT": {"instId": "BTC-USDT", "last": "96000.0", "open24h": "95000.0", "high24h": "96500.0", "low24h": "94200.0", "volCcy24h": "320000000"},
        }
        svc = _FakeMarketService(swap_map, spot_map)

        async with session_factory() as session:
            f1 = await svc.add_favorite_symbol(
                session,
                "user-1",
                "SOL-USDT-SWAP",
                group_name="重点观察",
                pinned=True,
                source="opportunity",
                bias="long",
                added_price=150.0,
                target_entry_low=148.0,
                target_entry_high=153.0,
                invalidation_price=142.0,
                target_price=168.0,
                opportunity_score=84,
                thesis="4H放量突破",
                tags=["4H放量突破"],
            )
            f2 = await svc.add_favorite_symbol(
                session,
                "user-1",
                "NVDA-USDT-SWAP",
                bias="long",
                added_price=130.0,
            )
            f3 = await svc.add_favorite_symbol(
                session,
                "user-1",
                "BTC-USDT",
                inst_type="SPOT",
                group_name="趋势候选",
                added_price=95000.0,
            )
            await session.commit()

            # 重复添加拦截
            with pytest.raises(ValueError, match="已在自选列表中"):
                await svc.add_favorite_symbol(session, "user-1", "SOL-USDT-SWAP")

            enriched = await svc.get_enriched_favorites(session, "user-1")
            assert enriched["summary"]["total"] == 3
            assert enriched["summary"]["inZoneCount"] == 1
            by_sym = {i["symbol"]: i for i in enriched["list"]}
            assert by_sym["SOL-USDT-SWAP"]["zoneStatus"] == "in_zone"
            assert by_sym["SOL-USDT-SWAP"]["sinceAddedPct"] == pytest.approx(1.33, abs=0.05)
            assert by_sym["NVDA-USDT-SWAP"]["assetClass"] == "us_stock"
            assert by_sym["NVDA-USDT-SWAP"]["groupName"] == "美股永续"
            assert by_sym["BTC-USDT"]["instType"] == "SPOT"

            # 编辑与批量移组
            updated = await svc.update_favorite_symbol(session, "user-1", f2["id"], {"thesis": "财报前强势", "pinned": True})
            assert updated["thesis"] == "财报前强势"
            assert updated["pinned"] is True

            affected = await svc.batch_update_favorites(session, "user-1", [f2["id"], f3["id"]], "move_group", "待触发建仓")
            assert affected == 2
            await session.commit()

            after = await svc.get_favorite_symbols(session, "user-1", group_name="待触发建仓")
            assert len(after) == 2

        await engine.dispose()

    asyncio.run(_run())


def test_opportunity_scanner_and_service_full_flow():
    async def _run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(
                lambda sync_conn: Base.metadata.create_all(
                    sync_conn,
                    tables=[
                        FavoriteSymbolModel.__table__,
                        OpportunityScanRunModel.__table__,
                        NewsIntelligenceAgentModel.__table__,
                        NewsIntelligenceItemModel.__table__,
                    ],
                )
            )

        session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

        swap_map = {
            "BTC-USDT-SWAP": {"instId": "BTC-USDT-SWAP", "last": "96000", "open24h": "95000", "high24h": "96800", "low24h": "94500", "volCcy24h": "15000"},
            "ETH-USDT-SWAP": {"instId": "ETH-USDT-SWAP", "last": "3200", "open24h": "3150", "high24h": "3240", "low24h": "3110", "volCcy24h": "120000"},
            "SOL-USDT-SWAP": {"instId": "SOL-USDT-SWAP", "last": "165", "open24h": "150", "high24h": "166", "low24h": "149", "volCcy24h": "2000000"},
            "NVDA-USDT-SWAP": {"instId": "NVDA-USDT-SWAP", "last": "142", "open24h": "134", "high24h": "143", "low24h": "133", "volCcy24h": "25000"},
            "US100-USDT-SWAP": {"instId": "US100-USDT-SWAP", "last": "21000", "open24h": "20800", "high24h": "21050", "low24h": "20700", "volCcy24h": "500"},
        }
        spot_map = {
            "LINK-USDT": {"instId": "LINK-USDT", "last": "18.5", "open24h": "18.3", "high24h": "18.7", "low24h": "18.1", "volCcy24h": "45000000"},
            "USDC-USDT": {"instId": "USDC-USDT", "last": "1.0001", "open24h": "1.0", "high24h": "1.0002", "low24h": "0.9999", "volCcy24h": "900000000"},
        }

        klines = {
            "SOL-USDT-SWAP": _make_bars(130.0, drift=0.012, last_vol_mult=2.8),
            "NVDA-USDT-SWAP": _make_bars(118.0, drift=0.01, last_vol_mult=2.2),
            "LINK-USDT": _make_bars(18.2, drift=0.0005, last_vol_mult=1.1, squeeze=True),
            "BTC-USDT-SWAP": _make_bars(92000.0, drift=0.003, last_vol_mult=1.2),
            "ETH-USDT-SWAP": _make_bars(3050.0, drift=0.003, last_vol_mult=1.2),
        }
        funding = {
            "SOL-USDT-SWAP": -0.00035,  # -0.035% 负费率轧空
            "NVDA-USDT-SWAP": 0.0001,
        }

        fake_market = _FakeMarketService(swap_map, spot_map)
        scanner = OpportunityScanner(market_service=fake_market, okx_client=_FakeOkxClient(klines, funding))
        service = OpportunityAnalysisService(scanner=scanner)

        async with session_factory() as session:
            # 插入一条近 24h 的 Solana 利好消息用于消息面催化验证
            news_agent = NewsIntelligenceAgentModel(
                id="news-agent-1",
                user_id="user-1",
                name="加密快讯",
                sectors=["crypto"],
                llm_model_id=1,
                interval_minutes=30,
                max_items_per_batch=10,
                temperature=0.3,
                status=NewsIntelligenceAgentStatus.RUNNING,
            )
            session.add(news_agent)
            session.add(
                NewsIntelligenceItemModel(
                    id="news-item-1",
                    agent_id="news-agent-1",
                    title="Solana 生态资金净流入创新高，机构增持 SOL",
                    summary="SOL 链上活跃度与 DEX 成交量持续增长。",
                    source_name="测试快讯",
                    event_time=datetime.now() - timedelta(hours=3),
                    ingested_at=datetime.now() - timedelta(hours=3),
                    sort_time=datetime.now() - timedelta(hours=3),
                )
            )
            await session.commit()

            # 1. 手动触发全市场扫描（覆盖加密永续 + 加密现货 + 美股永续）
            scan_detail = await service.run_scan(
                session,
                "user-1",
                market_scope="all",
                scenario="all",
                timeframe="4h",
                min_volume_usdt=1_000_000.0,
            )
            assert scan_detail["status"] == "completed"
            assert scan_detail["opportunityCount"] >= 3
            symbols_found = {s["symbol"] for s in scan_detail["signals"]}
            assert "USDC-USDT" not in symbols_found  # 稳定币过滤
            assert "SOL-USDT-SWAP" in symbols_found
            assert "NVDA-USDT-SWAP" in symbols_found
            assert "LINK-USDT" in symbols_found

            sol_sig = next(s for s in scan_detail["signals"] if s["symbol"] == "SOL-USDT-SWAP")
            assert sol_sig["direction"] == "long"
            assert "derivatives" in sol_sig["scenarios"]
            assert "news_catalyst" in sol_sig["scenarios"]
            assert sol_sig["entryZone"] is not None
            assert sol_sig["invalidationPrice"] is not None
            assert sol_sig["targetPrice"] is not None
            assert sol_sig["isFavorite"] is False

            # 2. 加入全局自选后，再次获取 latest 扫描快照应实时反映 isFavorite=True
            await fake_market.add_favorite_symbol(session, "user-1", "SOL-USDT-SWAP", source="opportunity")
            await session.commit()

            latest = await service.get_latest_scan(session, "user-1")
            assert latest is not None
            sol_latest = next(s for s in latest["signals"] if s["symbol"] == "SOL-USDT-SWAP")
            assert sol_latest["isFavorite"] is True

            # 3. 验证 AI 快评（Mock LLM）
            async def _fake_resolve(s, mid):
                return _FakeLlm(), "mock-llm"

            service._resolve_llm = _fake_resolve  # type: ignore[method-assign]
            with_brief = await service.generate_ai_brief(session, "user-1", scan_detail["id"])
            assert with_brief["aiBrief"] is not None
            assert len(with_brief["aiBrief"]["topPicks"]) == 1
            assert with_brief["aiBrief"]["topPicks"][0]["symbol"] == "SOL-USDT-SWAP"

            # 4. 历史列表与删除
            history = await service.list_scans(session, "user-1")
            assert history["total"] == 1
            assert await service.delete_scan(session, "user-1", scan_detail["id"]) is True
            assert await service.get_latest_scan(session, "user-1") is None

        await engine.dispose()

    asyncio.run(_run())
