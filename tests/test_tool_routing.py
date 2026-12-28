import asyncio
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import update

from agent_applications.conversation_agents.intelligent_assistant_agent import IntelligentAssistantAgent
from app.v1.schemas.chat_schema import ChatRequest
from app.v1.services.agent_conversation_service import conversation_tools
from app.v1.services.quant_tool_registry import (
    QUANT_TOOL_GROUPS,
    TOOLSET_VERSION_FLAT,
    TOOLSET_VERSION_ROUTED,
    quant_tool_router,
    summarize_tool_groups,
)
from core.agent_runtime.contracts import AgentRequest, ExecutionContext, PrincipalSnapshot
from core.agent_runtime.facade import AgentRuntimeFacade
from core.agent_runtime.llm_contracts import LLMMessage, LLMResponse, LLMUsage, ToolCall
from core.agent_runtime.provider import ExistingLLMProvider
from core.agent_runtime.settings import ConversationRuntimeSettings
from core.agent_runtime.tool_routing import ACTIVATE_TOOL_GROUPS_NAME, ToolGroup, ToolRouter
from core.agent_runtime.tools import ConversationTool, ToolGateway
from models.inner_models.conversation_run_model import ConversationRunModel
from models.inner_models.user_model import UserRole
from test_conversation_runs import setup


class ScriptedProvider:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    async def complete(self, messages, **kwargs):
        self.requests.append((list(messages), kwargs))
        return self.responses.pop(0)


def llm_reply(text="", calls=(), tokens=12):
    return LLMResponse(text, "test", tool_calls=tuple(calls), usage=LLMUsage(6, tokens - 6, tokens))


def make_tool(name, *, group="core", always_expose=False, side_effect="none", callback=None):
    async def default(**kwargs):
        return {"tool": name, "args": kwargs}

    return ConversationTool(
        name=name,
        description=f"{name} description",
        parameters={"type": "object", "properties": {}, "additionalProperties": False},
        callback=callback or default,
        group=group,
        always_expose=always_expose,
        side_effect=side_effect,
    )


def test_all_quant_tools_belong_to_declared_groups_and_respect_admin_boundary():
    declared = {group.name for group in QUANT_TOOL_GROUPS}
    regular_tools = conversation_tools("owner", object(), is_admin=False)
    admin_tools = conversation_tools("owner", object(), is_admin=True)

    assert len(regular_tools) == 56
    assert len(admin_tools) == 58
    assert all(tool.group in declared for tool in admin_tools)

    regular_groups = summarize_tool_groups(regular_tools)
    admin_groups = summarize_tool_groups(admin_tools)
    assert "monitor" not in {g["name"] for g in regular_groups}
    assert "monitor" in {g["name"] for g in admin_groups}
    assert sum(g["tool_count"] for g in regular_groups) == 56
    assert sum(g["tool_count"] for g in admin_groups) == 58
    public_names = {tool.name for tool in conversation_tools("owner", None)}
    assert {"macro_economic_calendar", "market_fear_greed_index", "live_market_news"} <= public_names
    assert not {"playbook_latest", "playbook_directives", "playbook_lessons"} & public_names


@pytest.mark.parametrize(
    "message,expected_group",
    [
        ("帮我查一下 BTC-USDT 4小时 RSI 和盘口深度", "market"),
        ("看看我实盘账户的持仓和敞口风险", "account"),
        ("对比我最近两个回测的最大回撤", "backtest"),
        ("查询模拟盘持仓和最近成交", "paper"),
        ("我的交易Agent为什么进入冷却了，帮我诊断", "trading_agent"),
        ("看看我最新的 CIO Playbook 作战剧本和行动计划", "playbook"),
        ("查看投委会人工指令和经验库投资纪律", "playbook"),
        ("查询最近的平仓复盘报告", "playbook"),
        ("查一下最近采集的宏观新闻资讯", "news"),
        ("今晚美国CPI和非农数据什么时候公布", "news"),
        ("现在加密市场恐慌贪婪指数是多少", "news"),
        ("今天币圈有什么突发快讯", "news"),
        ("统计我最近7天的LLM token费用消耗", "usage"),
        ("读取我之前生成的技术分析报告", "research"),
    ],
)
def test_deterministic_router_selects_matching_domain_group(message, expected_group):
    router = quant_tool_router()
    regular_groups = {tool.group for tool in conversation_tools("owner", object(), is_admin=False)}
    routed = router.route(message, available_groups=regular_groups, max_groups=3)
    assert "core" in routed
    assert expected_group in routed
    assert "monitor" not in routed


