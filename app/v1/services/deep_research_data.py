#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
深度研判数据采集与量化指标引擎

负责：
1. OKX 公共行情/多周期 K 线/衍生品指标（资金费率、OI、多空账户比、盘口深度、基差）并发拉取（无需 API Key）
2. 多周期（1d / 4h / 1h / 15m）技术指标与共振矩阵计算
3. 基于历史摆动高低点、均线与布林带的量化关键价位锚定
4. 本地「消息面分析」资讯库相关性检索与用户补充事件组装
"""
from __future__ import annotations

import asyncio
import math
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple

import httpx
from loguru import logger
from sqlalchemy import and_, desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from lib.okx.stock_perps import (
    commodity_perp_inst_id,
    extract_commodity_perp_base,
    extract_stock_perp_base,
    stock_perp_inst_id,
)
from models.inner_models.backtest_model import HistoricalKlineModel
from models.inner_models.news_intelligence_model import (
    NewsIntelligenceAgentModel,
    NewsIntelligenceItemModel,
)


RESEARCH_TIMEFRAMES: Tuple[str, ...] = ("1d", "4h", "1h", "15m")

TIMEFRAME_META: Dict[str, Dict[str, str]] = {
    "1d": {"okx_bar": "1D", "label": "日线（宏观趋势）"},
    "4h": {"okx_bar": "4H", "label": "4小时（波段结构）"},
    "1h": {"okx_bar": "1H", "label": "1小时（日内节奏）"},
    "15m": {"okx_bar": "15m", "label": "15分钟（短期触发）"},
}

ASSET_ALIASES: Dict[str, Tuple[str, ...]] = {
    "BTC": ("btc", "bitcoin", "比特币", "大饼", "ibit", "fbtc"),
    "ETH": ("eth", "ethereum", "以太坊", "以太", "l2", "质押"),
    "SOL": ("sol", "solana", "索拉纳"),
    "BNB": ("bnb", "binance", "币安"),
    "DOGE": ("doge", "dogecoin", "狗狗币"),
    "XRP": ("xrp", "ripple", "瑞波"),
    "ADA": ("ada", "cardano"),
    "AVAX": ("avax", "avalanche"),
    "LINK": ("link", "chainlink"),
    "TON": ("ton", "toncoin", "telegram"),
    "SUI": ("sui",),
    "OP": ("optimism", "op"),
    "ARB": ("arbitrum", "arb"),
    "XAU": ("xau", "gold", "黄金", "现货黄金", "金价", "comex"),
    "XAG": ("xag", "silver", "白银"),
}

MACRO_KEYWORDS: Tuple[str, ...] = (
    "美联储", "fed", "fomc", "cpi", "pce", "非农", "降息", "加息",
    "通胀", "美债", "美元", "dxy", "etf", "sec", "监管", "流动性",
    "财政", "关税", "宏观", "央行", "利率", "纳斯达克", "标普",
)

BULLISH_HINTS: Tuple[str, ...] = (
    "净流入", "批准", "通过", "降息", "新高", "突破", "增持", "买入",
    "利好", "扩张", "增长", "回暖", "合作", "上线", "回购", "销毁",
    "inflow", "approval", "cut", "rally", "surge", "bullish",
)

BEARISH_HINTS: Tuple[str, ...] = (
    "净流出", "加息", "鹰派", "诉讼", "监管打击", "被盗", "黑客", "解锁",
    "抛压", "暴跌", "清算", "利空", "萎缩", "推迟", "破产", "下架",
    "outflow", "hack", "lawsuit", "crash", "selloff", "bearish", "liquidation",
)


def round_price(value: float, reference_price: Optional[float] = None) -> float:
    """按资产价格量级智能保留小数位数。"""
    ref = abs(reference_price if reference_price is not None else value)
    if ref >= 1000:
        digits = 1
    elif ref >= 100:
        digits = 2
    elif ref >= 1:
        digits = 4
    elif ref >= 0.01:
        digits = 5
    else:
        digits = 6
    return round(float(value), digits)


def normalize_research_symbol(raw: str) -> Tuple[str, Literal["SWAP", "SPOT"], str]:
    """
    标准化用户输入的交易对为 OKX instId 格式。

    Examples:
        - "BTC-USDT-SWAP" -> ("BTC-USDT-SWAP", "SWAP", "BTC")
        - "BTC-USDT"      -> ("BTC-USDT", "SPOT", "BTC")
        - "BTCUSDT"       -> ("BTC-USDT", "SPOT", "BTC")
        - "BTCUSDT-SWAP"  -> ("BTC-USDT-SWAP", "SWAP", "BTC")
        - "BTC"           -> ("BTC-USDT-SWAP", "SWAP", "BTC")
    """
    cleaned = (raw or "").strip().upper().replace("/", "-").replace("_", "-")
    cleaned = re.sub(r"\s+", "", cleaned)
    if not cleaned:
        raise ValueError("交易对不能为空")

    # 美股等股票类标的在 OKX 仅有 USDT 永续（无现货），统一路由到 -USDT-SWAP
    stock_base = extract_stock_perp_base(cleaned)
    if stock_base:
        return stock_perp_inst_id(stock_base), "SWAP", stock_base
    commodity_base = extract_commodity_perp_base(cleaned)
    if commodity_base:
        return commodity_perp_inst_id(commodity_base), "SWAP", commodity_base

    if cleaned.endswith("-SWAP"):
        core = cleaned[:-5]
        if "-" in core:
            parts = [p for p in core.split("-") if p]
            base = parts[0]
            quote = parts[1] if len(parts) > 1 else "USDT"
            return f"{base}-{quote}-SWAP", "SWAP", base
        for quote in ("USDT", "USDC", "USD"):
            if core.endswith(quote) and len(core) > len(quote):
                base = core[: -len(quote)]
                return f"{base}-{quote}-SWAP", "SWAP", base
        return f"{core}-USDT-SWAP", "SWAP", core

    if cleaned.endswith("SWAP") and "-" not in cleaned and len(cleaned) > 4:
        core = cleaned[:-4]
        for quote in ("USDT", "USDC", "USD"):
            if core.endswith(quote) and len(core) > len(quote):
                base = core[: -len(quote)]
                return f"{base}-{quote}-SWAP", "SWAP", base

    if "-" in cleaned:
        parts = [p for p in cleaned.split("-") if p]
        if len(parts) >= 2:
            base, quote = parts[0], parts[1]
            return f"{base}-{quote}", "SPOT", base

    for quote in ("USDT", "USDC", "USD", "BTC", "ETH"):
        if cleaned.endswith(quote) and len(cleaned) > len(quote):
            base = cleaned[: -len(quote)]
            return f"{base}-{quote}", "SPOT", base

    # 纯币种名默认查永续合约（合约兼具资金费率/OI/多空比，深度研判维度更完整）
    return f"{cleaned}-USDT-SWAP", "SWAP", cleaned


def _safe_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        num = float(val)
        return num if math.isfinite(num) else default
    except (TypeError, ValueError):
        return default


class OkxPublicResearchClient:
    """OKX 公共行情与衍生品数据客户端（无需 API Key，自动继承 OKX_PROXY）。"""

    BASE_URL = "https://www.okx.com/api/v5"

    def __init__(self, proxy: Optional[str] = None, timeout: float = 12.0) -> None:
        self.proxy = proxy if proxy is not None else (os.getenv("OKX_PROXY") or None)
        self.timeout = timeout

    def _build_client(self, timeout: Optional[float] = None) -> httpx.AsyncClient:
        kwargs: Dict[str, Any] = {
            "verify": False,
            "timeout": timeout or self.timeout,
            "headers": {
                "User-Agent": "AgentTrading-DeepResearch/1.0",
                "Accept": "application/json",
            },
        }
        if self.proxy:
            # 兼容 httpx 0.27 (proxies) 与 httpx 0.28+ (proxy)
            try:
                return httpx.AsyncClient(proxies={"all://": self.proxy}, **kwargs)
            except TypeError:
                return httpx.AsyncClient(proxy=self.proxy, **kwargs)
        return httpx.AsyncClient(**kwargs)

    async def _get(
        self,
        path: str,
        params: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> List[Any]:
        url = f"{self.BASE_URL}{path}"
        async with self._build_client(timeout=timeout) as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            payload = resp.json()
            if str(payload.get("code")) != "0":
                raise RuntimeError(
                    f"OKX API error ({payload.get('code')}): {payload.get('msg') or 'unknown'}"
                )
            data = payload.get("data")
            return data if isinstance(data, list) else []

    async def get_ticker(self, inst_id: str, timeout: Optional[float] = None) -> Optional[Dict[str, Any]]:
        rows = await self._get("/market/ticker", {"instId": inst_id}, timeout=timeout)
        return rows[0] if rows and isinstance(rows[0], dict) else None

    async def get_candlesticks(
        self,
        inst_id: str,
        bar: str,
        limit: int = 220,
    ) -> List[Dict[str, Any]]:
        rows = await self._get(
            "/market/candles",
            {"instId": inst_id, "bar": bar, "limit": str(min(max(limit, 30), 300))},
        )
        bars: List[Dict[str, Any]] = []
        for item in rows:
            if not isinstance(item, (list, tuple)) or len(item) < 6:
                continue
            ts_ms = int(_safe_float(item[0], 0))
            if ts_ms <= 0:
                continue
            dt = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).replace(tzinfo=None)
            bars.append(
                {
                    "time": dt.isoformat(),
                    "open": _safe_float(item[1]),
                    "high": _safe_float(item[2]),
                    "low": _safe_float(item[3]),
                    "close": _safe_float(item[4]),
                    "volume": _safe_float(item[5]),
                }
            )
        bars.reverse()  # OKX 返回由新到旧，转为时间正序
        return bars

    async def get_funding_rate(self, inst_id: str) -> Optional[Dict[str, Any]]:
        rows = await self._get("/public/funding-rate", {"instId": inst_id})
        return rows[0] if rows and isinstance(rows[0], dict) else None

    async def get_open_interest(self, inst_id: str) -> Optional[Dict[str, Any]]:
        rows = await self._get("/public/open-interest", {"instType": "SWAP", "instId": inst_id})
        return rows[0] if rows and isinstance(rows[0], dict) else None

    async def get_oi_volume_history(self, ccy: str, period: str = "1H") -> List[Any]:
        return await self._get(
            "/rubik/stat/contracts/open-interest-volume",
            {"ccy": ccy, "period": period},
        )

    async def get_long_short_ratio(self, ccy: str, period: str = "1H") -> List[Any]:
        return await self._get(
            "/rubik/stat/contracts/long-short-account-ratio",
            {"ccy": ccy, "period": period},
        )

    async def get_orderbook(self, inst_id: str, sz: int = 20) -> Optional[Dict[str, Any]]:
        rows = await self._get("/market/books", {"instId": inst_id, "sz": str(sz)})
        return rows[0] if rows and isinstance(rows[0], dict) else None

    async def get_index_ticker(self, index_id: str) -> Optional[Dict[str, Any]]:
        rows = await self._get("/market/index-tickers", {"instId": index_id})
        return rows[0] if rows and isinstance(rows[0], dict) else None


# ==================== 技术指标计算 ====================


def compute_ema_series(values: Sequence[float], period: int) -> List[float]:
    """计算完整 EMA 序列（有效长度不足时退化为可用的均值）。"""
    n = len(values)
    if n == 0:
        return []
    if n < period:
        avg = sum(values) / n
        return [avg] * n
    alpha = 2.0 / (period + 1)
    first = sum(values[:period]) / period
    out = [first] * period
    ema = first
    for v in values[period:]:
        ema = alpha * v + (1.0 - alpha) * ema
        out.append(ema)
    return out


def compute_rsi14(closes: Sequence[float], period: int = 14) -> float:
    """计算 Wilder 平滑 RSI(14)。"""
    if len(closes) < period + 1:
        return 50.0
    gains: List[float] = []
    losses: List[float] = []
    for i in range(1, len(closes)):
        delta = closes[i] - closes[i - 1]
        gains.append(delta if delta > 0 else 0.0)
        losses.append(-delta if delta < 0 else 0.0)
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_loss <= 1e-12:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 1)


def compute_macd_detail(
    closes: Sequence[float],
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> Dict[str, float]:
    """计算 MACD(12, 26, 9) 及前一根柱体用于判断动能方向。"""
    if len(closes) < slow + signal:
        return {"dif": 0.0, "dea": 0.0, "hist": 0.0, "prev_hist": 0.0}
    ema_fast = compute_ema_series(closes, fast)
    ema_slow = compute_ema_series(closes, slow)
    dif_series = [f - s for f, s in zip(ema_fast[slow - 1 :], ema_slow[slow - 1 :])]
    dea_series = compute_ema_series(dif_series, signal)
    dif = dif_series[-1]
    dea = dea_series[-1]
    hist = dif - dea
    prev_hist = (dif_series[-2] - dea_series[-2]) if len(dif_series) >= 2 and len(dea_series) >= 2 else hist
    return {"dif": dif, "dea": dea, "hist": hist, "prev_hist": prev_hist}


def compute_bollinger_detail(
    closes: Sequence[float],
    period: int = 20,
    num_std: float = 2.0,
) -> Dict[str, float]:
    """计算布林带及价格百分位（0~100%）与带宽。"""
    if not closes:
        return {"upper": 0.0, "middle": 0.0, "lower": 0.0, "pct": 50.0, "bandwidth_pct": 0.0}
    window = closes[-min(len(closes), period) :]
    mid = sum(window) / len(window)
    variance = sum((x - mid) ** 2 for x in window) / len(window)
    std = math.sqrt(max(variance, 0.0))
    upper = mid + num_std * std
    lower = mid - num_std * std
    width = upper - lower
    last = closes[-1]
    pct = 50.0 if width <= 1e-12 else ((last - lower) / width) * 100.0
    bw_pct = (width / mid * 100.0) if mid > 0 else 0.0
    return {
        "upper": upper,
        "middle": mid,
        "lower": lower,
        "pct": round(max(0.0, min(100.0, pct)), 1),
        "bandwidth_pct": round(bw_pct, 2),
    }


def compute_atr14_pct(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    period: int = 14,
) -> float:
    """计算 ATR(14) 占最新收盘价的百分比。"""
    n = min(len(highs), len(lows), len(closes))
    if n < 2 or closes[-1] <= 0:
        return 0.0
    trs: List[float] = []
    for i in range(1, n):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        trs.append(tr)
    window = trs[-min(len(trs), period) :]
    atr_val = sum(window) / len(window) if window else 0.0
    return round((atr_val / closes[-1]) * 100.0, 2)


def analyze_timeframe_bars(
    timeframe: str,
    bars: Sequence[Dict[str, Any]],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    基于单个周期的 K 线序列计算 TimeframeResonanceItem 及扩展量化特征。
    """
    meta = TIMEFRAME_META.get(timeframe, {"label": timeframe})
    if not bars:
        empty_item = {
            "timeframe": timeframe,
            "label": meta["label"],
            "bias": "neutral",
            "trendStrength": "weak",
            "emaAlignment": "暂无足够 K 线数据",
            "rsi14": 50.0,
            "macdStatus": "数据不足",
            "bbPosition": "中轨附近（50%）",
            "atrPct": 0.0,
            "volumeNote": "量能数据缺失",
            "keySignal": f"{meta['label']}暂无有效 K 线数据，保持观望",
        }
        return empty_item, {}

    closes = [b["close"] for b in bars]
    highs = [b["high"] for b in bars]
    lows = [b["low"] for b in bars]
    vols = [b["volume"] for b in bars]
    last_close = closes[-1]

    ema20 = compute_ema_series(closes, 20)[-1]
    ema50 = compute_ema_series(closes, 50)[-1]
    ema200 = compute_ema_series(closes, 200)[-1] if len(closes) >= 60 else ema50
    rsi14 = compute_rsi14(closes, 14)
    macd_info = compute_macd_detail(closes)
    bb = compute_bollinger_detail(closes, 20, 2.0)
    atr_pct = compute_atr14_pct(highs, lows, closes, 14)

    # 均线结构打分与文案
    score = 0.0
    if last_close > ema20 > ema50 > ema200:
        ema_alignment = "EMA20 > EMA50 > EMA200 多头排列"
        score += 2.0
    elif last_close > ema20 and ema20 >= ema50:
        ema_alignment = "价格站上 EMA20/EMA50 偏多运行"
        score += 1.2
    elif last_close < ema20 < ema50 < ema200:
        ema_alignment = "EMA20 < EMA50 < EMA200 空头排列"
        score -= 2.0
    elif last_close < ema20 and ema20 <= ema50:
        ema_alignment = "价格承压于 EMA20/EMA50 下方"
        score -= 1.2
    else:
        ema_alignment = "短期均线交织震荡整理"

    # MACD 动能打分与文案
    dif, dea, hist, prev_hist = (
        macd_info["dif"],
        macd_info["dea"],
        macd_info["hist"],
        macd_info["prev_hist"],
    )
    if dif > 0 and hist > 0:
        if hist >= prev_hist:
            macd_status = "零轴上方金叉红柱扩张"
            score += 1.2
        else:
            macd_status = "零轴上方红柱收敛（动能趋缓）"
            score += 0.5
    elif dif <= 0 and hist > 0:
        macd_status = "零轴下方底背离修复/柱体翻红"
        score += 0.4
    elif dif < 0 and hist < 0:
        if hist <= prev_hist:
            macd_status = "零轴下方死叉绿柱放大"
            score -= 1.2
        else:
            macd_status = "零轴下方绿柱缩短（跌势缓和）"
            score -= 0.5
    elif dif >= 0 and hist < 0:
        macd_status = "零轴上方回撤死叉/绿柱初现"
        score -= 0.4
    else:
        macd_status = "零轴附近粘合等待方向"

    # RSI 位置打分
    if rsi14 >= 68:
        score += 0.6
    elif rsi14 >= 55:
        score += 0.4
    elif rsi14 <= 32:
        score -= 0.6
    elif rsi14 <= 45:
        score -= 0.4

    # 布林带位置描述
    bb_pct = bb["pct"]
    if bb["bandwidth_pct"] > 0 and bb["bandwidth_pct"] < (1.2 if timeframe == "15m" else 3.2):
        bb_position = f"布林带收口蓄势（{int(round(bb_pct))}%）"
    elif bb_pct >= 85:
        bb_position = f"贴近上轨运行（{int(round(bb_pct))}%）"
    elif bb_pct >= 58:
        bb_position = f"中上轨之间（{int(round(bb_pct))}%）"
    elif bb_pct <= 15:
        bb_position = f"贴近下轨承压（{int(round(bb_pct))}%）"
    elif bb_pct <= 42:
        bb_position = f"中下轨之间（{int(round(bb_pct))}%）"
    else:
        bb_position = f"中轨附近震荡（{int(round(bb_pct))}%）"

    # 量能分析
    vol_window = vols[-min(len(vols), 20) :]
    avg_vol = sum(vol_window) / len(vol_window) if vol_window else 0.0
    recent_vol = sum(vols[-min(len(vols), 3) :]) / min(len(vols), 3) if vols else 0.0
    vol_ratio = (recent_vol / avg_vol) if avg_vol > 0 else 1.0
    if vol_ratio >= 1.5:
        volume_note = f"近 3 根 K 线明显放量（均量 {vol_ratio:.1f} 倍）"
    elif vol_ratio >= 1.15:
        volume_note = f"成交量温和放大（均量 {vol_ratio:.1f} 倍）"
    elif vol_ratio <= 0.7:
        volume_note = f"成交量明显萎缩（均量 {vol_ratio:.1f} 倍），观望情绪偏浓"
    else:
        volume_note = "成交量处于 20 周期均值附近，换手平稳"

    # 综合方向与趋势强度
    if score >= 2.6:
        bias = "strong_bullish"
        strength = "strong"
    elif score >= 0.9:
        bias = "bullish"
        strength = "moderate" if score < 2.0 else "strong"
    elif score <= -2.6:
        bias = "strong_bearish"
        strength = "strong"
    elif score <= -0.9:
        bias = "bearish"
        strength = "moderate" if score > -2.0 else "strong"
    else:
        bias = "neutral"
        strength = "weak"

    # 关键支撑/阻力参考用于关键信号摘要
    lookback = min(len(bars), 24)
    recent_high = round_price(max(highs[-lookback:]), last_close)
    recent_low = round_price(min(lows[-lookback:]), last_close)
    ema20_r = round_price(ema20, last_close)

    if bias in ("strong_bullish", "bullish"):
        key_signal = f"{ema_alignment}，回踩 EMA20({ema20_r}) 支撑有效，上方关注 {recent_high} 压力测试"
    elif bias in ("strong_bearish", "bearish"):
        key_signal = f"{ema_alignment}，反抽受制于 EMA20({ema20_r})，下方关注 {recent_low} 支撑防守"
    else:
        key_signal = f"价格围绕 {ema20_r} 窄幅整理，区间 {recent_low} ~ {recent_high} 等待放量选择方向"

    resonance_item = {
        "timeframe": timeframe,
        "label": meta["label"],
        "bias": bias,
        "trendStrength": strength,
        "emaAlignment": ema_alignment,
        "rsi14": rsi14,
        "macdStatus": macd_status,
        "bbPosition": bb_position,
        "atrPct": atr_pct,
        "volumeNote": volume_note,
        "keySignal": key_signal,
    }
    extra = {
        "lastClose": round_price(last_close, last_close),
        "ema20": ema20_r,
        "ema50": round_price(ema50, last_close),
        "ema200": round_price(ema200, last_close),
        "bbUpper": round_price(bb["upper"], last_close),
        "bbMiddle": round_price(bb["middle"], last_close),
        "bbLower": round_price(bb["lower"], last_close),
        "recentHigh": recent_high,
        "recentLow": recent_low,
        "volRatio": round(vol_ratio, 2),
        "score": round(score, 2),
    }
    return resonance_item, extra


