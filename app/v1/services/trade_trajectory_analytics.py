#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
交易轨迹 Phase 2 聚合与分析引擎：
- 开平仓交易回合（Episodes）自动聚合与统计
- 周期复盘（日/周/月）窗口计算与维度聚合
- K 线回放周期自适应选择
"""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Tuple

from models.inner_models.trade_trajectory_model import ReviewPeriodType, TradeAction


QTY_EPSILON = Decimal("0.00000001")

SUPPORTED_REPLAY_INTERVALS = ("5m", "15m", "1h", "4h", "1d")

PERIODIC_MARKDOWN_TEMPLATES: Dict[str, str] = {
    ReviewPeriodType.DAILY.value: """### 今日市场节奏与执行回顾
- 今日大盘/主力标的节奏：
- 计划内执行情况：

### 关键交易得失
- 今日最佳操作：
- 今日需要警醒的失误：

### 明日盘前提醒
- 重点关注价位与风控底线：
""",
    ReviewPeriodType.WEEKLY.value: """### 本周整体表现复盘
- 本周盈利主要来源（策略 / 标的 / 时段）：
- 本周主要回撤来源：

### 纪律与情绪审计
- 高频重复犯的错误：
- 情绪波动触发点：

### 下周行动清单
1. 坚持保留的优势动作：
2. 必须禁止的低胜率动作：
""",
    ReviewPeriodType.MONTHLY.value: """### 本月资金曲线与策略评估
- 本月净盈亏与盈亏比是否符合预期：
- 人工操作 vs AI Agent 协同表现评估：

### 核心交易认知迭代
- 本月最重要的 3 条经验沉淀：