def test_router_generic_greeting_history_carryover_and_max_groups_cap():
    router = quant_tool_router()
    regular_groups = {tool.group for tool in conversation_tools("owner", object(), is_admin=False)}
    admin_groups = {tool.group for tool in conversation_tools("owner", object(), is_admin=True)}

    # Generic message only keeps core active; no unnecessary domain expansion.
    assert router.route("你好，介绍一下你能做什么", available_groups=regular_groups) == ("core",)

    # Follow-up message without domain keywords inherits recent user turn domain.
    history = [
        LLMMessage("user", "帮我查一下我最近的回测列表"),
        LLMMessage("assistant", "你有3个回测记录。"),
    ]
    assert "backtest" in router.route("按最大亏损排前5笔", history=history, available_groups=regular_groups)

    # Admin query activates monitor only when monitor is in available_groups.
    assert "monitor" in router.route("查看行情监控任务和告警推送", available_groups=admin_groups)
    assert "monitor" not in router.route("查看行情监控任务和告警推送", available_groups=regular_groups)

    # Multi-domain query is bounded by max_groups (excluding always_active core).
    broad = router.route(
        "查BTC行情、实盘账户持仓、回测回撤、模拟盘成交、交易Agent诊断、新闻资讯、token费用",
        available_groups=regular_groups,
        max_groups=2,
    )
    non_core = [g for g in broad if g != "core"]
    assert len(non_core) == 2