def compute_overall_bias_from_timeframes(timeframes: Sequence[Dict[str, Any]]) -> Tuple[str, int]:
    """根据多周期加权共振计算客观基准倾向与置信度（作为 LLM 参考及兜底）。"""
    weights = {"1d": 0.35, "4h": 0.30, "1h": 0.20, "15m": 0.15}
    bias_val = {
        "strong_bullish": 2.0,
        "bullish": 1.0,
        "neutral": 0.0,
        "bearish": -1.0,
        "strong_bearish": -2.0,
    }
    weighted = 0.0
    total_w = 0.0
    for item in timeframes:
        w = weights.get(item.get("timeframe", ""), 0.2)
        weighted += bias_val.get(item.get("bias", "neutral"), 0.0) * w
        total_w += w
    norm = weighted / total_w if total_w > 0 else 0.0

    if norm >= 1.25:
        overall = "strong_bullish"
    elif norm >= 0.35:
        overall = "bullish"
    elif norm <= -1.25:
        overall = "strong_bearish"
    elif norm <= -0.35:
        overall = "bearish"
    else:
        overall = "neutral"

    # 共振一致性越高，基础置信度越高（范围 52~84）
    confidence = int(round(54 + min(abs(norm) / 2.0, 1.0) * 28))
    return overall, max(40, min(90, confidence))


