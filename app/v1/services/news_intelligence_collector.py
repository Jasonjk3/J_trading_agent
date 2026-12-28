#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
消息面采集后台任务：轮询「运行中」的任务，按间隔调用 LLM（OpenAI 兼容），解析 JSON 后写入资讯表。

需在 init_services 中启动 asyncio 后台循环；仅改数据库状态为 running 不会自动采集。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from app.v1.crud import news_intelligence_crud as crud
from app.v1.crud.model_management_crud import get_api_config_by_id, get_model_by_id
from app.v1.services.managed_llm_service import merge_builtin_web_tools_into_extra_body
from core.infrastructure.database.async_database import AsyncDatabase
from core.llm.base.base_llm import BaseLLM
from core.llm.llm_factory import ApiType, LLMFactory
from models.inner_models.news_intelligence_model import (
    NewsIntelligenceAgentModel,
    NewsIntelligenceAgentStatus,
)

SECTOR_LABELS = {
    "crypto": "加密货币",
    "macro_calendar": "宏观财经日历",
    "macro": "宏观政策",
    "etf_flow": "ETF/机构资金",
    "regulation": "监管与政策",
    "onchain": "链上与衍生品",
    "market_sentiment": "市场舆情",
    "banking": "银行",
    "securities": "证券",
    "insurance": "保险",
    "fund": "基金",
    "fintech": "金融科技",
}


def _parse_sectors(sectors: Any) -> list:
    if isinstance(sectors, list):
        return sectors
    if isinstance(sectors, str) and sectors.strip():
        try:
            data = json.loads(sectors)
            return data if isinstance(data, list) else []
        except json.JSONDecodeError:
            return []
    return []


def _sector_text(sectors: Any) -> str:
    sectors = _parse_sectors(sectors)
    if not sectors:
        return ""
    parts = []
    for s in sectors:
        parts.append(SECTOR_LABELS.get(str(s), str(s)))
    return "、".join(parts) if parts else ""


def _agent_is_running(agent: NewsIntelligenceAgentModel) -> bool:
    s = agent.status
    if isinstance(s, NewsIntelligenceAgentStatus):
        return s == NewsIntelligenceAgentStatus.RUNNING
    return str(s).lower() in ("running", NewsIntelligenceAgentStatus.RUNNING.value)


def _normalize_llm_output(text: Any) -> str:
    if text is None:
        return ""
    if isinstance(text, str):
        return text
    if hasattr(text, "content"):
        c = getattr(text, "content")
        if isinstance(c, str):
            return c
        if isinstance(c, list):
            parts = []
            for block in c:
                if isinstance(block, dict) and "text" in block:
                    parts.append(str(block["text"]))
                else:
                    parts.append(str(block))
            return "".join(parts)
    return str(text)