def test_progressive_disclosure_activates_group_and_preserves_security_and_audit():
    router = ToolRouter(
        (
            ToolGroup("core", "基础", "基础工具", always_active=True, priority=0),
            ToolGroup("market", "行情", "行情工具", keywords=("行情",), priority=10),
            ToolGroup("backtest", "回测", "回测工具", keywords=("回测",), priority=20),
            ToolGroup("monitor", "监控", "管理员监控", keywords=("监控",), priority=30),
        )
    )
    backtest_called = AsyncMock(return_value={"items": [{"id": "bt-1"}]})
    monitor_called = AsyncMock(return_value={"items": []})
    order_called = AsyncMock(return_value={"ok": True})

    tools = [
        make_tool("current_time", group="core", always_expose=True),
        make_tool("market_quote", group="market", always_expose=True),
        make_tool("market_orderbook", group="market"),
        make_tool("list_backtests", group="backtest", callback=backtest_called),
        make_tool("monitor_tasks", group="monitor", callback=monitor_called),
        make_tool("place_order", group="market", side_effect="order", callback=order_called),
    ]
    # Non-admin principal only allows non-monitor tools (and even if place_order is listed, side_effect blocks it).
    allowed = frozenset({"current_time", "market_quote", "market_orderbook", "list_backtests", "place_order"})
    req = AgentRequest(
        message="你好，我想看点东西",
        context=ExecutionContext(PrincipalSnapshot("owner", allowed), "assistant", "session-1"),
        system_prompt="system",
    )
    provider = ScriptedProvider(
        llm_reply(calls=[ToolCall("c1", ACTIVATE_TOOL_GROUPS_NAME, {"groups": ["monitor"]})]),
        llm_reply(calls=[ToolCall("c2", ACTIVATE_TOOL_GROUPS_NAME, {"groups": ["backtest"]})]),
        llm_reply(calls=[ToolCall("c3", "list_backtests", {})]),
        llm_reply("已为你查到回测 bt-1"),
    )

    result = asyncio.run(AgentRuntimeFacade(provider, tools, ConversationRuntimeSettings(), router=router).execute(req))
    assert result.status == "success"
    assert result.response == "已为你查到回测 bt-1"
    backtest_called.assert_awaited_once()
    monitor_called.assert_not_called()
    order_called.assert_not_called()

    # Turn 0 only exposed core + always_expose + activate_tool_groups (no backtest/orderbook/monitor/place_order).
    turn0_tools = {t.name: t for t in provider.requests[0][1]["tools"]}
    assert set(turn0_tools) == {"current_time", "market_quote", ACTIVATE_TOOL_GROUPS_NAME}
    meta_enum = turn0_tools[ACTIVATE_TOOL_GROUPS_NAME].parameters["properties"]["groups"]["items"]["enum"]
    assert "monitor" not in meta_enum
    assert "backtest" in meta_enum and "market" in meta_enum

    # Unauthorized monitor activation failed cleanly; valid backtest activation unlocked list_backtests on turn 2.
    turn2_names = {t.name for t in provider.requests[2][1]["tools"]}
    assert "list_backtests" in turn2_names

    # Audit trail stays hash-chained across meta-tool and regular tool calls.
    audit = result.runtime["tool_audit"]
    assert [entry["tool"] for entry in audit] == [ACTIVATE_TOOL_GROUPS_NAME, ACTIVATE_TOOL_GROUPS_NAME, "list_backtests"]
    assert audit[0]["error_code"] == "TOOL_INVALID_ARGUMENTS"
    assert audit[1]["status"] == "succeeded"
    assert audit[2]["status"] == "succeeded"
    assert audit[1]["previous_hash"] == audit[0]["hash"]
    assert audit[2]["previous_hash"] == audit[1]["hash"]

    routing_meta = result.runtime["tool_routing"]
    assert routing_meta["enabled"] is True
    assert routing_meta["initial_groups"] == ["core"]
    assert "backtest" in routing_meta["active_groups"]


def test_reserved_meta_tool_name_cannot_be_registered_by_user_tools():
    ctx = ExecutionContext(PrincipalSnapshot("owner", frozenset({ACTIVATE_TOOL_GROUPS_NAME})), "assistant", "s")
    with pytest.raises(ValueError, match="reserved conversation tool"):
        ToolGateway([make_tool(ACTIVATE_TOOL_GROUPS_NAME)], ctx)


def test_direct_call_to_authorized_inactive_tool_still_executes_and_activates_group():
    router = ToolRouter(
        (
            ToolGroup("core", "基础", "基础", always_active=True, priority=0),
            ToolGroup("paper", "模拟盘", "模拟盘", keywords=("模拟盘",), priority=10),
        )
    )
    paper_cb = AsyncMock(return_value={"accounts": []})
    tools = [
        make_tool("current_time", group="core", always_expose=True),
        make_tool("paper_accounts_summary", group="paper", callback=paper_cb),
        make_tool("paper_positions", group="paper"),
    ]
    req = AgentRequest(
        message="继续",
        context=ExecutionContext(PrincipalSnapshot("owner", frozenset(t.name for t in tools)), "assistant", "s"),
        system_prompt="system",
    )
    provider = ScriptedProvider(
        llm_reply(calls=[ToolCall("p1", "paper_accounts_summary", {})]),
        llm_reply("模拟盘暂无账户"),
    )
    result = asyncio.run(AgentRuntimeFacade(provider, tools, ConversationRuntimeSettings(), router=router).execute(req))
    assert result.status == "success"
    paper_cb.assert_awaited_once()
    # After calling paper_accounts_summary, its group is active so all paper tools are exposed on turn 1.
    assert {"paper_accounts_summary", "paper_positions"} <= {t.name for t in provider.requests[1][1]["tools"]}