def compute_quantitative_key_levels(
    current_price: float,
    kline_map: Dict[str, List[Dict[str, Any]]],
    overall_bias: str = "neutral",
) -> Dict[str, Any]:
    """
    基于 4H / 1D 摆动高低点、均线与 ATR 锚定关键支撑/阻力/分水岭/失效位。
    """
    price = current_price
    if price <= 0:
        for tf in ("4h", "1h", "1d", "15m"):
            if kline_map.get(tf):
                price = kline_map[tf][-1]["close"]
                break
    if price <= 0:
        return {
            "strongResistance": [],
            "pivotPrice": 0.0,
            "strongSupport": [],
            "watchZone": None,
            "invalidationPrice": None,
        }

    bars_4h = kline_map.get("4h") or kline_map.get("1h") or []
    bars_1d = kline_map.get("1d") or bars_4h

    highs_4h = [b["high"] for b in bars_4h[-48:]] or [price * 1.03]
    lows_4h = [b["low"] for b in bars_4h[-48:]] or [price * 0.97]
    closes_4h = [b["close"] for b in bars_4h[-48:]] or [price]

    highs_1d = [b["high"] for b in bars_1d[-30:]] or [price * 1.06]
    lows_1d = [b["low"] for b in bars_1d[-30:]] or [price * 0.94]

    atr_pct = compute_atr14_pct(highs_4h, lows_4h, closes_4h, 14)
    step = max(atr_pct / 100.0, 0.015)

    # 经典枢轴点（结合 4H 近期区间与现价）
    h_ref = max(highs_4h[-18:])
    l_ref = min(lows_4h[-18:])
    raw_pivot = (h_ref + l_ref + price) / 3.0
    pivot = round_price(raw_pivot, price)

    # 候选阻力（大于当前价）
    cand_res = sorted(
        {
            v
            for v in (
                max(highs_4h[-18:]),
                max(highs_4h),
                max(highs_1d[-14:]),
                max(highs_1d),
            )
            if v > price * 1.004
        }
    )
    r1 = cand_res[0] if cand_res else price * (1.0 + step * 1.3)
    r2_candidates = [v for v in cand_res if v > r1 * 1.008]
    r2 = r2_candidates[0] if r2_candidates else r1 * (1.0 + step * 1.2)

    # 候选支撑（小于当前价）
    cand_sup = sorted(
        {
            v
            for v in (
                min(lows_4h[-18:]),
                min(lows_4h),
                min(lows_1d[-14:]),
                min(lows_1d),
            )
            if 0 < v < price * 0.996
        },
        reverse=True,
    )
    s1 = cand_sup[0] if cand_sup else price * (1.0 - step * 1.3)
    s2_candidates = [v for v in cand_sup if v < s1 * 0.992]
    s2 = s2_candidates[0] if s2_candidates else s1 * (1.0 - step * 1.2)

    r1_r, r2_r = round_price(r1, price), round_price(r2, price)
    s1_r, s2_r = round_price(s1, price), round_price(s2, price)

    is_bear = overall_bias in ("bearish", "strong_bearish")
    if is_bear:
        watch_lo = round_price(min(pivot, r1_r) * 0.996 + max(pivot, price) * 0.004, price)
        watch_hi = r1_r
        if watch_lo >= watch_hi:
            watch_lo = round_price(r1_r * 0.99, price)
        invalidation = round_price(r1_r * (1.0 + step * 0.45), price)
    else:
        watch_lo = s1_r
        watch_hi = round_price(min(pivot, price), price)
        if watch_hi <= watch_lo:
            watch_hi = round_price(s1_r * 1.012, price)
        invalidation = round_price(s1_r * (1.0 - step * 0.45), price)

    return {
        "strongResistance": [r1_r, r2_r],
        "pivotPrice": pivot,
        "strongSupport": [s1_r, s2_r],
        "watchZone": [min(watch_lo, watch_hi), max(watch_lo, watch_hi)],
        "invalidationPrice": invalidation,
    }