### 下月风控与仓位规划
- 单笔风险上限与核心关注标的：
""",
}


def _dec(val: Any, default: str = "0") -> Decimal:
    if val is None or val == "":
        return Decimal(default)
    try:
        return Decimal(str(val))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def _fmt(val: Any) -> str:
    d = _dec(val)
    text = format(d.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _trade_direction_and_role(action: str, side: str) -> Tuple[str, str]:
    """返回 (direction: long|short, role: entry|exit)。"""
    act = (action or "").strip().lower()
    if act == TradeAction.OPEN_LONG.value:
        return "long", "entry"
    if act == TradeAction.CLOSE_LONG.value:
        return "long", "exit"
    if act == TradeAction.OPEN_SHORT.value:
        return "short", "entry"
    if act == TradeAction.CLOSE_SHORT.value:
        return "short", "exit"
    if act == TradeAction.BUY.value:
        return "long", "entry"
    if act == TradeAction.SELL.value:
        return "long", "exit"
    return ("long", "entry") if (side or "").lower() == "buy" else ("long", "exit")


def _parse_iso(iso: Optional[str]) -> Optional[datetime]:
    if not iso:
        return None
    try:
        return datetime.fromisoformat(str(iso))
    except ValueError:
        return None


def _finalize_episode(ep: Dict[str, Any], closed: bool) -> Dict[str, Any]:
    trades: List[Dict[str, Any]] = ep["trades"]
    first = trades[0]
    last = trades[-1]

    entry_qty: Decimal = ep["entry_qty"]
    entry_notional: Decimal = ep["entry_notional"]
    exit_qty: Decimal = ep["exit_qty"]
    exit_notional: Decimal = ep["exit_notional"]
    realized_pnl: Decimal = ep["realized_pnl"]
    fee_total: Decimal = ep["fee_total"]

    entry_avg = (entry_notional / entry_qty) if entry_qty > 0 else None
    exit_avg = (exit_notional / exit_qty) if exit_qty > 0 else None

    return_rate: Optional[float] = None
    if closed and entry_notional > 0:
        return_rate = round(float((realized_pnl / entry_notional) * Decimal("100")), 2)

    opened_at = first.get("executedAt")
    closed_at = last.get("executedAt") if closed else None
    open_dt = _parse_iso(opened_at)
    close_dt = _parse_iso(closed_at)
    hold_seconds: Optional[int] = None
    if open_dt and close_dt:
        hold_seconds = max(0, int((close_dt - open_dt).total_seconds()))

    source_set = {t.get("source") or "manual" for t in trades}
    if len(source_set) == 1:
        source_summary = next(iter(source_set))
    else:
        source_summary = "mixed"

    agent_names = sorted(
        {
            t["agentContext"]["agentName"]
            for t in trades
            if t.get("agentContext") and t["agentContext"].get("agentName")
        }
    )

    reviewed_count = sum(1 for t in trades if t.get("reviewed"))
    positive_tags = sorted(
        {
            tag
            for t in trades
            for tag in ((t.get("review") or {}).get("positiveTags") or [])
        }
    )
    negative_tags = sorted(
        {
            tag
            for t in trades
            for tag in ((t.get("review") or {}).get("negativeTags") or [])
        }
    )

    return {
        "episodeId": f"ep_{first['id']}",
        "exchangeAccountId": first["exchangeAccountId"],
        "accountRemark": first["accountRemark"],
        "exchange": first["exchange"],
        "symbol": first["symbol"],
        "instType": first.get("instType"),
        "direction": ep["direction"],
        "status": "closed" if closed else "open",
        "entryAvgPrice": _fmt(entry_avg) if entry_avg is not None else None,
        "exitAvgPrice": _fmt(exit_avg) if exit_avg is not None else None,
        "totalEntryQty": _fmt(entry_qty),
        "totalExitQty": _fmt(exit_qty),
        "remainingQty": _fmt(max(Decimal("0"), ep["open_qty"])),
        "maxPositionQty": _fmt(ep["max_qty"]),
        "entryNotional": _fmt(entry_notional),
        "exitNotional": _fmt(exit_notional),
        "realizedPnl": _fmt(realized_pnl),
        "returnRate": return_rate,
        "feeTotal": _fmt(fee_total),
        "feeCcy": first.get("feeCcy"),
        "openedAt": opened_at,
        "closedAt": closed_at,
        "lastTradeAt": last.get("executedAt"),
        "holdSeconds": hold_seconds,
        "tradeCount": len(trades),
        "source": source_summary,
        "agentNames": agent_names,
        "reviewedCount": reviewed_count,
        "allReviewed": reviewed_count == len(trades) and len(trades) > 0,
        "positiveTags": positive_tags,
        "negativeTags": negative_tags,
        "trades": trades,
    }


def build_trade_episodes(serialized_trades: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    将标准化成交列表按 (exchangeAccountId, symbol, direction) 聚合成完整交易回合。
    输入顺序不限，内部会先按 executedAt 正序推进状态机。
    """
    if not serialized_trades:
        return []

    ordered = sorted(
        serialized_trades,
        key=lambda item: (item.get("executedAt") or "", item.get("externalTradeId") or "", item.get("id") or ""),
    )

    active: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    episodes: List[Dict[str, Any]] = []

    for trade in ordered:
        direction, role = _trade_direction_and_role(trade.get("action", ""), trade.get("side", ""))
        key = (trade["exchangeAccountId"], trade["symbol"], direction)

        qty = _dec(trade.get("quantity"))
        price = _dec(trade.get("price"))
        notional = _dec(trade.get("amount"))
        if notional <= 0 and qty > 0 and price > 0:
            notional = qty * price
        pnl = _dec(trade.get("realizedPnl"))
        fee = abs(_dec(trade.get("fee")))

        if role == "entry":
            ep = active.get(key)
            if ep is None:
                ep = {
                    "direction": direction,
                    "open_qty": Decimal("0"),
                    "max_qty": Decimal("0"),
                    "entry_qty": Decimal("0"),
                    "entry_notional": Decimal("0"),
                    "exit_qty": Decimal("0"),
                    "exit_notional": Decimal("0"),
                    "realized_pnl": Decimal("0"),
                    "fee_total": Decimal("0"),
                    "trades": [],
                }
                active[key] = ep

            ep["open_qty"] += qty
            if ep["open_qty"] > ep["max_qty"]:
                ep["max_qty"] = ep["open_qty"]
            ep["entry_qty"] += qty
            ep["entry_notional"] += notional
            ep["realized_pnl"] += pnl
            ep["fee_total"] += fee
            ep["trades"].append(trade)
        else:
            ep = active.get(key)
            if ep is None:
                # 历史窗口之前的开仓未同步到：单独归为一个已平仓回合，不丢失盈亏记录
                orphan = {
                    "direction": direction,
                    "open_qty": Decimal("0"),
                    "max_qty": qty,
                    "entry_qty": Decimal("0"),
                    "entry_notional": Decimal("0"),
                    "exit_qty": qty,
                    "exit_notional": notional,
                    "realized_pnl": pnl,
                    "fee_total": fee,
                    "trades": [trade],
                }
                episodes.append(_finalize_episode(orphan, closed=True))
                continue

            ep["exit_qty"] += qty
            ep["exit_notional"] += notional
            ep["realized_pnl"] += pnl
            ep["fee_total"] += fee
            ep["open_qty"] -= qty
            ep["trades"].append(trade)

            if ep["open_qty"] <= QTY_EPSILON:
                ep["open_qty"] = Decimal("0")
                episodes.append(_finalize_episode(ep, closed=True))
                del active[key]

    for ep in active.values():
        episodes.append(_finalize_episode(ep, closed=False))

    return episodes


