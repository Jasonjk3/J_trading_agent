"""零 Token 确定性计划守望器（PlaybookWatcher）。

实盘高频轮询与回测逐 Bar 共用同一套核心逻辑：
1. 0 延迟执行持仓保护动作：TP1 分批止盈 + 自动移止损至成本保本价、TP2 全平；
2. 监控 watching 计划是否触发失效价 / 过期 / 进入预设入场区间（触达后交给 CIO 做 1 次快速终审）；
3. 检测持仓是否已平仓（止损/止盈/手动平仓）以触发闭环复盘；
4. 检测资金姿态跃迁（累积期 -> 利润保护 -> 已达标守盈 / 回撤防御）与定时战略/战术复核时机。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Literal, Optional, Sequence

from trader.playbook.schemas import (
    ActionPlanItem,
    CommitteeDirective,
    ScaleInStep,
    TradingPlaybook,
    WakeupTrigger,
    compute_next_tactical_review_at,
    normalize_review_times,
)


_TF_SECONDS_MAP: Dict[str, int] = {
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
}


def _aware(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_ts_utc(raw: Any) -> Optional[datetime]:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return _aware(raw)
    if isinstance(raw, (int, float)) and raw > 0:
        sec_val = float(raw) / 1000.0 if float(raw) > 1e12 else float(raw)
        return datetime.fromtimestamp(sec_val, tz=timezone.utc)
    if isinstance(raw, str) and raw.strip():
        s_val = raw.strip()
        if s_val.isdigit():
            num = float(s_val)
            sec_val = num / 1000.0 if num > 1e12 else num
            return datetime.fromtimestamp(sec_val, tz=timezone.utc)
        try:
            return _aware(datetime.fromisoformat(s_val.replace("Z", "+00:00")))
        except ValueError:
            return None
    return None


def _price_bounds(symbol: str, snapshot: Any) -> tuple[Optional[float], Optional[float], Optional[float]]:
    """返回 (current_price, bar_low, bar_high)；实盘无 current_bars 时三者均取现价。"""
    prices = getattr(snapshot, "prices", None) or {}
    raw_px = prices.get(symbol)
    cur = float(raw_px) if raw_px is not None and float(raw_px) > 0 else None
    current_bars = getattr(snapshot, "current_bars", None) or {}
    bar = current_bars.get(symbol)
    if bar is not None:
        low = float(getattr(bar, "low", cur or 0))
        high = float(getattr(bar, "high", cur or 0))
        if cur is None:
            cur = float(getattr(bar, "close", 0)) or None
        return cur, (low if low > 0 else cur), (high if high > 0 else cur)
    return cur, cur, cur


def _find_position(account: Any, symbol: str, side: str) -> Any:
    if hasattr(account, "get_position"):
        try:
            pos = account.get_position(symbol, side=side)
            if pos is not None:
                return pos
        except TypeError:
            pos = account.get_position(symbol)
            if pos is not None and str(getattr(pos, "side", "")).lower() == side.lower():
                return pos
    if hasattr(account, "get_all_positions"):
        for pos in list(account.get_all_positions() or []):
            if (
                str(getattr(pos, "symbol", "")).upper() == symbol.upper()
                and str(getattr(pos, "side", "")).lower() == side.lower()
                and Decimal(str(getattr(pos, "quantity", 0) or 0)) > 0
            ):
                return pos
    return None


def _find_any_position(account: Any, symbol: str, preferred_side: Optional[str] = None) -> Any:
    if preferred_side:
        pos = _find_position(account, symbol, preferred_side)
        if pos is not None:
            return pos
    for s in ("long", "short"):
        pos = _find_position(account, symbol, s)
        if pos is not None:
            return pos
    return None


def _extract_closed_bars(
    symbol: str,
    timeframe: str,
    snapshot: Any,
    now_utc: datetime,
) -> List[tuple[float, Optional[datetime]]]:
    """提取指定标的与周期的已收盘 K 线序列 [(close_price, bar_close_utc), ...]。"""
    tf = str(timeframe or "1h").strip().lower()
    tf_sec = _TF_SECONDS_MAP.get(tf, 3600)
    multi_tf = getattr(snapshot, "multi_tf_klines", None) or {}
    sym_map = multi_tf.get(symbol) if isinstance(multi_tf, dict) else None
    raw_bars: Any = None
    if isinstance(sym_map, dict):
        raw_bars = sym_map.get(tf) or sym_map.get(tf.upper())
    if not raw_bars:
        klines = getattr(snapshot, "klines", None) or {}
        if isinstance(klines, dict):
            raw_bars = klines.get(symbol)
    if not raw_bars:
        return []

    out: List[tuple[float, Optional[datetime]]] = []
    for bar in raw_bars:
        try:
            if isinstance(bar, dict):
                c = float(bar.get("close", bar.get("c", 0)) or 0)
                ts = bar.get("timestamp") or bar.get("ts") or bar.get("time")
            else:
                c = float(getattr(bar, "close", 0) or 0)
                ts = getattr(bar, "timestamp", None)
            if c <= 0:
                continue
            open_dt: Optional[datetime] = None
            if isinstance(ts, datetime):
                open_dt = _aware(ts)
            elif isinstance(ts, (int, float)) and ts > 0:
                sec_val = float(ts) / 1000.0 if float(ts) > 1e12 else float(ts)
                open_dt = datetime.fromtimestamp(sec_val, tz=timezone.utc)
            elif isinstance(ts, str) and ts.strip():
                s_val = ts.strip()
                if s_val.isdigit():
                    num = float(s_val)
                    sec_val = num / 1000.0 if num > 1e12 else num
                    open_dt = datetime.fromtimestamp(sec_val, tz=timezone.utc)
                else:
                    open_dt = _aware(datetime.fromisoformat(s_val.replace("Z", "+00:00")))
            close_dt: Optional[datetime] = None
            if open_dt is not None:
                close_dt = open_dt + timedelta(seconds=tf_sec)
                # 过滤尚未收盘的当前周期 K 线（留 2 秒时钟容差）
                if close_dt > now_utc + timedelta(seconds=2):
                    continue
            out.append((c, close_dt))
        except (TypeError, ValueError, OSError):
            continue
    return out


def _extract_closed_ohlcv_bars(
    symbol: str,
    timeframe: str,
    snapshot: Any,
    now_utc: datetime,
) -> List[tuple[float, float, float, float, float, Optional[datetime]]]:
    """提取指定标的与周期的已收盘 OHLCV 序列 [(open, high, low, close, volume, close_dt), ...]。"""
    tf = str(timeframe or "1h").strip().lower()
    tf_sec = _TF_SECONDS_MAP.get(tf, 3600)
    multi_tf = getattr(snapshot, "multi_tf_klines", None) or {}
    sym_map = multi_tf.get(symbol) if isinstance(multi_tf, dict) else None
    raw_bars: Any = None
    if isinstance(sym_map, dict):
        raw_bars = sym_map.get(tf) or sym_map.get(tf.upper())
    if not raw_bars:
        klines = getattr(snapshot, "klines", None) or {}
        if isinstance(klines, dict):
            raw_bars = klines.get(symbol)
    if not raw_bars:
        return []

    out: List[tuple[float, float, float, float, float, Optional[datetime]]] = []
    for bar in raw_bars:
        try:
            if isinstance(bar, dict):
                o = float(bar.get("open", bar.get("o", 0)) or 0)
                h = float(bar.get("high", bar.get("h", 0)) or 0)
                l = float(bar.get("low", bar.get("l", 0)) or 0)
                c = float(bar.get("close", bar.get("c", 0)) or 0)
                v = float(bar.get("volume", bar.get("vol", bar.get("v", 0))) or 0)
                ts = bar.get("timestamp") or bar.get("ts") or bar.get("time")
            else:
                o = float(getattr(bar, "open", 0) or 0)
                h = float(getattr(bar, "high", 0) or 0)
                l = float(getattr(bar, "low", 0) or 0)
                c = float(getattr(bar, "close", 0) or 0)
                v = float(getattr(bar, "volume", 0) or 0)
                ts = getattr(bar, "timestamp", None)
            if o <= 0 or h <= 0 or l <= 0 or c <= 0:
                continue
            open_dt = _parse_ts_utc(ts)
            close_dt: Optional[datetime] = None
            if open_dt is not None:
                close_dt = open_dt + timedelta(seconds=tf_sec)
                if close_dt > now_utc + timedelta(seconds=2):
                    continue
            out.append((o, h, l, c, max(0.0, v), close_dt))
        except (TypeError, ValueError, OSError):
            continue
    return out


def _compute_ema_last(values: Sequence[float], period: int) -> Optional[float]:
    if not values or len(values) < period or period <= 0:
        return None
    k = 2.0 / (period + 1.0)
    ema = sum(values[:period]) / float(period)
    for v in values[period:]:
        ema = v * k + ema * (1.0 - k)
    return ema


def _compute_atr_last(
    bars: Sequence[tuple[float, float, float, float, float, Optional[datetime]]],
    period: int = 14,
) -> Optional[float]:
    if len(bars) < 2:
        return None
    trs: List[float] = []
    for i in range(1, len(bars)):
        _, h, l, _, _, _ = bars[i]
        prev_c = bars[i - 1][3]
        trs.append(max(h - l, abs(h - prev_c), abs(l - prev_c)))
    if not trs:
        return None
    window = trs[-period:] if len(trs) >= period else trs
    return sum(window) / float(len(window))


def _check_closed_candle_break(
    symbol: str,
    direction: Literal["above", "below"],
    level: float,
    snapshot: Any,
    now_utc: datetime,
    timeframe: str = "1h",
) -> tuple[bool, Optional[float], str]:
    """确定性校验已收盘 1H/4H K 线实体是否有效击穿关键位。

    返回 `(has_closed_bars, confirmed_close_price_or_None, resolved_tf)`。
    """
    tf = str(timeframe or "1h").strip().lower()
    if tf not in {"1h", "4h"}:
        tf = "1h"
    closed = _extract_closed_bars(symbol, tf, snapshot, now_utc)
    if not closed and tf == "1h":
        closed = _extract_closed_bars(symbol, "4h", snapshot, now_utc)
        if closed:
            tf = "4h"
    if not closed:
        return False, None, tf
    last_close, _ = closed[-1]
    if direction == "below" and last_close <= level:
        return True, last_close, tf
    if direction == "above" and last_close >= level:
        return True, last_close, tf
    return True, None, tf


def _extract_ohlc_bars(
    symbol: str,
    snapshot: Any,
    preferred_tfs: Sequence[str] = ("1h", "15m", "4h"),
) -> tuple[List[tuple[float, float, float, float]], str]:
    """提取指定标的最近 OHLC 序列 [(open, high, low, close), ...] 及解析周期，供 0-Token 异常波动中断检测。"""
    multi_tf = getattr(snapshot, "multi_tf_klines", None) or {}
    sym_map = multi_tf.get(symbol) if isinstance(multi_tf, dict) else None
    raw_bars: Any = None
    used_tf = "1h"
    if isinstance(sym_map, dict):
        for tf in preferred_tfs:
            cand = sym_map.get(tf) or sym_map.get(tf.upper())
            if cand:
                raw_bars = cand
                used_tf = tf
                break
    if not raw_bars:
        klines = getattr(snapshot, "klines", None) or {}
        if isinstance(klines, dict):
            raw_bars = klines.get(symbol)
            used_tf = "bar"
    if not raw_bars:
        return [], used_tf

    out: List[tuple[float, float, float, float]] = []
    for bar in raw_bars:
        try:
            if isinstance(bar, dict):
                o = float(bar.get("open", bar.get("o", 0)) or 0)
                h = float(bar.get("high", bar.get("h", 0)) or 0)
                l = float(bar.get("low", bar.get("l", 0)) or 0)
                c = float(bar.get("close", bar.get("c", 0)) or 0)
            else:
                o = float(getattr(bar, "open", 0) or 0)
                h = float(getattr(bar, "high", 0) or 0)
                l = float(getattr(bar, "low", 0) or 0)
                c = float(getattr(bar, "close", 0) or 0)
            if o > 0 and h > 0 and l > 0 and c > 0:
                out.append((o, h, l, c))
        except (TypeError, ValueError):
            continue
    return out, used_tf


def _detect_volatility_shock(
    *,
    symbol: str,
    snapshot: Any,
    atr_multiplier: float,
    min_move_pct: float,
    in_protected_position: bool,
    position_side: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """0-Token 确定性异常波动中断检测（捕捉单根/实时突发暴涨暴跌或黑天鹅插针）。

    - 空仓/未受保护时：任意方向满足 (ATR 倍数 >= atr_multiplier 且 幅度 >= 0.5*min_move_pct) 或 (幅度 >= min_move_pct 且 ATR 倍数 >= 0.65*atr_multiplier) 即唤醒；
    - 在仓且已挂硬止损保护时：顺势大涨/大跌交由 TP1/TP2/滚仓自动吃满，仅极端**逆向**黑天鹅（幅度 >= 1.5*min_move_pct 且 ATR 倍数 >= 1.15*atr_multiplier）才打破静守。
    """
    bars, used_tf = _extract_ohlc_bars(symbol, snapshot)
    cur_px, bar_low, bar_high = _price_bounds(symbol, snapshot)
    if not bars:
        return None

    o_last, h_last, l_last, c_last = bars[-1]
    if cur_px is not None and cur_px > 0:
        c_eff = cur_px
        h_eff = max(h_last, bar_high or cur_px, cur_px)
        l_eff = min(l_last, bar_low or cur_px, cur_px)
    else:
        c_eff, h_eff, l_eff = c_last, h_last, l_last

    if o_last <= 0:
        return None

    signed_move_pct = (c_eff - o_last) / o_last * 100.0
    abs_move_pct = abs(signed_move_pct)
    range_pct = (h_eff - l_eff) / o_last * 100.0
    effective_move_pct = max(abs_move_pct, range_pct * 0.85)
    effective_move_abs = max(abs(c_eff - o_last), (h_eff - l_eff) * 0.85)

    # 基于前序已收盘 K 线（最多 14 根）计算基线 ATR，排除当前异动 K 线本身以免稀释倍数
    prev_bars = bars[:-1][-14:]
    atr = 0.0
    if len(prev_bars) >= 5:
        trs: List[float] = []
        for idx, (po, ph, pl, pc) in enumerate(prev_bars):
            if idx == 0:
                tr = ph - pl
            else:
                prev_close = prev_bars[idx - 1][3]
                tr = max(ph - pl, abs(ph - prev_close), abs(pl - prev_close))
            if tr > 0:
                trs.append(tr)
        if trs:
            atr = sum(trs) / len(trs)

    atr_ratio = (effective_move_abs / atr) if atr > 0 else 0.0

    if in_protected_position:
        side_norm = str(position_side or "").lower()
        is_adverse = (side_norm == "long" and signed_move_pct < 0) or (side_norm == "short" and signed_move_pct > 0)
        if not is_adverse:
            return None
        extreme_pct = min_move_pct * 1.5
        extreme_atr = atr_multiplier * 1.15
        triggered = effective_move_pct >= extreme_pct and (atr <= 0 or atr_ratio >= extreme_atr)
        severity = "extreme"
    else:
        by_atr = atr > 0 and atr_ratio >= atr_multiplier and effective_move_pct >= max(1.0, min_move_pct * 0.5)
        by_pct = effective_move_pct >= min_move_pct and (atr <= 0 or atr_ratio >= max(1.5, atr_multiplier * 0.65))
        triggered = by_atr or by_pct
        severity = "shock"

    if not triggered:
        return None

    direction_cn = "急拉" if signed_move_pct >= 0 else "急跌"
    return {
        "symbol": symbol,
        "timeframe": used_tf,
        "direction_cn": direction_cn,
        "signed_move_pct": round(signed_move_pct, 2),
        "range_pct": round(range_pct, 2),
        "effective_move_pct": round(effective_move_pct, 2),
        "atr_ratio": round(atr_ratio, 2),
        "current_price": round(c_eff, 6),
        "severity": severity,
    }


@dataclass
class WatcherStepResult:
    updated_playbook: Optional[TradingPlaybook]
    playbook_changed: bool = False
    auto_actions: List[Dict[str, Any]] = field(default_factory=list)
    scale_in_triggers: List[Dict[str, Any]] = field(default_factory=list)
    entry_triggers: List[ActionPlanItem] = field(default_factory=list)
    direct_resting_entries: List[ActionPlanItem] = field(default_factory=list)
    direct_market_entries: List[ActionPlanItem] = field(default_factory=list)
    entry_trigger_contexts: Dict[str, str] = field(default_factory=dict)
    prefill_reviews: List[ActionPlanItem] = field(default_factory=list)
    prefill_review_contexts: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    fired_wakeup_triggers: List[WakeupTrigger] = field(default_factory=list)
    position_guard_triggers: List[WakeupTrigger] = field(default_factory=list)
    cancel_order_actions: List[Dict[str, Any]] = field(default_factory=list)
    filled_resting_plans: List[ActionPlanItem] = field(default_factory=list)
    closed_plans: List[ActionPlanItem] = field(default_factory=list)
    needs_replan: bool = False
    replan_scope: Literal["tactical", "strategic"] = "tactical"
    replan_reasons: List[str] = field(default_factory=list)
    manual_lock_breached: bool = False
    manual_lock_breach_reason: Optional[str] = None


class PlaybookWatcher:
    """无状态零 Token 守望器，实盘与回测共用。"""

    # 移保本止损时加 0.16% 成本缓冲（覆盖真实 Taker 止损手续费 + 滑点），避免保本单成交后净亏
    BREAKEVEN_FEE_BUFFER_RATIO = 0.0016

    def evaluate(
        self,
        *,
        playbook: Optional[TradingPlaybook],
        snapshot: Any,
        account: Any,
        capital_snapshot: Dict[str, Any],
        now: datetime,
        active_directives: Optional[Sequence[CommitteeDirective]] = None,
        has_new_news: bool = False,
        tactical_review_hours: Optional[int] = None,
        strategic_review_days: Optional[int] = None,
        trader_config: Optional[Dict[str, Any]] = None,
        pending_orders: Optional[Sequence[Dict[str, Any]]] = None,
        macro_events: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> WatcherStepResult:
        now_utc = _aware(now) or datetime.now(timezone.utc)

        if playbook is None:
            return WatcherStepResult(
                updated_playbook=None,
                needs_replan=True,
                replan_scope="strategic",
                replan_reasons=["尚无生效作战计划表，需要 CIO 制定初始长期/短期计划与资金配置"],
            )

        updated = playbook.model_copy(deep=True)
        changed = False
        plans_terminal_changed = False
        auto_actions: List[Dict[str, Any]] = []
        scale_in_triggers: List[Dict[str, Any]] = []
        entry_triggers: List[ActionPlanItem] = []
        direct_resting_entries: List[ActionPlanItem] = []
        direct_market_entries: List[ActionPlanItem] = []
        entry_trigger_contexts: Dict[str, str] = {}
        prefill_reviews: List[ActionPlanItem] = []
        prefill_review_contexts: Dict[str, Dict[str, Any]] = {}
        fired_wakeup_triggers: List[WakeupTrigger] = []
        position_guard_triggers: List[WakeupTrigger] = []
        cancel_order_actions: List[Dict[str, Any]] = []
        filled_resting_plans: List[ActionPlanItem] = []
        closed_plans: List[ActionPlanItem] = []
        replan_reasons: List[str] = []
        replan_scope: Literal["tactical", "strategic"] = "tactical"
        t_cfg_early = trader_config if isinstance(trader_config, dict) else {}
        sniper_mode = bool(t_cfg_early.get("sniperMode", False))
        # 极简狙击模式：高危宏观数据前 15 分钟 0-Token 自动避险窗口（自动撤未成交挂单，暂不新挂）
        in_pre_macro_blackout = False
        pre_macro_blackout_title = ""
        if sniper_mode and bool(t_cfg_early.get("enableMacroCalendarGuard", True)):
            early_macro: List[Dict[str, Any]] = []
            if macro_events is not None:
                early_macro = [dict(ev) for ev in macro_events if isinstance(ev, dict)]
            elif updated.macro_calendar_events:
                early_macro = [e.model_dump(mode="json") for e in updated.macro_calendar_events]
            now_ts_early = now_utc.timestamp()
            for ev in early_macro:
                if not ev.get("is_tier1_crypto_event"):
                    continue
                ev_ts = int(ev.get("timestamp") or 0)
                if ev_ts <= 0:
                    continue
                d_min = (ev_ts - now_ts_early) / 60.0
                if 0.0 < d_min <= 15.0:
                    in_pre_macro_blackout = True
                    pre_macro_blackout_title = str(ev.get("title") or "高危宏观数据")
                    break
        try:
            alert_dist_pct = float(t_cfg_early.get("preFillAlertDistancePct") or 0.6)
        except (TypeError, ValueError):
            alert_dist_pct = 0.6
        try:
            prefill_cooldown_min = int(t_cfg_early.get("preFillReviewCooldownMinutes") or 20)
        except (TypeError, ValueError):
            prefill_cooldown_min = 20

        active_pending_order_ids: Optional[set[str]] = None
        if pending_orders is not None:
            active_pending_order_ids = {
                str(o.get("order_id") or o.get("orderId") or o.get("ordId") or "")
                for o in pending_orders
                if isinstance(o, dict) and (o.get("order_id") or o.get("orderId") or o.get("ordId"))
            }

        # 1. 检查投委会指令是否相对计划制定时发生变化
        current_directives = sorted(
            d.content.strip()
            for d in (active_directives or [])
            if d.active and (d.expires_at is None or (_aware(d.expires_at) or now_utc) > now_utc)
        )
        previous_directives = sorted(
            str(item).strip() for item in (updated.active_directives_snapshot or []) if str(item).strip()
        )
        if current_directives != previous_directives:
            replan_reasons.append("投委会指令已更新，需要按新指令重新审视计划表")

        # 2. 检查资金姿态阶段跃迁（如跨入利润保护 >=80%、已达标守盈 >=100%、或回撤防御）
        # V8.1 极简狙击在仓静守：持仓中因未实现浮盈亏轻微波动跨过 normal_accumulation <-> defensive_drawdown 等非达标阈值时，
        # 不唤醒主脑重规划（等平仓结算或触发达标 100% 锁盈铁律后再处理），彻底消除持仓期无效 Token 消耗。
        cur_posture = str(capital_snapshot.get("capital_posture") or "normal_accumulation")
        prev_posture = str(updated.capital_plan.capital_posture or "normal_accumulation")
        has_live_open_plan = any(
            p.status in {"in_position", "tp1_hit"}
            and _find_position(account, p.symbol, p.direction) is not None
            for p in updated.action_plans
        )
        suppress_posture_replan = bool(
            sniper_mode and has_live_open_plan and cur_posture != "goal_achieved"
        )
        if cur_posture != prev_posture and not suppress_posture_replan:
            replan_reasons.append(
                f"资金姿态阶段变化（{prev_posture} -> {cur_posture}，当前盈利进度 {capital_snapshot.get('goal_progress_pct')}%），"
                "重新调整资金缓冲与仓位预算"
            )

        # 3. 逐条检查行动计划状态机（统一本地零 Token 守望触价 -> AI 终审 -> 市价入场 + OKX 原生分批 OCO 保护）
        active_watching_count = 0
        for plan in updated.action_plans:
            plan.last_checked_at = now_utc
            cur_px, bar_low, bar_high = _price_bounds(plan.symbol, snapshot)

            # 预挂 Maker 限价单（order_resting）状态追踪：成交转持仓、过期/失效/未成交作废价/数据前避险自动撤单
            if plan.status == "order_resting":
                pos = _find_position(account, plan.symbol, plan.direction)
                if pos is not None:
                    filled_ord_id = plan.resting_order_id
                    plan.status = "in_position"
                    plan.entry_price = float(getattr(pos, "entry_price", 0) or cur_px or 0) or None
                    plan.entry_quantity = float(getattr(pos, "quantity", 0) or 0) or None
                    plan.entry_time = now_utc
                    plan.current_stop_loss = plan.stop_loss_price
                    plan.resting_order_id = None
                    plan.resting_order_price = None
                    plan.resting_order_quantity = None
                    plan.resting_order_placed_at = None
                    filled_copy = plan.model_copy(deep=True)
                    filled_copy.resting_order_id = filled_ord_id
                    filled_resting_plans.append(filled_copy)
                    changed = True
                else:
                    exp_r = _aware(plan.expires_at)
                    cancel_reason_r: Optional[str] = None
                    new_status_r: Optional[str] = None
                    should_replan_r = False
                    if exp_r is not None and now_utc >= exp_r:
                        cancel_reason_r = f"预挂限价单超过有效期 {exp_r.isoformat()} 自动撤单过期"
                        new_status_r = "expired"
                    elif cur_px is not None and self._is_invalidated(plan, cur_px, bar_low, bar_high):
                        cancel_reason_r = f"行情触及失效价 {plan.invalidation_price}，预挂限价单自动撤单作废"
                        new_status_r = "invalidated"
                        should_replan_r = True
                    elif cur_px is not None and self._is_cancelled_before_fill(plan, cur_px, bar_low, bar_high):
                        cancel_reason_r = f"行情先触及未成交作废价 {plan.cancel_if_price}，挂单机会踏空自动撤单作废"
                        new_status_r = "invalidated"
                        should_replan_r = True
                    elif in_pre_macro_blackout:
                        cancel_reason_r = f"高危宏观数据（{pre_macro_blackout_title}）公布前 15 分钟自动撤除未成交挂单避险"
                        new_status_r = "paused"

                    if cancel_reason_r and new_status_r:
                        if plan.resting_order_id:
                            cancel_order_actions.append({
                                "symbol": plan.symbol,
                                "order_id": str(plan.resting_order_id),
                                "plan_id": plan.plan_id,
                                "reason": cancel_reason_r,
                            })
                        plan.status = new_status_r  # type: ignore[assignment]
                        plan.resting_order_id = None
                        plan.resting_order_price = None
                        plan.resting_order_quantity = None
                        plan.resting_order_placed_at = None
                        plan.status_reason = cancel_reason_r
                        changed = True
                        if new_status_r in {"expired", "invalidated"}:
                            plans_terminal_changed = True
                        if should_replan_r:
                            has_active_primary = any(
                                other.plan_id != plan.plan_id
                                and other.symbol == plan.symbol
                                and other.status in {"order_resting", "in_position", "tp1_hit", "confirming"}
                                for other in updated.action_plans
                            )
                            if not has_active_primary:
                                replan_reasons.append(f"{plan.symbol} {cancel_reason_r}")
                        continue
                    elif (
                        active_pending_order_ids is not None
                        and plan.resting_order_id
                        and str(plan.resting_order_id) in active_pending_order_ids
                        and (
                            sniper_mode
                            or plan.resting_order_placed_at is not None
                            or str(t_cfg_early.get("postConfirmOrderStyle") or "").lower() == "maker_pullback"
                        )
                    ) or (
                        active_pending_order_ids is None
                        and sniper_mode
                        and bool(plan.resting_order_id)
                    ):
                        active_watching_count += 1
                        continue
                    else:
                        plan.status = "watching"
                        plan.resting_order_id = None
                        plan.resting_order_price = None
                        plan.resting_order_quantity = None
                        plan.resting_order_placed_at = None
                        plan.status_reason = "预挂限价单已过期/撤单未成交，恢复零 Token 守望"
                        changed = True

            # 3A. 持仓中计划（in_position / tp1_hit）
            if plan.status in {"in_position", "tp1_hit"}:
                pos = _find_position(account, plan.symbol, plan.direction)
                if pos is None:
                    # 仓位已不存在（交易所止损/TP2 成交或手动平仓）-> 标记完成并进入复盘
                    plan.status = "completed"
                    plan.closed_at = now_utc
                    plan.closed_price = cur_px
                    if plan.entry_price and cur_px and plan.entry_quantity:
                        diff = (cur_px - plan.entry_price) if plan.direction == "long" else (plan.entry_price - cur_px)
                        plan.realized_pnl = round(diff * plan.entry_quantity, 4)
                    plan.status_reason = "检测到对应持仓已平仓，转入闭环交易复盘"
                    closed_plans.append(plan.model_copy(deep=True))
                    replan_reasons.append(f"{plan.symbol} 计划仓位已结束，复盘后评估新计划")
                    changed = True
                    continue

                pos_qty = float(getattr(pos, "quantity", 0) or 0)
                entry_px = float(getattr(pos, "entry_price", 0) or plan.entry_price or 0)
                if entry_px > 0 and not plan.entry_price:
                    plan.entry_price = entry_px
                    changed = True

                pos_raw = getattr(pos, "raw", None) if isinstance(getattr(pos, "raw", None), dict) else {}
                pos_plan = (
                    getattr(pos, "trade_plan", None)
                    if isinstance(getattr(pos, "trade_plan", None), dict)
                    else (pos_raw.get("trade_plan") if isinstance(pos_raw.get("trade_plan"), dict) else {})
                )
                native_split_tp = bool(pos_raw.get("nativeSplitTp") or pos_plan.get("native_split_tp"))
                native_tp1_filled = bool(pos_raw.get("nativeTp1Filled") or pos_plan.get("tp1_natively_filled"))
                native_be_moved = bool(pos_raw.get("breakevenMoved") or pos_plan.get("breakeven_moved"))

                # 若交易所原生分批 TP1 条件单已成交，直接同步计划状态与保本止损，不再发出重复市价减仓指令
                if native_tp1_filled and plan.status == "in_position":
                    plan.status = "tp1_hit"
                    plan.tp1_executed_at = now_utc
                    synced_sl = pos_plan.get("stop_loss_price") or pos_raw.get("stopLossPrice")
                    if native_be_moved and synced_sl:
                        try:
                            plan.current_stop_loss = float(synced_sl)
                            plan.breakeven_moved = True
                        except (TypeError, ValueError):
                            pass
                    plan.status_reason = (
                        f"交易所原生 TP1 条件单已成交"
                        + (f"，余仓止损已自动移至保本价 {plan.current_stop_loss}" if plan.breakeven_moved else "")
                    )
                    changed = True

                entry_dt = _aware(plan.entry_time)
                obs_bar = (getattr(snapshot, "current_bars", None) or {}).get(plan.symbol)
                obs_bar_dt = (
                    _parse_ts_utc(
                        obs_bar.get("timestamp")
                        if isinstance(obs_bar, dict)
                        else getattr(obs_bar, "timestamp", None)
                    )
                    if obs_bar is not None
                    else None
                )
                entry_bar_dt = _parse_ts_utc(pos_plan.get("entry_bar_timestamp"))
                is_pending_fill = str(pos_plan.get("entry_fill_origin") or "") == "pending_order_fill"

                # 防止限价单成交当拍同 K 线 TP1 + 保本互搏（时间倒流防线）：
                # 回测中 _process_pending_orders 在 Bar T 成交后，同拍 _run_playbook_step 仍传入 Bar T-1 作为已收盘信号 K 线；
                # 当仓位刚在本拍成交（entry_dt >= now_utc）或当前观测 K 线早于开仓时刻（obs_bar_dt < entry_dt）时，
                # 严禁用开仓前价格触发 TP1/TP2/TP3、移保本止损、滚仓或结构失效守卫！
                if entry_dt is not None and (
                    entry_dt >= now_utc
                    or (obs_bar_dt is not None and obs_bar_dt < entry_dt)
                ):
                    continue

                # 下一拍回看限价单盘中成交的当根已收盘 K 线（obs_bar_dt == entry_bar_dt）时，
                # 无法证明反向极值（空单 bar_low / 多单 bar_high）发生在限价单成交之后，仅允许用收盘价 cur_px 评估。
                eff_bar_low = bar_low
                eff_bar_high = bar_high
                if (
                    is_pending_fill
                    and obs_bar_dt is not None
                    and (
                        (entry_bar_dt is not None and obs_bar_dt == entry_bar_dt)
                        or (entry_dt is not None and obs_bar_dt == entry_dt)
                    )
                ):
                    eff_bar_low = cur_px
                    eff_bar_high = cur_px

                # 动态 TP2 追踪模式（仅在狙击模式 + 未设 TP3 + 未显式关闭 dynamicTp2Trailing 时启用）
                dynamic_tp2 = bool(
                    sniper_mode
                    and t_cfg_early.get("dynamicTp2Trailing", True)
                    and plan.tp3_price is None
                    and plan.tp2_price is not None
                )
                safety_tp_val = (
                    self._compute_dynamic_safety_tp(plan.direction, entry_px, float(plan.tp2_price))
                    if (dynamic_tp2 and entry_px > 0 and plan.tp2_price is not None)
                    else (plan.tp3_price or plan.tp2_price)
                )

                # 仅当未托管给交易所原生分批 OCO 单时，才由本地轮询兜底触发 TP3/TP2/TP1 市价平仓（回测/影子/小仓位未拆分）
                if not native_split_tp:
                    # 1) 若配置了三梯队止盈（tp3_price），优先检查 TP3 全平，其次 TP2 分批减仓
                    if plan.tp3_price is not None and cur_px is not None:
                        tp3_hit = (
                            (plan.direction == "long" and (eff_bar_high or cur_px) >= plan.tp3_price)
                            or (plan.direction == "short" and (eff_bar_low or cur_px) <= plan.tp3_price)
                        )
                        if tp3_hit:
                            auto_actions.append({
                                "kind": "tp3_full_close",
                                "plan_id": plan.plan_id,
                                "symbol": plan.symbol,
                                "action": "close_long" if plan.direction == "long" else "close_short",
                                "quantity": pos_qty,
                                "trigger_price": plan.tp3_price,
                                "reason": f"触发计划 {plan.scenario_name or plan.plan_id} TP3 终极止盈位 {plan.tp3_price}，自动全平止盈",
                            })
                            continue

                        if plan.tp2_executed_at is None and plan.tp2_price is not None:
                            tp2_hit = (
                                (plan.direction == "long" and (eff_bar_high or cur_px) >= plan.tp2_price)
                                or (plan.direction == "short" and (eff_bar_low or cur_px) <= plan.tp2_price)
                            )
                            if tp2_hit:
                                reduce_qty = pos_qty * float(plan.tp2_close_ratio)
                                lock_sl = plan.current_stop_loss
                                if plan.tp1_price is not None:
                                    if plan.direction == "long":
                                        lock_sl = max(float(lock_sl or 0.0), float(plan.tp1_price))
                                    else:
                                        lock_sl = (
                                            min(float(lock_sl), float(plan.tp1_price))
                                            if lock_sl and float(lock_sl) > 0
                                            else float(plan.tp1_price)
                                        )
                                auto_actions.append({
                                    "kind": "tp2_partial_close",
                                    "plan_id": plan.plan_id,
                                    "symbol": plan.symbol,
                                    "action": "reduce_long" if plan.direction == "long" else "reduce_short",
                                    "close_ratio": float(plan.tp2_close_ratio),
                                    "quantity": reduce_qty,
                                    "trigger_price": plan.tp2_price,
                                    "move_sl_to_breakeven": bool(lock_sl and lock_sl > 0),
                                    "breakeven_sl_price": lock_sl,
                                    "tp2_price": plan.tp3_price,
                                    "reason": (
                                        f"触发计划 {plan.scenario_name or plan.plan_id} TP2 止盈位 {plan.tp2_price}，"
                                        f"自动减仓 {int(plan.tp2_close_ratio * 100)}% 并推进剩余仓位至 TP3 ({plan.tp3_price})"
                                    ),
                                })
                                plan.tp2_executed_at = now_utc
                                if plan.status == "in_position":
                                    plan.status = "tp1_hit"
                                if lock_sl and lock_sl > 0:
                                    plan.current_stop_loss = lock_sl
                                    plan.breakeven_moved = True
                                changed = True
                                continue
                    elif not dynamic_tp2 and plan.tp2_price is not None and cur_px is not None:
                        # 传统两段止盈（非动态模式）：优先检查 TP2（全平）
                        tp2_hit = (
                            (plan.direction == "long" and (eff_bar_high or cur_px) >= plan.tp2_price)
                            or (plan.direction == "short" and (eff_bar_low or cur_px) <= plan.tp2_price)
                        )
                        if tp2_hit:
                            auto_actions.append({
                                "kind": "tp2_full_close",
                                "plan_id": plan.plan_id,
                                "symbol": plan.symbol,
                                "action": "close_long" if plan.direction == "long" else "close_short",
                                "quantity": pos_qty,
                                "trigger_price": plan.tp2_price,
                                "reason": f"触发计划 {plan.scenario_name or plan.plan_id} TP2 止盈位 {plan.tp2_price}，自动全平止盈",
                            })
                            continue

                    # 检查 TP1（分批减仓 + 自动移止损至成本保本价；若滚仓已锁更优利润止损则严禁放松！）
                    if plan.status == "in_position" and plan.tp1_price is not None and cur_px is not None:
                        tp1_hit = (
                            (plan.direction == "long" and (eff_bar_high or cur_px) >= plan.tp1_price)
                            or (plan.direction == "short" and (eff_bar_low or cur_px) <= plan.tp1_price)
                        )
                        if tp1_hit:
                            reduce_qty = pos_qty * float(plan.tp1_close_ratio)
                            breakeven_sl: Optional[float] = None
                            if plan.move_sl_to_breakeven_on_tp1 and entry_px > 0:
                                if plan.direction == "long":
                                    raw_be = round(entry_px * (1.0 + self.BREAKEVEN_FEE_BUFFER_RATIO), 6)
                                    cur_sl_f = float(plan.current_stop_loss or 0.0)
                                    breakeven_sl = max(raw_be, cur_sl_f) if cur_sl_f > 0 else raw_be
                                else:
                                    raw_be = round(entry_px * (1.0 - self.BREAKEVEN_FEE_BUFFER_RATIO), 6)
                                    cur_sl_f = float(plan.current_stop_loss or 0.0)
                                    breakeven_sl = min(raw_be, cur_sl_f) if cur_sl_f > 0 else raw_be
                            # 若同拍已同时触达 TP2 且开启动态 TP2 延展，立刻锁定 TP2 利润地板
                            same_bar_tp2_hit = bool(
                                dynamic_tp2
                                and plan.tp2_price is not None
                                and (
                                    (plan.direction == "long" and (eff_bar_high or cur_px) >= float(plan.tp2_price))
                                    or (plan.direction == "short" and (eff_bar_low or cur_px) <= float(plan.tp2_price))
                                )
                            )
                            if same_bar_tp2_hit and plan.tp2_price is not None:
                                plan.tp2_trailing_activated = True
                                if plan.direction == "long":
                                    tp2_floor = round(float(plan.tp2_price) * 0.994, 6)
                                    if tp2_floor < cur_px * 0.9985:
                                        breakeven_sl = max(breakeven_sl or 0.0, tp2_floor)
                                else:
                                    tp2_floor = round(float(plan.tp2_price) * 1.006, 6)
                                    if tp2_floor > cur_px * 1.0015:
                                        breakeven_sl = (
                                            min(breakeven_sl, tp2_floor)
                                            if breakeven_sl and breakeven_sl > 0
                                            else tp2_floor
                                        )
                            auto_actions.append({
                                "kind": "tp1_partial_close",
                                "plan_id": plan.plan_id,
                                "symbol": plan.symbol,
                                "action": "reduce_long" if plan.direction == "long" else "reduce_short",
                                "close_ratio": float(plan.tp1_close_ratio),
                                "quantity": reduce_qty,
                                "trigger_price": plan.tp1_price,
                                "move_sl_to_breakeven": bool((plan.move_sl_to_breakeven_on_tp1 or same_bar_tp2_hit) and breakeven_sl),
                                "breakeven_sl_price": breakeven_sl,
                                "tp2_price": safety_tp_val,
                                "reason": (
                                    f"触发计划 {plan.scenario_name or plan.plan_id} TP1 止盈位 {plan.tp1_price}，"
                                    f"自动减仓 {int(plan.tp1_close_ratio * 100)}%"
                                    + (f" 并将止损移至保护价 {breakeven_sl}" if breakeven_sl else "")
                                    + ("（已同步锁定 TP2 利润地板，开启尾仓动态追踪）" if same_bar_tp2_hit else "")
                                ),
                            })
                            plan.status = "tp1_hit"
                            plan.tp1_executed_at = now_utc
                            if breakeven_sl:
                                plan.current_stop_loss = breakeven_sl
                                plan.breakeven_moved = True
                            changed = True
                            continue

                # 3A.2 TP1 后 0-Token 动态 TP2 延展：4H 结构追踪止损 + TP2 利润地板 + 1H 右侧衰竭全平（回测与实盘通用）
                if dynamic_tp2 and plan.status == "tp1_hit" and cur_px is not None and entry_px > 0 and plan.tp2_price is not None:
                    # A) 首次触达 TP2 时激活动态利润地板（不直接封顶全平）
                    if not plan.tp2_trailing_activated:
                        tp2_touched = (
                            (plan.direction == "long" and (eff_bar_high or cur_px) >= float(plan.tp2_price))
                            or (plan.direction == "short" and (eff_bar_low or cur_px) <= float(plan.tp2_price))
                        )
                        if tp2_touched:
                            plan.tp2_trailing_activated = True
                            changed = True

                    bars_1h = _extract_closed_ohlcv_bars(plan.symbol, "1h", snapshot, now_utc)
                    ema20_1h = _compute_ema_last([b[3] for b in bars_1h], 20) if bars_1h else None

                    # B) 激活 TP2 地板后，若出现新鲜已收盘 1H 放量长影反转或实体跌/涨破 1H EMA20，立即右侧衰竭全平
                    if plan.tp2_trailing_activated and bars_1h:
                        o1, h1, l1, c1, v1, close_dt1 = bars_1h[-1]
                        tp1_dt = _aware(plan.tp1_executed_at)
                        fresh_after_tp1 = close_dt1 is None or (
                            (tp1_dt is None or close_dt1 > tp1_dt + timedelta(seconds=1))
                            and (entry_dt is None or close_dt1 > entry_dt + timedelta(seconds=1))
                        )
                        if fresh_after_tp1 and (h1 - l1) > 1e-12:
                            total1 = h1 - l1
                            body1 = abs(c1 - o1)
                            upper1 = h1 - max(o1, c1)
                            lower1 = min(o1, c1) - l1
                            vol_win1 = [b[4] for b in bars_1h[-21:-1] if b[4] > 0]
                            vol_ma1 = (sum(vol_win1) / len(vol_win1)) if vol_win1 else 0.0
                            vol_r1 = (v1 / vol_ma1) if (vol_ma1 > 1e-12 and v1 > 0) else 1.0
                            atr_1h_exit = (
                                _compute_atr_last(bars_1h[:-1], 14)
                                or _compute_atr_last(bars_1h, 14)
                                or (c1 * 0.005)
                            )
                            valid_imp1 = (total1 >= 0.90 * atr_1h_exit) or (
                                total1 >= 0.65 * atr_1h_exit and vol_r1 >= 1.3
                            )
                            exit_tag = ""
                            if plan.direction == "long":
                                if valid_imp1 and (upper1 / total1) >= 0.45 and upper1 >= body1 * 1.2:
                                    exit_tag = "1H 长上影滞涨衰竭"
                                elif ema20_1h is not None and c1 < ema20_1h and c1 < o1:
                                    exit_tag = "1H 实体跌破 EMA20"
                            else:
                                if valid_imp1 and (lower1 / total1) >= 0.45 and lower1 >= body1 * 1.2:
                                    exit_tag = "1H 长下影企稳衰竭"
                                elif ema20_1h is not None and c1 > ema20_1h and c1 > o1:
                                    exit_tag = "1H 实体上破 EMA20"
                            if exit_tag:
                                auto_actions.append({
                                    "kind": "tp2_dynamic_exit",
                                    "plan_id": plan.plan_id,
                                    "symbol": plan.symbol,
                                    "action": "close_long" if plan.direction == "long" else "close_short",
                                    "quantity": pos_qty,
                                    "trigger_price": None,
                                    "reason": f"TP2 动态延展右侧衰竭止盈（{exit_tag}, close={c1:.2f}, vol={vol_r1:.2f}x）",
                                })
                                continue

                    # C) 单调棘轮追踪保护止损：4H 趋势呼吸位（近 3 根已收盘 4H 极值 + 4H EMA20 + 0.60×4H ATR，仅价格越过 TP1 延续时推进）+ TP2 利润地板
                    bars_4h = _extract_closed_ohlcv_bars(plan.symbol, "4h", snapshot, now_utc)
                    ema20_4h = _compute_ema_last([b[3] for b in bars_4h], 20) if bars_4h else None
                    atr_1h = _compute_atr_last(bars_1h, 14) if bars_1h else None
                    atr_4h = _compute_atr_last(bars_4h, 14) if bars_4h else None
                    atr_4h_buf = atr_4h if atr_4h is not None else (atr_1h * 2.0 if atr_1h is not None else cur_px * 0.015)

                    extending_past_tp1 = bool(
                        plan.tp2_trailing_activated
                        or plan.tp1_price is None
                        or (cur_px >= float(plan.tp1_price) if plan.direction == "long" else cur_px <= float(plan.tp1_price))
                    )
                    cand_sl: Optional[float] = None
                    if bars_4h and extending_past_tp1:
                        _, _, _, _, _, close_dt4 = bars_4h[-1]
                        fresh_4h = close_dt4 is None or entry_dt is None or close_dt4 > entry_dt + timedelta(seconds=1)
                        if fresh_4h:
                            recent_4h = bars_4h[-3:]
                            if plan.direction == "long":
                                swing_low_4h = min(b[2] for b in recent_4h)
                                struct_ref = min(swing_low_4h, ema20_4h) if ema20_4h is not None else swing_low_4h
                                cand_sl = round(struct_ref - 0.60 * atr_4h_buf, 6)
                            else:
                                swing_high_4h = max(b[1] for b in recent_4h)
                                struct_ref = max(swing_high_4h, ema20_4h) if ema20_4h is not None else swing_high_4h
                                cand_sl = round(struct_ref + 0.60 * atr_4h_buf, 6)

                    if plan.tp2_trailing_activated:
                        tp2_floor = round(float(plan.tp2_price) * (0.994 if plan.direction == "long" else 1.006), 6)
                        if plan.direction == "long":
                            cand_sl = max(cand_sl, tp2_floor) if cand_sl is not None else tp2_floor
                        else:
                            cand_sl = min(cand_sl, tp2_floor) if cand_sl is not None else tp2_floor

                    cur_sl_f = float(plan.current_stop_loss or plan.stop_loss_price or 0.0)
                    sl_improved = False
                    if cand_sl is not None and cand_sl > 0:
                        if plan.direction == "long":
                            sl_improved = cand_sl < cur_px * 0.9985 and (cur_sl_f <= 0 or cand_sl >= cur_sl_f * 1.002)
                        else:
                            sl_improved = cand_sl > cur_px * 1.0015 and (cur_sl_f <= 0 or cand_sl <= cur_sl_f * 0.998)

                    if sl_improved and cand_sl is not None:
                        plan.current_stop_loss = cand_sl
                        plan.breakeven_moved = True
                        plan.last_trailing_sl_bar_ts = now_utc
                        changed = True
                        auto_actions.append({
                            "kind": "trailing_stop_update",
                            "plan_id": plan.plan_id,
                            "symbol": plan.symbol,
                            "action": "update_protection",
                            "direction": plan.direction,
                            "stop_loss_price": cand_sl,
                            "take_profit_price": safety_tp_val,
                            "reason": (
                                f"动态止盈追踪：{'上移' if plan.direction == 'long' else '下移'}保护止损至 {cand_sl:.2f}"
                                + ("（TP2 利润地板已锁）" if plan.tp2_trailing_activated else "（4H 结构追踪）")
                            ),
                        })

                # 3A.5 浮盈滚仓子阶梯监测（仅在 in_position 阶段且严格浮盈时触发，严禁浮亏补仓；进入 TP1 收获阶段后不再滚仓）
                if plan.status == "in_position" and plan.scale_in_steps and cur_px is not None and entry_px > 0 and pos_qty > 0:
                    has_confirming_step = any(st.status == "confirming" for st in plan.scale_in_steps)
                    next_step = next((st for st in plan.scale_in_steps if st.status == "pending"), None)
                    if not has_confirming_step and next_step is not None:
                        lo_px = eff_bar_low if eff_bar_low is not None else cur_px
                        hi_px = eff_bar_high if eff_bar_high is not None else cur_px
                        step_hit = (
                            (plan.direction == "long" and hi_px >= next_step.trigger_price and cur_px >= next_step.trigger_price)
                            or (plan.direction == "short" and lo_px <= next_step.trigger_price and cur_px <= next_step.trigger_price)
                        )
                        if step_hit:
                            # 战略末端衰竭区禁止继续滚仓追尾单
                            ex_lo = updated.strategic_view.exhaustion_zone_low
                            ex_hi = updated.strategic_view.exhaustion_zone_high
                            s_bias = str(updated.strategic_view.bias or "neutral").lower()
                            in_exhaustion = (
                                ex_lo is not None
                                and ex_hi is not None
                                and ex_lo <= cur_px <= ex_hi
                                and ((s_bias == "bearish" and plan.direction == "short") or (s_bias == "bullish" and plan.direction == "long"))
                            )
                            if in_exhaustion:
                                next_step.status = "skipped"
                                next_step.status_reason = f"现价 {cur_px} 已进入战略末端衰竭区 [{ex_lo}, {ex_hi}]，风控禁止滚仓追尾单"
                                changed = True
                            else:
                                profit_pct = (
                                    (cur_px - entry_px) / entry_px * 100.0
                                    if plan.direction == "long"
                                    else (entry_px - cur_px) / entry_px * 100.0
                                )
                                upnl_raw = getattr(pos, "unrealized_pnl", None)
                                upnl_ok = (upnl_raw is None) or (float(upnl_raw) >= 0.0)
                                profit_ok = (
                                    (not next_step.require_floating_profit)
                                    or (profit_pct > 0.0 and profit_pct >= float(next_step.min_floating_profit_pct) and upnl_ok)
                                )
                                if profit_ok:
                                    scale_in_triggers.append({
                                        "plan": plan.model_copy(deep=True),
                                        "step": next_step.model_copy(deep=True),
                                        "current_price": float(cur_px),
                                        "entry_price": float(entry_px),
                                        "position_quantity": float(pos_qty),
                                        "floating_profit_pct": round(float(profit_pct), 4),
                                    })

                # 检查持仓结构失效价（极简狙击模式下严禁盘中 AI 干预持仓，100% 交由交易所硬止损与 TP1/TP2 执行）
                effective_sl = float(plan.current_stop_loss or plan.stop_loss_price or 0.0)
                inv_px = float(plan.invalidation_price or 0.0)
                require_htf_close_guard = bool(t_cfg_early.get("requireCandleCloseForPositionGuard", True))
                if not sniper_mode and cur_px is not None and inv_px > 0 and effective_sl > 0:
                    inv_is_tighter_than_sl = (
                        (plan.direction == "long" and effective_sl < inv_px)
                        or (plan.direction == "short" and inv_px < effective_sl)
                    )
                    if inv_is_tighter_than_sl and self._is_invalidated(plan, cur_px, eff_bar_low, eff_bar_high):
                        inv_dir: Literal["above", "below"] = "below" if plan.direction == "long" else "above"
                        is_pre_tp1 = plan.status == "in_position" and plan.tp1_executed_at is None
                        confirmed_close_px: Optional[float] = None
                        confirmed_tf = "1h"
                        if require_htf_close_guard and is_pre_tp1:
                            has_bars, confirmed_close_px, confirmed_tf = _check_closed_candle_break(
                                plan.symbol,
                                inv_dir,
                                inv_px,
                                snapshot,
                                now_utc,
                                timeframe="1h",
                            )
                            # 只要具备 1H/4H K 线即强制要求收盘实体击穿；若快照无 K 线（如轻量单测），保留 price_cross 上报并由 Coordinator 纵深拦截割肉
                            can_fire_inv_guard = (confirmed_close_px is not None) if has_bars else True
                        else:
                            can_fire_inv_guard = True

                        last_inv_guard = _aware(plan.last_invalidation_guard_at)
                        inv_cooldown_ok = (
                            last_inv_guard is None
                            or (now_utc - last_inv_guard).total_seconds() >= 15 * 60
                        )
                        if can_fire_inv_guard and inv_cooldown_ok:
                            plan.last_invalidation_guard_at = now_utc
                            changed = True
                            trig_kind: Literal["candle_close", "price_cross"] = (
                                "candle_close" if confirmed_close_px is not None else "price_cross"
                            )
                            reason_msg = (
                                f"{plan.symbol} {confirmed_tf.upper()} 已收盘实体({confirmed_close_px})确认击穿计划失效价 {inv_px}（现价 {cur_px}）"
                                if confirmed_close_px is not None
                                else f"{plan.symbol} 持仓期间触及计划失效价 {inv_px}（现价 {cur_px}）"
                            )
                            inv_trig = WakeupTrigger(
                                trigger_id=f"wt_inv_{plan.plan_id}",
                                symbol=plan.symbol,
                                kind=trig_kind,
                                purpose="position_guard",
                                direction=inv_dir,
                                target_price=inv_px,
                                timeframe=confirmed_tf if confirmed_close_px is not None else None,
                                linked_plan_id=plan.plan_id,
                                label=f"持仓触及计划结构失效价 {inv_px}（硬止损 {effective_sl} 前置防线）",
                                note=(
                                    plan.invalidation_reason
                                    or f"价格已确认击穿结构失效位 {inv_px}（现价 {cur_px}），评估是否主动减仓或离场止血"
                                ),
                                status="triggered",
                            )
                            inv_trig.last_triggered_at = now_utc
                            inv_trig.trigger_count = 1
                            inv_trig.triggered_reason = reason_msg
                            position_guard_triggers.append(inv_trig)
                continue

            # 3B. 待触发计划（watching）
            if plan.status != "watching":
                continue

            # 检查是否过期
            exp = _aware(plan.expires_at)
            if exp is not None and now_utc >= exp:
                plan.status = "expired"
                plan.status_reason = f"计划超过有效期 {exp.isoformat()} 自动过期"
                changed = True
                plans_terminal_changed = True
                continue

            if cur_px is None:
                active_watching_count += 1
                continue

            # 检查未入场前是否触及失效价
            if self._is_invalidated(plan, cur_px, bar_low, bar_high):
                plan.status = "invalidated"
                plan.status_reason = f"行情触及计划失效价 {plan.invalidation_price}，原情景作废"
                # 若同标的已有健康的主力挂单/持仓，或在 sniperMode 下同 scenario_group 仍有健康的另一轨 watching 计划（双轨 OCO），不提前触发全表重估
                has_active_primary = any(
                    other.plan_id != plan.plan_id
                    and other.symbol == plan.symbol
                    and (
                        other.status in {"order_resting", "in_position", "tp1_hit", "confirming"}
                        or (
                            sniper_mode
                            and other.scenario_group == plan.scenario_group
                            and other.status == "watching"
                            and not self._is_invalidated(other, cur_px, bar_low, bar_high)
                            and not self._is_cancelled_before_fill(other, cur_px, bar_low, bar_high)
                        )
                    )
                    for other in updated.action_plans
                )
                if not has_active_primary:
                    replan_reasons.append(
                        f"{plan.symbol} 情景「{plan.scenario_name or plan.plan_id}」触发失效价 {plan.invalidation_price}"
                    )
                changed = True
                plans_terminal_changed = True
                continue

            # 检查未入场前是否先触及未成交作废价（如等待反抽做空却先单边砸穿目标区）
            if self._is_cancelled_before_fill(plan, cur_px, bar_low, bar_high):
                plan.status = "invalidated"
                plan.status_reason = f"行情先触及未成交作废价 {plan.cancel_if_price}，挂单机会踏空自动作废"
                has_active_primary = any(
                    other.plan_id != plan.plan_id
                    and other.symbol == plan.symbol
                    and (
                        other.status in {"order_resting", "in_position", "tp1_hit", "confirming"}
                        or (
                            sniper_mode
                            and other.scenario_group == plan.scenario_group
                            and other.status == "watching"
                            and not self._is_invalidated(other, cur_px, bar_low, bar_high)
                            and not self._is_cancelled_before_fill(other, cur_px, bar_low, bar_high)
                        )
                    )
                    for other in updated.action_plans
                )
                if not has_active_primary:
                    replan_reasons.append(
                        f"{plan.symbol} 情景「{plan.scenario_name or plan.plan_id}」先触及未成交作废价 {plan.cancel_if_price}"
                    )
                changed = True
                plans_terminal_changed = True
                continue

            # 若上次入场终审 AI 选择了 wait（暂缓观察等待 K 线收盘/拒绝形态确认），冷却期内零 Token 跳过
            defer_until = _aware(plan.entry_defer_until)
            if defer_until is not None:
                if now_utc < defer_until:
                    active_watching_count += 1
                    continue
                plan.entry_defer_until = None
                changed = True

            # 检查是否触达预设入场点位（且同方向尚无持仓）
            existing_pos = _find_position(account, plan.symbol, plan.direction)
            if sniper_mode:
                if existing_pos is None and not in_pre_macro_blackout:
                    if plan.trigger_type == "pullback_zone":
                        direct_resting_entries.append(plan.model_copy(deep=True))
                        active_watching_count += 1
                        continue
                    elif plan.trigger_type == "zone_rejection":
                        rej_ok, rej_reason = self._evaluate_zone_rejection_entry(plan, snapshot, now_utc)
                        if rej_ok:
                            trig_copy = plan.model_copy(deep=True)
                            trig_copy.status_reason = rej_reason
                            direct_market_entries.append(trig_copy)
                            active_watching_count += 1
                            continue
                    elif plan.trigger_type in {"breakout_above", "breakdown_below"}:
                        brk_ok, brk_reason = self._evaluate_breakout_close_entry(
                            plan, snapshot, now_utc, cur_px, bar_low, bar_high
                        )
                        if brk_ok:
                            trig_copy = plan.model_copy(deep=True)
                            if brk_reason:
                                trig_copy.status_reason = brk_reason
                            direct_market_entries.append(trig_copy)
                            active_watching_count += 1
                            continue
                    elif self._is_entry_triggered(plan, cur_px, bar_low, bar_high):
                        direct_market_entries.append(plan.model_copy(deep=True))
                        active_watching_count += 1
                        continue
            elif existing_pos is None and self._is_entry_triggered(plan, cur_px, bar_low, bar_high):
                entry_triggers.append(plan.model_copy(deep=True))
                active_watching_count += 1
                continue

            active_watching_count += 1

        # 计算在仓硬止损静守状态，供唤醒哨兵过滤与定时复核复用
        in_pos_plans = [p for p in updated.action_plans if p.status in {"in_position", "tp1_hit"}]
        in_pos_symbols = {p.symbol.upper() for p in in_pos_plans if p.symbol}
        tracked_symbols = {
            b.symbol.upper() for b in updated.capital_plan.symbol_budgets if b.symbol
        } or {str(k).upper() for k in (getattr(snapshot, "prices", None) or {}).keys()}
        freeze_in_pos = bool(t_cfg_early.get("freezeTacticalReplanInPosition", True))
        protected_in_pos_symbols = (
            {
                sym
                for sym in in_pos_symbols
                if all(
                    bool(p.current_stop_loss or p.stop_loss_price)
                    for p in in_pos_plans
                    if p.symbol and p.symbol.upper() == sym
                )
            }
            if freeze_in_pos
            else set()
        )
        all_protected_in_position = bool(
            freeze_in_pos
            and in_pos_plans
            and (not tracked_symbols or tracked_symbols.issubset(protected_in_pos_symbols))
            and all(bool(p.current_stop_loss or p.stop_loss_price) for p in in_pos_plans)
        )

        # 3.5 评估 AI / 投委会自设的零 Token 条件唤醒哨兵（破位回抽 / K线收盘确认 / 关键价位 / 定时闹钟）
        try:
            min_sentinel_replan_min = max(
                0,
                min(360, int(t_cfg_early.get("minSentinelReplanMinutesWithWatchingPlan", 90))),
            )
        except (TypeError, ValueError):
            min_sentinel_replan_min = 90
        if updated.wakeup_triggers:
            trig_changed = self._evaluate_wakeup_triggers(
                playbook=updated,
                snapshot=snapshot,
                account=account,
                now_utc=now_utc,
                entry_triggers=entry_triggers,
                entry_trigger_contexts=entry_trigger_contexts,
                fired_wakeup_triggers=fired_wakeup_triggers,
                position_guard_triggers=position_guard_triggers,
                replan_reasons=replan_reasons,
                require_htf_close_for_position_guard=bool(
                    t_cfg_early.get("requireCandleCloseForPositionGuard", True)
                ),
                protected_in_pos_symbols=protected_in_pos_symbols,
                all_protected_in_position=all_protected_in_position,
                min_sentinel_replan_minutes_with_watching=min_sentinel_replan_min,
            )
            if trig_changed:
                changed = True
        if sniper_mode:
            position_guard_triggers = []
            prefill_reviews = []
            prefill_review_contexts = {}

        # 4. 检查重大新闻（带冷却防抖，在仓静守期不因普通资讯打扰持仓）、高危宏观财经日历联动与定时复核
        t_cfg = trader_config if isinstance(trader_config, dict) else {}
        tact_updated_at = _aware(getattr(updated.tactical_view, "updated_at", None)) or _aware(updated.as_of)

        if bool(t_cfg.get("enableMacroCalendarGuard", True)):
            effective_macro_events: List[Dict[str, Any]] = []
            if macro_events is not None:
                effective_macro_events = [dict(ev) for ev in macro_events if isinstance(ev, dict)]
            elif updated.macro_calendar_events:
                effective_macro_events = [e.model_dump(mode="json") for e in updated.macro_calendar_events]

            if effective_macro_events:
                try:
                    pre_review_min = max(5, min(180, int(t_cfg.get("macroPreEventReviewMinutes") or 30)))
                except (TypeError, ValueError):
                    pre_review_min = 30
                try:
                    post_replan_min = max(5, min(90, int(t_cfg.get("macroPostEventReplanMinutes") or 15)))
                except (TypeError, ValueError):
                    post_replan_min = 15

                # 按同国家同时段 slot_key 分组（如 21:30 同时公布非农就业 + 失业率，合并为一次联动触发）
                tier1_slots: Dict[str, List[Dict[str, Any]]] = {}
                for ev in effective_macro_events:
                    if not ev.get("is_tier1_crypto_event"):
                        continue
                    ev_ts = int(ev.get("timestamp") or 0)
                    if ev_ts <= 0:
                        continue
                    s_key = str(ev.get("slot_key") or f"{ev.get('country') or 'US'}:{ev_ts}")
                    tier1_slots.setdefault(s_key, []).append(ev)

                now_ts = now_utc.timestamp()

                for s_key, s_events in sorted(tier1_slots.items(), key=lambda kv: int(kv[1][0].get("timestamp") or 0)):
                    ev_ts = int(s_events[0].get("timestamp") or 0)
                    delta_min = (ev_ts - now_ts) / 60.0
                    titles_preview = "、".join(str(e.get("title") or "") for e in s_events[:2])
                    if len(s_events) > 2:
                        titles_preview += f" 等{len(s_events)}项"

                    # 数据公布后 N 分钟（90 分钟窗口内）：若当前战术计划是在公布前制定的，自动触发一次数据后战术重估（极简狙击在仓保护期静默）
                    if (
                        post_replan_min <= (-delta_min) <= 90.0
                        and not (sniper_mode and all_protected_in_position)
                    ):
                        if s_key not in updated.macro_post_replanned_slots:
                            plan_predates_release = (
                                tact_updated_at is None or tact_updated_at.timestamp() < (ev_ts + 300)
                            )
                            if plan_predates_release:
                                ago_min = max(1, int(round(-delta_min)))
                                replan_reasons.append(
                                    f"高危宏观数据已落地（{titles_preview}，已公布 {ago_min} 分钟），自动触发数据后战术重估"
                                )
                                updated.macro_post_replanned_slots = (updated.macro_post_replanned_slots + [s_key])[-30:]
                                changed = True

        # 独立判断长期战略复核周期、战略核心证伪硬开关 vs 短期战术复核周期
        # P0-A 修复：支持 bullish / bearish 单边证伪及 neutral 震荡战略区间上下沿双边破位证伪，防止战略视图在暴跌/暴涨中长期脑死亡冻结
        strategic_falsified_reason: Optional[str] = None
        extreme_shock_reason: Optional[str] = None
        falsif_px_raw = getattr(updated.strategic_view, "falsification_price", None)
        falsif_px = float(falsif_px_raw) if (falsif_px_raw is not None and float(falsif_px_raw) > 0) else None
        strat_bias = str(getattr(updated.strategic_view, "bias", "neutral") or "neutral").lower()
        primary_syms = [b.symbol for b in updated.capital_plan.symbol_budgets if b.symbol]
        if not primary_syms:
            primary_syms = [str(k).upper() for k in (getattr(snapshot, "prices", None) or {}).keys()]
        if len(primary_syms) == 1:
            f_sym = primary_syms[0]
            f_cur, _, _ = _price_bounds(f_sym, snapshot)
            if f_cur is not None:
                falsified = False
                broken_level: Optional[float] = falsif_px
                if strat_bias == "bearish" and falsif_px is not None:
                    falsified = f_cur >= falsif_px
                elif strat_bias == "bullish" and falsif_px is not None:
                    falsified = f_cur <= falsif_px
                elif strat_bias == "neutral":
                    key_sups = [
                        float(x)
                        for x in (getattr(updated.strategic_view, "key_supports", None) or [])
                        if x is not None and float(x) > 0
                    ]
                    key_ress = [
                        float(x)
                        for x in (getattr(updated.strategic_view, "key_resistances", None) or [])
                        if x is not None and float(x) > 0
                    ]
                    range_mid: Optional[float] = None
                    if key_sups and key_ress:
                        range_mid = (min(key_sups) + max(key_ress)) / 2.0
                    neutral_low: Optional[float] = None
                    neutral_high: Optional[float] = None
                    if falsif_px is not None:
                        cond_text = str(getattr(updated.strategic_view, "falsification_condition", "") or "").lower()
                        if range_mid is not None:
                            if falsif_px <= range_mid:
                                neutral_low = falsif_px
                            else:
                                neutral_high = falsif_px
                        elif key_sups and falsif_px <= max(key_sups):
                            neutral_low = falsif_px
                        elif key_ress and falsif_px >= min(key_ress):
                            neutral_high = falsif_px
                        elif any(tok in cond_text for tok in ("跌破", "下破", "失守", "below", "down")):
                            neutral_low = falsif_px
                        elif any(tok in cond_text for tok in ("突破", "站上", "上破", "above", "up")):
                            neutral_high = falsif_px
                        else:
                            neutral_low = falsif_px
                    if neutral_low is None and key_sups:
                        neutral_low = round(min(key_sups) * 0.99, 6)
                    if neutral_high is None and key_ress:
                        neutral_high = round(max(key_ress) * 1.01, 6)
                    if neutral_low is not None and f_cur <= neutral_low:
                        falsified = True
                        broken_level = neutral_low
                    elif neutral_high is not None and f_cur >= neutral_high:
                        falsified = True
                        broken_level = neutral_high

                last_falsif = _aware(updated.last_falsification_alert_at)
                falsif_cd_ok = last_falsif is None or (now_utc - last_falsif).total_seconds() >= 2 * 3600
                if falsified and falsif_cd_ok:
                    updated.last_falsification_alert_at = now_utc
                    changed = True
                    replan_scope = "strategic"
                    cond_note = updated.strategic_view.falsification_condition or (
                        "震荡战略区间边界被击穿" if strat_bias == "neutral" else "原单边战略前提被击穿"
                    )
                    strategic_falsified_reason = (
                        f"{f_sym} 现价 {f_cur} 触及战略证伪硬开关 {broken_level}（{cond_note}），强制升级全量战略重审"
                    )
                    replan_reasons.append(strategic_falsified_reason)

        strat_updated_at = _aware(getattr(updated.strategic_view, "updated_at", None)) or _aware(updated.as_of)
        next_strat = _aware(updated.next_strategic_review_at)
        if strategic_review_days is not None and strategic_review_days >= 1 and strat_updated_at is not None:
            configured_strat_due = strat_updated_at + timedelta(days=int(strategic_review_days))
            next_strat = configured_strat_due if next_strat is None else min(next_strat, configured_strat_due)
        if (
            next_strat is not None
            and now_utc >= next_strat
            and not (sniper_mode and all_protected_in_position)
        ):
            replan_scope = "strategic"
            replan_reasons.append("到达长期战略周期复核节点（周/日线重估）")

        # P1-1: 在仓静守冻结常规周期性战术重估（in_pos_plans / protected_in_pos_symbols / all_protected_in_position 已于 3.5 前计算）
        # 当所有关注标的均已有在持仓计划（且已具备硬止损/交易所 OCO 保护）时，跳过常规定时战术重估，交由交易所 OCO 安静执行

        next_tact = _aware(updated.next_tactical_review_at)
        t_mode = str(t_cfg.get("tacticalReviewMode") or "interval").strip().lower()
        t_slots = normalize_review_times(t_cfg.get("tacticalReviewTimes"))

        if not all_protected_in_position:
            if t_mode == "fixed_times" and t_slots and tact_updated_at is not None:
                configured_tact_due = compute_next_tactical_review_at(tact_updated_at, t_cfg)
                if now_utc >= configured_tact_due:
                    try:
                        tz_off = int(t_cfg.get("tacticalReviewTimezoneOffsetHours", 8))
                    except (TypeError, ValueError):
                        tz_off = 8
                    local_due = configured_tact_due.astimezone(timezone(timedelta(hours=tz_off)))
                    replan_reasons.append(
                        f"到达每日固定战术复核时刻（UTC+{tz_off} {local_due.strftime('%H:%M')}）"
                    )
            else:
                if tactical_review_hours is not None and tactical_review_hours >= 1 and tact_updated_at is not None:
                    configured_tact_due = tact_updated_at + timedelta(hours=int(tactical_review_hours))
                    next_tact = configured_tact_due if next_tact is None else min(next_tact, configured_tact_due)
                if next_tact is not None and now_utc >= next_tact:
                    replan_reasons.append("到达短期战术计划定时复核节点")

        # 异常波动率紧急中断器（Volatility Shock Interrupt）：
        # 在每日低频基线例会之外，7×24h 零 Token 监控突发剧烈位移；空仓瞬间唤醒抓结构切换，在仓仅极端逆向黑天鹅打破静守。
        # 若本拍已触发入场终审 / TP1-TP2 自动动作 / 滚仓动作，说明计划已正面接住行情，不叠加重规划。
        enable_vol_shock = bool(t_cfg.get("enableVolatilityShockWakeup", True))
        if (
            enable_vol_shock
            and not replan_reasons
            and not entry_triggers
            and not direct_resting_entries
            and not direct_market_entries
            and not auto_actions
            and not scale_in_triggers
        ):
            try:
                vol_atr_mult = max(1.5, min(10.0, float(t_cfg.get("volatilityShockAtrMultiplier") or 2.8)))
            except (TypeError, ValueError):
                vol_atr_mult = 2.8
            try:
                vol_min_pct = max(0.8, min(25.0, float(t_cfg.get("volatilityShockMinMovePct") or 3.0)))
            except (TypeError, ValueError):
                vol_min_pct = 3.0
            try:
                vol_cd_min = max(10, min(720, int(t_cfg.get("volatilityShockCooldownMinutes") or 60)))
            except (TypeError, ValueError):
                vol_cd_min = 60

            last_vol_alert = _aware(updated.last_volatility_shock_alert_at)
            vol_cd_ok = last_vol_alert is None or (now_utc - last_vol_alert).total_seconds() >= vol_cd_min * 60
            pb_as_of_check = _aware(updated.as_of)
            plan_age_sec = (now_utc - pb_as_of_check).total_seconds() if pb_as_of_check is not None else 9999.0

            if vol_cd_ok:
                for sym in sorted(tracked_symbols):
                    sym_in_pos_plans = [p for p in in_pos_plans if p.symbol == sym]
                    sym_protected = bool(
                        freeze_in_pos
                        and sym_in_pos_plans
                        and all(bool(p.current_stop_loss or p.stop_loss_price) for p in sym_in_pos_plans)
                    )
                    sym_pos_side = sym_in_pos_plans[0].direction if sym_in_pos_plans else None
                    shock = _detect_volatility_shock(
                        symbol=sym,
                        snapshot=snapshot,
                        atr_multiplier=vol_atr_mult,
                        min_move_pct=vol_min_pct,
                        in_protected_position=sym_protected,
                        position_side=sym_pos_side,
                    )
                    if shock is None:
                        continue
                    # 非极端黑天鹅且刚制定计划不足 5 分钟时跳过，避免把刚消化过的异动重复唤醒
                    if shock["severity"] != "extreme" and 0 <= plan_age_sec < 300:
                        continue
                    updated.last_volatility_shock_alert_at = now_utc
                    changed = True
                    atr_text = f"，约 {shock['atr_ratio']:.1f}×ATR" if shock["atr_ratio"] > 0 else ""
                    prefix = "极端黑天鹅波动紧急唤醒" if shock["severity"] == "extreme" else "异常波动紧急唤醒"
                    shock_msg = (
                        f"{prefix}：{sym} {shock['timeframe'].upper()} 突发{shock['direction_cn']} "
                        f"{shock['signed_move_pct']:+.2f}%（振幅 {shock['range_pct']:.2f}%{atr_text}，现价 {shock['current_price']}），"
                        "打破定时静默立即重估战术结构"
                    )
                    if shock["severity"] == "extreme":
                        extreme_shock_reason = shock_msg
                    replan_reasons.append(shock_msg)
                    break

        # 突发新资讯即时唤醒（带 30 分钟冷却，在仓静守期间不因普通资讯扰动持仓）
        if has_new_news and not all_protected_in_position and not replan_reasons:
            try:
                news_cd_min = max(10, min(360, int(t_cfg.get("newsShockCooldownMinutes") or 30)))
            except (TypeError, ValueError):
                news_cd_min = 30
            last_news_alert = _aware(updated.last_news_shock_alert_at)
            news_cd_ok = last_news_alert is None or (now_utc - last_news_alert).total_seconds() >= news_cd_min * 60
            if news_cd_ok:
                updated.last_news_shock_alert_at = now_utc
                changed = True
                replan_reasons.append("检测到新的宏观/标的资讯，立即触发应急战术重估")

        # 仅当原本有行动计划、本轮确实有计划刚进入终态且既无活动计划也无生效中的唤醒哨兵时才请求重估；
        # 若 CIO 主动制定了空仓观望计划表或设置了破位回抽哨兵，则尊重守望直到哨兵触发或定时复核！
        has_live_position_plan = any(p.status in {"in_position", "tp1_hit"} for p in updated.action_plans)
        has_active_wakeup_sentinel = any(t.status in {"watching", "armed"} for t in updated.wakeup_triggers)
        if (
            updated.action_plans
            and plans_terminal_changed
            and active_watching_count == 0
            and not has_live_position_plan
            and not has_active_wakeup_sentinel
            and not replan_reasons
        ):
            replan_reasons.append("当前计划表中所有行动计划已失效或过期，需要重新制定")

        # 战术防抖保护：若新计划刚制定不足 N 分钟且仅因普通失效价触发（无平仓复盘/指令变更/证伪/哨兵/定时节点），暂缓重估防连环刷版
        try:
            inv_debounce_min = max(0, min(120, int(t_cfg.get("minInvalidationReplanMinutes", 15))))
        except (TypeError, ValueError):
            inv_debounce_min = 15
        pb_as_of = _aware(updated.as_of)
        if (
            inv_debounce_min > 0
            and replan_reasons
            and replan_scope == "tactical"
            and not closed_plans
            and pb_as_of is not None
            and 0 <= (now_utc - pb_as_of).total_seconds() < inv_debounce_min * 60
            and all(("触发失效价" in r or "未成交作废价" in r or "所有行动计划已失效或过期" in r) for r in replan_reasons)
        ):
            replan_reasons = []

        # 人工主计划锁定（manual_lock）状态机与证伪熔断保护：
        # 锁定期内彻底屏蔽常规周期/资讯/次要哨兵重规划，保留全部执行与 OCO 守望；
        # 一旦触发战略证伪硬开关或极端黑天鹅逆向冲击，按策略执行【撤单暂停告警】或【自动解锁移交主脑重规划】。
        manual_lock_breached = False
        manual_lock_breach_reason: Optional[str] = None
        if bool(getattr(updated, "manual_lock", False)):
            breach_reason = strategic_falsified_reason or extreme_shock_reason
            if breach_reason:
                manual_lock_breached = True
                manual_lock_breach_reason = breach_reason
                updated.manual_lock_breached_at = now_utc
                updated.manual_lock_breach_reason = breach_reason
                changed = True
                # 证伪熔断当拍立即拦截一切过时入场终审与直挂动作，防接飞刀
                entry_triggers = []
                direct_resting_entries = []
                direct_market_entries = []
                entry_trigger_contexts = {}
                breach_policy = str(
                    getattr(updated, "manual_lock_breach_policy", None)
                    or t_cfg.get("manualLockBreachPolicy")
                    or "alert_and_pause"
                ).strip().lower()
                if breach_policy == "auto_handover_planner":
                    updated.manual_lock = False
                    replan_scope = "strategic"
                    replan_reasons = [
                        f"人工锁定主计划触发证伪熔断（{breach_reason}），已自动解锁移交主脑重新规划"
                    ]
                else:
                    replan_reasons = []
            else:
                # 正常锁定期内静默屏蔽所有自动 replan（含定时复核、资讯唤醒、普通哨兵与计划全部终态）
                replan_reasons = []

        return WatcherStepResult(
            updated_playbook=updated,
            playbook_changed=changed,
            auto_actions=auto_actions,
            scale_in_triggers=scale_in_triggers,
            entry_triggers=entry_triggers,
            direct_resting_entries=direct_resting_entries,
            direct_market_entries=direct_market_entries,
            entry_trigger_contexts=entry_trigger_contexts,
            prefill_reviews=prefill_reviews,
            prefill_review_contexts=prefill_review_contexts,
            fired_wakeup_triggers=fired_wakeup_triggers,
            position_guard_triggers=position_guard_triggers,
            cancel_order_actions=cancel_order_actions,
            filled_resting_plans=filled_resting_plans,
            closed_plans=closed_plans,
            needs_replan=bool(replan_reasons),
            replan_scope=replan_scope,
            replan_reasons=replan_reasons,
            manual_lock_breached=manual_lock_breached,
            manual_lock_breach_reason=manual_lock_breach_reason,
        )

    @staticmethod
    def _is_invalidated(
        plan: ActionPlanItem,
        cur_px: float,
        bar_low: Optional[float],
        bar_high: Optional[float],
    ) -> bool:
        lo = bar_low if bar_low is not None else cur_px
        hi = bar_high if bar_high is not None else cur_px
        if plan.direction == "long":
            return lo <= plan.invalidation_price
        return hi >= plan.invalidation_price

    @staticmethod
    def _is_cancelled_before_fill(
        plan: ActionPlanItem,
        cur_px: float,
        bar_low: Optional[float],
        bar_high: Optional[float],
    ) -> bool:
        """检测未成交前行情是否先朝目标方向跑飞触及 cancel_if_price（踏空自动撤单作废）。"""
        cancel_px = getattr(plan, "cancel_if_price", None)
        if cancel_px is None or float(cancel_px) <= 0:
            return False
        c_val = float(cancel_px)
        lo = bar_low if bar_low is not None else cur_px
        hi = bar_high if bar_high is not None else cur_px
        mid = (float(plan.entry_zone_low) + float(plan.entry_zone_high)) / 2.0
        if c_val < mid:
            return lo <= c_val
        if c_val > mid:
            return hi >= c_val
        return False

    @staticmethod
    def _compute_dynamic_safety_tp(direction: str, entry_px: float, tp2_px: float) -> float:
        """计算动态 TP2 追踪模式下的防断网远端兜底止盈（默认向外延展一倍波段目标空间）。"""
        wave = abs(float(tp2_px) - float(entry_px))
        if direction == "long":
            return round(float(tp2_px) + wave, 6)
        return round(max(float(tp2_px) * 0.5, float(tp2_px) - wave), 6)

    @staticmethod
    def _is_entry_triggered(
        plan: ActionPlanItem,
        cur_px: float,
        bar_low: Optional[float],
        bar_high: Optional[float],
    ) -> bool:
        lo = bar_low if bar_low is not None else cur_px
        hi = bar_high if bar_high is not None else cur_px
        if plan.trigger_type == "breakout_above":
            return hi >= plan.entry_zone_low and cur_px >= plan.entry_zone_low
        if plan.trigger_type == "breakdown_below":
            return lo <= plan.entry_zone_high and cur_px <= plan.entry_zone_high
        # pullback_zone / zone_rejection：价格落入 [entry_zone_low, entry_zone_high] 区间（或 Bar 穿过该区间）
        return lo <= plan.entry_zone_high and hi >= plan.entry_zone_low

    @staticmethod
    def _evaluate_zone_rejection_entry(
        plan: ActionPlanItem,
        snapshot: Any,
        now_utc: datetime,
    ) -> tuple[bool, str]:
        """0-Token 1H 右侧受阻/企稳确认触发器：要求价格刺入结构带并收出滞涨长影或吞没反包形态后再开仓。"""
        bars = _extract_closed_ohlcv_bars(plan.symbol, "1h", snapshot, now_utc)
        if not bars:
            return False, ""
        o, h, l, c, v, close_dt = bars[-1]
        prev_bar = bars[-2] if len(bars) >= 2 else None

        # 新鲜度防护：严禁对计划制定前已收盘的历史 K 线重复触发
        created_dt = _aware(plan.created_at)
        if close_dt is not None and created_dt is not None and close_dt <= created_dt + timedelta(seconds=1):
            return False, ""

        # 结构带刺入校验前移（留 0.2% 容差，消除差 $0.20 踏空的悬崖效应）
        zone_lo = float(plan.entry_zone_low) * 0.998
        zone_hi = float(plan.entry_zone_high) * 1.002
        touched_now = (h >= zone_lo and l <= zone_hi)
        touched_prev = bool(prev_bar is not None and prev_bar[1] >= zone_lo and prev_bar[2] <= zone_hi)
        if not (touched_now or touched_prev):
            return False, ""

        total = h - l
        if total <= 1e-12:
            return False, ""

        # 基线 1H ATR（排除当前触发 K 线自身波动干扰；不足时回退或兜底 c * 0.005），全资产自适应波动率
        atr_1h = (
            _compute_atr_last(bars[:-1], 14)
            or _compute_atr_last(bars, 14)
            or (c * 0.005)
        )

        # 剩余空间与止损安全校验（ATR 归一化 + 解开 touched_now 与 chase_dist 死锁）：
        # 当根刺入结构带（touched_now）允许更大拒绝收盘偏离；仅隔拍追单（touched_prev 且 not touched_now）严控距离
        mid_entry = (float(plan.entry_zone_low) + float(plan.entry_zone_high)) / 2.0
        zone_width = max(0.0, float(plan.entry_zone_high) - float(plan.entry_zone_low))
        max_chase_dist = (
            max(zone_width * 0.85, 1.25 * atr_1h)
            if touched_now
            else max(zone_width * 0.45, 0.55 * atr_1h)
        )
        if plan.direction == "short":
            actual_sl_dist = float(plan.stop_loss_price) - c
            if actual_sl_dist <= 0:
                return False, ""
            if c < float(plan.entry_zone_low) - max_chase_dist:
                return False, ""
            if plan.tp1_price is not None:
                orig_tp1_dist = max(0.0, mid_entry - float(plan.tp1_price))
                rem_tp1_dist = c - float(plan.tp1_price)
                if rem_tp1_dist <= 0 or rem_tp1_dist < max(orig_tp1_dist * 0.30, 0.50 * atr_1h):
                    return False, ""
                if (rem_tp1_dist / actual_sl_dist) < 0.55:
                    return False, ""
            if plan.tp2_price is not None:
                rem_tp2_dist = c - float(plan.tp2_price)
                if rem_tp2_dist <= 0 or (rem_tp2_dist / actual_sl_dist) < 1.50:
                    return False, ""
        else:
            actual_sl_dist = c - float(plan.stop_loss_price)
            if actual_sl_dist <= 0:
                return False, ""
            if c > float(plan.entry_zone_high) + max_chase_dist:
                return False, ""
            if plan.tp1_price is not None:
                orig_tp1_dist = max(0.0, float(plan.tp1_price) - mid_entry)
                rem_tp1_dist = float(plan.tp1_price) - c
                if rem_tp1_dist <= 0 or rem_tp1_dist < max(orig_tp1_dist * 0.30, 0.50 * atr_1h):
                    return False, ""
                if (rem_tp1_dist / actual_sl_dist) < 0.55:
                    return False, ""
            if plan.tp2_price is not None:
                rem_tp2_dist = float(plan.tp2_price) - c
                if rem_tp2_dist <= 0 or (rem_tp2_dist / actual_sl_dist) < 1.50:
                    return False, ""

        vol_window = [b[4] for b in bars[-21:-1] if b[4] > 0]
        vol_ma20 = (sum(vol_window) / len(vol_window)) if vol_window else 0.0
        vol_ratio = (v / vol_ma20) if (vol_ma20 > 1e-12 and v > 0) else 1.0
        high_vol = vol_ratio >= 1.3
        # 统一有效动能底线（ATR 归一化，兼容黄金/BTC/ETH 等不同波动率资产）：拒绝缩量弱波动假信号
        valid_bar_impulse = (total >= 0.75 * atr_1h) and (vol_ratio >= 0.90)
        if not valid_bar_impulse:
            return False, ""

        body = abs(c - o)
        upper_wick = h - max(o, c)
        lower_wick = min(o, c) - l
        body_ratio = body / total
        upper_ratio = upper_wick / total
        lower_ratio = lower_wick / total

        wick_thresh = 0.35 if high_vol else 0.45
        wick_to_body_min = 1.0 if high_vol else 1.2
        body_min = 0.28 if high_vol else 0.35

        pattern_tag = ""
        if plan.direction == "short":
            if (
                touched_now
                and upper_ratio >= wick_thresh
                and upper_wick >= body * wick_to_body_min
                and upper_wick >= lower_wick * 1.6
                and not (vol_ratio < 1.15 and c > o)
                and c <= zone_hi
            ):
                pattern_tag = "放量长上影滞涨" if high_vol else "长上影滞涨"
            elif (
                (touched_now or touched_prev)
                and c < o
                and body_ratio >= body_min
                and c <= float(plan.entry_zone_high)
                and (prev_bar is None or c < prev_bar[3])
            ):
                pattern_tag = "放量阴线受阻反包" if high_vol else "阴线受阻反包"
        else:
            if (
                touched_now
                and lower_ratio >= wick_thresh
                and lower_wick >= body * wick_to_body_min
                and lower_wick >= upper_wick * 1.6
                and not (vol_ratio < 1.15 and c < o)
                and c >= zone_lo
            ):
                pattern_tag = "放量长下影企稳" if high_vol else "长下影企稳"
            elif (
                (touched_now or touched_prev)
                and c > o
                and body_ratio >= body_min
                and c >= float(plan.entry_zone_low)
                and (prev_bar is None or c > prev_bar[3])
            ):
                pattern_tag = "放量阳线企稳反包" if high_vol else "阳线企稳反包"

        if not pattern_tag:
            return False, ""
        return True, f"1H 右侧确认（{pattern_tag}, close={c:.2f}, vol={vol_ratio:.2f}x）"

    @classmethod
    def _evaluate_breakout_close_entry(
        cls,
        plan: ActionPlanItem,
        snapshot: Any,
        now_utc: datetime,
        cur_px: float,
        bar_low: Optional[float],
        bar_high: Optional[float],
    ) -> tuple[bool, str]:
        """0-Token 1H 实体收盘突破确认触发器：拒绝长影假突破插针；无历史 K 线时回退兼容基础触价逻辑。"""
        bars = _extract_closed_ohlcv_bars(plan.symbol, "1h", snapshot, now_utc)
        if not bars:
            return cls._is_entry_triggered(plan, cur_px, bar_low, bar_high), ""

        o, h, l, c, v, close_dt = bars[-1]
        created_dt = _aware(plan.created_at)
        if close_dt is not None and created_dt is not None and close_dt <= created_dt + timedelta(seconds=1):
            return False, ""

        total = h - l
        if total <= 1e-12:
            return False, ""
        atr_1h = (
            _compute_atr_last(bars[:-1], 14)
            or _compute_atr_last(bars, 14)
            or (c * 0.005)
        )
        if total < 0.70 * atr_1h:
            return False, ""
        upper_ratio = (h - max(o, c)) / total
        lower_ratio = (min(o, c) - l) / total

        vol_window = [b[4] for b in bars[-21:-1] if b[4] > 0]
        vol_ma20 = (sum(vol_window) / len(vol_window)) if vol_window else 0.0
        vol_ratio = (v / vol_ma20) if (vol_ma20 > 1e-12 and v > 0) else 1.0
        if vol_ma20 > 1e-12 and vol_ratio < 1.10:
            return False, ""

        zone_width = max(0.0, float(plan.entry_zone_high) - float(plan.entry_zone_low))
        max_brk_chase = max(zone_width * 1.5, 2.0 * atr_1h)

        if plan.trigger_type == "breakout_above":
            actual_sl_dist = c - float(plan.stop_loss_price)
            if actual_sl_dist <= 0:
                return False, ""
            if c > float(plan.entry_zone_high) + max_brk_chase:
                return False, ""
            if plan.tp1_price is not None and c >= float(plan.tp1_price):
                return False, ""
            if plan.tp2_price is not None and (float(plan.tp2_price) - c) / actual_sl_dist < 1.40:
                return False, ""
            if (
                c >= float(plan.entry_zone_low)
                and c > o
                and upper_ratio < 0.40
            ):
                return True, f"1H 实体收盘上破确认（close={c:.2f}, vol={vol_ratio:.2f}x）"
            return False, ""

        if plan.trigger_type == "breakdown_below":
            actual_sl_dist = float(plan.stop_loss_price) - c
            if actual_sl_dist <= 0:
                return False, ""
            if c < float(plan.entry_zone_low) - max_brk_chase:
                return False, ""
            if plan.tp1_price is not None and c <= float(plan.tp1_price):
                return False, ""
            if plan.tp2_price is not None and (c - float(plan.tp2_price)) / actual_sl_dist < 1.40:
                return False, ""
            if (
                c <= float(plan.entry_zone_high)
                and c < o
                and lower_ratio < 0.40
            ):
                return True, f"1H 实体收盘下破确认（close={c:.2f}, vol={vol_ratio:.2f}x）"
            return False, ""

        return False, ""

    def _evaluate_wakeup_triggers(
        self,
        *,
        playbook: TradingPlaybook,
        snapshot: Any,
        account: Any,
        now_utc: datetime,
        entry_triggers: List[ActionPlanItem],
        entry_trigger_contexts: Dict[str, str],
        fired_wakeup_triggers: List[WakeupTrigger],
        position_guard_triggers: List[WakeupTrigger],
        replan_reasons: List[str],
        require_htf_close_for_position_guard: bool = True,
        protected_in_pos_symbols: Optional[set[str]] = None,
        all_protected_in_position: bool = False,
        min_sentinel_replan_minutes_with_watching: int = 90,
    ) -> bool:
        """零 Token 评估所有活动唤醒哨兵（含两段式破位回抽状态机）。返回是否有状态变更。"""
        changed = False
        existing_entry_ids = {p.plan_id for p in entry_triggers}
        protected_syms = {s.upper() for s in (protected_in_pos_symbols or set()) if s}
        watching_syms = {
            p.symbol.upper()
            for p in playbook.action_plans
            if p.symbol and p.status in {"watching", "order_resting"}
        }
        pb_as_of = _aware(playbook.as_of)
        pb_age_sec = (now_utc - pb_as_of).total_seconds() if pb_as_of is not None else 999999.0

        for trig in playbook.wakeup_triggers:
            if trig.status not in {"watching", "armed"}:
                continue

            exp = _aware(trig.expires_at)
            if exp is not None and now_utc >= exp:
                trig.status = "expired"
                trig.triggered_reason = f"哨兵超过有效期 {exp.isoformat()} 自动过期"
                changed = True
                continue

            last_fired = _aware(trig.last_triggered_at)
            if last_fired is not None:
                if (now_utc - last_fired).total_seconds() < max(5, int(trig.cooldown_minutes)) * 60:
                    continue

            linked_plan = (
                next((p for p in playbook.action_plans if p.plan_id == trig.linked_plan_id), None)
                if trig.linked_plan_id
                else None
            )

            # P0 修复：当 AI 创建 entry_check 哨兵遗漏 linked_plan_id 时，按同标的自动匹配最近的 watching 计划
            if linked_plan is None and trig.purpose == "entry_check" and trig.symbol:
                trig_sym_upper = str(trig.symbol).upper()
                watching_candidates = [
                    p
                    for p in playbook.action_plans
                    if p.symbol and p.symbol.upper() == trig_sym_upper and p.status == "watching"
                ]
                if len(watching_candidates) == 1:
                    linked_plan = watching_candidates[0]
                elif len(watching_candidates) > 1:
                    ref_px = trig.target_price if trig.target_price is not None else trig.break_level
                    if ref_px is not None:
                        linked_plan = min(
                            watching_candidates,
                            key=lambda p: abs(float(ref_px) - (p.entry_zone_low + p.entry_zone_high) / 2.0),
                        )
                    else:
                        linked_plan = watching_candidates[0]
                if linked_plan is not None:
                    trig.linked_plan_id = linked_plan.plan_id
                    changed = True

            # 入场哨兵所绑定的计划若已成交/已挂单/已终结，自动解除，避免残余哨兵干扰
            if trig.purpose == "entry_check" and linked_plan is not None:
                if linked_plan.status in {
                    "completed",
                    "voided",
                    "expired",
                    "invalidated",
                    "in_position",
                    "tp1_hit",
                    "order_resting",
                }:
                    trig.status = "expired"
                    trig.triggered_reason = f"关联行动计划已进入 {linked_plan.status}，入场哨兵自动解除"
                    changed = True
                    continue

            # 持仓防守哨兵仅在对应标的确实有持仓时才激活检查；若关联计划已完结则自动过期
            if trig.purpose == "position_guard":
                if linked_plan is not None and linked_plan.status in {"completed", "voided", "expired", "invalidated"}:
                    trig.status = "expired"
                    trig.triggered_reason = "关联行动计划已结束，持仓防守哨兵自动解除"
                    changed = True
                    continue
                pref_side = linked_plan.direction if linked_plan is not None else None
                pos = _find_any_position(account, trig.symbol or "", preferred_side=pref_side) if trig.symbol else None
                if pos is None:
                    continue

            trig.last_checked_at = now_utc
            cur_px, bar_low, bar_high = _price_bounds(trig.symbol, snapshot) if trig.symbol else (None, None, None)
            lo = bar_low if bar_low is not None else cur_px
            hi = bar_high if bar_high is not None else cur_px

            fired_detail: Optional[str] = None

            if trig.kind == "scheduled_time":
                wake_dt = _aware(trig.wake_at)
                if wake_dt is not None and now_utc >= wake_dt:
                    fired_detail = f"到达预约唤醒时刻 {wake_dt.strftime('%Y-%m-%d %H:%M')} UTC"

            else:
                # 极简哨兵引擎：price_cross（以及任何历史库中遗留的旧类型哨兵，统一按简单价格线安全触发；
                # 但对 TP1 前的 position_guard 强制要求 1H/4H 已收盘实体击穿确认，禁止盘中毛刺恐慌割肉）
                ref_price = trig.target_price if trig.target_price is not None else trig.break_level
                ref_dir = trig.direction or trig.break_direction
                if cur_px is not None and ref_price is not None and ref_dir in {"above", "below"}:
                    price_crossed = (
                        (ref_dir == "above" and (hi or cur_px) >= ref_price)
                        or (ref_dir == "below" and (lo or cur_px) <= ref_price)
                    )
                    is_pre_tp1_guard = (
                        trig.purpose == "position_guard"
                        and require_htf_close_for_position_guard
                        and (linked_plan is None or (linked_plan.status == "in_position" and linked_plan.tp1_executed_at is None))
                    )
                    if is_pre_tp1_guard:
                        req_tf = trig.timeframe if trig.timeframe in {"1h", "4h"} else "1h"
                        _has_bars, conf_close, used_tf = _check_closed_candle_break(
                            trig.symbol or "",
                            ref_dir,  # type: ignore[arg-type]
                            float(ref_price),
                            snapshot,
                            now_utc,
                            timeframe=req_tf,
                        )
                        if conf_close is not None:
                            trig.kind = "candle_close"
                            trig.timeframe = used_tf
                            fired_detail = (
                                f"{trig.symbol} {used_tf.upper()} 已收盘实体({conf_close})确认"
                                f"{'站上' if ref_dir == 'above' else '跌破'} {ref_price}（现价 {cur_px}）"
                            )
                    elif price_crossed:
                        if ref_dir == "above":
                            fired_detail = f"{trig.symbol} 价格触达/上破 {ref_price}（现价 {cur_px}）"
                        else:
                            fired_detail = f"{trig.symbol} 价格触达/下破 {ref_price}（现价 {cur_px}）"

            if not fired_detail:
                continue

            trig.last_triggered_at = now_utc
            trig.trigger_count = int(trig.trigger_count or 0) + 1
            trig.triggered_reason = fired_detail
            if trig.one_shot:
                trig.status = "triggered"
            else:
                trig.status = "watching"
                trig.armed_at = None
                trig.extreme_after_break = None
            changed = True

            fired_copy = trig.model_copy(deep=True)
            fired_wakeup_triggers.append(fired_copy)
            note_suffix = f"（关注重点：{trig.note}）" if trig.note else ""

            if trig.purpose == "position_guard":
                if not any(
                    existing.linked_plan_id and existing.linked_plan_id == trig.linked_plan_id
                    for existing in position_guard_triggers
                ):
                    position_guard_triggers.append(fired_copy)
            elif trig.purpose == "entry_check":
                if (
                    linked_plan is not None
                    and linked_plan.status == "watching"
                    and _find_position(account, linked_plan.symbol, linked_plan.direction) is None
                ):
                    linked_plan.entry_defer_until = None
                    if linked_plan.plan_id not in existing_entry_ids:
                        entry_triggers.append(linked_plan.model_copy(deep=True))
                        existing_entry_ids.add(linked_plan.plan_id)
                    entry_trigger_contexts[linked_plan.plan_id] = f"{trig.label}：{fired_detail}{note_suffix}"
                else:
                    # P0 防刷版铁律：entry_check 哨兵绝不落入全量 replan 分支！
                    trig.triggered_reason = (
                        f"{fired_detail}（当前无待触发 watching 计划或已有同向持仓，仅消费入场哨兵，不触发重规划）"
                    )
            else:
                trig_sym_upper = str(trig.symbol or "").upper()
                is_protected_symbol = bool(
                    (trig_sym_upper and trig_sym_upper in protected_syms)
                    or (not trig_sym_upper and all_protected_in_position)
                )
                # P0-C 防空仓次要哨兵自毁好计划：当新计划刚制定不足 N 分钟且同标的已有健康 watching/order_resting 主计划时，
                # 屏蔽普通 price_cross replan 哨兵（避免如 v33->v34 刚挂好 1335-1355 空单 1 小时就被破前低哨兵推翻踏空）
                has_active_watching_same_sym = bool(trig_sym_upper and trig_sym_upper in watching_syms)
                within_watching_shield = bool(
                    trig.kind != "scheduled_time"
                    and min_sentinel_replan_minutes_with_watching > 0
                    and has_active_watching_same_sym
                    and 0 <= pb_age_sec < min_sentinel_replan_minutes_with_watching * 60
                )
                if is_protected_symbol:
                    # P0 在仓静守保护：标的已有硬止损保护的在持仓位时，屏蔽常规 AI replan 哨兵（防盘中反复刷版）
                    trig.triggered_reason = (
                        f"{fired_detail}（该标的处于硬止损保护在仓静守期，已屏蔽常规重规划）"
                    )
                elif within_watching_shield:
                    trig.triggered_reason = (
                        f"{fired_detail}（新计划刚制定 {int(pb_age_sec // 60)} 分钟且主计划仍在守望中，防频繁刷版自毁好单）"
                    )
                else:
                    replan_reasons.append(f"AI 唤醒哨兵触发 [{trig.label}]：{fired_detail}{note_suffix}")

        return changed
