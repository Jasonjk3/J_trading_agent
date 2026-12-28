"""CIO 计划制定前实时联网资讯采集器（多源并发 + 自动代理 + 零额外 LLM Token）。

仅在实盘/模拟盘 CIO 即将制定或修订作战计划表时触发（零 Token 守望轮询与历史回测不调用）：
- 并发拉取 PANews 中文加密资讯、华尔街见闻全球宏观快讯、Google News 动态标的检索、CoinDesk、Cointelegraph；
- 自动适配环境变量代理与 Windows 系统代理；
- 按授权标的与宏观催化相关性排序并压缩摘要长度，在保证时效参考的同时严格控制 Token 消耗。
"""
from __future__ import annotations

import asyncio
import email.utils
import html
import logging
import os
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple

import httpx

logger = logging.getLogger(__name__)

_BJ_TZ = timezone(timedelta(hours=8))

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")

# 宏观财经日历进程内缓存（15 分钟 TTL，兼顾零额外网络开销与数据公布后及时刷新公布值）
_MACRO_CALENDAR_CACHE: Dict[str, Any] = {
    "fetched_at_ts": 0.0,
    "events": [],
    "sources_succeeded": [],
    "sources_failed": {},
}

_COUNTRY_CODE_MAP: Dict[str, Tuple[str, str]] = {
    "US": ("US", "美国"),
    "USD": ("US", "美国"),
    "美国": ("US", "美国"),
    "EU": ("EU", "欧元区"),
    "EUR": ("EU", "欧元区"),
    "欧元区": ("EU", "欧元区"),
    "JP": ("JP", "日本"),
    "JPY": ("JP", "日本"),
    "日本": ("JP", "日本"),
    "CN": ("CN", "中国"),
    "CNY": ("CN", "中国"),
    "中国": ("CN", "中国"),
    "UK": ("UK", "英国"),
    "GB": ("UK", "英国"),
    "GBP": ("UK", "英国"),
    "英国": ("UK", "英国"),
}

# 对加密货币波动率分布影响最显著的四类美国一级定时宏观事件（仅此四类触发自动避险/重估联动，杜绝常规数据噪音刷版）
_TIER1_MACRO_EVENT_KEYWORDS: Tuple[str, ...] = (
    "非农", "non-farm", "nonfarm", "payroll",
    "失业率", "unemployment rate",
    "cpi", "消费者物价", "核心cpi",
    "pce", "个人消费支出",
    "fomc", "利率决议", "美联储", "federal funds rate", "fed chair", "鲍威尔", "powell",
)

_ASSET_ALIASES: Dict[str, Tuple[str, ...]] = {
    "BTC": ("btc", "bitcoin", "比特币", "大饼", "ibit", "fbtc"),
    "ETH": ("eth", "ethereum", "以太坊", "以太", "ether"),
    "SOL": ("sol", "solana", "索拉纳"),
    "BNB": ("bnb", "binance", "币安"),
    "DOGE": ("doge", "dogecoin", "狗狗币"),
    "XRP": ("xrp", "ripple", "瑞波"),
    "ADA": ("ada", "cardano"),
    "AVAX": ("avax", "avalanche"),
    "LINK": ("link", "chainlink"),
    "SUI": ("sui",),
    "TON": ("ton", "toncoin"),
    "OKB": ("okb", "okx"),
}

_MACRO_KEYWORDS: Tuple[str, ...] = (
    "美联储", "fed", "fomc", "cpi", "pce", "非农", "payroll", "降息", "加息",
    "通胀", "inflation", "美债", "treasury", "美元", "dxy", "etf", "sec",
    "监管", "regulation", "关税", "tariff", "央行", "利率", "rate", "宏观",
    "纳斯达克", "nasdaq", "标普", "s&p", "清算", "liquidation", "funding",
    "资金费率", "巨鲸", "whale", "黑客", "hack", "解锁", "unlock",
)


def _clean_text(raw: str, max_len: int = 160) -> str:
    text = html.unescape(str(raw or ""))
    text = _TAG_RE.sub(" ", text)
    text = _WS_RE.sub(" ", text).strip()
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def _extract_base_coins(symbols: Sequence[str]) -> List[str]:
    bases: List[str] = []
    seen = set()
    for raw in symbols or []:
        s = str(raw or "").strip().upper().replace("/", "-").replace("_", "-")
        if not s:
            continue
        if "-" in s:
            base = s.split("-")[0]
        else:
            base = s
            for quote in ("USDT", "USDC", "USD"):
                if base.endswith(quote) and len(base) > len(quote):
                    base = base[: -len(quote)]
                    break
        if base and base not in seen:
            seen.add(base)
            bases.append(base)
    return bases


def _resolve_proxy(explicit_proxy: Optional[str] = None) -> Optional[str]:
    if explicit_proxy:
        return explicit_proxy
    for env_key in ("NEWS_PROXY", "OKX_PROXY", "LLM_PROXY", "HTTPS_PROXY", "HTTP_PROXY"):
        val = (os.getenv(env_key) or "").strip()
        if val:
            return val
    try:
        sys_proxies = urllib.request.getproxies() or {}
        return sys_proxies.get("https") or sys_proxies.get("http") or None
    except Exception:
        return None


def _parse_rss_datetime(raw: str) -> Tuple[str, float]:
    text = (raw or "").strip()
    if not text:
        return "", 0.0
    try:
        dt = email.utils.parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt_utc = dt.astimezone(timezone.utc)
        return dt_utc.strftime("%Y-%m-%d %H:%M UTC"), dt_utc.timestamp()
    except Exception:
        pass
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt_utc = dt.astimezone(timezone.utc)
        return dt_utc.strftime("%Y-%m-%d %H:%M UTC"), dt_utc.timestamp()
    except Exception:
        return text[:24], 0.0


def _parse_rss_xml(
    xml_text: str,
    *,
    source_name: str,
    category: str,
    summary_len: int,
    limit: int = 15,
) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return items

    for node in root.findall(".//item")[:limit]:
        title = _clean_text(node.findtext("title") or "", max_len=140)
        if not title:
            continue
        link = (node.findtext("link") or "").strip()
        desc = _clean_text(node.findtext("description") or "", max_len=summary_len)
        # 避免摘要与标题完全重复
        if desc and (desc == title or title in desc[: len(title) + 10]):
            desc = ""
        pub_str, pub_ts = _parse_rss_datetime(node.findtext("pubDate") or "")
        # Google News RSS 标题常带 " - 媒体名" 后缀，提取更精确来源
        resolved_source = source_name
        src_el = node.find("source")
        if src_el is not None and (src_el.text or "").strip():
            resolved_source = f"{source_name}/{src_el.text.strip()}"
        items.append({
            "title": title,
            "summary": desc,
            "source": resolved_source,
            "url": link,
            "published_at": pub_str,
            "_ts": pub_ts,
            "category": category,
        })
    return items


