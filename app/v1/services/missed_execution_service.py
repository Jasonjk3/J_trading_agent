"""应执行未落地 / 执行缺口检测与审计服务。

双引擎机制：
1. 历史事件落库：将协调器/调度器产生的风控拦截、下单失败、跨价跳过、终审取消/暂缓、看门狗超时、计划与哨兵过期等写入 trader_events（内置去重，防止 30s 守望刷屏）；
2. 实时状态巡检：结合 Agent 运行态、调度器冷却/错误态、最新 Playbook（下次复核时间、待预挂计划、定时哨兵、高危宏观数据）即时发现“悄无声息逾期未跑”的任务，并输出结构化原因与一键补救动作。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Literal, Optional, Tuple
from uuid import uuid4

from loguru import logger
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.v1.crud.trading_agent_crud import get_trading_agent_by_id_and_user
from app.v1.schemas.trading_agent_schema import expand_strategy_config
from models.inner_models.trader_playbook_model import TraderPlaybookModel
from models.inner_models.trader_state_model import TraderEventModel
from models.inner_models.trading_agent_model import TradingAgentStatus

Severity = Literal["critical", "warning", "info"]
Category = Literal["overdue", "blocked", "deferred"]

_MISSED_EVENT_PREFIX = "missed:"
_ACK_EVENT_TYPE = "missed_alert_ack"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _aware_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _naive_utc(dt: Optional[datetime]) -> datetime:
    val = _aware_utc(dt) or _utc_now()
    return val.replace(tzinfo=None)


def _session_id(agent_id: str) -> str:
    return f"live:{agent_id}"


def _format_overdue_cn(minutes: int) -> str:
    m = max(1, int(minutes))
    if m < 60:
        return f"{m}分钟"
    h = m // 60
    rem = m % 60
    if h < 24:
        return f"{h}小时{rem}分" if rem else f"{h}小时"
    d = h // 24
    rh = h % 24
    return f"{d}天{rh}小时" if rh else f"{d}天"


def _format_bj_short(dt: Optional[datetime]) -> str:
    aware = _aware_utc(dt)
    if aware is None:
        return "-"
    bj = aware.astimezone(timezone(timedelta(hours=8)))
    return bj.strftime("%m/%d %H:%M")


async def record_missed_execution_event(
    session: AsyncSession,
    *,
    agent_id: str,
    event_code: str,
    severity: Severity,
    category: Category,
    target_type: str,
    title: str,
    expected_desc: str,
    reason: str,
    symbol: Optional[str] = None,
    expected_at: Optional[datetime] = None,
    plan_id: Optional[str] = None,
    trigger_id: Optional[str] = None,
    action_hint: Optional[Dict[str, Any]] = None,
    dedup_key: Optional[str] = None,
    dedup_minutes: int = 30,
    occurred_at: Optional[datetime] = None,
) -> Optional[str]:
    """将单条未执行/被拦截/失败事件持久化至 trader_events（支持窗口去重防 30s 守望刷屏）。"""
    try:
        sid = _session_id(agent_id)
        now_utc = _aware_utc(occurred_at) or _utc_now()
        ev_type = f"{_MISSED_EVENT_PREFIX}{str(event_code or 'unknown').strip()[:40]}"

        if dedup_key and dedup_minutes > 0:
            cutoff_naive = _naive_utc(now_utc - timedelta(minutes=dedup_minutes))
            recent_res = await session.execute(
                select(TraderEventModel)
                .where(
                    TraderEventModel.session_id == sid,
                    TraderEventModel.event_type == ev_type,
                    TraderEventModel.occurred_at >= cutoff_naive,
                )
                .order_by(desc(TraderEventModel.occurred_at))
                .limit(10)
            )
            for row in recent_res.scalars().all():
                p = row.payload_json if isinstance(row.payload_json, dict) else {}
                if p.get("dedup_key") == dedup_key:
                    return None

        ev_id = str(uuid4())
        payload: Dict[str, Any] = {
            "event_code": event_code,
            "severity": severity,
            "category": category,
            "target_type": target_type,
            "symbol": str(symbol).strip().upper() if symbol else None,
            "title": str(title or "").strip()[:160],
            "expected_desc": str(expected_desc or "").strip()[:200],
            "expected_at": (_aware_utc(expected_at) or now_utc).isoformat(),
            "reason": str(reason or "").strip()[:500],
            "plan_id": plan_id,
            "trigger_id": trigger_id,
            "action_hint": action_hint,
            "dedup_key": dedup_key,
            "acknowledged": False,
        }
        session.add(
            TraderEventModel(
                id=ev_id,
                session_id=sid,
                decision_id=None,
                event_type=ev_type,
                payload_json=payload,
                occurred_at=_naive_utc(now_utc),
                created_at=_naive_utc(now_utc),
            )
        )
        return ev_id
    except Exception as exc:
        logger.debug(f"[MissedExecutionService] 写入未执行审计事件失败（忽略）: {exc}")
        return None


def map_coordinator_event_to_missed(
    ev: Dict[str, Any],
    *,
    now_utc: datetime,
) -> Optional[Dict[str, Any]]:
    """将 PlaybookCoordinator.step() 产生的单条 event 翻译为面向交易员的未执行审计记录参数。"""
    if not isinstance(ev, dict):
        return None
    et = str(ev.get("type") or "").strip()
    sym = str(ev.get("symbol") or "").strip().upper() or None
    plan_id = str(ev.get("plan_id") or "").strip() or None
    reason = str(ev.get("reason") or "").strip()
    sym_prefix = f"{sym} " if sym else ""

    if et == "entry_risk_rejected":
        return {
            "event_code": et,
            "severity": "critical",
            "category": "blocked",
            "target_type": "action_plan",
            "symbol": sym,
            "plan_id": plan_id,
            "title": f"{sym_prefix}触价入场被风控硬拦截",
            "expected_desc": f"{sym_prefix}价格已触达入场区且终审通过，原定立即开仓",
            "reason": reason or "触发 RiskKernel 硬风控否决",
            "expected_at": now_utc,
            "action_hint": {"type": "open_strategy", "label": "调整风控边界", "plan_id": plan_id},
            "dedup_key": f"entry_risk:{plan_id}:{reason[:60]}",
            "dedup_minutes": 30,
        }
    if et == "entry_budget_insufficient":
        return {
            "event_code": et,
            "severity": "warning",
            "category": "blocked",
            "target_type": "action_plan",
            "symbol": sym,
            "plan_id": plan_id,
            "title": f"{sym_prefix}触价入场因资金预算不足暂停",
            "expected_desc": f"{sym_prefix}价格触达入场区，原定执行开仓",
            "reason": reason or "可用保证金或止损距离不足，计划已自动暂停",
            "expected_at": now_utc,
            "action_hint": {"type": "focus_plan", "label": "查看计划", "plan_id": plan_id},
            "dedup_key": f"entry_budget:{plan_id}",
            "dedup_minutes": 30,
        }
    if et == "position_guard_risk_rejected":
        return {
            "event_code": et,
            "severity": "critical",
            "category": "blocked",
            "target_type": "position_guard",
            "symbol": sym,
            "plan_id": plan_id,
            "trigger_id": str(ev.get("trigger_id") or "") or None,
            "title": f"{sym_prefix}持仓防守减仓/离场被拦截",
            "expected_desc": "持仓防守哨兵已触发并决策主动减仓/平仓",
            "reason": reason or "被 RiskKernel 风控规则拦截未执行",
            "expected_at": now_utc,
            "action_hint": {"type": "open_warroom", "label": "查看作战室"},
            "dedup_key": f"guard_risk:{ev.get('trigger_id')}",
            "dedup_minutes": 20,
        }
    if et == "entry_deferred":
        defer_until = str(ev.get("defer_until") or "")
        wait_cnt = ev.get("wait_count") or 1
        return {
            "event_code": et,
            "severity": "info",
            "category": "deferred",
            "target_type": "action_plan",
            "symbol": sym,
            "plan_id": plan_id,
            "title": f"{sym_prefix}触价入场已暂缓等待右侧确认（第{wait_cnt}次）",
            "expected_desc": f"{sym_prefix}首次触达入场区，AI 终审选择暂缓等待收线确认",
            "reason": reason or f"等待右侧确认信号（暂缓至 {defer_until[:16]} UTC）",
            "expected_at": now_utc,
            "action_hint": {"type": "focus_plan", "label": "定位计划", "plan_id": plan_id},
            "dedup_key": f"entry_defer:{plan_id}:{wait_cnt}",
            "dedup_minutes": 15,
        }
    if et == "entry_cancelled":
        return {
            "event_code": et,
            "severity": "info",
            "category": "deferred",
            "target_type": "action_plan",
            "symbol": sym,
            "plan_id": plan_id,
            "title": f"{sym_prefix}触价终审未通过，计划已主动取消",
            "expected_desc": f"{sym_prefix}价格触达入场区，原定入场终审",
            "reason": reason or "AI 终审判定当前盘面前提已破坏，主动放弃本次入场",
            "expected_at": now_utc,
            "action_hint": {"type": "open_warroom", "label": "查看作战室"},
            "dedup_key": f"entry_cancel:{plan_id}",
            "dedup_minutes": 30,
        }
    if et == "prefill_review_cancelled":
        return {
            "event_code": et,
            "severity": "info",
            "category": "deferred",
            "target_type": "action_plan",
            "symbol": sym,
            "plan_id": plan_id,
            "title": f"{sym_prefix}预挂限价单成交前复核已撤单避险",
            "expected_desc": f"{sym_prefix}原定等待限价成交（接近预警或高危数据临近）",
            "reason": reason or "成交前 AI 复核判定存在扫损或宏观剧烈波动风险，已自动撤单避险",
            "expected_at": now_utc,
            "action_hint": {"type": "open_warroom", "label": "查看作战室"},
            "dedup_key": f"prefill_cancel:{plan_id}",
            "dedup_minutes": 30,
        }
    if et == "plan_expired":
        return {
            "event_code": et,
            "severity": "info",
            "category": "deferred",
            "target_type": "action_plan",
            "symbol": sym,
            "plan_id": plan_id,
            "title": f"{sym_prefix}行动计划到期未成交自动过期",
            "expected_desc": f"{sym_prefix}原定有效期内触价成交",
            "reason": reason or "超过计划预设有效期仍未触及入场区间，已自动作废",
            "expected_at": now_utc,
            "action_hint": {"type": "replan_tactical", "label": "触发新战术重估"},
            "dedup_key": f"plan_exp:{plan_id}",
            "dedup_minutes": 120,
        }
    if et == "plan_invalidated":
        return {
            "event_code": et,
            "severity": "info",
            "category": "deferred",
            "target_type": "action_plan",
            "symbol": sym,
            "plan_id": plan_id,
            "title": f"{sym_prefix}行动计划触及失效价未执行作废",
            "expected_desc": f"{sym_prefix}原定按结构入场，但价格先击穿失效位",
            "reason": reason or "行情结构提前破坏，自动作废并撤销对应挂单",
            "expected_at": now_utc,
            "action_hint": {"type": "replan_tactical", "label": "重新评估结构"},
            "dedup_key": f"plan_inv:{plan_id}",
            "dedup_minutes": 120,
        }
    return None


class MissedExecutionService:
    """聚合实时逾期检测 + 历史未执行事件，提供查询与已读确认接口。"""

    async def list_missed_executions(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        *,
        days: int = 7,
        limit: int = 60,
        now_utc: Optional[datetime] = None,
    ) -> Tuple[bool, Dict[str, Any]]:
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, {}

        ref_now = _aware_utc(now_utc) or _utc_now()
        sid = _session_id(agent_id)

        # 1. 读取已确认的实时告警 ID（最近 30 天）
        ack_cutoff = _naive_utc(ref_now - timedelta(days=30))
        ack_res = await session.execute(
            select(TraderEventModel)
            .where(
                TraderEventModel.session_id == sid,
                TraderEventModel.event_type == _ACK_EVENT_TYPE,
                TraderEventModel.occurred_at >= ack_cutoff,
            )
            .order_by(desc(TraderEventModel.occurred_at))
            .limit(200)
        )
        acked_live_ids = set()
        for row in ack_res.scalars().all():
            p = row.payload_json if isinstance(row.payload_json, dict) else {}
            aid = str(p.get("alert_id") or "").strip()
            if aid:
                acked_live_ids.add(aid)

        # 2. 获取当前调度器运行状态（若运行中）
        runner_status: Dict[str, Any] = {}
        try:
            from app.v1.services.live_trading_scheduler import get_live_trading_scheduler

            sched = get_live_trading_scheduler()
            if sched is not None:
                runner = sched._runners.get(agent_id)
                if runner is not None:
                    runner_status = runner.get_status()
        except Exception:
            runner_status = {}

        # 3. 加载最新 Playbook
        pb_res = await session.execute(
            select(TraderPlaybookModel)
            .where(TraderPlaybookModel.session_id == sid)
            .order_by(desc(TraderPlaybookModel.version), desc(TraderPlaybookModel.created_at))
            .limit(1)
        )
        pb_row = pb_res.scalar_one_or_none()
        pb: Any = None
        if pb_row is not None:
            try:
                from trader.playbook.schemas import TradingPlaybook

                pb = TradingPlaybook.model_validate(pb_row.playbook_json)
            except Exception:
                pb = None

        cfg = expand_strategy_config(
            agent.strategy_config or {},
            interval=str((agent.strategy_config or {}).get("technicalAnalysisTimeframe") or "15m"),
        )
        trader_cfg = cfg.get("traderConfig") if isinstance(cfg.get("traderConfig"), dict) else {}
        hard_policy = cfg.get("hardRiskPolicy") if isinstance(cfg.get("hardRiskPolicy"), dict) else {}
        is_running = agent.status == TradingAgentStatus.RUNNING
        kill_switch = bool(hard_policy.get("killSwitch", False))
        last_err = str(runner_status.get("lastError") or "").strip()
        cooldown_until = _aware_utc(
            datetime.fromisoformat(str(runner_status["cooldownUntil"]).replace("Z", "+00:00"))
            if runner_status.get("cooldownUntil")
            else None
        )
        in_cooldown = bool(cooldown_until is not None and cooldown_until > ref_now)

        # 4. 实时逾期 / 阻塞巡检（抓静默未执行的任务）
        live_items: List[Dict[str, Any]] = []

        def _stop_or_sched_reason(default_txt: str) -> str:
            if kill_switch:
                return "风控 Kill Switch 熔断开关已开启，系统已禁止自动开仓/执行"
            if not is_running:
                return "Agent 当前处于已停止状态，导致错过了原定执行时间窗口"
            if in_cooldown and cooldown_until is not None:
                rem_m = max(1, int((cooldown_until - ref_now).total_seconds() // 60))
                return f"调度器因连续异常进入冷却期（剩余约 {rem_m} 分钟）" + (f"：{last_err}" if last_err else "")
            if last_err:
                return f"调度器最近执行报错：{last_err}"
            return default_txt

        if kill_switch:
            aid = f"live:kill_switch:{agent_id}"
            live_items.append({
                "id": aid,
                "source": "live",
                "severity": "critical",
                "category": "blocked",
                "target_type": "scheduler",
                "symbol": None,
                "title": "风控 Kill Switch 已熔断，所有自动开仓已阻断",
                "expected_desc": "正常运行状态下按计划自动挂单与入场",
                "expected_at": ref_now.isoformat(),
                "reason": "检测到策略配置中 Kill Switch 已激活，所有新开仓与预挂单均不会执行，请排查异常原因后解除。",
                "occurred_at": ref_now.isoformat(),
                "overdue_minutes": None,
                "plan_id": None,
                "trigger_id": None,
                "action_hint": {"type": "open_strategy", "label": "检查风控设置"},
                "acknowledged": aid in acked_live_ids,
            })

        if in_cooldown and cooldown_until is not None:
            aid = f"live:cooldown:{cooldown_until.strftime('%Y%m%d%H%M')}"
            rem_m = max(1, int((cooldown_until - ref_now).total_seconds() // 60))
            live_items.append({
                "id": aid,
                "source": "live",
                "severity": "warning",
                "category": "overdue",
                "target_type": "scheduler",
                "symbol": None,
                "title": f"调度器异常冷却中（暂缓自动执行约 {rem_m} 分钟）",
                "expected_desc": "原定每 30 秒持续巡检盘面、挂单与唤醒哨兵",
                "expected_at": ref_now.isoformat(),
                "reason": last_err or "连续多轮执行报错触发保护性冷却，冷却结束后自动恢复。",
                "occurred_at": ref_now.isoformat(),
                "overdue_minutes": None,
                "plan_id": None,
                "trigger_id": None,
                "action_hint": {"type": "replan_tactical", "label": "手动尝试重估"},
                "acknowledged": aid in acked_live_ids,
            })

        if pb is not None:
            # 4.1 定时战术重估逾期
            next_tac = _aware_utc(pb.next_tactical_review_at)
            if next_tac is not None and (ref_now - next_tac).total_seconds() > 180:
                od_min = int((ref_now - next_tac).total_seconds() // 60)
                aid = f"live:tactical_overdue:v{pb.version}:{next_tac.strftime('%Y%m%d%H%M')}"
                live_items.append({
                    "id": aid,
                    "source": "live",
                    "severity": "warning",
                    "category": "overdue",
                    "target_type": "replan",
                    "symbol": None,
                    "title": f"定时战术重估已逾期 {_format_overdue_cn(od_min)} 未执行",
                    "expected_desc": f"原定 {_format_bj_short(next_tac)}（北京时间）自动更新战术计划表（当前仍为 v{pb.version}）",
                    "expected_at": next_tac.isoformat(),
                    "reason": _stop_or_sched_reason("已超过原定战术复核时刻，可能因后端重启或上轮模型调用超时尚未补跑。"),
                    "occurred_at": next_tac.isoformat(),
                    "overdue_minutes": od_min,
                    "plan_id": None,
                    "trigger_id": None,
                    "action_hint": (
                        {"type": "start_agent", "label": "启动 Agent"}
                        if not is_running
                        else {"type": "replan_tactical", "label": "立即补跑战术重估"}
                    ),
                    "acknowledged": aid in acked_live_ids,
                })

            # 4.2 定时战略重估逾期
            next_str = _aware_utc(pb.next_strategic_review_at)
            if next_str is not None and (ref_now - next_str).total_seconds() > 1800:
                od_min = int((ref_now - next_str).total_seconds() // 60)
                aid = f"live:strategic_overdue:v{pb.version}:{next_str.strftime('%Y%m%d%H%M')}"
                live_items.append({
                    "id": aid,
                    "source": "live",
                    "severity": "warning",
                    "category": "overdue",
                    "target_type": "replan",
                    "symbol": None,
                    "title": f"长期战略重估已逾期 {_format_overdue_cn(od_min)} 未执行",
                    "expected_desc": f"原定 {_format_bj_short(next_str)}（北京时间）更新长期战略框架",
                    "expected_at": next_str.isoformat(),
                    "reason": _stop_or_sched_reason("已超过原定战略复核时间，尚未生成新版战略研判。"),
                    "occurred_at": next_str.isoformat(),
                    "overdue_minutes": od_min,
                    "plan_id": None,
                    "trigger_id": None,
                    "action_hint": (
                        {"type": "start_agent", "label": "启动 Agent"}
                        if not is_running
                        else {"type": "replan_strategic", "label": "立即补跑战略重估"}
                    ),
                    "acknowledged": aid in acked_live_ids,
                })

            # 4.3 定时唤醒哨兵（scheduled_time）逾期未唤醒
            for wt in pb.wakeup_triggers:
                if wt.kind == "scheduled_time" and wt.status == "watching" and wt.wake_at is not None:
                    wake_dt = _aware_utc(wt.wake_at)
                    if wake_dt is not None and (ref_now - wake_dt).total_seconds() > 120:
                        od_min = int((ref_now - wake_dt).total_seconds() // 60)
                        aid = f"live:trigger_overdue:{wt.trigger_id}"
                        live_items.append({
                            "id": aid,
                            "source": "live",
                            "severity": "warning",
                            "category": "overdue",
                            "target_type": "wakeup_trigger",
                            "symbol": wt.symbol,
                            "title": f"定时唤醒哨兵已逾期 {_format_overdue_cn(od_min)} 未触发",
                            "expected_desc": f"原定 {_format_bj_short(wake_dt)} 唤醒：{wt.label}",
                            "expected_at": wake_dt.isoformat(),
                            "reason": _stop_or_sched_reason("已到达定时唤醒时刻但哨兵尚未被调度器触发执行。"),
                            "occurred_at": wake_dt.isoformat(),
                            "overdue_minutes": od_min,
                            "plan_id": wt.linked_plan_id,
                            "trigger_id": wt.trigger_id,
                            "action_hint": (
                                {"type": "start_agent", "label": "启动 Agent"}
                                if not is_running
                                else {"type": "replan_tactical", "label": "立即唤醒重估"}
                            ),
                            "acknowledged": aid in acked_live_ids,
                        })

            # 4.4 处于 watching 但暂缓确认窗口已过却停机未复核
            for plan in pb.action_plans:
                if plan.status != "watching":
                    continue
                defer_dt = _aware_utc(plan.entry_defer_until)
                if defer_dt is not None and (ref_now - defer_dt).total_seconds() > 180 and not is_running:
                    od_min = int((ref_now - defer_dt).total_seconds() // 60)
                    aid = f"live:defer_overdue:{plan.plan_id}:{defer_dt.strftime('%Y%m%d%H%M')}"
                    live_items.append({
                        "id": aid,
                        "source": "live",
                        "severity": "warning",
                        "category": "overdue",
                        "target_type": "action_plan",
                        "symbol": plan.symbol,
                        "title": f"{plan.symbol} 暂缓等待确认窗口已过 {_format_overdue_cn(od_min)} 未复核",
                        "expected_desc": f"原定 {_format_bj_short(defer_dt)} K 线收线后再次入场终审",
                        "expected_at": defer_dt.isoformat(),
                        "reason": "Agent 当前已停止运行，未能按时进行收线后的入场终审确认。",
                        "occurred_at": defer_dt.isoformat(),
                        "overdue_minutes": od_min,
                        "plan_id": plan.plan_id,
                        "trigger_id": None,
                        "action_hint": {"type": "start_agent", "label": "启动 Agent", "plan_id": plan.plan_id},
                        "acknowledged": aid in acked_live_ids,
                    })

            # 4.5 高危宏观数据已公布但数据后重估未执行
            if bool(trader_cfg.get("enableMacroCalendarGuard", True)):
                post_delay_min = max(5, int(trader_cfg.get("macroPostEventReplanMinutes") or 15))
                done_slots = set(pb.macro_post_replanned_slots or [])
                now_ts = int(ref_now.timestamp())
                for ev in pb.macro_calendar_events or []:
                    if not ev.is_tier1_crypto_event or not ev.timestamp or not ev.slot_key:
                        continue
                    if ev.slot_key in done_slots:
                        continue
                    elapsed_min = (now_ts - int(ev.timestamp)) / 60.0
                    if post_delay_min + 5 <= elapsed_min <= 360:
                        exp_dt = datetime.fromtimestamp(int(ev.timestamp) + post_delay_min * 60, tz=timezone.utc)
                        od_min = max(1, int(elapsed_min - post_delay_min))
                        aid = f"live:macro_post_overdue:{ev.slot_key}"
                        live_items.append({
                            "id": aid,
                            "source": "live",
                            "severity": "warning",
                            "category": "overdue",
                            "target_type": "macro_event",
                            "symbol": None,
                            "title": f"宏观数据「{ev.title}」公布后重估尚未执行",
                            "expected_desc": f"原定数据公布后 {post_delay_min} 分钟（{_format_bj_short(exp_dt)}）自动重估消化公布值",
                            "expected_at": exp_dt.isoformat(),
                            "reason": _stop_or_sched_reason("数据公布窗口已过，尚未完成数据后战术重估。"),
                            "occurred_at": exp_dt.isoformat(),
                            "overdue_minutes": od_min,
                            "plan_id": None,
                            "trigger_id": None,
                            "action_hint": (
                                {"type": "start_agent", "label": "启动 Agent"}
                                if not is_running
                                else {"type": "replan_tactical", "label": "立即消化数据重估"}
                            ),
                            "acknowledged": aid in acked_live_ids,
                        })

        # 5. 读取最近 N 天落库的历史未执行审计事件
        since_naive = _naive_utc(ref_now - timedelta(days=max(1, min(30, int(days)))))
        ev_res = await session.execute(
            select(TraderEventModel)
            .where(
                TraderEventModel.session_id == sid,
                TraderEventModel.event_type.like(f"{_MISSED_EVENT_PREFIX}%"),
                TraderEventModel.occurred_at >= since_naive,
            )
            .order_by(desc(TraderEventModel.occurred_at))
            .limit(max(10, min(120, int(limit))))
        )
        event_items: List[Dict[str, Any]] = []
        for row in ev_res.scalars().all():
            p = row.payload_json if isinstance(row.payload_json, dict) else {}
            ev_code = str(p.get("event_code") or row.event_type or "").lower()
            # 过滤已物理下线的旧预挂限价单历史事件，避免界面残留过时提醒
            if "resting_limit" in ev_code or "resting_order" in ev_code:
                continue
            occ_iso = (_aware_utc(row.occurred_at) or ref_now).isoformat()
            event_items.append({
                "id": f"evt:{row.id}",
                "source": "event",
                "severity": p.get("severity") or "warning",
                "category": p.get("category") or "blocked",
                "target_type": p.get("target_type") or "action_plan",
                "symbol": p.get("symbol"),
                "title": p.get("title") or row.event_type,
                "expected_desc": p.get("expected_desc") or "",
                "expected_at": p.get("expected_at") or occ_iso,
                "reason": p.get("reason") or "",
                "occurred_at": occ_iso,
                "overdue_minutes": None,
                "plan_id": p.get("plan_id"),
                "trigger_id": p.get("trigger_id"),
                "action_hint": p.get("action_hint"),
                "acknowledged": bool(p.get("acknowledged", False)),
            })

        # 排序：未读实时异常优先（按严重度），再按发生时间倒序
        sev_rank = {"critical": 0, "warning": 1, "info": 2}
        live_items.sort(key=lambda x: (1 if x["acknowledged"] else 0, sev_rank.get(x["severity"], 2), -(x["overdue_minutes"] or 0)))
        all_items = live_items + event_items

        unread_items = [it for it in all_items if not it["acknowledged"]]
        summary = {
            "total": len(all_items),
            "unreadTotal": len(unread_items),
            "unreadAlertCount": sum(1 for it in unread_items if it["severity"] in {"critical", "warning"}),
            "criticalCount": sum(1 for it in unread_items if it["severity"] == "critical"),
            "warningCount": sum(1 for it in unread_items if it["severity"] == "warning"),
            "infoCount": sum(1 for it in unread_items if it["severity"] == "info"),
            "overdueCount": sum(1 for it in all_items if it["category"] == "overdue"),
            "blockedCount": sum(1 for it in all_items if it["category"] == "blocked"),
            "deferredCount": sum(1 for it in all_items if it["category"] == "deferred"),
        }
        return True, {"items": all_items, "summary": summary}

    async def acknowledge_missed_executions(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        *,
        alert_ids: Optional[List[str]] = None,
        ack_all: bool = False,
    ) -> Tuple[bool, str, int]:
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "Agent 不存在", 0

        sid = _session_id(agent_id)
        now_naive = _naive_utc(_utc_now())
        updated = 0

        target_ids = list(alert_ids or [])
        if ack_all:
            ok, data = await self.list_missed_executions(session, agent_id, user_id)
            if ok:
                target_ids = [it["id"] for it in data.get("items", []) if not it.get("acknowledged")]

        if not target_ids:
            return True, "暂无待确认的未执行提醒", 0

        evt_uuids = [tid[4:] for tid in target_ids if tid.startswith("evt:")]
        live_ids = [tid for tid in target_ids if tid.startswith("live:")]

        if evt_uuids:
            ev_res = await session.execute(
                select(TraderEventModel).where(
                    TraderEventModel.session_id == sid,
                    TraderEventModel.id.in_(evt_uuids),
                )
            )
            for row in ev_res.scalars().all():
                p = dict(row.payload_json or {})
                if not p.get("acknowledged"):
                    p["acknowledged"] = True
                    p["acknowledged_at"] = _utc_now().isoformat()
                    row.payload_json = p
                    updated += 1

        if live_ids:
            for lid in live_ids:
                session.add(
                    TraderEventModel(
                        id=str(uuid4()),
                        session_id=sid,
                        decision_id=None,
                        event_type=_ACK_EVENT_TYPE,
                        payload_json={"alert_id": lid, "acknowledged_at": _utc_now().isoformat()},
                        occurred_at=now_naive,
                        created_at=now_naive,
                    )
                )
                updated += 1

        await session.commit()
        return True, f"已确认 {updated} 条提醒", updated


_missed_execution_service: Optional[MissedExecutionService] = None


def get_missed_execution_service() -> MissedExecutionService:
    global _missed_execution_service
    if _missed_execution_service is None:
        _missed_execution_service = MissedExecutionService()
    return _missed_execution_service
