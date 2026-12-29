"""计划驱动 CIO 交易 Agent 核心数据模型与资金姿态计算。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import re
from typing import Any, Dict, List, Literal, Optional, Sequence
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from trader.risk_kernel import HardRiskPolicy


CapitalPosture = Literal[
    "normal_accumulation",
    "defensive_drawdown",
    "profit_protection",
    "goal_achieved",
]

ActionPlanStatus = Literal[
    "watching",
    "order_resting",
    "paused",
    "voided",
    "confirming",
    "in_position",
    "tp1_hit",
    "completed",
    "invalidated",
    "expired",
]

ScaleInStepStatus = Literal[
    "pending",
    "confirming",
    "filled",
    "skipped",
    "cancelled",
]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


_HHMM_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def normalize_review_times(raw_times: Optional[Sequence[Any]]) -> List[str]:
    """将 HH:MM 时刻列表标准化、去重并按升序排列。"""
    seen = set()
    parsed: List[tuple[int, int, str]] = []
    for item in raw_times or []:
        m = _HHMM_RE.match(str(item or "").strip())
        if not m:
            continue
        hh, mm = int(m.group(1)), int(m.group(2))
        label = f"{hh:02d}:{mm:02d}"
        if label not in seen:
            seen.add(label)
            parsed.append((hh, mm, label))
    parsed.sort(key=lambda x: (x[0], x[1]))
    return [x[2] for x in parsed[:12]]


def compute_next_tactical_review_at(
    ref_utc: datetime,
    trader_cfg: Optional[Dict[str, Any]] = None,
    *,
    tactical_review_hours: Optional[int] = None,
) -> datetime:
    """计算下一次短期战术复核时间（UTC）。

    - tacticalReviewMode == "fixed_times" 且配置了有效 HH:MM 时刻列表时，
      按指定时区偏移（默认 UTC+8 北京时间）返回严格晚于 ref_utc 的最近一个固定时刻；
    - 否则按固定间隔小时（tacticalReviewHours）顺延。
    """
    if ref_utc.tzinfo is None:
        ref = ref_utc.replace(tzinfo=timezone.utc)
    else:
        ref = ref_utc.astimezone(timezone.utc)

    cfg = trader_cfg if isinstance(trader_cfg, dict) else {}
    mode = str(cfg.get("tacticalReviewMode") or "interval").strip().lower()
    slots = normalize_review_times(cfg.get("tacticalReviewTimes"))

    if mode == "fixed_times" and slots:
        try:
            tz_offset = int(cfg.get("tacticalReviewTimezoneOffsetHours", 8))
        except (TypeError, ValueError):
            tz_offset = 8
        tz_offset = max(-12, min(14, tz_offset))
        local_tz = timezone(timedelta(hours=tz_offset))
        ref_local = ref.astimezone(local_tz)

        candidates: List[datetime] = []
        for day_delta in (0, 1):
            base_day = (ref_local + timedelta(days=day_delta)).date()
            for slot in slots:
                hh, mm = int(slot[:2]), int(slot[3:])
                cand = datetime(
                    base_day.year, base_day.month, base_day.day, hh, mm, 0, tzinfo=local_tz
                )
                if cand > ref_local:
                    candidates.append(cand)
        if candidates:
            return min(candidates).astimezone(timezone.utc)

    hours = tactical_review_hours
    if hours is None:
        try:
            hours = int(cfg.get("tacticalReviewHours") or 12)
        except (TypeError, ValueError):
            hours = 12
    return ref + timedelta(hours=max(1, int(hours)))


_WAKEUP_TF_SECONDS: Dict[str, int] = {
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


def compute_next_candle_close_utc(ref_utc: datetime, timeframe: str = "1h") -> datetime:
    """计算指定 K 线周期（如 15m / 1h / 4h）当前正在走的那根 K 线收盘时刻（UTC）。"""
    ref = ref_utc.replace(tzinfo=timezone.utc) if ref_utc.tzinfo is None else ref_utc.astimezone(timezone.utc)
    tf_key = str(timeframe or "1h").strip().lower()
    sec = _WAKEUP_TF_SECONDS.get(tf_key, 3600)
    next_slot_ts = ((int(ref.timestamp()) // sec) + 1) * sec
    return datetime.fromtimestamp(next_slot_ts, tz=timezone.utc)


def _dec(value: Any, default: str = "0") -> Decimal:
    if value is None or value == "":
        return Decimal(default)
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def compute_capital_snapshot(
    account: Any,
    strategy_config: Optional[Dict[str, Any]] = None,
    policy: Optional[HardRiskPolicy] = None,
    *,
    previous_posture: Optional[str] = None,
) -> Dict[str, Any]:
    """确定性计算当前可用资金、目标盈利进度与资金姿态阶段。"""
    cfg = strategy_config or {}
    pol = policy or HardRiskPolicy.from_strategy_config(cfg)

    initial_capital = _dec(cfg.get("initialCapital"), "1000")
    if initial_capital <= 0:
        initial_capital = Decimal("1000")

    equity = _dec(getattr(account, "equity", initial_capital), str(initial_capital))
    available = _dec(getattr(account, "balance", equity), str(equity))
    peak_equity = _dec(getattr(account, "peak_equity", equity), str(equity))
    if peak_equity < equity:
        peak_equity = equity
    raw_realized_peak = getattr(account, "peak_realized_equity", None)
    peak_for_dd = (
        _dec(raw_realized_peak, str(equity))
        if raw_realized_peak is not None
        else peak_equity
    )

    positions = list(account.get_all_positions() or []) if hasattr(account, "get_all_positions") else []
    margin_used = sum(
        (_dec(getattr(p, "margin_used", 0)) for p in positions),
        Decimal("0"),
    )
    margin_usage_pct = (margin_used / equity * Decimal("100")) if equity > 0 else Decimal("0")
    drawdown_pct = (
        max(Decimal("0"), (peak_for_dd - equity) / peak_for_dd * Decimal("100"))
        if peak_for_dd > 0 else Decimal("0")
    )

    target_cfg = cfg.get("targetProfit") if isinstance(cfg.get("targetProfit"), dict) else {}
    target_type = str(target_cfg.get("type") or "percentage").lower()
    target_val = _dec(target_cfg.get("value"), "10")
    if target_type == "fixed":
        target_profit_usdt = max(Decimal("0"), target_val)
        target_profit_pct = (target_profit_usdt / initial_capital * Decimal("100")) if initial_capital > 0 else Decimal("0")
    else:
        target_profit_pct = max(Decimal("0"), target_val)
        target_profit_usdt = initial_capital * target_profit_pct / Decimal("100")

    current_profit_usdt = equity - initial_capital
    goal_progress_pct = (
        (current_profit_usdt / target_profit_usdt * Decimal("100"))
        if target_profit_usdt > 0 else Decimal("0")
    )
    remaining_profit_usdt = max(Decimal("0"), target_profit_usdt - current_profit_usdt)

    # 四阶段资金姿态判定（V8.1 引入迟滞带 Hysteresis，防止持仓浮盈亏在临界线附近每小时来回抖动触发无效重规划）：
    # - defensive_drawdown：进入阈值 >= 50% × max_dd，退出阈值 < 35% × max_dd
    # - profit_protection：进入阈值 >= 80%，退出阈值 < 75%
    prev_pos_norm = str(previous_posture or "").strip().lower()
    dd_enter_threshold = pol.max_drawdown_pct * Decimal("0.5")
    dd_exit_threshold = pol.max_drawdown_pct * Decimal("0.35")
    in_defensive_dd = bool(
        pol.max_drawdown_pct > 0
        and (
            drawdown_pct >= dd_enter_threshold
            or (prev_pos_norm == "defensive_drawdown" and drawdown_pct >= dd_exit_threshold)
        )
    )
    in_profit_prot = bool(
        target_profit_usdt > 0
        and (
            goal_progress_pct >= Decimal("80")
            or (prev_pos_norm == "profit_protection" and goal_progress_pct >= Decimal("75"))
        )
    )

    if in_defensive_dd:
        posture: CapitalPosture = "defensive_drawdown"
        risk_mult = Decimal("0.5")
        default_reserve = Decimal("60")
    elif target_profit_usdt > 0 and goal_progress_pct >= Decimal("100"):
        posture = "goal_achieved"
        risk_mult = Decimal("0.35")
        default_reserve = Decimal("75")
    elif in_profit_prot:
        posture = "profit_protection"
        risk_mult = Decimal("0.6")
        default_reserve = Decimal("55")
    else:
        posture = "normal_accumulation"
        risk_mult = Decimal("1.0")
        default_reserve = Decimal("40")

    base_risk_ref = pol.max_risk_per_trade_pct if pol.max_risk_per_trade_pct is not None else Decimal("2.0")
    recommended_risk_pct = (base_risk_ref * risk_mult).quantize(Decimal("0.01"))
    if recommended_risk_pct < Decimal("0.1"):
        recommended_risk_pct = min(base_risk_ref, Decimal("0.1"))

    max_policy_margin = equity * pol.max_margin_usage_pct / Decimal("100")
    remaining_policy_margin = max(Decimal("0"), max_policy_margin - margin_used)
    recommended_deployable = min(
        available * (Decimal("100") - default_reserve) / Decimal("100"),
        remaining_policy_margin,
    )

    rec_deploy_f = round(float(max(Decimal("0"), recommended_deployable)), 2)
    equity_f = round(float(equity), 2)
    init_cap_f = round(float(initial_capital), 2)
    target_profit_f = round(float(target_profit_usdt), 2)
    current_profit_f = round(float(current_profit_usdt), 2)
    remaining_profit_f = round(float(remaining_profit_usdt), 2)
    progress_f = round(float(goal_progress_pct), 2)

    # 棘轮利润防火墙 vs 战斗盘双账本（里程碑越高，单向锁定越厚的本金与安全垫）
    base_reserve_usdt = equity_f * float(default_reserve) / 100.0
    if posture == "goal_achieved" or progress_f >= 100.0:
        firewall_locked_f = round(min(equity_f, max(init_cap_f, base_reserve_usdt)), 2)
    elif posture == "profit_protection" or progress_f >= 80.0:
        firewall_locked_f = round(min(equity_f, max(init_cap_f * 0.85, base_reserve_usdt)), 2)
    elif progress_f >= 50.0:
        firewall_locked_f = round(min(equity_f, max(init_cap_f * 0.60, base_reserve_usdt)), 2)
    else:
        firewall_locked_f = round(min(equity_f, max(0.0, base_reserve_usdt)), 2)
    combat_capital_f = round(max(0.0, equity_f - firewall_locked_f), 2)

    goal_roadmap = build_goal_roadmap(
        equity_usdt=equity_f,
        target_profit_usdt=target_profit_f,
        current_profit_usdt=current_profit_f,
        goal_progress_pct=progress_f,
        remaining_profit_usdt=remaining_profit_f,
        posture=posture,
        recommended_deployable_margin_usdt=rec_deploy_f,
        policy=pol,
        trading_style=str(cfg.get("tradingStyle") or "balanced").lower(),
    )

    return {
        "initial_capital_usdt": round(float(initial_capital), 2),
        "current_equity_usdt": equity_f,
        "available_balance_usdt": round(float(available), 2),
        "margin_used_usdt": round(float(margin_used), 2),
        "margin_usage_pct": round(float(margin_usage_pct), 2),
        "peak_equity_usdt": round(float(peak_equity), 2),
        "drawdown_pct": round(float(drawdown_pct), 2),
        "target_profit_usdt": target_profit_f,
        "target_profit_pct": round(float(target_profit_pct), 2),
        "current_profit_usdt": current_profit_f,
        "goal_progress_pct": progress_f,
        "remaining_profit_usdt": remaining_profit_f,
        "capital_posture": posture,
        "recommended_cash_reserve_pct": float(default_reserve),
        "recommended_max_single_trade_risk_pct": float(recommended_risk_pct),
        "recommended_deployable_margin_usdt": rec_deploy_f,
        "firewall_locked_usdt": firewall_locked_f,
        "combat_capital_usdt": combat_capital_f,
        "goal_roadmap": goal_roadmap,
    }


def build_goal_roadmap(
    *,
    equity_usdt: float,
    target_profit_usdt: float,
    current_profit_usdt: float,
    goal_progress_pct: float,
    remaining_profit_usdt: float,
    posture: CapitalPosture,
    recommended_deployable_margin_usdt: float,
    policy: HardRiskPolicy,
    trading_style: str = "balanced",
) -> Dict[str, Any]:
    """将目标盈利确定性拆解为分阶段里程碑、单笔波段目标贡献及授权范围内的仓位/杠杆区间。"""
    import math

    min_lev = float(policy.min_leverage)
    max_lev = float(policy.max_leverage)
    max_margin_cap = round(max(0.0, equity_usdt * float(policy.max_margin_usage_pct) / 100.0), 2)
    rec_deploy = max(0.0, float(recommended_deployable_margin_usdt))

    if posture == "defensive_drawdown":
        stage = "drawdown_recovery"
        stage_label = "回撤修复期"
        next_ms_pct = 25.0 if goal_progress_pct < 25.0 else (60.0 if goal_progress_pct < 60.0 else 100.0)
        margin_low_ratio, margin_high_ratio = 0.30, 0.55
        lev_low = min_lev
        lev_high = max(min_lev, round(min(max_lev, max(1.5, max_lev * 0.45)), 1))
        guidance = "当前处于回撤防御阶段，降低出手频率，只等 4H 级极高确定性结构单稳步修复净值，严禁频繁交易搏翻本。"
    elif posture == "goal_achieved" or (target_profit_usdt > 0 and goal_progress_pct >= 100.0):
        stage = "goal_achieved"
        stage_label = "已达标守盈期 (≥100%)"
        next_ms_pct = 100.0
        margin_low_ratio, margin_high_ratio = 0.20, 0.45
        lev_low = min_lev
        lev_high = max(min_lev, round(min(max_lev, max(1.5, max_lev * 0.4)), 1))
        guidance = "盈利目标已达成，以锁住利润与高现金留存为绝对优先，大幅减少出手，仅极高赔率顺势机会可轻仓参与。"
    elif posture == "profit_protection" or (target_profit_usdt > 0 and goal_progress_pct >= 80.0):
        stage = "sprint_lock"
        stage_label = "临门锁盈冲刺期 (80-100%)"
        next_ms_pct = 100.0
        margin_low_ratio, margin_high_ratio = 0.35, 0.65
        lev_low = min_lev
        lev_high = max(min_lev, round(min(max_lev, max(1.5, max_lev * 0.5)), 1))
        guidance = (
            f"距离达成目标仅剩 {remaining_profit_usdt:.2f} USDT，聚焦 1-2 笔高胜率确定性单精准锁定剩余目标，"
            "主动降杠杆收口，严防频繁折腾导致利润回吐。"
        )
    elif goal_progress_pct >= 60.0:
        stage = "steady_push"
        stage_label = "稳健推进期 (60-80%)"
        next_ms_pct = 80.0
        margin_low_ratio, margin_high_ratio = 0.55, 0.85
        lev_low = max(min_lev, round(min(max_lev, 2.0), 1)) if max_lev > 1.0 else 1.0
        lev_high = max(lev_low, round(min(max_lev, max(2.0, max_lev * 0.70)), 1))
        guidance = "目标已完成超六成，坚持低频高赔率主波段（TP1 减 30%-40% 移保本，剩余仓位吃足 4H/1D 级 TP2 大结构），稳步迈入 80% 保护区。"
    elif goal_progress_pct >= 25.0:
        stage = "acceleration"
        stage_label = "主趋势推进期 (25-60%)"
        next_ms_pct = 60.0
        margin_low_ratio, margin_high_ratio = 0.65, 1.00
        lev_low = max(min_lev, round(min(max_lev, 2.0 if trading_style != "aggressive" else 2.5), 1)) if max_lev > 1.0 else 1.0
        lev_high = max(lev_low, round(min(max_lev, max(2.5, max_lev * 0.85)), 1))
        guidance = "已建立首批利润安全垫，宁缺毋滥，精选 2-3 个 4H/1D 级别大波段顺势吃足主升/主跌段，杜绝频繁短线刷单。"
    else:
        stage = "foundation"
        stage_label = "筑底安全垫期 (0-25%)"
        next_ms_pct = 25.0
        margin_low_ratio, margin_high_ratio = 0.55, 0.90
        lev_low = max(min_lev, round(min(max_lev, 2.0), 1)) if max_lev > 1.0 else 1.0
        lev_high = max(lev_low, round(min(max_lev, max(2.0, max_lev * 0.70)), 1))
        guidance = (
            "坚持低频狙击：本阶段精选 1-2 笔 4H/1D 级别高赔率大波段（R:R≥2.5:1，TP1 锁安全垫移保本、TP2 对齐大结构位）"
            "冲向 25% 里程碑；严禁把目标拆碎成十几/二十几笔短线频繁交易。"
        )

    next_ms_profit = round(target_profit_usdt * next_ms_pct / 100.0, 2) if target_profit_usdt > 0 else 0.0
    rem_to_next_ms = round(max(0.0, next_ms_profit - current_profit_usdt), 2) if target_profit_usdt > 0 else 0.0
    rem_return_pct = round((remaining_profit_usdt / equity_usdt * 100.0), 2) if equity_usdt > 0 else 0.0

    # 使用账户完整授权保证金容量（而非扣减已开仓后的残余保证金），避免持仓期间把波段路线图畸变拆碎
    full_cap_margin = max(rec_deploy, max_margin_cap)
    rec_margin_low = round(rec_deploy * margin_low_ratio, 2)
    rec_margin_high = round(rec_deploy * margin_high_ratio, 2)
    full_notional = full_cap_margin * max(1.0, (lev_low + lev_high) / 2.0)

    # 按低频复利大波段（总规划严格收敛在 1~8 个核心主波段，拒绝 15~25 波高频刷单）测算
    if remaining_profit_usdt <= 0:
        planned_waves = 0
        target_profit_per_wave = 0.0
    elif stage == "sprint_lock":
        planned_waves = 1 if rem_return_pct <= 18.0 else 2
        target_profit_per_wave = round(remaining_profit_usdt / planned_waves, 2)
    else:
        if rem_return_pct <= 15.0:
            base_waves = 2
        elif rem_return_pct <= 35.0:
            base_waves = 3
        elif rem_return_pct <= 65.0:
            base_waves = 4
        elif rem_return_pct <= 110.0:
            base_waves = 6
        else:
            base_waves = 8
        # 保守 1x 风格适当放宽 1-2 波，仍严格不超过 8 个核心主波段
        if max_lev <= 1.0 and rem_return_pct > 30.0:
            base_waves = min(8, base_waves + 1)
        elif trading_style in {"aggressive", "ultra_aggressive"} and base_waves >= 4:
            base_waves = max(3, base_waves - 1)
        planned_waves = max(1, min(8, int(base_waves)))
        # 考虑复利效应：首波合理盈利目标既参考均值，也不脱离当前账户大波段（8%~12% 价格空间）能力
        avg_wave = remaining_profit_usdt / planned_waves
        big_swing_cap = full_notional * 0.12 if full_notional > 0 else avg_wave
        target_profit_per_wave = round(min(avg_wave, max(avg_wave * 0.65, big_swing_cap)), 2)

    return {
        "stage": stage,
        "stage_label": stage_label,
        "next_milestone_pct": next_ms_pct,
        "next_milestone_profit_usdt": next_ms_profit,
        "remaining_to_next_milestone_usdt": rem_to_next_ms,
        "remaining_return_needed_pct": rem_return_pct,
        "authorized_max_margin_usdt": max_margin_cap,
        "authorized_max_notional_usdt": round(max_margin_cap * max_lev, 2),
        "target_margin_range_usdt": [rec_margin_low, rec_margin_high],
        "target_leverage_range": [round(lev_low, 1), round(lev_high, 1)],
        "planned_waves_to_goal": planned_waves,
        "target_profit_per_wave_usdt": target_profit_per_wave,
        "stage_guidance": guidance,
    }


class SymbolCapitalBudget(BaseModel):
    model_config = ConfigDict(extra="ignore")

    symbol: str
    max_margin_usdt: float = Field(ge=0.0)
    max_risk_pct: float = Field(gt=0.0, le=50.0)
    priority_note: str = ""

    @field_validator("symbol", mode="before")
    @classmethod
    def _norm_sym(cls, v: Any) -> str:
        return str(v or "").strip().upper()


class CapitalAllocationPlan(BaseModel):
    """CIO 显式资金配置与盈利目标进度规划。"""

    model_config = ConfigDict(extra="ignore")

    initial_capital_usdt: float = 1000.0
    current_equity_usdt: float = 1000.0
    available_balance_usdt: float = 1000.0
    margin_used_usdt: float = 0.0
    drawdown_pct: float = 0.0
    target_profit_usdt: float = 100.0
    target_profit_pct: float = 10.0
    current_profit_usdt: float = 0.0
    goal_progress_pct: float = 0.0
    remaining_profit_usdt: float = 100.0
    capital_posture: CapitalPosture = "normal_accumulation"
    cash_reserve_pct: float = Field(default=40.0, ge=0.0, le=95.0)
    deployable_margin_usdt: float = Field(default=0.0, ge=0.0)
    max_single_trade_risk_pct: float = Field(default=0.5, gt=0.0, le=50.0)
    symbol_budgets: List[SymbolCapitalBudget] = Field(default_factory=list)
    goal_strategy_note: str = ""
    goal_stage: str = "foundation"
    goal_stage_label: str = ""
    next_milestone_pct: float = 25.0
    next_milestone_profit_usdt: float = 0.0
    remaining_to_next_milestone_usdt: float = 0.0
    planned_waves_to_goal: int = 0
    target_profit_per_wave_usdt: float = 0.0
    goal_roadmap_note: str = ""
    firewall_locked_usdt: float = 0.0
    combat_capital_usdt: float = 0.0


class StrategicPhaseItem(BaseModel):
    """多阶段路径推演节点（如 N 型结构：阶段1 超卖诱多抽针 -> 阶段2 深熊主跌出清 -> 阶段3 共振筑底反转）。"""

    model_config = ConfigDict(extra="ignore")

    phase_name: str
    time_window: str = ""
    catalysts: List[str] = Field(default_factory=list)
    price_zone: str = ""
    crowd_psychology: str = ""
    tactical_posture: str = ""


class StrategicScenarioBranch(BaseModel):
    """概率权重剧本分支（主剧本 / 次剧本 / 小概率证伪剧本）。"""

    model_config = ConfigDict(extra="ignore")

    name: str
    role: Literal["primary", "secondary", "falsification"] = "primary"
    probability_pct: float = Field(default=50.0, ge=0.0, le=100.0)
    path_summary: str = ""
    key_zone: str = ""
    action_response: str = ""


class StrategicHorizonView(BaseModel):
    """长期战略层研判（周线 / 日线视角 + 四大底层驱动 + 分阶段剧本树与证伪硬开关）。"""

    model_config = ConfigDict(extra="ignore")

    horizon: str = "1w-1M"
    bias: Literal["bullish", "bearish", "neutral"] = "neutral"
    report_md: str = ""
    structure_archetype: str = ""
    macro_narrative: str = ""
    fundamental_drivers: Dict[str, str] = Field(default_factory=dict)
    phases: List[StrategicPhaseItem] = Field(default_factory=list)
    scenarios: List[StrategicScenarioBranch] = Field(default_factory=list)
    falsification_price: Optional[float] = Field(default=None, gt=0.0)
    falsification_condition: str = ""
    exhaustion_zone_low: Optional[float] = Field(default=None, gt=0.0)
    exhaustion_zone_high: Optional[float] = Field(default=None, gt=0.0)
    reversal_triggers: List[str] = Field(default_factory=list)
    reversal_min_confluence: int = Field(default=2, ge=1, le=5)
    key_supports: List[float] = Field(default_factory=list)
    key_resistances: List[float] = Field(default_factory=list)
    target_range: str = ""
    positioning_bias: str = ""
    updated_at: datetime = Field(default_factory=utc_now)
    next_review_at: Optional[datetime] = None


class NewsReference(BaseModel):
    """CIO 制定/修订计划前实时联网检索到的参考资讯条目。"""

    model_config = ConfigDict(extra="ignore")

    title: str
    source: str = ""
    published_at: str = ""
    url: str = ""
    summary: str = ""
    category: str = "crypto"


class MacroCalendarEvent(BaseModel):
    """结构化高危宏观财经日历条目（非农/CPI/PCE/FOMC/失业率等）。"""

    model_config = ConfigDict(extra="ignore")

    event_id: str = ""
    slot_key: str = ""
    title: str
    country: str = "US"
    country_cn: str = ""
    importance: int = Field(default=3, ge=1, le=3)
    is_tier1_crypto_event: bool = False
    timestamp: int = 0
    release_time_utc: str = ""
    release_time_bj: str = ""
    actual: str = ""
    forecast: str = ""
    previous: str = ""
    foresight: str = ""
    source: str = ""

    @model_validator(mode="after")
    def _sync_country_cn(self) -> "MacroCalendarEvent":
        mapping = {"US": "美国", "CN": "中国", "JP": "日本", "EU": "欧元区", "UK": "英国", "GB": "英国"}
        code = str(self.country or "US").strip().upper()
        if code == "GB":
            code = "UK"
        self.country = code
        expected_cn = mapping.get(code, "")
        if expected_cn and (not self.country_cn or (code != "US" and self.country_cn == "美国")):
            self.country_cn = expected_cn
        elif not self.country_cn:
            self.country_cn = "美国"
        return self


class TacticalHorizonView(BaseModel):
    """短期战术层研判（4H / 1D 视角）。"""

    model_config = ConfigDict(extra="ignore")

    horizon: str = "1d-3d"
    regime: Literal["trend", "range", "transition"] = "range"
    report_md: str = ""
    summary: str = ""
    liquidity_zones: List[str] = Field(default_factory=list)
    key_catalysts: List[str] = Field(default_factory=list)
    invalidation_narrative: str = ""
    updated_at: datetime = Field(default_factory=utc_now)


class ScaleInStep(BaseModel):
    """浮盈滚仓（倒金字塔加仓）子阶梯。

    铁律：
    1. 仅在主仓位处于严格浮盈状态（绝不浮亏补仓）且价格触达顺势破位加速位时触发；
    2. 严格倒金字塔递减（相对首仓张数比例 size_ratio_to_initial <= 1.0）；
    3. 加仓后代码级强制校验合并总仓位的新硬止损不劣于新加权均价（零本金风险滚仓）。
    """

    model_config = ConfigDict(extra="ignore")

    step_id: str = Field(default_factory=lambda: f"si_{uuid4().hex[:8]}")
    step_index: int = Field(default=1, ge=1, le=3)
    trigger_price: float = Field(gt=0.0)
    size_ratio_to_initial: float = Field(default=0.75, gt=0.05, le=1.0)
    trailing_stop_loss_price: Optional[float] = Field(default=None, gt=0.0)
    require_floating_profit: bool = True
    min_floating_profit_pct: float = Field(default=1.0, ge=0.0, le=50.0)
    require_confirmation: bool = False
    note: str = ""

    # 运行态跟踪字段
    status: ScaleInStepStatus = "pending"
    triggered_at: Optional[datetime] = None
    filled_at: Optional[datetime] = None
    fill_price: Optional[float] = None
    fill_quantity: Optional[float] = None
    applied_stop_loss: Optional[float] = None
    status_reason: Optional[str] = None


class ActionPlanItem(BaseModel):
    """可执行行动计划条目（支持多情景互斥 + 浮盈滚仓 + TP1/TP2/TP3 分层止盈 + 失效作废）。"""

    model_config = ConfigDict(extra="ignore")

    plan_id: str = Field(default_factory=lambda: f"pl_{uuid4().hex[:10]}")
    symbol: str
    scenario_group: str = ""
    scenario_name: str = ""
    direction: Literal["long", "short"]
    trigger_type: Literal["pullback_zone", "zone_rejection", "breakout_above", "breakdown_below"] = "pullback_zone"
    entry_zone_low: float = Field(gt=0.0)
    entry_zone_high: float = Field(gt=0.0)
    order_type: Literal["market", "limit"] = "market"
    require_confirmation: bool = False
    risk_pct_equity: float = Field(gt=0.0, le=100.0)
    requested_leverage: float = Field(default=2.0, ge=1.0, le=125.0)
    target_effective_leverage: Optional[float] = Field(default=None, gt=0.0, le=125.0)
    stop_loss_price: float = Field(gt=0.0)
    tp1_price: Optional[float] = Field(default=None, gt=0.0)
    tp1_close_ratio: float = Field(default=0.5, gt=0.0, le=1.0)
    move_sl_to_breakeven_on_tp1: bool = True
    tp2_price: Optional[float] = Field(default=None, gt=0.0)
    tp2_close_ratio: float = Field(default=0.5, gt=0.0, le=1.0)
    tp3_price: Optional[float] = Field(default=None, gt=0.0)
    scale_in_steps: List[ScaleInStep] = Field(default_factory=list)
    invalidation_price: float = Field(gt=0.0)
    cancel_if_price: Optional[float] = Field(default=None, gt=0.0)
    trend_alignment: Literal["with_macro", "range_boundary", "counter_macro"] = "with_macro"
    macro_1d_trend: Literal["bullish", "bearish", "range"] = "range"
    sniper_grade: str = ""
    applied_risk_multiplier: Optional[float] = None
    created_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    thesis: str = ""
    invalidation_reason: str = ""
    rationale: str = ""
    goal_role: str = ""
    no_chase_vacuum_zone: str = ""
    retreat_structure_zone: str = ""
    estimated_margin_usdt: Optional[float] = None
    estimated_notional_usdt: Optional[float] = None
    estimated_risk_usdt: Optional[float] = None
    estimated_profit_usdt: Optional[float] = None
    goal_contribution_pct: Optional[float] = None
    status: ActionPlanStatus = "watching"

    # 运行态跟踪字段
    resting_order_id: Optional[str] = None
    resting_order_price: Optional[float] = None
    resting_order_quantity: Optional[float] = None
    resting_order_placed_at: Optional[datetime] = None
    last_prefill_review_at: Optional[datetime] = None
    prefill_review_count: int = 0
    last_invalidation_guard_at: Optional[datetime] = None
    entry_defer_until: Optional[datetime] = None
    entry_wait_count: int = 0
    entry_price: Optional[float] = None
    entry_time: Optional[datetime] = None
    entry_quantity: Optional[float] = None
    initial_entry_quantity: Optional[float] = None
    scale_in_count: int = 0
    current_stop_loss: Optional[float] = None
    breakeven_moved: bool = False
    tp1_executed_at: Optional[datetime] = None
    tp2_executed_at: Optional[datetime] = None
    tp2_trailing_activated: bool = False
    last_trailing_sl_bar_ts: Optional[datetime] = None
    closed_at: Optional[datetime] = None
    closed_price: Optional[float] = None
    realized_pnl: Optional[float] = None
    status_reason: Optional[str] = None
    last_checked_at: Optional[datetime] = None

    @field_validator("symbol", mode="before")
    @classmethod
    def _norm_symbol(cls, v: Any) -> str:
        return str(v or "").strip().upper()

    @model_validator(mode="after")
    def _validate_prices(self) -> "ActionPlanItem":
        if not self.scenario_group:
            self.scenario_group = f"{self.symbol}:primary"
        if self.entry_zone_low > self.entry_zone_high:
            self.entry_zone_low, self.entry_zone_high = self.entry_zone_high, self.entry_zone_low

        mid_entry = (self.entry_zone_low + self.entry_zone_high) / 2.0
        if self.direction == "long":
            if self.stop_loss_price >= self.entry_zone_low:
                raise ValueError(
                    f"做多计划 {self.symbol} 的止损价 {self.stop_loss_price} 必须低于入场区间下沿 {self.entry_zone_low}"
                )
            if self.tp1_price is not None and self.tp1_price <= mid_entry:
                raise ValueError(f"做多计划 {self.symbol} 的 TP1 必须高于入场区间中值")
            if self.tp2_price is not None and self.tp2_price <= mid_entry:
                raise ValueError(f"做多计划 {self.symbol} 的 TP2 必须高于入场区间中值")
            if self.tp1_price is not None and self.tp2_price is not None and self.tp2_price <= self.tp1_price:
                raise ValueError(f"做多计划 {self.symbol} 的 TP2 必须高于 TP1")
            if self.tp3_price is not None:
                ref_prev_tp = self.tp2_price or self.tp1_price or mid_entry
                if self.tp3_price <= ref_prev_tp:
                    raise ValueError(f"做多计划 {self.symbol} 的 TP3 必须高于 TP2/TP1")
        else:
            if self.stop_loss_price <= self.entry_zone_high:
                raise ValueError(
                    f"做空计划 {self.symbol} 的止损价 {self.stop_loss_price} 必须高于入场区间上沿 {self.entry_zone_high}"
                )
            if self.tp1_price is not None and self.tp1_price >= mid_entry:
                raise ValueError(f"做空计划 {self.symbol} 的 TP1 必须低于入场区间中值")
            if self.tp2_price is not None and self.tp2_price >= mid_entry:
                raise ValueError(f"做空计划 {self.symbol} 的 TP2 必须低于入场区间中值")
            if self.tp1_price is not None and self.tp2_price is not None and self.tp2_price >= self.tp1_price:
                raise ValueError(f"做空计划 {self.symbol} 的 TP2 必须低于 TP1")
            if self.tp3_price is not None:
                ref_prev_tp = self.tp2_price or self.tp1_price or mid_entry
                if self.tp3_price >= ref_prev_tp:
                    raise ValueError(f"做空计划 {self.symbol} 的 TP3 必须低于 TP2/TP1")

        # 校验并规范化浮盈滚仓子阶梯（滚仓不过三，且必须严格位于顺势浮盈一侧）
        if self.scale_in_steps:
            valid_steps: List[ScaleInStep] = []
            for st in self.scale_in_steps[:3]:
                if self.direction == "long":
                    if st.trigger_price <= self.entry_zone_high:
                        raise ValueError(
                            f"做多浮盈滚仓触发价 {st.trigger_price} 必须严格高于入场区间上沿 {self.entry_zone_high}（严禁浮亏补仓）"
                        )
                else:
                    if st.trigger_price >= self.entry_zone_low:
                        raise ValueError(
                            f"做空浮盈滚仓触发价 {st.trigger_price} 必须严格低于入场区间下沿 {self.entry_zone_low}（严禁浮亏补仓）"
                        )
                valid_steps.append(st)
            valid_steps.sort(
                key=lambda s: s.trigger_price,
                reverse=(self.direction == "short"),
            )
            for idx, st in enumerate(valid_steps, start=1):
                st.step_index = idx
            self.scale_in_steps = valid_steps
        return self


_RIGHT_SIDE_CONFIRM_KEYWORDS = (
    "拒绝k",
    "拒绝线",
    "长上影",
    "长下影",
    "pin bar",
    "pinbar",
    "吞没",
    "收盘确认",
    "收线确认",
    "收盘不再",
    "收线不再",
    "收盘站稳",
    "收盘跌破",
    "右侧做空",
    "右侧做多",
    "右侧入场",
    "右侧确认",
    "确认后再",
    "不提前挂单",
    "不提前布局",
    "不预挂",
    "禁止预挂",
    "不挂被动",
    "等确认",
    "待确认",
)


def text_implies_right_side_confirmation(*texts: Optional[str]) -> bool:
    """判断计划逻辑描述是否明确要求「右侧拒绝K线/收盘确认后再入场」（此类计划严禁提前预挂被动限价单）。"""
    merged = " ".join(str(t or "") for t in texts).lower()
    if not merged.strip():
        return False
    return any(kw in merged for kw in _RIGHT_SIDE_CONFIRM_KEYWORDS)


def plan_requires_right_side_confirmation(plan: ActionPlanItem) -> bool:
    """判断单条行动计划是否必须走右侧触价终审确认（禁止提前在交易所预挂被动限价单）。"""
    if bool(getattr(plan, "require_confirmation", False)):
        return True
    return text_implies_right_side_confirmation(
        plan.scenario_name, plan.thesis, plan.rationale, plan.invalidation_reason
    )


def apply_anti_stop_hunt_buffer(
    stop_loss_price: float,
    direction: str,
    entry_zone_low: float,
    entry_zone_high: float,
    *,
    proximity_ratio: float = 0.0015,
    buffer_ratio: float = 0.0035,
) -> float:
    """反流动性猎杀止损缓冲：若止损贴死在整百/整千大整数关口（±0.15% 内），自动向安全外侧微移 ~0.35% 避开扫损插针。"""
    if stop_loss_price < 100.0:
        return stop_loss_price
    step = 1000.0 if stop_loss_price >= 10000.0 else 100.0
    nearest = round(stop_loss_price / step) * step
    if nearest <= 0:
        return stop_loss_price
    if abs(stop_loss_price - nearest) / nearest > proximity_ratio:
        return stop_loss_price

    d = str(direction or "").lower()
    if d == "short":
        buffered = round(max(stop_loss_price, nearest * (1.0 + buffer_ratio)), 2)
        return buffered if buffered > entry_zone_high else stop_loss_price
    if d == "long":
        buffered = round(min(stop_loss_price, nearest * (1.0 - buffer_ratio)), 2)
        return buffered if 0 < buffered < entry_zone_low else stop_loss_price
    return stop_loss_price


def estimate_action_plan_economics(
    plan: ActionPlanItem,
    capital_plan: CapitalAllocationPlan,
    policy: Optional[HardRiskPolicy] = None,
) -> Dict[str, Optional[float]]:
    """按与实盘执行器（PlaybookCoordinator._build_entry_decision）一致的仓位公式核算单笔计划预计保证金/风险/盈利与目标贡献度。"""
    entry_mid = (float(plan.entry_zone_low) + float(plan.entry_zone_high)) / 2.0
    sl = float(plan.current_stop_loss or plan.stop_loss_price or 0.0)
    stop_dist = abs(entry_mid - sl)
    equity = float(capital_plan.current_equity_usdt or 0.0)
    available = float(capital_plan.available_balance_usdt or equity or 0.0)

    if entry_mid <= 0 or stop_dist <= 0 or equity <= 0 or available <= 0:
        return {
            "estimated_margin_usdt": None,
            "estimated_notional_usdt": None,
            "estimated_risk_usdt": None,
            "estimated_profit_usdt": None,
            "goal_contribution_pct": None,
        }

    sym_budget = next((b for b in capital_plan.symbol_budgets if b.symbol == plan.symbol), None)
    reserve_cap_margin = available * max(0.0, 100.0 - float(capital_plan.cash_reserve_pct)) / 100.0
    effective_margin = min(
        available,
        reserve_cap_margin if reserve_cap_margin > 0 else available,
        float(capital_plan.deployable_margin_usdt) if capital_plan.deployable_margin_usdt > 0 else available,
        float(sym_budget.max_margin_usdt) if (sym_budget and sym_budget.max_margin_usdt > 0) else available,
    )
    if policy is not None:
        max_policy_margin = equity * float(policy.max_margin_usage_pct) / 100.0
        if max_policy_margin > 0:
            effective_margin = min(effective_margin, max_policy_margin)
        if policy.max_order_margin is not None and float(policy.max_order_margin) > 0:
            effective_margin = min(effective_margin, float(policy.max_order_margin))
        leverage = max(float(policy.min_leverage), min(float(policy.max_leverage), float(plan.requested_leverage)))
    else:
        leverage = max(1.0, float(plan.requested_leverage))

    if effective_margin <= 0:
        return {
            "estimated_margin_usdt": 0.0,
            "estimated_notional_usdt": 0.0,
            "estimated_risk_usdt": 0.0,
            "estimated_profit_usdt": 0.0,
            "goal_contribution_pct": 0.0,
        }

    target_eff_lev = getattr(plan, "target_effective_leverage", None)
    if target_eff_lev is not None and float(target_eff_lev) > 0:
        # 四档实际杠杆模式：按账户目标实际杠杆核算真实名义仓位，并以可用保证金 95% 安全缓冲封顶
        eff_margin_cap = min(available * 0.95, equity * float(policy.max_margin_usage_pct) / 100.0) if policy is not None else available * 0.95
        if policy is not None and policy.max_order_margin is not None and float(policy.max_order_margin) > 0:
            eff_margin_cap = min(eff_margin_cap, float(policy.max_order_margin))
        qty_by_style = (equity * float(target_eff_lev)) / entry_mid
        qty_by_margin_sniper = (max(0.0, eff_margin_cap) * leverage) / entry_mid
        qty = min(qty_by_style, qty_by_margin_sniper)
        if policy is not None and policy.max_risk_per_trade_pct is not None and float(policy.max_risk_per_trade_pct) > 0:
            qty_by_hard_risk = (equity * float(policy.max_risk_per_trade_pct) / 100.0) / stop_dist
            qty = min(qty, qty_by_hard_risk)
    else:
        qty_by_margin = (effective_margin * leverage) / entry_mid
        risk_caps_pct = [
            float(v)
            for v in (
                plan.risk_pct_equity,
                capital_plan.max_single_trade_risk_pct,
                float(policy.max_risk_per_trade_pct) if (policy is not None and policy.max_risk_per_trade_pct is not None) else None,
                sym_budget.max_risk_pct if sym_budget else None,
            )
            if v is not None and float(v) > 0
        ]
        if risk_caps_pct:
            effective_risk_pct = min(risk_caps_pct)
            qty_by_risk = (equity * effective_risk_pct / 100.0) / stop_dist
            qty = min(qty_by_risk, qty_by_margin)
        else:
            qty = qty_by_margin

    if policy is not None and policy.max_order_notional is not None and float(policy.max_order_notional) > 0:
        qty = min(qty, float(policy.max_order_notional) / entry_mid)

    if qty <= 0:
        return {
            "estimated_margin_usdt": 0.0,
            "estimated_notional_usdt": 0.0,
            "estimated_risk_usdt": 0.0,
            "estimated_profit_usdt": 0.0,
            "goal_contribution_pct": 0.0,
        }

    notional = qty * entry_mid
    used_margin = notional / leverage
    risk_usdt = qty * stop_dist

    tp1_gain = abs(float(plan.tp1_price) - entry_mid) if plan.tp1_price else 0.0
    tp2_gain = abs(float(plan.tp2_price) - entry_mid) if plan.tp2_price else tp1_gain
    tp3_gain = abs(float(plan.tp3_price) - entry_mid) if plan.tp3_price else 0.0
    r1 = max(0.0, min(1.0, float(plan.tp1_close_ratio or 0.5)))
    if tp1_gain > 0 and tp2_gain > 0 and tp3_gain > 0:
        r2 = max(0.0, min(1.0, float(plan.tp2_close_ratio or 0.5)))
        rem_after_tp1 = max(0.0, 1.0 - r1)
        w2 = rem_after_tp1 * r2
        w3 = max(0.0, rem_after_tp1 - w2)
        weighted_gain = tp1_gain * r1 + tp2_gain * w2 + tp3_gain * w3
    elif tp1_gain > 0 and tp2_gain > 0:
        weighted_gain = tp1_gain * r1 + tp2_gain * (1.0 - r1)
    else:
        weighted_gain = max(tp1_gain, tp2_gain, tp3_gain)
    profit_usdt = qty * weighted_gain

    target_profit = float(capital_plan.target_profit_usdt or 0.0)
    goal_contrib = round((profit_usdt / target_profit) * 100.0, 2) if target_profit > 0 else None

    return {
        "estimated_margin_usdt": round(used_margin, 2),
        "estimated_notional_usdt": round(notional, 2),
        "estimated_risk_usdt": round(risk_usdt, 2),
        "estimated_profit_usdt": round(profit_usdt, 2),
        "goal_contribution_pct": goal_contrib,
    }


WakeupTriggerKind = Literal["breakout_retest", "candle_close", "price_cross", "scheduled_time"]
WakeupTriggerPurpose = Literal["replan", "entry_check", "position_guard"]
WakeupTriggerStatus = Literal["watching", "armed", "triggered", "expired", "cancelled"]


class WakeupTrigger(BaseModel):
    """AI 或投委会自设的零 Token 条件唤醒哨兵 / 定时闹钟。

    支持 4 类条件：
    1. breakout_retest：两段式「先破位 break_level -> 再反抽/回踩 retest_zone」唤醒分析是否跟单；
    2. candle_close：指定周期（15m/1h/4h/1d）连续 N 根收盘站上/跌破 target_price（可用于入场确认或持仓破位失败提前离场）；
    3. price_cross：现价上破/下破 target_price 立即唤醒战术重估；
    4. scheduled_time：到达指定 wake_at 时间点唤醒决策。
    """

    model_config = ConfigDict(extra="ignore")

    trigger_id: str = Field(default_factory=lambda: f"wt_{uuid4().hex[:10]}")
    symbol: Optional[str] = None
    kind: WakeupTriggerKind
    purpose: WakeupTriggerPurpose = "replan"
    label: str = ""
    note: str = ""

    # price_cross / candle_close 参数
    direction: Optional[Literal["above", "below"]] = None
    target_price: Optional[float] = Field(default=None, gt=0.0)
    timeframe: Optional[str] = None
    consecutive_bars: int = Field(default=1, ge=1, le=5)

    # breakout_retest 两段式参数
    break_direction: Optional[Literal["above", "below"]] = None
    break_level: Optional[float] = Field(default=None, gt=0.0)
    retest_zone_low: Optional[float] = Field(default=None, gt=0.0)
    retest_zone_high: Optional[float] = Field(default=None, gt=0.0)
    require_break_close: bool = False
    invalidation_price: Optional[float] = Field(default=None, gt=0.0)

    # scheduled_time 参数
    wake_at: Optional[datetime] = None

    # 关联与防刷生命周期控制
    linked_plan_id: Optional[str] = None
    source: Literal["ai", "human"] = "ai"
    status: WakeupTriggerStatus = "watching"
    one_shot: bool = True
    cooldown_minutes: int = Field(default=30, ge=5, le=1440)
    created_at: datetime = Field(default_factory=utc_now)
    expires_at: Optional[datetime] = None
    armed_at: Optional[datetime] = None
    extreme_after_break: Optional[float] = None
    last_checked_at: Optional[datetime] = None
    last_triggered_at: Optional[datetime] = None
    trigger_count: int = 0
    triggered_reason: Optional[str] = None

    @field_validator("symbol", mode="before")
    @classmethod
    def _norm_trigger_symbol(cls, v: Any) -> Optional[str]:
        s = str(v or "").strip().upper()
        return s or None

    @model_validator(mode="after")
    def _validate_trigger(self) -> "WakeupTrigger":
        if self.timeframe is not None:
            tf = str(self.timeframe).strip().lower()
            self.timeframe = tf if tf in _WAKEUP_TF_SECONDS else "1h"
        elif self.kind == "candle_close":
            self.timeframe = "1h"

        if self.kind in {"price_cross", "candle_close"}:
            if not self.symbol or self.target_price is None or self.direction not in {"above", "below"}:
                raise ValueError(f"{self.kind} 唤醒哨兵必须提供 symbol、direction(above/below) 与 target_price")
        elif self.kind == "breakout_retest":
            if not self.symbol or self.break_level is None or self.break_direction not in {"above", "below"}:
                raise ValueError("breakout_retest 唤醒哨兵必须提供 symbol、break_direction(above/below) 与 break_level")
            if self.retest_zone_low is None and self.retest_zone_high is None:
                band = self.break_level * 0.0025
                self.retest_zone_low = round(self.break_level - band, 6)
                self.retest_zone_high = round(self.break_level + band, 6)
            elif self.retest_zone_low is None:
                self.retest_zone_low = min(self.break_level, float(self.retest_zone_high))
            elif self.retest_zone_high is None:
                self.retest_zone_high = max(self.break_level, float(self.retest_zone_low))
            if self.retest_zone_low > self.retest_zone_high:
                self.retest_zone_low, self.retest_zone_high = self.retest_zone_high, self.retest_zone_low
        elif self.kind == "scheduled_time":
            if self.wake_at is None:
                raise ValueError("scheduled_time 唤醒哨兵必须提供 wake_at")

        if not self.label:
            if self.kind == "breakout_retest":
                d_txt = "突破" if self.break_direction == "above" else "跌破"
                r_txt = "回踩" if self.break_direction == "above" else "反抽"
                self.label = (
                    f"{self.symbol} {d_txt} {self.break_level} 后{r_txt} "
                    f"{self.retest_zone_low}-{self.retest_zone_high} 唤醒"
                )
            elif self.kind == "candle_close":
                d_txt = "站上" if self.direction == "above" else "跌破"
                bars_txt = f"连续{self.consecutive_bars}根" if self.consecutive_bars > 1 else ""
                self.label = f"{self.symbol} {(self.timeframe or '1h').upper()} {bars_txt}收盘{d_txt} {self.target_price}"
            elif self.kind == "price_cross":
                d_txt = "突破" if self.direction == "above" else "跌破"
                self.label = f"{self.symbol} 现价{d_txt} {self.target_price} 唤醒"
            elif self.kind == "scheduled_time" and self.wake_at is not None:
                self.label = f"定时唤醒 @ {self.wake_at.strftime('%m-%d %H:%M')} UTC"
        return self


class ChartSnapshotMeta(BaseModel):
    """CIO 制定计划时实际查看的多周期 K 线视觉快照。"""

    model_config = ConfigDict(extra="ignore")

    symbol: str
    timeframes: List[str] = Field(default_factory=list)
    mime_type: str = "image/jpeg"
    size_bytes: int = 0
    generated_at: Optional[datetime] = None
    data_url: str = ""


class TradingPlaybook(BaseModel):
    """版本化 CIO 交易作战计划表。"""

    model_config = ConfigDict(extra="ignore")

    playbook_id: str = Field(default_factory=lambda: str(uuid4()))
    agent_id: str
    session_id: str
    version: int = Field(default=1, ge=1)
    capital_plan: CapitalAllocationPlan = Field(default_factory=CapitalAllocationPlan)
    strategic_view: StrategicHorizonView = Field(default_factory=StrategicHorizonView)
    tactical_view: TacticalHorizonView = Field(default_factory=TacticalHorizonView)
    action_plans: List[ActionPlanItem] = Field(default_factory=list)
    wakeup_triggers: List[WakeupTrigger] = Field(default_factory=list)
    revision_summary: str = ""
    trigger_reason: str = "initial_plan"
    last_update_scope: Literal["strategic", "tactical"] = "strategic"
    author_source: Literal["ai_planner", "manual_form", "manual_json", "manual_edited"] = "ai_planner"
    planner_model_name: Optional[str] = None
    manual_lock: bool = False
    manual_lock_breach_policy: Literal["alert_and_pause", "auto_handover_planner"] = "alert_and_pause"
    manual_lock_breached_at: Optional[datetime] = None
    manual_lock_breach_reason: Optional[str] = None
    active_directives_snapshot: List[str] = Field(default_factory=list)
    news_references: List[NewsReference] = Field(default_factory=list)
    macro_calendar_events: List[MacroCalendarEvent] = Field(default_factory=list)
    macro_pre_reviewed_slots: List[str] = Field(default_factory=list)
    macro_post_replanned_slots: List[str] = Field(default_factory=list)
    web_news_fetched_at: Optional[datetime] = None
    web_news_sources: List[str] = Field(default_factory=list)
    vision_charts_used: bool = False
    chart_snapshots: List[ChartSnapshotMeta] = Field(default_factory=list)
    as_of: datetime = Field(default_factory=utc_now)
    next_tactical_review_at: Optional[datetime] = None
    next_strategic_review_at: Optional[datetime] = None
    goal_cooldown_until: Optional[datetime] = None
    recent_stop_outs: List[Dict[str, Any]] = Field(default_factory=list)
    recent_trade_outcomes: List[Dict[str, Any]] = Field(default_factory=list)
    last_falsification_alert_at: Optional[datetime] = None
    last_volatility_shock_alert_at: Optional[datetime] = None
    last_news_shock_alert_at: Optional[datetime] = None

    @model_validator(mode="after")
    def _backfill_plan_created_at(self) -> "TradingPlaybook":
        """兼容历史数据：若行动计划缺少 created_at，按该计划已知最早时间（或本版计划 as_of）回填。"""
        def _to_utc(dt: datetime) -> datetime:
            return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)

        for plan in self.action_plans:
            if plan.created_at is not None:
                continue
            candidates = [
                _to_utc(dt)
                for dt in (self.as_of, plan.resting_order_placed_at, plan.entry_time)
                if dt is not None
            ]
            if candidates:
                plan.created_at = min(candidates)
        return self


class PreFillReviewResult(BaseModel):
    """价格逼近预挂限价单（预警区）时，AI 快速审视挂单是否需要撤单或调整。"""

    model_config = ConfigDict(extra="ignore")

    decision: Literal["keep", "cancel", "adjust"] = "keep"
    reason: str = ""
    adjusted_entry_price: Optional[float] = Field(default=None, gt=0.0)
    adjusted_stop_loss_price: Optional[float] = Field(default=None, gt=0.0)
    adjusted_tp1_price: Optional[float] = Field(default=None, gt=0.0)
    adjusted_tp2_price: Optional[float] = Field(default=None, gt=0.0)


class EntryConfirmationResult(BaseModel):
    """价格触达计划入场点后，AI 的 1 次快速终审确认结论（支持 wait 暂缓观察等 K 线确认）。"""

    model_config = ConfigDict(extra="ignore")

    decision: Literal["execute", "adjust", "cancel", "wait"]
    reason: str
    adjusted_stop_loss_price: Optional[float] = Field(default=None, gt=0.0)
    adjusted_tp1_price: Optional[float] = Field(default=None, gt=0.0)
    adjusted_tp2_price: Optional[float] = Field(default=None, gt=0.0)
    adjusted_risk_pct: Optional[float] = Field(default=None, gt=0.0, le=100.0)
    adjusted_leverage: Optional[float] = Field(default=None, ge=1.0, le=125.0)
    wait_minutes: Optional[int] = Field(default=None, ge=5, le=720)
    wait_for_timeframe_close: Optional[Literal["15m", "1h", "4h"]] = None


class ScaleInConfirmationResult(BaseModel):
    """浮盈滚仓子阶梯触发且配置 require_confirmation=True 时的 AI 终审结果。"""

    model_config = ConfigDict(extra="ignore")

    decision: Literal["execute", "adjust", "skip", "wait"] = "execute"
    reason: str = ""
    adjusted_size_ratio: Optional[float] = Field(default=None, gt=0.05, le=1.0)
    adjusted_trailing_stop_loss: Optional[float] = Field(default=None, gt=0.0)


class PositionGuardReviewResult(BaseModel):
    """持仓期间触发 AI 自设防守哨兵（如破位单站回关键位收盘确认）时的快速持仓决策。"""

    model_config = ConfigDict(extra="ignore")

    decision: Literal["hold", "reduce", "close", "tighten_sl"] = "hold"
    reason: str = ""
    reduce_ratio: float = Field(default=0.5, gt=0.0, lt=1.0)
    new_stop_loss_price: Optional[float] = Field(default=None, gt=0.0)


class TradePostMortem(BaseModel):
    """单笔平仓后的自动对比复盘报告。"""

    model_config = ConfigDict(extra="ignore")

    review_id: str = Field(default_factory=lambda: str(uuid4()))
    agent_id: str
    session_id: str
    playbook_id: Optional[str] = None
    playbook_version: Optional[int] = None
    action_plan_id: Optional[str] = None
    symbol: str
    side: Literal["long", "short"]
    planned_entry: Optional[float] = None
    actual_entry: Optional[float] = None
    planned_sl: Optional[float] = None
    planned_tp1: Optional[float] = None
    planned_tp2: Optional[float] = None
    exit_price: Optional[float] = None
    realized_pnl: float = 0.0
    return_pct: float = 0.0
    holding_hours: float = 0.0
    discipline_score: int = Field(default=3, ge=1, le=5)
    plan_adherence: Literal["followed", "partial", "deviated"] = "followed"
    outcome: Literal["win", "loss", "breakeven"] = "breakeven"
    summary: str = ""
    what_went_well: List[str] = Field(default_factory=list)
    what_went_wrong: List[str] = Field(default_factory=list)
    improvement_action: str = ""
    review_md: str = ""
    extracted_lessons: List[Dict[str, Any]] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class TraderLesson(BaseModel):
    """Agent 长期投资纪律与经验记忆（受容量上限保护，支持人工编辑/置顶/删除）。"""

    model_config = ConfigDict(extra="ignore")

    lesson_id: str = Field(default_factory=lambda: f"ls_{uuid4().hex[:10]}")
    agent_id: str
    title: str
    rule_text: str
    category: Literal["entry", "exit", "risk", "regime", "sizing", "psychology", "capital"] = "risk"
    confidence: float = Field(default=0.7, ge=0.0, le=1.0)
    evidence_count: int = Field(default=1, ge=1)
    pinned: bool = False
    enabled: bool = True
    source: Literal["ai", "human"] = "ai"
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class CommitteeDirective(BaseModel):
    """投委会人工指令（强制注入 AI 规划与入场终审上下文）。"""

    model_config = ConfigDict(extra="ignore")

    directive_id: str = Field(default_factory=lambda: f"dir_{uuid4().hex[:10]}")
    agent_id: str
    content: str
    scope: Literal["global", "symbol"] = "global"
    symbol: Optional[str] = None
    active: bool = True
    expires_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=utc_now)