def _parse_wallstreetcn_json(
    payload: Dict[str, Any],
    *,
    summary_len: int,
    limit: int = 15,
) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    rows = ((payload.get("data") or {}).get("items")) if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return items

    for row in rows[:limit]:
        if not isinstance(row, dict):
            continue
        raw_title = (row.get("title") or "").strip()
        raw_content = _clean_text(row.get("content_text") or row.get("content") or "", max_len=summary_len + 80)
        if not raw_title and not raw_content:
            continue
        title = _clean_text(raw_title or raw_content, max_len=110)
        summary = _clean_text(raw_content, max_len=summary_len) if raw_title else ""
        ts_val = 0.0
        pub_str = ""
        try:
            ts_int = int(row.get("display_time") or 0)
            if ts_int > 0:
                dt = datetime.fromtimestamp(ts_int, tz=timezone.utc)
                pub_str = dt.strftime("%Y-%m-%d %H:%M UTC")
                ts_val = float(ts_int)
        except Exception:
            pass
        uri = str(row.get("uri") or "").strip()
        items.append({
            "title": title,
            "summary": summary,
            "source": "华尔街见闻",
            "url": uri,
            "published_at": pub_str,
            "_ts": ts_val,
            "category": "macro",
        })
    return items


def _relevance_score(
    item: Dict[str, Any],
    base_coins: Sequence[str],
    scope: Literal["tactical", "strategic"],
) -> float:
    haystack = f"{item.get('title', '')} {item.get('summary', '')}".lower()
    score = 0.0
    matched_symbols: List[str] = []

    for coin in base_coins:
        aliases = _ASSET_ALIASES.get(coin, (coin.lower(),))
        if any(alias in haystack for alias in aliases):
            score += 4.5
            matched_symbols.append(coin)

    macro_hits = sum(1 for kw in _MACRO_KEYWORDS if kw in haystack)
    if scope == "strategic":
        score += min(macro_hits, 4) * 2.5
    else:
        score += min(macro_hits, 3) * 1.5

    if item.get("category") == "crypto":
        score += 1.2
    elif item.get("category") == "macro" and scope == "strategic":
        score += 1.5

    item["_matched_symbols"] = matched_symbols
    return score


async def _fetch_single_source(
    client: httpx.AsyncClient,
    *,
    name: str,
    url: str,
    kind: Literal["rss", "wscn"],
    category: str,
    summary_len: int,
) -> Tuple[str, List[Dict[str, Any]], Optional[str]]:
    try:
        resp = await client.get(url)
        if resp.status_code != 200:
            return name, [], f"HTTP {resp.status_code}"
        if kind == "wscn":
            parsed = _parse_wallstreetcn_json(resp.json(), summary_len=summary_len)
        else:
            parsed = _parse_rss_xml(
                resp.text,
                source_name=name,
                category=category,
                summary_len=summary_len,
            )
        return name, parsed, None
    except Exception as exc:
        return name, [], f"{type(exc).__name__}: {exc}"


def _format_cal_val(val: Any, unit: str = "") -> str:
    text = str(val or "").strip()
    if not text:
        return ""
    u = str(unit or "").strip()
    if u and u not in text:
        return f"{text}{u}"
    return text


# 对非美经济体（欧/日/中/英）3 星事件的宏观相关性过滤（过滤掉个股财报、航展等与加密无关的噪声事件）
_NON_US_MACRO_RELEVANT_KEYWORDS: Tuple[str, ...] = (
    "央行", "利率", "降息", "加息", "降准", "cpi", "ppi", "pce", "gdp",
    "通胀", "失业率", "pmi", "财政", "关税", "贸易", "外汇储备",
    "boj", "ecb", "boe", "central bank", "interest rate", "inflation",
)


def _is_tier1_macro_event(
    country_code: str,
    title: str,
    importance: int,
    *,
    calendar_type: str = "FD",
) -> bool:
    """判断是否为足以改变加密波动率分布的美国四大一线宏观事件（NFP 非农/失业率、CPI、PCE、FOMC/鲍威尔）。"""
    if str(country_code or "").upper() != "US":
        return False
    lowered = str(title or "").lower()
    if any(kw in lowered for kw in _TIER1_MACRO_EVENT_KEYWORDS):
        # 失业率/美联储等宽泛词要求 importance >= 2（核心 NFP/CPI/PCE/FOMC/鲍威尔无论星级均命中）
        if importance >= 2 or any(
            core in lowered
            for core in ("非农", "non-farm", "nonfarm", "payroll", "cpi", "pce", "fomc", "利率决议", "鲍威尔", "powell")
        ):
            return True
    return False


def _parse_wallstreetcn_calendar(
    payload: Dict[str, Any],
    *,
    now_utc: datetime,
    lookback_hours: float = 6.0,
    lookahead_hours: float = 72.0,
) -> List[Dict[str, Any]]:
    """解析华尔街见闻宏观财经日历 JSON。"""
    rows = ((payload.get("data") or {}).get("items")) if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return []

    min_ts = (now_utc - timedelta(hours=lookback_hours)).timestamp()
    max_ts = (now_utc + timedelta(hours=lookahead_hours)).timestamp()
    events: List[Dict[str, Any]] = []

    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get("deleted_at"):
            continue
        try:
            pub_ts = int(row.get("public_date") or 0)
        except Exception:
            continue
        if pub_ts <= 0 or pub_ts < min_ts or pub_ts > max_ts:
            continue

        raw_cid = str(row.get("country_id") or row.get("country") or "").strip().upper()
        raw_country = str(row.get("country") or "").strip()
        mapped = _COUNTRY_CODE_MAP.get(raw_cid) or _COUNTRY_CODE_MAP.get(raw_country)
        if not mapped:
            continue
        country_code, country_cn = mapped

        try:
            importance = int(row.get("importance") or 1)
        except Exception:
            importance = 1

        raw_title = _clean_text(row.get("title") or row.get("event") or "", max_len=120)
        if not raw_title:
            continue

        # 仅保留加密高敏感事件：美国 >=2 星（优先 3 星）；其他主要经济体仅保留与宏观/央行直接相关的 3 星事件
        cal_type = str(row.get("calendar_type") or "FD").upper()
        tier1 = _is_tier1_macro_event(country_code, raw_title, importance, calendar_type=cal_type)
        if country_code == "US":
            if importance < 2 and not tier1:
                continue
        else:
            lowered_t = raw_title.lower()
            is_non_us_macro = any(kw in lowered_t for kw in _NON_US_MACRO_RELEVANT_KEYWORDS)
            if not (importance >= 3 and (tier1 or is_non_us_macro)):
                continue

        dt_utc = datetime.fromtimestamp(pub_ts, tz=timezone.utc)
        dt_bj = dt_utc.astimezone(_BJ_TZ)
        unit = str(row.get("unit") or "").strip()
        display_title = raw_title if raw_title.startswith(country_cn) else f"{country_cn} {raw_title}"
        slot_key = f"{country_code}:{dt_utc.strftime('%Y-%m-%dT%H:%MZ')}"
        events.append({
            "event_id": f"wscn:{row.get('id') or pub_ts}",
            "slot_key": slot_key,
            "title": display_title,
            "country": country_code,
            "country_cn": country_cn,
            "importance": max(1, min(3, importance)),
            "is_tier1_crypto_event": tier1,
            "timestamp": pub_ts,
            "release_time_utc": dt_utc.isoformat(),
            "release_time_bj": dt_bj.strftime("%Y-%m-%d %H:%M 北京时间"),
            "actual": _format_cal_val(row.get("actual"), unit),
            "forecast": _format_cal_val(row.get("forecast"), unit),
            "previous": _format_cal_val(row.get("previous"), unit),
            "foresight": _clean_text(row.get("foresight") or "", max_len=100),
            "source": "华尔街见闻日历",
        })
    return events


