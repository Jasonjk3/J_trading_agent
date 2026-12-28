"""事件驱动零 Token 预筛选网关（WakeupGate）。

在调用 LLM 之前通过纯确定性行情/账户条件判断是否值得唤醒模型：
- 有持仓、有活动挂单、状态变化（如刚止损/成交）、有新资讯、或到达保底心跳间隔 -> 立即唤醒；
- 空仓且无挂单的横盘低波时段 -> 仅当价格变动 >= ATR 阈值、或触发 20 根高低点突破 / RSI 极值时唤醒；
  其余无意义空转直接 0 Token 跳过。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _calc_atr(bars: Sequence[Any], period: int = 14) -> Optional[float]:
    if len(bars) <= period:
        return None
    highs = [float(getattr(b, "high", 0)) for b in bars]
    lows = [float(getattr(b, "low", 0)) for b in bars]
    closes = [float(getattr(b, "close", 0)) for b in bars]
    trs: List[float] = []
    for i in range(1, len(closes)):
        trs.append(
            max(
                highs[i] - lows[i],
                abs(highs[i] - closes[i - 1]),
                abs(lows[i] - closes[i - 1]),
            )
        )
    if len(trs) < period:
        return None
    val = sum(trs[:period]) / period
    for tr in trs[period:]:
        val = (val * (period - 1) + tr) / period
    return val if val > 0 else None


def _calc_rsi(bars: Sequence[Any], period: int = 14) -> Optional[float]:
    if len(bars) <= period:
        return None
    closes = [float(getattr(b, "close", 0)) for b in bars]
    gains: List[float] = []
    losses: List[float] = []
    for i in range(1, period + 1):
        delta = closes[i] - closes[i - 1]
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    for i in range(period + 1, len(closes)):
        delta = closes[i] - closes[i - 1]
        avg_gain = (avg_gain * (period - 1) + max(delta, 0.0)) / period
        avg_loss = (avg_loss * (period - 1) + max(-delta, 0.0)) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


@dataclass(frozen=True)
class WakeupGateConfig:
    enabled: bool = True
    min_atr_ratio: float = 0.4
    min_price_change_pct: float = 0.5
    heartbeat_minutes: int = 120
    wake_on_position: bool = True
    wake_on_pending_order: bool = True
    rsi_extreme_low: float = 32.0
    rsi_extreme_high: float = 68.0

    @classmethod
    def from_strategy_config(cls, strategy_config: Optional[Dict[str, Any]]) -> "WakeupGateConfig":
        cfg = strategy_config or {}
        trader_cfg = cfg.get("traderConfig") if isinstance(cfg.get("traderConfig"), dict) else {}
        enabled = bool(trader_cfg.get("enableWakeupGate", True))
        try:
            min_atr_ratio = max(0.05, min(5.0, float(trader_cfg.get("wakeupMinAtrRatio", 0.4))))
        except (TypeError, ValueError):
            min_atr_ratio = 0.4
        try:
            min_price_change_pct = max(0.05, min(20.0, float(trader_cfg.get("wakeupMinPriceChangePct", 0.5))))
        except (TypeError, ValueError):
            min_price_change_pct = 0.5
        try:
            heartbeat_minutes = max(15, min(1440, int(trader_cfg.get("wakeupHeartbeatMinutes", 120))))
        except (TypeError, ValueError):
            heartbeat_minutes = 120
        return cls(
            enabled=enabled,
            min_atr_ratio=min_atr_ratio,
            min_price_change_pct=min_price_change_pct,
            heartbeat_minutes=heartbeat_minutes,
        )


@dataclass(frozen=True)
class WakeupDecision:
    should_wake: bool
    trigger_type: str
    reason: str
    details: Dict[str, Any] = field(default_factory=dict)


def evaluate_wakeup(
    *,
    config: WakeupGateConfig,
    now: datetime,
    prices: Dict[str, Decimal],
    klines: Optional[Dict[str, Sequence[Any]]] = None,
    positions: Optional[Sequence[Any]] = None,
    pending_orders: Optional[Sequence[Any]] = None,
    last_llm_time: Optional[datetime] = None,
    last_llm_prices: Optional[Dict[str, Decimal]] = None,
    last_position_count: int = 0,
    last_pending_order_count: int = 0,
    has_new_news: bool = False,
) -> WakeupDecision:
    """确定性评估本轮是否需要唤醒 LLM。"""
    if not config.enabled:
        return WakeupDecision(True, "disabled", "预筛选网关未启用，按固定周期唤醒")

    now_utc = _to_utc(now)
    pos_count = len(positions or [])
    order_count = len(pending_orders or [])

    if last_llm_time is None:
        return WakeupDecision(True, "forced_initial", "首次运行，唤醒模型建立初始市场观点")

    if config.wake_on_position and pos_count > 0:
        return WakeupDecision(
            True, "has_position", f"当前持有 {pos_count} 笔合约仓位，唤醒模型管理持仓",
            {"positions": pos_count},
        )

    if config.wake_on_pending_order and order_count > 0:
        return WakeupDecision(
            True, "has_pending_order", f"当前存在 {order_count} 笔活动挂单，唤醒模型审查挂单",
            {"pending_orders": order_count},
        )

    if pos_count != last_position_count or order_count != last_pending_order_count:
        return WakeupDecision(
            True,
            "state_changed",
            f"仓位/挂单状态发生变化（持仓 {last_position_count}->{pos_count}，挂单 {last_pending_order_count}->{order_count}），唤醒复核",
            {
                "last_positions": last_position_count,
                "positions": pos_count,
                "last_pending_orders": last_pending_order_count,
                "pending_orders": order_count,
            },
        )

    if has_new_news:
        return WakeupDecision(True, "news_arrived", "检测到新消息面资讯，唤醒模型评估事件影响")

    elapsed_sec = (now_utc - _to_utc(last_llm_time)).total_seconds()
    heartbeat_sec = config.heartbeat_minutes * 60
    if elapsed_sec >= heartbeat_sec:
        return WakeupDecision(
            True,
            "heartbeat",
            f"距上次模型复核已达 {int(elapsed_sec // 60)} 分钟（心跳上限 {config.heartbeat_minutes} 分钟），执行保底复核",
            {"elapsed_minutes": round(elapsed_sec / 60.0, 1)},
        )

    klines_map = klines or {}
    prev_prices = last_llm_prices or {}
    max_move_pct = 0.0
    max_atr_ratio = 0.0

    for sym, cur_dec in (prices or {}).items():
        cur_px = float(cur_dec)
        if cur_px <= 0:
            continue
        bars = list(klines_map.get(sym) or [])
        atr14 = _calc_atr(bars, 14)
        prev_dec = prev_prices.get(sym)
        if prev_dec is not None and float(prev_dec) > 0:
            prev_px = float(prev_dec)
            abs_move = abs(cur_px - prev_px)
            pct_move = abs_move / prev_px * 100.0
            max_move_pct = max(max_move_pct, pct_move)
            if atr14 is not None and atr14 > 0:
                ratio = abs_move / atr14
                max_atr_ratio = max(max_atr_ratio, ratio)
                if ratio >= config.min_atr_ratio:
                    return WakeupDecision(
                        True,
                        "price_move",
                        f"{sym} 相对上次复核波动 {pct_move:.2f}%（达 {ratio:.2f}×ATR14 >= {config.min_atr_ratio:g}×ATR14），唤醒分析",
                        {"symbol": sym, "move_pct": round(pct_move, 3), "atr_ratio": round(ratio, 3)},
                    )
            elif pct_move >= config.min_price_change_pct:
                return WakeupDecision(
                    True,
                    "price_move",
                    f"{sym} 相对上次复核波动 {pct_move:.2f}%（>= {config.min_price_change_pct:g}%），唤醒分析",
                    {"symbol": sym, "move_pct": round(pct_move, 3)},
                )

        # 结构突破与 RSI 极值检测（仅基于已收盘 K 线，避免噪音）
        if len(bars) >= 21:
            prior_20 = bars[-21:-1]
            high_20 = max(float(getattr(b, "high", 0)) for b in prior_20)
            low_20 = min(float(getattr(b, "low", 0)) for b in prior_20)
            if high_20 > 0 and cur_px >= high_20:
                return WakeupDecision(
                    True,
                    "structure_signal",
                    f"{sym} 现价 {cur_px:g} 突破近 20 根高点 {high_20:g}，唤醒分析",
                    {"symbol": sym, "signal": "breakout_high_20"},
                )
            if low_20 > 0 and cur_px <= low_20:
                return WakeupDecision(
                    True,
                    "structure_signal",
                    f"{sym} 现价 {cur_px:g} 跌破近 20 根低点 {low_20:g}，唤醒分析",
                    {"symbol": sym, "signal": "breakdown_low_20"},
                )

        rsi14 = _calc_rsi(bars, 14)
        if rsi14 is not None and (rsi14 <= config.rsi_extreme_low or rsi14 >= config.rsi_extreme_high):
            return WakeupDecision(
                True,
                "structure_signal",
                f"{sym} RSI14={rsi14:.1f} 进入极值区（<={config.rsi_extreme_low:g} 或 >={config.rsi_extreme_high:g}），唤醒分析",
                {"symbol": sym, "rsi14": round(rsi14, 2)},
            )

    remaining_min = max(1, int((heartbeat_sec - elapsed_sec) // 60))
    return WakeupDecision(
        False,
        "skipped",
        (
            f"空仓横盘低波（最大波动 {max_move_pct:.2f}% / {max_atr_ratio:.2f}×ATR14，未达唤醒阈值），"
            f"0 Token 跳过（约 {remaining_min} 分钟后保底心跳复核）"
        ),
        {
            "max_move_pct": round(max_move_pct, 3),
            "max_atr_ratio": round(max_atr_ratio, 3),
            "remaining_heartbeat_minutes": remaining_min,
        },
    )