def build_derivatives_sentiment(
    funding_raw: Optional[Dict[str, Any]],
    oi_raw: Optional[Dict[str, Any]],
    oi_history: Sequence[Any],
    ls_history: Sequence[Any],
    orderbook_raw: Optional[Dict[str, Any]],
    index_raw: Optional[Dict[str, Any]],
    current_price: float,
) -> Optional[Dict[str, Any]]:
    """将 OKX 衍生品原始接口结果标准化为 DerivativesSentiment 结构。"""
    if not any([funding_raw, oi_raw, oi_history, ls_history, orderbook_raw]):
        return None

    # 1. 资金费率
    funding_rate = _safe_float((funding_raw or {}).get("fundingRate"), 0.0)
    funding_rate_pct = round(funding_rate * 100.0, 4)
    funding_annualized_pct = round(funding_rate_pct * 3.0 * 365.0, 2)
    if funding_rate_pct >= 0.025:
        funding_state = "overheated"
    elif funding_rate_pct < 0:
        funding_state = "negative"
    else:
        funding_state = "neutral"

    # 2. 合约持仓量 (OI) 与 24h 变化
    oi_usd = _safe_float((oi_raw or {}).get("oiUsd"), 0.0)
    if oi_usd <= 0:
        oi_ccy = _safe_float((oi_raw or {}).get("oiCcy"), 0.0)
        if oi_ccy > 0 and current_price > 0:
            oi_usd = oi_ccy * current_price

    oi_change_24h_pct = 0.0
    if isinstance(oi_history, Sequence) and len(oi_history) >= 2:
        # OKX rubik 返回按时间降序：[ts, oi, vol]
        try:
            latest_oi = _safe_float(oi_history[0][1], 0.0)
            ref_idx = min(24, len(oi_history) - 1)
            prev_oi = _safe_float(oi_history[ref_idx][1], 0.0)
            if latest_oi > 0 and prev_oi > 0:
                oi_change_24h_pct = round(((latest_oi - prev_oi) / prev_oi) * 100.0, 2)
            if oi_usd <= 0 and latest_oi > 0:
                oi_usd = latest_oi
        except Exception:
            pass

    # 3. 全网多空账户比
    long_pct = 50.0
    short_pct = 50.0
    if isinstance(ls_history, Sequence) and len(ls_history) >= 1:
        try:
            ratio = _safe_float(ls_history[0][1], 1.0)
            if ratio > 0:
                long_pct = round((ratio / (1.0 + ratio)) * 100.0, 1)
                short_pct = round(100.0 - long_pct, 1)
        except Exception:
            pass

    # 4. 盘口买卖深度比
    bid_pct = 50.0
    if isinstance(orderbook_raw, dict):
        bids = orderbook_raw.get("bids") or []
        asks = orderbook_raw.get("asks") or []
        bid_notional = sum(_safe_float(b[0]) * _safe_float(b[1]) for b in bids if len(b) >= 2)
        ask_notional = sum(_safe_float(a[0]) * _safe_float(a[1]) for a in asks if len(a) >= 2)
        if bid_notional + ask_notional > 0:
            bid_pct = round((bid_notional / (bid_notional + ask_notional)) * 100.0, 1)

    # 5. 永续相对指数基差
    basis_pct = 0.0
    index_px = _safe_float((index_raw or {}).get("idxPx"), 0.0)
    if index_px > 0 and current_price > 0:
        basis_pct = round(((current_price - index_px) / index_px) * 100.0, 3)

    # 6. 量化衍生品摘要
    parts: List[str] = []
    if funding_state == "overheated":
        parts.append(f"资金费率偏高（{funding_rate_pct:+.4f}%，年化 {funding_annualized_pct:.1f}%），多头杠杆偏拥挤")
    elif funding_state == "negative":
        parts.append(f"资金费率为负（{funding_rate_pct:+.4f}%），空头付费且存在潜在轧空燃料")
    else:
        parts.append(f"资金费率温和健康（{funding_rate_pct:+.4f}%，年化 {funding_annualized_pct:.1f}%）")

    if oi_change_24h_pct >= 3.0:
        parts.append(f"24h 合约持仓量增长 {oi_change_24h_pct:+.2f}%，增量资金进场活跃")
    elif oi_change_24h_pct <= -3.0:
        parts.append(f"24h 合约持仓量回落 {oi_change_24h_pct:+.2f}%，资金偏去杠杆观望")

    if long_pct >= 62.0:
        parts.append(f"散户多空账户比达 {long_pct:.1f}%，需防范多头拥挤回调")
    elif short_pct >= 58.0:
        parts.append(f"空头账户占比偏高（{short_pct:.1f}%），警惕向上扫空单流动性")

    return {
        "fundingRatePct": funding_rate_pct,
        "fundingAnnualizedPct": funding_annualized_pct,
        "fundingState": funding_state,
        "openInterestUsd": round(oi_usd, 2),
        "openInterestChange24hPct": oi_change_24h_pct,
        "longAccountPct": long_pct,
        "shortAccountPct": short_pct,
        "orderbookBidPct": bid_pct,
        "basisPct": basis_pct,
        "summary": "；".join(parts) + "。",
    }


