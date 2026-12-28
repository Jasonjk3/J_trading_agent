"""深度研判（Deep Research）后端完整回归测试。"""
import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from app.v1 import v1_router
from app.v1.api.deep_research_api import router as deep_research_router
from app.v1.schemas.deep_research_schema import CreateDeepResearchRequest
from app.v1.services.deep_research_data import (
    analyze_timeframe_bars,
    build_derivatives_sentiment,
    compute_overall_bias_from_timeframes,
    compute_quantitative_key_levels,
    fetch_relevant_news_items,
    normalize_research_symbol,
)
from app.v1.services.deep_research_pipeline import (
    _format_empty_llm_error,
    merge_and_validate_strategist_output,
    parse_json_payload,
    run_deep_research_llm_pipeline,
)
from app.v1.services.deep_research_service import DeepResearchService
from core.infrastructure.database.schema_compatibility import ensure_deep_research_schema
from core.llm.base.base_llm import (
    extract_chat_completion_content,
    record_chat_completion_diagnostics,
)
from models.inner_models.base import Base
from models.inner_models.deep_research_model import DeepResearchReportModel
from models.inner_models.news_intelligence_model import (
    NewsIntelligenceAgentModel,
    NewsIntelligenceAgentStatus,
    NewsIntelligenceItemModel,
)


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


class _FakeAsyncDb:
    def __init__(self, session_factory):
        self._session_factory = session_factory

    @asynccontextmanager
    async def get_session(self):
        raw = self._session_factory()
        try:
            yield _SyncToAsyncSession(raw)
        finally:
            raw.close()


def _make_trend_bars(start_price: float = 90000.0, step: float = 120.0, count: int = 80):
    base = datetime(2026, 11, 1, 0, 0, 0)
    bars = []
    px = start_price
    for i in range(count):
        open_px = px
        close_px = px + step + ((-40.0) if i % 4 == 0 else 25.0)
        high_px = max(open_px, close_px) + abs(step) * 0.6
        low_px = min(open_px, close_px) - abs(step) * 0.5
        bars.append(
            {
                "time": (base + timedelta(hours=4 * i)).isoformat(),
                "open": round(open_px, 2),
                "high": round(high_px, 2),
                "low": round(low_px, 2),
                "close": round(close_px, 2),
                "volume": 1200.0 + (i % 7) * 180.0,
            }
        )
        px = close_px
    return bars


class _FakeOkxClient:
    def __init__(self, live_price: float = 97200.0):
        self.live_price = live_price

    async def get_ticker(self, inst_id: str, timeout=None):
        return {
            "instId": inst_id,
            "last": str(self.live_price),
            "open24h": "95000",
            "high24h": "98100",
            "low24h": "94300",
            "volCcy24h": "25000",
        }

    async def get_candlesticks(self, inst_id: str, bar: str, limit: int = 220):
        return _make_trend_bars(start_price=89000.0, step=105.0, count=90)

    async def get_funding_rate(self, inst_id: str):
        return {"fundingRate": "0.00012"}

    async def get_open_interest(self, inst_id: str):
        return {"oiUsd": "18500000000", "oiCcy": "190000"}

    async def get_oi_volume_history(self, ccy: str, period: str = "1H"):
        rows = [["1700000000000", "18500000000", "1000"]]
        for _ in range(25):
            rows.append(["1699900000000", "17600000000", "900"])
        return rows

    async def get_long_short_ratio(self, ccy: str, period: str = "1H"):
        return [["1700000000000", "1.22"]]

    async def get_orderbook(self, inst_id: str, sz: int = 20):
        return {
            "bids": [["97190", "12.5"], ["97180", "18.0"]],
            "asks": [["97210", "10.0"], ["97220", "11.5"]],
        }

    async def get_index_ticker(self, index_id: str):
        return {"idxPx": "97050"}


class _FakeLLM:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []

    async def ainvoke(self, prompt: str):
        self.calls.append(prompt)
        if not self._responses:
            return "{}"
        return self._responses.pop(0)