def test_durable_run_replays_tool_group_activation_deterministically_after_crash(tmp_path, monkeypatch):
    seen_tools_per_call = []
    turn1_started = asyncio.Event()

    async def complete(self, messages, **kwargs):
        names = {t.name for t in kwargs["tools"]}
        seen_tools_per_call.append(names)
        if len(seen_tools_per_call) == 1:
            assert "paper_accounts_summary" not in names
            assert ACTIVATE_TOOL_GROUPS_NAME in names
            return llm_reply("", [ToolCall("act-paper", ACTIVATE_TOOL_GROUPS_NAME, {"groups": ["paper"]})])
        if len(seen_tools_per_call) == 2:
            # Simulate worker shutdown mid-Turn-1 before returning a model response.
            assert "paper_accounts_summary" in names
            turn1_started.set()
            await asyncio.sleep(20)
        # After restart, Turn 0 model & activate_tool_groups replay from journal; Turn 1 still sees paper tools!
        assert "paper_accounts_summary" in names
        return llm_reply("重放恢复并完成查询")

    monkeypatch.setattr(ExistingLLMProvider, "complete", complete)

    async def scenario():
        db, service = await setup(tmp_path / "replay-routing.sqlite3")
        try:
            row, _ = await service.submit("owner", ChatRequest(message="hello"), IntelligentAssistantAgent())
            assert row.payload["toolset_version"] == TOOLSET_VERSION_ROUTED

            # Attempt 1: executes Turn 0 + activate_tool_groups, then worker is cancelled mid-Turn-1.
            worker = asyncio.create_task(service.run_once())
            await asyncio.wait_for(turn1_started.wait(), timeout=5)
            worker.cancel()
            with pytest.raises(asyncio.CancelledError):
                await worker

            reloaded = await service.repository.get(row.id, "owner")
            assert reloaded.status == "queued"

            # Attempt 2: replays Turn 0 & activate_tool_groups from journal, runs Turn 1 with activated paper group.
            assert await service.run_once()
            final = await service.repository.get(row.id, "owner")
            assert final.status == "succeeded"
            assert final.result["response"] == "重放恢复并完成查询"
            assert "paper" in final.result["runtime"]["tool_routing"]["active_groups"]
            # Total provider calls: 1 (Turn 0) + 1 (cancelled Turn 1) + 1 (replayed Turn 1); Turn 0 was NOT re-called.
            assert len(seen_tools_per_call) == 3
        finally:
            await db.engine.dispose()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "version,expect_market_quote,expect_meta_tool,expect_backtest_on_hello",
    [
        (None, False, False, True),
        (TOOLSET_VERSION_FLAT, True, False, True),
        (TOOLSET_VERSION_ROUTED, True, True, False),
    ],
)
def test_durable_run_toolset_versions_keep_flat_and_legacy_replayable(
    tmp_path, monkeypatch, version, expect_market_quote, expect_meta_tool, expect_backtest_on_hello
):
    seen = []

    async def complete(self, messages, **kwargs):
        seen.append({tool.name for tool in kwargs["tools"]})
        return llm_reply("完成")

    monkeypatch.setattr(ExistingLLMProvider, "complete", complete)

    async def scenario():
        db, service = await setup(tmp_path / f"ver-{version or 'legacy'}.sqlite3")
        try:
            row, _ = await service.submit("owner", ChatRequest(message="hello"), IntelligentAssistantAgent())
            async with db.get_session() as session:
                payload = dict(row.payload)
                if version is None:
                    payload.pop("toolset_version", None)
                else:
                    payload["toolset_version"] = version
                await session.execute(update(ConversationRunModel).where(ConversationRunModel.id == row.id).values(payload=payload))

            assert await service.run_once()
            final = await service.repository.get(row.id, "owner")
            assert final.status == "succeeded"
            assert ("market_quote" in seen[0]) is expect_market_quote
            assert (ACTIVATE_TOOL_GROUPS_NAME in seen[0]) is expect_meta_tool
            assert ("list_backtests" in seen[0]) is expect_backtest_on_hello
        finally:
            await db.engine.dispose()

    asyncio.run(scenario())


