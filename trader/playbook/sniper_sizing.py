"""
极简 4H+ 波段狙击三维确定性仓位与顺逆共振引擎（0 Token、100% 确定性数学约束）。

核心公式：
    R_final = R_base * M_trend * M_capital

- M_trend（1D/1W 大周期气候 × 4H 执行结构共振系数）：
    * with_macro     (A级·顺大势主浪): 1.00x | 杠杆正常上限 | TP1 减 35%~40% 留主力尾仓博 1D 大波段 | 允许顺势滚仓
    * range_boundary (B级·大区间边界): 0.75x | 杠杆封顶 4x  | TP1 减 50% 移保本                      | 禁止滚仓
    * counter_macro  (C级·逆大势修复): 0.50x | 杠杆封顶 3x  | TP1 强制 >=60% 快收口移保本 + 需 >=2.0R | 禁止滚仓
- M_capital（账户资金与盈利目标阶段系数）：
    * 连损 >= 2 笔：强制乘 0.50x 止血
    * 临门锁盈 (>=80% 目标) / 已达标 (>=100%) / 回撤防御期：强制乘 0.50x，且全面禁止逆大势 C 级单
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Dict, Literal, Optional, Sequence, Tuple

TrendAlignment = Literal["with_macro", "range_boundary", "counter_macro"]

# 四档交易风格 -> 实际杠杆（开仓名义价值 ÷ 账户总净值）区间映射
STYLE_EFFECTIVE_LEVERAGE_BANDS: Dict[str, Tuple[float, Optional[float], str]] = {
    "conservative": (0.25, 1.0, "保守风格（≤1x 实际杠杆，无附加杠杆）"),
    "balanced": (0.5, 5.0, "平衡风格（0~5x 实际杠杆）"),
    "aggressive": (5.0, 10.0, "激进风格（5~10x 实际杠杆）"),
    "ultra_aggressive": (20.0, None, "超激进风格（≥20x 实际杠杆，上限≤maxLeverage）"),
}

# 四档交易风格 -> 单笔止损最大亏损百分比软上限（超出时自动在风格区间内降杠杆/收紧止损，避免宽止损一单亏 12%~40%+ 导致盈亏仓位不对称）
STYLE_MAX_SINGLE_TRADE_LOSS_PCT: Dict[str, Optional[float]] = {
    "conservative": 3.0,
    "balanced": 5.0,
    "aggressive": 10.0,
    "ultra_aggressive": None,
}


def resolve_effective_style_loss_cap_pct(
    trading_style: Optional[str],
    applied_risk_multiplier: Optional[float] = None,
) -> Optional[float]:
    """将交易风格的单笔最大亏损软上限按三维共振/资金姿态系数（m_trend × m_capital）同步缩放。"""
    style = str(trading_style or "").strip().lower()
    base_cap = STYLE_MAX_SINGLE_TRADE_LOSS_PCT.get(style)
    if base_cap is None:
        return None
    if applied_risk_multiplier is not None:
        mult = max(0.25, min(1.0, float(applied_risk_multiplier)))
    else:
        mult = 1.0
    min_floor = 1.0 if style == "conservative" else (1.5 if style == "balanced" else 3.0)
    return round(max(min_floor, min(base_cap, base_cap * mult)), 2)

# 四档交易风格 -> 推荐硬回撤熔断百分比（防止第一笔正常止损就永久锁死账户）
STYLE_RECOMMENDED_MAX_DRAWDOWN_PCT: Dict[str, float] = {
    "conservative": 10.0,
    "balanced": 20.0,
    "aggressive": 35.0,
    "ultra_aggressive": 50.0,
}


def resolve_style_effective_leverage(
    *,
    trading_style: str,
    max_leverage: float,
    trend_multiplier: float,
    capital_multiplier: float,
) -> Tuple[float, float, str]:
    """
    将四档交易风格 + 1D×4H 顺逆共振系数 + 资金姿态系数 确定性映射为：
      1) target_effective_leverage：账户目标实际杠杆（开仓名义价值 ÷ 账户总净值），严格 ≤ max_leverage；
      2) safe_exchange_leverage：送往交易所的逐仓最优安全杠杆（在保证金占比 ~85% 以内，将强平距离拉到最远，且严格 ≤ max_leverage）；
      3) band_label：人类可读区间标签。

    四档定义：
    - conservative     : 0 附加实际杠杆（≤ 1x 现货等价；A=1.0x / B=0.75x / C或防御=0.50x）
    - balanced         : 0 ~ 5x 实际杠杆（A=5.0x / B=3.75x / C或防御=2.5x，均受 max_leverage 封顶）
    - aggressive       : 5 ~ 10x 实际杠杆（在 [min(5, max_lev), min(10, max_lev)] 区间按共振系数线性插值）
    - ultra_aggressive : ≥ 20x 实际杠杆（在 [min(20, max_lev), max_lev] 区间按共振系数线性插值，上限严格 ≤ max_leverage）
    """
    style = str(trading_style or "balanced").strip().lower()
    if style not in STYLE_EFFECTIVE_LEVERAGE_BANDS:
        style = "balanced"
    max_lev = max(1.0, float(max_leverage or 5.0))
    m_total = max(0.25, min(1.0, float(trend_multiplier) * float(capital_multiplier)))

    if style == "conservative":
        band_max = min(1.0, max_lev)
        target_eff = round(max(0.25, min(band_max, band_max * m_total)), 2)
        safe_exch = 1.0
        band_label = f"保守 ≤{band_max:g}x"
        return target_eff, safe_exch, band_label

    if style == "balanced":
        band_max = min(5.0, max_lev)
        target_eff = round(max(0.5, min(band_max, band_max * m_total)), 2)
        safe_exch = float(min(max_lev, max(1.0, math.ceil(target_eff / 0.85))))
        band_label = f"平衡 0~{band_max:g}x"
        return target_eff, round(safe_exch, 2), band_label

    if style == "aggressive":
        band_min = min(5.0, max_lev)
        band_max = min(10.0, max_lev)
        # m_total ∈ [0.5, 1.0] 线性映射到 [band_min, band_max]（如 A=10x / B=7.5x / C或防御=5.0x）
        t = max(0.0, min(1.0, (m_total - 0.5) / 0.5))
        target_eff = round(band_min + (band_max - band_min) * t, 2)
        safe_exch = float(min(max_lev, max(2.0, math.ceil(target_eff / 0.85))))
        band_label = f"激进 {band_min:g}~{band_max:g}x"
        return target_eff, round(safe_exch, 2), band_label

    # ultra_aggressive: ≥ 20x（含 20x），上限严格不超过 max_leverage
    band_min = min(20.0, max_lev)
    band_max = max(band_min, max_lev)
    t = max(0.0, min(1.0, (m_total - 0.5) / 0.5))
    target_eff = round(band_min + (band_max - band_min) * t, 2)
    safe_exch = float(min(max_lev, max(band_min, math.ceil(target_eff / 0.85))))
    band_label = f"超激进 {band_min:g}~{band_max:g}x"
    return target_eff, round(safe_exch, 2), band_label


@dataclass
class SniperRiskDirective:
    trend_alignment: TrendAlignment
    macro_1d_trend: Literal["bullish", "bearish", "range"]
    grade_code: Literal["A", "B", "C"]
    grade_label: str
    base_risk_pct: float
    trend_multiplier: float
    capital_multiplier: float
    effective_risk_pct: float
    effective_leverage_cap: float
    min_tp1_close_ratio: float
    allow_scale_in: bool
    consecutive_losses: int
    auto_downgraded_from_1d: bool = False
    blocked_reason: Optional[str] = None
    note: str = ""
    target_effective_leverage: Optional[float] = None
    safe_exchange_leverage: Optional[float] = None
    style_leverage_band: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "trend_alignment": self.trend_alignment,
            "macro_1d_trend": self.macro_1d_trend,
            "grade_code": self.grade_code,
            "grade_label": self.grade_label,
            "base_risk_pct": self.base_risk_pct,
            "trend_multiplier": self.trend_multiplier,
            "capital_multiplier": self.capital_multiplier,
            "effective_risk_pct": self.effective_risk_pct,
            "effective_leverage_cap": self.effective_leverage_cap,
            "min_tp1_close_ratio": self.min_tp1_close_ratio,
            "allow_scale_in": self.allow_scale_in,
            "consecutive_losses": self.consecutive_losses,
            "auto_downgraded_from_1d": self.auto_downgraded_from_1d,
            "blocked_reason": self.blocked_reason,
            "note": self.note,
            "target_effective_leverage": self.target_effective_leverage,
            "safe_exchange_leverage": self.safe_exchange_leverage,
            "style_leverage_band": self.style_leverage_band,
        }


def count_consecutive_losses_from_history(
    recent_stop_outs: Optional[Sequence[Dict[str, Any]]] = None,
    recent_trade_outcomes: Optional[Sequence[Dict[str, Any]]] = None,
) -> int:
    """纯确定性统计最近连续亏损笔数（不依赖 LLM 复盘报告）。"""
    if recent_trade_outcomes:
        streak = 0
        for rec in reversed(list(recent_trade_outcomes)):
            pnl = float(rec.get("realized_pnl") or rec.get("pnl") or 0.0)
            if pnl < 0:
                streak += 1
            elif pnl > 0:
                break
        return streak
    # 兼容仅记录 recent_stop_outs 的场景：按近 72h 内未被打断的连续止损计数（最多计 3）
    if recent_stop_outs:
        return min(3, len(list(recent_stop_outs)))
    return 0


def infer_1d_macro_trend(
    symbol_overview: Optional[Dict[str, Any]],
    fallback_bias: Optional[str] = None,
) -> Literal["bullish", "bearish", "range"]:
    """优先依据 1D/4H 真实均线排列与收盘位置客观推断大周期气候，避免 AI 主观误判。"""
    if isinstance(symbol_overview, dict):
        tfs = symbol_overview.get("timeframes")
        if isinstance(tfs, dict):
            tf_1d = tfs.get("1d") if isinstance(tfs.get("1d"), dict) else {}
            align_1d = str(tf_1d.get("ema_alignment") or "").lower()
            if align_1d in {"bullish", "strong_bullish"}:
                return "bullish"
            if align_1d in {"bearish", "strong_bearish"}:
                return "bearish"
            # 若 1D 样本不足以出 EMA50，则看 4H 均线与 20 根涨跌幅（4H×20 ≈ 3.3 天大波段）
            tf_4h = tfs.get("4h") if isinstance(tfs.get("4h"), dict) else {}
            align_4h = str(tf_4h.get("ema_alignment") or "").lower()
            chg_4h = tf_4h.get("change_20_bars_pct")
            if align_4h in {"bullish", "strong_bullish"} and (chg_4h is None or float(chg_4h) >= 2.0):
                return "bullish"
            if align_4h in {"bearish", "strong_bearish"} and (chg_4h is None or float(chg_4h) <= -2.0):
                return "bearish"

    fb = str(fallback_bias or "").strip().lower()
    if fb == "bullish":
        return "bullish"
    if fb == "bearish":
        return "bearish"
    return "range"


def evaluate_sniper_3d_sizing(
    *,
    direction: str,
    base_risk_pct: float,
    max_leverage: float,
    capital_posture: str = "normal_accumulation",
    declared_alignment: Optional[str] = None,
    declared_macro_1d_trend: Optional[str] = None,
    symbol_overview: Optional[Dict[str, Any]] = None,
    consecutive_losses: int = 0,
    rr_to_tp2: Optional[float] = None,
    trading_style: Optional[str] = None,
    order_type: Optional[str] = None,
    trigger_type: Optional[str] = None,
) -> SniperRiskDirective:
    """
    计算 4H+ 波段狙击三维仓位指令（R_final = R_base × M_trend × M_capital），
    并用 1D 客观均线排列交叉核验，防止把逆大势反弹误当成顺势满仓开。
    """
    dir_norm = "short" if str(direction or "").strip().lower() == "short" else "long"
    base_r = max(0.25, min(15.0, float(base_risk_pct or 2.0)))
    max_lev = max(1.0, float(max_leverage or 5.0))
    posture = str(capital_posture or "normal_accumulation").strip().lower()
    style_norm = str(trading_style or "").strip().lower()
    # V8.2 纯 AI 主脑 + 纯物理风控模式：当启用四档交易风格时，Python 层只管仓位倍率与资金物理生死线，
    # 不再用滞后 1D EMA 覆盖/否决 AI 的方向判断、抄底反转或盈亏比选择，把交易决策权 100% 还给主脑。
    pure_ai_style_mode = style_norm in STYLE_EFFECTIVE_LEVERAGE_BANDS

    inferred_1d = infer_1d_macro_trend(symbol_overview, fallback_bias=declared_macro_1d_trend)
    decl_1d = str(declared_macro_1d_trend or "").strip().lower()
    if pure_ai_style_mode:
        macro_1d: Literal["bullish", "bearish", "range"] = (
            decl_1d  # type: ignore[assignment]
            if decl_1d in {"bullish", "bearish", "range"}
            else inferred_1d
        )
    else:
        macro_1d = (
            inferred_1d
            if inferred_1d in {"bullish", "bearish"}
            else (decl_1d if decl_1d in {"bullish", "bearish", "range"} else "range")  # type: ignore[assignment]
        )

    decl_align = str(declared_alignment or "").strip().lower()
    if decl_align in {"with_macro", "range_boundary", "counter_macro"}:
        alignment: TrendAlignment = decl_align  # type: ignore[assignment]
    else:
        if (macro_1d == "bullish" and dir_norm == "long") or (macro_1d == "bearish" and dir_norm == "short"):
            alignment = "with_macro"
        elif (macro_1d == "bullish" and dir_norm == "short") or (macro_1d == "bearish" and dir_norm == "long"):
            alignment = "counter_macro"
        else:
            alignment = "range_boundary"

    # 仅在旧版兼容模式（未配置四档风格）下启用 1D 均线强制降级；纯 AI 模式下尊重主脑对大周期拐点的自主判断
    auto_downgraded = False
    if (
        not pure_ai_style_mode
        and alignment != "counter_macro"
        and (
            (inferred_1d == "bearish" and dir_norm == "long")
            or (inferred_1d == "bullish" and dir_norm == "short")
        )
    ):
        alignment = "counter_macro"
        auto_downgraded = True

    if alignment == "with_macro":
        grade_code: Literal["A", "B", "C"] = "A"
        grade_label = "A级·顺大势主浪"
        m_trend = 1.0
        lev_cap = max_lev
        min_tp1_ratio = 0.0 if pure_ai_style_mode else 0.35
    elif alignment == "range_boundary":
        grade_code = "B"
        grade_label = "B级·大区间边界"
        m_trend = 0.75
        lev_cap = min(max_lev, 4.0)
        min_tp1_ratio = 0.0 if pure_ai_style_mode else 0.50
    else:
        grade_code = "C"
        grade_label = "C级·逆大势半仓修复"
        m_trend = 0.50
        lev_cap = min(max_lev, 3.0)
        min_tp1_ratio = 0.0 if pure_ai_style_mode else 0.60

    # 资金与盈利目标阶段系数 M_capital
    # V8.1 修复小账户双重乘法坍缩：defensive_drawdown 与 consecutive_losses>=2 本质反映同一次回撤止血，
    # 两者同时触发时取下限 0.50×（不再叠乘成 0.25× 导致 100U 账户跌破 10U 最小名义额而死锁）；
    # 仅在临门锁盈/已达标保护期再叠加连损时才进一步收口。
    m_capital = 1.0
    cap_notes = []
    if posture in {"profit_protection", "goal_achieved", "defensive_drawdown"}:
        m_capital *= 0.50
        lev_cap = min(lev_cap, 3.0)
        cap_notes.append(f"资金姿态({posture})收口0.5×")
    if consecutive_losses >= 2:
        lev_cap = min(lev_cap, 3.0)
        if posture == "defensive_drawdown":
            cap_notes.append(f"连损{consecutive_losses}笔已并入回撤防御0.5×（避免双重坍缩）")
        else:
            m_capital *= 0.50
            cap_notes.append(f"连损{consecutive_losses}笔止血0.5×")

    eff_risk = round(max(0.25, base_r * m_trend * m_capital), 3)
    allow_scale_in = bool(
        (pure_ai_style_mode or alignment == "with_macro")
        and posture == "normal_accumulation"
        and consecutive_losses < 2
    )

    target_eff_lev: Optional[float] = None
    safe_exch_lev: Optional[float] = None
    style_band_label: Optional[str] = None
    if pure_ai_style_mode:
        target_eff_lev, safe_exch_lev, style_band_label = resolve_style_effective_leverage(
            trading_style=style_norm,
            max_leverage=max_lev,
            trend_multiplier=m_trend,
            capital_multiplier=m_capital,
        )
        # 按四档实际杠杆风格放行对应的安全逐仓杠杆（不再被旧版硬编码 3x/4x 误封顶）
        lev_cap = min(max_lev, max(1.0, safe_exch_lev))

    # 纯 AI 模式下不再以策略观点（逆势/保护期/R倍数）硬拦截计划，仅通过仓位轻重与物理资金底线控制试错代价
    blocked_reason: Optional[str] = None
    if not pure_ai_style_mode:
        if alignment == "counter_macro" and posture in {"profit_protection", "goal_achieved", "defensive_drawdown"}:
            blocked_reason = (
                f"当前处于 {posture} 保护阶段，严禁开立逆大势 C 级反弹/回调单（仅允许顺大势 A 级主波段）"
            )
        elif alignment == "counter_macro" and rr_to_tp2 is not None and rr_to_tp2 > 0 and rr_to_tp2 < 2.0:
            blocked_reason = (
                f"逆大势 C 级修复波段距目标仅 {rr_to_tp2:.2f}R（不足 2.0R 准入门槛），放弃逆势交易"
            )

    note_parts = [f"{grade_label}({m_trend:.2f}×)"]
    if auto_downgraded:
        note_parts.append(f"1D均线({inferred_1d})逆向自动降级半仓")
    note_parts.extend(cap_notes)
    if target_eff_lev is not None and safe_exch_lev is not None:
        note_parts.append(
            f"风格={style_band_label}, 目标实际杠杆={target_eff_lev:g}x, 自动安全逐仓={safe_exch_lev:g}x"
        )
    else:
        note_parts.append(f"实际风险={eff_risk:.2f}%(基准{base_r:.2f}%), 杠杆上限={lev_cap:.1f}x, TP1减仓≥{int(min_tp1_ratio * 100)}%")

    return SniperRiskDirective(
        trend_alignment=alignment,
        macro_1d_trend=macro_1d,
        grade_code=grade_code,
        grade_label=grade_label,
        base_risk_pct=base_r,
        trend_multiplier=m_trend,
        capital_multiplier=round(m_capital, 3),
        effective_risk_pct=eff_risk,
        effective_leverage_cap=round(lev_cap, 2),
        min_tp1_close_ratio=min_tp1_ratio,
        allow_scale_in=allow_scale_in,
        consecutive_losses=consecutive_losses,
        auto_downgraded_from_1d=auto_downgraded,
        blocked_reason=blocked_reason,
        note=" | ".join(note_parts),
        target_effective_leverage=target_eff_lev,
        safe_exchange_leverage=safe_exch_lev,
        style_leverage_band=style_band_label,
    )
