#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
消息面采集 业务服务
"""
from datetime import datetime, timedelta, timezone
import re
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy.ext.asyncio import AsyncSession
from loguru import logger

from models.inner_models.news_intelligence_model import (
    NewsIntelligenceAgentModel,
    NewsIntelligenceItemModel,
    NewsIntelligenceAgentStatus,
)
from app.v1.crud import news_intelligence_crud as crud
from app.v1.crud.model_management_crud import get_model_by_id
from app.v1.services.news_intelligence_collector import collect_one_agent


class NewsIntelligenceService:
    """消息面采集"""

    async def _llm_name(self, session: AsyncSession, llm_model_id: Optional[int]) -> Optional[str]:
        if not llm_model_id:
            return None
        m = await get_model_by_id(session, llm_model_id)
        return m.name if m else None

    def agent_to_dict(
        self,
        agent: NewsIntelligenceAgentModel,
        llm_model_name: Optional[str] = None,
    ) -> dict:
        sectors = agent.sectors if isinstance(agent.sectors, list) else []
        return {
            "id": agent.id,
            "name": agent.name,
            "remark": agent.remark,
            "sectors": sectors,
            "customKeywords": agent.custom_keywords,
            "symbolCodes": agent.symbol_codes,
            "collectionMode": getattr(agent, "collection_mode", None) or "api_hybrid",
            "llmModelId": agent.llm_model_id,
            "llmModelName": llm_model_name,
            "intervalMinutes": agent.interval_minutes,
            "maxItemsPerBatch": agent.max_items_per_batch,
            "temperature": agent.temperature,
            "status": agent.status.value,
            "lastRunAt": agent.last_run_at.isoformat() if agent.last_run_at else None,
            "createdAt": agent.created_at.isoformat() if agent.created_at else "",
            "updatedAt": agent.updated_at.isoformat() if agent.updated_at else "",
        }

    def item_to_dict(self, item: NewsIntelligenceItemModel) -> dict:
        raw_syms = getattr(item, "related_symbols", None)
        return {
            "id": item.id,
            "agentId": item.agent_id,
            "title": item.title,
            "summary": item.summary,
            "sourceUrl": item.source_url,
            "sourceName": item.source_name,
            "eventTime": item.event_time.isoformat() if item.event_time else None,
            "ingestedAt": item.ingested_at.isoformat() if item.ingested_at else "",
            "sortTime": item.sort_time.isoformat() if item.sort_time else "",
            "sentiment": getattr(item, "sentiment", None) or "neutral",
            "importance": int(getattr(item, "importance", None) or 1),
            "eventType": getattr(item, "event_type", None) or "news",
            "relatedSymbols": list(raw_syms) if isinstance(raw_syms, list) else [],
        }

    async def get_list(
        self,
        session: AsyncSession,
        user_id: str,
        status: Optional[NewsIntelligenceAgentStatus] = None,
    ) -> Tuple[List[dict], int]:
        agents = await crud.list_agents_by_user(session, user_id, status=status)
        total = await crud.count_agents_by_user(session, user_id, status=status)
        out = []
        for a in agents:
            name = await self._llm_name(session, a.llm_model_id)
            out.append(self.agent_to_dict(a, name))
        return out, total

    async def get_by_id(
        self, session: AsyncSession, agent_id: str, user_id: str
    ) -> Optional[dict]:
        agent = await crud.get_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return None
        name = await self._llm_name(session, agent.llm_model_id)
        return self.agent_to_dict(agent, name)

    async def create(
        self,
        session: AsyncSession,
        user_id: str,
        name: str,
        sectors: List[str],
        llm_model_id: Optional[int],
        interval_minutes: int,
        max_items_per_batch: int,
        temperature: float,
        remark: Optional[str] = None,
        custom_keywords: Optional[str] = None,
        symbol_codes: Optional[str] = None,
        collection_mode: str = "api_hybrid",
        run_on_create: bool = False,
    ) -> dict:
        initial = (
            NewsIntelligenceAgentStatus.RUNNING if run_on_create else NewsIntelligenceAgentStatus.STOPPED
        )
        agent = await crud.create_agent(
            session,
            user_id=user_id,
            name=name,
            sectors=sectors,
            llm_model_id=llm_model_id,
            interval_minutes=interval_minutes,
            max_items_per_batch=max_items_per_batch,
            temperature=temperature,
            remark=remark,
            custom_keywords=custom_keywords,
            symbol_codes=symbol_codes,
            collection_mode=collection_mode,
            initial_status=initial,
        )
        logger.info(f"创建消息面采集任务: {agent.id}, user={user_id}")
        llm_name = await self._llm_name(session, agent.llm_model_id)
        return self.agent_to_dict(agent, llm_name)

    async def update(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        **fields,
    ) -> Optional[dict]:
        agent = await crud.get_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return None

        mapping = {
            "name": fields.get("name"),
            "remark": fields.get("remark"),
            "sectors": fields.get("sectors"),
            "custom_keywords": fields.get("custom_keywords"),
            "symbol_codes": fields.get("symbol_codes"),
            "collection_mode": fields.get("collection_mode"),
            "llm_model_id": fields.get("llm_model_id"),
            "interval_minutes": fields.get("interval_minutes"),
            "max_items_per_batch": fields.get("max_items_per_batch"),
            "temperature": fields.get("temperature"),
        }
        data = {k: v for k, v in mapping.items() if v is not None}
        if not data:
            llm_name = await self._llm_name(session, agent.llm_model_id)
            return self.agent_to_dict(agent, llm_name)

        updated = await crud.update_agent(session, agent_id, data)
        if not updated:
            return None
        llm_name = await self._llm_name(session, updated.llm_model_id)
        return self.agent_to_dict(updated, llm_name)

    async def delete(self, session: AsyncSession, agent_id: str, user_id: str) -> Tuple[bool, str]:
        agent = await crud.get_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "任务不存在"
        if agent.status == NewsIntelligenceAgentStatus.RUNNING:
            return False, "请先停止采集任务再删除"
        await crud.delete_items_by_agent(session, agent_id)
        ok = await crud.delete_agent(session, agent_id)
        if ok:
            logger.info(f"删除消息面采集任务: {agent_id}")
            return True, ""
        return False, "删除失败"

    async def start(self, session: AsyncSession, agent_id: str, user_id: str) -> Tuple[bool, str]:
        agent = await crud.get_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "任务不存在"
        if agent.status == NewsIntelligenceAgentStatus.RUNNING:
            return False, "已在运行中"
        await crud.update_agent(
            session,
            agent_id,
            {
                "status": NewsIntelligenceAgentStatus.RUNNING,
                "last_run_at": None,
            },
        )
        logger.info(f"启动消息面采集: {agent_id}")
        return True, "已启动"

    async def stop(self, session: AsyncSession, agent_id: str, user_id: str) -> Tuple[bool, str]:
        agent = await crud.get_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "任务不存在"
        if agent.status == NewsIntelligenceAgentStatus.STOPPED:
            return False, "已停止"
        await crud.update_agent(
            session,
            agent_id,
            {"status": NewsIntelligenceAgentStatus.STOPPED},
        )
        logger.info(f"停止消息面采集: {agent_id}")
        return True, "已停止"

    async def collect_now(
        self, session: AsyncSession, agent_id: str, user_id: str
    ) -> Tuple[bool, str, int]:
        """
        立即执行一轮采集（忽略调度间隔；不要求任务处于「运行中」）。
        返回 (是否成功, 提示文案, 本次写入条数)。
        """
        agent = await crud.get_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "任务不存在", 0
        try:
            inserted = await collect_one_agent(
                session,
                agent_id,
                ignore_interval=True,
                ignore_running_check=True,
            )
        except Exception as e:
            logger.exception(f"立即采集失败 agent={agent_id}: {e}")
            return False, f"采集异常: {e}", 0
        if inserted > 0:
            return True, f"已写入 {inserted} 条资讯", inserted
        return True, "本轮未新增资讯（可能均为重复或模型未返回有效数据）", 0

    async def list_timeline_items(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        order: str = "desc",
        page: int = 1,
        page_size: int = 20,
        keyword: Optional[str] = None,
        time_from: Optional[datetime] = None,
        time_to: Optional[datetime] = None,
        sentiment: Optional[str] = None,
        min_importance: Optional[int] = None,
        event_type: Optional[str] = None,
    ) -> Tuple[List[dict], int]:
        agent = await crud.get_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return [], 0
        items, total = await crud.list_items(
            session,
            agent_id,
            order=order,
            page=page,
            page_size=page_size,
            keyword=keyword,
            time_from=time_from,
            time_to=time_to,
            sentiment=sentiment,
            min_importance=min_importance,
            event_type=event_type,
        )
        return [self.item_to_dict(x) for x in items], total

    async def delete_timeline_item(
        self,
        session: AsyncSession,
        agent_id: str,
        item_id: str,
        user_id: str,
    ) -> Tuple[bool, str]:
        agent = await crud.get_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "任务不存在"
        ok = await crud.delete_item_by_id(session, agent_id, item_id)
        if not ok:
            return False, "资讯不存在或已删除"
        logger.info(f"删除消息面资讯: agent={agent_id}, item={item_id}")
        return True, "删除成功"

    async def batch_delete_timeline_items(
        self,
        session: AsyncSession,
        agent_id: str,
        item_ids: List[str],
        user_id: str,
    ) -> Tuple[bool, str, int]:
        agent = await crud.get_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "任务不存在", 0
        deleted = await crud.delete_items_by_ids(session, agent_id, item_ids)
        logger.info(f"批量删除消息面资讯: agent={agent_id}, deleted={deleted}")
        return True, f"已删除 {deleted} 条资讯", deleted


_COUNTRY_CODE_TO_CN: Dict[str, str] = {
    "US": "美国",
    "CN": "中国",
    "JP": "日本",
    "EU": "欧元区",
    "UK": "英国",
    "GB": "英国",
}

_TRACKING_QUERY_PARAMS: Set[str] = {
    "oc",
    "ref",
    "spm",
    "from",
    "source",
    "fbclid",
    "gclid",
}

_EN_STOPWORDS: Set[str] = {
    "the", "for", "and", "with", "gets", "get", "from", "into", "that", "this",
    "has", "have", "are", "its", "new", "now", "via", "after", "over", "under",
    "will", "may", "can", "all", "more", "says", "said", "amid", "as", "in",
    "on", "to", "of", "at", "by", "up", "is", "be", "an", "or",
}

_SYNONYM_REPLACEMENTS: Tuple[Tuple[str, str], ...] = (
    ("no-action letter", " 无异议函 "),
    ("tokenized", " 代币化 "),
    ("tokenised", " 代币化 "),
    ("cryptocurrency", " 加密 "),
    ("crypto", " 加密 "),
    ("hackers", " 黑客 "),
    ("hacker", " 黑客 "),
    ("hack", " 黑客 "),
    ("安全损失", " 盗损 "),
    ("黑客损失", " 盗损 "),
    ("被盗", " 盗损 "),
    ("theft", " 盗损 "),
    ("stolen", " 盗损 "),
    ("losses", " 盗损 "),
    ("shatter", " 创纪录 "),
    ("records", " 创纪录 "),
    ("record", " 创纪录 "),
    ("federal reserve", " 美联储 "),
    ("fomc", " 美联储 "),
    ("rate hike", " 加息 "),
    ("binance", " 币安 "),
    ("tether", " usdt "),
    ("shares", " 份额 "),
    ("billion", " 亿 "),
    ("9.6b", " 96亿 "),
    ("96b", " 96亿 "),
)

_HIGH_SIGNAL_CN_ENTITIES: Tuple[str, ...] = (
    "加密", "代币化", "无异议函", "黑客", "盗损", "美联储", "加息", "降息",
    "币安", "以太坊", "比特币", "质押", "解押", "清算", "稳定币", "储备",
    "非农", "零售销售", "失业率", "通胀", "欧央行", "日央行",
)


def _infer_macro_country(title: str, explicit_country: str = "") -> Tuple[str, str]:
    """统一推导国家/地区代码与中文名，彻底杜绝 UK/EU 事件被错误标为「美国」。"""
    code = str(explicit_country or "").strip().upper()
    if code == "GB":
        code = "UK"
    if code in _COUNTRY_CODE_TO_CN:
        return code, _COUNTRY_CODE_TO_CN[code]

    t = str(title or "")
    tu = t.upper()
    if "中国" in t or "PBOC" in tu:
        code = "CN"
    elif "日本" in t or "BOJ" in tu:
        code = "JP"
    elif "欧元区" in t or "欧洲央行" in t or "ECB" in tu:
        code = "EU"
    elif "英国" in t or "BOE" in tu or "UK " in tu:
        code = "UK"
    else:
        code = "US"
    return code, _COUNTRY_CODE_TO_CN[code]


def _canonical_macro_slot_key(country: str, ts_int: int) -> str:
    dt_utc = datetime.fromtimestamp(int(ts_int), tz=timezone.utc)
    return f"{country}:{dt_utc.strftime('%Y-%m-%dT%H:%MZ')}"


def _norm_macro_title(title: str) -> str:
    t = str(title or "").strip()
    for prefix in ("美国", "英国", "欧元区", "日本", "中国"):
        if t.startswith(prefix):
            t = t[len(prefix):].strip()
            break
    return re.sub(r"[\W_]+", "", t.lower())


def _normalize_macro_event(ev: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not isinstance(ev, dict):
        return None
    title = str(ev.get("title") or "").strip()
    ts_int = int(float(ev.get("timestamp") or 0))
    if not title or ts_int <= 0:
        return None
    country, country_cn = _infer_macro_country(title, str(ev.get("country") or ""))
    slot_key = _canonical_macro_slot_key(country, ts_int)
    out = dict(ev)
    out["title"] = title
    out["country"] = country
    out["country_cn"] = country_cn
    out["timestamp"] = ts_int
    out["slot_key"] = slot_key
    if not out.get("release_time_utc"):
        out["release_time_utc"] = datetime.fromtimestamp(ts_int, tz=timezone.utc).isoformat()
    if not out.get("release_time_bj"):
        bj_tz = timezone(timedelta(hours=8))
        out["release_time_bj"] = datetime.fromtimestamp(ts_int, tz=bj_tz).strftime("%Y-%m-%d %H:%M 北京时间")
    return out


def _macro_titles_match(title_a: str, title_b: str) -> bool:
    na = _norm_macro_title(title_a)
    nb = _norm_macro_title(title_b)
    if not na or not nb:
        return False
    if na == nb or na in nb or nb in na:
        return True
    # 针对中英文混写（如 "CPI y/y" vs "CPI年率"、"制造业PMI初值" vs "制造业PMI"）做 2-gram 重叠判定
    ga = {na[i:i + 2] for i in range(max(1, len(na) - 1))}
    gb = {nb[i:i + 2] for i in range(max(1, len(nb) - 1))}
    if not ga or not gb:
        return False
    overlap = len(ga & gb) / float(min(len(ga), len(gb)))
    return overlap >= 0.5


def _merge_macro_calendar_events(raw_events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """按标准化 slot_key + 标题相似度合并去重宏观事件，保留更完整的实际值/预期值并补充前瞻说明。"""
    merged: List[Dict[str, Any]] = []
    for raw in raw_events:
        ev = _normalize_macro_event(raw)
        if ev is None:
            continue
        matched_idx: Optional[int] = None
        for idx, cur in enumerate(merged):
            if cur["slot_key"] != ev["slot_key"]:
                continue
            if _macro_titles_match(cur["title"], ev["title"]):
                matched_idx = idx
                break
        if matched_idx is None:
            merged.append(ev)
            continue

        cur = merged[matched_idx]
        # 优先保留带 event_id / actual / forecast / previous 的富事件，同时合入 DB 提供的 foresight
        for field in ("event_id", "actual", "forecast", "previous", "foresight"):
            if not str(cur.get(field) or "").strip() and str(ev.get(field) or "").strip():
                cur[field] = ev[field]
        cur["importance"] = max(int(cur.get("importance") or 1), int(ev.get("importance") or 1))
        cur["is_tier1_crypto_event"] = bool(cur.get("is_tier1_crypto_event") or ev.get("is_tier1_crypto_event"))
        # 若原条目缺少 source 或仅为通用回退名，则保留更具体来源
        if not cur.get("source") and ev.get("source"):
            cur["source"] = ev["source"]

    merged.sort(key=lambda e: (int(e.get("timestamp") or 0), -int(e.get("importance") or 0)))
    return merged


def _canonical_news_url(url: str) -> str:
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
        filtered_q = [
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=False)
            if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_QUERY_PARAMS
        ]
        clean_path = parts.path.rstrip("/")
        return urlunsplit((
            parts.scheme.lower(),
            parts.netloc.lower(),
            clean_path,
            urlencode(filtered_q),
            "",
        ))
    except Exception:
        return raw.split("?", 1)[0].rstrip("/").lower()


def _extract_news_fingerprint(title: str) -> Tuple[str, Set[str], Set[str]]:
    """提取资讯标题的精确归一化键、词/双字集合、与跨语种核心实体集合，用于高质量去重。"""
    t = str(title or "").strip().lower()
    norm_exact = "".join(ch for ch in t if ch.isalnum())[:48]

    mapped = t
    for src_kw, dst_kw in _SYNONYM_REPLACEMENTS:
        if src_kw in mapped:
            mapped = mapped.replace(src_kw, dst_kw)

    ascii_words = {
        w
        for w in re.findall(r"[a-z0-9]+", mapped)
        if len(w) >= 2 and w not in _EN_STOPWORDS
    }
    # 将 96.2 / 96.2亿 统一抽取整数主体 96，便于 "96.2亿美元" 与 "$96B" 对齐
    num_tokens = {n.split(".", 1)[0] for n in re.findall(r"\d+(?:\.\d+)?", mapped) if len(n.split(".", 1)[0]) >= 2}
    ascii_words |= num_tokens

    cjk_bigrams: Set[str] = set()
    for run in re.findall(r"[\u4e00-\u9fff]+", mapped):
        if len(run) == 1:
            cjk_bigrams.add(run)
        else:
            for i in range(len(run) - 1):
                cjk_bigrams.add(run[i:i + 2])

    entities: Set[str] = set(ascii_words)
    for kw in _HIGH_SIGNAL_CN_ENTITIES:
        if kw in mapped:
            entities.add(kw)

    all_tokens = ascii_words | cjk_bigrams
    return norm_exact, all_tokens, entities


def _is_duplicate_news_story(
    cand_url: str,
    cand_fp: Tuple[str, Set[str], Set[str]],
    picked_urls: Set[str],
    picked_fps: List[Tuple[str, Set[str], Set[str]]],
) -> bool:
    if cand_url and cand_url in picked_urls:
        return True
    cand_exact, cand_tokens, cand_entities = cand_fp
    for prev_exact, prev_tokens, prev_entities in picked_fps:
        if cand_exact and cand_exact == prev_exact:
            return True
        if cand_tokens and prev_tokens:
            min_len = min(len(cand_tokens), len(prev_tokens))
            if min_len >= 4:
                inter = len(cand_tokens & prev_tokens)
                union = len(cand_tokens | prev_tokens)
                jaccard = inter / float(union) if union else 0.0
                containment = inter / float(min_len)
                if jaccard >= 0.36 or containment >= 0.55:
                    return True
        # 跨语种同事件判定（例如英文 Cointelegraph 与中文 Odaily/PANews 报道同一则 SEC/WisdomTree 或 CertiK 新闻）
        shared_entities = cand_entities & prev_entities
        if len(shared_entities) >= 3:
            return True
    return False


def _db_macro_item_to_event(item: NewsIntelligenceItemModel) -> Optional[Dict[str, Any]]:
    """将 news_intelligence_items 中的 macro_calendar 记录转为 PlaybookWatcher/CIO 兼容的宏观事件字典。"""
    ev_dt = item.event_time or item.sort_time
    if ev_dt is None:
        return None
    if ev_dt.tzinfo is None:
        # 采集入库时本地 naive datetime 转 UTC
        ev_utc = ev_dt.astimezone(timezone.utc)
    else:
        ev_utc = ev_dt.astimezone(timezone.utc)
    bj_tz = timezone(timedelta(hours=8))
    ev_bj = ev_utc.astimezone(bj_tz)
    ts_int = int(ev_utc.timestamp())
    raw_title = str(item.title or "").strip()
    clean_title = raw_title
    if clean_title.startswith("【宏观日历】"):
        clean_title = clean_title[len("【宏观日历】"):].strip()
    if "（" in clean_title and clean_title.endswith("）"):
        clean_title = clean_title.rsplit("（", 1)[0].strip()
    country, country_cn = _infer_macro_country(clean_title or raw_title)
    return {
        "title": clean_title or raw_title,
        "country": country,
        "country_cn": country_cn,
        "timestamp": ts_int,
        "release_time_utc": ev_utc.isoformat(),
        "release_time_bj": ev_bj.strftime("%Y-%m-%d %H:%M 北京时间"),
        "importance": int(item.importance or 3),
        "is_tier1_crypto_event": int(item.importance or 3) >= 3,
        "slot_key": _canonical_macro_slot_key(country, ts_int),
        "source": item.source_name or "消息面分析日历",
        "foresight": (item.summary or "")[:200],
    }


async def get_macro_calendar_events_for_trading(
    session: AsyncSession,
    *,
    user_id: str,
    news_agent_id: Optional[str] = None,
    now: Optional[datetime] = None,
    lookback_hours: float = 6.0,
    lookahead_hours: float = 72.0,
) -> List[Dict[str, Any]]:
    """零外部网络阻塞：从「消息面分析」后台缓存 + 数据库读取高危宏观财经日历事件（统一去重、纠偏 country_cn 并合入前瞻）。"""
    from trader.playbook.live_news_fetcher import get_cached_macro_calendar_events

    now_utc = now or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)

    cache_res = get_cached_macro_calendar_events(
        now=now_utc,
        lookback_hours=lookback_hours,
        lookahead_hours=lookahead_hours,
    )
    raw_events: List[Dict[str, Any]] = list(cache_res.get("events") or [])

    since_dt = now_utc - timedelta(hours=max(lookback_hours + 24.0, 48.0))
    db_items, _ = await crud.list_recent_items_for_user(
        session,
        user_id,
        agent_id=news_agent_id,
        since=since_dt,
        event_types=["macro_calendar"],
        limit=40,
    )
    min_ts = (now_utc - timedelta(hours=lookback_hours)).timestamp()
    max_ts = (now_utc + timedelta(hours=lookahead_hours)).timestamp()
    for it in db_items:
        ev = _db_macro_item_to_event(it)
        if not ev:
            continue
        ev_ts = float(ev.get("timestamp") or 0)
        if not (min_ts <= ev_ts <= max_ts):
            continue
        raw_events.append(ev)

    return _merge_macro_calendar_events(raw_events)


async def build_playbook_news_bundle_from_db(
    session: AsyncSession,
    *,
    user_id: str,
    symbols: List[str],
    scope: str = "tactical",
    news_agent_id: Optional[str] = None,
    max_items: Optional[int] = None,
    lookback_hours: Optional[float] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """零外部 HTTP 阻塞：从「消息面分析」数据库与后台日历缓存组装 CIO Playbook 所需的资讯与宏观日历上下文。"""
    from trader.playbook.live_news_fetcher import (
        _ASSET_ALIASES,
        _MACRO_KEYWORDS,
        _extract_base_coins,
        format_macro_events_for_prompt,
    )

    now_utc = now or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)

    is_strategic = str(scope or "tactical").strip().lower() == "strategic"
    resolved_max = int(max_items or (14 if is_strategic else 8))
    resolved_lookback = float(lookback_hours or (96.0 if is_strategic else 48.0))
    since_dt = now_utc - timedelta(hours=resolved_lookback)
    base_coins = _extract_base_coins(symbols or [])
    base_coin_set = set(base_coins)

    rows, used_agent_ids = await crud.list_recent_items_for_user(
        session,
        user_id,
        agent_id=news_agent_id,
        since=since_dt,
        event_types=["news"],
        limit=100,
    )

    scored: List[Tuple[float, float, NewsIntelligenceItemModel]] = []
    for it in rows:
        title = str(it.title or "").strip()
        if not title:
            continue

        summary = str(it.summary or "").strip()
        hay = f"{title} {summary}".lower()
        score = float(int(it.importance or 1)) * 2.5

        rel_syms = [str(s).strip().upper() for s in (it.related_symbols or []) if str(s).strip()]
        if base_coin_set and (set(rel_syms) & base_coin_set):
            score += 6.0
        else:
            for coin in base_coins:
                aliases = _ASSET_ALIASES.get(coin, (coin.lower(),))
                if any(al in hay for al in aliases):
                    score += 5.0
                    break

        if any(kw in hay for kw in _MACRO_KEYWORDS):
            score += 3.5 if is_strategic else 2.0

        sort_dt = it.sort_time or it.ingested_at
        ts_val = sort_dt.timestamp() if sort_dt else 0.0
        scored.append((score, ts_val, it))

    # 先按相关度与时效排序，再贪心去重挑选（同一 URL / 高度相似标题 / 跨语种同事件只保留最高分版本，避免重复通稿挤占上下文）
    scored.sort(key=lambda tup: (tup[0], tup[1]), reverse=True)
    picked_rows: List[NewsIntelligenceItemModel] = []
    picked_urls: Set[str] = set()
    picked_fps: List[Tuple[str, Set[str], Set[str]]] = []
    for _, _, it in scored:
        if len(picked_rows) >= resolved_max:
            break
        cand_url = _canonical_news_url(it.source_url or "")
        cand_fp = _extract_news_fingerprint(str(it.title or ""))
        if _is_duplicate_news_story(cand_url, cand_fp, picked_urls, picked_fps):
            continue
        if cand_url:
            picked_urls.add(cand_url)
        picked_fps.append(cand_fp)
        picked_rows.append(it)

    picked_rows.sort(
        key=lambda it: (it.sort_time or it.ingested_at or datetime.min),
        reverse=True,
    )

    clean_items: List[Dict[str, Any]] = []
    digest_lines: List[str] = []
    sources_succeeded: List[str] = []
    sentiment_cn = {"bullish": "利多", "bearish": "利空", "neutral": "中性"}

    for it in picked_rows:
        src = (it.source_name or "消息面分析").strip()
        if src and src not in sources_succeeded:
            sources_succeeded.append(src)
        pub_dt = it.event_time or it.sort_time or it.ingested_at
        pub_str = pub_dt.strftime("%Y-%m-%d %H:%M") if pub_dt else "最新"
        sent = str(it.sentiment or "neutral").strip().lower()
        imp = int(it.importance or 1)
        summ = str(it.summary or "").strip()[:220]
        clean_items.append({
            "title": it.title,
            "summary": summ,
            "source": src,
            "url": it.source_url or "",
            "published_at": pub_str,
            "category": "crypto" if (it.related_symbols or []) else "macro",
            "sentiment": sent,
            "importance": imp,
            "related_symbols": list(it.related_symbols or []),
        })
        stars = "★" * max(1, min(3, imp))
        tag = sentiment_cn.get(sent, "中性")
        line = f"[{pub_str}][{src}][{stars}/{tag}] {it.title}"
        if summ and summ != it.title:
            line += f" — {summ}"
        digest_lines.append(line)

    macro_events = await get_macro_calendar_events_for_trading(
        session,
        user_id=user_id,
        news_agent_id=news_agent_id,
        now=now_utc,
        lookback_hours=6.0,
        lookahead_hours=72.0,
    )
    macro_digest = format_macro_events_for_prompt(macro_events, now=now_utc) if macro_events else ""

    if not digest_lines:
        if not used_agent_ids:
            digest_text = "（当前用户尚未在「消息面分析」创建/启用采集任务，本轮仅基于盘面与量化结构制定计划）"
        else:
            digest_text = "（「消息面分析」近 48h 暂无新增资讯入库，本轮以盘面技术与结构为主）"
    else:
        digest_text = "\n".join(digest_lines)

    return {
        "fetched_at": now_utc.isoformat(),
        "scope": scope,
        "source_mode": "news_intelligence_db",
        "news_agent_ids": used_agent_ids,
        "query_symbols": base_coins,
        "sources_succeeded": sources_succeeded or (["消息面分析"] if used_agent_ids else []),
        "sources_failed": {},
        "items": clean_items,
        "digest_text": digest_text,
        "macro_calendar": macro_events,
        "macro_calendar_digest": macro_digest,
    }