def test_chat_tools_endpoint_returns_grouped_capabilities(tmp_path):
    from app.v1.api.chat_api import router as chat_router
    from app.public.dependencies.auth import get_current_user
    from app.public.dependencies.database import get_db_session

    async def scenario():
        db, _ = await setup(tmp_path / "tools-api.sqlite3")
        try:
            app = FastAPI()
            app.include_router(chat_router, prefix="/v1")

            async def override_user():
                return SimpleNamespace(id="owner", role=UserRole.USER)

            async def override_db():
                async with db.get_session() as session:
                    yield session

            app.dependency_overrides[get_current_user] = override_user
            app.dependency_overrides[get_db_session] = override_db

            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                resp = await client.get("/v1/chat/tools")
                assert resp.status_code == 200
                data = resp.json()["data"]
                assert data["version"] == TOOLSET_VERSION_ROUTED
                assert data["routing_enabled"] is True
                assert len(data["items"]) == 56
                assert all("group" in item for item in data["items"])
                group_names = {g["name"] for g in data["groups"]}
                assert {"core", "market", "account", "backtest", "paper", "trading_agent", "playbook", "news", "usage", "research"} == group_names
                assert "monitor" not in group_names
        finally:
            await db.engine.dispose()

    asyncio.run(scenario())


def test_macro_calendar_fear_greed_and_live_news_tools(monkeypatch):
    import trader.playbook.live_news_fetcher as fetcher
    from app.v1.services.quant_query_service import QuantQueryService

    sample_events = [
        {
            "title": "美国未季调CPI年率",
            "country": "美国",
            "importance": 3,
            "is_tier1_crypto_event": True,
            "release_time_bj": "2026-12-10 21:30 北京时间",
            "release_time_utc": "2026-12-10T13:30:00+00:00",
            "actual": "",
            "forecast": "2.6%",
            "previous": "2.7%",
            "foresight": "高于预期偏空风险资产" * 20,
            "source": "华尔街见闻日历",
        },
        {
            "title": "美国初请失业金人数",
            "country": "美国",
            "importance": 2,
            "is_tier1_crypto_event": False,
            "release_time_bj": "2026-12-10 21:30 北京时间",
            "release_time_utc": "2026-12-10T13:30:00+00:00",
            "actual": "22.1万",
            "forecast": "22.0万",
            "previous": "21.8万",
            "foresight": "",
            "source": "华尔街见闻日历",
        },
    ]
    cal_mock = AsyncMock(
        return_value={
            "fetched_at": "2026-12-10T07:00:00+00:00",
            "from_cache": True,
            "sources_succeeded": ["华尔街见闻日历"],
            "sources_failed": {"ForexFactory": "ConnectError: http://secret-proxy:7890"},
            "events": sample_events,
        }
    )
    fgi_mock = AsyncMock(
        return_value={
            "value": 28,
            "classification": "Fear",
            "classificationCn": "恐慌",
            "change1d": -4,
            "history7d": [{"date": "12-10", "value": 28, "classification": "Fear"}],
            "source": "Alternative.me",
            "updatedAt": "2026-12-10T07:00:00+00:00",
        }
    )
    news_mock = AsyncMock(
        return_value={
            "fetched_at": "2026-12-10T07:05:00+00:00",
            "sources_succeeded": ["Odaily星球日报", "华尔街见闻"],
            "sources_failed": {"PANews": "ReadTimeout: http://internal-proxy:8080"},
            "items": [
                {
                    "title": "【宏观日历】美国CPI",
                    "summary": "should be filtered out",
                    "sourceName": "宏观财经日历",
                    "eventTime": "2026-12-10T07:00:00+00:00",
                    "sentiment": "neutral",
                    "importance": 3,
                    "eventType": "macro_calendar",
                    "relatedSymbols": ["BTC"],
                },
                {
                    "title": "现货比特币ETF单日净流入超5亿美元",
                    "summary": "机构资金持续增持BTC。" * 30,
                    "sourceName": "Odaily星球日报",
                    "sourceUrl": "https://example.com/news/1",
                    "eventTime": "2026-12-10T07:02:00+00:00",
                    "sentiment": "bullish",
                    "importance": 3,
                    "eventType": "news",
                    "relatedSymbols": ["BTC"],
                },
            ],
        }
    )
    monkeypatch.setattr(fetcher, "fetch_macro_economic_calendar", cal_mock)
    monkeypatch.setattr(fetcher, "fetch_fear_and_greed_index", fgi_mock)
    monkeypatch.setattr(fetcher, "fetch_news_intelligence_feed", news_mock)

    async def scenario():
        query = QuantQueryService("owner", None)

        cal = await query.macro_economic_calendar(lookback_hours=4, lookahead_hours=48, tier1_only=True, limit=10)
        assert cal["total"] == 1
        assert cal["items"][0]["title"] == "美国未季调CPI年率"
        assert len(cal["items"][0]["foresight"]) <= 160
        assert cal["sourcesFailed"] == ["ForexFactory"]
        assert "secret-proxy" not in str(cal)
        assert cal["complete"] is False

        fgi = await query.market_fear_greed_index()
        assert fgi["available"] is True and fgi["value"] == 28 and fgi["classificationCn"] == "恐慌"
        assert fgi["complete"] is True

        fgi_mock.return_value = None
        fgi_missing = await query.market_fear_greed_index()
        assert fgi_missing["available"] is False and fgi_missing["complete"] is False

        news = await query.live_market_news(symbols=["BTC-USDT"], keyword="ETF", sector="crypto", limit=5)
        assert news["total"] == 1
        assert news["items"][0]["title"] == "现货比特币ETF单日净流入超5亿美元"
        assert news["items"][0]["source_verified"] is False
        assert len(news["items"][0]["summary"]) <= 200
        assert news["sourcesFailed"] == ["PANews"]
        assert "internal-proxy" not in str(news)
        assert news["complete"] is False
        assert news_mock.call_args.kwargs["sectors"] == ("crypto",)
        assert news_mock.call_args.kwargs["symbol_codes"] == "BTC-USDT"
        assert news_mock.call_args.kwargs["custom_keywords"] == "ETF"

        # Verify ToolGateway validates schemas and executes all 3 tools cleanly via routed news group.
        tools = conversation_tools("owner", None)
        ctx = ExecutionContext(PrincipalSnapshot("owner", frozenset(t.name for t in tools)), "assistant", "s")
        gateway = ToolGateway(tools, ctx, router=quant_tool_router(), initial_groups=("core", "news"), enable_routing=True)
        exposed = {d.name for d in gateway.definitions()}
        assert {"macro_economic_calendar", "market_fear_greed_index", "live_market_news"} <= exposed
        out, failed = await gateway.execute(ToolCall("n1", "live_market_news", {"symbols": ["BTC-USDT"], "sector": "crypto", "limit": 5}), "act-1")
        assert not failed and out["items"][0]["sentiment"] == "bullish"

    asyncio.run(scenario())