async def _load_db_klines_fallback(
    session: Optional[AsyncSession],
    symbol: str,
    timeframe: str,
    limit: int = 120,
) -> List[Dict[str, Any]]:
    """当 OKX 公共网络不可达时，尝试从本地 historical_klines 表降级读取。"""
    if session is None:
        return []
    candidate_symbols = [symbol]
    if symbol.endswith("-SWAP"):
        candidate_symbols.append(symbol[:-5])
    for sym in candidate_symbols:
        q = (
            select(HistoricalKlineModel)
            .where(
                and_(
                    HistoricalKlineModel.symbol == sym,
                    HistoricalKlineModel.interval == timeframe,
                )
            )
            .order_by(desc(HistoricalKlineModel.timestamp))
            .limit(limit)
        )
        rows = list((await session.execute(q)).scalars().all())
        if rows:
            rows.reverse()
            return [
                {
                    "time": row.timestamp.isoformat(),
                    "open": float(row.open_price),
                    "high": float(row.high_price),
                    "low": float(row.low_price),
                    "close": float(row.close_price),
                    "volume": float(row.volume),
                }
                for row in rows
            ]
    return []


async def collect_market_and_derivatives_snapshot(
    symbol: str,
    inst_type: Literal["SWAP", "SPOT"],
    base_ccy: str,
    session: Optional[AsyncSession] = None,
    client: Optional[OkxPublicResearchClient] = None,
) -> Dict[str, Any]:
    """
    并发采集多周期 K 线、实时 Ticker 及衍生品微观情绪。
    """
    okx = client or OkxPublicResearchClient()

    async def _fetch_tf(tf: str) -> Tuple[str, List[Dict[str, Any]]]:
        bar = TIMEFRAME_META[tf]["okx_bar"]
        try:
            bars = await okx.get_candlesticks(symbol, bar, limit=220)
            if bars:
                return tf, bars
        except Exception as exc:
            logger.warning("深度研判拉取 {} {} K线失败，尝试本地缓存降级: {}", symbol, tf, exc)
        cached = await _load_db_klines_fallback(session, symbol, tf, limit=220)
        return tf, cached

    async def _safe_call(coro, label: str):
        try:
            return await coro
        except Exception as exc:
            logger.debug("深度研判可选数据拉取跳过 ({}): {}", label, exc)
            return None

    tf_tasks = [_fetch_tf(tf) for tf in RESEARCH_TIMEFRAMES]
    ticker_task = _safe_call(okx.get_ticker(symbol), f"ticker:{symbol}")

    if inst_type == "SWAP":
        deriv_tasks = [
            _safe_call(okx.get_funding_rate(symbol), f"funding:{symbol}"),
            _safe_call(okx.get_open_interest(symbol), f"oi:{symbol}"),
            _safe_call(okx.get_oi_volume_history(base_ccy, "1H"), f"oi_hist:{base_ccy}"),
            _safe_call(okx.get_long_short_ratio(base_ccy, "1H"), f"ls_ratio:{base_ccy}"),
            _safe_call(okx.get_orderbook(symbol, 20), f"book:{symbol}"),
            _safe_call(okx.get_index_ticker(f"{base_ccy}-USDT"), f"index:{base_ccy}-USDT"),
        ]
        results = await asyncio.gather(*tf_tasks, ticker_task, *deriv_tasks)
        tf_results = results[: len(RESEARCH_TIMEFRAMES)]
        ticker = results[len(RESEARCH_TIMEFRAMES)]
        funding_raw, oi_raw, oi_hist, ls_hist, ob_raw, idx_raw = results[len(RESEARCH_TIMEFRAMES) + 1 :]
    else:
        results = await asyncio.gather(*tf_tasks, ticker_task)
        tf_results = results[: len(RESEARCH_TIMEFRAMES)]
        ticker = results[len(RESEARCH_TIMEFRAMES)]
        funding_raw = oi_raw = oi_hist = ls_hist = ob_raw = idx_raw = None

    full_bars_map: Dict[str, List[Dict[str, Any]]] = {tf: bars for tf, bars in tf_results}

    if not any(full_bars_map.values()) and not ticker:
        raise ValueError(
            f"无法获取 {symbol} 的实时行情与 K 线数据，请确认交易对格式正确或检查网络/OKX_PROXY 配置"
        )

    # 提取现价与 24h 涨跌幅
    last_price = _safe_float((ticker or {}).get("last"), 0.0)
    open_24h = _safe_float((ticker or {}).get("open24h"), 0.0)
    high_24h = _safe_float((ticker or {}).get("high24h"), 0.0)
    low_24h = _safe_float((ticker or {}).get("low24h"), 0.0)
    if last_price <= 0:
        for tf in ("15m", "1h", "4h", "1d"):
            if full_bars_map.get(tf):
                last_price = full_bars_map[tf][-1]["close"]
                break

    if last_price > 0 and open_24h > 0:
        change_24h_pct = round(((last_price - open_24h) / open_24h) * 100.0, 2)
    elif full_bars_map.get("1h") and len(full_bars_map["1h"]) >= 24:
        p24 = full_bars_map["1h"][-24]["close"]
        change_24h_pct = round(((last_price - p24) / p24) * 100.0, 2) if p24 > 0 else 0.0
    else:
        change_24h_pct = 0.0

    # 计算多周期共振矩阵（严格保持 1d -> 4h -> 1h -> 15m 顺序）
    timeframes: List[Dict[str, Any]] = []
    tf_extras: Dict[str, Dict[str, Any]] = {}
    kline_series: Dict[str, List[Dict[str, Any]]] = {}
    for tf in RESEARCH_TIMEFRAMES:
        bars = full_bars_map.get(tf) or []
        item, extra = analyze_timeframe_bars(tf, bars)
        timeframes.append(item)
        tf_extras[tf] = extra
        # 图表保留最近 64 根 K 线，兼顾展示清晰度与数据库存储体积
        kline_series[tf] = bars[-64:]

    overall_bias, base_confidence = compute_overall_bias_from_timeframes(timeframes)
    key_levels = compute_quantitative_key_levels(last_price, full_bars_map, overall_bias)
    derivatives = (
        build_derivatives_sentiment(
            funding_raw=funding_raw,
            oi_raw=oi_raw,
            oi_history=oi_hist or [],
            ls_history=ls_hist or [],
            orderbook_raw=ob_raw,
            index_raw=idx_raw,
            current_price=last_price,
        )
        if inst_type == "SWAP"
        else None
    )

    return {
        "symbol": symbol,
        "instType": inst_type,
        "baseCcy": base_ccy,
        "priceAtAnalysis": round_price(last_price, last_price),
        "currentPrice": round_price(last_price, last_price),
        "change24hPct": change_24h_pct,
        "high24h": round_price(high_24h, last_price) if high_24h > 0 else None,
        "low24h": round_price(low_24h, last_price) if low_24h > 0 else None,
        "timeframes": timeframes,
        "timeframeExtras": tf_extras,
        "klineSeries": kline_series,
        "derivatives": derivatives,
        "baseOverallBias": overall_bias,
        "baseConfidence": base_confidence,
        "quantitativeKeyLevels": key_levels,
    }