def _parse_forexfactory_calendar(
    items: Any,
    *,
    now_utc: datetime,
    lookback_hours: float = 6.0,
    lookahead_hours: float = 72.0,
) -> List[Dict[str, Any]]:
    """解析 ForexFactory 官方免费周度财经日历 JSON（作为双源兜底）。"""
    if not isinstance(items, list):
        return []

    min_ts = (now_utc - timedelta(hours=lookback_hours)).timestamp()
    max_ts = (now_utc + timedelta(hours=lookahead_hours)).timestamp()
    impact_map = {"high": 3, "medium": 2, "low": 1}
    events: List[Dict[str, Any]] = []

    for idx, row in enumerate(items):
        if not isinstance(row, dict):
            continue
        raw_country = str(row.get("country") or "").strip().upper()
        mapped = _COUNTRY_CODE_MAP.get(raw_country)
        if not mapped:
            continue
        country_code, country_cn = mapped

        impact_str = str(row.get("impact") or "").strip().lower()
        importance = impact_map.get(impact_str, 1)
        raw_title = _clean_text(row.get("title") or "", max_len=120)
        if not raw_title:
            continue

        tier1 = _is_tier1_macro_event(country_code, raw_title, importance)
        if country_code == "US":
            if importance < 2 and not tier1:
                continue
        else:
            lowered_t = raw_title.lower()
            is_non_us_macro = any(kw in lowered_t for kw in _NON_US_MACRO_RELEVANT_KEYWORDS)
            if not (importance >= 3 and (tier1 or is_non_us_macro)):
                continue

        raw_date = str(row.get("date") or "").strip()
        if not raw_date:
            continue
        try:
            dt = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            dt_utc = dt.astimezone(timezone.utc)
        except Exception:
            continue
        pub_ts = int(dt_utc.timestamp())
        if pub_ts < min_ts or pub_ts > max_ts:
            continue

        dt_bj = dt_utc.astimezone(_BJ_TZ)
        slot_key = f"{country_code}:{dt_utc.strftime('%Y-%m-%dT%H:%MZ')}"
        events.append({
            "event_id": f"ff:{country_code}:{pub_ts}:{idx}",
            "slot_key": slot_key,
            "title": f"{country_cn} {raw_title}",
            "country": country_code,
            "country_cn": country_cn,
            "importance": importance,
            "is_tier1_crypto_event": tier1,
            "timestamp": pub_ts,
            "release_time_utc": dt_utc.isoformat(),
            "release_time_bj": dt_bj.strftime("%Y-%m-%d %H:%M 北京时间"),
            "actual": str(row.get("actual") or "").strip(),
            "forecast": str(row.get("forecast") or "").strip(),
            "previous": str(row.get("previous") or "").strip(),
            "foresight": "",
            "source": "ForexFactory",
        })
    return events


