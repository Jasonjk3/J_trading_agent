#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
持仓分析确定性量化引擎

职责：
1. 将 OKX 实盘仓位 + 策略止盈止损挂单 + 公共行情/资金费率/多周期 K 线聚合成结构化风控指标；
2. 计算 5 维组合健康评分（0-100）、HHI 集中度、14D 收益率相关性矩阵与相对 BTC Beta；
3. 提供极端行情压力测试 & 止损/强平级联推演；
4. 计算单仓 MFE/MAE、多周期顺逆势共振、动态 R:R 与多档 TP/SL 推荐方案；
5. 计算历史持仓行为归因（处置效应、杠杆分层绩效、多空对比与异常强平审计）。
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.v1.services.deep_research_data import (
    compute_ema_series,
    round_price,
)


def compute_atr_pct(bars: Sequence[Dict[str, Any]], period: int = 14) -> float:
    """计算近 period 根 K 线的平均真实波幅百分比 ATR%。"""
    if len(bars) < 2:
        return 3.5
    trs: List[float] = []
    for i in range(1, len(bars)):
        hi = _sf(bars[i].get("high"))
        lo = _sf(bars[i].get("low"))
        prev_c = _sf(bars[i - 1].get("close"))
        if hi <= 0 or lo <= 0 or prev_c <= 0:
            continue
        trs.append(max(hi - lo, abs(hi - prev_c), abs(lo - prev_c)))
    if not trs:
        return 3.5
    last_close = _sf(bars[-1].get("close"))
    if last_close <= 0:
        return 3.5
    window = trs[-period:] if len(trs) >= period else trs
    atr = sum(window) / len(window)
    return round(atr / last_close * 100.0, 2)