def _classify_news_heuristically(
    title: str,
    summary: str,
    base_ccy: str,
) -> Tuple[str, str, str, str]:
    """基于关键词为资讯提供初始 (impact, importance, category, impactNote)。"""
    text = f"{title} {summary}".lower()
    aliases = ASSET_ALIASES.get(base_ccy.upper(), (base_ccy.lower(),))

    bull_hits = sum(1 for k in BULLISH_HINTS if k in text)
    bear_hits = sum(1 for k in BEARISH_HINTS if k in text)
    if bull_hits > bear_hits:
        impact = "bullish"
    elif bear_hits > bull_hits:
        impact = "bearish"
    else:
        impact = "neutral"

    has_symbol = any(a in text for a in aliases)
    has_macro = any(k in text for k in MACRO_KEYWORDS)

    if has_symbol:
        category = "symbol"
        importance = "high" if (bull_hits + bear_hits) > 0 else "medium"
        note = f"与 {base_ccy.upper()} 基本面或资金面直接相关，纳入本次研判参考。"
    elif has_macro:
        category = "macro"
        importance = "high"
        note = "涉及宏观流动性或政策预期，对风险资产整体估值与风险偏好具有传导影响。"
    else:
        category = "sentiment"
        importance = "medium" if (bull_hits + bear_hits) > 0 else "low"
        note = "反映市场阶段性情绪与资金关注方向。"
    return impact, importance, category, note


