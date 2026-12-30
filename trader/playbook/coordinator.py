"""实盘与回测共用的计划驱动 CIO 协调器（PlaybookCoordinator）。"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Awaitable, Callable, Dict, List, Literal, Optional, Sequence

from trader.playbook.cio_agent import (
    PlaybookCIOAgent,
    _apply_atr_and_swing_stop_buffer,
    _summarize_klines,
)
from trader.playbook.schemas import (
    ActionPlanItem,
    CommitteeDirective,
    ScaleInStep,
    TradePostMortem,
    TradingPlaybook,
    compute_capital_snapshot,
    compute_next_candle_close_utc,
    plan_requires_right_side_confirmation,
)
from trader.playbook.sniper_sizing import resolve_effective_style_loss_cap_pct
from trader.playbook.store import PlaybookStore
from trader.playbook.watcher import PlaybookWatcher, _find_any_position, _find_position
from trader.risk_kernel import HardRiskPolicy, RiskKernel

logger = logging.getLogger(__name__)


def _aware(dt: Optional[datetime]) -> datetime:
    if dt is None:
        return datetime.now(timezone.utc)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _canon_sym(raw: Any) -> str:
    s = str(raw or "").strip().upper()
    if s.endswith("-SWAP"):
        s = s[:-5]
    return s.replace("-", "").replace("/", "")


def _safe_float(val: Any) -> Optional[float]:
    if val is None or str(val).strip() == "":
        return None
    try:
        num = float(val)
        return num if num > 0 else None
    except (TypeError, ValueError):
        return None


def _extract_order_direction(order: Dict[str, Any]) -> str:
    pos_side = str(order.get("position_side") or order.get("posSide") or "").strip().lower()
    if pos_side in {"long", "short"}:
        return pos_side
    action = str(order.get("action") or "").strip().lower()
    if action.endswith("_long"):
        return "long"
    if action.endswith("_short"):
        return "short"
    side = str(order.get("side") or "").strip().lower()
    if side == "buy":
        return "long"
    if side == "sell":
        return "short"
    return ""


def is_playbook_managed_order(order: Any) -> bool:
    """判断一笔交易所活动挂单是否由 CIO Playbook Agent 挂出（绝不误伤用户手动挂单）。"""
    if not isinstance(order, dict):
        return False
    role = str(order.get("execution_role") or order.get("executionRole") or "").strip().lower()
    if role == "playbook_resting_limit":
        return True
    src = str(order.get("source") or "").strip().lower()
    if src in {"playbook_cio", "playbook_watcher", "playbook_prefill_review"}:
        return True
    if str(order.get("plan_id") or "").strip() or str(order.get("playbook_id") or "").strip():
        return True
    return False


def _ms_to_utc(val: Any) -> Optional[datetime]:
    if val is None or str(val).strip() == "":
        return None
    try:
        return datetime.fromtimestamp(int(str(val)) / 1000.0, tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return None


def match_exchange_closed_position(
    rows: Sequence[Dict[str, Any]],
    *,
    symbol: str,
    side: str,
    entry_price: Optional[float] = None,
    entry_time: Optional[datetime] = None,
    closed_before: Optional[datetime] = None,
    exclude_pos_ids: Optional[Sequence[str]] = None,
) -> Optional[Dict[str, Any]]:
    """从交易所历史仓位列表（OKX /account/positions-history）中匹配对应已平仓位真实成交指标。"""
    target_sym = _canon_sym(symbol)
    target_side = str(side or "").strip().lower()
    excluded = {str(x) for x in (exclude_pos_ids or []) if x}
    entry_dt = _aware(entry_time) if entry_time is not None else None
    before_dt = _aware(closed_before) if closed_before is not None else None

    best_score: Optional[float] = None
    best_parsed: Optional[Dict[str, Any]] = None

    for row in rows or []:
        if not isinstance(row, dict):
            continue
        pos_id = str(row.get("posId") or "").strip()
        c_time_raw = str(row.get("cTime") or "").strip()
        u_time_raw = str(row.get("uTime") or row.get("closeTime") or "").strip()
        # OKX 单向持仓(net)下同一合约历次平仓复用同一个 posId，必须组合 cTime + uTime 才是单笔唯一键
        match_key = f"{pos_id}:{c_time_raw}:{u_time_raw}" if (pos_id or c_time_raw or u_time_raw) else ""
        if match_key and match_key in excluded:
            continue

        row_sym = _canon_sym(row.get("instId") or row.get("symbol"))
        if target_sym and row_sym != target_sym:
            continue

        raw_dir = str(row.get("direction") or row.get("posSide") or "").strip().lower()
        if raw_dir not in ("long", "short"):
            try:
                raw_dir = "short" if float(row.get("openMaxPos") or 0) < 0 else "long"
            except (TypeError, ValueError):
                continue
        if target_side and raw_dir != target_side:
            continue

        open_dt = _ms_to_utc(row.get("cTime"))
        close_dt = _ms_to_utc(row.get("uTime") or row.get("closeTime"))

        # 时间约束：平仓时间不能早于开仓前 10 分钟，也不能晚于复盘检测后 15 分钟
        if entry_dt is not None and close_dt is not None:
            if (close_dt - entry_dt).total_seconds() < -600:
                continue
        if before_dt is not None and close_dt is not None:
            if (close_dt - before_dt).total_seconds() > 900:
                continue

        try:
            open_px = float(row.get("openAvgPx") or 0)
            close_px = float(row.get("closeAvgPx") or 0)
        except (TypeError, ValueError):
            open_px, close_px = 0.0, 0.0
        if close_px <= 0:
            continue

        raw_realized = row.get("realizedPnl")
        raw_gross = row.get("pnl")
        try:
            realized_pnl = float(raw_realized) if str(raw_realized or "").strip() != "" else float(raw_gross or 0)
        except (TypeError, ValueError):
            realized_pnl = 0.0
        try:
            gross_pnl = float(raw_gross) if str(raw_gross or "").strip() != "" else realized_pnl
        except (TypeError, ValueError):
            gross_pnl = realized_pnl

        return_pct: Optional[float] = None
        if str(row.get("pnlRatio") or "").strip() != "":
            try:
                return_pct = round(float(row["pnlRatio"]) * 100.0, 2)
            except (TypeError, ValueError):
                return_pct = None

        fee_val: Optional[float] = None
        if str(row.get("fee") or "").strip() != "":
            try:
                fee_val = float(row["fee"])
            except (TypeError, ValueError):
                fee_val = None
        funding_val: Optional[float] = None
        if str(row.get("fundingFee") or "").strip() != "":
            try:
                funding_val = float(row["fundingFee"])
            except (TypeError, ValueError):
                funding_val = None

        # 综合打分（越小越匹配）：优先开仓均价精确命中，其次开仓/平仓时间最接近
        score = 0.0
        if entry_price and entry_price > 0 and open_px > 0:
            rel_px_diff = abs(open_px - entry_price) / entry_price
            if rel_px_diff > 0.05:
                # 开仓均价偏差 > 5% 视为不是同一笔仓位
                continue
            score += rel_px_diff * 10000.0
        if entry_dt is not None and open_dt is not None:
            score += abs((open_dt - entry_dt).total_seconds()) / 60.0
        if before_dt is not None and close_dt is not None:
            score += max(0.0, (before_dt - close_dt).total_seconds()) / 3600.0

        holding_hours: Optional[float] = None
        if open_dt is not None and close_dt is not None:
            holding_hours = round(max(0.0, (close_dt - open_dt).total_seconds() / 3600.0), 2)

        parsed = {
            "pos_id": pos_id,
            "match_key": match_key,
            "open_avg_price": round(open_px, 6) if open_px > 0 else None,
            "exit_price": round(close_px, 6),
            "realized_pnl": round(realized_pnl, 4),
            "gross_pnl": round(gross_pnl, 4),
            "return_pct": return_pct,
            "fee": fee_val,
            "funding_fee": funding_val,
            "open_time": open_dt,
            "closed_at": close_dt,
            "holding_hours": holding_hours,
            "close_type": str(row.get("type") or ""),
        }
        if best_score is None or score < best_score:
            best_score = score
            best_parsed = parsed

    return best_parsed


@dataclass
class PlaybookStepOutput:
    playbook: Optional[TradingPlaybook]
    decisions: List[Dict[str, Any]] = field(default_factory=list)
    post_mortems: List[TradePostMortem] = field(default_factory=list)
    capital_snapshot: Dict[str, Any] = field(default_factory=dict)
    llm_calls_made: int = 0
    replanned: bool = False
    events: List[Dict[str, Any]] = field(default_factory=list)
    summary: str = ""


class PlaybookCoordinator:
    """统一编排 PlaybookWatcher（零 Token）+ PlaybookCIOAgent（规划/终审/复盘）+ RiskKernel（硬风控）。"""

    def __init__(
        self,
        *,
        agent_id: str,
        session_id: str,
        store: PlaybookStore,
        cio_agent: PlaybookCIOAgent,
        strategy_config: Optional[Dict[str, Any]] = None,
        policy: Optional[HardRiskPolicy] = None,
        watcher: Optional[PlaybookWatcher] = None,
        news_fetcher: Optional[Callable[[Sequence[str], Literal["tactical", "strategic"]], Awaitable[Dict[str, Any]]]] = None,
        closed_position_fetcher: Optional[Callable[[ActionPlanItem], Awaitable[Optional[Dict[str, Any]]]]] = None,
        allow_resting_limit_orders: bool = False,
    ) -> None:
        self.agent_id = str(agent_id)
        self.session_id = str(session_id)
        self.store = store
        self.cio_agent = cio_agent
        self.strategy_config = strategy_config or {}
        self._custom_policy = policy is not None
        self.policy = policy or HardRiskPolicy.from_strategy_config(self.strategy_config)
        self.risk_kernel = RiskKernel(self.policy)
        self.watcher = watcher or PlaybookWatcher()
        self.news_fetcher = news_fetcher
        self.closed_position_fetcher = closed_position_fetcher
        self.allow_resting_limit_orders = bool(allow_resting_limit_orders)
        # 缓存精确平仓价与已实现盈亏，供下一拍 Watcher 检测到平仓后带入复盘
        self._pending_exit_metrics: Dict[str, Dict[str, float]] = {}

    @property
    def _trader_cfg(self) -> Dict[str, Any]:
        raw = self.strategy_config.get("traderConfig")
        return raw if isinstance(raw, dict) else {}

    @property
    def _execution_mode(self) -> str:
        return str(self._trader_cfg.get("executionMode") or "active").strip().lower()

    @property
    def _sniper_mode(self) -> bool:
        return bool(self._trader_cfg.get("sniperMode", False))

    def _is_in_pre_macro_blackout(
        self,
        playbook: Optional[TradingPlaybook],
        macro_events: Optional[Sequence[Dict[str, Any]]],
        now_utc: datetime,
    ) -> bool:
        if not bool(self._trader_cfg.get("enableMacroCalendarGuard", True)):
            return False
        ev_list: List[Dict[str, Any]] = []
        if macro_events is not None:
            ev_list = [dict(ev) for ev in macro_events if isinstance(ev, dict)]
        elif playbook is not None and playbook.macro_calendar_events:
            ev_list = [e.model_dump(mode="json") for e in playbook.macro_calendar_events]
        now_ts = now_utc.timestamp()
        for ev in ev_list:
            if not ev.get("is_tier1_crypto_event"):
                continue
            ev_ts = int(ev.get("timestamp") or 0)
            if ev_ts <= 0:
                continue
            d_min = (ev_ts - now_ts) / 60.0
            if 0.0 < d_min <= 15.0:
                return True
        return False

    def _submit_sniper_plan_entry(
        self,
        *,
        target_plan: ActionPlanItem,
        playbook: TradingPlaybook,
        snapshot: Any,
        account: Any,
        capital_snapshot: Dict[str, Any],
        now_utc: datetime,
        mode: Literal["resting_limit", "direct_market"],
        decisions: List[Dict[str, Any]],
        events: List[Dict[str, Any]],
        triggered_groups_done: set[str],
        trigger_reason_hint: Optional[str] = None,
    ) -> bool:
        """极简 4H+ 狙击直连入场（0 LLM 终审）：直接提交 Maker 预挂限价单或突破直连单，100% 过硬风控核验。"""
        # 震荡区间允许同 scenario_group 挂出多/空相反方向双边 Maker 限价单（任一侧成交后由 mark_plan_filled 自动撤另一侧实现 OCO 互斥）；
        # 同方向重复挂单或市价直连仍严格去重。
        dedup_key = (
            f"{target_plan.scenario_group}:{target_plan.direction}"
            if mode == "resting_limit"
            else target_plan.scenario_group
        )
        if dedup_key in triggered_groups_done:
            return False
        if target_plan.status != "watching":
            return False
        if _find_position(account, target_plan.symbol, target_plan.direction) is not None:
            return False

        prices = getattr(snapshot, "prices", None) or {}
        cur_px = float(prices.get(target_plan.symbol) or 0.0)
        mid_px = round((float(target_plan.entry_zone_low) + float(target_plan.entry_zone_high)) / 2.0, 6)
        ref_px_guard = mid_px if mode == "resting_limit" else (cur_px or mid_px)

        vacuum_block = self._check_post_stop_vacuum_guard(
            plan=target_plan,
            playbook=playbook,
            ref_price=ref_px_guard,
            now_utc=now_utc,
        )
        if vacuum_block:
            target_plan.entry_defer_until = now_utc + timedelta(minutes=20)
            target_plan.status_reason = vacuum_block
            events.append({
                "type": "entry_vacuum_guard_deferred",
                "symbol": target_plan.symbol,
                "plan_id": target_plan.plan_id,
                "reason": vacuum_block,
            })
            return True

        grade_tag = target_plan.sniper_grade or target_plan.trend_alignment
        if mode == "resting_limit":
            is_maker_resting = (
                (target_plan.direction == "short" and cur_px > 0 and cur_px < mid_px * 0.9997)
                or (target_plan.direction == "long" and cur_px > 0 and cur_px > mid_px * 1.0003)
            )
            use_post_only = bool(self._trader_cfg.get("usePostOnlyForPullback", True))
            ord_type = "post_only" if (is_maker_resting and use_post_only) else "limit"
            confirm_reason = f"极简狙击直挂 Maker 限价单 @ {mid_px}（{grade_tag}，0 盘中 LLM 干预）"
            candidate = self._build_entry_decision(
                plan=target_plan,
                playbook=playbook,
                snapshot=snapshot,
                account=account,
                capital_snapshot=capital_snapshot,
                confirm_reason=confirm_reason,
                force_limit_price=mid_px,
                override_order_type=ord_type,
                override_expires_at=target_plan.expires_at,
            )
            if candidate is not None:
                candidate["execution_role"] = "playbook_resting_limit"
        else:
            if trigger_reason_hint:
                confirm_reason = f"极简狙击右侧确认执行：{trigger_reason_hint}（{grade_tag}，0 盘中 LLM 干预）"
            else:
                confirm_reason = f"极简狙击突破直连执行（{grade_tag}，0 盘中 LLM 干预）"
            candidate = self._build_entry_decision(
                plan=target_plan,
                playbook=playbook,
                snapshot=snapshot,
                account=account,
                capital_snapshot=capital_snapshot,
                confirm_reason=confirm_reason,
                override_order_type="market",
            )

        if candidate is None:
            target_plan.status = "paused"
            target_plan.status_reason = "可用预算或止损距离不足，暂缓本次直挂"
            events.append({
                "type": "entry_budget_insufficient",
                "symbol": target_plan.symbol,
                "plan_id": target_plan.plan_id,
            })
            return True

        risk_eval = self.risk_kernel.evaluate(candidate, account, prices)
        if not risk_eval.approved or not risk_eval.approved_decision:
            reason_text = "; ".join(v.message for v in risk_eval.violations)
            target_plan.status_reason = f"RiskKernel 拦截：{reason_text}"
            events.append({
                "type": "entry_risk_rejected",
                "symbol": target_plan.symbol,
                "plan_id": target_plan.plan_id,
                "reason": reason_text,
            })
            return True

        approved = dict(risk_eval.approved_decision)
        approved["risk_evaluation"] = risk_eval.to_dict()
        if self._execution_mode == "shadow":
            approved["shadow_only"] = True
            target_plan.status_reason = f"Shadow 模式模拟通过直挂：{confirm_reason}"
            events.append({
                "type": "entry_shadow_approved",
                "symbol": target_plan.symbol,
                "plan_id": target_plan.plan_id,
                "quantity": approved.get("quantity"),
                "reason": confirm_reason,
            })
            return True

        target_plan.status = "confirming"
        target_plan.status_reason = confirm_reason
        decisions.append(approved)
        triggered_groups_done.add(dedup_key)
        events.append({
            "type": "sniper_resting_limit_submitted" if mode == "resting_limit" else "sniper_direct_entry_submitted",
            "symbol": target_plan.symbol,
            "plan_id": target_plan.plan_id,
            "sniper_grade": grade_tag,
            "quantity": approved.get("quantity"),
            "leverage": approved.get("leverage"),
            "order_type": approved.get("order_type"),
            "limit_price": approved.get("limit_price"),
            "reason": confirm_reason,
        })
        return True

    def _authorized_symbols(self, snapshot: Any) -> List[str]:
        syms = list(self.policy.allowed_symbols or self.strategy_config.get("symbols") or [])
        if not syms and getattr(snapshot, "prices", None):
            syms = list(snapshot.prices.keys())
        return [str(s).strip().upper() for s in syms if str(s).strip()]

    async def step(
        self,
        *,
        snapshot: Any,
        account: Any,
        now: Optional[datetime] = None,
        research_context: Optional[Dict[str, Any]] = None,
        has_new_news: bool = False,
        force_replan: bool = False,
        force_replan_scope: Literal["tactical", "strategic"] = "tactical",
        force_replan_reason: str = "人工触发重估计划表",
        pending_orders: Optional[Sequence[Dict[str, Any]]] = None,
        macro_events: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> PlaybookStepOutput:
        now_utc = _aware(now or getattr(snapshot, "timestamp", None))
        if not self._custom_policy:
            self.policy = HardRiskPolicy.from_strategy_config(self.strategy_config)
            self.risk_kernel = RiskKernel(self.policy)
        playbook = await self.store.get_latest_playbook(self.session_id)

        raw_directives = await self.store.list_directives(self.agent_id, only_active=False)
        active_directives: List[CommitteeDirective] = [
            d
            for d in raw_directives
            if d.active and (d.expires_at is None or _aware(d.expires_at) > now_utc)
        ]
        lessons = await self.store.list_lessons(self.agent_id, only_enabled=True)
        prev_cap_posture = (
            str(playbook.capital_plan.capital_posture or "")
            if playbook is not None
            else None
        )
        capital_snapshot = compute_capital_snapshot(
            account,
            self.strategy_config,
            self.policy,
            previous_posture=prev_cap_posture,
        )

        tactical_hours = int(self._trader_cfg.get("tacticalReviewHours") or 12)
        strategic_days = int(self._trader_cfg.get("strategicReviewDays") or 7)
        prev_plan_status_by_id: Dict[str, str] = (
            {p.plan_id: p.status for p in playbook.action_plans}
            if playbook is not None
            else {}
        )
        watcher_res = self.watcher.evaluate(
            playbook=playbook,
            snapshot=snapshot,
            account=account,
            capital_snapshot=capital_snapshot,
            now=now_utc,
            active_directives=active_directives,
            has_new_news=has_new_news,
            tactical_review_hours=tactical_hours,
            strategic_review_days=strategic_days,
            trader_config=self._trader_cfg,
            pending_orders=pending_orders,
            macro_events=macro_events,
        )

        current_playbook = watcher_res.updated_playbook
        playbook_dirty = bool(watcher_res.playbook_changed)
        decisions: List[Dict[str, Any]] = []
        post_mortems: List[TradePostMortem] = []
        events: List[Dict[str, Any]] = []
        llm_calls_made = 0
        replanned = False

        # 0. 记录已自动成交的预挂限价单，并执行 Watcher 触发的撤单动作（过期/失效/互斥）
        for filled_plan in watcher_res.filled_resting_plans:
            events.append({
                "type": "resting_limit_filled",
                "symbol": filled_plan.symbol,
                "plan_id": filled_plan.plan_id,
                "order_id": filled_plan.resting_order_id,
                "entry_price": filled_plan.entry_price,
                "quantity": filled_plan.entry_quantity,
            })

        for fired_trig in watcher_res.fired_wakeup_triggers:
            events.append({
                "type": "wakeup_trigger_fired",
                "trigger_id": fired_trig.trigger_id,
                "symbol": fired_trig.symbol,
                "kind": fired_trig.kind,
                "purpose": fired_trig.purpose,
                "label": fired_trig.label,
                "reason": fired_trig.triggered_reason,
            })

        if current_playbook is not None and prev_plan_status_by_id:
            for p_item in current_playbook.action_plans:
                old_st = prev_plan_status_by_id.get(p_item.plan_id)
                if old_st and old_st != p_item.status and p_item.status in {"expired", "invalidated"}:
                    events.append({
                        "type": "plan_expired" if p_item.status == "expired" else "plan_invalidated",
                        "symbol": p_item.symbol,
                        "plan_id": p_item.plan_id,
                        "reason": p_item.status_reason or ("计划到期未触发自动作废" if p_item.status == "expired" else "触及失效价自动作废"),
                    })

        for cancel_act in watcher_res.cancel_order_actions:
            decisions.append({
                "action": "cancel_order",
                "symbol": cancel_act["symbol"],
                "order_id": cancel_act["order_id"],
                "plan_id": cancel_act.get("plan_id"),
                "reason": cancel_act.get("reason") or "PlaybookWatcher 自动撤单",
                "source": "playbook_watcher",
            })
            events.append({
                "type": "resting_order_cancel_requested",
                "symbol": cancel_act["symbol"],
                "plan_id": cancel_act.get("plan_id"),
                "order_id": cancel_act["order_id"],
                "reason": cancel_act.get("reason"),
            })

        # 0.15 人工锁定主计划证伪熔断处置：立即撤除在途未成交预挂单；alert_and_pause 模式下暂停全部待触发计划等待人工指示
        if watcher_res.manual_lock_breached and current_playbook is not None:
            breach_msg = watcher_res.manual_lock_breach_reason or "主计划触及战略证伪线"
            already_cxl_ids = {
                str(d.get("order_id") or "")
                for d in decisions
                if d.get("action") == "cancel_order" and d.get("order_id")
            }
            for p_item in current_playbook.action_plans:
                if p_item.status == "order_resting":
                    if p_item.resting_order_id and str(p_item.resting_order_id) not in already_cxl_ids:
                        decisions.append({
                            "action": "cancel_order",
                            "symbol": p_item.symbol,
                            "order_id": str(p_item.resting_order_id),
                            "plan_id": p_item.plan_id,
                            "reason": f"[主计划证伪熔断] {breach_msg}，自动撤除在途预挂单",
                            "source": "playbook_manual_lock_breach",
                        })
                        already_cxl_ids.add(str(p_item.resting_order_id))
                    p_item.status = "voided"
                    p_item.resting_order_id = None
                    p_item.status_reason = f"主计划触发证伪熔断自动撤单：{breach_msg}"
                    playbook_dirty = True
                elif p_item.status == "watching" and current_playbook.manual_lock:
                    p_item.status = "paused"
                    p_item.status_reason = f"主计划触发证伪熔断自动暂停：{breach_msg}"
                    playbook_dirty = True

            events.append({
                "type": (
                    "manual_lock_breached_paused"
                    if current_playbook.manual_lock
                    else "manual_lock_breached_handover"
                ),
                "reason": breach_msg,
                "breached_at": (
                    current_playbook.manual_lock_breached_at.isoformat()
                    if current_playbook.manual_lock_breached_at
                    else now_utc.isoformat()
                ),
                "policy": current_playbook.manual_lock_breach_policy,
            })

        # 0.2 达标瞬间锁利（已移除 48h 强制冷静锁定期）：首次跨入 goal_achieved 且扣减预估平仓成本后仍稳过目标线时，全平并撤销在途挂单锁住利润
        goal_flattened_symbols: set[str] = set()
        if current_playbook is not None:
            cur_posture_now = str(capital_snapshot.get("capital_posture") or "")
            prev_posture_now = str(current_playbook.capital_plan.capital_posture or "")
            if cur_posture_now == "goal_achieved" and prev_posture_now != "goal_achieved":
                open_positions = (
                    [
                        p
                        for p in list(account.get_all_positions() or [])
                        if float(getattr(p, "quantity", 0) or 0.0) > 0
                        and str(getattr(p, "symbol", "") or "").strip()
                    ]
                    if hasattr(account, "get_all_positions")
                    else []
                )
                prices_map = getattr(snapshot, "prices", None) or {}
                est_close_cost = 0.0
                for open_pos in open_positions:
                    p_qty = float(getattr(open_pos, "quantity", 0) or 0.0)
                    p_sym = str(getattr(open_pos, "symbol", "") or "").upper()
                    p_px = float(
                        prices_map.get(p_sym)
                        or getattr(open_pos, "mark_price", 0)
                        or getattr(open_pos, "entry_price", 0)
                        or 0.0
                    )
                    if p_qty > 0 and p_px > 0:
                        est_close_cost += p_qty * p_px * 0.0010
                init_cap_g = float(capital_snapshot.get("initial_capital_usdt") or 0.0)
                target_prof_g = float(capital_snapshot.get("target_profit_usdt") or 0.0)
                cur_eq_g = float(capital_snapshot.get("current_equity_usdt") or 0.0)
                net_goal_cleared = (
                    not open_positions
                    or target_prof_g <= 0
                    or init_cap_g <= 0
                    or (cur_eq_g - est_close_cost) >= (init_cap_g + target_prof_g)
                )
                if net_goal_cleared:
                    if bool(self._trader_cfg.get("flattenOnGoalAchieved", True)) and self._execution_mode != "shadow":
                        for open_pos in open_positions:
                            p_qty = float(getattr(open_pos, "quantity", 0) or 0.0)
                            p_sym = str(getattr(open_pos, "symbol", "") or "").upper()
                            p_side = str(getattr(open_pos, "side", "long") or "long").lower()
                            if p_qty > 0 and p_sym:
                                goal_flattened_symbols.add(p_sym)
                                decisions.append({
                                    "action": "close_long" if p_side == "long" else "close_short",
                                    "symbol": p_sym,
                                    "quantity": p_qty,
                                    "order_type": "market",
                                    "reason": "[达标瞬间铁律] 账户已达成 100% 阶段盈利目标，立即全平锁利",
                                    "source": "playbook_goal_lockout",
                                })
                        already_cxl = {str(d.get("order_id") or "") for d in decisions if d.get("action") == "cancel_order"}
                        for r_p in current_playbook.action_plans:
                            if r_p.status == "order_resting" and r_p.resting_order_id and str(r_p.resting_order_id) not in already_cxl:
                                decisions.append({
                                    "action": "cancel_order",
                                    "symbol": r_p.symbol,
                                    "order_id": str(r_p.resting_order_id),
                                    "plan_id": r_p.plan_id,
                                    "reason": "[达标瞬间铁律] 阶段盈利已达标，撤销在途预挂单锁利",
                                    "source": "playbook_goal_lockout",
                                })
                                r_p.status = "voided"
                                r_p.resting_order_id = None
                                r_p.status_reason = "阶段盈利已达标，达标铁律自动撤单锁利"
                                playbook_dirty = True
                    events.append({
                        "type": "goal_achieved_lockout_activated",
                        "cooldown_hours": 0,
                        "cooldown_until": None,
                        "firewall_locked_usdt": capital_snapshot.get("firewall_locked_usdt"),
                    })

        # 1. 处理 0 延迟自动保护动作（TP1 减仓移保本 / TP2 全平，仅在未托管交易所原生 OCO 时触发）
        for act in watcher_res.auto_actions:
            if str(act.get("symbol") or "").upper() in goal_flattened_symbols:
                continue
            decision = self._build_auto_exit_decision(act, current_playbook)
            risk_eval = self.risk_kernel.evaluate(decision, account, getattr(snapshot, "prices", None) or {})
            if risk_eval.approved and risk_eval.approved_decision:
                approved = dict(risk_eval.approved_decision)
                approved["risk_evaluation"] = risk_eval.to_dict()
                decisions.append(approved)
                events.append({
                    "type": act["kind"],
                    "symbol": act["symbol"],
                    "plan_id": act["plan_id"],
                    "reason": act["reason"],
                })
            else:
                events.append({
                    "type": "auto_action_rejected",
                    "symbol": act["symbol"],
                    "plan_id": act["plan_id"],
                    "violations": [v.to_dict() for v in risk_eval.violations],
                })

        # 1.5 处理持仓期间触发的 AI 防守唤醒哨兵（position_guard，如破位单重新站回关键位收盘主动减仓/离场）
        if watcher_res.position_guard_triggers and current_playbook is not None:
            for g_trig in watcher_res.position_guard_triggers:
                g_sym = str(g_trig.symbol or "").upper()
                if not g_sym:
                    continue
                linked_p = (
                    self._find_plan(current_playbook, g_trig.linked_plan_id)
                    if g_trig.linked_plan_id
                    else next(
                        (
                            p
                            for p in current_playbook.action_plans
                            if p.symbol == g_sym and p.status in {"in_position", "tp1_hit"}
                        ),
                        None,
                    )
                )
                pref_side = linked_p.direction if linked_p is not None else None
                pos = _find_any_position(account, g_sym, preferred_side=pref_side)
                if pos is None:
                    continue
                pos_side = str(getattr(pos, "side", "") or pref_side or "long").lower()
                pos_qty = float(getattr(pos, "quantity", 0) or 0.0)
                if pos_qty <= 0:
                    continue

                guard_res = await self.cio_agent.review_active_position(
                    trigger=g_trig,
                    plan=linked_p,
                    position=pos,
                    playbook=current_playbook,
                    snapshot=snapshot,
                    account=account,
                    capital_snapshot=capital_snapshot,
                    directives=active_directives,
                    lessons=lessons,
                    as_of=now_utc,
                )
                llm_calls_made += 1

                if guard_res.decision in {"close", "reduce"} and self._execution_mode != "shadow":
                    require_htf_close_guard = bool(
                        self._trader_cfg.get("requireCandleCloseForPositionGuard", True)
                    )
                    is_pre_tp1 = (
                        linked_p is not None
                        and linked_p.status == "in_position"
                        and linked_p.tp1_executed_at is None
                    )
                    if require_htf_close_guard and is_pre_tp1 and g_trig.kind == "price_cross":
                        # P1-2 纵深防御：TP1 达成前，严禁盘中未收线 price_cross 直接发出市价减仓/割肉，强制尊重交易所硬止损
                        linked_p.status_reason = (
                            f"持仓哨兵拦截盘中未收线主动{'平仓' if guard_res.decision == 'close' else '减仓'}，"
                            "尊重交易所硬止损直至 1H/4H 收盘确认"
                        )
                        playbook_dirty = True
                        events.append({
                            "type": "position_guard_intraday_exit_blocked",
                            "symbol": g_sym,
                            "trigger_id": g_trig.trigger_id,
                            "plan_id": linked_p.plan_id,
                            "blocked_decision": guard_res.decision,
                            "reason": guard_res.reason,
                        })
                        continue

                    is_full_close = guard_res.decision == "close"
                    exec_qty = pos_qty if is_full_close else round(pos_qty * float(guard_res.reduce_ratio), 8)
                    act_name = (
                        ("close_long" if pos_side == "long" else "close_short")
                        if is_full_close
                        else ("reduce_long" if pos_side == "long" else "reduce_short")
                    )
                    guard_dec: Dict[str, Any] = {
                        "action": act_name,
                        "symbol": g_sym,
                        "quantity": exec_qty,
                        "order_type": "market",
                        "reason": f"[持仓哨兵 {g_trig.label}] {guard_res.reason}",
                        "source": "playbook_position_guard",
                        "plan_id": linked_p.plan_id if linked_p else None,
                        "playbook_id": current_playbook.playbook_id,
                        "playbook_version": current_playbook.version,
                    }
                    if not is_full_close and guard_res.new_stop_loss_price:
                        guard_dec["move_sl_to_breakeven"] = True
                        guard_dec["breakeven_sl_price"] = guard_res.new_stop_loss_price
                        if linked_p is not None:
                            linked_p.current_stop_loss = guard_res.new_stop_loss_price
                            playbook_dirty = True
                    if not is_full_close and linked_p and linked_p.tp2_price:
                        guard_dec["tp2_price"] = linked_p.tp2_price

                    r_eval = self.risk_kernel.evaluate(
                        guard_dec,
                        account,
                        getattr(snapshot, "prices", None) or {},
                    )
                    if r_eval.approved and r_eval.approved_decision:
                        approved_g = dict(r_eval.approved_decision)
                        approved_g["risk_evaluation"] = r_eval.to_dict()
                        decisions.append(approved_g)
                        if linked_p is not None:
                            linked_p.status_reason = f"持仓哨兵主动{'离场' if is_full_close else '减仓'}：{guard_res.reason}"
                            playbook_dirty = True
                        events.append({
                            "type": "position_guard_action_approved",
                            "symbol": g_sym,
                            "trigger_id": g_trig.trigger_id,
                            "plan_id": linked_p.plan_id if linked_p else None,
                            "decision": guard_res.decision,
                            "quantity": approved_g.get("quantity"),
                            "reason": guard_res.reason,
                        })
                    else:
                        rej_txt = "; ".join(v.message for v in r_eval.violations)
                        events.append({
                            "type": "position_guard_risk_rejected",
                            "symbol": g_sym,
                            "trigger_id": g_trig.trigger_id,
                            "plan_id": linked_p.plan_id if linked_p else None,
                            "decision": guard_res.decision,
                            "reason": rej_txt or "RiskKernel 拦截持仓防守动作",
                        })
                elif guard_res.decision == "tighten_sl" and guard_res.new_stop_loss_price:
                    if linked_p is not None:
                        linked_p.current_stop_loss = guard_res.new_stop_loss_price
                        linked_p.status_reason = f"持仓哨兵收紧止损至 {guard_res.new_stop_loss_price}：{guard_res.reason}"
                        playbook_dirty = True
                    events.append({
                        "type": "position_guard_tighten_sl",
                        "symbol": g_sym,
                        "side": pos_side,
                        "trigger_id": g_trig.trigger_id,
                        "plan_id": linked_p.plan_id if linked_p else None,
                        "new_stop_loss_price": guard_res.new_stop_loss_price,
                        "tp2_price": linked_p.tp2_price if linked_p else None,
                        "reason": guard_res.reason,
                    })
                else:
                    if linked_p is not None:
                        linked_p.status_reason = f"持仓哨兵复核维持持有：{guard_res.reason}"
                        playbook_dirty = True
                    events.append({
                        "type": "position_guard_held",
                        "symbol": g_sym,
                        "trigger_id": g_trig.trigger_id,
                        "plan_id": linked_p.plan_id if linked_p else None,
                        "reason": guard_res.reason,
                    })

        # 1.8 处理持仓浮盈滚仓触发（倒金字塔 add_long / add_short + 强制锁死零本金风险移动止损）
        if watcher_res.scale_in_triggers and current_playbook is not None:
            cur_posture_si = str(capital_snapshot.get("capital_posture") or "normal_accumulation")
            for si in watcher_res.scale_in_triggers:
                si_plan_ref: ActionPlanItem = si["plan"]
                si_step_ref: ScaleInStep = si["step"]
                target_plan = self._find_plan(current_playbook, si_plan_ref.plan_id)
                if target_plan is None or target_plan.status != "in_position":
                    continue
                target_step = self._find_scale_in_step(target_plan, si_step_ref.step_id)
                if target_step is None or target_step.status != "pending":
                    continue

                if cur_posture_si in {"defensive_drawdown", "goal_achieved"}:
                    target_step.status = "skipped"
                    target_step.status_reason = f"当前资金姿态 {cur_posture_si}，风控自动跳过本次浮盈滚仓"
                    playbook_dirty = True
                    events.append({
                        "type": "scale_in_skipped",
                        "symbol": target_plan.symbol,
                        "plan_id": target_plan.plan_id,
                        "step_id": target_step.step_id,
                        "reason": target_step.status_reason,
                    })
                    continue

                pos_live = _find_position(account, target_plan.symbol, target_plan.direction)
                if pos_live is None:
                    continue

                si_reason = target_step.note or f"第 {target_step.step_index} 阶浮盈滚仓触发（浮盈 {si.get('floating_profit_pct', 0):.2f}%）"
                if target_step.require_confirmation:
                    si_confirm = await self.cio_agent.confirm_scale_in_trigger(
                        plan=target_plan,
                        step=target_step,
                        position=pos_live,
                        playbook=current_playbook,
                        snapshot=snapshot,
                        account=account,
                        capital_snapshot=capital_snapshot,
                        directives=active_directives,
                        lessons=lessons,
                        as_of=now_utc,
                    )
                    llm_calls_made += 1
                    if si_confirm.decision == "skip":
                        target_step.status = "skipped"
                        target_step.status_reason = f"滚仓终审跳过：{si_confirm.reason}"
                        playbook_dirty = True
                        events.append({
                            "type": "scale_in_skipped",
                            "symbol": target_plan.symbol,
                            "plan_id": target_plan.plan_id,
                            "step_id": target_step.step_id,
                            "reason": si_confirm.reason,
                        })
                        continue
                    if si_confirm.decision == "wait":
                        target_step.status_reason = f"滚仓终审暂缓观察：{si_confirm.reason}"
                        playbook_dirty = True
                        events.append({
                            "type": "scale_in_deferred",
                            "symbol": target_plan.symbol,
                            "plan_id": target_plan.plan_id,
                            "step_id": target_step.step_id,
                            "reason": si_confirm.reason,
                        })
                        continue
                    if si_confirm.decision == "adjust":
                        if si_confirm.adjusted_size_ratio is not None:
                            target_step.size_ratio_to_initial = float(si_confirm.adjusted_size_ratio)
                        if si_confirm.adjusted_trailing_stop_loss is not None:
                            target_step.trailing_stop_loss_price = float(si_confirm.adjusted_trailing_stop_loss)
                        playbook_dirty = True
                    si_reason = si_confirm.reason or si_reason

                si_candidate, si_err = self._build_scale_in_decision(
                    plan=target_plan,
                    step=target_step,
                    position=pos_live,
                    playbook=current_playbook,
                    snapshot=snapshot,
                    account=account,
                    capital_snapshot=capital_snapshot,
                    confirm_reason=si_reason,
                )
                if si_candidate is None:
                    target_step.status_reason = si_err or "浮盈安全垫或可用保证金不足，暂缓本次滚仓"
                    playbook_dirty = True
                    events.append({
                        "type": "scale_in_blocked",
                        "symbol": target_plan.symbol,
                        "plan_id": target_plan.plan_id,
                        "step_id": target_step.step_id,
                        "reason": target_step.status_reason,
                    })
                    continue

                si_risk = self.risk_kernel.evaluate(
                    si_candidate,
                    account,
                    getattr(snapshot, "prices", None) or {},
                )
                if not si_risk.approved or not si_risk.approved_decision:
                    rej_msg = "; ".join(v.message for v in si_risk.violations)
                    target_step.status_reason = f"RiskKernel 拦截滚仓：{rej_msg}"
                    playbook_dirty = True
                    events.append({
                        "type": "scale_in_risk_rejected",
                        "symbol": target_plan.symbol,
                        "plan_id": target_plan.plan_id,
                        "step_id": target_step.step_id,
                        "reason": rej_msg,
                    })
                    continue

                approved_si = dict(si_risk.approved_decision)
                approved_si["risk_evaluation"] = si_risk.to_dict()
                if self._execution_mode == "shadow":
                    approved_si["shadow_only"] = True
                    target_step.status_reason = f"Shadow 模式模拟通过第 {target_step.step_index} 阶滚仓：{si_reason}"
                    playbook_dirty = True
                    events.append({
                        "type": "scale_in_shadow_approved",
                        "symbol": target_plan.symbol,
                        "plan_id": target_plan.plan_id,
                        "step_id": target_step.step_id,
                        "quantity": approved_si.get("quantity"),
                        "new_stop_loss_price": approved_si.get("stop_loss_price"),
                        "reason": si_reason,
                    })
                else:
                    target_step.status = "confirming"
                    target_step.triggered_at = now_utc
                    target_step.status_reason = f"第 {target_step.step_index} 阶浮盈滚仓已派发（新止损 {approved_si.get('stop_loss_price')}）"
                    playbook_dirty = True
                    decisions.append(approved_si)
                    events.append({
                        "type": "scale_in_confirmed",
                        "symbol": target_plan.symbol,
                        "plan_id": target_plan.plan_id,
                        "step_id": target_step.step_id,
                        "step_index": target_step.step_index,
                        "quantity": approved_si.get("quantity"),
                        "leverage": approved_si.get("leverage"),
                        "new_stop_loss_price": approved_si.get("stop_loss_price"),
                        "reason": si_reason,
                    })

        # 2. 处理已结束持仓的闭环复盘与经验提炼
        max_lessons = int(self._trader_cfg.get("maxLessons") or 20)
        if watcher_res.closed_plans and current_playbook is not None:
            all_lessons = await self.store.list_lessons(self.agent_id, only_enabled=False)
            for closed_plan in watcher_res.closed_plans:
                cached_exit = self._pending_exit_metrics.pop(closed_plan.plan_id, None)
                if cached_exit:
                    if cached_exit.get("exit_price"):
                        closed_plan.closed_price = cached_exit["exit_price"]
                    if "realized_pnl" in cached_exit:
                        closed_plan.realized_pnl = cached_exit["realized_pnl"]

                # 优先以交易所真实历史仓位（OKX positions-history）回填精准开/平仓均价、含费净盈亏、真实收益率与平仓时间
                exchange_metrics: Optional[Dict[str, Any]] = None
                if self.closed_position_fetcher is not None:
                    try:
                        exchange_metrics = await asyncio.wait_for(
                            self.closed_position_fetcher(closed_plan),
                            timeout=12.0,
                        )
                    except Exception as exc:
                        logger.warning("PlaybookCoordinator 拉取交易所已平仓位对账失败（回退本地估算）: %s", exc)
                if isinstance(exchange_metrics, dict):
                    if exchange_metrics.get("open_avg_price"):
                        closed_plan.entry_price = float(exchange_metrics["open_avg_price"])
                    if exchange_metrics.get("exit_price"):
                        closed_plan.closed_price = float(exchange_metrics["exit_price"])
                    if exchange_metrics.get("realized_pnl") is not None:
                        closed_plan.realized_pnl = float(exchange_metrics["realized_pnl"])
                    if isinstance(exchange_metrics.get("open_time"), datetime):
                        closed_plan.entry_time = exchange_metrics["open_time"]
                    if isinstance(exchange_metrics.get("closed_at"), datetime):
                        closed_plan.closed_at = exchange_metrics["closed_at"]

                if cached_exit or exchange_metrics:
                    # 同步写回 current_playbook 中对应条目
                    for p in current_playbook.action_plans:
                        if p.plan_id == closed_plan.plan_id:
                            p.entry_price = closed_plan.entry_price
                            p.entry_time = closed_plan.entry_time
                            p.closed_price = closed_plan.closed_price
                            p.closed_at = closed_plan.closed_at
                            p.realized_pnl = closed_plan.realized_pnl
                            playbook_dirty = True
                            break

                # 始终记录确定性平仓战绩（供 0-Token 连损 0.5x 止血与主脑绩效摘要使用）
                pnl_val_det = round(float(closed_plan.realized_pnl or 0.0), 4)
                outcome_record = {
                    "symbol": closed_plan.symbol,
                    "direction": closed_plan.direction,
                    "entry_price": float(closed_plan.entry_price or 0.0),
                    "exit_price": float(closed_plan.closed_price or closed_plan.stop_loss_price or 0.0),
                    "realized_pnl": pnl_val_det,
                    "closed_at": _aware(closed_plan.closed_at or now_utc).isoformat(),
                    "plan_id": closed_plan.plan_id,
                    "trend_alignment": getattr(closed_plan, "trend_alignment", "with_macro"),
                }
                current_playbook.recent_trade_outcomes = (
                    list(current_playbook.recent_trade_outcomes) + [outcome_record]
                )[-10:]
                playbook_dirty = True

                if self._sniper_mode:
                    # 极简狙击模式：0 LLM 自动复盘，仅记录确定性战绩与止损记录，省去情绪化反思与 Token 开销
                    if pnl_val_det < 0:
                        current_playbook.recent_stop_outs = (
                            list(current_playbook.recent_stop_outs) + [outcome_record]
                        )[-10:]
                    events.append({
                        "type": "trade_closed_recorded",
                        "symbol": closed_plan.symbol,
                        "plan_id": closed_plan.plan_id,
                        "outcome": "win" if pnl_val_det > 0 else ("loss" if pnl_val_det < 0 else "breakeven"),
                        "realized_pnl": pnl_val_det,
                    })
                    continue

                review, _upserts, _retired_ids = await self.cio_agent.review_closed_trade(
                    closed_plan=closed_plan,
                    playbook=current_playbook,
                    existing_lessons=all_lessons,
                    as_of=now_utc,
                    max_lessons=max_lessons,
                    exchange_metrics=exchange_metrics,
                )
                llm_calls_made += 1
                await self.store.save_post_mortem(review)
                post_mortems.append(review)
                if float(review.realized_pnl or 0.0) < 0:
                    stop_record = {
                        "symbol": closed_plan.symbol,
                        "direction": closed_plan.direction,
                        "exit_price": float(closed_plan.closed_price or closed_plan.stop_loss_price or 0.0),
                        "entry_price": float(closed_plan.entry_price or 0.0),
                        "realized_pnl": round(float(review.realized_pnl or 0.0), 4),
                        "closed_at": _aware(closed_plan.closed_at or now_utc).isoformat(),
                        "plan_id": closed_plan.plan_id,
                    }
                    current_playbook.recent_stop_outs = (list(current_playbook.recent_stop_outs) + [stop_record])[-10:]
                    playbook_dirty = True
                events.append({
                    "type": "post_mortem_completed",
                    "symbol": review.symbol,
                    "plan_id": review.action_plan_id,
                    "outcome": review.outcome,
                    "realized_pnl": review.realized_pnl,
                    "discipline_score": review.discipline_score,
                    "lessons_updated": 0,
                    "lessons_retired": 0,
                })
            lessons = [ls for ls in all_lessons if ls.enabled]

        # 3. 处理触达预设入场点位的计划（极简狙击模式走 0-LLM 直挂/直连；传统模式走 1 次快速终审确认）
        triggered_groups_done = set()
        entry_approved_count = 0
        manual_locked_preview = bool(current_playbook is not None and getattr(current_playbook, "manual_lock", False))
        will_replan_this_step = bool(
            force_replan
            or (not manual_locked_preview and (watcher_res.needs_replan or current_playbook is None))
        )
        # 若本拍即将执行 Step 4 重绘新版计划表，跳过 Step 3 对旧计划表 direct_resting_entries 的挂单，
        # 避免刚提交的旧表挂单处于 confirming 过渡态被误带入新版计划表。
        if current_playbook is not None and watcher_res.direct_resting_entries and not will_replan_this_step:
            for rest_plan in watcher_res.direct_resting_entries:
                target_plan = self._find_plan(current_playbook, rest_plan.plan_id)
                if target_plan is None:
                    continue
                if self._submit_sniper_plan_entry(
                    target_plan=target_plan,
                    playbook=current_playbook,
                    snapshot=snapshot,
                    account=account,
                    capital_snapshot=capital_snapshot,
                    now_utc=now_utc,
                    mode="resting_limit",
                    decisions=decisions,
                    events=events,
                    triggered_groups_done=triggered_groups_done,
                ):
                    playbook_dirty = True
        if current_playbook is not None and watcher_res.direct_market_entries:
            for mkt_plan in watcher_res.direct_market_entries:
                target_plan = self._find_plan(current_playbook, mkt_plan.plan_id)
                if target_plan is None:
                    continue
                if self._submit_sniper_plan_entry(
                    target_plan=target_plan,
                    playbook=current_playbook,
                    snapshot=snapshot,
                    account=account,
                    capital_snapshot=capital_snapshot,
                    now_utc=now_utc,
                    mode="direct_market",
                    decisions=decisions,
                    events=events,
                    triggered_groups_done=triggered_groups_done,
                    trigger_reason_hint=mkt_plan.status_reason,
                ):
                    playbook_dirty = True
                    entry_approved_count += 1
        # 统一计算物理静默状态（紧急熔断 Kill Switch / 净值不足最小下单额 / 硬回撤熔断），防止空烧 LLM Token
        kill_switch_on = bool(self.policy.kill_switch)
        dd_pct_now = float(capital_snapshot.get("drawdown_pct") or 0.0)
        max_dd_hard = float(self.policy.max_drawdown_pct or 0.0)
        has_open_pos = bool(account.get_all_positions()) if hasattr(account, "get_all_positions") else False
        dd_frozen = bool(not has_open_pos and max_dd_hard > 0 and dd_pct_now >= max_dd_hard)
        equity_now = float(capital_snapshot.get("current_equity_usdt") or getattr(account, "equity", 0) or 0.0)
        avail_now = float(capital_snapshot.get("available_balance_usdt") or getattr(account, "balance", 0) or 0.0)
        min_notional_f = float(getattr(self.policy, "min_order_notional", 0) or 0.0)
        max_possible_notional = max(0.0, avail_now) * float(self.policy.max_leverage or 1.0)
        insufficient_funds = bool(
            not has_open_pos
            and (equity_now <= 0.0 or (min_notional_f > 0 and max_possible_notional < min_notional_f))
        )
        llm_frozen_for_entry = bool(kill_switch_on or dd_frozen or insufficient_funds)

        if watcher_res.entry_triggers and current_playbook is not None and not llm_frozen_for_entry:
            for trigger_plan in watcher_res.entry_triggers:
                if trigger_plan.scenario_group in triggered_groups_done:
                    continue
                target_plan = self._find_plan(current_playbook, trigger_plan.plan_id)
                if target_plan is None or target_plan.status != "watching":
                    continue

                # 3.0B 止损后禁入真空带赌气补单确定性护栏
                cur_px_for_guard = float((getattr(snapshot, "prices", None) or {}).get(target_plan.symbol) or 0.0)
                vacuum_block = self._check_post_stop_vacuum_guard(
                    plan=target_plan,
                    playbook=current_playbook,
                    ref_price=cur_px_for_guard or ((target_plan.entry_zone_low + target_plan.entry_zone_high) / 2.0),
                    now_utc=now_utc,
                )
                if vacuum_block:
                    defer_dt = now_utc + timedelta(minutes=20)
                    target_plan.entry_defer_until = defer_dt
                    target_plan.status_reason = vacuum_block
                    playbook_dirty = True
                    events.append({
                        "type": "entry_vacuum_guard_deferred",
                        "symbol": target_plan.symbol,
                        "plan_id": target_plan.plan_id,
                        "reason": vacuum_block,
                    })
                    continue

                confirm = await self.cio_agent.confirm_entry_trigger(
                    plan=target_plan,
                    playbook=current_playbook,
                    snapshot=snapshot,
                    account=account,
                    capital_snapshot=capital_snapshot,
                    directives=active_directives,
                    lessons=lessons,
                    trigger_context=watcher_res.entry_trigger_contexts.get(target_plan.plan_id, ""),
                    as_of=now_utc,
                )
                llm_calls_made += 1

                if confirm.decision == "wait":
                    cur_waits = int(target_plan.entry_wait_count or 0)
                    if cur_waits >= 4:
                        target_plan.status = "voided"
                        target_plan.status_reason = f"连续 {cur_waits} 次等待确认仍未满足入场形态，自动取消计划：{confirm.reason}"
                        playbook_dirty = True
                        events.append({
                            "type": "entry_cancelled",
                            "symbol": target_plan.symbol,
                            "plan_id": target_plan.plan_id,
                            "reason": target_plan.status_reason,
                        })
                        continue

                    if confirm.wait_for_timeframe_close in {"15m", "1h", "4h"}:
                        tf_key = confirm.wait_for_timeframe_close
                        defer_until = compute_next_candle_close_utc(now_utc, tf_key)
                        if (defer_until - now_utc).total_seconds() < 120:
                            step_sec = 900 if tf_key == "15m" else (3600 if tf_key == "1h" else 14400)
                            defer_until = defer_until + timedelta(seconds=step_sec)
                    else:
                        w_min = max(5, min(720, int(confirm.wait_minutes or 30)))
                        defer_until = now_utc + timedelta(minutes=w_min)

                    target_plan.entry_defer_until = defer_until
                    target_plan.entry_wait_count = cur_waits + 1
                    target_plan.status = "watching"
                    target_plan.status_reason = (
                        f"入场终审暂缓观察（第{target_plan.entry_wait_count}次，待 {defer_until.strftime('%H:%M')} UTC 复核）：{confirm.reason}"
                    )
                    playbook_dirty = True
                    events.append({
                        "type": "entry_deferred",
                        "symbol": target_plan.symbol,
                        "plan_id": target_plan.plan_id,
                        "defer_until": defer_until.isoformat(),
                        "wait_count": target_plan.entry_wait_count,
                        "reason": confirm.reason,
                    })
                    continue

                if confirm.decision == "cancel":
                    target_plan.status = "voided"
                    target_plan.status_reason = f"入场终审取消：{confirm.reason}"
                    playbook_dirty = True
                    events.append({
                        "type": "entry_cancelled",
                        "symbol": target_plan.symbol,
                        "plan_id": target_plan.plan_id,
                        "reason": confirm.reason,
                    })
                    continue

                if confirm.decision == "adjust":
                    if confirm.adjusted_stop_loss_price is not None:
                        old_sl = float(target_plan.stop_loss_price or 0.0)
                        old_inv = float(target_plan.invalidation_price or 0.0)
                        new_sl = float(confirm.adjusted_stop_loss_price)
                        # P0-B 铁律：严禁入场终审官为了凑赔率把防扫损结构止损向入场价方向砍窄（只允许保持原位或向安全外侧放宽）
                        if old_sl > 0:
                            if target_plan.direction == "short" and new_sl < old_sl:
                                logger.warning(
                                    f"[Playbook] 入场终审试图收紧空单止损 {old_sl} -> {new_sl}，已拦截并锁定原防扫损位 {old_sl}"
                                )
                                new_sl = old_sl
                            elif target_plan.direction == "long" and new_sl > old_sl:
                                logger.warning(
                                    f"[Playbook] 入场终审试图收紧多单止损 {old_sl} -> {new_sl}，已拦截并锁定原防扫损位 {old_sl}"
                                )
                                new_sl = old_sl
                        # 二次通过 ATR + 4H 摆动池防扫损缓冲器校验
                        sym_ov = _summarize_klines(snapshot, [target_plan.symbol]).get(target_plan.symbol)
                        new_sl = _apply_atr_and_swing_stop_buffer(
                            stop_loss=new_sl,
                            direction=target_plan.direction,
                            entry_low=float(target_plan.entry_zone_low),
                            entry_high=float(target_plan.entry_zone_high),
                            symbol_overview=sym_ov,
                        )
                        target_plan.stop_loss_price = new_sl
                        inv_was_aligned_with_sl = (
                            old_sl > 0
                            and old_inv > 0
                            and abs(old_inv - old_sl) <= max(1e-6, old_sl * 1e-4)
                        )
                        inv_now_tighter_than_new_sl = old_inv > 0 and (
                            (target_plan.direction == "long" and new_sl < old_inv)
                            or (target_plan.direction == "short" and new_sl > old_inv)
                        )
                        if old_inv <= 0 or inv_was_aligned_with_sl or inv_now_tighter_than_new_sl:
                            target_plan.invalidation_price = new_sl
                    if confirm.adjusted_tp1_price is not None:
                        target_plan.tp1_price = confirm.adjusted_tp1_price
                    if confirm.adjusted_tp2_price is not None:
                        target_plan.tp2_price = confirm.adjusted_tp2_price
                    if confirm.adjusted_risk_pct is not None:
                        target_plan.risk_pct_equity = confirm.adjusted_risk_pct
                    if confirm.adjusted_leverage is not None:
                        target_plan.requested_leverage = confirm.adjusted_leverage
                    playbook_dirty = True

                post_confirm_style = str(self._trader_cfg.get("postConfirmOrderStyle") or "market").strip().lower()
                pullback_limit_px: Optional[float] = None
                pullback_order_type: Optional[str] = None
                pullback_expires_at: Optional[datetime] = None
                if post_confirm_style == "maker_pullback":
                    pullback_limit_px = self._compute_post_confirm_pullback_limit_price(
                        plan=target_plan,
                        snapshot=snapshot,
                    )
                    if pullback_limit_px is not None:
                        pullback_order_type = (
                            "post_only" if bool(self._trader_cfg.get("usePostOnlyForPullback", True)) else "limit"
                        )
                        try:
                            exp_min = max(5, min(240, int(self._trader_cfg.get("postConfirmLimitExpireMinutes") or 45)))
                        except (TypeError, ValueError):
                            exp_min = 45
                        pullback_expires_at = now_utc + timedelta(minutes=exp_min)

                # P0-B 实盘赔率底线校验：锁定真实防扫损止损后，若按实际可执行价计算至 TP2/TP1 的赔率 < 1.15R，暂缓等待更优价格，绝不硬吃劣赔率单
                eff_entry_px = pullback_limit_px if (pullback_limit_px is not None and pullback_limit_px > 0) else cur_px_for_guard
                eff_sl_px = float(target_plan.stop_loss_price or 0.0)
                eff_tp_ref = float(target_plan.tp2_price or target_plan.tp1_price or 0.0)
                if eff_entry_px > 0 and eff_sl_px > 0 and eff_tp_ref > 0:
                    sl_dist = (eff_sl_px - eff_entry_px) if target_plan.direction == "short" else (eff_entry_px - eff_sl_px)
                    tp_dist = (eff_entry_px - eff_tp_ref) if target_plan.direction == "short" else (eff_tp_ref - eff_entry_px)
                    if sl_dist > 0 and tp_dist > 0 and (tp_dist / sl_dist) < 1.15:
                        rr_val = round(tp_dist / sl_dist, 2)
                        defer_dt = now_utc + timedelta(minutes=30)
                        target_plan.entry_defer_until = defer_dt
                        target_plan.status_reason = (
                            f"自然赔率护栏拦截：保留防扫损止损 {eff_sl_px} 后按 {round(eff_entry_px, 4)} 入场仅 {rr_val}R (<1.15R)，暂缓等待更优价格"
                        )
                        playbook_dirty = True
                        events.append({
                            "type": "entry_rr_guard_deferred",
                            "symbol": target_plan.symbol,
                            "plan_id": target_plan.plan_id,
                            "rr": rr_val,
                            "entry_price": round(eff_entry_px, 6),
                            "stop_loss_price": eff_sl_px,
                        })
                        continue

                candidate = self._build_entry_decision(
                    plan=target_plan,
                    playbook=current_playbook,
                    snapshot=snapshot,
                    account=account,
                    capital_snapshot=capital_snapshot,
                    confirm_reason=confirm.reason,
                    force_limit_price=pullback_limit_px,
                    override_order_type=pullback_order_type,
                    override_expires_at=pullback_expires_at,
                )
                if candidate is None:
                    target_plan.status = "paused"
                    target_plan.status_reason = "可用预算或止损距离不足，暂缓本次入场"
                    playbook_dirty = True
                    events.append({
                        "type": "entry_budget_insufficient",
                        "symbol": target_plan.symbol,
                        "plan_id": target_plan.plan_id,
                    })
                    continue

                risk_eval = self.risk_kernel.evaluate(
                    candidate,
                    account,
                    getattr(snapshot, "prices", None) or {},
                )
                if not risk_eval.approved or not risk_eval.approved_decision:
                    reason_text = "; ".join(v.message for v in risk_eval.violations)
                    target_plan.status_reason = f"RiskKernel 拦截：{reason_text}"
                    playbook_dirty = True
                    events.append({
                        "type": "entry_risk_rejected",
                        "symbol": target_plan.symbol,
                        "plan_id": target_plan.plan_id,
                        "reason": reason_text,
                    })
                    continue

                approved = dict(risk_eval.approved_decision)
                approved["risk_evaluation"] = risk_eval.to_dict()
                if self._execution_mode == "shadow":
                    approved["shadow_only"] = True
                    events.append({
                        "type": "entry_shadow_approved",
                        "symbol": target_plan.symbol,
                        "plan_id": target_plan.plan_id,
                        "quantity": approved.get("quantity"),
                        "reason": confirm.reason,
                    })
                    target_plan.status_reason = f"Shadow 模式模拟通过终审：{confirm.reason}"
                    playbook_dirty = True
                else:
                    target_plan.status = "confirming"
                    target_plan.status_reason = f"入场终审通过：{confirm.reason}"
                    playbook_dirty = True
                    decisions.append(approved)
                    entry_approved_count += 1
                    triggered_groups_done.add(target_plan.scenario_group)
                    events.append({
                        "type": "entry_confirmed",
                        "symbol": target_plan.symbol,
                        "plan_id": target_plan.plan_id,
                        "quantity": approved.get("quantity"),
                        "leverage": approved.get("leverage"),
                        "order_type": approved.get("order_type"),
                        "limit_price": approved.get("limit_price"),
                        "risk_clamp_warning": approved.get("risk_clamp_warning"),
                        "reason": confirm.reason,
                    })

        if playbook_dirty and current_playbook is not None:
            await self.store.save_playbook(current_playbook)
            playbook_dirty = False

        # 4. 如有需要则重估 / 制定新版本作战计划表（仅在真正重估前联网拉取最新资讯，守望轮询 0 网络开销）
        manual_locked_active = bool(current_playbook is not None and getattr(current_playbook, "manual_lock", False))
        should_replan = bool(
            force_replan
            or (not manual_locked_active and (watcher_res.needs_replan or current_playbook is None))
        )
        # 物理熔断空仓静默：Kill Switch / 余额不足最小下单额 / 硬回撤熔断时，自动撤销在途预挂单并跳过后续 LLM 重规划，避免空烧 Token
        if should_replan and not force_replan and (kill_switch_on or insufficient_funds or dd_frozen):
            should_replan = False
            if kill_switch_on:
                freeze_source = "playbook_kill_switch_freeze"
                freeze_reason = "紧急熔断开关（Kill Switch）已开启，自动撤单并跳过 LLM 重规划以节省 Token"
                freeze_event: Dict[str, Any] = {
                    "type": "replan_skipped_kill_switch",
                    "reason": freeze_reason,
                }
            elif insufficient_funds:
                freeze_source = "playbook_insufficient_funds_freeze"
                freeze_reason = (
                    f"账户可用资金({avail_now:.2f}U × {float(self.policy.max_leverage):g}x)"
                    f"不足最小下单额({min_notional_f:g}U)，空仓静默跳过 LLM 重规划以节省 Token"
                )
                freeze_event = {
                    "type": "replan_skipped_insufficient_funds",
                    "equity": round(equity_now, 2),
                    "available": round(avail_now, 2),
                    "min_order_notional": round(min_notional_f, 2),
                    "reason": freeze_reason,
                }
            else:
                freeze_source = "playbook_max_drawdown_freeze"
                freeze_reason = (
                    f"账户回撤 {dd_pct_now:.2f}% 已达硬上限 {max_dd_hard:g}%，空仓静默跳过 LLM 重规划以节省 Token"
                )
                freeze_event = {
                    "type": "replan_skipped_max_drawdown",
                    "drawdown_pct": round(dd_pct_now, 2),
                    "max_drawdown_pct": round(max_dd_hard, 2),
                    "reason": freeze_reason,
                }
            if current_playbook is not None:
                paused_any = False
                for resting_p in current_playbook.action_plans:
                    if resting_p.status == "order_resting":
                        if resting_p.resting_order_id:
                            decisions.append({
                                "action": "cancel_order",
                                "symbol": resting_p.symbol,
                                "order_id": str(resting_p.resting_order_id),
                                "plan_id": resting_p.plan_id,
                                "reason": freeze_reason,
                                "source": freeze_source,
                            })
                        resting_p.status = "paused"
                        resting_p.resting_order_id = None
                        resting_p.status_reason = freeze_reason
                        paused_any = True
                if paused_any:
                    await self.store.save_playbook(current_playbook)
            events.append(freeze_event)
        if should_replan:
            scope: Literal["tactical", "strategic"] = (
                force_replan_scope
                if force_replan
                else ("strategic" if current_playbook is None else watcher_res.replan_scope)
            )
            reasons = [force_replan_reason] if force_replan else list(watcher_res.replan_reasons)
            trigger_text = "；".join(reasons) or "计划重估"
            authorized_syms = self._authorized_symbols(snapshot)

            effective_research_context: Dict[str, Any] = dict(research_context or {})
            if macro_events and "macro_calendar" not in effective_research_context:
                effective_research_context["macro_calendar"] = list(macro_events)
            enable_web_news = bool(self._trader_cfg.get("enableWebNewsForPlaybook", True))
            if enable_web_news and self.news_fetcher is not None and "web_news" not in effective_research_context:
                try:
                    web_news = await asyncio.wait_for(
                        self.news_fetcher(authorized_syms, scope),
                        timeout=10.0,
                    )
                    if isinstance(web_news, dict):
                        effective_research_context["web_news"] = web_news
                        events.append({
                            "type": "web_news_fetched",
                            "scope": scope,
                            "count": len(web_news.get("items") or []),
                            "sources": web_news.get("sources_succeeded") or [],
                        })
                except Exception as exc:
                    logger.warning("PlaybookCoordinator 制定计划前联网查询资讯失败（降级继续规划）: %s", exc)

            if pending_orders and "open_orders" not in effective_research_context:
                effective_research_context["open_orders"] = list(pending_orders)

            # 重估新版计划表前，记录旧版中尚未成交的预挂限价单，新版生成后：
            # - 若新版狙击单同标的/同方向且价差<=0.1%、止损差<=0.2%、数量差<=8%，原单续存（Keep-In-Place）复用原挂单；
            # - 其余旧版挂单统一撤销避免僵尸挂单。
            stale_resting_plans = [
                {
                    "plan_id": p.plan_id,
                    "plan_obj": p.model_copy(deep=True),
                    "symbol": str(p.symbol or "").upper(),
                    "direction": str(p.direction or "").lower(),
                    "order_id": str(p.resting_order_id or "").strip(),
                    "limit_price": float(p.resting_order_price or 0.0),
                    "quantity": float(p.resting_order_quantity or 0.0),
                    "stop_loss_price": float(p.stop_loss_price or 0.0),
                    "placed_at": p.resting_order_placed_at,
                    "expires_at": _aware(p.expires_at) if p.expires_at else None,
                }
                for p in (current_playbook.action_plans if current_playbook else [])
                if p.status == "order_resting" and p.resting_order_id
            ]
            active_pending_ids: Optional[set[str]] = None
            if pending_orders is not None:
                active_pending_ids = {
                    str(o.get("order_id") or o.get("orderId") or o.get("ordId") or "").strip()
                    for o in pending_orders
                    if isinstance(o, dict) and (o.get("order_id") or o.get("orderId") or o.get("ordId"))
                }

            recent_post_mortems = await self.store.list_post_mortems(self.agent_id, limit=10)
            new_playbook = await self.cio_agent.draft_or_revise_playbook(
                agent_id=self.agent_id,
                session_id=self.session_id,
                previous_playbook=current_playbook,
                snapshot=snapshot,
                account=account,
                capital_snapshot=capital_snapshot,
                symbols=authorized_syms,
                directives=active_directives,
                lessons=lessons,
                research_context=effective_research_context or None,
                recent_post_mortems=recent_post_mortems,
                trigger_reason=trigger_text,
                scope=scope,
                as_of=now_utc,
            )
            llm_calls_made += 1
            queued_cancel_ids = {
                str(d.get("order_id") or "").strip()
                for d in decisions
                if str(d.get("action") or "").lower() == "cancel_order" and d.get("order_id")
            }
            reused_order_ids: set[str] = set()
            post_groups_done: set[str] = set()

            # V8.1 同价预挂单原单续存（Keep-In-Place）：优先把与在途限价单高度一致的新版狙击计划直接绑定原单，零撤单、零重挂
            can_place_sniper_post = bool(
                self._sniper_mode
                and not watcher_res.manual_lock_breached
                and not self._is_in_pre_macro_blackout(new_playbook, macro_events, now_utc)
            )
            if can_place_sniper_post and stale_resting_plans:
                for new_p in new_playbook.action_plans:
                    if new_p.status != "watching" or new_p.trigger_type != "pullback_zone":
                        continue
                    dedup_key_new = f"{new_p.scenario_group}:{new_p.direction}"
                    if dedup_key_new in post_groups_done:
                        continue
                    mid_px_new = round((float(new_p.entry_zone_low) + float(new_p.entry_zone_high)) / 2.0, 6)
                    if mid_px_new <= 0:
                        continue
                    cand_check = self._build_entry_decision(
                        plan=new_p,
                        playbook=new_playbook,
                        snapshot=snapshot,
                        account=account,
                        capital_snapshot=capital_snapshot,
                        confirm_reason="keep_in_place_sizing_check",
                        force_limit_price=mid_px_new,
                        override_order_type="limit",
                        override_expires_at=new_p.expires_at,
                    )
                    cand_qty = float((cand_check or {}).get("quantity") or 0.0)
                    new_sl = float(new_p.stop_loss_price or 0.0)
                    matched_old: Optional[Dict[str, Any]] = None
                    for old_r in stale_resting_plans:
                        old_oid = old_r["order_id"]
                        if not old_oid or old_oid in reused_order_ids or old_oid in queued_cancel_ids:
                            continue
                        if active_pending_ids is not None and old_oid not in active_pending_ids:
                            continue
                        if old_r["symbol"] != str(new_p.symbol or "").upper() or old_r["direction"] != str(new_p.direction or "").lower():
                            continue
                        old_px = float(old_r["limit_price"] or 0.0)
                        old_sl = float(old_r["stop_loss_price"] or 0.0)
                        old_qty = float(old_r["quantity"] or 0.0)
                        if old_px <= 0 or old_sl <= 0 or old_qty <= 0 or cand_qty <= 0:
                            continue
                        if abs(mid_px_new - old_px) / old_px > 0.001:
                            continue
                        if abs(new_sl - old_sl) / old_sl > 0.002:
                            continue
                        if abs(cand_qty - old_qty) / old_qty > 0.08:
                            continue
                        old_exp = old_r["expires_at"]
                        if old_exp is not None and (old_exp - now_utc).total_seconds() < 7200:
                            continue
                        if any(other.plan_id == old_r["plan_id"] for other in new_playbook.action_plans):
                            continue
                        matched_old = old_r
                        break
                    if matched_old is not None:
                        old_oid = matched_old["order_id"]
                        reused_order_ids.add(old_oid)
                        new_p.plan_id = matched_old["plan_id"]
                        new_p.status = "order_resting"
                        new_p.resting_order_id = old_oid
                        new_p.resting_order_price = matched_old["limit_price"]
                        new_p.resting_order_quantity = matched_old["quantity"]
                        new_p.resting_order_placed_at = matched_old["placed_at"] or now_utc
                        if matched_old["expires_at"] is not None:
                            new_p.expires_at = (
                                min(new_p.expires_at, matched_old["expires_at"])
                                if new_p.expires_at is not None
                                else matched_old["expires_at"]
                            )
                        new_p.status_reason = (
                            f"极简狙击原单续存同价 Maker 限价单 @ {round(matched_old['limit_price'], 4)}"
                            f"（订单 {old_oid}，保留撮合队列优先权，零撤单重挂）"
                        )
                        post_groups_done.add(dedup_key_new)
                        events.append({
                            "type": "sniper_resting_limit_reused",
                            "symbol": new_p.symbol,
                            "plan_id": new_p.plan_id,
                            "order_id": old_oid,
                            "limit_price": matched_old["limit_price"],
                            "quantity": matched_old["quantity"],
                        })

                # V8.1.1 语义防误撤兜底：若模型摘要明确表达“维持/保留/续存现有挂单”，但忘记在 action_plans 中重复输出该条目（输出 []），
                # 且未提及任何撤单/取消/作废/解析回退字样，则自动继承在途健康挂单，避免好不容易挂出的限价单被意外撤单！
                rev_text_combined = f"{new_playbook.revision_summary or ''} {getattr(new_playbook.tactical_view, 'summary', '') or ''}"
                expresses_keep = any(tok in rev_text_combined for tok in ("维持", "保留", "续存", "延续"))
                expresses_cancel_or_fallback = any(
                    tok in rev_text_combined
                    for tok in ("撤单", "撤销", "撤除", "取消", "作废", "清仓", "暂停新增挂单", "解析回退", "格式异常", "截断")
                )
                if expresses_keep and not expresses_cancel_or_fallback:
                    syms_with_existing_new_plans = {
                        str(p.symbol or "").upper()
                        for p in new_playbook.action_plans
                        if p.status in {"watching", "order_resting", "confirming", "in_position", "tp1_hit"}
                    }
                    for old_r in stale_resting_plans:
                        old_oid = old_r["order_id"]
                        old_sym = old_r["symbol"]
                        if not old_oid or old_oid in reused_order_ids or old_oid in queued_cancel_ids:
                            continue
                        if active_pending_ids is not None and old_oid not in active_pending_ids:
                            continue
                        old_exp = old_r["expires_at"]
                        if old_exp is not None and (old_exp - now_utc).total_seconds() < 7200:
                            continue
                        # 仅当新版对该标的完全未输出任何新计划或持仓计划时才自动继承（支持震荡双挂整组继承）
                        if old_sym in syms_with_existing_new_plans:
                            continue
                        inherited_p = old_r["plan_obj"].model_copy(deep=True)
                        if any(other.plan_id == inherited_p.plan_id for other in new_playbook.action_plans):
                            continue
                        inherited_p.status = "order_resting"
                        inherited_p.status_reason = (
                            f"极简狙击自动续存原在途 Maker 限价单 @ {round(old_r['limit_price'], 4)}"
                            f"（订单 {old_oid}，主脑摘要声明维持原单，零撤单保留排队优先权）"
                        )
                        new_playbook.action_plans.append(inherited_p)
                        reused_order_ids.add(old_oid)
                        post_groups_done.add(f"{inherited_p.scenario_group}:{inherited_p.direction}")
                        events.append({
                            "type": "sniper_resting_limit_reused",
                            "symbol": inherited_p.symbol,
                            "plan_id": inherited_p.plan_id,
                            "order_id": old_oid,
                            "limit_price": old_r["limit_price"],
                            "quantity": old_r["quantity"],
                            "inherited_on_empty_plans": True,
                        })

            for old_r in stale_resting_plans:
                oid_str = old_r["order_id"]
                if not oid_str or oid_str in queued_cancel_ids or oid_str in reused_order_ids:
                    continue
                decisions.append({
                    "action": "cancel_order",
                    "symbol": old_r["symbol"],
                    "order_id": oid_str,
                    "plan_id": old_r["plan_id"],
                    "reason": f"计划表已更新至 v{new_playbook.version}，自动撤销上一版旧预挂单",
                    "source": "playbook_replan_cleanup",
                })
                queued_cancel_ids.add(oid_str)
            await self.store.save_playbook(new_playbook)
            current_playbook = new_playbook
            replanned = True
            events.append({
                "type": "playbook_revised",
                "version": new_playbook.version,
                "scope": scope,
                "trigger_reason": trigger_text,
                "plans_count": len(new_playbook.action_plans),
                "capital_posture": new_playbook.capital_plan.capital_posture,
            })

            # 极简狙击模式：新版计划表制定完毕当拍，立即将未复用原单的 pullback_zone 计划挂出原生 Maker 限价单（0 延迟、0 二次 LLM 确认）
            if can_place_sniper_post:
                sniper_post_dirty = False
                for new_p in new_playbook.action_plans:
                    if new_p.status == "watching" and new_p.trigger_type == "pullback_zone":
                        if self._submit_sniper_plan_entry(
                            target_plan=new_p,
                            playbook=new_playbook,
                            snapshot=snapshot,
                            account=account,
                            capital_snapshot=capital_snapshot,
                            now_utc=now_utc,
                            mode="resting_limit",
                            decisions=decisions,
                            events=events,
                            triggered_groups_done=post_groups_done,
                        ):
                            sniper_post_dirty = True
                if sniper_post_dirty:
                    await self.store.save_playbook(new_playbook)

        summary_parts: List[str] = []
        if replanned and current_playbook is not None:
            summary_parts.append(f"制定/更新计划表 v{current_playbook.version}（{current_playbook.capital_plan.capital_posture}）")
        if post_mortems:
            summary_parts.append(f"完成 {len(post_mortems)} 笔交易复盘")
        if decisions:
            summary_parts.append(f"生成 {len(decisions)} 条执行动作")
        if not summary_parts:
            ver = current_playbook.version if current_playbook else 0
            summary_parts.append(f"零 Token 守望计划表 v{ver}，暂无触发")

        return PlaybookStepOutput(
            playbook=current_playbook,
            decisions=decisions,
            post_mortems=post_mortems,
            capital_snapshot=capital_snapshot,
            llm_calls_made=llm_calls_made,
            replanned=replanned,
            events=events,
            summary="；".join(summary_parts),
        )

    async def mark_plan_filled(
        self,
        *,
        plan_id: str,
        entry_price: float,
        entry_quantity: float,
        as_of: Optional[datetime] = None,
    ) -> Optional[TradingPlaybook]:
        """开仓成交后：将计划标记为 in_position，并自动作废同 scenario_group 下的互斥情景。"""
        playbook = await self.store.get_latest_playbook(self.session_id)
        if playbook is None:
            return None
        target = self._find_plan(playbook, plan_id)
        if target is None:
            return playbook

        now_utc = _aware(as_of)
        target.status = "in_position"
        target.entry_price = float(entry_price)
        target.entry_quantity = float(entry_quantity)
        if not target.initial_entry_quantity:
            target.initial_entry_quantity = float(entry_quantity)
        target.entry_time = now_utc
        target.current_stop_loss = target.stop_loss_price
        target.status_reason = f"已在 {entry_price} 成交建仓（数量 {entry_quantity}）"

        # 同 scenario_group 互斥作废（同时记录仍挂在交易所上的互斥预挂单，供调度器即时撤单）
        cancelled_siblings: List[Dict[str, str]] = []
        for sibling in playbook.action_plans:
            if (
                sibling.plan_id != target.plan_id
                and sibling.scenario_group == target.scenario_group
                and sibling.status in {"watching", "confirming", "order_resting"}
            ):
                if sibling.status == "order_resting" and sibling.resting_order_id:
                    cancelled_siblings.append({
                        "plan_id": sibling.plan_id,
                        "symbol": sibling.symbol,
                        "order_id": sibling.resting_order_id,
                    })
                    sibling.resting_order_id = None
                sibling.status = "voided"
                sibling.status_reason = f"同情景组「{target.scenario_name or target.plan_id}」已成交，互斥情景自动作废"

        self._last_voided_resting_siblings = cancelled_siblings
        await self.store.save_playbook(playbook)
        return playbook

    async def mark_plan_pullback_limit_submitted(
        self,
        *,
        plan_id: str,
        order_id: str,
        limit_price: float,
        quantity: float,
        as_of: Optional[datetime] = None,
    ) -> Optional[TradingPlaybook]:
        """确认后短效 Maker 回抽限价单已挂上交易所但尚未成交：记录挂单状态等待成交或自动撤单。"""
        playbook = await self.store.get_latest_playbook(self.session_id)
        if playbook is None:
            return None
        target = self._find_plan(playbook, plan_id)
        if target is None:
            return playbook
        now_utc = _aware(as_of)
        target.status = "order_resting"
        target.resting_order_id = str(order_id or "").strip() or None
        target.resting_order_price = float(limit_price) if limit_price > 0 else None
        target.resting_order_quantity = float(quantity) if quantity > 0 else None
        target.resting_order_placed_at = now_utc
        if self._sniper_mode:
            target.status_reason = (
                f"极简狙击直挂 Maker 限价单 @ {round(float(limit_price), 4)}"
                f"（订单 {target.resting_order_id or '-'}，等待成交或触及作废价自动撤单）"
            )
        else:
            target.status_reason = (
                f"入场终审通过，已挂短效 Maker 回抽限价单 @ {round(float(limit_price), 4)}"
                f"（订单 {target.resting_order_id or '-'}，等待回抽成交或超时自动撤单）"
            )
        await self.store.save_playbook(playbook)
        return playbook

    async def mark_plan_entry_failed(
        self,
        *,
        plan_id: str,
        reason: str,
    ) -> Optional[TradingPlaybook]:
        """若终审通过但下单失败，回退至 watching 避免卡死在 confirming。"""
        playbook = await self.store.get_latest_playbook(self.session_id)
        if playbook is None:
            return None
        target = self._find_plan(playbook, plan_id)
        if target is None:
            return playbook
        if target.status == "confirming":
            target.status = "watching"
            target.status_reason = f"下单未成交已恢复观察：{reason}"
            await self.store.save_playbook(playbook)
        return playbook

    async def mark_scale_in_filled(
        self,
        *,
        plan_id: str,
        step_id: str,
        fill_price: float,
        fill_quantity: float,
        new_avg_entry_price: Optional[float] = None,
        new_total_quantity: Optional[float] = None,
        applied_stop_loss: Optional[float] = None,
        as_of: Optional[datetime] = None,
    ) -> Optional[TradingPlaybook]:
        """浮盈滚仓子阶梯成交后：更新加权均价、累计张数、滚仓计数及零本金风险移动硬止损。"""
        playbook = await self.store.get_latest_playbook(self.session_id)
        if playbook is None:
            return None
        target = self._find_plan(playbook, plan_id)
        if target is None:
            return playbook
        step = self._find_scale_in_step(target, step_id)
        now_utc = _aware(as_of)

        old_qty = float(target.entry_quantity or target.initial_entry_quantity or 0.0)
        old_avg = float(target.entry_price or 0.0)
        add_qty = max(0.0, float(fill_quantity or 0.0))
        add_px = max(0.0, float(fill_price or 0.0))

        if new_total_quantity is not None and float(new_total_quantity) > 0:
            merged_qty = float(new_total_quantity)
        else:
            merged_qty = old_qty + add_qty

        if new_avg_entry_price is not None and float(new_avg_entry_price) > 0:
            merged_avg = float(new_avg_entry_price)
        elif merged_qty > 0 and old_avg > 0 and add_px > 0:
            merged_avg = (old_avg * old_qty + add_px * add_qty) / merged_qty
        else:
            merged_avg = add_px or old_avg

        if not target.initial_entry_quantity and old_qty > 0:
            target.initial_entry_quantity = old_qty
        if merged_qty > 0:
            target.entry_quantity = round(merged_qty, 8)
        if merged_avg > 0:
            target.entry_price = round(merged_avg, 6)
        target.scale_in_count = int(target.scale_in_count or 0) + 1

        if applied_stop_loss is not None and float(applied_stop_loss) > 0:
            target.current_stop_loss = float(applied_stop_loss)
            target.breakeven_moved = True

        if step is not None:
            step.status = "filled"
            step.filled_at = now_utc
            step.fill_price = round(add_px, 6) if add_px > 0 else None
            step.fill_quantity = round(add_qty, 8) if add_qty > 0 else None
            step.applied_stop_loss = target.current_stop_loss
            step.status_reason = (
                f"已在 {round(add_px, 4)} 加仓 {round(add_qty, 6)}，合并均价 {round(merged_avg, 4)}，"
                f"全仓止损已锁至 {target.current_stop_loss}"
            )

        target.status_reason = (
            f"完成第 {target.scale_in_count} 阶浮盈滚仓（总仓 {round(merged_qty, 6)} @ 均价 {round(merged_avg, 4)}，"
            f"保护止损 {target.current_stop_loss}）"
        )
        await self.store.save_playbook(playbook)
        return playbook

    async def mark_scale_in_failed(
        self,
        *,
        plan_id: str,
        step_id: str,
        reason: str,
        permanent: bool = False,
    ) -> Optional[TradingPlaybook]:
        """若滚仓派发下单失败，回退至 pending（或标记 skipped）避免卡死在 confirming。"""
        playbook = await self.store.get_latest_playbook(self.session_id)
        if playbook is None:
            return None
        target = self._find_plan(playbook, plan_id)
        if target is None:
            return playbook
        step = self._find_scale_in_step(target, step_id)
        if step is not None and step.status == "confirming":
            step.status = "skipped" if permanent else "pending"
            step.status_reason = f"滚仓执行未成交已{'跳过' if permanent else '回退待命'}：{reason}"
            await self.store.save_playbook(playbook)
        return playbook

    def record_exit_metrics(
        self,
        *,
        plan_id: str,
        exit_price: Optional[float] = None,
        realized_pnl: Optional[float] = None,
    ) -> None:
        if not plan_id:
            return
        entry: Dict[str, float] = {}
        if exit_price is not None and exit_price > 0:
            entry["exit_price"] = float(exit_price)
        if realized_pnl is not None:
            entry["realized_pnl"] = float(realized_pnl)
        if entry:
            self._pending_exit_metrics[plan_id] = entry

    async def apply_plan_manual_action(
        self,
        *,
        plan_id: str,
        action: Literal["pause", "resume", "void"],
        reason: str = "",
    ) -> Optional[TradingPlaybook]:
        """投委会对单条计划执行暂停 / 恢复 / 作废。"""
        playbook = await self.store.get_latest_playbook(self.session_id)
        if playbook is None:
            return None
        target = self._find_plan(playbook, plan_id)
        if target is None:
            return None

        if action == "pause" and target.status in {"watching", "order_resting"}:
            target.status = "paused"
            target.resting_order_id = None
            target.status_reason = reason or "投委会手动暂停"
        elif action == "resume" and target.status == "paused":
            target.status = "watching"
            target.status_reason = reason or "投委会手动恢复观察"
        elif action == "void" and target.status in {"watching", "order_resting", "paused", "confirming"}:
            target.status = "voided"
            target.resting_order_id = None
            target.status_reason = reason or "投委会手动强制撤销"
        else:
            return playbook

        await self.store.save_playbook(playbook)
        return playbook

    @staticmethod
    def _find_plan(playbook: TradingPlaybook, plan_id: str) -> Optional[ActionPlanItem]:
        for item in playbook.action_plans:
            if item.plan_id == plan_id:
                return item
        return None

    @staticmethod
    def _find_scale_in_step(plan: ActionPlanItem, step_id: str) -> Optional[ScaleInStep]:
        for st in plan.scale_in_steps:
            if st.step_id == step_id:
                return st
        return None

    def _build_scale_in_decision(
        self,
        *,
        plan: ActionPlanItem,
        step: ScaleInStep,
        position: Any,
        playbook: TradingPlaybook,
        snapshot: Any,
        account: Any,
        capital_snapshot: Dict[str, Any],
        confirm_reason: str,
    ) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
        """构造浮盈滚仓（add_long / add_short）决策，并代码级强制校验零本金风险移动止损不变量。"""
        prices = getattr(snapshot, "prices", None) or {}
        cur_price = float(prices.get(plan.symbol) or 0.0)
        if cur_price <= 0:
            return None, f"缺少 {plan.symbol} 现价，无法执行滚仓"

        cur_qty = float(getattr(position, "quantity", 0) or plan.entry_quantity or 0.0)
        cur_entry = float(getattr(position, "entry_price", 0) or plan.entry_price or 0.0)
        if cur_qty <= 0 or cur_entry <= 0:
            return None, "无法读取主仓位均价与数量，取消滚仓"

        # 严格校验主仓位当前确处于浮盈状态
        if step.require_floating_profit:
            in_profit = (cur_price > cur_entry) if plan.direction == "long" else (cur_price < cur_entry)
            if not in_profit:
                return None, f"主仓位当前未浮盈（均价 {cur_entry} vs 现价 {cur_price}），铁律禁止浮亏补仓"

        # 倒金字塔加仓张数：以首仓张数为基准，严格 <= 首仓张数
        base_qty = float(plan.initial_entry_quantity or plan.entry_quantity or cur_qty)
        ratio = max(0.05, min(1.0, float(step.size_ratio_to_initial)))
        add_qty = base_qty * ratio
        if add_qty <= 0:
            return None, "计算得到的滚仓数量无效"

        # 结合全仓可用保证金（含已产生的未实现浮盈安全垫，与 OKX 全仓 availEq 语义一致）裁剪加仓上限
        equity = float(capital_snapshot.get("current_equity_usdt") or getattr(account, "equity", 0) or 0.0)
        available = float(capital_snapshot.get("available_balance_usdt") or getattr(account, "balance", 0) or 0.0)
        margin_used = float(capital_snapshot.get("margin_used_usdt") or 0.0)
        free_cross_margin = max(available, equity - margin_used) if equity > 0 else available
        leverage = max(float(self.policy.min_leverage), min(float(self.policy.max_leverage), float(plan.requested_leverage)))
        if free_cross_margin > 0:
            max_qty_by_avail = (free_cross_margin * 0.96 * leverage) / cur_price
            add_qty = min(add_qty, max_qty_by_avail)
        if add_qty * cur_price < float(self.policy.min_order_notional):
            return None, "可用保证金不足以满足最小滚仓下单金额"

        # 计算加仓后的预计合并加权均价
        new_total_qty = cur_qty + add_qty
        new_avg_px = (cur_entry * cur_qty + cur_price * add_qty) / new_total_qty

        # 零本金风险不变量：合并后的移动硬止损必须至少覆盖 0.15% 双边手续费缓冲（确保最坏情况本金零亏损）
        fee_buf = 0.0015
        min_market_gap = 0.0025  # 止损至少距现价 0.25% 呼吸缓冲，防交易所拒单或瞬时毛刺扫损
        cur_sl = float(plan.current_stop_loss or plan.stop_loss_price or 0.0)
        req_sl = float(step.trailing_stop_loss_price or 0.0)

        if plan.direction == "short":
            be_safe_sl = round(new_avg_px * (1.0 - fee_buf), 6)
            candidates = [x for x in (req_sl, be_safe_sl, cur_sl) if x > cur_price * (1.0 + min_market_gap)]
            if not candidates:
                return (
                    None,
                    f"浮盈缓冲不足：新合并均价 {round(new_avg_px, 4)} 的保本线 {be_safe_sl} 距现价 {cur_price} 不足 0.25%，暂缓滚仓",
                )
            new_sl = min(candidates)
            if new_sl > be_safe_sl:
                return (
                    None,
                    f"零本金风险校验未通过：候选止损 {new_sl} 高于新保本安全线 {be_safe_sl}，拒绝暴露本金风险",
                )
        else:
            be_safe_sl = round(new_avg_px * (1.0 + fee_buf), 6)
            candidates = [x for x in (req_sl, be_safe_sl, cur_sl) if 0 < x < cur_price * (1.0 - min_market_gap)]
            if not candidates:
                return (
                    None,
                    f"浮盈缓冲不足：新合并均价 {round(new_avg_px, 4)} 的保本线 {be_safe_sl} 距现价 {cur_price} 不足 0.25%，暂缓滚仓",
                )
            new_sl = max(candidates)
            if new_sl < be_safe_sl:
                return (
                    None,
                    f"零本金风险校验未通过：候选止损 {new_sl} 低于新保本安全线 {be_safe_sl}，拒绝暴露本金风险",
                )

        action = "add_long" if plan.direction == "long" else "add_short"
        tp_target = plan.tp3_price or plan.tp2_price or plan.tp1_price
        return (
            {
                "action": action,
                "symbol": plan.symbol,
                "quantity": float(round(add_qty, 8)),
                "order_type": "market",
                "leverage": leverage,
                "requested_leverage": leverage,
                "stop_loss_price": round(new_sl, 6),
                "take_profit_price": tp_target,
                "execution_role": "playbook_scale_in",
                "scale_in_step_id": step.step_id,
                "scale_in_step_index": step.step_index,
                "expected_new_avg_price": round(new_avg_px, 6),
                "expected_new_total_quantity": round(new_total_qty, 8),
                "thesis": plan.thesis or None,
                "invalidation": plan.invalidation_reason or None,
                "reason": (
                    f"[浮盈滚仓 第{step.step_index}阶 / 计划 v{playbook.version}] "
                    f"{confirm_reason}（预计新均价 {round(new_avg_px, 4)}，全仓止损锁至 {round(new_sl, 4)}）"
                ),
                "source": "playbook_scale_in",
                "plan_id": plan.plan_id,
                "playbook_id": playbook.playbook_id,
                "playbook_version": playbook.version,
                "trade_plan": {
                    "plan_id": plan.plan_id,
                    "playbook_id": playbook.playbook_id,
                    "playbook_version": playbook.version,
                    "scenario_name": plan.scenario_name,
                    "execution_role": "playbook_scale_in",
                    "scale_in_step_id": step.step_id,
                    "stop_loss_price": round(new_sl, 6),
                    "take_profit_price": tp_target,
                    "tp1_price": plan.tp1_price,
                    "tp1_close_ratio": plan.tp1_close_ratio,
                    "move_sl_to_breakeven_on_tp1": plan.move_sl_to_breakeven_on_tp1,
                    "tp2_price": plan.tp2_price,
                    "tp2_close_ratio": plan.tp2_close_ratio,
                    "tp3_price": plan.tp3_price,
                    "invalidation_price": plan.invalidation_price,
                },
            },
            None,
        )

    @staticmethod
    def _build_auto_exit_decision(
        act: Dict[str, Any],
        playbook: Optional[TradingPlaybook],
    ) -> Dict[str, Any]:
        if str(act.get("action") or "").lower() == "update_protection":
            return {
                "action": "update_protection",
                "symbol": act["symbol"],
                "direction": act.get("direction"),
                "stop_loss_price": act.get("stop_loss_price"),
                "take_profit_price": act.get("take_profit_price"),
                "execution_role": "playbook_trailing_sl",
                "reason": act.get("reason") or "PlaybookWatcher 动态追踪止损更新",
                "source": "playbook_watcher",
                "auto_action_kind": act.get("kind") or "trailing_stop_update",
                "plan_id": act.get("plan_id"),
                "playbook_id": playbook.playbook_id if playbook else None,
                "playbook_version": playbook.version if playbook else None,
            }
        return {
            "action": act["action"],
            "symbol": act["symbol"],
            "quantity": float(act.get("quantity") or 0.0),
            "order_type": "market",
            "execution_role": "playbook_auto_tp",
            "liquidity": "maker",
            "reason": act.get("reason") or "PlaybookWatcher 自动止盈保护",
            "source": "playbook_watcher",
            "auto_action_kind": act.get("kind"),
            "plan_id": act.get("plan_id"),
            "playbook_id": playbook.playbook_id if playbook else None,
            "playbook_version": playbook.version if playbook else None,
            "close_ratio": act.get("close_ratio"),
            "trigger_price": act.get("trigger_price"),
            "move_sl_to_breakeven": bool(act.get("move_sl_to_breakeven", False)),
            "breakeven_sl_price": act.get("breakeven_sl_price"),
            "tp2_price": act.get("tp2_price"),
        }

    def _check_post_stop_vacuum_guard(
        self,
        *,
        plan: ActionPlanItem,
        playbook: TradingPlaybook,
        ref_price: float,
        now_utc: datetime,
    ) -> Optional[str]:
        """止损后禁入真空带赌气补单护栏：同标的同方向刚止损冷却期内，若未退守到足够远的下一级结构区（>= postStopMinRetreatPct%），拦截原地重开。"""
        if ref_price <= 0 or not playbook.recent_stop_outs:
            return None
        try:
            cooldown_min = max(0, min(24 * 60, int(self._trader_cfg.get("postStopSameSideCooldownMinutes", 90))))
            min_retreat_pct = max(0.0, min(20.0, float(self._trader_cfg.get("postStopMinRetreatPct", 1.2))))
        except (TypeError, ValueError):
            cooldown_min, min_retreat_pct = 90, 1.2
        if cooldown_min <= 0 or min_retreat_pct <= 0:
            return None

        for rec in reversed(playbook.recent_stop_outs):
            if str(rec.get("symbol") or "").upper() != plan.symbol.upper():
                continue
            if str(rec.get("direction") or "").lower() != plan.direction.lower():
                continue
            exit_px = float(rec.get("exit_price") or 0.0)
            raw_dt = rec.get("closed_at")
            if exit_px <= 0 or not raw_dt:
                continue
            try:
                closed_dt = _aware(datetime.fromisoformat(str(raw_dt).replace("Z", "+00:00")))
            except ValueError:
                continue
            elapsed_sec = (now_utc - closed_dt).total_seconds()
            if elapsed_sec < 0 or elapsed_sec >= cooldown_min * 60:
                continue
            # 做空要求退守到比止损价更高的下一级阻力带；做多要求退守到比止损价更低的下一级支撑带
            signed_retreat_pct = (
                (ref_price - exit_px) / exit_px * 100.0
                if plan.direction == "short"
                else (exit_px - ref_price) / exit_px * 100.0
            )
            if signed_retreat_pct < min_retreat_pct:
                return (
                    f"防真空带赌气补单保护：{plan.symbol} 同向({plan.direction})刚于 {round(exit_px, 4)} 止损"
                    f"（{int(elapsed_sec // 60)}分钟前），当前计划价 {round(ref_price, 4)} 退守幅度仅 {signed_retreat_pct:.2f}%"
                    f"（不足 {min_retreat_pct:.2f}%，严禁在止损真空带原地补单，需退守下一级结构位或等待冷却结束）"
                )
        return None

    def _compute_post_confirm_pullback_limit_price(
        self,
        *,
        plan: ActionPlanItem,
        snapshot: Any,
    ) -> Optional[float]:
        """P1-4：右侧确认通过后计算短效 Maker 回抽限价单价（确认 K 线实体回撤 35%-50%，且严格不吃盘口、不逼近止损）。"""
        prices = getattr(snapshot, "prices", None) or {}
        cur_price = float(prices.get(plan.symbol) or 0.0)
        if cur_price <= 0:
            return None

        try:
            ratio = max(0.1, min(0.65, float(self._trader_cfg.get("postConfirmPullbackRatio") or 0.40)))
        except (TypeError, ValueError):
            ratio = 0.40

        # 优先读取最新 15m 确认 K 线，其次 1h 或通用 klines
        multi_tf = getattr(snapshot, "multi_tf_klines", None) or {}
        sym_mtf = multi_tf.get(plan.symbol) if isinstance(multi_tf, dict) else None
        bars = None
        if isinstance(sym_mtf, dict):
            bars = sym_mtf.get("15m") or sym_mtf.get("1h") or sym_mtf.get("15M") or sym_mtf.get("1H")
        if not bars:
            klines = getattr(snapshot, "klines", None) or {}
            if isinstance(klines, dict):
                bars = klines.get(plan.symbol)

        o_px = h_px = l_px = c_px = 0.0
        if bars:
            last_bar = bars[-1]
            try:
                if isinstance(last_bar, dict):
                    o_px = float(last_bar.get("open", last_bar.get("o", 0)) or 0)
                    h_px = float(last_bar.get("high", last_bar.get("h", 0)) or 0)
                    l_px = float(last_bar.get("low", last_bar.get("l", 0)) or 0)
                    c_px = float(last_bar.get("close", last_bar.get("c", 0)) or 0)
                else:
                    o_px = float(getattr(last_bar, "open", 0) or 0)
                    h_px = float(getattr(last_bar, "high", 0) or 0)
                    l_px = float(getattr(last_bar, "low", 0) or 0)
                    c_px = float(getattr(last_bar, "close", 0) or 0)
            except (TypeError, ValueError):
                o_px = h_px = l_px = c_px = 0.0

        sl = float(plan.stop_loss_price or 0.0)
        if plan.direction == "long":
            # 做多：要求 Maker 挂在现价下方（>= 0.03% 缓冲确保 post_only 不吃盘口）
            maker_cap = cur_price * 0.9997
            if c_px > o_px > 0:
                cand = c_px - (c_px - o_px) * ratio
            elif h_px > l_px > 0:
                cand = cur_price - (h_px - l_px) * (ratio * 0.5)
            else:
                cand = cur_price * 0.999
            cand = min(cand, maker_cap)
            if plan.entry_zone_low <= maker_cap:
                cand = max(cand, plan.entry_zone_low)
                cand = min(cand, min(plan.entry_zone_high, maker_cap))
            # P0-B 优价锚定：若价格已跑出做多区上沿（追涨态势），Maker 挂单至少回到入场区前 65%（避开最差上沿）
            if (
                plan.trigger_type == "pullback_zone"
                and plan.entry_zone_high > plan.entry_zone_low
                and cur_price > plan.entry_zone_high
            ):
                better_long_cap = plan.entry_zone_high - (plan.entry_zone_high - plan.entry_zone_low) * 0.35
                cand = min(cand, better_long_cap)
            if sl > 0:
                min_safe = sl + max(cur_price - sl, 0.0) * 0.25
                if cand <= min_safe:
                    cand = min(maker_cap, max(min_safe, sl * 1.002))
                if cand <= sl:
                    return None
            return round(cand, 6)

        # 做空：要求 Maker 挂在现价上方（>= 0.03% 缓冲确保 post_only 不吃盘口）
        maker_floor = cur_price * 1.0003
        if o_px > c_px > 0:
            cand = c_px + (o_px - c_px) * ratio
        elif h_px > l_px > 0:
            cand = cur_price + (h_px - l_px) * (ratio * 0.5)
        else:
            cand = cur_price * 1.001
        cand = max(cand, maker_floor)
        if plan.entry_zone_high >= maker_floor:
            cand = min(cand, plan.entry_zone_high)
            cand = max(cand, max(plan.entry_zone_low, maker_floor))
        # P0-B 优价锚定：若价格已跌出做空区下沿（如 1397.5 < 1402），Maker 挂单至少挂在区间 35% 以上（避开最劣底沿）
        if (
            plan.trigger_type == "pullback_zone"
            and plan.entry_zone_high > plan.entry_zone_low
            and cur_price < plan.entry_zone_low
        ):
            better_short_floor = plan.entry_zone_low + (plan.entry_zone_high - plan.entry_zone_low) * 0.35
            cand = max(cand, min(better_short_floor, plan.entry_zone_high))
        if sl > 0:
            max_safe = sl - max(sl - cur_price, 0.0) * 0.25
            if cand >= max_safe:
                cand = max(maker_floor, min(max_safe, sl * 0.998))
            if cand >= sl:
                return None
        return round(cand, 6)

    def _build_entry_decision(
        self,
        *,
        plan: ActionPlanItem,
        playbook: TradingPlaybook,
        snapshot: Any,
        account: Any,
        capital_snapshot: Dict[str, Any],
        confirm_reason: str,
        force_limit_price: Optional[float] = None,
        override_order_type: Optional[str] = None,
        override_expires_at: Optional[datetime] = None,
    ) -> Optional[Dict[str, Any]]:
        prices = getattr(snapshot, "prices", None) or {}
        cur_price = float(prices.get(plan.symbol) or 0.0)
        ref_price = float(force_limit_price) if (force_limit_price is not None and force_limit_price > 0) else cur_price
        if ref_price <= 0:
            return None

        equity = float(capital_snapshot.get("current_equity_usdt") or getattr(account, "equity", 0) or 0.0)
        available = float(capital_snapshot.get("available_balance_usdt") or getattr(account, "balance", 0) or 0.0)
        if equity <= 0 or available <= 0:
            return None

        cap_plan = playbook.capital_plan
        sym_budget = next((b for b in cap_plan.symbol_budgets if b.symbol == plan.symbol), None)

        reserve_cap_margin = available * max(0.0, 100.0 - cap_plan.cash_reserve_pct) / 100.0
        effective_margin = min(
            available,
            reserve_cap_margin if reserve_cap_margin > 0 else available,
            cap_plan.deployable_margin_usdt if cap_plan.deployable_margin_usdt > 0 else available,
            sym_budget.max_margin_usdt if (sym_budget and sym_budget.max_margin_usdt > 0) else available,
        )

        if (
            (plan.direction == "long" and ref_price <= plan.stop_loss_price)
            or (plan.direction == "short" and ref_price >= plan.stop_loss_price)
        ):
            return None

        stop_dist = abs(ref_price - plan.stop_loss_price)
        if stop_dist <= 0 or effective_margin <= 0:
            return None

        leverage = max(float(self.policy.min_leverage), min(float(self.policy.max_leverage), plan.requested_leverage))
        # 趋势末端深水衰竭区（exhaustion_zone）自动降杠杆保护：防止在空头/多头陷阱末端高倍滚仓追尾单
        ex_low = playbook.strategic_view.exhaustion_zone_low
        ex_high = playbook.strategic_view.exhaustion_zone_high
        strat_bias = str(playbook.strategic_view.bias or "neutral").lower()
        if (
            ex_low is not None
            and ex_high is not None
            and ex_low <= ref_price <= ex_high
            and ((strat_bias == "bearish" and plan.direction == "short") or (strat_bias == "bullish" and plan.direction == "long"))
        ):
            exhaustion_cap = max(float(self.policy.min_leverage), min(float(self.policy.max_leverage), 3.0))
            leverage = min(leverage, exhaustion_cap)
        risk_clamp_warning: Optional[str] = None
        target_eff_lev = getattr(plan, "target_effective_leverage", None)
        if self._sniper_mode and target_eff_lev is not None and float(target_eff_lev) > 0:
            # 四档实际杠杆模式：直接按「账户净值 × 目标实际杠杆 ÷ 入场价」精确算仓，
            # 并以「可用保证金 95% 安全缓冲 × 交易所安全逐仓杠杆」封顶（若硬风控显式设了 maxRiskPerTradePct 则遵守之）。
            margin_cap_sniper = min(
                available * 0.95,
                equity * float(self.policy.max_margin_usage_pct) / 100.0,
            )
            if self.policy.max_order_margin is not None and float(self.policy.max_order_margin) > 0:
                margin_cap_sniper = min(margin_cap_sniper, float(self.policy.max_order_margin))
            qty_by_margin = (max(0.0, margin_cap_sniper) * leverage) / ref_price
            qty_by_style = (equity * float(target_eff_lev)) / ref_price
            quantity = min(qty_by_style, qty_by_margin)
            raw_style_c = self.strategy_config.get("tradingStyle")
            style_loss_cap = (
                resolve_effective_style_loss_cap_pct(
                    raw_style_c,
                    getattr(plan, "applied_risk_multiplier", None),
                )
                if raw_style_c
                else None
            )
            if style_loss_cap is not None and style_loss_cap > 0 and stop_dist > 0:
                qty_by_style_loss = (equity * float(style_loss_cap) / 100.0) / stop_dist
                if qty_by_style_loss < quantity:
                    quantity = qty_by_style_loss
            if self.policy.max_risk_per_trade_pct is not None and float(self.policy.max_risk_per_trade_pct) > 0:
                policy_risk_cap = float(self.policy.max_risk_per_trade_pct)
                risk_usdt_cap = equity * policy_risk_cap / 100.0
                qty_by_hard_risk = risk_usdt_cap / stop_dist
                if qty_by_hard_risk < quantity:
                    quantity = qty_by_hard_risk
                    risk_clamp_warning = (
                        f"实际杠杆 {float(target_eff_lev):g}x 被硬风控 maxRiskPerTradePct={policy_risk_cap:g}% 缩量"
                        f"（实际风控敞口 {round(risk_usdt_cap, 2)}U）"
                    )
        else:
            qty_by_margin = (effective_margin * leverage) / ref_price
            risk_caps_pct = [
                float(v)
                for v in (
                    plan.risk_pct_equity,
                    cap_plan.max_single_trade_risk_pct,
                    float(self.policy.max_risk_per_trade_pct) if self.policy.max_risk_per_trade_pct is not None else None,
                    sym_budget.max_risk_pct if sym_budget else None,
                )
                if v is not None and float(v) > 0
            ]
            if risk_caps_pct:
                # 始终严格执行“以损定仓”：即使硬风控未显式设置 maxRiskPerTradePct，也绝不允许突破计划与资金预算声明的单笔风险上限
                effective_risk_pct = min(risk_caps_pct)
                risk_usdt = equity * effective_risk_pct / 100.0
                qty_by_risk = risk_usdt / stop_dist
                quantity = min(qty_by_risk, qty_by_margin)
                policy_risk_cap = (
                    float(self.policy.max_risk_per_trade_pct)
                    if self.policy.max_risk_per_trade_pct is not None
                    else None
                )
                if (
                    qty_by_risk < qty_by_margin
                    and policy_risk_cap is not None
                    and effective_risk_pct <= policy_risk_cap + 1e-9
                    and float(plan.risk_pct_equity or 0.0) > policy_risk_cap * 1.25
                ):
                    risk_clamp_warning = (
                        f"计划风险 {plan.risk_pct_equity:g}% 被硬风控 maxRiskPerTradePct={policy_risk_cap:g}% 缩量"
                        f"（实际风控敞口 {round(risk_usdt, 2)}U）"
                    )
            else:
                quantity = qty_by_margin

        # V8.1 小资金账户防死锁兜底（如 100U 账户在回撤防御/B级区间边界叠宽 4H 止损时，按比例算出的名义额略低于 10U 最小下单额）：
        # 只要抬升至最小下单额（+2% 缓冲）后仍严格满足：① 可用保证金预算内；② 实际止损亏损额 <= 硬风控 max_risk_per_trade_pct，
        # 则允许按最小名义额成单，避免小账户被 RiskKernel 永久锁死无法建仓。
        min_notional_f = float(getattr(self.policy, "min_order_notional", 0) or 0.0)
        if (
            self._sniper_mode
            and quantity > 0
            and min_notional_f > 0
            and (quantity * ref_price) < min_notional_f
        ):
            lifted_notional = min_notional_f * 1.02
            lifted_qty = lifted_notional / ref_price
            hard_policy_risk_pct = (
                float(self.policy.max_risk_per_trade_pct)
                if self.policy.max_risk_per_trade_pct is not None
                else None
            )
            lifted_risk_ok = (
                hard_policy_risk_pct is None
                or (lifted_qty * stop_dist) <= (equity * hard_policy_risk_pct / 100.0 + 1e-9)
            )
            if lifted_qty <= qty_by_margin + 1e-12 and lifted_risk_ok:
                quantity = lifted_qty

        if quantity <= 0:
            return None

        action = "open_long" if plan.direction == "long" else "open_short"
        dynamic_tp2 = bool(
            self._sniper_mode
            and self._trader_cfg.get("dynamicTp2Trailing", True)
            and plan.tp2_price is not None
            and plan.tp3_price is None
        )
        tp_target = (
            PlaybookWatcher._compute_dynamic_safety_tp(plan.direction, ref_price, float(plan.tp2_price))
            if (dynamic_tp2 and plan.tp2_price is not None)
            else (plan.tp3_price or plan.tp2_price or plan.tp1_price)
        )
        use_limit = (force_limit_price is not None and force_limit_price > 0) or (plan.order_type == "limit")
        resolved_limit_px = (
            float(force_limit_price)
            if (force_limit_price is not None and force_limit_price > 0)
            else (cur_price if plan.order_type == "limit" else None)
        )
        resolved_order_type = (
            override_order_type
            if (use_limit and override_order_type in {"limit", "post_only"})
            else ("limit" if use_limit else "market")
        )
        resolved_expires_iso = (
            _aware(override_expires_at).isoformat()
            if override_expires_at is not None
            else (_aware(plan.expires_at).isoformat() if plan.expires_at else None)
        )
        execution_role = (
            "playbook_post_confirm_limit"
            if (force_limit_price is not None and force_limit_price > 0)
            else None
        )
        dec: Dict[str, Any] = {
            "action": action,
            "symbol": plan.symbol,
            "quantity": float(quantity),
            "order_type": resolved_order_type,
            "limit_price": resolved_limit_px,
            "leverage": leverage,
            "requested_leverage": leverage,
            "stop_loss_price": plan.stop_loss_price,
            "take_profit_price": tp_target,
            "expires_at": resolved_expires_iso,
            "thesis": plan.thesis or None,
            "invalidation": plan.invalidation_reason or None,
            "reason": f"[作战计划 v{playbook.version} / {plan.scenario_name or plan.plan_id}] {confirm_reason}",
            "source": "playbook_cio",
            "plan_id": plan.plan_id,
            "playbook_id": playbook.playbook_id,
            "playbook_version": playbook.version,
            "trade_plan": {
                "plan_id": plan.plan_id,
                "playbook_id": playbook.playbook_id,
                "playbook_version": playbook.version,
                "scenario_name": plan.scenario_name,
                "stop_loss_price": plan.stop_loss_price,
                "take_profit_price": tp_target,
                "tp1_price": plan.tp1_price,
                "tp1_close_ratio": plan.tp1_close_ratio,
                "move_sl_to_breakeven_on_tp1": plan.move_sl_to_breakeven_on_tp1,
                "tp2_price": plan.tp2_price,
                "tp2_close_ratio": plan.tp2_close_ratio,
                "tp3_price": plan.tp3_price,
                "dynamic_tp2_trailing": dynamic_tp2,
                "invalidation_price": plan.invalidation_price,
            },
        }
        if execution_role:
            dec["execution_role"] = execution_role
        if risk_clamp_warning:
            dec["risk_clamp_warning"] = risk_clamp_warning
        return dec
