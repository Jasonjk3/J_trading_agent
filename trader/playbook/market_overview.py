"""多周期纯数值盘面特征提取器（零画图开销、精确 OHLCV/EMA/RSI/ATR/摆动高低点）。"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

_TF_SECONDS: Dict[str, int] = {
    "1m": 60,
    "3m": 180,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "2h": 7200,
    "4h": 14400,
    "6h": 21600,
    "12h": 43200,
    "1d": 86400,
    "1w": 604800,
}


def _tf_sort_key(tf: str) -> Tuple[int, str]:
    norm = str(tf or "").strip().lower()
    return (_TF_SECONDS.get(norm, 3600), norm)


def _bar_ohlcv(bar: Any) -> Optional[Tuple[float, float, float, float, float, Optional[datetime]]]:
    try:
        if isinstance(bar, dict):
            o = float(bar.get("open", bar.get("o", 0)) or 0)
            h = float(bar.get("high", bar.get("h", 0)) or 0)
            l = float(bar.get("low", bar.get("l", 0)) or 0)
            c = float(bar.get("close", bar.get("c", 0)) or 0)
            v = float(bar.get("volume", bar.get("v", 0)) or 0)
            ts = bar.get("timestamp") or bar.get("ts")
        else:
            o = float(getattr(bar, "open", 0) or 0)
            h = float(getattr(bar, "high", 0) or 0)
            l = float(getattr(bar, "low", 0) or 0)
            c = float(getattr(bar, "close", 0) or 0)
            v = float(getattr(bar, "volume", 0) or 0)
            ts = getattr(bar, "timestamp", None)
        if c <= 0 or h <= 0 or l <= 0:
            return None
        if o <= 0:
            o = c
        parsed_ts: Optional[datetime] = None
        if isinstance(ts, datetime):
            parsed_ts = ts
        elif isinstance(ts, (int, float)) and ts > 0:
            val = float(ts) / 1000.0 if float(ts) > 1e12 else float(ts)
            parsed_ts = datetime.fromtimestamp(val, tz=timezone.utc)
        elif isinstance(ts, str) and ts.strip():
            try:
                parsed_ts = datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
            except ValueError:
                parsed_ts = None
        return (o, h, l, c, max(0.0, v), parsed_ts)
    except (TypeError, ValueError):
        return None


def _parse_bars(raw_bars: Sequence[Any]) -> List[Tuple[float, float, float, float, float, Optional[datetime]]]:
    out: List[Tuple[float, float, float, float, float, Optional[datetime]]] = []
    for b in raw_bars or []:
        parsed = _bar_ohlcv(b)
        if parsed is not None:
            out.append(parsed)
    return out


def _ema_series(values: Sequence[float], period: int) -> List[Optional[float]]:
    n = len(values)
    if n == 0 or period <= 0:
        return []
    result: List[Optional[float]] = [None] * n
    if n < period:
        return result
    sma = sum(values[:period]) / period
    result[period - 1] = sma
    k = 2.0 / (period + 1.0)
    prev = sma
    for i in range(period, n):
        prev = values[i] * k + prev * (1.0 - k)
        result[i] = prev
    return result


def _compute_rsi(closes: Sequence[float], period: int = 14) -> Optional[float]:
    if len(closes) <= period:
        return None
    gains = 0.0
    losses = 0.0
    for i in range(1, period + 1):
        diff = closes[i] - closes[i - 1]
        if diff >= 0:
            gains += diff
        else:
            losses -= diff
    avg_gain = gains / period
    avg_loss = losses / period
    for i in range(period + 1, len(closes)):
        diff = closes[i] - closes[i - 1]
        g = diff if diff > 0 else 0.0
        l = -diff if diff < 0 else 0.0
        avg_gain = (avg_gain * (period - 1) + g) / period
        avg_loss = (avg_loss * (period - 1) + l) / period
    if avg_loss <= 1e-12:
        return 100.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 2)


def _compute_atr(bars: Sequence[Tuple[float, float, float, float, float, Optional[datetime]]], period: int = 14) -> Optional[float]:
    if len(bars) <= period:
        return None
    trs: List[float] = []
    for i in range(1, len(bars)):
        _, h, l, _, _, _ = bars[i]
        prev_c = bars[i - 1][3]
        tr = max(h - l, abs(h - prev_c), abs(l - prev_c))
        trs.append(tr)
    if len(trs) < period:
        return None
    atr = sum(trs[:period]) / period
    for tr in trs[period:]:
        atr = (atr * (period - 1) + tr) / period
    return atr


def _find_swing_levels(
    bars: Sequence[Tuple[float, float, float, float, float, Optional[datetime]]],
    *,
    window: int = 3,
    max_levels: int = 3,
) -> Tuple[List[float], List[float]]:
    """提取局部摆动高点（阻力）与摆动低点（支撑），并按相近价位去重聚类。"""
    n = len(bars)
    if n < window * 2 + 1:
        return [], []
    cur_price = bars[-1][3]
    tol = cur_price * 0.0035 if cur_price > 0 else 0.0

    raw_highs: List[float] = []
    raw_lows: List[float] = []
    for i in range(window, n - window):
        hi = bars[i][1]
        lo = bars[i][2]
        if all(hi >= bars[j][1] for j in range(i - window, i + window + 1) if j != i):
            raw_highs.append(hi)
        if all(lo <= bars[j][2] for j in range(i - window, i + window + 1) if j != i):
            raw_lows.append(lo)

    def _cluster(levels: List[float], reverse_recency: bool = True) -> List[float]:
        ordered = list(reversed(levels)) if reverse_recency else list(levels)
        picked: List[float] = []
        for lv in ordered:
            if any(abs(lv - ex) <= tol for ex in picked):
                continue
            picked.append(round(lv, 6))
            if len(picked) >= max_levels:
                break
        return sorted(picked)

    above = [x for x in raw_highs if x >= cur_price * 0.998]
    below = [x for x in raw_lows if x <= cur_price * 1.002]
    resistances = _cluster(above if above else raw_highs)
    supports = _cluster(below if below else raw_lows)
    return resistances, supports


def _classify_candle_shape(bar: Tuple[float, float, float, float, float, Optional[datetime]]) -> str:
    o, h, l, c, _, _ = bar
    total = h - l
    if total <= 1e-12:
        return "flat"
    body = abs(c - o)
    upper_wick = h - max(o, c)
    lower_wick = min(o, c) - l
    body_ratio = body / total
    if upper_wick >= total * 0.50 and upper_wick >= body * 1.5:
        return "long_upper_wick"
    if lower_wick >= total * 0.50 and lower_wick >= body * 1.5:
        return "long_lower_wick"
    if body_ratio <= 0.12:
        return "doji"
    if body_ratio >= 0.65:
        return "strong_bull_body" if c >= o else "strong_bear_body"
    return "bull_candle" if c >= o else "bear_candle"


def summarize_timeframe_bars(
    raw_bars: Sequence[Any],
    live_price: Optional[float] = None,
) -> Dict[str, Any]:
    """将单周期 K 线压缩为精准的结构化技术指标画像（传入 live_price 时用实时现价计算均线偏离度）。"""
    bars = _parse_bars(raw_bars)
    if not bars:
        return {"bar_count": 0}
    closes = [b[3] for b in bars]
    vols = [b[4] for b in bars]

    last_c = closes[-1]
    ref_price = float(live_price) if (live_price is not None and live_price > 0) else last_c
    recent20 = bars[-20:]
    r20_high = max(b[1] for b in recent20)
    r20_low = min(b[2] for b in recent20)
    r20_first = recent20[0][3]
    chg20 = round((ref_price - r20_first) / r20_first * 100.0, 2) if r20_first > 0 else 0.0

    recent6 = bars[-6:]
    r6_first = recent6[0][0] if recent6[0][0] > 0 else recent6[0][3]
    chg6 = round((ref_price - r6_first) / r6_first * 100.0, 2) if r6_first > 0 else 0.0

    recent60 = bars[-60:]
    r60_high = max(b[1] for b in recent60)
    r60_low = min(b[2] for b in recent60)

    ema20_s = _ema_series(closes, 20)
    ema50_s = _ema_series(closes, 50)
    ema200_s = _ema_series(closes, 200)
    ema20 = round(ema20_s[-1], 6) if ema20_s and ema20_s[-1] is not None else None
    ema50 = round(ema50_s[-1], 6) if ema50_s and ema50_s[-1] is not None else None
    ema200 = round(ema200_s[-1], 6) if ema200_s and ema200_s[-1] is not None else None

    ema_alignment = "insufficient_bars"
    if ema20 is not None and ema50 is not None:
        if ema200 is not None:
            if ref_price > ema20 > ema50 > ema200:
                ema_alignment = "strong_bullish"
            elif ref_price < ema20 < ema50 < ema200:
                ema_alignment = "strong_bearish"
            elif ema20 > ema50:
                ema_alignment = "bullish_bias"
            elif ema20 < ema50:
                ema_alignment = "bearish_bias"
            else:
                ema_alignment = "mixed"
        else:
            if ref_price > ema20 > ema50:
                ema_alignment = "bullish"
            elif ref_price < ema20 < ema50:
                ema_alignment = "bearish"
            else:
                ema_alignment = "mixed"

    price_vs_ema50_pct = (
        round((ref_price - ema50) / ema50 * 100.0, 2)
        if ema50 and ema50 > 0
        else None
    )
    momentum_structure = "insufficient_bars"
    if ema20 is not None and ema50 is not None:
        if ema20 < ema50:
            if ref_price > ema20 and ref_price > ema50 and chg6 >= 1.5:
                momentum_structure = "bullish_reclaim"
            elif ref_price > ema20 * 1.005 and chg6 >= 1.0:
                momentum_structure = "rebound_above_ema20"
            elif ref_price < ema20:
                momentum_structure = "bearish_trend"
            else:
                momentum_structure = "consolidation"
        elif ema20 > ema50:
            if ref_price < ema20 and ref_price < ema50 and chg6 <= -1.5:
                momentum_structure = "bearish_breakdown"
            elif ref_price < ema20 * 0.995 and chg6 <= -1.0:
                momentum_structure = "pullback_below_ema20"
            elif ref_price > ema20:
                momentum_structure = "bullish_trend"
            else:
                momentum_structure = "consolidation"
        else:
            momentum_structure = "consolidation"

    rsi6 = _compute_rsi(closes, 6)
    rsi14 = _compute_rsi(closes, 14)
    atr14_raw = _compute_atr(bars, 14)
    atr14 = round(atr14_raw, 6) if atr14_raw is not None else None
    atr14_pct = round(atr14_raw / ref_price * 100.0, 3) if (atr14_raw is not None and ref_price > 0) else None
    atr_dist_ema20 = (
        round((ref_price - ema20) / atr14_raw, 2)
        if (ema20 is not None and atr14_raw is not None and atr14_raw > 1e-12)
        else None
    )

    vol_ma20 = (sum(vols[-20:]) / len(vols[-20:])) if vols else 0.0
    vol_ratio = round(vols[-1] / vol_ma20, 2) if vol_ma20 > 1e-12 else None

    recent_3_candles: List[str] = []
    for b in bars[-3:]:
        shape = _classify_candle_shape(b)
        b_chg = round((b[3] - b[0]) / b[0] * 100.0, 2) if b[0] > 0 else 0.0
        b_vr = round(b[4] / vol_ma20, 2) if (vol_ma20 > 1e-12 and b[4] > 0) else 1.0
        recent_3_candles.append(f"{shape}(chg={b_chg:+.2f}%,vol={b_vr:.2f}x)")

    resistances, supports = _find_swing_levels(bars[-120:], window=3, max_levels=3)

    return {
        "bar_count": len(bars),
        "last_close": round(last_c, 6),
        "change_6_bars_pct": chg6,
        "change_20_bars_pct": chg20,
        "recent_high_20": round(r20_high, 6),
        "recent_low_20": round(r20_low, 6),
        "range_high_60": round(r60_high, 6),
        "range_low_60": round(r60_low, 6),
        "ema20": ema20,
        "ema50": ema50,
        "ema200": ema200,
        "ema_alignment": ema_alignment,
        "momentum_structure": momentum_structure,
        "price_vs_ema20_pct": round((ref_price - ema20) / ema20 * 100.0, 2) if ema20 and ema20 > 0 else None,
        "price_vs_ema50_pct": price_vs_ema50_pct,
        "price_vs_ema200_pct": round((ref_price - ema200) / ema200 * 100.0, 2) if ema200 and ema200 > 0 else None,
        "atr_distance_from_ema20": atr_dist_ema20,
        "rsi6": rsi6,
        "rsi14": rsi14,
        "atr14": atr14,
        "atr14_pct": atr14_pct,
        "volume_ratio_vs_ma20": vol_ratio,
        "swing_resistances": resistances,
        "swing_supports": supports,
        "last_candle_shape": _classify_candle_shape(bars[-1]),
        "recent_3_candles": recent_3_candles,
    }


def _collect_symbol_tf_bars(snapshot: Any, symbol: str) -> Dict[str, List[Any]]:
    """收集某标的所有可用周期 K 线（优先 multi_tf_klines，兼容单周期 klines）。"""
    mtf_map = getattr(snapshot, "multi_tf_klines", None) or {}
    klines_map = getattr(snapshot, "klines", None) or {}
    sym_mtf = mtf_map.get(symbol)
    result: Dict[str, List[Any]] = {}
    if isinstance(sym_mtf, dict):
        for tf, bars in sym_mtf.items():
            if bars:
                result[str(tf).strip().lower()] = list(bars)
    if not result:
        fallback_bars = list(klines_map.get(symbol) or [])
        if fallback_bars:
            result["primary"] = fallback_bars
    return result


def build_multi_tf_market_overview(snapshot: Any, symbols: Sequence[str]) -> Dict[str, Any]:
    """构建纯数值多周期结构化盘面摘要（含全周期均线/ATR/RSI/局部摆动支撑阻力与最近 5 根精确 OHLCV）。"""
    prices = getattr(snapshot, "prices", None) or {}
    klines_map = getattr(snapshot, "klines", None) or {}
    summary: Dict[str, Any] = {}

    for sym in symbols:
        px = prices.get(sym)
        live_px: Optional[float] = None
        if px is not None:
            try:
                val = float(px)
                if val > 0:
                    live_px = val
            except (TypeError, ValueError):
                live_px = None
        primary_bars = list(klines_map.get(sym) or [])
        tf_bars_map = _collect_symbol_tf_bars(snapshot, sym)

        sorted_tfs = sorted(tf_bars_map.keys(), key=_tf_sort_key, reverse=True)
        timeframes_summary: Dict[str, Any] = {}
        for tf in sorted_tfs:
            timeframes_summary[tf] = summarize_timeframe_bars(tf_bars_map[tf], live_price=live_px)

        if not primary_bars and sorted_tfs:
            primary_bars = tf_bars_map[sorted_tfs[-1]]

        item: Dict[str, Any] = {
            "price": float(px) if px is not None else None,
            "bar_count": len(primary_bars),
        }

        parsed_primary = _parse_bars(primary_bars)
        if parsed_primary:
            recent = parsed_primary[-20:]
            first_c, last_c = recent[0][3], recent[-1][3]
            item["recent_high_20"] = round(max(b[1] for b in recent), 6)
            item["recent_low_20"] = round(min(b[2] for b in recent), 6)
            item["change_20_bars_pct"] = round((last_c - first_c) / first_c * 100.0, 2) if first_c > 0 else 0.0
            if item["price"] is None:
                item["price"] = round(last_c, 6)
            item["recent_5_bars"] = [
                {
                    "o": round(b[0], 6),
                    "h": round(b[1], 6),
                    "l": round(b[2], 6),
                    "c": round(b[3], 6),
                    "v": round(b[4], 4),
                }
                for b in parsed_primary[-5:]
            ]

        if timeframes_summary:
            item["timeframes"] = timeframes_summary

        deriv_map = getattr(snapshot, "derivatives_context", None)
        if isinstance(deriv_map, dict):
            deriv = deriv_map.get(sym)
            if isinstance(deriv, dict) and deriv:
                item["derivatives"] = deriv

        summary[sym] = item
    return summary