def test_deep_research_routes_registered():
    paths = {route.path for route in deep_research_router.routes}
    assert "/deep-research" in paths
    assert "/deep-research/{report_id}" in paths

    app = FastAPI()
    app.include_router(v1_router)
    openapi_paths = set(app.openapi()["paths"].keys())
    assert "/v1/deep-research" in openapi_paths
    assert "/v1/deep-research/{report_id}" in openapi_paths


def test_schema_and_symbol_normalization():
    req = CreateDeepResearchRequest(
        symbol=" btc-usdt-swap ",
        mode="deep",
        newsAgentIds=[" a1 ", "a1", "", "b2"],
        customContext="  CPI 今晚公布  ",
        asyncRun=True,
    )
    assert req.symbol == "BTC-USDT-SWAP"
    assert req.newsAgentIds == ["a1", "b2"]
    assert req.customContext == "CPI 今晚公布"
    assert req.asyncRun is True

    with pytest.raises(ValidationError):
        CreateDeepResearchRequest(symbol="BTC-USDT", mode="invalid_mode")

    assert normalize_research_symbol("BTC-USDT-SWAP") == ("BTC-USDT-SWAP", "SWAP", "BTC")
    assert normalize_research_symbol("btcusdt") == ("BTC-USDT", "SPOT", "BTC")
    assert normalize_research_symbol("eth") == ("ETH-USDT-SWAP", "SWAP", "ETH")
    assert normalize_research_symbol("SOL/USDT") == ("SOL-USDT", "SPOT", "SOL")
    assert normalize_research_symbol("BTCUSDT-SWAP") == ("BTC-USDT-SWAP", "SWAP", "BTC")


def test_indicators_derivatives_and_json_parsing():
    bars = _make_trend_bars(start_price=88000.0, step=110.0, count=90)
    tf_item, extra = analyze_timeframe_bars("4h", bars)
    assert tf_item["timeframe"] == "4h"
    assert tf_item["bias"] in ("bullish", "strong_bullish")
    assert 0.0 <= tf_item["rsi14"] <= 100.0
    assert tf_item["atrPct"] > 0
    assert extra["ema20"] > extra["ema50"]

    overall_bias, conf = compute_overall_bias_from_timeframes([tf_item])
    assert overall_bias in ("bullish", "strong_bullish")
    assert 40 <= conf <= 90

    levels = compute_quantitative_key_levels(
        bars[-1]["close"],
        {"1d": bars, "4h": bars, "1h": bars, "15m": bars},
        overall_bias,
    )
    assert len(levels["strongResistance"]) == 2
    assert len(levels["strongSupport"]) == 2
    assert levels["pivotPrice"] > 0
    assert levels["invalidationPrice"] > 0

    deriv = build_derivatives_sentiment(
        funding_raw={"fundingRate": "0.0003"},
        oi_raw={"oiUsd": "12000000000"},
        oi_history=[["1", "12000000000", "0"], ["2", "11000000000", "0"]],
        ls_history=[["1", "1.5"]],
        orderbook_raw={"bids": [["100", "60"]], "asks": [["101", "40"]]},
        index_raw={"idxPx": "99.8"},
        current_price=100.0,
    )
    assert deriv is not None
    assert deriv["fundingState"] == "overheated"
    assert deriv["longAccountPct"] == 60.0
    assert deriv["shortAccountPct"] == 40.0
    assert deriv["orderbookBidPct"] > 50.0
    assert deriv["openInterestChange24hPct"] > 0

    parsed = parse_json_payload('<think>reasoning...</think>\n```json\n{"overallBias": "bullish", "confidence": 81,}\n```')
    assert parsed == {"overallBias": "bullish", "confidence": 81}