def _sf(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        num = float(val)
        return num if math.isfinite(num) else default
    except (TypeError, ValueError):
        return default


def _opt_sf(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        num = float(val)
        return num if math.isfinite(num) and num > 0 else None
    except (TypeError, ValueError):
        return None


def _base_asset(symbol: str) -> str:
    return (symbol or "").upper().split("-")[0]


def _parse_iso(val: Optional[str]) -> Optional[datetime]:
    if not val:
        return None
    try:
        return datetime.fromisoformat(val.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _compute_log_returns(bars: Sequence[Dict[str, Any]]) -> List[float]:
    closes = [_sf(b.get("close")) for b in bars if _sf(b.get("close")) > 0]
    if len(closes) < 3:
        return []
    out: List[float] = []
    for i in range(1, len(closes)):
        out.append(math.log(closes[i] / closes[i - 1]))
    return out


def compute_pearson_corr(xs: Sequence[float], ys: Sequence[float]) -> float:
    """计算两个收益率序列的皮尔逊相关系数，样本不足时返回保守估计。"""
    n = min(len(xs), len(ys))
    if n < 5:
        return 0.72
    x = xs[-n:]
    y = ys[-n:]
    mx = sum(x) / n
    my = sum(y) / n
    num = sum((a - mx) * (b - my) for a, b in zip(x, y))
    dx = math.sqrt(sum((a - mx) ** 2 for a in x))
    dy = math.sqrt(sum((b - my) ** 2 for b in y))
    if dx <= 1e-12 or dy <= 1e-12:
        return 0.0
    corr = max(-1.0, min(1.0, num / (dx * dy)))
    return round(corr, 2)


def compute_beta_to_btc(sym_returns: Sequence[float], btc_returns: Sequence[float], symbol: str) -> float:
    """计算标的相对 BTC 的历史 Beta。"""
    if _base_asset(symbol) == "BTC":
        return 1.0
    n = min(len(sym_returns), len(btc_returns))
    if n < 8:
        return 1.25
    x = btc_returns[-n:]
    y = sym_returns[-n:]
    mx = sum(x) / n
    my = sum(y) / n
    var_x = sum((a - mx) ** 2 for a in x)
    if var_x <= 1e-12:
        return 1.0
    cov = sum((a - mx) * (b - my) for a, b in zip(x, y))
    beta = cov / var_x
    return round(max(0.3, min(3.0, beta)), 2)


def quick_alignment_from_bars(bars: Sequence[Dict[str, Any]], side: str) -> Tuple[int, str]:
    """基于 4H/1D K 线均线结构与动量快速计算当前持仓顺势度（0-100）。"""
    closes = [_sf(b.get("close")) for b in bars if _sf(b.get("close")) > 0]
    if len(closes) < 10:
        return 55, "neutral"
    ema20 = compute_ema_series(closes, 20)[-1]
    ema50 = compute_ema_series(closes, 50)[-1]
    last = closes[-1]
    slope = (closes[-1] - closes[-min(6, len(closes))]) / max(closes[-min(6, len(closes))], 1e-9)

    bull_score = 50.0
    if last > ema20:
        bull_score += 14
    else:
        bull_score -= 14
    if ema20 > ema50:
        bull_score += 14
    else:
        bull_score -= 14
    bull_score += max(-18.0, min(18.0, slope * 420.0))

    raw_score = bull_score if side == "long" else (100.0 - bull_score)
    score = max(5, min(95, int(round(raw_score))))
    status = "aligned" if score >= 62 else ("counter" if score <= 42 else "neutral")
    return score, status


def match_protection_orders_for_position(
    raw_pos: Dict[str, Any],
    algo_orders: Sequence[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """匹配属于当前持仓的止盈/止损策略挂单。"""
    symbol = str(raw_pos.get("symbol") or "")
    side = str(raw_pos.get("side") or "long")
    qty = max(_sf(raw_pos.get("quantity")), 1e-9)
    expected_close_side = "sell" if side == "long" else "buy"

    matched: List[Dict[str, Any]] = []
    for ord_item in algo_orders:
        if ord_item.get("instId") != symbol:
            continue
        ord_pos_side = str(ord_item.get("posSide") or "net")
        ord_side = str(ord_item.get("side") or "")
        if ord_pos_side in ("long", "short") and ord_pos_side != side:
            continue
        if ord_pos_side == "net" and ord_side and ord_side != expected_close_side:
            continue

        sz = _sf(ord_item.get("sz"))
        cov = min(100.0, round((sz / qty) * 100.0, 1)) if sz > 0 else 100.0
        ord_type_raw = str(ord_item.get("ordType") or "conditional")
        ord_type = ord_type_raw if ord_type_raw in ("conditional", "oco", "trigger") else "conditional"
        matched.append(
            {
                "algoId": str(ord_item.get("algoId") or ""),
                "ordType": ord_type,
                "tpTriggerPx": _opt_sf(ord_item.get("tpTriggerPx")),
                "slTriggerPx": _opt_sf(ord_item.get("slTriggerPx")),
                "sz": round(sz, 6),
                "coveragePct": cov,
                "createdAt": str(ord_item.get("createdAt") or datetime.now().isoformat()),
            }
        )
    return matched


def build_analyzed_position(
    raw_pos: Dict[str, Any],
    account_equity_usd: float,
    algo_orders: Sequence[Dict[str, Any]],
    funding_rate_pct: float,
    daily_atr_pct: float,
    alignment_score: int,
    alignment_status: str,
    beta_to_btc: float,
) -> Dict[str, Any]:
    """将单条原始交易所持仓组装为完整 AnalyzedPositionItem 结构。"""
    side = str(raw_pos.get("side") or "long")
    if side not in ("long", "short"):
        side = "long"
    direction = 1.0 if side == "long" else -1.0

    quantity = _sf(raw_pos.get("quantity"))
    cost_price = _sf(raw_pos.get("costPrice"))
    mark_price = _sf(raw_pos.get("markPrice")) or cost_price
    notional = abs(_sf(raw_pos.get("notional")))
    if notional <= 0 and quantity > 0 and mark_price > 0:
        notional = quantity * mark_price

    lever = max(1.0, _sf(raw_pos.get("lever"), 1.0))
    margin_used = _sf(raw_pos.get("imr")) or _sf(raw_pos.get("margin"))
    if margin_used <= 0 and notional > 0:
        margin_used = notional / lever

    unrealized_pnl = _sf(raw_pos.get("unrealizedPnl"))
    unrealized_pnl_rate = _sf(raw_pos.get("unrealizedPnlRate"))
    if unrealized_pnl_rate == 0 and margin_used > 0 and unrealized_pnl != 0:
        unrealized_pnl_rate = round((unrealized_pnl / margin_used) * 100.0, 2)

    cum_funding = _sf(raw_pos.get("fundingFee"))
    cum_trade_fee = _sf(raw_pos.get("fee"))
    # 估算平仓 Taker 手续费 0.05% + 已累计费用折算入真实盈亏平衡价
    est_close_fee = -(notional * 0.0005)
    total_cost_drag = cum_funding + cum_trade_fee + est_close_fee  # 通常为负数
    if quantity > 0 and cost_price > 0:
        true_be = cost_price - direction * (total_cost_drag / quantity)
    else:
        true_be = cost_price
    true_be = round_price(max(0.0, true_be), mark_price or cost_price or 1.0)

    liq_px = _opt_sf(raw_pos.get("liqPx"))
    liq_dist_pct: Optional[float] = None
    liq_buffer_atr: Optional[float] = None
    if liq_px is not None and mark_price > 0:
        liq_dist_pct = round(abs(mark_price - liq_px) / mark_price * 100.0, 2)
        if daily_atr_pct > 0:
            liq_buffer_atr = round(liq_dist_pct / daily_atr_pct, 2)

    # 资金费率正值时：多头支付（负），空头收取（正）
    est_funding_8h = round(-direction * notional * (funding_rate_pct / 100.0), 2)
    est_funding_daily = round(est_funding_8h * 3.0, 2)

    opened_at = raw_pos.get("openedAt") or raw_pos.get("updatedAt") or datetime.now().isoformat()
    opened_dt = _parse_iso(opened_at)
    hold_hours = round(max(0.1, (datetime.now() - opened_dt).total_seconds() / 3600.0), 1) if opened_dt else 1.0

    prot_orders = match_protection_orders_for_position(raw_pos, algo_orders)
    sl_px = next((o["slTriggerPx"] for o in prot_orders if o.get("slTriggerPx") is not None), None)
    tp_px = next((o["tpTriggerPx"] for o in prot_orders if o.get("tpTriggerPx") is not None), None)
    has_sl = sl_px is not None
    has_tp = tp_px is not None

    risk_at_stop_usd: Optional[float] = None
    risk_at_stop_pct: Optional[float] = None
    if sl_px is not None and quantity > 0:
        pnl_at_sl = (sl_px - cost_price) * quantity * direction
        risk_at_stop_usd = round(max(0.0, -pnl_at_sl), 2)
        risk_at_stop_pct = round((risk_at_stop_usd / max(account_equity_usd, 1.0)) * 100.0, 2)

    # 生成风控标签与风险等级
    risk_tags: List[str] = []
    severity = 0
    if not has_sl:
        risk_tags.append("未设止损")
        severity += 2
    elif risk_at_stop_usd is not None and risk_at_stop_usd <= 0:
        risk_tags.append("保本止损生效")

    if liq_buffer_atr is not None:
        if liq_buffer_atr < 1.8:
            risk_tags.append("距强平 < 2 ATR")
            severity += 2
        elif liq_buffer_atr < 2.8:
            risk_tags.append("强平缓冲偏紧")
            severity += 1

    if lever >= 12:
        risk_tags.append(f"{int(round(lever))}x 高杠杆")
        severity += 1

    if alignment_status == "counter":
        risk_tags.append("逆势持仓")
        severity += 1
    elif alignment_status == "aligned" and alignment_score >= 75:
        risk_tags.append("多周期顺势")

    if est_funding_daily > 0.5:
        risk_tags.append("正资金费收益")
    elif notional > 0 and abs(est_funding_daily) > notional * 0.0006:
        risk_tags.append("资金费偏高")

    risk_level = (
        "critical" if severity >= 4 else ("high" if severity >= 2 else ("medium" if severity >= 1 else "low"))
    )

    inst_type_raw = str(raw_pos.get("instType") or "SWAP").upper()
    inst_type = inst_type_raw if inst_type_raw in ("SWAP", "FUTURES", "MARGIN") else "SWAP"
    mgn_mode_raw = str(raw_pos.get("mgnMode") or "cross").lower()
    mgn_mode = "isolated" if mgn_mode_raw == "isolated" else "cross"
    adl_level = max(1, min(5, int(round(_sf(raw_pos.get("adl"), 1)))))

    return {
        "id": str(raw_pos.get("id") or f"{raw_pos.get('accountId', '')}_{raw_pos.get('symbol', '')}_{side}"),
        "accountId": str(raw_pos.get("accountId") or ""),
        "accountRemark": str(raw_pos.get("accountRemark") or "OKX 账户"),
        "exchange": str(raw_pos.get("exchange") or "okx"),
        "symbol": str(raw_pos.get("symbol") or ""),
        "instType": inst_type,
        "side": side,
        "quantity": round(quantity, 8),
        "costPrice": round_price(cost_price, mark_price or 1.0) if cost_price > 0 else 0.0,
        "trueBreakevenPrice": true_be,
        "markPrice": round_price(mark_price, mark_price or 1.0) if mark_price > 0 else 0.0,
        "liqPrice": round_price(liq_px, mark_price or 1.0) if liq_px is not None else None,
        "liqDistancePct": liq_dist_pct,
        "liqBufferAtr": liq_buffer_atr,
        "dailyAtrPct": round(daily_atr_pct, 2),
        "notional": round(notional, 2),
        "marginUsed": round(margin_used, 2),
        "lever": round(lever, 2),
        "mgnMode": mgn_mode,
        "unrealizedPnl": round(unrealized_pnl, 2),
        "unrealizedPnlRate": round(unrealized_pnl_rate, 2),
        "cumFundingFee": round(cum_funding, 2),
        "cumTradeFee": round(cum_trade_fee, 2),
        "fundingRatePct": round(funding_rate_pct, 4),
        "estFunding8h": est_funding_8h,
        "estFundingDaily": est_funding_daily,
        "adlLevel": adl_level,
        "openedAt": opened_at,
        "holdHours": hold_hours,
        "hasStopLoss": has_sl,
        "hasTakeProfit": has_tp,
        "protectionOrders": prot_orders,
        "riskAtStopUsd": risk_at_stop_usd,
        "riskAtStopPct": risk_at_stop_pct,
        "alignmentScore": alignment_score,
        "alignmentStatus": alignment_status,
        "riskLevel": risk_level,
        "riskTags": risk_tags[:4],
        "betaToBtc": beta_to_btc,
    }


def build_correlation_matrix(
    positions: Sequence[Dict[str, Any]],
    returns_by_symbol: Dict[str, List[float]],
) -> Dict[str, Any]:
    """构建持仓相关性矩阵并检测同向高相关共振风险。"""
    unique_syms: List[str] = []
    for p in positions:
        sym = p["symbol"]
        if sym and sym not in unique_syms:
            unique_syms.append(sym)
    if "BTC-USDT-SWAP" not in unique_syms and "BTC-USDT-SWAP" in returns_by_symbol:
        unique_syms.insert(0, "BTC-USDT-SWAP")
    if not unique_syms:
        return {"symbols": [], "matrix": [], "avgPairwiseCorr": 0.0, "highRiskPairs": []}

    matrix: List[List[float]] = []
    for a in unique_syms:
        row: List[float] = []
        for b in unique_syms:
            if a == b:
                row.append(1.0)
            else:
                row.append(compute_pearson_corr(returns_by_symbol.get(a, []), returns_by_symbol.get(b, [])))
        matrix.append(row)

    total_notional = sum(p["notional"] for p in positions) or 1.0
    pair_sum = 0.0
    pair_cnt = 0
    high_risk_pairs: List[Dict[str, Any]] = []

    for i in range(len(positions)):
        for j in range(i + 1, len(positions)):
            p1, p2 = positions[i], positions[j]
            if p1["symbol"] == p2["symbol"]:
                continue
            corr = compute_pearson_corr(
                returns_by_symbol.get(p1["symbol"], []),
                returns_by_symbol.get(p2["symbol"], []),
            )
            pair_sum += corr
            pair_cnt += 1
            share_pct = round((p1["notional"] + p2["notional"]) / total_notional * 100.0, 1)
            same_dir = p1["side"] == p2["side"]
            if same_dir and corr >= 0.8 and share_pct >= 30.0:
                dir_cn = "多头" if p1["side"] == "long" else "空头"
                high_risk_pairs.append(
                    {
                        "symbolA": p1["symbol"],
                        "symbolB": p2["symbol"],
                        "correlation": corr,
                        "combinedSharePct": share_pct,
                        "sameDirection": True,
                        "warning": (
                            f"{_base_asset(p1['symbol'])} 与 {_base_asset(p2['symbol'])} 同为{dir_cn}"
                            f"且相关性达 {corr:.2f}，合计占名义敞口 {share_pct}%，逆向波动时易同步回撤。"
                        ),
                    }
                )

    return {
        "symbols": unique_syms,
        "matrix": matrix,
        "avgPairwiseCorr": round(pair_sum / pair_cnt, 2) if pair_cnt > 0 else 0.0,
        "highRiskPairs": high_risk_pairs[:5],
    }


def build_portfolio_kpis_and_health(
    accounts: Sequence[Dict[str, Any]],
    positions: Sequence[Dict[str, Any]],
    correlation: Dict[str, Any],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """计算组合核心风控 KPI 与 5 维健康度评分。"""
    total_eq = sum(_sf(a.get("totalEqUsd")) for a in accounts)
    avail_usd = sum(_sf(a.get("availableUsd")) for a in accounts)
    eq_denom = total_eq if total_eq > 0 else 1.0

    margin_used = sum(p["marginUsed"] for p in positions)
    long_exp = sum(p["notional"] for p in positions if p["side"] == "long")
    short_exp = sum(p["notional"] for p in positions if p["side"] == "short")
    gross_exp = long_exp + short_exp
    net_exp = long_exp - short_exp
    total_upl = sum(p["unrealizedPnl"] for p in positions)
    unprotected_cnt = sum(1 for p in positions if not p["hasStopLoss"])
    risk_at_stop = sum(
        max(0.0, p["riskAtStopUsd"] if p["riskAtStopUsd"] is not None else p["marginUsed"] * 0.45)
        for p in positions
    )
    liq_dists = [p["liqDistancePct"] for p in positions if p["liqDistancePct"] is not None]
    liq_atrs = [p["liqBufferAtr"] for p in positions if p["liqBufferAtr"] is not None]
    est_f8h = sum(p["estFunding8h"] for p in positions)
    est_fdaily = sum(p["estFundingDaily"] for p in positions)
    btc_equiv = sum((1.0 if p["side"] == "long" else -1.0) * p["notional"] * p["betaToBtc"] for p in positions)

    sym_totals: Dict[str, float] = {}
    for p in positions:
        sym_totals[p["symbol"]] = sym_totals.get(p["symbol"], 0.0) + p["notional"]
    hhi = 0.0
    if gross_exp > 0:
        for val in sym_totals.values():
            s = val / gross_exp
            hhi += s * s

    weighted_align = (
        int(round(sum(p["alignmentScore"] * p["notional"] for p in positions) / gross_exp))
        if gross_exp > 0
        else 75
    )

    kpis = {
        "totalEquityUsd": round(total_eq, 2),
        "availableUsd": round(avail_usd, 2),
        "marginUsedUsd": round(margin_used, 2),
        "marginUsagePct": round((margin_used / eq_denom) * 100.0, 1) if total_eq > 0 else 0.0,
        "grossExposureUsd": round(gross_exp, 2),
        "longExposureUsd": round(long_exp, 2),
        "shortExposureUsd": round(short_exp, 2),
        "netExposureUsd": round(net_exp, 2),
        "netExposurePct": round((net_exp / eq_denom) * 100.0, 1) if total_eq > 0 else 0.0,
        "effectiveLeverage": round(gross_exp / eq_denom, 2) if total_eq > 0 else 0.0,
        "totalUnrealizedPnl": round(total_upl, 2),
        "totalUnrealizedPnlPct": round((total_upl / eq_denom) * 100.0, 2) if total_eq > 0 else 0.0,
        "positionCount": len(positions),
        "unprotectedCount": unprotected_cnt,
        "riskAtStopUsd": round(risk_at_stop, 2),
        "riskAtStopPct": round((risk_at_stop / eq_denom) * 100.0, 2) if total_eq > 0 else 0.0,
        "minLiqDistancePct": min(liq_dists) if liq_dists else None,
        "minLiqBufferAtr": min(liq_atrs) if liq_atrs else None,
        "estFunding8hTotal": round(est_f8h, 2),
        "estFundingDailyTotal": round(est_fdaily, 2),
        "btcEquivalentExposureUsd": round(btc_equiv, 2),
        "hhiConcentration": round(hhi, 3),
        "weightedAlignmentScore": weighted_align,
    }

    if not positions:
        health = {
            "total": 100,
            "grade": "A",
            "label": "空仓安全",
            "summary": "当前选定账号范围内暂无实盘持仓，账户保证金处于 100% 安全冗余状态。",
            "dimensions": [
                {
                    "key": "leverage",
                    "label": "杠杆与保证金安全",
                    "score": 25,
                    "maxScore": 25,
                    "status": "good",
                    "detail": "当前无在途仓位，有效杠杆 0.00x",
                    "suggestion": "开仓前建议先通过「深度研判」确认多周期结构与关键位。",
                },
                {
                    "key": "protection",
                    "label": "止损保护完整度",
                    "score": 25,
                    "maxScore": 25,
                    "status": "good",
                    "detail": "无未保护仓位",
                    "suggestion": "建仓后第一时间配置策略止损单。",
                },
                {
                    "key": "liquidation",
                    "label": "强平 ATR 安全缓冲",
                    "score": 20,
                    "maxScore": 20,
                    "status": "good",
                    "detail": "无强平风险",
                    "suggestion": "保持单笔最大风险不超过总权益 2%~3%。",
                },
                {
                    "key": "correlation",
                    "label": "分散度与相关性风险",
                    "score": 15,
                    "maxScore": 15,
                    "status": "good",
                    "detail": "无同向高相关集中风险",
                    "suggestion": "多仓布局时避免同时重仓高相关山寨币。",
                },
                {
                    "key": "trend",
                    "label": "顺势度与资金费效率",
                    "score": 15,
                    "maxScore": 15,
                    "status": "good",
                    "detail": "无资金费磨损",
                    "suggestion": "关注资金费率极端值寻找盈亏比更优的入场时机。",
                },
            ],
        }
        return kpis, health

    lev_score = max(4, min(25, int(round(25 - max(0.0, kpis["effectiveLeverage"] - 1.5) * 4.2))))
    sl_ratio = (len(positions) - unprotected_cnt) / len(positions)
    sl_score = int(round(sl_ratio * 25))
    min_atr = kpis["minLiqBufferAtr"] if kpis["minLiqBufferAtr"] is not None else 5.0
    liq_score = 20 if min_atr >= 3.5 else (14 if min_atr >= 2.2 else (9 if min_atr >= 1.5 else 4))
    conc_pen = (4 if kpis["hhiConcentration"] > 0.35 and len(positions) > 1 else 0) + (
        4 if correlation.get("highRiskPairs") else 0
    )
    div_score = max(4, 15 - conc_pen)
    trend_score = max(3, min(15, int(round((weighted_align / 100.0) * 15))))

    total = max(0, min(100, lev_score + sl_score + liq_score + div_score + trend_score))
    grade = "A" if total >= 82 else ("B" if total >= 68 else ("C" if total >= 52 else "D"))
    label = {"A": "健康稳健", "B": "整体可控", "C": "风险偏高", "D": "急需减险"}[grade]

    dimensions = [
        {
            "key": "leverage",
            "label": "杠杆与保证金安全",
            "score": lev_score,
            "maxScore": 25,
            "status": "good" if lev_score >= 19 else ("warn" if lev_score >= 13 else "danger"),
            "detail": f"有效总杠杆 {kpis['effectiveLeverage']:.2f}x，保证金占用 {kpis['marginUsagePct']:.1f}%",
            "suggestion": (
                "建议将有效杠杆降至 2.5x 以内，留足剧烈插针缓冲。"
                if kpis["effectiveLeverage"] > 3.0
                else "当前杠杆水平可控，保持保证金冗余。"
            ),
        },
        {
            "key": "protection",
            "label": "止损保护完整度",
            "score": sl_score,
            "maxScore": 25,
            "status": "good" if unprotected_cnt == 0 else ("warn" if unprotected_cnt == 1 else "danger"),
            "detail": (
                "全部持仓均已配置交易所止损单"
                if unprotected_cnt == 0
                else f"{unprotected_cnt} / {len(positions)} 笔持仓处于裸奔无止损状态"
            ),
            "suggestion": (
                "优先为高杠杆逆势裸仓补设交易所策略止损，杜绝极端穿仓风险。"
                if unprotected_cnt > 0
                else "止损覆盖完整，可随盈利推进逐步上移保本损。"
            ),
        },
        {
            "key": "liquidation",
            "label": "强平 ATR 安全缓冲",
            "score": liq_score,
            "maxScore": 20,
            "status": "good" if min_atr >= 3.0 else ("warn" if min_atr >= 1.8 else "danger"),
            "detail": (
                f"全组合最近强平缓冲仅 {min_atr:.2f}× 日内 ATR（距强平 {kpis['minLiqDistancePct']:.1f}%）"
                if kpis["minLiqBufferAtr"] is not None and kpis["minLiqDistancePct"] is not None
                else "当前无强平风险"
            ),
            "suggestion": (
                "存在单日剧烈波动即触及强平的仓位，建议减仓或追加保证金。"
                if min_atr < 2.0
                else "强平安全垫整体充足。"
            ),
        },
        {
            "key": "correlation",
            "label": "分散度与相关性风险",
            "score": div_score,
            "maxScore": 15,
            "status": "good" if not correlation.get("highRiskPairs") else "warn",
            "detail": f"平均两两相关性 {correlation.get('avgPairwiseCorr', 0):.2f}，HHI 集中度 {kpis['hhiConcentration'] * 100:.0f}%",
            "suggestion": (
                "多头持仓高度同向共振，建议削弱高 Beta 山寨仓位或维持空单对冲。"
                if correlation.get("highRiskPairs")
                else "币种分散度良好，相关性可控。"
            ),
        },
        {
            "key": "trend",
            "label": "顺势度与资金费效率",
            "score": trend_score,
            "maxScore": 15,
            "status": "good" if trend_score >= 11 else ("warn" if trend_score >= 8 else "danger"),
            "detail": (
                f"市值加权顺势度 {weighted_align}/100，预计日资金费 "
                f"{'+' if est_fdaily >= 0 else ''}{est_fdaily:.1f} USDT"
            ),
            "suggestion": (
                "持仓每日资金费磨损较明显，若横盘延续建议收缩弱势仓位。"
                if est_fdaily < -25
                else "整体持仓方向与资金费效率基本合理。"
            ),
        },
    ]

    summary = (
        f"当前组合综合评分 {total} 分（{label}）：存在 {unprotected_cnt} 笔未设止损仓位，"
        f"最低强平缓冲 {min_atr:.2f} ATR，建议优先处理高风险裸仓。"
        if unprotected_cnt > 0
        else f"当前组合综合评分 {total} 分（{label}）：全仓均已设置止损保护，净敞口与杠杆处于可控区间。"
    )
    return kpis, {"total": total, "grade": grade, "label": label, "summary": summary, "dimensions": dimensions}


def compute_stress_test(
    positions: Sequence[Dict[str, Any]],
    total_equity_usd: float,
    margin_used_usd: float,
    btc_shock_pct: float,
    respect_stop_loss: bool = True,
    volatility_multiplier: float = 1.0,
) -> Dict[str, Any]:
    """根据各持仓 Beta、方向、止损价与强平价推演大盘冲击级联影响。"""
    impacts: List[Dict[str, Any]] = []
    projected_delta_total = 0.0
    liq_count = 0
    sl_count = 0

    for pos in positions:
        mark = pos["markPrice"]
        if mark <= 0:
            continue
        beta = pos["betaToBtc"]
        move_pct = btc_shock_pct * beta * volatility_multiplier
        target_px = max(mark * 0.05, mark * (1.0 + move_pct / 100.0))

        sl_px = next((o["slTriggerPx"] for o in pos["protectionOrders"] if o.get("slTriggerPx") is not None), None)
        tp_px = next((o["tpTriggerPx"] for o in pos["protectionOrders"] if o.get("tpTriggerPx") is not None), None)
        liq_px = pos.get("liqPrice")
        side = pos["side"]

        hits_stop = (
            respect_stop_loss
            and sl_px is not None
            and ((side == "long" and target_px <= sl_px) or (side == "short" and target_px >= sl_px))
        )
        hits_tp = (
            respect_stop_loss
            and tp_px is not None
            and ((side == "long" and target_px >= tp_px) or (side == "short" and target_px <= tp_px))
        )
        hits_liq = liq_px is not None and (
            (side == "long" and target_px <= liq_px) or (side == "short" and target_px >= liq_px)
        )

        triggered_status = "safe"
        trigger_price: Optional[float] = None
        note = "仍在安全波动区间内"

        if hits_stop and sl_px is not None:
            liq_before_stop = liq_px is not None and (
                (side == "long" and liq_px > sl_px) or (side == "short" and liq_px < sl_px)
            )
            if liq_before_stop:
                triggered_status = "liquidation"
                trigger_price = liq_px
                target_px = liq_px
                liq_count += 1
                note = "强平价先于止损价触发，将直接爆仓！"
            else:
                triggered_status = "stop_loss"
                trigger_price = sl_px
                target_px = sl_px
                sl_count += 1
                note = f"于止损位 {round_price(sl_px, mark)} 截断亏损"
        elif hits_liq and liq_px is not None:
            triggered_status = "liquidation"
            trigger_price = liq_px
            target_px = liq_px
            liq_count += 1
            note = "穿透强平线，触发强制平仓" if pos["hasStopLoss"] else "裸仓未设止损，冲击将直接击穿强平价！"
        elif hits_tp and tp_px is not None:
            triggered_status = "take_profit"
            trigger_price = tp_px
            target_px = tp_px
            note = f"触及预设止盈位 {round_price(tp_px, mark)} 自动落袋"

        signed_dir = 1.0 if side == "long" else -1.0
        if triggered_status == "liquidation":
            delta = -(pos["marginUsed"] + max(0.0, pos["unrealizedPnl"]))
        else:
            delta = (target_px - mark) * pos["quantity"] * signed_dir

        projected_delta_total += delta
        impacts.append(
            {
                "positionId": pos["id"],
                "symbol": pos["symbol"],
                "side": side,
                "lever": pos["lever"],
                "betaToBtc": beta,
                "notional": pos["notional"],
                "projectedMovePct": round(move_pct, 2),
                "projectedPrice": round_price(target_px, mark),
                "projectedPnlDelta": round(delta, 2),
                "projectedTotalPnl": round(pos["unrealizedPnl"] + delta, 2),
                "triggeredStatus": triggered_status,
                "triggerPrice": round_price(trigger_price, mark) if trigger_price is not None else None,
                "note": note,
            }
        )

    impacts.sort(key=lambda item: item["projectedPnlDelta"])
    proj_eq = max(0.0, total_equity_usd + projected_delta_total)
    proj_eq_chg = (projected_delta_total / total_equity_usd * 100.0) if total_equity_usd > 0 else 0.0
    proj_mgn_pct = min(200.0, (margin_used_usd / proj_eq * 100.0)) if proj_eq > 0 else (200.0 if margin_used_usd > 0 else 0.0)

    return {
        "btcShockPct": btc_shock_pct,
        "respectStopLoss": respect_stop_loss,
        "currentEquityUsd": round(total_equity_usd, 2),
        "projectedPnlDelta": round(projected_delta_total, 2),
        "projectedEquityUsd": round(proj_eq, 2),
        "projectedEquityChangePct": round(proj_eq_chg, 2),
        "projectedMarginUsagePct": round(proj_mgn_pct, 1),
        "liquidationCount": liq_count,
        "stopLossCount": sl_count,
        "impacts": impacts,
    }


def compute_mfe_mae(
    pos: Dict[str, Any],
    bars_1h: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """基于开仓时间之后的 1H K 线高低点计算 MFE（最大浮盈）与 MAE（最大浮亏）。"""
    opened_dt = _parse_iso(pos.get("openedAt"))
    filtered = []
    for b in bars_1h:
        bt = _parse_iso(b.get("time"))
        if opened_dt is None or bt is None or bt >= opened_dt - timedelta(hours=1):
            filtered.append(b)
    window = filtered if filtered else list(bars_1h[-12:])

    cost = pos["costPrice"] or pos["markPrice"]
    mark = pos["markPrice"] or cost
    qty = pos["quantity"]
    margin = max(pos["marginUsed"], 1e-6)
    side = pos["side"]
    direction = 1.0 if side == "long" else -1.0

    best_px = mark
    best_time = datetime.now().isoformat()
    worst_px = mark
    worst_time = datetime.now().isoformat()

    for b in window:
        hi = _sf(b.get("high"), mark)
        lo = _sf(b.get("low"), mark)
        if side == "long":
            if hi > best_px:
                best_px = hi
                best_time = str(b.get("time") or best_time)
            if lo < worst_px:
                worst_px = lo
                worst_time = str(b.get("time") or worst_time)
        else:
            if lo < best_px:
                best_px = lo
                best_time = str(b.get("time") or best_time)
            if hi > worst_px:
                worst_px = hi
                worst_time = str(b.get("time") or worst_time)

    mfe_pnl = max(0.0, (best_px - cost) * qty * direction, pos["unrealizedPnl"])
    mae_pnl = min(0.0, (worst_px - cost) * qty * direction, pos["unrealizedPnl"])
    mfe_pct = round(mfe_pnl / margin * 100.0, 2)
    mae_pct = round(mae_pnl / margin * 100.0, 2)

    giveback: Optional[float] = 0.0
    warning: Optional[str] = None
    if mfe_pnl > 1e-6 and pos["unrealizedPnl"] < mfe_pnl:
        giveback = round((mfe_pnl - pos["unrealizedPnl"]) / mfe_pnl * 100.0, 1)
        if giveback >= 45.0:
            warning = (
                f"持仓期间曾浮盈 +${mfe_pnl:,.2f}，现已回吐 {giveback}%，"
                "建议启用移动保本止损或分批落袋保护利润。"
            )

    return {
        "mfePrice": round_price(best_px, mark or 1.0),
        "mfePnlUsd": round(mfe_pnl, 2),
        "mfePnlPct": mfe_pct,
        "mfeAt": best_time,
        "maePrice": round_price(worst_px, mark or 1.0),
        "maePnlUsd": round(mae_pnl, 2),
        "maePnlPct": mae_pct,
        "maeAt": worst_time,
        "profitGivebackPct": giveback,
        "givebackWarning": warning,
    }


def map_timeframes_to_position(
    timeframes: Sequence[Dict[str, Any]],
    side: str,
) -> Tuple[List[Dict[str, Any]], int, str]:
    """将通用 4 周期研判结果映射为当前持仓视角的顺逆势共振矩阵与总顺势度。"""
    weights = {"1d": 0.35, "4h": 0.30, "1h": 0.22, "15m": 0.13}
    bias_bull_score = {
        "strong_bullish": 92.0,
        "bullish": 74.0,
        "neutral": 50.0,
        "bearish": 26.0,
        "strong_bearish": 8.0,
    }

    mapped: List[Dict[str, Any]] = []
    weighted_sum = 0.0
    weight_total = 0.0

    for tf in timeframes:
        bias = str(tf.get("bias") or "neutral")
        code = str(tf.get("timeframe") or "1h")
        is_bull = bias in ("bullish", "strong_bullish")
        is_bear = bias in ("bearish", "strong_bearish")
        if bias == "neutral":
            alignment = "neutral"
            impact = "中性震荡：暂未破坏当前持仓结构"
        elif (is_bull and side == "long") or (is_bear and side == "short"):
            alignment = "aligned"
            impact = "顺势助力：与当前持仓方向一致，趋势提供正动量"
        else:
            alignment = "counter"
            impact = "逆势压制：与当前持仓方向相反，警惕阻力与回撤风险"

        raw_bull = bias_bull_score.get(bias, 50.0)
        pos_score = raw_bull if side == "long" else (100.0 - raw_bull)
        w = weights.get(code, 0.2)
        weighted_sum += pos_score * w
        weight_total += w

        mapped.append(
            {
                "timeframe": code,
                "label": tf.get("label") or code.upper(),
                "marketBias": bias,
                "alignment": alignment,
                "emaAlignment": tf.get("emaAlignment") or "",
                "rsi14": round(_sf(tf.get("rsi14"), 50.0), 1),
                "macdStatus": tf.get("macdStatus") or "",
                "atrPct": round(_sf(tf.get("atrPct"), 1.0), 2),
                "keySignal": tf.get("keySignal") or "",
                "impactOnPosition": impact,
            }
        )

    final_score = int(round(weighted_sum / weight_total)) if weight_total > 0 else 50
    final_status = "aligned" if final_score >= 62 else ("counter" if final_score <= 42 else "neutral")
    return mapped, final_score, final_status


def build_protection_plans(
    pos: Dict[str, Any],
    account_equity_usd: float,
    key_levels: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """基于当前价格、ATR 与量化关键支撑/阻力生成多档 TP/SL 优化方案。"""
    mark = pos["markPrice"] or pos["costPrice"] or 1.0
    cost = pos["costPrice"] or mark
    qty = max(pos["quantity"], 0.0)
    side = pos["side"]
    direction = 1.0 if side == "long" else -1.0
    atr_abs = mark * max(pos["dailyAtrPct"], 1.0) / 100.0
    eq = max(account_equity_usd, 1.0)

    res_list = key_levels.get("strongResistance") or []
    sup_list = key_levels.get("strongSupport") or []

    def _make(
        key: str,
        label: str,
        desc: str,
        sl_px: float,
        tp1_px: float,
        tp2_px: float,
        rec: bool,
    ) -> Dict[str, Any]:
        sl_price = round_price(max(mark * 0.05, sl_px), mark)
        tp1_price = round_price(max(mark * 0.05, tp1_px), mark)
        tp2_price = round_price(max(mark * 0.05, tp2_px), mark)
        pnl_at_sl = (sl_price - cost) * qty * direction
        max_loss = round(max(0.0, -pnl_at_sl), 2)
        exp_profit1 = round(max(0.0, (tp1_price - mark) * qty * direction), 2)
        risk_from_mark = max(abs(mark - sl_price), mark * 0.002)
        reward_from_mark = abs(tp1_price - mark)
        rr = round(reward_from_mark / risk_from_mark, 2)
        return {
            "key": key,
            "label": label,
            "description": desc,
            "stopLossPrice": sl_price,
            "takeProfit1Price": tp1_price,
            "takeProfit2Price": tp2_price,
            "maxLossUsd": max_loss,
            "maxLossPctOfEquity": round((max_loss / eq) * 100.0, 2),
            "expectedProfit1Usd": exp_profit1,
            "riskRewardRatio": rr,
            "recommended": rec,
        }

    struct_sl = (
        (_sf(sup_list[0], mark - atr_abs) * 0.994)
        if side == "long"
        else (_sf(res_list[0], mark + atr_abs) * 1.006)
    )
    if (side == "long" and struct_sl >= mark) or (side == "short" and struct_sl <= mark):
        struct_sl = mark - direction * atr_abs * 1.1

    struct_tp1 = (
        _sf(res_list[0], mark + atr_abs * 1.6)
        if side == "long"
        else _sf(sup_list[0], mark - atr_abs * 1.6)
    )
    if (side == "long" and struct_tp1 <= mark) or (side == "short" and struct_tp1 >= mark):
        struct_tp1 = mark + direction * atr_abs * 1.6

    struct_tp2 = (
        _sf(res_list[1], struct_tp1 * 1.04)
        if side == "long" and len(res_list) > 1
        else (
            _sf(sup_list[1], struct_tp1 * 0.96)
            if side == "short" and len(sup_list) > 1
            else mark + direction * atr_abs * 2.8
        )
    )

    is_high_risk = pos["riskLevel"] in ("critical", "high")
    plans = [
        _make(
            "tight",
            "保守紧止损（0.8×ATR）",
            "快速控制下行回撤，适合高杠杆或逆势仓位防守。",
            mark - direction * atr_abs * 0.8,
            mark + direction * atr_abs * 1.4,
            mark + direction * atr_abs * 2.4,
            is_high_risk,
        ),
        _make(
            "standard",
            "结构位标准风控（推荐）",
            "贴合量化支撑/阻力结构失效位，避免被日内噪音轻易扫损。",
            struct_sl,
            struct_tp1,
            struct_tp2,
            not is_high_risk and pos["unrealizedPnl"] <= 0,
        ),
        _make(
            "swing",
            "波段宽幅止损（1.8×ATR）",
            "为趋势波段留出充分洗盘空间，需配合低杠杆使用。",
            mark - direction * atr_abs * 1.8,
            mark + direction * atr_abs * 2.6,
            mark + direction * atr_abs * 4.0,
            False,
        ),
    ]

    if pos["unrealizedPnl"] > 0:
        be_sl = pos["trueBreakevenPrice"] + direction * mark * 0.0015
        if (side == "long" and be_sl < mark) or (side == "short" and be_sl > mark):
            plans.insert(
                0,
                _make(
                    "breakeven",
                    "移动保本止损（锁定零回撤）",
                    "将止损移至真实保本价上方，确保本笔盈利单不再转亏。",
                    be_sl,
                    struct_tp1,
                    struct_tp2,
                    True,
                ),
            )

    return plans


def compute_history_insights(
    history_rows: Sequence[Dict[str, Any]],
    days: int = 30,
) -> Dict[str, Any]:
    """基于历史平仓持仓记录计算行为归因（处置效应、杠杆分层、多空对比与强平审计）。"""
    cutoff = datetime.now() - timedelta(days=days)
    scatter: List[Dict[str, Any]] = []

    for row in history_rows:
        close_dt = _parse_iso(row.get("closeTime"))
        if close_dt is not None and close_dt < cutoff:
            continue
        open_dt = _parse_iso(row.get("openTime"))
        hold_hours = (
            round(max(0.2, (close_dt - open_dt).total_seconds() / 3600.0), 1)
            if (open_dt and close_dt and close_dt >= open_dt)
            else 4.0
        )
        pnl_usd = round(_sf(row.get("pnl")), 2)
        pnl_rate = round(_sf(row.get("pnlRate")), 2)
        lever = round(max(1.0, _sf(row.get("lever"), 1.0)), 1)
        side = str(row.get("side") or "long")
        if side not in ("long", "short"):
            side = "long"
        close_type = str(row.get("closeType") or "manual")
        if close_type not in ("manual", "liquidation", "partial_liquidation", "adl", "delivery"):
            close_type = "manual"

        scatter.append(
            {
                "id": str(row.get("id") or f"h-{len(scatter)}"),
                "symbol": str(row.get("symbol") or ""),
                "side": side,
                "lever": lever,
                "holdHours": hold_hours,
                "pnlUsd": pnl_usd,
                "pnlRatePct": pnl_rate,
                "closeType": close_type,
                "closedAt": str(row.get("closeTime") or datetime.now().isoformat()),
            }
        )

    total_closed = len(scatter)
    if total_closed == 0:
        return {
            "days": days,
            "totalClosed": 0,
            "winRatePct": 0.0,
            "totalRealizedPnlUsd": 0.0,
            "avgWinHoldHours": 0.0,
            "avgLossHoldHours": 0.0,
            "dispositionRatio": 1.0,
            "dispositionDiagnosis": f"近 {days} 天暂无历史平仓持仓记录。",
            "optimalLeverageBucket": "—",
            "abnormalCloseCount": 0,
            "abnormalCloseLossUsd": 0.0,
            "scatterPoints": [],
            "leverageBuckets": [],
            "sideComparison": [],
            "closeTypeAudit": [],
        }

    wins = [p for p in scatter if p["pnlUsd"] > 0]
    losses = [p for p in scatter if p["pnlUsd"] < 0]
    total_pnl = round(sum(p["pnlUsd"] for p in scatter), 2)
    win_rate = round((len(wins) / total_closed) * 100.0, 1)
    avg_win_h = round(sum(p["holdHours"] for p in wins) / len(wins), 1) if wins else 0.0
    avg_loss_h = round(sum(p["holdHours"] for p in losses) / len(losses), 1) if losses else 0.0
    disp_ratio = round(avg_loss_h / max(avg_win_h, 0.5), 2) if (wins and losses) else 1.0

    if disp_ratio >= 1.8:
        disp_diag = (
            f"亏损单平均持有 {avg_loss_h}h，是盈利单（{avg_win_h}h）的 {disp_ratio:.2f} 倍，"
            "存在明显「赚小钱早跑、亏大钱硬扛」处置效应，建议强制启用硬止损与移动止盈。"
        )
    elif disp_ratio <= 0.85 and wins:
        disp_diag = f"盈利单平均持有 {avg_win_h}h 长于亏损单（{avg_loss_h}h），截断亏损、让利润奔跑的执行纪律良好。"
    else:
        disp_diag = f"盈亏持仓时长比 {disp_ratio:.2f}×（盈利均值 {avg_win_h}h vs 亏损均值 {avg_loss_h}h），整体持仓节奏较为均衡。"

    # 杠杆分层
    bucket_defs = [
        ("1x - 3x", lambda lv: lv <= 3.0),
        ("3x - 5x", lambda lv: 3.0 < lv <= 5.0),
        ("6x - 10x", lambda lv: 5.0 < lv <= 10.0),
        ("11x - 15x", lambda lv: 10.0 < lv <= 15.0),
        ("> 15x", lambda lv: lv > 15.0),
    ]
    leverage_buckets: List[Dict[str, Any]] = []
    for b_name, pred in bucket_defs:
        items = [p for p in scatter if pred(p["lever"])]
        if not items:
            continue
        b_wins = [p for p in items if p["pnlUsd"] > 0]
        gross_win = sum(p["pnlUsd"] for p in b_wins)
        gross_loss = abs(sum(p["pnlUsd"] for p in items if p["pnlUsd"] < 0))
        pf = round(gross_win / gross_loss, 2) if gross_loss > 0 else None
        leverage_buckets.append(
            {
                "bucket": b_name,
                "count": len(items),
                "winRatePct": round(len(b_wins) / len(items) * 100.0, 1),
                "avgPnlRatePct": round(sum(p["pnlRatePct"] for p in items) / len(items), 1),
                "totalPnlUsd": round(sum(p["pnlUsd"] for p in items), 2),
                "profitFactor": pf,
                "liquidationCount": sum(
                    1 for p in items if p["closeType"] in ("liquidation", "partial_liquidation")
                ),
            }
        )

    optimal_bucket = (
        max(leverage_buckets, key=lambda b: (b["totalPnlUsd"], b["winRatePct"]))["bucket"]
        if leverage_buckets
        else "—"
    )

    # 多空对比
    side_comparison: List[Dict[str, Any]] = []
    for side_key, label in (("long", "多头持仓"), ("short", "空头持仓")):
        items = [p for p in scatter if p["side"] == side_key]
        if not items:
            continue
        s_wins = [p for p in items if p["pnlUsd"] > 0]
        gross_win = sum(p["pnlUsd"] for p in s_wins)
        gross_loss = abs(sum(p["pnlUsd"] for p in items if p["pnlUsd"] < 0))
        tot = sum(p["pnlUsd"] for p in items)
        side_comparison.append(
            {
                "side": side_key,
                "label": label,
                "count": len(items),
                "winRatePct": round(len(s_wins) / len(items) * 100.0, 1),
                "totalPnlUsd": round(tot, 2),
                "avgPnlUsd": round(tot / len(items), 2),
                "avgHoldHours": round(sum(p["holdHours"] for p in items) / len(items), 1),
                "profitFactor": round(gross_win / gross_loss, 2) if gross_loss > 0 else None,
            }
        )

    # 平仓类型审计
    close_meta = {
        "manual": ("正常手动/策略平仓", "normal"),
        "liquidation": ("强制平仓（爆仓）", "danger"),
        "partial_liquidation": ("部分强平", "warn"),
        "adl": ("ADL 自动减仓", "warn"),
        "delivery": ("交割平仓", "normal"),
    }
    close_audit: List[Dict[str, Any]] = []
    for ct_key, (ct_label, tone) in close_meta.items():
        items = [p for p in scatter if p["closeType"] == ct_key]
        if not items:
            continue
        close_audit.append(
            {
                "closeType": ct_key,
                "label": ct_label,
                "count": len(items),
                "sharePct": round(len(items) / total_closed * 100.0, 1),
                "totalPnlUsd": round(sum(p["pnlUsd"] for p in items), 2),
                "tone": tone,
            }
        )

    abnormal = [p for p in scatter if p["closeType"] in ("liquidation", "partial_liquidation", "adl")]
    return {
        "days": days,
        "totalClosed": total_closed,
        "winRatePct": win_rate,
        "totalRealizedPnlUsd": total_pnl,
        "avgWinHoldHours": avg_win_h,
        "avgLossHoldHours": avg_loss_h,
        "dispositionRatio": disp_ratio,
        "dispositionDiagnosis": disp_diag,
        "optimalLeverageBucket": optimal_bucket,
        "abnormalCloseCount": len(abnormal),
        "abnormalCloseLossUsd": round(sum(p["pnlUsd"] for p in abnormal), 2),
        "scatterPoints": scatter,
        "leverageBuckets": leverage_buckets,
        "sideComparison": side_comparison,
        "closeTypeAudit": close_audit,
    }
