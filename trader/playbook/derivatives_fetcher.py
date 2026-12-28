"""OKX 免 Key 公共衍生品流动性与情绪数据抓取器（资金费率 / OI / 多空比 / 主动买卖量 / 强平簇）。

设计原则：
1. 纯公共接口（https://www.okx.com/api/v5，无需 API Key，不带模拟盘头，始终反映真实永续市场微观结构）；
2. 进程内短 TTL 缓存（默认 90 秒）+ 并发限流，避免重复请求与拖慢主链路；
3. 严格 fail-open：任意子接口超时或异常仅静默跳过该字段，绝不阻塞行情快照或实盘交易。
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

import httpx

logger = logging.getLogger(__name__)

_OKX_PUBLIC_BASE = "https://www.okx.com/api/v5"
_CACHE_TTL_DEFAULT = 90.0
_DERIVATIVES_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}


def clear_derivatives_cache() -> None:
    """清空进程内衍生品缓存（主要用于单元测试）。"""
    _DERIVATIVES_CACHE.clear()


def _canon_symbol(raw: str) -> str:
    s = str(raw or "").strip().upper()
    if s.endswith("-SWAP"):
        s = s[:-5]
    return s.replace("-", "").replace("/", "").replace("_", "")


def _split_symbol_for_okx(raw_symbol: str) -> Tuple[str, str, str, str]:
    """返回 (canonical_symbol, base_ccy, inst_id_swap, uly)。如 ETHUSDT -> (ETHUSDT, ETH, ETH-USDT-SWAP, ETH-USDT)。"""
    canon = _canon_symbol(raw_symbol)
    quote = "USDT"
    base = canon
    for q in ("USDT", "USDC", "USD"):
        if canon.endswith(q) and len(canon) > len(q):
            base = canon[: -len(q)]
            quote = q
            break
    uly = f"{base}-{quote}"
    inst_id = f"{uly}-SWAP"
    return canon, base, inst_id, uly


def _safe_float(val: Any) -> Optional[float]:
    if val is None or str(val).strip() == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _resolve_proxy() -> Optional[str]:
    for env_key in ("OKX_PROXY", "HTTPS_PROXY", "HTTP_PROXY"):
        val = (os.getenv(env_key) or "").strip()
        if val:
            return val
    return None


def _parse_funding_rate(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    if not rows or not isinstance(rows[0], dict):
        return {}
    row = rows[0]
    fr = _safe_float(row.get("fundingRate"))
    prem = _safe_float(row.get("premium"))
    out: Dict[str, Any] = {}
    if fr is not None:
        fr_pct = fr * 100.0
        out["funding_rate_pct"] = round(fr_pct, 4)
        out["annualized_funding_pct"] = round(fr_pct * 3.0 * 365.0, 2)
    if prem is not None:
        out["premium_pct"] = round(prem * 100.0, 4)
    return out


def _parse_open_interest(
    oi_rows: Sequence[Dict[str, Any]],
    oi_series: Sequence[Sequence[Any]],
) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if oi_rows and isinstance(oi_rows[0], dict):
        oi_usd = _safe_float(oi_rows[0].get("oiUsd"))
        oi_ccy = _safe_float(oi_rows[0].get("oiCcy"))
        if oi_usd is not None and oi_usd > 0:
            out["oi_usd_m"] = round(oi_usd / 1_000_000.0, 2)
        if oi_ccy is not None and oi_ccy > 0:
            out["oi_coin"] = round(oi_ccy, 2)

    # /rubik/stat/contracts/open-interest-volume 返回 [ts, oi_usd, vol_usd]，按时间降序（index 0 最新）
    parsed_pts: List[Tuple[int, float]] = []
    for item in oi_series or []:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        ts_v = _safe_float(item[0])
        oi_v = _safe_float(item[1])
        if ts_v is not None and oi_v is not None and oi_v > 0:
            parsed_pts.append((int(ts_v), oi_v))
    parsed_pts.sort(key=lambda x: x[0], reverse=True)

    if len(parsed_pts) >= 2:
        latest = parsed_pts[0][1]
        for hours, key in ((1, "oi_1h_change_pct"), (4, "oi_4h_change_pct"), (24, "oi_24h_change_pct")):
            if len(parsed_pts) > hours:
                prev = parsed_pts[hours][1]
                if prev > 0:
                    out[key] = round((latest - prev) / prev * 100.0, 2)
    return out


def _parse_long_short_ratios(
    retail_rows: Sequence[Sequence[Any]],
    top_rows: Sequence[Sequence[Any]],
) -> Dict[str, Any]:
    def _extract_series(rows: Sequence[Sequence[Any]]) -> List[Tuple[int, float]]:
        pts: List[Tuple[int, float]] = []
        for item in rows or []:
            if not isinstance(item, (list, tuple)) or len(item) < 2:
                continue
            ts_v = _safe_float(item[0])
            ratio_v = _safe_float(item[1])
            if ts_v is not None and ratio_v is not None and ratio_v > 0:
                pts.append((int(ts_v), ratio_v))
        pts.sort(key=lambda x: x[0], reverse=True)
        return pts

    out: Dict[str, Any] = {}
    retail_pts = _extract_series(retail_rows)
    if retail_pts:
        out["retail_ls_ratio"] = round(retail_pts[0][1], 3)
        if len(retail_pts) > 4:
            out["retail_ls_4h_delta"] = round(retail_pts[0][1] - retail_pts[4][1], 3)

    top_pts = _extract_series(top_rows)
    if top_pts:
        out["top_trader_ls_ratio"] = round(top_pts[0][1], 3)
        if len(top_pts) > 4:
            out["top_trader_ls_4h_delta"] = round(top_pts[0][1] - top_pts[4][1], 3)

    if "retail_ls_ratio" in out and "top_trader_ls_ratio" in out:
        out["smart_vs_retail_divergence"] = round(
            out["top_trader_ls_ratio"] - out["retail_ls_ratio"], 3
        )
    return out


def _parse_taker_volume(taker_rows: Sequence[Sequence[Any]]) -> Dict[str, Any]:
    """解析 OKX /rubik/stat/taker-volume（官方字段顺序：[ts, sellVol, buyVol]）。"""
    pts: List[Tuple[int, float, float]] = []
    for item in taker_rows or []:
        if not isinstance(item, (list, tuple)) or len(item) < 3:
            continue
        ts_v = _safe_float(item[0])
        sell_v = _safe_float(item[1])
        buy_v = _safe_float(item[2])
        if ts_v is not None and sell_v is not None and buy_v is not None and (sell_v + buy_v) > 0:
            pts.append((int(ts_v), sell_v, buy_v))
    pts.sort(key=lambda x: x[0], reverse=True)
    if not pts:
        return {}

    out: Dict[str, Any] = {}
    s1, b1 = pts[0][1], pts[0][2]
    out["taker_1h_buy_ratio_pct"] = round(b1 / (s1 + b1) * 100.0, 1)
    out["taker_1h_net_usd_m"] = round((b1 - s1) / 1_000_000.0, 2)

    win4 = pts[:4]
    s4 = sum(x[1] for x in win4)
    b4 = sum(x[2] for x in win4)
    if (s4 + b4) > 0:
        out["taker_4h_buy_ratio_pct"] = round(b4 / (s4 + b4) * 100.0, 1)
        out["taker_4h_net_usd_m"] = round((b4 - s4) / 1_000_000.0, 2)

    win24 = pts[:24]
    s24 = sum(x[1] for x in win24)
    b24 = sum(x[2] for x in win24)
    if (s24 + b24) > 0:
        out["taker_24h_buy_ratio_pct"] = round(b24 / (s24 + b24) * 100.0, 1)
        out["taker_24h_net_usd_m"] = round((b24 - s24) / 1_000_000.0, 2)
    return out


def _parse_liquidations(liq_rows: Sequence[Dict[str, Any]], now_ms: Optional[int] = None) -> Dict[str, Any]:
    """统计最近 4 小时内的强平单分布（揭示刚刚发生止损/爆仓扫荡的价格簇）。"""
    if not liq_rows or not isinstance(liq_rows[0], dict):
        return {}
    details = liq_rows[0].get("details")
    if not isinstance(details, list) or not details:
        return {}
    ref_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    cutoff_ms = ref_ms - 4 * 3600 * 1000

    long_pxs: List[float] = []
    short_pxs: List[float] = []
    for d in details:
        if not isinstance(d, dict):
            continue
        ts_v = _safe_float(d.get("ts") or d.get("time"))
        if ts_v is not None and ts_v < cutoff_ms:
            continue
        px = _safe_float(d.get("bkPx"))
        pos_side = str(d.get("posSide") or "").strip().lower()
        if px is None or px <= 0:
            continue
        if pos_side == "long":
            long_pxs.append(px)
        elif pos_side == "short":
            short_pxs.append(px)

    if not long_pxs and not short_pxs:
        return {}
    out: Dict[str, Any] = {
        "recent_4h_liq_long_count": len(long_pxs),
        "recent_4h_liq_short_count": len(short_pxs),
    }
    if long_pxs:
        out["recent_4h_liq_long_zone"] = [round(min(long_pxs), 4), round(max(long_pxs), 4)]
    if short_pxs:
        out["recent_4h_liq_short_zone"] = [round(min(short_pxs), 4), round(max(short_pxs), 4)]
    return out


def _derive_liquidity_signals(metrics: Dict[str, Any]) -> List[str]:
    """根据纯数值衍生品指标生成客观拥挤度/资金流标签（零主观臆测）。"""
    tags: List[str] = []
    fr = metrics.get("funding_rate_pct")
    if isinstance(fr, (int, float)):
        if fr >= 0.03:
            tags.append("正费率偏高(多头拥挤)")
        elif fr <= -0.015:
            tags.append("负费率(空头拥挤/谨防逼空)")

    oi4 = metrics.get("oi_4h_change_pct")
    if isinstance(oi4, (int, float)):
        if oi4 >= 3.0:
            tags.append("近4H持仓量激增(新杠杆进场)")
        elif oi4 <= -3.0:
            tags.append("近4H持仓量骤降(杠杆出清)")

    r_ls = metrics.get("retail_ls_ratio")
    if isinstance(r_ls, (int, float)):
        if r_ls >= 2.0:
            tags.append("散户多空比高位(>2.0/多头拥挤)")
        elif r_ls <= 0.85:
            tags.append("散户多空比偏低(<0.85/空头拥挤)")

    div = metrics.get("smart_vs_retail_divergence")
    if isinstance(div, (int, float)):
        if div <= -0.35:
            tags.append("大户较散户明显偏空")
        elif div >= 0.35:
            tags.append("大户较散户明显偏多")

    t4 = metrics.get("taker_4h_buy_ratio_pct")
    if isinstance(t4, (int, float)):
        if t4 >= 54.0:
            tags.append("近4H主动买盘占优")
        elif t4 <= 46.0:
            tags.append("近4H主动卖盘主导")

    liq_s = int(metrics.get("recent_4h_liq_short_count") or 0)
    liq_l = int(metrics.get("recent_4h_liq_long_count") or 0)
    if liq_s >= 5 and liq_s >= liq_l * 2:
        tags.append("近4H空头强平密集(逼空扫损)")
    elif liq_l >= 5 and liq_l >= liq_s * 2:
        tags.append("近4H多头强平密集(多杀多)")

    return tags


def assemble_symbol_derivatives_summary(
    *,
    funding_rows: Sequence[Dict[str, Any]] = (),
    oi_rows: Sequence[Dict[str, Any]] = (),
    oi_series: Sequence[Sequence[Any]] = (),
    retail_ls_rows: Sequence[Sequence[Any]] = (),
    top_ls_rows: Sequence[Sequence[Any]] = (),
    taker_rows: Sequence[Sequence[Any]] = (),
    liq_rows: Sequence[Dict[str, Any]] = (),
    now_ms: Optional[int] = None,
) -> Dict[str, Any]:
    """将各 OKX 公共接口原始返回汇总为紧凑、高信号的结构化衍生品画像。"""
    merged: Dict[str, Any] = {}
    merged.update(_parse_funding_rate(funding_rows))
    merged.update(_parse_open_interest(oi_rows, oi_series))
    merged.update(_parse_long_short_ratios(retail_ls_rows, top_ls_rows))
    merged.update(_parse_taker_volume(taker_rows))
    merged.update(_parse_liquidations(liq_rows, now_ms=now_ms))
    if not merged:
        return {}
    signals = _derive_liquidity_signals(merged)
    if signals:
        merged["signals"] = signals
    return merged


async def _fetch_okx_public_data(
    client: httpx.AsyncClient,
    path: str,
    params: Dict[str, Any],
) -> List[Any]:
    try:
        resp = await client.get(f"{_OKX_PUBLIC_BASE}{path}", params=params)
        if resp.status_code != 200:
            return []
        payload = resp.json()
        if not isinstance(payload, dict) or str(payload.get("code")) != "0":
            return []
        data = payload.get("data")
        return data if isinstance(data, list) else []
    except Exception as exc:
        logger.debug("[DerivativesFetcher] OKX %s(%s) 获取失败(已降级忽略): %s", path, params, exc)
        return []


async def fetch_symbol_derivatives_context(
    symbol: str,
    *,
    client: Optional[httpx.AsyncClient] = None,
    ttl_seconds: float = _CACHE_TTL_DEFAULT,
    timeout_seconds: float = 5.0,
) -> Dict[str, Any]:
    """拉取单标的 OKX 免 Key 衍生品流动性画像（带 TTL 缓存与全链路 fail-open）。"""
    canon, base_ccy, inst_id, uly = _split_symbol_for_okx(symbol)
    if not canon or not base_ccy:
        return {}

    now_ts = time.monotonic()
    cached = _DERIVATIVES_CACHE.get(canon)
    if cached is not None and (now_ts - cached[0]) < ttl_seconds:
        return dict(cached[1])

    async def _run(http_client: httpx.AsyncClient) -> Dict[str, Any]:
        (
            funding_rows,
            oi_rows,
            oi_series,
            retail_ls_rows,
            top_ls_rows,
            taker_rows,
            liq_rows,
        ) = await asyncio.gather(
            _fetch_okx_public_data(http_client, "/public/funding-rate", {"instId": inst_id}),
            _fetch_okx_public_data(http_client, "/public/open-interest", {"instType": "SWAP", "instId": inst_id}),
            _fetch_okx_public_data(http_client, "/rubik/stat/contracts/open-interest-volume", {"ccy": base_ccy, "period": "1H"}),
            _fetch_okx_public_data(http_client, "/rubik/stat/contracts/long-short-account-ratio", {"ccy": base_ccy, "period": "1H"}),
            _fetch_okx_public_data(http_client, "/rubik/stat/contracts/long-short-account-ratio-contract-top-trader", {"instId": inst_id, "period": "1H"}),
            _fetch_okx_public_data(http_client, "/rubik/stat/taker-volume", {"ccy": base_ccy, "instType": "CONTRACTS", "period": "1H"}),
            _fetch_okx_public_data(http_client, "/public/liquidation-orders", {"instType": "SWAP", "uly": uly, "state": "filled", "limit": "30"}),
        )
        return assemble_symbol_derivatives_summary(
            funding_rows=funding_rows,
            oi_rows=oi_rows,
            oi_series=oi_series,
            retail_ls_rows=retail_ls_rows,
            top_ls_rows=top_ls_rows,
            taker_rows=taker_rows,
            liq_rows=liq_rows,
        )

    try:
        if client is not None:
            result = await _run(client)
        else:
            proxy = _resolve_proxy()
            timeout = httpx.Timeout(connect=3.0, read=timeout_seconds, write=3.0, pool=3.0)
            kwargs: Dict[str, Any] = {"timeout": timeout}
            if proxy:
                kwargs["proxy"] = proxy
            async with httpx.AsyncClient(**kwargs) as own_client:
                result = await _run(own_client)
    except Exception as exc:
        logger.debug("[DerivativesFetcher] 获取 %s 衍生品上下文异常(已降级忽略): %s", canon, exc)
        return {}

    if result:
        _DERIVATIVES_CACHE[canon] = (now_ts, dict(result))
    return result


async def fetch_okx_derivatives_context(
    symbols: Sequence[str],
    *,
    ttl_seconds: float = _CACHE_TTL_DEFAULT,
    timeout_seconds: float = 5.0,
) -> Dict[str, Dict[str, Any]]:
    """并发拉取多标的 OKX 免 Key 衍生品流动性画像（单连接池复用、严格 fail-open）。"""
    if str(os.getenv("OKX_DISABLE_DERIVATIVES_FETCH", "")).strip().lower() in {"1", "true", "yes"}:
        return {}

    uniq_syms: List[str] = []
    for s in symbols or []:
        c = _canon_symbol(s)
        if c and c not in uniq_syms:
            uniq_syms.append(c)
    if not uniq_syms:
        return {}

    now_ts = time.monotonic()
    out: Dict[str, Dict[str, Any]] = {}
    to_fetch: List[str] = []
    for sym in uniq_syms:
        cached = _DERIVATIVES_CACHE.get(sym)
        if cached is not None and (now_ts - cached[0]) < ttl_seconds:
            out[sym] = dict(cached[1])
        else:
            to_fetch.append(sym)

    if not to_fetch:
        return out

    proxy = _resolve_proxy()
    timeout = httpx.Timeout(connect=3.0, read=timeout_seconds, write=3.0, pool=3.0)
    kwargs: Dict[str, Any] = {"timeout": timeout}
    if proxy:
        kwargs["proxy"] = proxy

    try:
        async with httpx.AsyncClient(**kwargs) as client:
            results = await asyncio.gather(
                *(
                    fetch_symbol_derivatives_context(
                        sym,
                        client=client,
                        ttl_seconds=ttl_seconds,
                        timeout_seconds=timeout_seconds,
                    )
                    for sym in to_fetch
                ),
                return_exceptions=True,
            )
            for sym, res in zip(to_fetch, results):
                if isinstance(res, dict) and res:
                    out[sym] = res
    except Exception as exc:
        logger.debug("[DerivativesFetcher] 批量获取衍生品上下文异常(已降级忽略): %s", exc)

    return out