def test_playbook_war_room_tools_are_owner_scoped_compact_and_readonly(tmp_path):
    from sqlalchemy import MetaData
    from app.v1.services.quant_query_service import QuantQueryService
    from models.inner_models.trader_playbook_model import (
        TraderDirectiveModel,
        TraderLessonModel,
        TraderPlaybookModel,
        TraderPostMortemModel,
    )
    from models.inner_models.trading_agent_model import TradingAgentModel
    from trader.playbook.schemas import (
        ChartSnapshotMeta,
        TradePostMortem,
        TradingPlaybook,
    )

    async def scenario():
        db, _ = await setup(tmp_path / "playbook.sqlite3")
        try:
            metadata = MetaData()
            for model in (TradingAgentModel, TraderPlaybookModel, TraderDirectiveModel, TraderPostMortemModel, TraderLessonModel):
                table = model.__table__.to_metadata(metadata)
                for index in table.indexes:
                    index.name = table.name + "_" + index.name
            async with db.engine.begin() as conn:
                await conn.run_sync(metadata.create_all)

            now = datetime.utcnow()
            huge_b64 = "data:image/jpeg;base64," + ("A" * 50000)
            pb1 = TradingPlaybook(
                playbook_id="pb-v1",
                agent_id="mine",
                session_id="live:mine",
                version=1,
                revision_summary="初始战略计划",
            )
            pb2 = TradingPlaybook(
                playbook_id="pb-v2",
                agent_id="mine",
                session_id="live:mine",
                version=2,
                revision_summary="上调多头偏置并补充防守哨兵",
                chart_snapshots=[
                    ChartSnapshotMeta(symbol="BTC-USDT-SWAP", timeframes=["1h", "4h"], size_bytes=50000, data_url=huge_b64)
                ],
            )
            pm_win = TradePostMortem(
                review_id="pm-win",
                agent_id="mine",
                session_id="live:mine",
                playbook_version=2,
                symbol="BTC-USDT-SWAP",
                side="long",
                realized_pnl=120.5,
                return_pct=4.2,
                discipline_score=5,
                outcome="win",
                summary="严格按计划入场止盈",
                review_md="超长复盘正文" * 300,
            )
            pm_loss = TradePostMortem(
                review_id="pm-loss",
                agent_id="mine",
                session_id="live:mine",
                playbook_version=1,
                symbol="ETH-USDT-SWAP",
                side="short",
                realized_pnl=-35.0,
                return_pct=-1.5,
                discipline_score=3,
                outcome="loss",
                summary="逆势摸顶触发止损",
            )

            async with db.get_session() as session:
                session.add_all([
                    TradingAgentModel(id="mine", user_id="owner", name="主力Agent", strategy_config={}),
                    TradingAgentModel(id="empty-agent", user_id="owner", name="空剧本Agent", strategy_config={}),
                    TradingAgentModel(id="victim", user_id="other", name="他人Agent", strategy_config={}),
                    TraderPlaybookModel(playbook_id="pb-v1", session_id="live:mine", agent_id="mine", version=1, playbook_json=pb1.model_dump(mode="json"), as_of=now - timedelta(hours=2), created_at=now - timedelta(hours=2)),
                    TraderPlaybookModel(playbook_id="pb-v2", session_id="live:mine", agent_id="mine", version=2, playbook_json=pb2.model_dump(mode="json"), as_of=now - timedelta(hours=1), created_at=now - timedelta(hours=1)),
                    TraderPlaybookModel(playbook_id="pb-victim", session_id="live:victim", agent_id="victim", version=1, playbook_json=TradingPlaybook(playbook_id="pb-victim", agent_id="victim", session_id="live:victim", version=1).model_dump(mode="json"), as_of=now, created_at=now),
                    TraderDirectiveModel(directive_id="dir-1", agent_id="mine", content="CPI前减半仓位", scope="global", active=True, created_at=now),
                    TraderDirectiveModel(directive_id="dir-2", agent_id="mine", content="已停用旧指令", scope="symbol", symbol="BTC-USDT-SWAP", active=False, created_at=now - timedelta(hours=1)),
                    TraderPostMortemModel(review_id="pm-win", agent_id="mine", session_id="live:mine", symbol="BTC-USDT-SWAP", side="long", realized_pnl=120.5, outcome="win", review_json=pm_win.model_dump(mode="json"), created_at=now),
                    TraderPostMortemModel(review_id="pm-loss", agent_id="mine", session_id="live:mine", symbol="ETH-USDT-SWAP", side="short", realized_pnl=-35.0, outcome="loss", review_json=pm_loss.model_dump(mode="json"), created_at=now - timedelta(hours=1)),
                    TraderLessonModel(lesson_id="ls-1", agent_id="mine", title="高危宏观前控仓", rule_text="CPI/FOMC前2小时不新开高杠杆仓", category="risk", pinned=True, enabled=True, source="human", created_at=now, updated_at=now),
                    TraderLessonModel(lesson_id="ls-2", agent_id="mine", title="旧入场规则", rule_text="禁用样本", category="entry", pinned=False, enabled=False, source="ai", created_at=now, updated_at=now),
                ])

            async with db.get_session() as session:
                query = QuantQueryService("owner", session)

                latest = await query.playbook_latest("mine")
                assert latest["has_playbook"] is True
                assert latest["playbook"]["version"] == 2
                assert latest["playbook"]["chart_snapshots"][0]["has_image"] is True
                assert "data_url" not in latest["playbook"]["chart_snapshots"][0]
                assert "AAAA" not in str(latest)

                empty_pb = await query.playbook_latest("empty-agent")
                assert empty_pb["has_playbook"] is False and empty_pb["playbook"] is None

                hist = await query.playbook_history("mine", limit=5)
                assert [item["version"] for item in hist["items"]] == [2, 1]
                assert hist["has_more"] is False

                active_dirs = await query.playbook_directives("mine", only_active=True)
                assert active_dirs["total"] == 1 and active_dirs["items"][0]["directive_id"] == "dir-1"
                all_dirs = await query.playbook_directives("mine", only_active=False)
                assert all_dirs["total"] == 2

                pms_all = await query.playbook_post_mortems("mine")
                assert pms_all["sample_stats"]["win_count"] == 1 and pms_all["sample_stats"]["loss_count"] == 1
                assert pms_all["sample_stats"]["avg_discipline_score"] == 4.0
                assert "review_md" not in pms_all["items"][0]
                pms_win = await query.playbook_post_mortems("mine", outcome="win")
                assert len(pms_win["items"]) == 1 and pms_win["items"][0]["review_id"] == "pm-win"

                lessons_risk = await query.playbook_lessons("mine", only_enabled=True, category="risk")
                assert lessons_risk["total"] == 1 and lessons_risk["items"][0]["lesson_id"] == "ls-1"
                lessons_all = await query.playbook_lessons("mine")
                assert lessons_all["total"] == 2

                # Owner isolation enforced across all 5 Playbook tools.
                for method in (
                    query.playbook_latest,
                    query.playbook_history,
                    query.playbook_directives,
                    query.playbook_post_mortems,
                    query.playbook_lessons,
                ):
                    with pytest.raises(ValueError):
                        await method("victim")

                # Execute through ToolGateway (verifies schema, <32KB size limit, and routing).
                tools = conversation_tools("owner", session)
                ctx = ExecutionContext(PrincipalSnapshot("owner", frozenset(t.name for t in tools)), "assistant", "s")
                gateway = ToolGateway(tools, ctx, router=quant_tool_router(), initial_groups=("core", "playbook"), enable_routing=True)
                exposed = {d.name for d in gateway.definitions()}
                assert {"playbook_latest", "playbook_history", "playbook_directives", "playbook_post_mortems", "playbook_lessons"} <= exposed
                out, failed = await gateway.execute(ToolCall("pb1", "playbook_latest", {"agent_id": "mine"}), "act-pb-1")
                assert not failed and out["playbook"]["version"] == 2
        finally:
            await db.engine.dispose()

    asyncio.run(scenario())
