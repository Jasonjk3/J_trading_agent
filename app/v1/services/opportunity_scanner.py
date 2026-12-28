#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
全市场交易机会扫描引擎（L1 全市场快扫 + L2 多维量化/衍生品/消息面精算）

覆盖：
- 加密货币 USDT 永续合约（crypto_swap）
- 加密货币 USDT 现货（crypto_spot）
- 美股/ETF/指数 USDT 永续合约（us_stock_swap）
"""
from __future__ import annotations

import asyncio
import math
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from loguru import logger
from sqlalchemy import and_, desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.v1.services.deep_research_data import (
    ASSET_ALIASES,
    BEARISH_HINTS,
    BULLISH_HINTS,
    OkxPublicResearchClient,
    analyze_timeframe_bars,
    compute_atr14_pct,
    compute_bollinger_detail,
    compute_rsi14,
    round_price,
)
from app.v1.services.market_service import MarketService
from lib.okx.stock_perps import (
    POPULAR_US_STOCK_PERPS,
    extract_stock_perp_base,
    get_stock_perp_meta,
)
from models.inner_models.news_intelligence_model import (
    NewsIntelligenceAgentModel,
    NewsIntelligenceItemModel,
)


STABLECOIN_BASES = frozenset({
    "USDT", "USDC", "DAI", "FDUSD", "TUSD", "USDP", "USDE", "USDG",
    "PYUSD", "EURT", "AEUR", "USTC", "BUSD", "GUSD", "FRAX", "LUSD",
})

TIMEFRAME_TO_OKX_BAR: Dict[str, str] = {
    "15m": "15m",
    "1h": "1H",
    "4h": "4H",
    "1d": "1D",
}

HIGHER_TIMEFRAME_MAP: Dict[str, str] = {
    "15m": "1h",
    "1h": "4h",
    "4h": "1d",
    "1d": "4h",  # 日线场景下参考 4h 短期节奏
}

SCENARIO_LABELS: Dict[str, str] = {
    "breakout": "放量突破",
    "reversion": "超跌/超买回归",
    "squeeze": "波动率挤压",
    "derivatives": "衍生品资金异动",
    "relative_strength": "相对强弱领涨/领跌",
    "news_catalyst": "消息面催化",
}

POPULAR_STOCK_BASES = frozenset(item["base"] for item in POPULAR_US_STOCK_PERPS)

# 常见美股别名补充，便于消息面匹配
STOCK_NEWS_ALIASES: Dict[str, Tuple[str, ...]] = {
    "NVDA": ("nvda", "nvidia", "英伟达"),
    "AAPL": ("aapl", "apple", "苹果"),
    "TSLA": ("tsla", "tesla", "特斯拉"),
    "MSFT": ("msft", "microsoft", "微软"),
    "GOOGL": ("googl", "google", "alphabet", "谷歌"),
    "AMZN": ("amzn", "amazon", "亚马逊"),
    "META": ("meta", "facebook"),
    "AMD": ("amd",),
    "COIN": ("coinbase", "coin"),
    "MSTR": ("mstr", "microstrategy", "strategy"),
    "PLTR": ("pltr", "palantir"),
    "TSM": ("tsm", "tsmc", "台积电"),
    "SPY": ("spy", "标普", "s&p"),
    "QQQ": ("qqq", "纳指", "纳斯达克", "nasdaq"),
}


def _safe_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        num = float(val)
        return num if math.isfinite(num) else default
    except (TypeError, ValueError):
        return default


def _estimate_volume_usdt(ticker: Dict[str, Any], inst_type: str, last_price: float) -> float:
    """估算 24H USDT 成交额。SPOT 的 volCcy24h 已是计价币(USDT)，SWAP 的 volCcy24h 为基础币种数量。"""
    vol_ccy = _safe_float(ticker.get("volCcy24h"), 0.0)
    if inst_type == "SWAP":
        return max(0.0, vol_ccy * last_price)
    return max(0.0, vol_ccy)


def _compute_bbw_percentile(closes: Sequence[float], period: int = 20, lookback: int = 50) -> Tuple[float, float]:
    """计算当前布林带宽度（%）及其在近期序列中的百分位（0~100，越低代表越挤压）。"""
    if len(closes) < period + 5:
        bb = compute_bollinger_detail(closes, period=min(period, max(5, len(closes))))
        return bb["bandwidth_pct"], 50.0
    widths: List[float] = []
    start = max(period, len(closes) - lookback)
    for end_idx in range(start, len(closes) + 1):
        bb = compute_bollinger_detail(closes[:end_idx], period=period)
        if bb["bandwidth_pct"] > 0:
            widths.append(bb["bandwidth_pct"])
    if not widths:
        return 0.0, 50.0
    current = widths[-1]
    below = sum(1 for w in widths if w <= current)
    pct = round(below / len(widths) * 100.0, 1)
    return round(current, 2), pct


def _compute_structure_plan(
    last_price: float,
    direction: str,
    bars: Sequence[Dict[str, Any]],
    ema20: float,
    atr_pct: float,
) -> Dict[str, Any]:
    """基于 ATR 与近期摆动高低点，输出关注区间、失效位、目标位与预估盈亏比。"""
    if last_price <= 0:
        return {
            "entryZone": None,
            "invalidationPrice": None,
            "targetPrice": None,
            "rrRatio": None,
        }

    atr_abs = max(last_price * max(atr_pct, 0.6) / 100.0, last_price * 0.004)
    lookback_bars = bars[-min(len(bars), 16) :] if bars else []
    recent_low = min((b["low"] for b in lookback_bars), default=last_price * 0.96)
    recent_high = max((b["high"] for b in lookback_bars), default=last_price * 1.04)

    if direction == "short":
        entry_low = round_price(last_price, last_price)
        anchor_high = max(last_price + 0.45 * atr_abs, ema20 if ema20 > last_price else last_price + 0.5 * atr_abs)
        entry_high = round_price(min(anchor_high, last_price * 1.035), last_price)
        invalidation = round_price(max(recent_high + 0.35 * atr_abs, entry_high + 1.15 * atr_abs), last_price)
        target = round_price(max(last_price * 0.5, min(recent_low, last_price - 2.4 * atr_abs)), last_price)
        mid_entry = (entry_low + entry_high) / 2.0
        risk = max(invalidation - mid_entry, last_price * 0.002)
        reward = max(mid_entry - target, 0.0)
        rr = round(reward / risk, 2) if risk > 0 else None
    elif direction == "long":
        anchor_low = min(last_price - 0.45 * atr_abs, ema20 if 0 < ema20 < last_price else last_price - 0.5 * atr_abs)
        entry_low = round_price(max(anchor_low, last_price * 0.965), last_price)
        entry_high = round_price(last_price, last_price)
        invalidation = round_price(min(recent_low - 0.35 * atr_abs, entry_low - 1.15 * atr_abs), last_price)
        invalidation = max(invalidation, round_price(last_price * 0.7, last_price))
        target = round_price(max(recent_high, last_price + 2.4 * atr_abs), last_price)
        mid_entry = (entry_low + entry_high) / 2.0
        risk = max(mid_entry - invalidation, last_price * 0.002)
        reward = max(target - mid_entry, 0.0)
        rr = round(reward / risk, 2) if risk > 0 else None
    else:
        # 变盘观察（挤压形态）：给出突破区间上下沿
        entry_low = round_price(max(recent_low, last_price - 0.8 * atr_abs), last_price)
        entry_high = round_price(min(recent_high, last_price + 0.8 * atr_abs), last_price)
        invalidation = round_price(entry_low - 0.8 * atr_abs, last_price)
        target = round_price(entry_high + 2.2 * atr_abs, last_price)
        rr = None

    return {
        "entryZone": [min(entry_low, entry_high), max(entry_low, entry_high)],
        "invalidationPrice": invalidation,
        "targetPrice": target,
        "rrRatio": rr,
    }


async def _load_recent_user_news(
    session: AsyncSession,
    user_id: str,
    max_age_hours: int = 72,
    limit: int = 120,
) -> List[Dict[str, Any]]:
    """一次性查询用户近 72h 本地消息面资讯，供内存快速匹配全部候选标的。"""
    try:
        agent_rows = list(
            (
                await session.execute(
                    select(NewsIntelligenceAgentModel).where(NewsIntelligenceAgentModel.user_id == user_id)
                )
            ).scalars().all()
        )
        if not agent_rows:
            return []
        agent_map = {a.id: a for a in agent_rows}
        now = datetime.now()
        cutoff = now - timedelta(hours=max_age_hours)
        rows = list(
            (
                await session.execute(
                    select(NewsIntelligenceItemModel)
                    .where(
                        and_(
                            NewsIntelligenceItemModel.agent_id.in_(list(agent_map.keys())),
                            NewsIntelligenceItemModel.sort_time >= cutoff,
                        )
                    )
                    .order_by(desc(NewsIntelligenceItemModel.sort_time))
                    .limit(limit)
                )
            ).scalars().all()
        )
        items: List[Dict[str, Any]] = []
        for row in rows:
            title = (row.title or "").strip()
            summary = (row.summary or "").strip()
            if not title:
                continue
            pub_dt = row.event_time or row.sort_time or row.ingested_at or now
            if pub_dt.tzinfo is not None:
                pub_dt = pub_dt.astimezone().replace(tzinfo=None)
            age_h = max(0.0, (now - pub_dt).total_seconds() / 3600.0)
            if age_h > max_age_hours:
                continue
            text = f"{title} {summary}".lower()
            bull_hits = sum(1 for k in BULLISH_HINTS if k in text)
            bear_hits = sum(1 for k in BEARISH_HINTS if k in text)
            sentiment = "bullish" if bull_hits > bear_hits else ("bearish" if bear_hits > bull_hits else "neutral")
            items.append({
                "id": row.id,
                "title": title,
                "summary": summary[:160],
                "sourceName": row.source_name or (agent_map[row.agent_id].name if row.agent_id in agent_map else "消息面"),
                "publishedAt": pub_dt.isoformat(),
                "ageHours": round(age_h, 1),
                "sentiment": sentiment,
                "searchText": text,
            })
        return items
    except Exception as exc:
        logger.debug(f"机会分析读取本地消息面失败（降级忽略）: {exc}")
        return []


def _match_news_for_base(base_ccy: str, news_pool: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """按币种/美股别名从内存资讯池匹配直接相关资讯。"""
    if not news_pool:
        return []
    key = base_ccy.upper()
    aliases = list(ASSET_ALIASES.get(key, ())) + list(STOCK_NEWS_ALIASES.get(key, ()))
    if not aliases:
        aliases = [key.lower()]
    # 短代码（<=3字符）避免子串误匹配，使用边界简单判断
    matched: List[Dict[str, Any]] = []
    seen = set()
    for item in news_pool:
        txt = item["searchText"]
        hit = False
        for a in aliases:
            if len(a) <= 2:
                continue
            if len(a) == 3 and a.isascii():
                if f" {a} " in f" {txt} " or f"({a})" in txt or f"/{a}" in txt or f"${a}" in txt:
                    hit = True
                    break
            elif a in txt:
                hit = True
                break
        if hit and item["title"] not in seen:
            seen.add(item["title"])
            matched.append({
                "title": item["title"],
                "summary": item["summary"],
                "sourceName": item["sourceName"],
                "publishedAt": item["publishedAt"],
                "ageHours": item["ageHours"],
                "sentiment": item["sentiment"],
            })
            if len(matched) >= 4:
                break
    return matched


class OpportunityScanner:
    """全市场多维机会扫描引擎"""

    def __init__(
        self,
        market_service: Optional[MarketService] = None,
        okx_client: Optional[OkxPublicResearchClient] = None,
    ) -> None:
        self._market_service = market_service or MarketService()
        self._okx_client = okx_client or OkxPublicResearchClient(timeout=10.0)

    def _classify_ticker(self, ticker: Dict[str, Any], inst_type: str) -> Optional[Dict[str, Any]]:
        inst_id = str(ticker.get("instId") or "").upper()
        if not inst_id:
            return None
        if inst_type == "SWAP":
            if not inst_id.endswith("-USDT-SWAP"):
                return None
            base = inst_id[: -len("-USDT-SWAP")]
        else:
            if not inst_id.endswith("-USDT"):
                return None
            base = inst_id[: -len("-USDT")]

        if not base or base in STABLECOIN_BASES:
            return None

        last_price = _safe_float(ticker.get("last"), 0.0)
        open_24h = _safe_float(ticker.get("open24h"), 0.0)
        high_24h = _safe_float(ticker.get("high24h"), 0.0)
        low_24h = _safe_float(ticker.get("low24h"), 0.0)
        if last_price <= 0 or open_24h <= 0:
            return None

        change_24h = round((last_price - open_24h) / open_24h * 100.0, 2)
        range_24h = round((high_24h - low_24h) / open_24h * 100.0, 2) if high_24h > low_24h else 0.0
        vol_usdt = round(_estimate_volume_usdt(ticker, inst_type, last_price), 2)

        stock_base = extract_stock_perp_base(inst_id) if inst_type == "SWAP" else None
        if stock_base:
            meta = get_stock_perp_meta(stock_base)
            asset_class = "us_stock"
            market_bucket = "us_stock_swap"
            display_name = f"{stock_base} · {meta['name']}" if meta.get("name") else stock_base
            category = meta.get("category", "stock")
        else:
            asset_class = "crypto"
            market_bucket = "crypto_swap" if inst_type == "SWAP" else "crypto_spot"
            display_name = base
            category = "crypto"

        return {
            "symbol": inst_id,
            "canonicalSymbol": f"{base}USDT",
            "baseAsset": base,
            "name": display_name,
            "assetClass": asset_class,
            "instType": inst_type,
            "marketBucket": market_bucket,
            "category": category,
            "lastPrice": last_price,
            "open24h": open_24h,
            "high24h": high_24h,
            "low24h": low_24h,
            "change24h": change_24h,
            "range24h": range_24h,
            "volume24hUsdt": vol_usdt,
        }

    def _build_market_regime(self, all_items: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
        """构建顶部市场体制温度计。"""
        crypto_swaps = [x for x in all_items if x["marketBucket"] == "crypto_swap" and x["volume24hUsdt"] >= 1_000_000]
        sample = crypto_swaps or list(all_items)
        advancers = sum(1 for x in sample if x["change24h"] > 0)
        decliners = sum(1 for x in sample if x["change24h"] < 0)
        total = max(len(sample), 1)
        breadth_pct = round(advancers / total * 100.0, 1)

        by_symbol = {x["symbol"]: x for x in all_items}
        btc = by_symbol.get("BTC-USDT-SWAP") or by_symbol.get("BTC-USDT")
        eth = by_symbol.get("ETH-USDT-SWAP") or by_symbol.get("ETH-USDT")
        sol = by_symbol.get("SOL-USDT-SWAP") or by_symbol.get("SOL-USDT")
        us100 = by_symbol.get("US100-USDT-SWAP") or by_symbol.get("QQQ-USDT-SWAP")
        us500 = by_symbol.get("US500-USDT-SWAP") or by_symbol.get("SPY-USDT-SWAP")

        btc_chg = btc["change24h"] if btc else 0.0
        us100_chg = us100["change24h"] if us100 else (us500["change24h"] if us500 else 0.0)

        if breadth_pct >= 68 and btc_chg >= 1.5:
            regime_code = "bull_trend"
            regime_label = "普涨偏多"
            suggested_focus = "市场广度偏强，优先关注【放量突破】与【相对强弱领涨】标的，警惕高正费率追高风险。"
        elif breadth_pct <= 32 and btc_chg <= -1.5:
            regime_code = "bear_trend"
            regime_label = "弱势承压"
            suggested_focus = "整体抛压偏重，优先关注【趋势破位做空】、抗跌强势币或【超跌回归】左侧企稳机会。"
        elif 42 <= breadth_pct <= 58 and abs(btc_chg) <= 1.2:
            regime_code = "range_chop"
            regime_label = "震荡分化"
            suggested_focus = "大盘方向未明，优先筛选【波动率挤压】变盘前夜标的与【消息面催化】独立行情。"
        else:
            regime_code = "rotation"
            regime_label = "结构轮动"
            suggested_focus = "板块与个币分化明显，建议结合【相对强弱】与【资金费率/OI 异动】精选主线标的。"

        return {
            "regimeCode": regime_code,
            "regimeLabel": regime_label,
            "suggestedFocus": suggested_focus,
            "advancers": advancers,
            "decliners": decliners,
            "totalTracked": len(sample),
            "breadthPct": breadth_pct,
            "btcPrice": btc["lastPrice"] if btc else None,
            "btcChange24h": btc["change24h"] if btc else None,
            "ethPrice": eth["lastPrice"] if eth else None,
            "ethChange24h": eth["change24h"] if eth else None,
            "solPrice": sol["lastPrice"] if sol else None,
            "solChange24h": sol["change24h"] if sol else None,
            "us100Change24h": us100_chg if (us100 or us500) else None,
            "stockCount": sum(1 for x in all_items if x["marketBucket"] == "us_stock_swap"),
            "cryptoSwapCount": sum(1 for x in all_items if x["marketBucket"] == "crypto_swap"),
            "cryptoSpotCount": sum(1 for x in all_items if x["marketBucket"] == "crypto_spot"),
        }

    def _select_l1_candidates(
        self,
        universe: Sequence[Dict[str, Any]],
        *,
        market_scope: str,
        scenario: str,
        min_volume_usdt: float,
        max_candidates: int,
        keyword: Optional[str],
        news_pool: Sequence[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """L1 粗筛：控制候选集质量与多样性，兼顾流动性、异动度、美股与消息面。"""
        kw = (keyword or "").strip().upper()
        filtered: List[Dict[str, Any]] = []
        for item in universe:
            if market_scope != "all" and item["marketBucket"] != market_scope:
                continue
            if kw and kw not in item["symbol"] and kw not in item["name"].upper() and kw not in item["canonicalSymbol"]:
                continue
            # 美股永续成交量级小于加密大盘，自动放宽门槛避免被误杀
            effective_min_vol = min(min_volume_usdt, 100_000.0) if item["assetClass"] == "us_stock" else min_volume_usdt
            if item["volume24hUsdt"] < effective_min_vol and not kw:
                continue
            filtered.append(item)

        if not filtered:
            return []

        # 为每个标的预计算 L1 优先级分
        scored: List[Tuple[float, Dict[str, Any]]] = []
        for item in filtered:
            news_hits = _match_news_for_base(item["baseAsset"], news_pool)
            item["_newsMatches"] = news_hits
            vol_score = math.log10(max(item["volume24hUsdt"], 1.0)) * 3.0
            abs_chg = abs(item["change24h"])
            rng = item["range24h"]
            if scenario == "squeeze":
                # 挤压场景优先选近期波动收敛且流动性好的标的
                l1 = vol_score + max(0.0, 12.0 - rng * 1.5)
            elif scenario == "reversion":
                l1 = vol_score + abs_chg * 1.8
            elif scenario == "news_catalyst":
                l1 = vol_score + len(news_hits) * 28.0 + abs_chg * 0.8
            elif scenario == "derivatives":
                l1 = vol_score + (15.0 if item["instType"] == "SWAP" else -25.0) + abs_chg * 1.1
            else:
                l1 = vol_score + abs_chg * 1.15 + rng * 0.55 + len(news_hits) * 6.0
            if item["assetClass"] == "us_stock" and item["baseAsset"] in POPULAR_STOCK_BASES:
                l1 += 6.0
            scored.append((l1, item))

        scored.sort(key=lambda pair: pair[0], reverse=True)

        if market_scope != "all":
            return [item for _, item in scored[:max_candidates]]

        # market_scope == 'all'：按桶均衡配额，确保加密永续、加密现货、美股永续都能被挖掘，同时避免同币种重复霸屏
        swaps = [item for _, item in scored if item["marketBucket"] == "crypto_swap"]
        spots = [item for _, item in scored if item["marketBucket"] == "crypto_spot"]
        stocks = [item for _, item in scored if item["marketBucket"] == "us_stock_swap"]

        quota_stock = min(len(stocks), max(5, max_candidates // 4))
        quota_spot = min(len(spots), max(6, max_candidates // 4))
        quota_swap = max(1, max_candidates - quota_stock - quota_spot)

        selected: List[Dict[str, Any]] = []
        seen_symbols: set[str] = set()
        seen_swap_bases: set[str] = set()

        for item in swaps[:quota_swap]:
            selected.append(item)
            seen_symbols.add(item["symbol"])
            seen_swap_bases.add(item["baseAsset"])

        # 现货优先补充尚未在永续里出现的币种，或成交额靠前的核心现货
        spot_added = 0
        for item in spots:
            if spot_added >= quota_spot:
                break
            if item["symbol"] in seen_symbols:
                continue
            if item["baseAsset"] in seen_swap_bases and spot_added >= max(2, quota_spot // 3):
                continue
            selected.append(item)
            seen_symbols.add(item["symbol"])
            spot_added += 1

        for item in stocks[:quota_stock]:
            if item["symbol"] not in seen_symbols:
                selected.append(item)
                seen_symbols.add(item["symbol"])

        # 若未满配额，从剩余高分补齐
        if len(selected) < max_candidates:
            for _, item in scored:
                if len(selected) >= max_candidates:
                    break
                if item["symbol"] not in seen_symbols:
                    selected.append(item)
                    seen_symbols.add(item["symbol"])

        return selected[:max_candidates]

    async def _analyze_candidate(
        self,
        item: Dict[str, Any],
        *,
        timeframe: str,
        higher_timeframe: str,
        btc_change_24h: float,
        us100_change_24h: float,
        sem: asyncio.Semaphore,
    ) -> Optional[Dict[str, Any]]:
        """L2 单标的并发精算：多周期共振 + 6大场景识别 + 衍生品 + 消息面 + 交易计划草稿。"""
        symbol = item["symbol"]
        inst_type = item["instType"]
        primary_bar = TIMEFRAME_TO_OKX_BAR.get(timeframe, "4H")
        higher_bar = TIMEFRAME_TO_OKX_BAR.get(higher_timeframe, "1D")

        async with sem:
            tasks = [
                self._okx_client.get_candlesticks(symbol, primary_bar, limit=96),
                self._okx_client.get_candlesticks(symbol, higher_bar, limit=64),
            ]
            if inst_type == "SWAP":
                tasks.append(self._okx_client.get_funding_rate(symbol))
                tasks.append(self._okx_client.get_open_interest(symbol))
            results = await asyncio.gather(*tasks, return_exceptions=True)

        bars_primary = results[0] if isinstance(results[0], list) else []
        bars_higher = results[1] if isinstance(results[1], list) else []
        funding_raw = results[2] if (len(results) > 2 and isinstance(results[2], dict)) else None
        oi_raw = results[3] if (len(results) > 3 and isinstance(results[3], dict)) else None

        if len(bars_primary) < 25:
            return None

        primary_res, primary_extra = analyze_timeframe_bars(timeframe, bars_primary)
        higher_res, _ = analyze_timeframe_bars(higher_timeframe, bars_higher) if len(bars_higher) >= 20 else (None, {})

        closes = [b["close"] for b in bars_primary]
        highs = [b["high"] for b in bars_primary]
        lows = [b["low"] for b in bars_primary]
        vols = [b["volume"] for b in bars_primary]

        last_price = item["lastPrice"] or closes[-1]
        rsi14 = float(primary_res.get("rsi14") or compute_rsi14(closes, 14))
        atr_pct = float(primary_res.get("atrPct") or compute_atr14_pct(highs, lows, closes, 14))
        vol_ratio = float(primary_extra.get("volRatio") or 1.0)
        ema20 = float(primary_extra.get("ema20") or last_price)
        ema50 = float(primary_extra.get("ema50") or last_price)
        bb = compute_bollinger_detail(closes, 20, 2.0)
        bbw_pct, bbw_percentile = _compute_bbw_percentile(closes, 20, 50)

        # 前 20 根（不含最后一根）高低点，用于突破识别
        prev_high_20 = max(highs[-21:-1]) if len(highs) >= 22 else max(highs[:-1])
        prev_low_20 = min(lows[-21:-1]) if len(lows) >= 22 else min(lows[:-1])

        # 衍生品解析
        funding_rate: Optional[float] = None
        funding_rate_pct: Optional[float] = None
        open_interest_usd: Optional[float] = None
        if funding_raw:
            fr = _safe_float(funding_raw.get("fundingRate"), math.nan)
            if math.isfinite(fr):
                funding_rate = fr
                funding_rate_pct = round(fr * 100.0, 4)
        if oi_raw:
            oi_ccy = _safe_float(oi_raw.get("oiCcy"), 0.0)
            if oi_ccy > 0:
                open_interest_usd = round(oi_ccy * last_price, 2)

        # 相对基准强弱 Alpha
        bench_chg = us100_change_24h if item["assetClass"] == "us_stock" else btc_change_24h
        relative_alpha = round(item["change24h"] - bench_chg, 2)

        # 消息面匹配
        news_matches: List[Dict[str, Any]] = item.get("_newsMatches") or []
        bull_news = sum(1 for n in news_matches if n["sentiment"] == "bullish")
        bear_news = sum(1 for n in news_matches if n["sentiment"] == "bearish")

        # ========= 6 大机会场景识别 =========
        matched_scenarios: List[str] = []
        tags: List[str] = []
        reasons: List[str] = []
        long_votes = 0.0
        short_votes = 0.0
        scenario_strength = 0.0

        p_bias = primary_res.get("bias", "neutral")
        h_bias = higher_res.get("bias", "neutral") if higher_res else "neutral"

        if p_bias in ("strong_bullish", "bullish"):
            long_votes += 2.0 if p_bias == "strong_bullish" else 1.2
        elif p_bias in ("strong_bearish", "bearish"):
            short_votes += 2.0 if p_bias == "strong_bearish" else 1.2
        if h_bias in ("strong_bullish", "bullish"):
            long_votes += 1.4 if h_bias == "strong_bullish" else 0.8
        elif h_bias in ("strong_bearish", "bearish"):
            short_votes += 1.4 if h_bias == "strong_bearish" else 0.8

        # 1) 放量突破 breakout
        broke_up = last_price >= prev_high_20 * 0.996 and last_price > ema20 and vol_ratio >= 1.35
        broke_down = last_price <= prev_low_20 * 1.004 and last_price < ema20 and vol_ratio >= 1.35
        if broke_up:
            matched_scenarios.append("breakout")
            tags.append(f"{timeframe.upper()}放量突破")
            reasons.append(f"{timeframe.upper()} 放量突破近20根前高（量比 {vol_ratio:.1f}x）")
            long_votes += 2.2
            scenario_strength += 14.0
        elif broke_down:
            matched_scenarios.append("breakout")
            tags.append(f"{timeframe.upper()}放量破位")
            reasons.append(f"{timeframe.upper()} 放量跌破近20根前低（量比 {vol_ratio:.1f}x）")
            short_votes += 2.2
            scenario_strength += 14.0

        # 2) 超跌/超买回归 reversion
        last_bar = bars_primary[-1]
        bar_span = max(last_bar["high"] - last_bar["low"], 1e-9)
        lower_wick_ratio = (min(last_bar["open"], last_bar["close"]) - last_bar["low"]) / bar_span
        upper_wick_ratio = (last_bar["high"] - max(last_bar["open"], last_bar["close"])) / bar_span
        if rsi14 <= 32.0 and bb["pct"] <= 20.0:
            matched_scenarios.append("reversion")
            tags.append("超跌回归关注")
            wick_note = "且出现下影承接" if lower_wick_ratio >= 0.35 else ""
            reasons.append(f"RSI({rsi14:.1f}) 进入超卖区并贴近布林下轨{wick_note}")
            long_votes += 1.6
            scenario_strength += 12.0
        elif rsi14 >= 72.0 and bb["pct"] >= 85.0:
            matched_scenarios.append("reversion")
            tags.append("超买回调风险")
            wick_note = "且上影抛压显现" if upper_wick_ratio >= 0.35 else ""
            reasons.append(f"RSI({rsi14:.1f}) 进入超买区并触及布林上轨{wick_note}")
            short_votes += 1.5
            scenario_strength += 11.0

        # 3) 波动率挤压 squeeze
        if bbw_percentile <= 22.0 and bbw_pct > 0:
            matched_scenarios.append("squeeze")
            tags.append("布林收口蓄势")
            reasons.append(f"布林带宽度处于近50期低位（{bbw_percentile:.0f}% 分位），临近方向选择")
            scenario_strength += 11.0

        # 4) 衍生品资金异动 derivatives
        if funding_rate_pct is not None:
            if funding_rate_pct <= -0.02:
                matched_scenarios.append("derivatives")
                tags.append("负费率轧空关注")
                reasons.append(f"资金费率偏负（{funding_rate_pct:+.3f}%），空头拥挤具逼空弹性")
                long_votes += 1.5
                scenario_strength += 12.0
            elif funding_rate_pct >= 0.04:
                matched_scenarios.append("derivatives")
                tags.append("高费率拥挤")
                reasons.append(f"资金费率偏高（{funding_rate_pct:+.3f}%），警惕多头拥挤回撤")
                short_votes += 1.0
                scenario_strength += 9.0

        # 5) 相对强弱领涨/领跌 relative_strength
        bench_label = "US100" if item["assetClass"] == "us_stock" else "BTC"
        if relative_alpha >= 3.2 and item["change24h"] > 0:
            matched_scenarios.append("relative_strength")
            tags.append(f"跑赢{bench_label}")
            reasons.append(f"24H 跑赢 {bench_label} {relative_alpha:+.1f}%，资金相对强势")
            long_votes += 1.4
            scenario_strength += 11.0
        elif relative_alpha <= -3.2 and item["change24h"] < 0:
            matched_scenarios.append("relative_strength")
            tags.append(f"弱于{bench_label}")
            reasons.append(f"24H 弱于 {bench_label} {relative_alpha:+.1f}%，空头压制明显")
            short_votes += 1.4
            scenario_strength += 10.0

        # 6) 消息面催化 news_catalyst
        if news_matches:
            matched_scenarios.append("news_catalyst")
            tags.append(f"消息催化({len(news_matches)})")
            if bull_news > bear_news:
                reasons.append(f"近72h 命中 {len(news_matches)} 条关联资讯（偏利好）")
                long_votes += 1.3
            elif bear_news > bull_news:
                reasons.append(f"近72h 命中 {len(news_matches)} 条关联资讯（偏利空）")
                short_votes += 1.3
            else:
                reasons.append(f"近72h 命中 {len(news_matches)} 条直接关联资讯")
            scenario_strength += min(14.0, 6.0 + len(news_matches) * 3.0)

        # 若趋势明显但未触发上述细分阈值，仍保留趋势共振作为基础机会
        if not matched_scenarios and p_bias in ("strong_bullish", "strong_bearish"):
            matched_scenarios.append("breakout")
            tags.append("多周期趋势延续" if p_bias == "strong_bullish" else "空头趋势延续")
            reasons.append(f"{primary_res.get('emaAlignment')}，{primary_res.get('macdStatus')}")
            scenario_strength += 8.0

        # 判定综合方向
        if "squeeze" in matched_scenarios and abs(long_votes - short_votes) < 1.2:
            direction = "neutral"
        elif long_votes >= short_votes + 0.8:
            direction = "long"
        elif short_votes >= long_votes + 0.8:
            direction = "short"
        else:
            direction = "neutral"

        # ========= 四维评分 (0~100) =========
        # 1. 多周期共振分 (0~30)
        p_score = abs(float(primary_extra.get("score") or 0.0))
        same_dir = (
            (p_bias in ("strong_bullish", "bullish") and h_bias in ("strong_bullish", "bullish"))
            or (p_bias in ("strong_bearish", "bearish") and h_bias in ("strong_bearish", "bearish"))
        )
        resonance_score = int(round(min(30.0, 8.0 + p_score * 5.0 + (8.0 if same_dir else 0.0))))

        # 2. 动量与形态分 (0~30)
        vol_bonus = min(8.0, max(0.0, (vol_ratio - 0.9) * 6.0))
        momentum_score = int(round(min(30.0, 6.0 + scenario_strength * 0.85 + vol_bonus)))

        # 3. 衍生品与流动性健康度分 (0~20)
        liq_score = min(12.0, max(3.0, (math.log10(max(item["volume24hUsdt"], 10_000.0)) - 4.0) * 3.0))
        deriv_bonus = 6.0
        if funding_rate_pct is not None:
            if direction == "long" and -0.05 <= funding_rate_pct <= 0.025:
                deriv_bonus = 8.0
            elif direction == "short" and -0.015 <= funding_rate_pct <= 0.06:
                deriv_bonus = 8.0
            elif abs(funding_rate_pct) >= 0.08:
                deriv_bonus = 4.0
        derivatives_score = int(round(min(20.0, liq_score + deriv_bonus)))

        # 4. 结构盈亏比与催化分 (0~20)
        plan = _compute_structure_plan(last_price, direction, bars_primary, ema20, atr_pct)
        rr = plan.get("rrRatio") or 0.0
        rr_bonus = min(10.0, rr * 4.0) if rr > 0 else 5.0
        news_bonus = min(10.0, len(news_matches) * 4.0)
        catalyst_score = int(round(min(20.0, rr_bonus + news_bonus)))

        total_score = max(20, min(98, resonance_score + momentum_score + derivatives_score + catalyst_score))

        # 构造可读入池理由
        if not reasons:
            reasons.append(f"{primary_res.get('emaAlignment')}，{primary_res.get('volumeNote')}")
        thesis = "；".join(reasons[:3]) + "。"

        # 轻量 K 线序列用于详情抽屉图表（最近 60 根）
        kline_preview = [
            {
                "time": b["time"],
                "open": b["open"],
                "high": b["high"],
                "low": b["low"],
                "close": b["close"],
                "volume": b["volume"],
            }
            for b in bars_primary[-60:]
        ]

        return {
            "symbol": symbol,
            "canonicalSymbol": item["canonicalSymbol"],
            "baseAsset": item["baseAsset"],
            "name": item["name"],
            "assetClass": item["assetClass"],
            "instType": inst_type,
            "marketBucket": item["marketBucket"],
            "direction": direction,
            "scenarios": matched_scenarios,
            "scenarioLabels": [SCENARIO_LABELS.get(s, s) for s in matched_scenarios],
            "tags": tags[:4],
            "totalScore": total_score,
            "scoreBreakdown": {
                "resonance": resonance_score,
                "momentum": momentum_score,
                "derivatives": derivatives_score,
                "catalyst": catalyst_score,
            },
            "latestPrice": round_price(last_price, last_price),
            "change24h": item["change24h"],
            "range24h": item["range24h"],
            "volume24hUsdt": item["volume24hUsdt"],
            "relativeAlpha": relative_alpha,
            "timeframe": timeframe,
            "higherTimeframe": higher_timeframe,
            "primaryBias": p_bias,
            "higherBias": h_bias,
            "rsi14": round(rsi14, 1),
            "volRatio": round(vol_ratio, 2),
            "atrPct": round(atr_pct, 2),
            "bbPct": bb["pct"],
            "bbwPercentile": bbw_percentile,
            "fundingRatePct": funding_rate_pct,
            "openInterestUsd": open_interest_usd,
            "emaAlignment": primary_res.get("emaAlignment", ""),
            "macdStatus": primary_res.get("macdStatus", ""),
            "volumeNote": primary_res.get("volumeNote", ""),
            "entryZone": plan["entryZone"],
            "invalidationPrice": plan["invalidationPrice"],
            "targetPrice": plan["targetPrice"],
            "rrRatio": plan["rrRatio"],
            "thesis": thesis,
            "newsMatches": news_matches,
            "klinePreview": kline_preview,
        }

    async def scan(
        self,
        session: AsyncSession,
        user_id: str,
        *,
        market_scope: str = "all",
        scenario: str = "all",
        timeframe: str = "4h",
        direction: str = "all",
        min_volume_usdt: float = 5_000_000.0,
        max_candidates: int = 32,
        limit: int = 24,
        keyword: Optional[str] = None,
    ) -> Dict[str, Any]:
        """执行一次完整的 L1+L2 手动机会扫描。"""
        started = time.monotonic()

        need_swap = market_scope in ("all", "crypto_swap", "us_stock_swap")
        need_spot = market_scope in ("all", "crypto_spot")

        swap_task = self._market_service.get_all_tickers_map("SWAP", force_refresh=True) if need_swap else asyncio.sleep(0, result={})
        spot_task = self._market_service.get_all_tickers_map("SPOT", force_refresh=True) if need_spot else asyncio.sleep(0, result={})
        news_task = _load_recent_user_news(session, user_id, max_age_hours=72, limit=120)

        swap_map, spot_map, news_pool = await asyncio.gather(swap_task, spot_task, news_task)

        universe: List[Dict[str, Any]] = []
        for row in swap_map.values():
            parsed = self._classify_ticker(row, "SWAP")
            if parsed:
                universe.append(parsed)
        for row in spot_map.values():
            parsed = self._classify_ticker(row, "SPOT")
            if parsed:
                universe.append(parsed)

        if not universe:
            raise RuntimeError("未能获取到交易所行情数据，请检查网络或 OKX 代理配置")

        regime = self._build_market_regime(universe)
        btc_chg = float(regime.get("btcChange24h") or 0.0)
        us100_chg = float(regime.get("us100Change24h") or 0.0)

        candidates = self._select_l1_candidates(
            universe,
            market_scope=market_scope,
            scenario=scenario,
            min_volume_usdt=min_volume_usdt,
            max_candidates=max_candidates,
            keyword=keyword,
            news_pool=news_pool,
        )

        higher_tf = HIGHER_TIMEFRAME_MAP.get(timeframe, "1d")
        sem = asyncio.Semaphore(8)
        analyzed_raw = await asyncio.gather(
            *[
                self._analyze_candidate(
                    cand,
                    timeframe=timeframe,
                    higher_timeframe=higher_tf,
                    btc_change_24h=btc_chg,
                    us100_change_24h=us100_chg,
                    sem=sem,
                )
                for cand in candidates
            ],
            return_exceptions=True,
        )

        signals: List[Dict[str, Any]] = []
        for res in analyzed_raw:
            if not isinstance(res, dict):
                continue
            if scenario != "all" and scenario not in (res.get("scenarios") or []):
                continue
            if direction != "all" and res.get("direction") != direction:
                continue
            signals.append(res)

        signals.sort(key=lambda x: (x["totalScore"], x.get("rrRatio") or 0.0, x["volume24hUsdt"]), reverse=True)
        final_signals = signals[:limit]
        duration_ms = int((time.monotonic() - started) * 1000)

        return {
            "marketRegime": regime,
            "signals": final_signals,
            "scannedUniverseCount": len(universe),
            "analyzedCandidateCount": len(candidates),
            "opportunityCount": len(final_signals),
            "durationMs": duration_ms,
        }