def test_strategist_merge_normalizes_probabilities_and_guards_prices():
    bars = _make_trend_bars(start_price=92000.0, step=80.0, count=70)
    tf_item, _ = analyze_timeframe_bars("4h", bars)
    price = bars[-1]["close"]
    snapshot = {
        "symbol": "BTC-USDT-SWAP",
        "instType": "SWAP",
        "priceAtAnalysis": price,
        "currentPrice": price,
        "change24hPct": 2.4,
        "timeframes": [tf_item],
        "derivatives": None,
        "baseOverallBias": "bullish",
        "baseConfidence": 74,
        "quantitativeKeyLevels": compute_quantitative_key_levels(price, {"4h": bars}, "bullish"),
    }
    raw_llm = {
        "overallBias": "bullish",
        "confidence": 82,
        "executiveSummary": "测试总结结论",
        "keyLevels": {
            "strongResistance": [99999999, price * 1.03],  # 离谱价位会被自动剔除
            "pivotPrice": -10,  # 非法负值回退量化分水岭
            "strongSupport": [price * 0.97],
        },
        "scenarios": [
            {"key": "base", "title": "基准", "probability": 60, "targetRange": "98000~100000"},
            {"key": "bull", "title": "乐观", "probability": 30, "targetRange": "102000"},
            {"key": "bear", "title": "风险", "probability": 30, "targetRange": "93000"},
        ],
        "reportMd": "## 一、结论\n" + ("有效深度研判报告正文内容。" * 12),
    }
    merged = merge_and_validate_strategist_output(
        parsed=raw_llm,
        snapshot=snapshot,
        news_items=[],
        mode="deep",
        model_name="DeepSeek-R1",
    )
    assert sum(s["probability"] for s in merged["structured"]["scenarios"]) == 100
    assert merged["structured"]["keyLevels"]["pivotPrice"] == snapshot["quantitativeKeyLevels"]["pivotPrice"]
    assert all(p < price * 1.85 for p in merged["structured"]["keyLevels"]["strongResistance"])


def test_chat_completion_content_extraction_and_thinking_diagnostics():
    # 1. content 为 None 时安全返回空串，同时提取 reasoning_content
    content, reasoning = extract_chat_completion_content(
        {
            "choices": [
                {
                    "finish_reason": "length",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "reasoning_content": "thinking step 1...",
                    },
                }
            ]
        }
    )
    assert content == ""
    assert reasoning == "thinking step 1..."

    # 2. content 为多段 block 列表时跳过 thinking 块并拼接 text
    content2, _ = extract_chat_completion_content(
        {
            "choices": [
                {
                    "message": {
                        "content": [
                            {"type": "thinking", "text": "hidden"},
                            {"type": "text", "text": '{"overallBias": "bullish"}'},
                        ]
                    }
                }
            ]
        }
    )
    assert content2 == '{"overallBias": "bullish"}'

    # 3. 思考模型耗尽输出 Token 时的诊断文案清晰可读
    dummy_llm = _FakeLLM([])
    record_chat_completion_diagnostics(
        dummy_llm,
        {
            "finish_reason": "length",
            "reasoning_content_length": 4096,
            "request_max_tokens": 4096,
        },
        reasoning_fallback="long thinking...",
    )
    err_msg = _format_empty_llm_error(dummy_llm, "首席策略师")
    assert "最大输出 Token" in err_msg
    assert "4096" in err_msg

    # 4. compact 模式省略 reportMd 时自动基于结构化结果渲染完整 Markdown
    bars = _make_trend_bars(start_price=92000.0, step=80.0, count=70)
    tf_item, _ = analyze_timeframe_bars("4h", bars)
    price = bars[-1]["close"]
    snapshot = {
        "symbol": "BTC-USDT-SWAP",
        "instType": "SWAP",
        "priceAtAnalysis": price,
        "currentPrice": price,
        "change24hPct": 2.4,
        "timeframes": [tf_item],
        "derivatives": None,
        "baseOverallBias": "bullish",
        "baseConfidence": 74,
        "quantitativeKeyLevels": compute_quantitative_key_levels(price, {"4h": bars}, "bullish"),
    }
    merged = merge_and_validate_strategist_output(
        parsed={"overallBias": "bullish", "confidence": 83, "executiveSummary": "紧凑模式专属结论"},
        snapshot=snapshot,
        news_items=[],
        mode="deep",
        model_name="deepseek-flash",
    )
    assert "紧凑模式专属结论" in merged["reportMd"]
    assert "83%" in merged["reportMd"]