def compute_episodes_summary(episodes: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    total = 0
    closed = 0
    open_count = 0
    win = 0
    loss = 0
    gross_profit = Decimal("0")
    gross_loss = Decimal("0")
    total_pnl = Decimal("0")
    total_fee = Decimal("0")
    hold_seconds_list: List[int] = []
    reviewed_episodes = 0

    for ep in episodes:
        total += 1
        pnl = _dec(ep.get("realizedPnl"))
        fee = _dec(ep.get("feeTotal"))
        total_pnl += pnl
        total_fee += fee

        if ep.get("allReviewed"):
            reviewed_episodes += 1

        if ep.get("status") == "closed":
            closed += 1
            if pnl > 0:
                win += 1
                gross_profit += pnl
            elif pnl < 0:
                loss += 1
                gross_loss += abs(pnl)
            if ep.get("holdSeconds") is not None:
                hold_seconds_list.append(int(ep["holdSeconds"]))
        else:
            open_count += 1

    win_rate = round((win / closed) * 100, 2) if closed > 0 else 0.0
    if gross_loss > 0:
        profit_factor: Optional[float] = round(float(gross_profit / gross_loss), 2)
    elif gross_profit > 0:
        profit_factor = None
    else:
        profit_factor = 0.0

    avg_hold_seconds = int(sum(hold_seconds_list) / len(hold_seconds_list)) if hold_seconds_list else 0
    review_rate = round((reviewed_episodes / total) * 100, 1) if total > 0 else 0.0

    return {
        "totalEpisodes": total,
        "closedEpisodes": closed,
        "openEpisodes": open_count,
        "winCount": win,
        "lossCount": loss,
        "winRate": win_rate,
        "profitFactor": profit_factor,
        "totalRealizedPnl": _fmt(total_pnl),
        "totalFee": _fmt(total_fee),
        "avgHoldSeconds": avg_hold_seconds,
        "reviewedEpisodes": reviewed_episodes,
        "reviewCompletionRate": review_rate,
    }


def choose_replay_interval(start_dt: datetime, end_dt: datetime, requested: Optional[str] = "auto") -> str:
    """根据交易时间跨度自动选择最合适的 K 线周期。"""
    req = (requested or "auto").strip().lower()
    if req in SUPPORTED_REPLAY_INTERVALS:
        return req
    span_seconds = max(0.0, (end_dt - start_dt).total_seconds())
    if span_seconds <= 6 * 3600:
        return "15m" if span_seconds == 0 else "5m"
    if span_seconds <= 36 * 3600:
        return "15m"
    if span_seconds <= 7 * 86400:
        return "1h"
    if span_seconds <= 30 * 86400:
        return "4h"
    return "1d"


def resolve_period_window(
    period_type: str,
    period_key: Optional[str] = None,
    reference_now: Optional[datetime] = None,
) -> Tuple[str, str, datetime, datetime]:
    """解析日/周/月周期键，返回 (normalized_key, human_label, start_dt, end_dt)。"""
    ptype = (period_type or "").strip().lower()
    now = reference_now or datetime.now()
    key = (period_key or "").strip()

    if ptype == ReviewPeriodType.DAILY.value:
        if not key:
            target = now.date()
        else:
            try:
                target = datetime.strptime(key, "%Y-%m-%d").date()
            except ValueError:
                raise ValueError("日复盘周期键格式应为 YYYY-MM-DD，例如 2026-11-28") from None
        norm_key = target.strftime("%Y-%m-%d")
        start_dt = datetime(target.year, target.month, target.day, 0, 0, 0)
        end_dt = datetime(target.year, target.month, target.day, 23, 59, 59)
        label = f"{target.year}年{target.month}月{target.day}日"
        return norm_key, label, start_dt, end_dt

    if ptype == ReviewPeriodType.WEEKLY.value:
        if not key:
            iso_year, iso_week, _ = now.isocalendar()
        else:
            match = re.fullmatch(r"(\d{4})-W(\d{1,2})", key, flags=re.IGNORECASE)
            if not match:
                raise ValueError("周复盘周期键格式应为 YYYY-Www，例如 2026-W48")
            iso_year, iso_week = int(match.group(1)), int(match.group(2))
        try:
            monday = date.fromisocalendar(iso_year, iso_week, 1)
            sunday = date.fromisocalendar(iso_year, iso_week, 7)
        except ValueError:
            raise ValueError(f"无效的周周期键: {key}") from None
        norm_key = f"{iso_year}-W{iso_week:02d}"
        start_dt = datetime(monday.year, monday.month, monday.day, 0, 0, 0)
        end_dt = datetime(sunday.year, sunday.month, sunday.day, 23, 59, 59)
        label = f"{iso_year}年第{iso_week}周（{monday.strftime('%m/%d')} - {sunday.strftime('%m/%d')}）"
        return norm_key, label, start_dt, end_dt

    if ptype == ReviewPeriodType.MONTHLY.value:
        if not key:
            year, month = now.year, now.month
        else:
            match = re.fullmatch(r"(\d{4})-(\d{1,2})", key)
            if not match:
                raise ValueError("月复盘周期键格式应为 YYYY-MM，例如 2026-11")
            year, month = int(match.group(1)), int(match.group(2))
            if month < 1 or month > 12:
                raise ValueError(f"无效的月份: {month}")
        last_day = calendar.monthrange(year, month)[1]
        norm_key = f"{year}-{month:02d}"
        start_dt = datetime(year, month, 1, 0, 0, 0)
        end_dt = datetime(year, month, last_day, 23, 59, 59)
        label = f"{year}年{month}月"
        return norm_key, label, start_dt, end_dt

    raise ValueError(f"不支持的周期类型: {period_type}")


def build_periodic_workspace_stats(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    """根据某周期内的交易明细构建自动复盘工作台统计与 Top 榜单。"""
    total_trades = len(items)
    closed_trades = 0
    win_count = 0
    loss_count = 0
    gross_profit = Decimal("0")
    gross_loss = Decimal("0")
    total_pnl = Decimal("0")
    total_fee = Decimal("0")
    reviewed_count = 0
    ratings: List[int] = []

    symbol_map: Dict[str, Dict[str, Any]] = {}
    pos_tag_map: Dict[str, Dict[str, Any]] = {}
    neg_tag_map: Dict[str, Dict[str, Any]] = {}
    emotion_map: Dict[str, Dict[str, Any]] = {}

    winners: List[Dict[str, Any]] = []
    losers: List[Dict[str, Any]] = []

    for item in items:
        pnl = _dec(item.get("realizedPnl"))
        fee = abs(_dec(item.get("fee")))
        total_pnl += pnl
        total_fee += fee

        sym = item["symbol"]
        sym_entry = symbol_map.setdefault(
            sym,
            {"symbol": sym, "tradeCount": 0, "winCount": 0, "lossCount": 0, "realizedPnl": Decimal("0")},
        )
        sym_entry["tradeCount"] += 1
        sym_entry["realizedPnl"] += pnl

        is_close = item.get("action") in (TradeAction.CLOSE_LONG.value, TradeAction.CLOSE_SHORT.value)
        if pnl > 0:
            closed_trades += 1
            win_count += 1
            gross_profit += pnl
            sym_entry["winCount"] += 1
            winners.append(item)
        elif pnl < 0:
            closed_trades += 1
            loss_count += 1
            gross_loss += abs(pnl)
            sym_entry["lossCount"] += 1
            losers.append(item)
        elif is_close:
            closed_trades += 1

        review = item.get("review")
        if review:
            reviewed_count += 1
            if review.get("rating"):
                ratings.append(int(review["rating"]))
            for tag in review.get("positiveTags") or []:
                bucket = pos_tag_map.setdefault(tag, {"tag": tag, "count": 0, "totalPnl": Decimal("0")})
                bucket["count"] += 1
                bucket["totalPnl"] += pnl
            for tag in review.get("negativeTags") or []:
                bucket = neg_tag_map.setdefault(tag, {"tag": tag, "count": 0, "totalPnl": Decimal("0")})
                bucket["count"] += 1
                bucket["totalPnl"] += pnl
            emo = review.get("emotion")
            if emo:
                eb = emotion_map.setdefault(emo, {"emotion": emo, "count": 0, "totalPnl": Decimal("0")})
                eb["count"] += 1
                eb["totalPnl"] += pnl

    win_rate = round((win_count / closed_trades) * 100, 2) if closed_trades > 0 else 0.0
    if gross_loss > 0:
        profit_factor: Optional[float] = round(float(gross_profit / gross_loss), 2)
    elif gross_profit > 0:
        profit_factor = None
    else:
        profit_factor = 0.0

    review_rate = round((reviewed_count / total_trades) * 100, 1) if total_trades > 0 else 0.0
    avg_rating = round(sum(ratings) / len(ratings), 2) if ratings else None

    top_winners = sorted(winners, key=lambda x: _dec(x.get("realizedPnl")), reverse=True)[:3]
    top_losers = sorted(losers, key=lambda x: _dec(x.get("realizedPnl")))[:3]

    symbol_breakdown = []
    for entry in sorted(symbol_map.values(), key=lambda x: abs(x["realizedPnl"]), reverse=True):
        c_cnt = entry["winCount"] + entry["lossCount"]
        symbol_breakdown.append(
            {
                "symbol": entry["symbol"],
                "tradeCount": entry["tradeCount"],
                "winCount": entry["winCount"],
                "lossCount": entry["lossCount"],
                "winRate": round((entry["winCount"] / c_cnt) * 100, 1) if c_cnt > 0 else 0.0,
                "realizedPnl": _fmt(entry["realizedPnl"]),
            }
        )

    def _serialize_tag_stats(mapping: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
        rows = sorted(mapping.values(), key=lambda x: (-x["count"], abs(x["totalPnl"]) * -1))
        return [{"tag": r["tag"], "count": r["count"], "totalPnl": _fmt(r["totalPnl"])} for r in rows[:10]]

    emotion_stats = [
        {
            "emotion": r["emotion"],
            "count": r["count"],
            "totalPnl": _fmt(r["totalPnl"]),
            "avgPnl": _fmt(r["totalPnl"] / r["count"]) if r["count"] > 0 else "0",
        }
        for r in sorted(emotion_map.values(), key=lambda x: -x["count"])
    ]

    return {
        "stats": {
            "totalTrades": total_trades,
            "closedTrades": closed_trades,
            "winCount": win_count,
            "lossCount": loss_count,
            "winRate": win_rate,
            "profitFactor": profit_factor,
            "totalRealizedPnl": _fmt(total_pnl),
            "totalFee": _fmt(total_fee),
            "reviewedCount": reviewed_count,
            "reviewCompletionRate": review_rate,
            "avgRating": avg_rating,
        },
        "topWinners": top_winners,
        "topLosers": top_losers,
        "symbolBreakdown": symbol_breakdown,
        "positiveTagStats": _serialize_tag_stats(pos_tag_map),
        "negativeTagStats": _serialize_tag_stats(neg_tag_map),
        "emotionStats": emotion_stats,
    }


# ==================== Phase 3：复盘归因与习惯统计引擎 ====================

WEEKDAY_LABELS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def build_attribution_report(
    items: List[Dict[str, Any]],
    emotion_presets: List[Dict[str, str]],
) -> Dict[str, Any]:
    """
    聚合多维度复盘归因统计：
    1. 错误标签亏损排行 & 亮点标签盈利贡献
    2. 情绪 × 胜率 / 盈亏矩阵
    3. 24 小时交易时段 & 星期表现分布
    4. 手工交易 vs AI Agent 表现对比
    5. 执行纪律评分（1~5 星）与盈亏关联
    """
    emotion_meta = {e["value"]: e for e in emotion_presets}

    total_trades = len(items)
    reviewed_count = 0
    ratings: List[int] = []

    neg_tags: Dict[str, Dict[str, Any]] = {}
    pos_tags: Dict[str, Dict[str, Any]] = {}
    emotions: Dict[str, Dict[str, Any]] = {}
    rating_buckets: Dict[int, Dict[str, Any]] = {
        star: {"rating": star, "count": 0, "winCount": 0, "lossCount": 0, "totalPnl": Decimal("0")}
        for star in range(1, 6)
    }

    hourly: Dict[int, Dict[str, Any]] = {
        h: {"hour": h, "label": f"{h:02d}:00", "tradeCount": 0, "closedCount": 0, "winCount": 0, "lossCount": 0, "totalPnl": Decimal("0")}
        for h in range(24)
    }
    weekdays: Dict[int, Dict[str, Any]] = {
        w: {"weekday": w, "label": WEEKDAY_LABELS[w], "tradeCount": 0, "closedCount": 0, "winCount": 0, "lossCount": 0, "totalPnl": Decimal("0")}
        for w in range(7)
    }

    sources: Dict[str, Dict[str, Any]] = {
        "manual": {
            "source": "manual",
            "label": "手工交易",
            "tradeCount": 0,
            "closedCount": 0,
            "winCount": 0,
            "lossCount": 0,
            "grossProfit": Decimal("0"),
            "grossLoss": Decimal("0"),
            "totalPnl": Decimal("0"),
            "totalFee": Decimal("0"),
        },
        "agent": {
            "source": "agent",
            "label": "AI Agent 交易",
            "tradeCount": 0,
            "closedCount": 0,
            "winCount": 0,
            "lossCount": 0,
            "grossProfit": Decimal("0"),
            "grossLoss": Decimal("0"),
            "totalPnl": Decimal("0"),
            "totalFee": Decimal("0"),
        },
    }

    for item in items:
        pnl = _dec(item.get("realizedPnl"))
        fee = abs(_dec(item.get("fee")))
        is_win = pnl > 0
        is_loss = pnl < 0
        is_close = is_win or is_loss or item.get("action") in (
            TradeAction.CLOSE_LONG.value,
            TradeAction.CLOSE_SHORT.value,
        )

        # 来源对比
        src_key = "agent" if item.get("source") == "agent" else "manual"
        sb = sources[src_key]
        sb["tradeCount"] += 1
        sb["totalPnl"] += pnl
        sb["totalFee"] += fee
        if is_close:
            sb["closedCount"] += 1
        if is_win:
            sb["winCount"] += 1
            sb["grossProfit"] += pnl
        elif is_loss:
            sb["lossCount"] += 1
            sb["grossLoss"] += abs(pnl)

        # 时段统计
        dt = _parse_iso(item.get("executedAt"))
        if dt is not None:
            hb = hourly[dt.hour]
            hb["tradeCount"] += 1
            hb["totalPnl"] += pnl
            if is_close:
                hb["closedCount"] += 1
            if is_win:
                hb["winCount"] += 1
            elif is_loss:
                hb["lossCount"] += 1

            wb = weekdays[dt.weekday()]
            wb["tradeCount"] += 1
            wb["totalPnl"] += pnl
            if is_close:
                wb["closedCount"] += 1
            if is_win:
                wb["winCount"] += 1
            elif is_loss:
                wb["lossCount"] += 1

        # 复盘归因维度
        review = item.get("review")
        if not review:
            continue
        reviewed_count += 1

        star = review.get("rating")
        if star and 1 <= int(star) <= 5:
            s_int = int(star)
            ratings.append(s_int)
            rb = rating_buckets[s_int]
            rb["count"] += 1
            rb["totalPnl"] += pnl
            if is_win:
                rb["winCount"] += 1
            elif is_loss:
                rb["lossCount"] += 1

        emo = review.get("emotion")
        if emo:
            meta = emotion_meta.get(emo, {"value": emo, "label": emo, "tone": "negative"})
            eb = emotions.setdefault(
                emo,
                {
                    "emotion": emo,
                    "label": meta["label"],
                    "tone": meta.get("tone", "negative"),
                    "count": 0,
                    "winCount": 0,
                    "lossCount": 0,
                    "totalPnl": Decimal("0"),
                },
            )
            eb["count"] += 1
            eb["totalPnl"] += pnl
            if is_win:
                eb["winCount"] += 1
            elif is_loss:
                eb["lossCount"] += 1

        for tag in review.get("negativeTags") or []:
            tb = neg_tags.setdefault(
                tag,
                {
                    "tag": tag,
                    "count": 0,
                    "winCount": 0,
                    "lossCount": 0,
                    "totalPnl": Decimal("0"),
                    "lossAmount": Decimal("0"),
                },
            )
            tb["count"] += 1
            tb["totalPnl"] += pnl
            if is_win:
                tb["winCount"] += 1
            elif is_loss:
                tb["lossCount"] += 1
                tb["lossAmount"] += abs(pnl)

        for tag in review.get("positiveTags") or []:
            tb = pos_tags.setdefault(
                tag,
                {
                    "tag": tag,
                    "count": 0,
                    "winCount": 0,
                    "lossCount": 0,
                    "totalPnl": Decimal("0"),
                    "profitAmount": Decimal("0"),
                },
            )
            tb["count"] += 1
            tb["totalPnl"] += pnl
            if is_win:
                tb["winCount"] += 1
                tb["profitAmount"] += pnl
            elif is_loss:
                tb["lossCount"] += 1

    # 1. 错误标签亏损排行
    total_tagged_loss = sum((v["lossAmount"] for v in neg_tags.values()), Decimal("0"))
    negative_list = []
    for row in sorted(neg_tags.values(), key=lambda x: (-x["lossAmount"], -x["count"])):
        decided = row["winCount"] + row["lossCount"]
        share = round(float(row["lossAmount"] / total_tagged_loss * Decimal("100")), 1) if total_tagged_loss > 0 else 0.0
        negative_list.append(
            {
                "tag": row["tag"],
                "count": row["count"],
                "winCount": row["winCount"],
                "lossCount": row["lossCount"],
                "winRate": round((row["winCount"] / decided) * 100, 1) if decided > 0 else 0.0,
                "totalPnl": _fmt(row["totalPnl"]),
                "lossAmount": _fmt(row["lossAmount"]),
                "lossSharePct": share,
            }
        )

    # 2. 亮点标签盈利贡献排行
    positive_list = []
    for row in sorted(pos_tags.values(), key=lambda x: (-x["profitAmount"], -x["count"])):
        decided = row["winCount"] + row["lossCount"]
        positive_list.append(
            {
                "tag": row["tag"],
                "count": row["count"],
                "winCount": row["winCount"],
                "lossCount": row["lossCount"],
                "winRate": round((row["winCount"] / decided) * 100, 1) if decided > 0 else 0.0,
                "totalPnl": _fmt(row["totalPnl"]),
                "profitAmount": _fmt(row["profitAmount"]),
            }
        )

    # 3. 情绪矩阵
    emotion_matrix = []
    for row in sorted(emotions.values(), key=lambda x: (-x["count"], x["totalPnl"])):
        decided = row["winCount"] + row["lossCount"]
        avg_pnl = row["totalPnl"] / row["count"] if row["count"] > 0 else Decimal("0")
        emotion_matrix.append(
            {
                "emotion": row["emotion"],
                "label": row["label"],
                "tone": row["tone"],
                "count": row["count"],
                "winCount": row["winCount"],
                "lossCount": row["lossCount"],
                "winRate": round((row["winCount"] / decided) * 100, 1) if decided > 0 else 0.0,
                "totalPnl": _fmt(row["totalPnl"]),
                "avgPnl": _fmt(avg_pnl),
            }
        )

    # 4. 24小时 & 星期分布
    hourly_list = []
    for h in range(24):
        hb = hourly[h]
        decided = hb["winCount"] + hb["lossCount"]
        hourly_list.append(
            {
                "hour": hb["hour"],
                "label": hb["label"],
                "tradeCount": hb["tradeCount"],
                "closedCount": hb["closedCount"],
                "winCount": hb["winCount"],
                "lossCount": hb["lossCount"],
                "winRate": round((hb["winCount"] / decided) * 100, 1) if decided > 0 else 0.0,
                "totalPnl": _fmt(hb["totalPnl"]),
            }
        )

    weekday_list = []
    for w in range(7):
        wb = weekdays[w]
        decided = wb["winCount"] + wb["lossCount"]
        weekday_list.append(
            {
                "weekday": wb["weekday"],
                "label": wb["label"],
                "tradeCount": wb["tradeCount"],
                "closedCount": wb["closedCount"],
                "winCount": wb["winCount"],
                "lossCount": wb["lossCount"],
                "winRate": round((wb["winCount"] / decided) * 100, 1) if decided > 0 else 0.0,
                "totalPnl": _fmt(wb["totalPnl"]),
            }
        )

    # 5. 手工 vs AI Agent 对比
    source_comparison = []
    for key in ("manual", "agent"):
        sb = sources[key]
        decided = sb["winCount"] + sb["lossCount"]
        if sb["grossLoss"] > 0:
            pf: Optional[float] = round(float(sb["grossProfit"] / sb["grossLoss"]), 2)
        elif sb["grossProfit"] > 0:
            pf = None
        else:
            pf = 0.0
        avg_pnl = sb["totalPnl"] / sb["closedCount"] if sb["closedCount"] > 0 else Decimal("0")
        source_comparison.append(
            {
                "source": sb["source"],
                "label": sb["label"],
                "tradeCount": sb["tradeCount"],
                "closedCount": sb["closedCount"],
                "winCount": sb["winCount"],
                "lossCount": sb["lossCount"],
                "winRate": round((sb["winCount"] / decided) * 100, 1) if decided > 0 else 0.0,
                "profitFactor": pf,
                "totalPnl": _fmt(sb["totalPnl"]),
                "avgPnl": _fmt(avg_pnl),
                "totalFee": _fmt(sb["totalFee"]),
            }
        )

    # 6. 评分与盈亏关联
    rating_breakdown = []
    for star in range(1, 6):
        rb = rating_buckets[star]
        decided = rb["winCount"] + rb["lossCount"]
        avg_pnl = rb["totalPnl"] / rb["count"] if rb["count"] > 0 else Decimal("0")
        rating_breakdown.append(
            {
                "rating": star,
                "label": f"{star} 星",
                "count": rb["count"],
                "winCount": rb["winCount"],
                "lossCount": rb["lossCount"],
                "winRate": round((rb["winCount"] / decided) * 100, 1) if decided > 0 else 0.0,
                "totalPnl": _fmt(rb["totalPnl"]),
                "avgPnl": _fmt(avg_pnl),
            }
        )

    # 核心洞察摘要
    active_hours = [h for h in hourly_list if h["tradeCount"] > 0]
    best_hour = max(active_hours, key=lambda x: _dec(x["totalPnl"]), default=None)
    worst_hour = min(active_hours, key=lambda x: _dec(x["totalPnl"]), default=None)

    overview = {
        "totalTrades": total_trades,
        "reviewedCount": reviewed_count,
        "reviewCompletionRate": round((reviewed_count / total_trades) * 100, 1) if total_trades > 0 else 0.0,
        "avgRating": round(sum(ratings) / len(ratings), 2) if ratings else None,
        "topLossTag": negative_list[0] if negative_list else None,
        "topProfitTag": positive_list[0] if positive_list else None,
        "bestHour": best_hour,
        "worstHour": worst_hour,
    }

    return {
        "overview": overview,
        "negativeTagAttribution": negative_list,
        "positiveTagAttribution": positive_list,
        "emotionMatrix": emotion_matrix,
        "hourlyBreakdown": hourly_list,
        "weekdayBreakdown": weekday_list,
        "sourceComparison": source_comparison,
        "ratingBreakdown": rating_breakdown,
    }