def _looks_like_llm_error_message(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    prefixes = ("AI服务", "调用AI", "API认证", "请求失败")
    return any(t.startswith(p) for p in prefixes)


def _build_prompt(agent: NewsIntelligenceAgentModel) -> str:
    sectors = _sector_text(agent.sectors)
    kw = (agent.custom_keywords or "").strip()
    syms = (agent.symbol_codes or "").strip()
    max_n = max(1, min(50, agent.max_items_per_batch or 10))
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    interval_min = int(agent.interval_minutes or 60)
    if interval_min > 72 * 60:
        lookback_days = min(7, max(4, (interval_min + 24 * 60 - 1) // (24 * 60)))
        window_desc = f"近 {lookback_days} 天内"
        freshness_rule = f"只收录距离 {now_str} 不超过 {lookback_days} 天的最新资讯，**严禁返回超过 7 天的历史旧闻**"
    else:
        window_desc = "近 24～72 小时内"
        freshness_rule = f"只收录距离 {now_str} 不超过 72 小时的最新资讯，**严禁返回超过 7 天的历史旧闻**"
    return f"""你是财经资讯整理助手。当前日期时间为 **{now_str}（UTC+8）**。
请结合你的实时检索能力（若模型支持联网/搜索，请检索最新公开信息），围绕下列范围汇总**{window_desc}**最新发生的金融与市场资讯要点。

【关注方向】{sectors or '（未指定）'}
【补充关键词】{kw or '无'}
【相关标的代码】{syms or '无'}

硬性要求：
1. 只输出一个 JSON 数组（不要 Markdown 代码围栏以外的说明文字），数组元素为对象，字段名必须如下（英文键）：
   title, summary, sourceUrl, sourceName, eventTime
2. **严格时效性**：{freshness_rule}；若无最新可验证资讯可返回空数组 `[]`。
3. eventTime 必须填资讯真实发布时间（ISO8601 字符串，如 {datetime.now().strftime('%Y-%m-%dT%H:%M:%S+08:00')}）；无法确定则填 null。
4. sourceUrl 填可访问的原文或报道链接；若确实没有则填 null。
5. 最多 {max_n} 条，按时效性与重要性排序。
6. summary 用 1～3 句中文概括。"""


def _first_balanced_json_array_substring(s: str) -> Optional[str]:
    """从首个 `[` 起按括号深度（忽略字符串内括号）截取到匹配的 `]`。"""
    start = s.find("[")
    if start < 0:
        return None
    depth = 0
    in_str = False
    escape = False
    for i in range(start, len(s)):
        ch = s[i]
        if escape:
            escape = False
            continue
        if in_str:
            if ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
            continue
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return s[start : i + 1]
    return None


def _extract_json_array(text: str) -> Optional[List[Any]]:
    if not text or not text.strip():
        return None
    s = text.strip()
    if "```" in s:
        m = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", s)
        if m:
            s = m.group(1).strip()
    try:
        data = json.loads(s)
        if isinstance(data, list):
            return data
        if isinstance(data, dict) and "items" in data and isinstance(data["items"], list):
            return data["items"]
    except json.JSONDecodeError:
        pass
    chunk = _first_balanced_json_array_substring(s)
    if chunk:
        try:
            data = json.loads(chunk)
            if isinstance(data, list):
                return data
        except json.JSONDecodeError:
            pass
    return None


def _dedup_hash(title: str, url: Optional[str]) -> str:
    raw = f"{title}|{url or ''}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _parse_event_time(val: Any) -> Optional[datetime]:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val
    s = str(val).strip()
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def _map_api_type(s: Optional[str]) -> str:
    x = (s or "generic").lower()
    if x == "openai":
        return ApiType.OPENAI
    if x == "deepseek":
        return ApiType.DEEPSEEK
    return ApiType.GENERIC


async def build_llm_for_news_agent(
    session: AsyncSession,
    agent: NewsIntelligenceAgentModel,
    *,
    enable_web_search: bool = True,
) -> Tuple[Optional[BaseLLM], Optional[str]]:
    """根据模型管理中的记录与 API 配置构造 LLM（统一复用 managed_llm_service）。"""
    if not agent.llm_model_id:
        return None, "任务未绑定 LLM 模型"
    from app.v1.services.managed_llm_service import build_llm_from_managed_model

    llm, err, _ = await build_llm_from_managed_model(
        session,
        agent.llm_model_id,
        temperature=float(agent.temperature),
        enable_web_search=enable_web_search,
        enable_read_url=enable_web_search,
    )
    if not llm:
        return None, err or "LLMFactory 创建失败"
    return llm, None


async def _enrich_real_items_with_llm(
    llm: BaseLLM,
    raw_items: List[Dict[str, Any]],
    agent: NewsIntelligenceAgentModel,
) -> List[Dict[str, Any]]:
    """对真实免 Key API 抓取的原文列表执行 1 次轻量批量结构化研判（零幻觉，严格保留真实 URL 与时间）。"""
    if not raw_items:
        return []
    compact_input = [
        {
            "idx": i,
            "title": str(it.get("title") or "")[:140],
            "summary": str(it.get("summary") or "")[:200],
            "sourceName": it.get("sourceName") or "",
            "eventType": it.get("eventType") or "news",
        }
        for i, it in enumerate(raw_items)
    ]
    prompt = (
        "你是专业加密与宏观交易情报分析师。以下 items 是刚刚通过免 Key 实时 API 抓取的真实快讯与宏观日历。\n"
        f"任务关注方向：{_sector_text(agent.sectors) or '加密货币与全球宏观'}；标的：{agent.symbol_codes or 'BTC/ETH'}；关键词：{agent.custom_keywords or '无'}。\n"
        "请逐条提炼：1) 中文精炼摘要（1-2句，重点点出对交易/行情的影响）；2) sentiment（bullish=利多 / bearish=利空 / neutral=中性）；"
        "3) importance（3=高危重磅如非农/CPI/FOMC/SEC/ETF/黑客，2=重要标的或宏观动态，1=常规资讯）；4) relatedSymbols（如 [\"BTC\",\"ETH\"]）。\n"
        "严格仅输出 JSON 数组，元素格式：{\"idx\": 0, \"title\": \"可保留或译成简明中文标题\", \"summary\": \"中文交易影响摘要\", "
        "\"sentiment\": \"bullish|bearish|neutral\", \"importance\": 2, \"relatedSymbols\": [\"BTC\"]}。\n"
        f"待分析真实资讯：\n{json.dumps(compact_input, ensure_ascii=False)}"
    )
    loop = asyncio.get_event_loop()
    try:
        raw_resp = await asyncio.wait_for(
            loop.run_in_executor(None, lambda: llm.invoke(prompt)),
            timeout=90.0,
        )
        text = _normalize_llm_output(raw_resp)
        if _looks_like_llm_error_message(text):
            return raw_items
        parsed = _extract_json_array(text)
        if not parsed:
            return raw_items
    except Exception as exc:
        logger.warning(f"[消息面采集] LLM 批量结构化研判降级为规则打标: {exc}")
        return raw_items

    by_idx: Dict[int, Dict[str, Any]] = {}
    for row in parsed:
        if isinstance(row, dict) and row.get("idx") is not None:
            try:
                by_idx[int(row["idx"])] = row
            except (TypeError, ValueError):
                continue

    merged_out: List[Dict[str, Any]] = []
    for i, orig in enumerate(raw_items):
        item = dict(orig)
        ai = by_idx.get(i)
        if ai:
            ai_title = str(ai.get("title") or "").strip()
            if ai_title and item.get("eventType") != "macro_calendar":
                item["title"] = ai_title[:500]
            ai_summ = str(ai.get("summary") or "").strip()
            if ai_summ:
                item["summary"] = ai_summ
            ai_sent = str(ai.get("sentiment") or "").strip().lower()
            if ai_sent in ("bullish", "bearish", "neutral"):
                item["sentiment"] = ai_sent
            try:
                ai_imp = int(ai.get("importance") or 0)
                if 1 <= ai_imp <= 3:
                    item["importance"] = max(item.get("importance", 1), ai_imp) if item.get("eventType") == "macro_calendar" else ai_imp
            except (TypeError, ValueError):
                pass
            if isinstance(ai.get("relatedSymbols"), list):
                syms = [str(s).strip().upper() for s in ai["relatedSymbols"] if str(s).strip()][:6]
                if syms:
                    item["relatedSymbols"] = syms
        merged_out.append(item)
    return merged_out


async def collect_one_agent(
    session: AsyncSession,
    agent_id: str,
    *,
    ignore_interval: bool = False,
    ignore_running_check: bool = False,
) -> int:
    """
    对单个任务执行一次采集；返回写入条数。
    支持 3 种模式：
    - api_hybrid（默认）：免 Key 多源实时真实采集 + 可选 LLM 批量情绪/星级研判（零幻觉，LLM 失败自动降级规则打标）
    - api_only：纯免 Key 多源实时采集 + 规则情绪/星级打标（0 Token）
    - llm_search：兼容旧版 LLM 内置联网搜索
    """
    agent = await crud.get_agent_by_id(session, agent_id)
    if not agent:
        return 0
    if not ignore_running_check and not _agent_is_running(agent):
        return 0

    now = datetime.now()
    if not ignore_interval and agent.last_run_at is not None:
        delta_sec = (now - agent.last_run_at).total_seconds()
        need_sec = max(60, int(agent.interval_minutes) * 60)
        if delta_sec < need_sec:
            return 0

    mode = str(getattr(agent, "collection_mode", None) or "api_hybrid").strip().lower()
    if mode not in ("api_hybrid", "api_only", "llm_search"):
        mode = "api_hybrid"

    rows: Optional[List[Any]] = None

    if mode in ("api_hybrid", "api_only"):
        from trader.playbook.live_news_fetcher import fetch_news_intelligence_feed

        feed = await fetch_news_intelligence_feed(
            sectors=_parse_sectors(agent.sectors),
            custom_keywords=agent.custom_keywords or "",
            symbol_codes=agent.symbol_codes or "",
            max_items=int(agent.max_items_per_batch or 15),
        )
        rows = list(feed.get("items") or [])
        logger.info(
            f"[消息面采集] {agent_id} ({mode}) 免 Key 多源抓取 {len(rows)} 条，"
            f"成功源: {feed.get('sources_succeeded')}"
        )
        if mode == "api_hybrid" and rows and agent.llm_model_id:
            llm, err = await build_llm_for_news_agent(session, agent, enable_web_search=False)
            if llm:
                rows = await _enrich_real_items_with_llm(llm, rows, agent)
            else:
                logger.info(f"[消息面采集] {agent_id} 未构建 LLM（{err}），直接使用规则打标落库")
    else:
        llm, err = await build_llm_for_news_agent(session, agent, enable_web_search=True)
        if not llm:
            logger.warning(f"[消息面采集] {agent_id} 跳过: {err}")
            return 0

        prompt = _build_prompt(agent)
        loop = asyncio.get_event_loop()
        try:
            raw = await asyncio.wait_for(
                loop.run_in_executor(None, lambda: llm.invoke(prompt)),
                timeout=300.0,
            )
        except asyncio.TimeoutError:
            logger.error(f"[消息面采集] {agent_id} LLM 超时")
            return 0
        except Exception as e:
            logger.exception(f"[消息面采集] {agent_id} LLM 调用失败: {e}")
            return 0

        text = _normalize_llm_output(raw)
        if _looks_like_llm_error_message(text):
            logger.error(
                f"[消息面采集] {agent_id} LLM 返回错误类内容（非 JSON），请检查 API Key/URL/模型配置: {text[:800]}"
            )
            return 0

        rows = _extract_json_array(text)

    if not rows:
        await crud.update_agent(session, agent_id, {"last_run_at": now})
        return 0

    from trader.playbook.live_news_fetcher import (
        classify_news_sentiment_and_importance,
        extract_related_symbols,
    )

    ingested = now
    stale_cutoff = now - timedelta(minutes=max(7 * 24 * 60, int(agent.interval_minutes or 60) + 12 * 60))
    news_future_cutoff = now + timedelta(hours=36)
    macro_future_cutoff = now + timedelta(hours=72)
    inserted = 0
    skipped_stale = 0
    for raw in rows[: agent.max_items_per_batch or 15]:
        if not isinstance(raw, dict):
            continue
        title = (raw.get("title") or raw.get("Title") or "").strip() or "无标题"
        summary = raw.get("summary") or raw.get("Summary")
        if summary is not None:
            summary = str(summary).strip() or None
        url = raw.get("sourceUrl") or raw.get("source_url") or raw.get("url")
        if url is not None:
            url = str(url).strip() or None
        source_name = raw.get("sourceName") or raw.get("source_name")
        if source_name is not None:
            source_name = str(source_name).strip() or None
        event_type = str(raw.get("eventType") or raw.get("event_type") or "news").strip().lower()
        if event_type not in ("news", "macro_calendar"):
            event_type = "news"
        event_time = _parse_event_time(raw.get("eventTime") or raw.get("event_time"))
        if event_time is not None and event_time.tzinfo is not None:
            event_time = event_time.astimezone().replace(tzinfo=None)
        future_cutoff = macro_future_cutoff if event_type == "macro_calendar" else news_future_cutoff
        if event_time is not None and (event_time < stale_cutoff or event_time > future_cutoff):
            skipped_stale += 1
            continue

        dh = _dedup_hash(title, url)
        if await crud.item_dedup_exists(session, agent_id, dh):
            continue

        rule_sent, rule_imp = classify_news_sentiment_and_importance(title, summary or "")
        sentiment = str(raw.get("sentiment") or rule_sent).strip().lower()
        if sentiment not in ("bullish", "bearish", "neutral"):
            sentiment = rule_sent
        try:
            importance = int(raw.get("importance") or rule_imp)
            importance = max(1, min(3, importance))
        except (TypeError, ValueError):
            importance = rule_imp
        raw_rel = raw.get("relatedSymbols") or raw.get("related_symbols")
        if isinstance(raw_rel, list):
            related_symbols = [str(s).strip().upper() for s in raw_rel if str(s).strip()][:6]
        else:
            related_symbols = extract_related_symbols(f"{title} {summary or ''}")

        # 未来预告型宏观日历以入库时间作为时间轴排序时间，避免排到未来时间之后；真实公布时刻保留在 event_time
        sort_time = ingested if (event_time is not None and event_time > ingested) else (event_time or ingested)

        await crud.create_item(
            session,
            agent_id=agent_id,
            title=title,
            summary=summary,
            source_url=url,
            source_name=source_name,
            event_time=event_time,
            ingested_at=ingested,
            sort_time=sort_time,
            dedup_hash=dh,
            sentiment=sentiment,
            importance=importance,
            event_type=event_type,
            related_symbols=related_symbols,
        )
        inserted += 1

    await crud.update_agent(session, agent_id, {"last_run_at": now})
    logger.info(f"[消息面采集] {agent_id} ({mode}) 完成，写入 {inserted} 条（过滤过期/异常时间 {skipped_stale} 条）")
    return inserted


async def run_news_intelligence_tick(db: AsyncDatabase) -> None:
    """扫描所有运行中任务并执行到期采集，同时后台保活宏观财经日历缓存（彻底解耦交易主链路）。"""
    try:
        from trader.playbook.live_news_fetcher import fetch_macro_economic_calendar

        await asyncio.wait_for(
            fetch_macro_economic_calendar(
                lookback_hours=6.0,
                lookahead_hours=72.0,
                timeout=6.0,
                cache_ttl_seconds=900,
            ),
            timeout=8.0,
        )
    except Exception as cal_exc:
        logger.debug(f"[消息面采集] 后台刷新宏观日历缓存跳过: {cal_exc}")

    async with db.get_session() as session:
        agents = await crud.list_running_agents_all_users(session)
        ids = [a.id for a in agents]

    if not ids:
        logger.debug("[消息面采集] 当前无运行中任务，跳过本轮")
        return

    logger.info(f"[消息面采集] 本轮扫描到 {len(ids)} 个运行中任务")

    for aid in ids:
        try:
            async with db.get_session() as session:
                await collect_one_agent(session, aid)
        except Exception:
            logger.exception(f"[消息面采集] 任务 {aid} 未处理异常")


async def news_intelligence_worker_loop(db: AsyncDatabase, interval_sec: float = 60.0) -> None:
    """后台协程：周期性执行 run_news_intelligence_tick。"""
    await asyncio.sleep(2)
    while True:
        try:
            await run_news_intelligence_tick(db)
        except Exception:
            logger.exception("[消息面采集] tick 异常")
        await asyncio.sleep(interval_sec)