def test_end_to_end_service_sync_async_news_and_crud():
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(
        engine,
        tables=[
            NewsIntelligenceAgentModel.__table__,
            NewsIntelligenceItemModel.__table__,
        ],
    )
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

    async def _run():
        # 1. 验证幂等建表兼容函数
        ok = await ensure_deep_research_schema(_SyncToAsyncEngine(engine))
        assert ok is True
        assert "deep_research_reports" in inspect(engine).get_table_names()

        raw_session = SessionLocal()
        session = _SyncToAsyncSession(raw_session)
        try:
            # 2. 预置本地消息面任务与资讯
            now = datetime.now()
            agent = NewsIntelligenceAgentModel(
                id="news-agent-1",
                user_id="user-1",
                name="加密宏观情报",
                sectors=["crypto", "macro"],
                symbol_codes="BTC,ETH",
                llm_model_id=1,
                interval_minutes=60,
                max_items_per_batch=10,
                temperature=0.3,
                status=NewsIntelligenceAgentStatus.RUNNING,
                created_at=now,
                updated_at=now,
            )
            item = NewsIntelligenceItemModel(
                id="news-item-1",
                agent_id="news-agent-1",
                title="美国 BTC 现货 ETF 单日净流入 4.5 亿美元",
                summary="机构资金连续申购支撑比特币价格突破关键阻力。",
                source_name="Bloomberg",
                event_time=now - timedelta(hours=2),
                ingested_at=now - timedelta(hours=1),
                sort_time=now - timedelta(hours=2),
            )
            stale_item = NewsIntelligenceItemModel(
                id="news-item-stale-oct",
                agent_id="news-agent-1",
                title="比特币盘中跌破 8.3 万美元（50 天前陈旧历史新闻）",
                summary="两个月前的历史行情旧闻，绝不应混入当前研判。",
                source_name="财经早餐 2026.10.08",
                event_time=now - timedelta(days=50),
                ingested_at=now - timedelta(days=50),
                sort_time=now - timedelta(days=50),
            )
            session.add_all([agent, item, stale_item])
            await session.commit()

            matched_news = await fetch_relevant_news_items(
                session=session,
                user_id="user-1",
                base_ccy="BTC",
                news_agent_ids=["news-agent-1"],
                custom_context="重点关注今晚美联储会议纪要",
            )
            assert len(matched_news) == 2
            assert matched_news[0]["category"] == "user_note"
            assert matched_news[1]["id"] == "news-item-1"
            assert all(n["id"] != "news-item-stale-oct" for n in matched_news)

            # 仅剩过期旧闻时也必须返回空（绝不回捞过期旧闻）
            await session.delete(item)
            await session.commit()
            stale_only = await fetch_relevant_news_items(
                session=session,
                user_id="user-1",
                base_ccy="BTC",
                news_agent_ids=["news-agent-1"],
            )
            assert stale_only == []
            session.add(
                NewsIntelligenceItemModel(
                    id="news-item-1",
                    agent_id="news-agent-1",
                    title="美国 BTC 现货 ETF 单日净流入 4.5 亿美元",
                    summary="机构资金连续申购支撑比特币价格突破关键阻力。",
                    source_name="Bloomberg",
                    event_time=now - timedelta(hours=2),
                    ingested_at=now - timedelta(hours=1),
                    sort_time=now - timedelta(hours=2),
                )
            )
            await session.commit()

            # 3. 同步执行 deep 模式（多头 + 空头 + 首席策略师 = 3 次 LLM 调用）
            bull_json = json.dumps(
                {
                    "bullThesis": "多周期均线多头共振且 ETF 持续净流入",
                    "bullArguments": [
                        {
                            "title": "日线与4H多头共振",
                            "detail": "EMA20 > EMA50 稳定发散，回踩承接强劲。",
                            "dimension": "technical",
                            "weight": "high",
                        }
                    ],
                },
                ensure_ascii=False,
            )
            bear_json = json.dumps(
                {
                    "bearThesis": "上方阻力密集且宏观事件窗口临近",
                    "bearArguments": [
                        {
                            "title": "阻力区存在获利回吐压力",
                            "detail": "短线偏离均线后追高盈亏比偏低。",
                            "dimension": "technical",
                            "weight": "medium",
                        }
                    ],
                },
                ensure_ascii=False,
            )
            chief_json = json.dumps(
                {
                    "overallBias": "bullish",
                    "confidence": 80,
                    "executiveSummary": "BTC-USDT-SWAP 多周期偏多共振，结合 ETF 净流入维持逢低布局思路。",
                    "horizons": [
                        {
                            "horizon": "short",
                            "label": "短期走势",
                            "window": "24h ~ 72h",
                            "bias": "bullish",
                            "headline": "回踩蓄势后冲击上方阻力",
                            "coreDrivers": ["4H 多头排列", "ETF 净流入"],
                            "keyWatch": "关注 98,000 放量突破",
                        },
                        {
                            "horizon": "medium",
                            "label": "中期波段",
                            "window": "1 ~ 2 周",
                            "bias": "strong_bullish",
                            "headline": "趋势延续看高一线",
                            "coreDrivers": ["OI 健康抬升"],
                            "keyWatch": "资金费率是否过热",
                        },
                        {
                            "horizon": "macro",
                            "label": "宏观视角",
                            "window": "1 ~ 3 个月",
                            "bias": "bullish",
                            "headline": "流动性宽松周期利好主流资产",
                            "coreDrivers": ["降息预期"],
                            "keyWatch": "美联储议息表态",
                        },
                    ],
                    "keyLevels": {
                        "strongResistance": [98800, 101500],
                        "pivotPrice": 96500,
                        "strongSupport": [94800, 92600],
                        "watchZone": [95200, 96200],
                        "invalidationPrice": 93800,
                    },
                    "bullArguments": [
                        {
                            "title": "多周期共振向上",
                            "detail": "日线与4H结构稳健。",
                            "dimension": "technical",
                            "weight": "high",
                        }
                    ],
                    "bearArguments": [
                        {
                            "title": "事件窗口前去杠杆风险",
                            "detail": "会议纪要公布前易出现双边插针。",
                            "dimension": "macro",
                            "weight": "medium",
                        }
                    ],
                    "scenarios": [
                        {
                            "key": "base",
                            "title": "基准情景 · 回踩蓄势上行",
                            "probability": 55,
                            "triggerCondition": "回踩 95,500 企稳",
                            "pathDescription": "消化短线浮筹后测试 98,800。",
                            "targetRange": "98,500 ~ 101,000",
                            "invalidation": "4H 跌破 93,800",
                        },
                        {
                            "key": "bull",
                            "title": "乐观突破 · 放量站稳十万",
                            "probability": 25,
                            "triggerCondition": "放量站稳 98,800",
                            "pathDescription": "空头回补加速上冲。",
                            "targetRange": "101,500 ~ 104,000",
                            "invalidation": "快速跌回 97,000 下方",
                        },
                        {
                            "key": "bear",
                            "title": "风险失效 · 跌破支撑回撤",
                            "probability": 20,
                            "triggerCondition": "放量跌破 93,800",
                            "pathDescription": "触发止损回测 92,000。",
                            "targetRange": "91,500 ~ 93,000",
                            "invalidation": "重新站上 96,500",
                        },
                    ],
                    "riskWarnings": ["控制合约杠杆 <= 3x"],
                    "actionableChecklist": ["回踩观察区分批介入", "严格执行 93,800 失效止损"],
                    "newsAssessments": [
                        {
                            "id": "news-item-1",
                            "impact": "bullish",
                            "importance": "high",
                            "category": "symbol",
                            "impactNote": "现货 ETF 持续净申购直接抬升现货承接力。",
                        }
                    ],
                    "reportMd": "## 一、核心研判结论\nBTC-USDT-SWAP 多周期看多，严格执行风控纪律。\n\n" + ("研报正文细节。" * 20),
                },
                ensure_ascii=False,
            )

            fake_llm = _FakeLLM([bull_json, bear_json, chief_json])
            service = DeepResearchService(okx_client=_FakeOkxClient(live_price=97200.0))

            with patch(
                "app.v1.services.deep_research_service.resolve_default_llm",
                new=AsyncMock(return_value=(fake_llm, None, "DeepSeek-R1")),
            ):
                created = await service.create_and_run(
                    session=session,
                    user_id="user-1",
                    symbol="BTC-USDT-SWAP",
                    mode="deep",
                    news_agent_ids=["news-agent-1"],
                    custom_context="重点关注今晚美联储会议纪要",
                    async_run=False,
                )

            assert len(fake_llm.calls) == 3
            assert created["status"] == "completed"
            assert created["progressPercent"] == 100
            assert created["symbol"] == "BTC-USDT-SWAP"
            assert created["instType"] == "SWAP"
            assert created["overallBias"] == "bullish"
            assert created["confidence"] == 80
            assert created["derivatives"] is not None
            assert len(created["timeframes"]) == 4
            assert len(created["klineSeries"]["4h"]) == 64
            assert created["newsItems"][1]["impactNote"] == "现货 ETF 持续净申购直接抬升现货承接力。"

            # 4. 列表查询与用户隔离
            listed = await service.list_reports(session=session, user_id="user-1", symbol="btc")
            assert listed["total"] == 1
            assert listed["list"][0]["id"] == created["id"]

            other_listed = await service.list_reports(session=session, user_id="user-2")
            assert other_listed["total"] == 0

            # 5. 详情查询（含现价复验刷新）
            service._okx_client.live_price = 98150.0
            detail = await service.get_report_detail(
                session=session,
                user_id="user-1",
                report_id=created["id"],
                refresh_live_price=True,
            )
            assert detail is not None
            assert detail["currentPrice"] == 98150.0
            assert detail["priceAtAnalysis"] == 97200.0

            # 跨用户不可读取详情
            assert await service.get_report_detail(session=session, user_id="user-2", report_id=created["id"]) is None

            # 6. 异步后台模式（standard 模式 = 1 次 LLM 调用）
            fake_db = _FakeAsyncDb(SessionLocal)
            std_llm = _FakeLLM([chief_json])
            with patch(
                "app.v1.services.deep_research_service.resolve_default_llm",
                new=AsyncMock(return_value=(std_llm, None, "Qwen-Plus")),
            ):
                running_doc = await service.create_and_run(
                    session=session,
                    user_id="user-1",
                    symbol="ETH-USDT",
                    mode="standard",
                    async_run=True,
                    db=fake_db,
                )
            assert running_doc["status"] == "running"
            assert running_doc["instType"] == "SPOT"

            # 等待后台任务结束
            for _ in range(50):
                polled = await service.get_report_detail(
                    session=session,
                    user_id="user-1",
                    report_id=running_doc["id"],
                    refresh_live_price=False,
                )
                if polled and polled["status"] in ("completed", "failed"):
                    break
                await asyncio.sleep(0.05)

            assert polled is not None
            assert polled["status"] == "completed"
            assert polled["derivatives"] is None
            assert len(std_llm.calls) == 1

            # 7. 删除接口与权限校验
            assert await service.delete_report(session=session, user_id="user-2", report_id=created["id"]) is False
            assert await service.delete_report(session=session, user_id="user-1", report_id=created["id"]) is True
            assert await service.get_report_detail(session=session, user_id="user-1", report_id=created["id"]) is None
        finally:
            raw_session.close()

    asyncio.run(_run())