async def fetch_relevant_news_items(
    session: AsyncSession,
    user_id: str,
    base_ccy: str,
    news_agent_ids: Optional[Sequence[str]] = None,
    custom_context: Optional[str] = None,
    limit: int = 8,
    max_age_days: int = 7,
) -> List[Dict[str, Any]]:
    """
    从本地「消息面分析」资讯库聚合与标的及宏观相关的近期有效资讯，并融合用户手动补充事件。

    时效性硬约束：
    - 严格剔除超过 `max_age_days` 天（深度研判默认 7 天、持仓分析 3 天）的历史旧闻；
    - 取消无时间上限兜底查询，避免采集任务暂停后把数周/数月前的旧闻注入当前分析导致偏差。
    """
    results: List[Dict[str, Any]] = []
    now = datetime.now()
    clean_context = (custom_context or "").strip()
    if clean_context:
        impact, _, _, _ = _classify_news_heuristically(clean_context, "", base_ccy)
        results.append(
            {
                "id": f"user-note-{int(now.timestamp())}",
                "title": f"用户补充关注：{clean_context[:36]}{'...' if len(clean_context) > 36 else ''}",
                "summary": clean_context,
                "sourceName": "用户手动补充",
                "publishedAt": now.isoformat(),
                "ageHours": 0.0,
                "freshnessLabel": "刚刚补充",
                "impact": impact,
                "importance": "high",
                "category": "user_note",
                "impactNote": "已作为高优先级上下文纳入本次多空推演与情景研判。",
            }
        )

    # 查询当前用户的消息面采集任务
    agent_cond = [NewsIntelligenceAgentModel.user_id == user_id]
    filtered_ids = [aid.strip() for aid in (news_agent_ids or []) if aid and aid.strip()]
    if filtered_ids:
        agent_cond.append(NewsIntelligenceAgentModel.id.in_(filtered_ids))

    agent_rows = list(
        (await session.execute(select(NewsIntelligenceAgentModel).where(and_(*agent_cond)))).scalars().all()
    )
    if not agent_rows:
        return results

    agent_map = {a.id: a for a in agent_rows}
    effective_days = max(1, min(30, int(max_age_days)))
    cutoff = now - timedelta(days=effective_days)
    item_q = (
        select(NewsIntelligenceItemModel)
        .where(
            and_(
                NewsIntelligenceItemModel.agent_id.in_(list(agent_map.keys())),
                NewsIntelligenceItemModel.sort_time >= cutoff,
            )
        )
        .order_by(desc(NewsIntelligenceItemModel.sort_time))
        .limit(80)
    )
    rows = list((await session.execute(item_q)).scalars().all())
    if not rows:
        # 严格宁缺毋滥：窗口内无新鲜资讯时直接返回（仅保留用户手动补充事件），绝不回捞过期旧闻
        logger.info(
            "本地消息面近 {} 天无有效资讯 (user={}, base_ccy={})，已跳过过期历史新闻",
            effective_days,
            user_id,
            base_ccy,
        )
        return results

    def _to_naive(dt: Optional[datetime]) -> Optional[datetime]:
        if dt is None:
            return None
        if dt.tzinfo is not None:
            return dt.astimezone().replace(tzinfo=None)
        return dt

    aliases = ASSET_ALIASES.get(base_ccy.upper(), (base_ccy.lower(),))
    scored: List[Tuple[float, float, datetime, NewsIntelligenceItemModel]] = []
    max_age_hours = effective_days * 24.0
    for row in rows:
        ev_dt = _to_naive(row.event_time)
        sort_dt = _to_naive(row.sort_time)
        ing_dt = _to_naive(row.ingested_at)
        pub_dt = ev_dt or sort_dt or ing_dt
        if pub_dt is None:
            continue
        # 若 event_time 明确早于窗口下限（防止“近期入库的陈旧新闻”混入），同样直接过滤
        if ev_dt is not None and ev_dt < cutoff:
            continue
        age_hours = max(0.0, (now - pub_dt).total_seconds() / 3600.0)
        if age_hours > max_age_hours:
            continue

        title = row.title or ""
        summary = row.summary or ""
        hay = f"{title} {summary}".lower()
        agent = agent_map.get(row.agent_id)
        agent_meta = f"{getattr(agent, 'symbol_codes', '') or ''} {getattr(agent, 'custom_keywords', '') or ''}".lower()

        score = 0.0
        if any(a in hay for a in aliases):
            score += 5.0
        elif any(a in agent_meta for a in aliases):
            score += 2.0
        if any(k in hay for k in MACRO_KEYWORDS):
            score += 3.0
        if any(w in hay for w in ("crypto", "加密", "数字货币", "币圈", "合约", "交易所")):
            score += 1.5

        # 强化时效衰减权重：24h 内最高优，72h 内次优，3~7 天大幅降权
        if age_hours <= 24.0:
            recency_bonus = 4.5 - (age_hours / 24.0) * 1.5
        elif age_hours <= 72.0:
            recency_bonus = 2.5 - ((age_hours - 24.0) / 48.0) * 1.5
        else:
            recency_bonus = max(0.0, 0.8 - (age_hours - 72.0) / 120.0)

        scored.append((score + recency_bonus, age_hours, pub_dt, row))

    scored.sort(key=lambda item: (item[0], item[2]), reverse=True)
    max_db_items = max(0, limit - len(results))
    seen_titles = set()
    for _, age_hours, pub_dt, row in scored:
        if len(results) >= limit or max_db_items <= 0:
            break
        norm_title = (row.title or "").strip().lower()
        if not norm_title or norm_title in seen_titles:
            continue
        seen_titles.add(norm_title)

        impact, importance, category, note = _classify_news_heuristically(
            row.title or "",
            row.summary or "",
            base_ccy,
        )
        agent = agent_map.get(row.agent_id)
        source_prefix = f"消息面分析 · {agent.name}" if agent and agent.name else "消息面分析"
        source_name = (
            f"{source_prefix} ({row.source_name})"
            if row.source_name and row.source_name not in source_prefix
            else (row.source_name or source_prefix)
        )
        freshness_label = "24h内" if age_hours <= 24.0 else ("72h内" if age_hours <= 72.0 else "7日内")
        results.append(
            {
                "id": row.id,
                "title": row.title,
                "summary": (row.summary or row.title or "").strip(),
                "sourceName": source_name,
                "publishedAt": pub_dt.isoformat(),
                "ageHours": round(age_hours, 1),
                "freshnessLabel": freshness_label,
                "impact": impact,
                "importance": importance,
                "category": category,
                "impactNote": note,
            }
        )

    return results
