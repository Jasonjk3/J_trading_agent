"""消息面分析板块（免 Key 多源 API + 宏观日历 + 情绪/星级打标 + 兼容迁移）单元测试。"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.v1.crud import news_intelligence_crud as crud
from app.v1.services.news_intelligence_collector import collect_one_agent
from core.infrastructure.database.schema_compatibility import ensure_news_intelligence_schema
from models.inner_models.base import Base
from models.inner_models.news_intelligence_model import (
    NewsIntelligenceAgentModel,
    NewsIntelligenceAgentStatus,
    NewsIntelligenceItemModel,
)
from trader.playbook.live_news_fetcher import (
    classify_news_sentiment_and_importance,
    extract_related_symbols,
)


def test_sentiment_importance_and_symbol_extraction():
    s1, imp1 = classify_news_sentiment_and_importance(
        "比特币现货 ETF 单日净流入突破 5 亿美元，BTC 强势突破阻力",
        "机构资金大幅流入",
    )
    assert s1 == "bullish"
    assert imp1 == 3
    assert "BTC" in extract_related_symbols("比特币现货 ETF 单日净流入，BTC/ETH 同步拉升")
    assert "ETH" in extract_related_symbols("比特币现货 ETF 单日净流入，BTC/ETH 同步拉升")

    s2, imp2 = classify_news_sentiment_and_importance(
        "某加密协议遭黑客攻击被盗 8000 万美元，全网爆仓清算加剧",
        "市场恐慌抛售",
    )
    assert s2 == "bearish"
    assert imp2 == 3


def test_ensure_news_intelligence_schema_adds_missing_columns():
    async def exercise():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            # 模拟旧版表结构（缺少 collection_mode 与 sentiment/importance/event_type/related_symbols）
            await conn.execute(
                text(
                    "CREATE TABLE news_intelligence_agents ("
                    "id VARCHAR(36) PRIMARY KEY, user_id VARCHAR(36) NOT NULL, name VARCHAR(100) NOT NULL, "
                    "sectors JSON NOT NULL, llm_model_id INTEGER, interval_minutes INTEGER NOT NULL DEFAULT 60, "
                    "max_items_per_batch INTEGER NOT NULL DEFAULT 10, temperature FLOAT NOT NULL DEFAULT 0.3, "
                    "status VARCHAR(20) NOT NULL DEFAULT 'stopped')"
                )
            )
            await conn.execute(
                text(
                    "CREATE TABLE news_intelligence_items ("
                    "id VARCHAR(36) PRIMARY KEY, agent_id VARCHAR(36) NOT NULL, title VARCHAR(500) NOT NULL, "
                    "summary TEXT, source_url VARCHAR(2000), source_name VARCHAR(200), "
                    "event_time DATETIME, ingested_at DATETIME NOT NULL, sort_time DATETIME NOT NULL, dedup_hash VARCHAR(64))"
                )
            )

        ok = await ensure_news_intelligence_schema(engine)
        assert ok is True

        async with engine.connect() as conn:
            a_cols = {row[1] for row in (await conn.execute(text("PRAGMA table_info(news_intelligence_agents)"))).fetchall()}
            i_cols = {row[1] for row in (await conn.execute(text("PRAGMA table_info(news_intelligence_items)"))).fetchall()}

        assert "collection_mode" in a_cols
        assert {"sentiment", "importance", "event_type", "related_symbols"}.issubset(i_cols)
        await engine.dispose()

    asyncio.run(exercise())


def test_api_only_and_api_hybrid_collection_with_filtering():
    async def exercise():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(
                lambda sync_conn: Base.metadata.create_all(
                    sync_conn,
                    tables=[NewsIntelligenceAgentModel.__table__, NewsIntelligenceItemModel.__table__],
                )
            )
        session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

        now_iso = datetime.now(timezone.utc).isoformat()
        mock_feed = {
            "fetched_at": now_iso,
            "sources_succeeded": ["华尔街见闻日历", "Odaily星球日报", "PANews"],
            "sources_failed": {},
            "items": [
                {
                    "title": "【宏观日历】美国 11月非农就业人口变动(万人)（2026-12-04 21:30 北京时间）",
                    "summary": "高危宏观事件（★★★）：将于 21:30 公布。预期: 9万人 前值: 16.5万人",
                    "sourceUrl": None,
                    "sourceName": "华尔街见闻日历",
                    "eventTime": now_iso,
                    "sentiment": "neutral",
                    "importance": 3,
                    "eventType": "macro_calendar",
                    "relatedSymbols": ["BTC", "ETH"],
                },
                {
                    "title": "贝莱德 IBIT 比特币现货 ETF 单日净流入 4.2 亿美元",
                    "summary": "机构买盘持续强劲",
                    "sourceUrl": "https://www.panewslab.com/zh/articledetails/test1.html",
                    "sourceName": "PANews",
                    "eventTime": now_iso,
                    "sentiment": "bullish",
                    "importance": 3,
                    "eventType": "news",
                    "relatedSymbols": ["BTC"],
                },
                {
                    "title": "某跨链桥疑似被黑客攻击，ETH 链上抛压上升",
                    "summary": "安全团队监控到大额异常转出",
                    "sourceUrl": "https://rss.odaily.news/test2",
                    "sourceName": "Odaily星球日报",
                    "eventTime": now_iso,
                    "sentiment": "bearish",
                    "importance": 3,
                    "eventType": "news",
                    "relatedSymbols": ["ETH"],
                },
            ],
        }

        # 1) 测试 api_only（无需 llm_model_id，零 Token 写入 + 过滤查询）
        async with session_factory() as session:
            agent_api_only = await crud.create_agent(
                session,
                user_id="u1",
                name="免Key纯API情报",
                sectors=["crypto", "macro_calendar"],
                llm_model_id=None,
                interval_minutes=30,
                max_items_per_batch=15,
                temperature=0.3,
                collection_mode="api_only",
                initial_status=NewsIntelligenceAgentStatus.RUNNING,
            )
            await session.commit()
            aid1 = agent_api_only.id

        with patch(
            "trader.playbook.live_news_fetcher.fetch_news_intelligence_feed",
            new=AsyncMock(return_value=mock_feed),
        ):
            async with session_factory() as session:
                inserted = await collect_one_agent(session, aid1, ignore_interval=True, ignore_running_check=True)
                await session.commit()
                assert inserted == 3

        async with session_factory() as session:
            bull_items, bull_total = await crud.list_items(session, aid1, sentiment="bullish")
            assert bull_total == 1
            assert "IBIT" in bull_items[0].title
            assert bull_items[0].related_symbols == ["BTC"]

            high_items, high_total = await crud.list_items(session, aid1, min_importance=3)
            assert high_total == 3

            cal_items, cal_total = await crud.list_items(session, aid1, event_type="macro_calendar")
            assert cal_total == 1
            assert "非农" in cal_items[0].title

        # 2) 测试 api_hybrid（真实 API 抓取 + 1 次普通 LLM 批量研判，且严格保留真实 URL）
        async with session_factory() as session:
            agent_hybrid = await crud.create_agent(
                session,
                user_id="u1",
                name="多源API+AI研判",
                sectors=["crypto", "macro_calendar"],
                llm_model_id=99,
                interval_minutes=60,
                max_items_per_batch=15,
                temperature=0.3,
                collection_mode="api_hybrid",
                initial_status=NewsIntelligenceAgentStatus.RUNNING,
            )
            await session.commit()
            aid2 = agent_hybrid.id

        class MockLLM:
            def invoke(self, prompt: str):
                assert "非农" in prompt
                return json.dumps([
                    {
                        "idx": 1,
                        "title": "贝莱德比特币现货ETF净流入4.2亿美元",
                        "summary": "机构持续净申购，对 BTC 短中期形成显著利多支撑。",
                        "sentiment": "bullish",
                        "importance": 3,
                        "relatedSymbols": ["BTC"],
                    }
                ], ensure_ascii=False)

        with (
            patch(
                "trader.playbook.live_news_fetcher.fetch_news_intelligence_feed",
                new=AsyncMock(return_value=mock_feed),
            ),
            patch(
                "app.v1.services.news_intelligence_collector.build_llm_for_news_agent",
                new=AsyncMock(return_value=(MockLLM(), None)),
            ),
        ):
            async with session_factory() as session:
                inserted2 = await collect_one_agent(session, aid2, ignore_interval=True, ignore_running_check=True)
                await session.commit()
                assert inserted2 == 3

        async with session_factory() as session:
            items2, _ = await crud.list_items(session, aid2, sentiment="bullish")
            assert len(items2) == 1
            # AI 润色了中文摘要，但严格保留了原始免 Key API 抓到的真实 URL！
            assert items2[0].source_url == "https://www.panewslab.com/zh/articledetails/test1.html"
            assert "显著利多支撑" in (items2[0].summary or "")

        await engine.dispose()

    asyncio.run(exercise())


def test_decoupled_playbook_news_bundle_reads_from_db_without_http():
    """阶段 C：验证交易 Agent 重估与宏观守望彻底解耦至「消息面分析」数据库与后台缓存，主链路零外部 HTTP 请求。"""
    from datetime import timedelta
    from app.v1.services.news_intelligence_service import (
        build_playbook_news_bundle_from_db,
        get_macro_calendar_events_for_trading,
    )

    async def exercise():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(
                lambda sync_conn: Base.metadata.create_all(
                    sync_conn,
                    tables=[NewsIntelligenceAgentModel.__table__, NewsIntelligenceItemModel.__table__],
                )
            )
        session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

        now_local = datetime.now()
        future_macro_local = now_local + timedelta(hours=3)
        async with session_factory() as session:
            agent = await crud.create_agent(
                session,
                user_id="u-decoupled",
                name="加密+宏观免Key采集",
                sectors=["crypto", "macro_calendar"],
                llm_model_id=None,
                interval_minutes=15,
                max_items_per_batch=15,
                temperature=0.3,
                collection_mode="api_only",
                initial_status=NewsIntelligenceAgentStatus.RUNNING,
            )
            await crud.create_item(
                session,
                agent_id=agent.id,
                title="以太坊质押退出队列暴增至 150 万枚，ETH 面临抛压考验",
                summary="链上退出队列为新增质押 3.3 倍，短中期构成明显压制。",
                source_url="https://example.com/eth-staking",
                source_name="Odaily星球日报",
                event_time=now_local - timedelta(minutes=20),
                ingested_at=now_local,
                sort_time=now_local - timedelta(minutes=20),
                dedup_hash="h1",
                sentiment="bearish",
                importance=3,
                event_type="news",
                related_symbols=["ETH"],
            )
            await crud.create_item(
                session,
                agent_id=agent.id,
                title="某小众 NFT 项目宣布推出新系列",
                summary="常规行业资讯",
                source_url="https://example.com/nft",
                source_name="PANews",
                event_time=now_local - timedelta(minutes=10),
                ingested_at=now_local,
                sort_time=now_local - timedelta(minutes=10),
                dedup_hash="h2",
                sentiment="neutral",
                importance=1,
                event_type="news",
                related_symbols=[],
            )
            await crud.create_item(
                session,
                agent_id=agent.id,
                title="【宏观日历】美国 11月 PPI 同比（2026-12-15 21:30 北京时间）",
                summary="高危宏观事件（★★★）：预期 6.2% 前值 6.5%",
                source_url=None,
                source_name="华尔街见闻日历",
                event_time=future_macro_local,
                ingested_at=now_local,
                sort_time=now_local,
                dedup_hash="h3",
                sentiment="neutral",
                importance=3,
                event_type="macro_calendar",
                related_symbols=["BTC", "ETH"],
            )
            await session.commit()

        # 严格禁止任何外部 HTTP 请求，验证纯 DB + 内存缓存路径
        with patch("httpx.AsyncClient", side_effect=AssertionError("交易决策主链路禁止发起外部 HTTP 抓取")):
            async with session_factory() as session:
                bundle = await build_playbook_news_bundle_from_db(
                    session,
                    user_id="u-decoupled",
                    symbols=["ETHUSDT"],
                    scope="tactical",
                )
                assert bundle["source_mode"] == "news_intelligence_db"
                assert len(bundle["items"]) == 2
                # ETH 3★ 重磅资讯被正确排在摘要与列表里
                assert any("以太坊质押退出" in it["title"] for it in bundle["items"])
                assert "以太坊质押退出" in bundle["digest_text"]
                assert "利空" in bundle["digest_text"]
                assert any("PPI" in ev["title"] for ev in bundle["macro_calendar"])

                macro_evs = await get_macro_calendar_events_for_trading(
                    session,
                    user_id="u-decoupled",
                )
                assert any("PPI" in ev["title"] for ev in macro_evs)

        await engine.dispose()

    asyncio.run(exercise())


def test_macro_calendar_dedup_country_fix_and_expired_actual_annotation():
    """验证宏观日历合并不重复、UK/EU 的 country_cn 纠偏，以及已过期缺 actual 事件显式标注。"""
    from datetime import timezone, timedelta
    from app.v1.services.news_intelligence_service import _merge_macro_calendar_events
    from trader.playbook.live_news_fetcher import format_macro_events_for_prompt
    from trader.playbook.schemas import MacroCalendarEvent

    ts_uk = int(datetime(2026, 12, 16, 7, 0, tzinfo=timezone.utc).timestamp())
    ts_eu = int(datetime(2026, 12, 16, 9, 0, tzinfo=timezone.utc).timestamp())

    # 模拟此前出现的重复槽位（缓存 ISO slot_key + DB unix ts slot_key）且 country_cn 缺失/错误
    merged = _merge_macro_calendar_events([
        {
            "event_id": "ff:UK:1797404400:56",
            "slot_key": "UK:2026-12-16T07:00Z",
            "title": "英国 CPI y/y",
            "country": "UK",
            "country_cn": "英国",
            "forecast": "3.7%",
            "previous": "3.6%",
            "actual": "",
            "foresight": "",
            "timestamp": ts_uk,
            "importance": 3,
            "is_tier1_crypto_event": True,
            "source": "ForexFactory",
        },
        {
            "event_id": "",
            "slot_key": f"UK:{ts_uk}",
            "title": "英国 CPI y/y",
            "country": "UK",
            "country_cn": "美国",  # 模拟旧脏数据
            "forecast": "",
            "previous": "",
            "actual": "",
            "foresight": "英国CPI预期3.7%高于前值3.6%",
            "timestamp": ts_uk,
            "importance": 3,
            "is_tier1_crypto_event": True,
            "source": "ForexFactory",
        },
        {
            "event_id": "wscn:1600061",
            "slot_key": "EU:2026-12-16T09:00Z",
            "title": "欧元区 12月制造业PMI初值",
            "country": "EU",
            "actual": "52.1",
            "forecast": "52.9",
            "previous": "53",
            "timestamp": ts_eu,
            "importance": 3,
            "is_tier1_crypto_event": True,
            "source": "华尔街见闻日历",
        },
        {
            "event_id": "",
            "slot_key": f"EU:{ts_eu}",
            "title": "欧元区 12月制造业PMI初值",
            "country": "EU",
            "country_cn": "美国",
            "foresight": "预期53与前值持平",
            "timestamp": ts_eu,
            "importance": 3,
            "is_tier1_crypto_event": True,
            "source": "华尔街见闻日历",
        },
    ])

    assert len(merged) == 2
    uk_ev = next(e for e in merged if e["country"] == "UK")
    eu_ev = next(e for e in merged if e["country"] == "EU")
    assert uk_ev["country_cn"] == "英国"
    assert uk_ev["forecast"] == "3.7%"
    assert "预期3.7%" in uk_ev["foresight"]
    assert uk_ev["slot_key"] == "UK:2026-12-16T07:00Z"
    assert eu_ev["country_cn"] == "欧元区"
    assert eu_ev["actual"] == "52.1"
    assert "预期53" in eu_ev["foresight"]

    # Schema 校验也自动修正 UK/EU 被漏填或错标为「美国」的情况
    validated = MacroCalendarEvent(title="英国 CPI y/y", country="UK", country_cn="美国")
    assert validated.country_cn == "英国"

    # 3 小时后的 prompt 格式化：英国 CPI 无 actual 时必须明确标注“已过公布时间(实际值暂缺)”
    now_utc = datetime(2026, 12, 16, 10, 18, tzinfo=timezone.utc)
    prompt_text = format_macro_events_for_prompt(merged, now=now_utc)
    assert "已过公布时间(实际值暂缺)" in prompt_text
    assert "严禁当作未公布" in prompt_text
    assert "公布值: 52.1" in prompt_text


def test_news_dedup_collapses_cross_source_reprints_and_same_urls():
    """验证资讯去重能折叠同 URL、同主题多源转载以及中英文跨语种重复稿件。"""
    from app.v1.services.news_intelligence_service import (
        _canonical_news_url,
        _extract_news_fingerprint,
        _is_duplicate_news_story,
    )

    stories = [
        (
            "https://www.odaily.news/zh-CN/newsflash/547354",
            "SEC放行WisdomTree传统与代币化ETF份额并行",
        ),
        (
            "https://cointelegraph.com/news/wisdomtree-gets-sec-no-action-letter-for-tokenized-etf-shares?utm_source=rss_feed",
            "WisdomTree获SEC代币化ETF份额监管豁免",
        ),
        (
            "https://www.panewslab.com/zh/articles/01a27a57-010e-70b1-80a9-2694f7b0df94",
            "SEC向WisdomTree发出无异议函，允许代币化ETF链上交易",
        ),
        (
            "https://www.panewslab.com/zh/articles/01a27a57-010e-70b1-80a9-2694f7b0df94?from=share",
            "SEC向WisdomTree发无异议函，放行代币化ETF链上交易",
        ),
        (
            "https://www.odaily.news/zh-CN/newsflash/547349",
            "CertiK：2026年加密安全损失达96.2亿美元",
        ),
        (
            "https://cointelegraph.com/news/crypto-hackers-shatter-theft-records-with-96b-haul-in-2026-certik",
            "2026年加密黑客盗损达96亿美元创纪录",
        ),
        (
            "https://www.odaily.news/zh-CN/newsflash/547267",
            "标普维持USDT最低稳定性评分，超额储备或缩水76%",
        ),
    ]

    picked_urls = set()
    picked_fps = []
    kept_titles = []
    for url, title in stories:
        cu = _canonical_news_url(url)
        fp = _extract_news_fingerprint(title)
        if _is_duplicate_news_story(cu, fp, picked_urls, picked_fps):
            continue
        if cu:
            picked_urls.add(cu)
        picked_fps.append(fp)
        kept_titles.append(title)

    # 4 条 WisdomTree + 2 条 CertiK + 1 条标普 USDT => 折叠为 3 条独立主题
    assert len(kept_titles) == 3
    assert any("WisdomTree" in t for t in kept_titles)
    assert any("96" in t for t in kept_titles)
    assert any("USDT" in t for t in kept_titles)


def test_multi_tf_context_includes_1d_1w_and_live_ema_deviation():
    """验证多周期拉取包含 1d/1w 且 market_overview 用实时现价计算均线偏离度与 EMA200。"""
    from types import SimpleNamespace
    from app.v1.services.live_trading_executor import LiveTradingExecutor
    from trader.playbook.market_overview import build_multi_tf_market_overview

    dummy_exec = object.__new__(LiveTradingExecutor)
    dummy_exec.agent = SimpleNamespace(strategy_config={"interval": "15m"})
    tfs = dummy_exec._context_timeframes("15m")
    assert "15m" in tfs and "1h" in tfs and "4h" in tfs
    assert "1d" in tfs and "1w" in tfs

    # 构造 210 根 4H 模拟 K 线（最后一根收盘 1395，但实时现价已跌至 1369）
    bars_4h = [
        {"o": 1420.0, "h": 1430.0, "l": 1410.0, "c": 1420.0, "v": 1000.0}
        for _ in range(209)
    ] + [{"o": 1415.0, "h": 1416.0, "l": 1390.0, "c": 1395.0, "v": 2000.0}]

    snap = SimpleNamespace(
        prices={"ETHUSDT": 1369.0},
        klines={"ETHUSDT": bars_4h[-20:]},
        multi_tf_klines={"ETHUSDT": {"4h": bars_4h}},
    )
    ov = build_multi_tf_market_overview(snap, ["ETHUSDT"])
    tf4h = ov["ETHUSDT"]["timeframes"]["4h"]
    assert tf4h["ema200"] is not None
    assert tf4h["rsi6"] is not None
    assert tf4h["price_vs_ema200_pct"] is not None
    # 现价 1369 相比 ema20 (~1417.6) 偏离应约为 -3.4%，绝不是按旧收盘价 1395 算出的 -1.6%
    assert tf4h["price_vs_ema20_pct"] < -3.0


def test_okx_derivatives_summary_parsing_and_market_overview_injection():
    """验证 OKX 免 Key 衍生品数据解析（含 [ts, sellVol, buyVol] 方向、OI/多空比/强平簇）与盘面摘要注入。"""
    from types import SimpleNamespace
    from trader.playbook.derivatives_fetcher import (
        assemble_symbol_derivatives_summary,
        clear_derivatives_cache,
        fetch_okx_derivatives_context,
    )
    from trader.playbook.market_overview import build_multi_tf_market_overview

    now_ms = 1797836200000
    # 模拟 25 小时降序 OI 序列：[ts, oi_usd, vol_usd]
    oi_series = [[str(now_ms - i * 3600 * 1000), str(1_100_000_000 - i * 10_000_000), "200000000"] for i in range(25)]
    retail_ls = [[str(now_ms - i * 3600 * 1000), str(2.40 - i * 0.05)] for i in range(6)]
    top_ls = [[str(now_ms - i * 3600 * 1000), str(1.80 + i * 0.02)] for i in range(6)]
    # 官方字段顺序：[ts, sellVol, buyVol] -> 买量 160M > 卖量 100M，主动买盘占比应为 61.5%
    taker_rows = [[str(now_ms - i * 3600 * 1000), "100000000", "160000000"] for i in range(24)]
    liq_rows = [{
        "details": [
            {"bkPx": "1524.0", "posSide": "short", "ts": str(now_ms - 60_000)},
            {"bkPx": "1525.5", "posSide": "short", "ts": str(now_ms - 120_000)},
            {"bkPx": "1526.0", "posSide": "short", "ts": str(now_ms - 180_000)},
            {"bkPx": "1524.8", "posSide": "short", "ts": str(now_ms - 240_000)},
            {"bkPx": "1525.2", "posSide": "short", "ts": str(now_ms - 300_000)},
            {"bkPx": "1517.0", "posSide": "long", "ts": str(now_ms - 360_000)},
        ]
    }]

    summary = assemble_symbol_derivatives_summary(
        funding_rows=[{"fundingRate": "-0.0002", "premium": "-0.0004"}],
        oi_rows=[{"oiUsd": "1061546946.1", "oiCcy": "699135.88"}],
        oi_series=oi_series,
        retail_ls_rows=retail_ls,
        top_ls_rows=top_ls,
        taker_rows=taker_rows,
        liq_rows=liq_rows,
        now_ms=now_ms,
    )

    assert summary["funding_rate_pct"] == -0.02
    assert summary["oi_usd_m"] == 1061.55
    assert summary["oi_4h_change_pct"] > 3.0
    assert summary["retail_ls_ratio"] == 2.4
    assert summary["top_trader_ls_ratio"] == 1.8
    assert summary["smart_vs_retail_divergence"] == -0.6
    # 验证 sellVol / buyVol 没有搞反：buy=160M, sell=100M -> buy_ratio=61.5%, net=+60M/h
    assert summary["taker_1h_buy_ratio_pct"] == 61.5
    assert summary["taker_4h_net_usd_m"] == 240.0
    assert summary["recent_4h_liq_short_count"] == 5
    assert summary["recent_4h_liq_short_zone"] == [1524.0, 1526.0]
    assert any("负费率" in s for s in summary["signals"])
    assert any("主动买盘占优" in s for s in summary["signals"])
    assert any("空头强平密集" in s for s in summary["signals"])

    # 验证 build_multi_tf_market_overview 正确挂载 derivatives 字段
    snap = SimpleNamespace(
        prices={"ETHUSDT": 1520.0},
        klines={"ETHUSDT": [{"o": 1515.0, "h": 1525.0, "l": 1510.0, "c": 1520.0, "v": 100.0}] * 25},
        multi_tf_klines={},
        derivatives_context={"ETHUSDT": summary},
    )
    ov = build_multi_tf_market_overview(snap, ["ETHUSDT"])
    assert ov["ETHUSDT"]["derivatives"]["funding_rate_pct"] == -0.02
    assert ov["ETHUSDT"]["derivatives"]["taker_4h_buy_ratio_pct"] == 61.5

    # 验证异常时严格 fail-open（绝不抛异常阻塞实盘快照）
    clear_derivatives_cache()
    with patch("httpx.AsyncClient.get", side_effect=RuntimeError("network down")):
        res = asyncio.run(fetch_okx_derivatives_context(["ETHUSDT"]))
        assert res == {}