def _merge_macro_calendar_events(
    wscn_events: List[Dict[str, Any]],
    ff_events: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """合并双源宏观日历：同国家同时段优先保留中文华尔街见闻日历，缺失时段由 ForexFactory 补齐。"""
    merged: List[Dict[str, Any]] = []
    seen_title_keys = set()
    wscn_slots = set()

    for ev in wscn_events:
        tkey = (ev["slot_key"], re.sub(r"[\W_]+", "", ev["title"].lower())[:24])
        if tkey in seen_title_keys:
            continue
        seen_title_keys.add(tkey)
        wscn_slots.add(ev["slot_key"])
        merged.append(ev)

    for ev in ff_events:
        # 若该国家该分钟已有华尔街见闻日历覆盖，则仅补充 WSCN 未覆盖的时段，避免中英文重复列出同一批非农数据
        if ev["slot_key"] in wscn_slots:
            continue
        tkey = (ev["slot_key"], re.sub(r"[\W_]+", "", ev["title"].lower())[:24])
        if tkey in seen_title_keys:
            continue
        seen_title_keys.add(tkey)
        merged.append(ev)

    merged.sort(key=lambda x: (int(x.get("timestamp") or 0), -int(x.get("importance") or 0)))
    return merged


def format_macro_events_for_prompt(
    events: Sequence[Dict[str, Any]],
    *,
    now: Optional[datetime] = None,
    max_items: int = 10,
) -> str:
    """将结构化宏观日历格式化为带实时倒计时与前值/预期/公布值的中文高亮摘要。"""
    if not events:
        return ""
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    now_ts = now_utc.timestamp()

    # 兜底去重：防止调用方传入未合并的重复同槽位事件
    deduped: List[Dict[str, Any]] = []
    seen_keys: set = set()
    for ev in events:
        if not isinstance(ev, dict):
            continue
        ts_val = int(float(ev.get("timestamp") or 0))
        country = str(ev.get("country") or "US").upper()
        norm_t = re.sub(r"[\W_]+", "", str(ev.get("title") or "").lower())[:24]
        sig = (country, ts_val // 60, norm_t)
        if sig in seen_keys:
            continue
        seen_keys.add(sig)
        deduped.append(ev)

    # 优先展示高危 3 星 / 一线事件，再补充美国 2 星事件，总条数受控以节省 Token
    prioritized = sorted(
        deduped,
        key=lambda x: (
            0 if x.get("is_tier1_crypto_event") else 1,
            -int(x.get("importance") or 0),
            abs(float(x.get("timestamp") or 0) - now_ts),
        ),
    )[:max_items]
    prioritized.sort(key=lambda x: int(x.get("timestamp") or 0))

    lines: List[str] = []
    for ev in prioritized:
        ts = int(ev.get("timestamp") or 0)
        delta_min = int(round((ts - now_ts) / 60.0))
        has_actual = bool(str(ev.get("actual") or "").strip())
        if delta_min > 0:
            hours, mins = divmod(delta_min, 60)
            timing = f"距今 {hours}小时{mins}分" if hours > 0 else f"距今仅 {mins}分钟"
            status_tag = "⚠️ 即将公布" if delta_min <= 360 else "预告"
        else:
            ago = abs(delta_min)
            hours, mins = divmod(ago, 60)
            timing = f"已公布 {hours}小时{mins}分前" if hours > 0 else f"刚刚公布 {mins}分钟前"
            if has_actual:
                status_tag = "📢 已公布"
            elif ago >= 10:
                status_tag = "📢 已过公布时间(实际值暂缺)"
            else:
                status_tag = "📢 刚刚落地(待回传实际值)"

        stars = "★" * max(1, min(3, int(ev.get("importance") or 2)))
        tier_prefix = "【高危 " + stars + "】" if ev.get("is_tier1_crypto_event") else f"【{stars}】"

        metrics: List[str] = []
        if has_actual:
            metrics.append(f"公布值: {ev['actual']}")
        elif delta_min <= -10:
            metrics.append("实际值: 数据源暂未回传(已过期事件，严禁当作未公布或臆测结果)")
        if ev.get("forecast"):
            metrics.append(f"预期: {ev['forecast']}")
        if ev.get("previous"):
            metrics.append(f"前值: {ev['previous']}")
        metrics_str = f" | {' / '.join(metrics)}" if metrics else ""

        line = (
            f"- {tier_prefix}[{status_tag}·{timing}] {ev.get('release_time_bj', '')} | "
            f"{ev.get('title', '')}{metrics_str}"
        )
        lines.append(line)
    return "\n".join(lines)


async def fetch_macro_economic_calendar(
    *,
    now: Optional[datetime] = None,
    lookback_hours: float = 6.0,
    lookahead_hours: float = 72.0,
    timeout: float = 7.0,
    proxy: Optional[str] = None,
    cache_ttl_seconds: int = 900,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """双源并发拉取未来 72h + 过去 6h 高危宏观财经日历（华尔街见闻日历 + ForexFactory），带智能缓存。"""
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    now_ts = now_utc.timestamp()

    # 若缓存有效，且不存在「刚公布 25 分钟内但尚未拿到 actual 公布值」的一线事件，则直接命中缓存
    cached_ts = float(_MACRO_CALENDAR_CACHE.get("fetched_at_ts") or 0.0)
    cached_events = list(_MACRO_CALENDAR_CACHE.get("events") or [])
    needs_actual_refresh = any(
        ev.get("is_tier1_crypto_event")
        and not ev.get("actual")
        and 0 <= (now_ts - float(ev.get("timestamp") or 0)) <= 1500
        for ev in cached_events
    )
    if (
        not force_refresh
        and cached_events
        and (now_ts - cached_ts) < cache_ttl_seconds
        and not needs_actual_refresh
    ):
        # 过滤到当前时间窗口并实时重算倒计时
        min_ts = (now_utc - timedelta(hours=lookback_hours)).timestamp()
        max_ts = (now_utc + timedelta(hours=lookahead_hours)).timestamp()
        windowed = [e for e in cached_events if min_ts <= float(e.get("timestamp") or 0) <= max_ts]
        return {
            "fetched_at": datetime.fromtimestamp(cached_ts, tz=timezone.utc).isoformat(),
            "from_cache": True,
            "sources_succeeded": list(_MACRO_CALENDAR_CACHE.get("sources_succeeded") or []),
            "sources_failed": dict(_MACRO_CALENDAR_CACHE.get("sources_failed") or {}),
            "events": windowed,
            "digest_text": format_macro_events_for_prompt(windowed, now=now_utc),
        }

    start_ts = int((now_utc - timedelta(hours=max(lookback_hours, 12.0))).timestamp())
    end_ts = int((now_utc + timedelta(hours=max(lookahead_hours, 72.0))).timestamp())
    wscn_url = f"https://api-one-wscn.awtmt.com/apiv1/finance/macrodatas?start={start_ts}&end={end_ts}"
    ff_urls = ["https://nfs.faireconomy.media/ff_calendar_thisweek.json"]
    # 周五~周日额外拉取下周日历，确保 72 小时前瞻覆盖下周一/周二
    if now_utc.weekday() >= 4:
        ff_urls.append("https://nfs.faireconomy.media/ff_calendar_nextweek.json")

    resolved_proxy = _resolve_proxy(proxy)
    client_kwargs: Dict[str, Any] = {
        "timeout": timeout,
        "follow_redirects": True,
        "verify": False,
        "headers": {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AgentTrading-CIO/1.0",
            "Accept": "application/json, text/plain, */*",
        },
    }
    if resolved_proxy:
        client_kwargs["proxy"] = resolved_proxy

    wscn_events: List[Dict[str, Any]] = []
    ff_events: List[Dict[str, Any]] = []
    succeeded: List[str] = []
    failed: Dict[str, str] = {}

    async def _get_wscn(client: httpx.AsyncClient):
        try:
            resp = await client.get(wscn_url)
            if resp.status_code != 200:
                failed["华尔街见闻日历"] = f"HTTP {resp.status_code}"
                return
            parsed = _parse_wallstreetcn_calendar(
                resp.json(),
                now_utc=now_utc,
                lookback_hours=lookback_hours,
                lookahead_hours=lookahead_hours,
            )
            wscn_events.extend(parsed)
            succeeded.append("华尔街见闻日历")
        except Exception as exc:
            failed["华尔街见闻日历"] = f"{type(exc).__name__}: {exc}"

    async def _get_ff(client: httpx.AsyncClient, url: str, tag: str, optional: bool = False):
        try:
            resp = await client.get(url)
            if resp.status_code != 200:
                if not optional:
                    failed[tag] = f"HTTP {resp.status_code}"
                return
            parsed = _parse_forexfactory_calendar(
                resp.json(),
                now_utc=now_utc,
                lookback_hours=lookback_hours,
                lookahead_hours=lookahead_hours,
            )
            ff_events.extend(parsed)
            succeeded.append(tag)
        except Exception as exc:
            if not optional:
                failed[tag] = f"{type(exc).__name__}: {exc}"

    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            tasks = [_get_wscn(client)]
            for i, u in enumerate(ff_urls):
                tasks.append(_get_ff(client, u, "ForexFactory" if i == 0 else "ForexFactory下周", optional=(i > 0)))
            await asyncio.gather(*tasks)
    except Exception as exc:
        logger.warning("拉取宏观财经日历异常: %s", exc)
        failed["calendar_client"] = str(exc)

    merged = _merge_macro_calendar_events(wscn_events, ff_events)
    if succeeded:
        _MACRO_CALENDAR_CACHE["fetched_at_ts"] = now_ts
        _MACRO_CALENDAR_CACHE["events"] = merged
        _MACRO_CALENDAR_CACHE["sources_succeeded"] = succeeded
        _MACRO_CALENDAR_CACHE["sources_failed"] = failed

    return {
        "fetched_at": now_utc.isoformat(),
        "from_cache": False,
        "sources_succeeded": succeeded,
        "sources_failed": failed,
        "events": merged,
        "digest_text": format_macro_events_for_prompt(merged, now=now_utc),
    }


def get_cached_macro_calendar_events(
    *,
    now: Optional[datetime] = None,
    lookback_hours: float = 6.0,
    lookahead_hours: float = 72.0,
) -> Dict[str, Any]:
    """纯内存零网络读取由「消息面分析」后台 Worker 维护的宏观财经日历缓存。"""
    now_utc = now or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    cached_events = list(_MACRO_CALENDAR_CACHE.get("events") or [])
    cached_ts = float(_MACRO_CALENDAR_CACHE.get("fetched_at_ts") or 0.0)
    min_ts = (now_utc - timedelta(hours=lookback_hours)).timestamp()
    max_ts = (now_utc + timedelta(hours=lookahead_hours)).timestamp()
    windowed = [e for e in cached_events if min_ts <= float(e.get("timestamp") or 0) <= max_ts]
    return {
        "fetched_at": datetime.fromtimestamp(cached_ts, tz=timezone.utc).isoformat() if cached_ts > 0 else None,
        "from_cache": True,
        "sources_succeeded": list(_MACRO_CALENDAR_CACHE.get("sources_succeeded") or []),
        "sources_failed": dict(_MACRO_CALENDAR_CACHE.get("sources_failed") or {}),
        "events": windowed,
        "digest_text": format_macro_events_for_prompt(windowed, now=now_utc) if windowed else "",
    }


async def fetch_live_web_news(
    symbols: Sequence[str],
    *,
    scope: Literal["tactical", "strategic"] = "tactical",
    max_items: Optional[int] = None,
    timeout: float = 7.0,
    proxy: Optional[str] = None,
) -> Dict[str, Any]:
    """实时联网拉取与授权标的及宏观相关的最新资讯 + 未来 72 小时高危宏观财经日历。"""
    base_coins = _extract_base_coins(symbols)
    target_limit = max_items or (10 if scope == "strategic" else 7)
    summary_len = 140 if scope == "strategic" else 100

    # 动态构造 Google News 中文检索词（覆盖授权标的 + 宏观催化）
    query_terms: List[str] = []
    for coin in base_coins[:4]:
        query_terms.append(coin)
        aliases = _ASSET_ALIASES.get(coin)
        if aliases:
            for al in aliases:
                if any("\u4e00" <= ch <= "\u9fff" for ch in al):
                    query_terms.append(al)
                    break
    if scope == "strategic":
        query_terms.extend(["美联储", "非农", "CPI", "加密", "ETF"])
    else:
        query_terms.extend(["加密货币", "美联储", "非农"])
    q_encoded = urllib.parse.quote(" OR ".join(query_terms) or "BTC OR 比特币 OR 美联储 OR 非农")

    sources: List[Tuple[str, str, Literal["rss", "wscn"], str]] = [
        ("Odaily星球日报", "https://rss.odaily.news/rss/newsflash", "rss", "crypto"),
        ("PANews", "https://www.panewslab.com/rss.xml", "rss", "crypto"),
        (
            "GoogleNews",
            f"https://news.google.com/rss/search?q={q_encoded}&hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
            "rss",
            "crypto",
        ),
        (
            "华尔街见闻",
            "https://api-one-wscn.awtmt.com/apiv1/content/lives?channel=global-channel&client=pc&limit=15",
            "wscn",
            "macro",
        ),
        ("Cointelegraph", "https://cointelegraph.com/rss", "rss", "crypto"),
        ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/", "rss", "crypto"),
    ]

    resolved_proxy = _resolve_proxy(proxy)
    client_kwargs: Dict[str, Any] = {
        "timeout": timeout,
        "follow_redirects": True,
        "verify": False,
        "headers": {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AgentTrading-CIO/1.0",
            "Accept": "application/rss+xml, application/xml, application/json, text/xml;q=0.9, */*;q=0.8",
        },
    }
    if resolved_proxy:
        client_kwargs["proxy"] = resolved_proxy

    succeeded: List[str] = []
    failed: Dict[str, str] = {}
    all_items: List[Dict[str, Any]] = []
    macro_calendar_res: Dict[str, Any] = {"events": [], "digest_text": "", "sources_succeeded": [], "sources_failed": {}}

    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            news_task = asyncio.gather(
                *(
                    _fetch_single_source(
                        client,
                        name=name,
                        url=url,
                        kind=kind,
                        category=cat,
                        summary_len=summary_len,
                    )
                    for name, url, kind, cat in sources
                )
            )
            cal_task = fetch_macro_economic_calendar(
                lookback_hours=6.0,
                lookahead_hours=120.0 if scope == "strategic" else 72.0,
                timeout=timeout,
                proxy=resolved_proxy,
            )
            results, macro_calendar_res = await asyncio.gather(news_task, cal_task)
        for name, items, err in results:
            if err:
                failed[name] = err
            else:
                succeeded.append(name)
                all_items.extend(items)
        for cal_src in macro_calendar_res.get("sources_succeeded") or []:
            if cal_src not in succeeded:
                succeeded.append(cal_src)
        for cal_src, cal_err in (macro_calendar_res.get("sources_failed") or {}).items():
            failed[cal_src] = cal_err
    except Exception as exc:
        logger.warning("联网查询最新资讯异常: %s", exc)
        failed["client"] = str(exc)

    # 按标题规范化去重
    deduped: List[Dict[str, Any]] = []
    seen_keys = set()
    for item in all_items:
        norm_title = re.sub(r"[\W_]+", "", str(item.get("title") or "").lower())[:48]
        if not norm_title or norm_title in seen_keys:
            continue
        seen_keys.add(norm_title)
        item["_score"] = _relevance_score(item, base_coins, scope)
        deduped.append(item)

    # 排序：先按相关性分桶，再按发布时间倒序（兼顾强相关与最新快讯）
    deduped.sort(key=lambda x: (x.get("_score", 0.0), x.get("_ts", 0.0)), reverse=True)

    # 确保至少保留部分宏观来源与高相关加密来源
    selected: List[Dict[str, Any]] = []
    selected_titles = set()
    macro_quota = 3 if scope == "strategic" else 2
    macro_picked = 0
    for it in deduped:
        if len(selected) >= target_limit:
            break
        if it.get("category") == "macro" and macro_picked < macro_quota:
            selected.append(it)
            selected_titles.add(it["title"])
            macro_picked += 1
    for it in deduped:
        if len(selected) >= target_limit:
            break
        if it["title"] in selected_titles:
            continue
        selected.append(it)
        selected_titles.add(it["title"])

    # 按时间倒序展示给模型与前端
    selected.sort(key=lambda x: x.get("_ts", 0.0), reverse=True)

    clean_items: List[Dict[str, Any]] = []
    digest_lines: List[str] = []
    for it in selected:
        pub = it.get("published_at") or ""
        src = it.get("source") or "Web"
        title = it.get("title") or ""
        summ = it.get("summary") or ""
        clean_items.append({
            "title": title,
            "summary": summ,
            "source": src,
            "url": it.get("url") or "",
            "published_at": pub,
            "category": it.get("category") or "crypto",
        })
        line = f"[{pub or '最新'}][{src}] {title}"
        if summ:
            line += f" — {summ}"
        digest_lines.append(line)

    fetched_at = datetime.now(timezone.utc).isoformat()
    return {
        "fetched_at": fetched_at,
        "scope": scope,
        "query_symbols": base_coins,
        "sources_succeeded": succeeded,
        "sources_failed": failed,
        "items": clean_items,
        "digest_text": "\n".join(digest_lines) if digest_lines else "（本次联网查询暂未获取到可用资讯，请结合盘面谨慎规划）",
        "macro_calendar": macro_calendar_res.get("events") or [],
        "macro_calendar_digest": macro_calendar_res.get("digest_text") or "",
    }


# ---------------------------------------------------------------------------
# 消息面分析板块：免 Key 实时市场脉搏（恐慌贪婪指数 FGI + 宏观日历）与多源资讯采集
# ---------------------------------------------------------------------------

_FGI_CACHE: Dict[str, Any] = {
    "fetched_at_ts": 0.0,
    "data": None,
}

_FGI_CLASS_CN: Dict[str, str] = {
    "extreme fear": "极度恐慌",
    "fear": "恐慌",
    "neutral": "中性",
    "greed": "贪婪",
    "extreme greed": "极度贪婪",
}

_BULLISH_LEXICON: Tuple[str, ...] = (
    "净流入", "增持", "买入", "批准", "获批", "降息", "鸽派", "反弹", "突破", "新高",
    "利好", "放水", "宽松", "看涨", "上调", "合作", "上线", "机构入场", "回购", "质押增长",
    "inflow", "surge", "rally", "bullish", "approve", "approved", "rate cut", "dovish", "breakout", "adoption",
)

_BEARISH_LEXICON: Tuple[str, ...] = (
    "净流出", "抛售", "减持", "被盗", "黑客", "攻击", "加息", "鹰派", "暴跌", "跌破", "新低",
    "利空", "收紧", "看跌", "下调", "起诉", "调查", "罚款", "破产", "清算", "爆仓", "制裁", "推迟",
    "outflow", "plunge", "crash", "bearish", "hack", "exploit", "lawsuit", "rate hike", "hawkish", "liquidation",
)

_HIGH_IMPORTANCE_LEXICON: Tuple[str, ...] = (
    "非农", "cpi", "pce", "fomc", "美联储", "鲍威尔", "降息", "加息", "利率决议", "失业率",
    "sec", "etf", "黑客", "被盗", "破产", "爆仓", "清算", "特朗普", "关税", "央行",
    "non-farm", "payroll", "fed ", "powell", "hack", "exploit", "approval",
)

_SECTOR_QUERY_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "crypto": ("比特币", "以太坊", "加密货币", "BTC", "ETH"),
    "macro_calendar": ("非农", "CPI", "美联储", "利率决议"),
    "macro": ("美联储", "通胀", "美债", "降息", "宏观"),
    "etf_flow": ("ETF", "净流入", "贝莱德", "机构"),
    "regulation": ("SEC", "监管", "法案", "合规"),
    "onchain": ("巨鲸", "清算", "资金费率", "链上"),
    "market_sentiment": ("加密市场", "恐慌", "清算", "资金"),
    "banking": ("银行", "美联储", "流动性"),
    "securities": ("美股", "纳斯达克", "券商"),
    "fund": ("基金", "ETF", "资管"),
    "fintech": ("稳定币", "支付", "金融科技"),
    "insurance": ("保险", "金融"),
}


def extract_related_symbols(text: str) -> List[str]:
    """从标题与摘要中提取关联加密标的（如 BTC / ETH / SOL）。"""
    hay = str(text or "").lower()
    matched: List[str] = []
    for coin, aliases in _ASSET_ALIASES.items():
        if any(al in hay for al in aliases):
            matched.append(coin)
    return matched[:6]


def classify_news_sentiment_and_importance(
    title: str,
    summary: str = "",
    *,
    is_tier1_macro: bool = False,
) -> Tuple[Literal["bullish", "bearish", "neutral"], int]:
    """基于金融词典的零 Token 情绪方向与重要度（1-3星）基线判定。"""
    text = f"{title or ''} {summary or ''}".lower()
    bull_hits = sum(1 for kw in _BULLISH_LEXICON if kw in text)
    bear_hits = sum(1 for kw in _BEARISH_LEXICON if kw in text)

    sentiment: Literal["bullish", "bearish", "neutral"] = "neutral"
    if bull_hits > bear_hits and bull_hits > 0:
        sentiment = "bullish"
    elif bear_hits > bull_hits and bear_hits > 0:
        sentiment = "bearish"

    if is_tier1_macro or any(kw in text for kw in _HIGH_IMPORTANCE_LEXICON):
        importance = 3
    elif extract_related_symbols(text) or any(kw in text for kw in _MACRO_KEYWORDS):
        importance = 2
    else:
        importance = 1
    return sentiment, importance


async def fetch_fear_and_greed_index(
    *,
    timeout: float = 6.0,
    proxy: Optional[str] = None,
    cache_ttl_seconds: int = 900,
    force_refresh: bool = False,
) -> Optional[Dict[str, Any]]:
    """拉取 Alternative.me 免费免 Key 加密恐慌贪婪指数（带 15 分钟缓存与近 7 日走势）。"""
    now_ts = datetime.now(timezone.utc).timestamp()
    if (
        not force_refresh
        and _FGI_CACHE.get("data") is not None
        and (now_ts - float(_FGI_CACHE.get("fetched_at_ts") or 0.0)) < cache_ttl_seconds
    ):
        return dict(_FGI_CACHE["data"])

    resolved_proxy = _resolve_proxy(proxy)
    client_kwargs: Dict[str, Any] = {
        "timeout": timeout,
        "follow_redirects": True,
        "verify": False,
        "headers": {"User-Agent": "Mozilla/5.0 AgentTrading-Intel/1.0"},
    }
    if resolved_proxy:
        client_kwargs["proxy"] = resolved_proxy

    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            resp = await client.get("https://api.alternative.me/fng/?limit=7")
            if resp.status_code != 200:
                return _FGI_CACHE.get("data")
            payload = resp.json()
        rows = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(rows, list) or not rows:
            return _FGI_CACHE.get("data")

        latest = rows[0]
        val = int(latest.get("value") or 50)
        cls_en = str(latest.get("value_classification") or "Neutral")
        cls_cn = _FGI_CLASS_CN.get(cls_en.lower(), cls_en)
        prev_val = int(rows[1].get("value")) if len(rows) > 1 and rows[1].get("value") is not None else val
        history: List[Dict[str, Any]] = []
        for r in reversed(rows[:7]):
            try:
                ts_i = int(r.get("timestamp") or 0)
                dt_str = datetime.fromtimestamp(ts_i, tz=_BJ_TZ).strftime("%m-%d") if ts_i > 0 else ""
                history.append({
                    "value": int(r.get("value") or 0),
                    "classification": str(r.get("value_classification") or ""),
                    "date": dt_str,
                })
            except Exception:
                continue

        result = {
            "value": val,
            "classification": cls_en,
            "classificationCn": cls_cn,
            "change1d": val - prev_val,
            "history7d": history,
            "source": "Alternative.me",
            "updatedAt": datetime.now(timezone.utc).isoformat(),
        }
        _FGI_CACHE["fetched_at_ts"] = now_ts
        _FGI_CACHE["data"] = result
        return dict(result)
    except Exception as exc:
        logger.debug("拉取 Alternative.me 恐慌贪婪指数失败: %s", exc)
        return _FGI_CACHE.get("data")


async def fetch_market_intelligence_pulse(
    *,
    timeout: float = 6.0,
    proxy: Optional[str] = None,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """消息面分析首页实时情报脉搏：加密恐慌贪婪指数 + 未来 72h 高危宏观日历 + 免 Key 数据源健康状态。"""
    now_utc = datetime.now(timezone.utc)
    fgi_res, cal_res = await asyncio.gather(
        fetch_fear_and_greed_index(timeout=timeout, proxy=proxy, force_refresh=force_refresh),
        fetch_macro_economic_calendar(
            now=now_utc,
            lookback_hours=6.0,
            lookahead_hours=72.0,
            timeout=timeout,
            proxy=proxy,
            force_refresh=force_refresh,
        ),
    )
    active_sources = [
        {"name": "华尔街见闻日历", "category": "宏观日历", "keyFree": True, "status": "ok" if "华尔街见闻日历" in (cal_res.get("sources_succeeded") or []) else "standby"},
        {"name": "ForexFactory", "category": "全球日历", "keyFree": True, "status": "ok" if "ForexFactory" in (cal_res.get("sources_succeeded") or []) else "standby"},
        {"name": "Odaily 星球日报", "category": "加密快讯", "keyFree": True, "status": "ok"},
        {"name": "PANews", "category": "加密深度", "keyFree": True, "status": "ok"},
        {"name": "华尔街见闻 7×24", "category": "全球宏观", "keyFree": True, "status": "ok"},
        {"name": "Cointelegraph", "category": "海外加密", "keyFree": True, "status": "ok"},
        {"name": "Google News", "category": "全网检索", "keyFree": True, "status": "ok"},
        {"name": "Alternative.me FGI", "category": "情绪指数", "keyFree": True, "status": "ok" if fgi_res else "standby"},
    ]
    return {
        "fearAndGreed": fgi_res,
        "macroCalendar": cal_res.get("events") or [],
        "activeSources": active_sources,
        "updatedAt": now_utc.isoformat(),
    }


async def fetch_news_intelligence_feed(
    *,
    sectors: Sequence[str] = (),
    custom_keywords: str = "",
    symbol_codes: str = "",
    max_items: int = 20,
    timeout: float = 8.0,
    proxy: Optional[str] = None,
) -> Dict[str, Any]:
    """为「消息面分析」采集任务提供免 Key 多源实时真实资讯 + 高危宏观日历抓取（零幻觉）。"""
    now_utc = datetime.now(timezone.utc)
    sector_set = {str(s).strip().lower() for s in (sectors or []) if str(s).strip()}
    raw_syms = [x.strip() for x in re.split(r"[,，\s、;/]+", str(symbol_codes or "")) if x.strip()]
    base_coins = _extract_base_coins(raw_syms)
    kw_list = [x.strip() for x in re.split(r"[,，\s、;/]+", str(custom_keywords or "")) if x.strip()]

    # 构建 Google News 动态检索词（融合标的 + 自定义关键词 + 赛道词）
    g_terms: List[str] = []
    for c in base_coins[:4]:
        g_terms.append(c)
        for al in _ASSET_ALIASES.get(c, ()):
            if any("\u4e00" <= ch <= "\u9fff" for ch in al):
                g_terms.append(al)
                break
    g_terms.extend(kw_list[:4])
    for sec in sector_set:
        for t in _SECTOR_QUERY_KEYWORDS.get(sec, ())[:2]:
            if t not in g_terms:
                g_terms.append(t)
    g_terms = g_terms[:10] or ["BTC", "ETH", "加密货币", "美联储", "非农"]
    q_encoded = urllib.parse.quote(" OR ".join(g_terms))

    # 根据赛道决定抓取哪些免 Key 真实源（加密/全量默认全开，纯传统金融仍包含华尔街见闻+GoogleNews）
    wants_crypto = bool(
        not sector_set
        or sector_set & {"crypto", "etf_flow", "regulation", "onchain", "market_sentiment", "fintech"}
        or base_coins
    )
    wants_macro = bool(
        not sector_set
        or sector_set & {"macro", "macro_calendar", "crypto", "market_sentiment", "banking", "securities", "fund"}
    )
    wants_calendar = bool(
        not sector_set
        or sector_set & {"macro_calendar", "macro", "crypto", "market_sentiment"}
    )

    sources: List[Tuple[str, str, Literal["rss", "wscn"], str]] = [
        (
            "GoogleNews",
            f"https://news.google.com/rss/search?q={q_encoded}&hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
            "rss",
            "crypto" if wants_crypto else "macro",
        ),
    ]
    if wants_crypto:
        sources.extend([
            ("Odaily星球日报", "https://rss.odaily.news/rss/newsflash", "rss", "crypto"),
            ("PANews", "https://www.panewslab.com/rss.xml", "rss", "crypto"),
            ("Cointelegraph", "https://cointelegraph.com/rss", "rss", "crypto"),
        ])
    if wants_macro:
        sources.append((
            "华尔街见闻",
            "https://api-one-wscn.awtmt.com/apiv1/content/lives?channel=global-channel&client=pc&limit=20",
            "wscn",
            "macro",
        ))

    resolved_proxy = _resolve_proxy(proxy)
    client_kwargs: Dict[str, Any] = {
        "timeout": timeout,
        "follow_redirects": True,
        "verify": False,
        "headers": {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AgentTrading-Intel/1.0",
            "Accept": "application/rss+xml, application/xml, application/json, text/xml;q=0.9, */*;q=0.8",
        },
    }
    if resolved_proxy:
        client_kwargs["proxy"] = resolved_proxy

    succeeded: List[str] = []
    failed: Dict[str, str] = {}
    raw_items: List[Dict[str, Any]] = []
    cal_events: List[Dict[str, Any]] = []

    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            news_coro = asyncio.gather(
                *(
                    _fetch_single_source(
                        client,
                        name=name,
                        url=url,
                        kind=kind,
                        category=cat,
                        summary_len=240,
                    )
                    for name, url, kind, cat in sources
                )
            )
            if wants_calendar:
                cal_coro = fetch_macro_economic_calendar(
                    now=now_utc,
                    lookback_hours=6.0,
                    lookahead_hours=48.0,
                    timeout=timeout,
                    proxy=resolved_proxy,
                )
                results, cal_res = await asyncio.gather(news_coro, cal_coro)
                cal_events = cal_res.get("events") or []
                for src in cal_res.get("sources_succeeded") or []:
                    if src not in succeeded:
                        succeeded.append(src)
            else:
                results = await news_coro

        for name, items, err in results:
            if err:
                failed[name] = err
            else:
                succeeded.append(name)
                raw_items.extend(items)
    except Exception as exc:
        logger.warning("消息面多源实时抓取异常: %s", exc)
        failed["client"] = str(exc)

    # 1) 将即将公布（24h 内）或刚刚公布（6h 内）的 Tier-1 高危宏观事件转化为结构化日历条目（高优先级置顶）
    enriched: List[Dict[str, Any]] = []
    seen_titles = set()
    now_ts = now_utc.timestamp()
    for ev in cal_events:
        if not ev.get("is_tier1_crypto_event"):
            continue
        ev_ts = int(ev.get("timestamp") or 0)
        if ev_ts <= 0:
            continue
        delta_h = (ev_ts - now_ts) / 3600.0
        if delta_h < -6.0 or delta_h > 24.0:
            continue
        title = f"【宏观日历】{ev.get('title', '')}（{ev.get('release_time_bj', '')}）"
        norm_key = re.sub(r"[\W_]+", "", title.lower())[:48]
        if norm_key in seen_titles:
            continue
        seen_titles.add(norm_key)

        metrics = []
        if ev.get("actual"):
            metrics.append(f"公布值: {ev['actual']}")
        if ev.get("forecast"):
            metrics.append(f"预期: {ev['forecast']}")
        if ev.get("previous"):
            metrics.append(f"前值: {ev['previous']}")
        status_note = f"将于 {ev.get('release_time_bj', '')} 公布" if delta_h > 0 else f"已于 {ev.get('release_time_bj', '')} 公布"
        summary = f"高危宏观事件（★★★）：{status_note}。" + (" ".join(metrics) if metrics else "")
        if ev.get("foresight"):
            summary += f" {ev['foresight']}"
        # 保留真实计划公布时刻（collector 已放宽 macro_calendar 未来 72h 入库，并用 sort_time 保持时间轴置顶）
        ev_dt_iso = ev.get("release_time_utc") or now_utc.isoformat()
        enriched.append({
            "title": title,
            "summary": summary.strip(),
            "sourceUrl": None,
            "sourceName": ev.get("source") or "宏观财经日历",
            "eventTime": ev_dt_iso,
            "sentiment": "neutral",
            "importance": 3,
            "eventType": "macro_calendar",
            "relatedSymbols": ["BTC", "ETH"],
            "_score": 25.0,
            "_ts": now_ts if delta_h > 0 else float(ev_ts),
        })

    # 2) 对多源真实新闻去重、相关性打分、零 Token 情绪/星级/标的初判
    lower_kws = [k.lower() for k in kw_list]
    for it in raw_items:
        title = str(it.get("title") or "").strip()
        if not title:
            continue
        norm_key = re.sub(r"[\W_]+", "", title.lower())[:48]
        if not norm_key or norm_key in seen_titles:
            continue
        seen_titles.add(norm_key)

        summary = str(it.get("summary") or "").strip()
        hay = f"{title} {summary}".lower()
        score = _relevance_score(it, base_coins, "strategic")
        # 自定义关键词强加权
        kw_hits = sum(1 for kw in lower_kws if kw and kw in hay)
        score += kw_hits * 4.0

        sentiment, importance = classify_news_sentiment_and_importance(title, summary)
        rel_syms = extract_related_symbols(f"{title} {summary}")
        if importance >= 3:
            score += 3.0

        ev_iso: Optional[str] = None
        ts_val = float(it.get("_ts") or 0.0)
        if ts_val > 0:
            ev_iso = datetime.fromtimestamp(ts_val, tz=timezone.utc).isoformat()

        enriched.append({
            "title": title,
            "summary": summary or title,
            "sourceUrl": it.get("url") or None,
            "sourceName": it.get("source") or "Web",
            "eventTime": ev_iso,
            "sentiment": sentiment,
            "importance": importance,
            "eventType": "news",
            "relatedSymbols": rel_syms,
            "_score": score,
            "_ts": ts_val or now_ts,
        })

    # 先按高重要度+相关性挑出 Top N，再按时间倒序输出
    enriched.sort(key=lambda x: (x.get("_score", 0.0), x.get("_ts", 0.0)), reverse=True)
    picked = enriched[: max(1, min(50, int(max_items or 20)))]
    picked.sort(key=lambda x: float(x.get("_ts") or 0.0), reverse=True)
    for item in picked:
        item.pop("_score", None)
        item.pop("_ts", None)

    return {
        "fetched_at": now_utc.isoformat(),
        "sources_succeeded": succeeded,
        "sources_failed": failed,
        "items": picked,
    }
