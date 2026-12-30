"""计划驱动 CIO 交易 Agent（战略规划 / 战术计划表 / 入场快速终审 / 闭环复盘与经验提炼）。"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple

from backtest.llm_replay_cache import (
    call_llm_chat_with_replay,
    call_llm_with_replay,
    record_successful_llm_chat_response,
    record_successful_llm_response,
)
from trader.playbook.market_overview import build_multi_tf_market_overview
from trader.playbook.schemas import (
    ActionPlanItem,
    CapitalAllocationPlan,
    CommitteeDirective,
    EntryConfirmationResult,
    MacroCalendarEvent,
    NewsReference,
    PositionGuardReviewResult,
    ScaleInConfirmationResult,
    ScaleInStep,
    StrategicHorizonView,
    StrategicPhaseItem,
    StrategicScenarioBranch,
    SymbolCapitalBudget,
    TacticalHorizonView,
    TradePostMortem,
    TraderLesson,
    TradingPlaybook,
    WakeupTrigger,
    apply_anti_stop_hunt_buffer,
    build_goal_roadmap,
    compute_next_tactical_review_at,
    estimate_action_plan_economics,
    text_implies_right_side_confirmation,
)
from trader.playbook.sniper_sizing import (
    STYLE_EFFECTIVE_LEVERAGE_BANDS,
    STYLE_MAX_SINGLE_TRADE_LOSS_PCT,
    count_consecutive_losses_from_history,
    evaluate_sniper_3d_sizing,
    infer_1d_macro_trend,
    resolve_effective_style_loss_cap_pct,
)
from trader.risk_kernel import HardRiskPolicy

logger = logging.getLogger(__name__)


def _aware(dt: Optional[datetime]) -> datetime:
    if dt is None:
        return datetime.now(timezone.utc)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _extract_json_object(raw_text: str) -> Optional[Dict[str, Any]]:
    text = str(raw_text or "").strip()
    if not text:
        return None
    # 剥离 markdown 代码块
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        candidate = fence.group(1).strip()
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    # 直接解析
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    # 从首个 { 到最后一个 } 截取
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            return None
    return None


def _summarize_klines(snapshot: Any, symbols: Sequence[str]) -> Dict[str, Any]:
    """提取多周期结构化盘面画像（EMA/RSI/ATR/摆动支撑阻力/K线形态 + 最近5根明细）。"""
    return build_multi_tf_market_overview(snapshot, symbols)


def _summarize_positions(account: Any) -> List[Dict[str, Any]]:
    if not hasattr(account, "get_all_positions"):
        return []
    out: List[Dict[str, Any]] = []
    for pos in list(account.get_all_positions() or []):
        out.append({
            "symbol": str(getattr(pos, "symbol", "")),
            "side": str(getattr(pos, "side", "")),
            "quantity": float(getattr(pos, "quantity", 0) or 0),
            "entry_price": float(getattr(pos, "entry_price", 0) or 0),
            "leverage": float(getattr(pos, "leverage", 1) or 1),
            "margin_used": float(getattr(pos, "margin_used", 0) or 0),
            "unrealized_pnl": float(getattr(pos, "unrealized_pnl", 0) or 0),
            "trade_plan": getattr(pos, "trade_plan", None),
        })
    return out


def _compute_same_direction_loss_streak(
    recent_trade_outcomes: Optional[Sequence[Dict[str, Any]]] = None,
    recent_post_mortems: Optional[Sequence[TradePostMortem]] = None,
    recent_stop_outs: Optional[Sequence[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """统计最近连续同方向止损序列（用于防死多/死空锚定预警与旧偏见清零）。"""
    streak_dir: Optional[str] = None
    count = 0
    stop_prices_rev: List[float] = []

    if recent_trade_outcomes:
        for rec in reversed(list(recent_trade_outcomes)):
            raw_pnl = rec.get("realized_pnl") if rec.get("realized_pnl") is not None else (rec.get("pnl") or 0.0)
            pnl = float(raw_pnl)
            if pnl >= 0:
                break
            d = str(rec.get("direction") or rec.get("side") or "").strip().lower()
            if d not in ("long", "short"):
                continue
            if streak_dir is None:
                streak_dir = d
            elif d != streak_dir:
                break
            count += 1
            exit_px = float(rec.get("exit_price") or rec.get("closed_price") or 0.0)
            if exit_px > 0:
                stop_prices_rev.append(round(exit_px, 4))
    elif recent_post_mortems:
        ordered = sorted(list(recent_post_mortems), key=lambda r: _aware(r.created_at), reverse=True)
        for r in ordered:
            if r.outcome != "loss":
                break
            d = str(r.side or "").strip().lower()
            if d not in ("long", "short"):
                continue
            if streak_dir is None:
                streak_dir = d
            elif d != streak_dir:
                break
            count += 1
    elif recent_stop_outs:
        for rec in reversed(list(recent_stop_outs)):
            raw_pnl = rec.get("realized_pnl")
            pnl = float(raw_pnl) if raw_pnl is not None else -1.0
            if pnl >= 0:
                break
            d = str(rec.get("direction") or rec.get("side") or "").strip().lower()
            if d not in ("long", "short"):
                continue
            if streak_dir is None:
                streak_dir = d
            elif d != streak_dir:
                break
            count += 1
            exit_px = float(rec.get("exit_price") or rec.get("closed_price") or 0.0)
            if exit_px > 0:
                stop_prices_rev.append(round(exit_px, 4))

    if count == 0 or streak_dir is None:
        return None
    return {
        "direction": streak_dir,
        "count": count,
        "stop_prices": list(reversed(stop_prices_rev)),
    }


def _build_recent_performance_feedback(
    recent_post_mortems: Optional[Sequence[TradePostMortem]],
) -> Optional[Dict[str, Any]]:
    """从最近已平仓复盘提炼确定性近绩统计与连损/抽风警示，供下一轮计划制定参考。"""
    items = list(recent_post_mortems or [])
    if not items:
        return None
    ordered = sorted(items, key=lambda r: _aware(r.created_at), reverse=True)[:10]
    wins = sum(1 for r in ordered if r.outcome == "win")
    losses = sum(1 for r in ordered if r.outcome == "loss")
    breakevens = sum(1 for r in ordered if r.outcome == "breakeven")
    decided = wins + losses
    win_rate_pct = round((wins / decided) * 100.0, 1) if decided > 0 else 0.0
    total_pnl = round(sum(float(r.realized_pnl or 0.0) for r in ordered), 2)

    consecutive_losses = 0
    for r in ordered:
        if r.outcome == "loss":
            consecutive_losses += 1
        else:
            break

    recent4_losses = [r for r in ordered[:4] if r.outcome == "loss"]
    loss_sides = {str(r.side or "").lower() for r in recent4_losses if r.side}
    whipsaw_detected = len(recent4_losses) >= 3 and len(loss_sides) >= 2

    risk_guardrail_note: Optional[str] = None
    if consecutive_losses >= 3 or whipsaw_detected:
        parts: List[str] = []
        if consecutive_losses >= 3:
            parts.append(f"近期已连续亏损 {consecutive_losses} 笔")
        if whipsaw_detected:
            parts.append("最近 4 笔内多空双向均被打损（震荡市双向抽风高危）")
        parts.append(
            "必须主动进入防御降温模式：严禁在震荡中枢反复猜方向或止损后立刻反手，"
            "优先空仓等待 4H/1D 明确单边结构突破，且下笔风险/杠杆应主动收缩"
        )
        risk_guardrail_note = "；".join(parts) + "。"

    recent_reviews = [
        {
            "symbol": r.symbol,
            "side": r.side,
            "outcome": r.outcome,
            "realized_pnl": round(float(r.realized_pnl or 0.0), 2),
            "return_pct": round(float(r.return_pct or 0.0), 2),
            "holding_hours": round(float(r.holding_hours or 0.0), 2),
            "discipline_score": r.discipline_score,
            "summary": (r.summary or "")[:140],
            "improvement_action": (r.improvement_action or "")[:140],
            "closed_at": _aware(r.created_at).isoformat(),
        }
        for r in ordered[:5]
    ]

    return {
        "sample_size": len(ordered),
        "wins": wins,
        "losses": losses,
        "breakevens": breakevens,
        "win_rate_pct": win_rate_pct,
        "net_realized_pnl_usdt": total_pnl,
        "consecutive_losses": consecutive_losses,
        "whipsaw_detected": whipsaw_detected,
        "risk_guardrail_note": risk_guardrail_note,
        "recent_reviews": recent_reviews,
    }


def _detect_directive_policy_conflicts(
    directives: Sequence[CommitteeDirective],
    policy: HardRiskPolicy,
    equity_usdt: float,
) -> List[str]:
    """检测投委会人工指令中的仓位/杠杆/风险要求是否与 hardRiskPolicy 冲突，避免指令在执行层被暗中大幅缩量。"""
    conflicts: List[str] = []
    max_risk_pct = float(policy.max_risk_per_trade_pct) if policy.max_risk_per_trade_pct is not None else None
    max_lev = float(policy.max_leverage)
    max_margin_usdt = (
        equity_usdt * float(policy.max_margin_usage_pct) / 100.0
        if equity_usdt > 0 and float(policy.max_margin_usage_pct) > 0
        else None
    )
    for d in directives:
        if not d.active or not d.content:
            continue
        txt = d.content
        if max_lev > 0:
            for m in re.finditer(r"(?:杠杆|leverage)?\s*(\d+(?:\.\d+)?)\s*(?:x|X|倍)", txt):
                try:
                    req_lev = float(m.group(1))
                except ValueError:
                    continue
                if 1.0 < req_lev <= 125.0 and req_lev > max_lev + 1e-6:
                    conflicts.append(
                        f"指令提及 {req_lev:g}x 杠杆，超出硬风控 maxLeverage={max_lev:g}x，实际下单将被硬风控截断"
                    )
                    break
        if max_risk_pct is not None:
            for m in re.finditer(r"(?:风险|止损|回撤|risk)[^0-9%]{0,8}(\d+(?:\.\d+)?)\s*%", txt, flags=re.IGNORECASE):
                try:
                    req_risk = float(m.group(1))
                except ValueError:
                    continue
                if 0.1 <= req_risk <= 50.0 and req_risk > max_risk_pct * 1.25:
                    conflicts.append(
                        f"指令提及单笔风险 {req_risk:g}%，超出硬风控 maxRiskPerTradePct={max_risk_pct:g}%，"
                        "按以损定仓规则实际仓位将被显著缩量，请在复核摘要中提醒投委会同步调整硬风控上限"
                    )
                    break
        if max_margin_usdt is not None and max_margin_usdt > 0:
            for m in re.finditer(r"(?:保证金|本金|仓位|投入)[^0-9]{0,8}(\d{3,6}(?:\.\d+)?)\s*(?:u|U|usdt|USDT)", txt):
                try:
                    req_m = float(m.group(1))
                except ValueError:
                    continue
                if req_m > max_margin_usdt * 1.15:
                    conflicts.append(
                        f"指令提及保证金 {req_m:g}U，超出硬风控可用保证金上限 {round(max_margin_usdt, 1)}U"
                        f"（maxMarginUsagePct={float(policy.max_margin_usage_pct):g}%），实际开仓将被缩量"
                    )
                    break
    return conflicts[:5]


def _apply_atr_and_swing_stop_buffer(
    stop_loss: float,
    direction: str,
    entry_low: float,
    entry_high: float,
    symbol_overview: Optional[Dict[str, Any]],
) -> float:
    """P1-2 止损防扫损校验：确保硬止损至少留出 0.5×1H ATR 呼吸空间，并避开紧邻的 4H 摆动流动性止损池。"""
    if not isinstance(symbol_overview, dict) or stop_loss <= 0:
        return stop_loss
    tfs = symbol_overview.get("timeframes")
    if not isinstance(tfs, dict):
        return stop_loss
    tf_1h = (
        tfs.get("1h")
        if isinstance(tfs.get("1h"), dict)
        else (tfs.get("primary") if isinstance(tfs.get("primary"), dict) else {})
    )
    tf_4h = tfs.get("4h") if isinstance(tfs.get("4h"), dict) else {}
    raw_atr = tf_1h.get("atr14")
    try:
        atr_1h = float(raw_atr) if raw_atr is not None else 0.0
    except (TypeError, ValueError):
        atr_1h = 0.0
    if atr_1h <= 0:
        return stop_loss

    min_buf = 0.5 * atr_1h
    max_swing_reach = 1.15 * atr_1h
    d = str(direction or "").lower()
    lo_e = min(entry_low, entry_high)
    hi_e = max(entry_low, entry_high)
    adjusted = stop_loss

    if d == "short":
        if adjusted - hi_e < min_buf:
            adjusted = hi_e + min_buf
        # 锁定比较基准 anchor，严禁在循环内用被外推后的 adjusted 级联攀爬多个历史阶梯摆动高点
        anchor = adjusted
        swings = tf_4h.get("swing_resistances") or tf_1h.get("swing_resistances") or []
        for lv in swings:
            try:
                s_hi = float(lv)
            except (TypeError, ValueError):
                continue
            if (anchor - min_buf) <= s_hi <= (anchor + max_swing_reach):
                adjusted = max(adjusted, s_hi + min_buf)
        return round(adjusted, 6)

    if d == "long":
        if lo_e - adjusted < min_buf:
            adjusted = max(1e-6, lo_e - min_buf)
        # 锁定比较基准 anchor，严禁在循环内级联下跳多个历史阶梯摆动低点
        anchor = adjusted
        swings = tf_4h.get("swing_supports") or tf_1h.get("swing_supports") or []
        for lv in swings:
            try:
                s_lo = float(lv)
            except (TypeError, ValueError):
                continue
            if (anchor - max_swing_reach) <= s_lo <= (anchor + min_buf):
                adjusted = max(1e-6, min(adjusted, s_lo - min_buf))
        return round(adjusted, 6)

    return stop_loss


class PlaybookCIOAgent:
    """首席投资官（CIO）双脑模型调用器：主脑（planner_llm）专注 4H+ 高价值波段主计划，小脑（executor_llm）负责极速纪律核验与复盘。"""

    def __init__(
        self,
        llm: Any,
        strategy_config: Optional[Dict[str, Any]] = None,
        policy: Optional[HardRiskPolicy] = None,
        *,
        planner_llm: Optional[Any] = None,
        planner_model_name: Optional[str] = None,
        executor_model_name: Optional[str] = None,
    ) -> None:
        self.llm = llm
        self.executor_llm = llm
        self.planner_llm = planner_llm or llm
        self.planner_model_name = (
            planner_model_name
            or getattr(self.planner_llm, "model_name", None)
            or getattr(self.planner_llm, "model", None)
        )
        self.executor_model_name = (
            executor_model_name
            or getattr(self.executor_llm, "model_name", None)
            or getattr(self.executor_llm, "model", None)
        )
        self.planner_calls_made: int = 0
        self.executor_calls_made: int = 0
        self.strategy_config = strategy_config or {}
        self.policy = policy or HardRiskPolicy.from_strategy_config(self.strategy_config)

    @property
    def _trader_cfg(self) -> Dict[str, Any]:
        raw = self.strategy_config.get("traderConfig")
        return raw if isinstance(raw, dict) else {}

    @staticmethod
    def _is_non_format_llm_error(err_text: str) -> bool:
        """判断错误是否属于网络/超时/认证/限流类故障（底层已重试，外层不应套娃当作 JSON 格式错误重发）。"""
        lower = str(err_text or "").lower()
        return any(
            kw in lower
            for kw in (
                "超时",
                "timeout",
                "timed out",
                "连接错误",
                "connection",
                "http 401",
                "http 403",
                "http 429",
                "http 5",
                "认证失败",
                "网络请求异常",
            )
        )

    async def _call_json_llm(
        self,
        *,
        system_prompt: str,
        user_payload: Dict[str, Any],
        task_label: str,
        timeout_seconds: Optional[float] = None,
        role: Literal["planner", "executor"] = "executor",
    ) -> Tuple[Optional[Dict[str, Any]], str]:
        target_llm = self.planner_llm if role == "planner" else self.executor_llm
        if role == "planner":
            self.planner_calls_made += 1
        else:
            self.executor_calls_made += 1
        user_text = json.dumps(user_payload, ensure_ascii=False, default=str)
        use_chat = hasattr(target_llm, "chat_complete") and callable(getattr(target_llm, "chat_complete"))
        last_raw = ""
        call_timeout = max(15.0, float(timeout_seconds or 120.0))

        for attempt in range(2):
            prompt_user = (
                user_text
                if attempt == 0
                else (
                    user_text
                    + "\n\n【格式修正要求】上一次回复未能解析为合法 JSON。请严格仅输出一个合法的 JSON 对象，不要包含任何 Markdown 说明文字。"
                )
            )
            try:
                if use_chat:
                    messages = [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": prompt_user},
                    ]
                    res, _meta = await asyncio.wait_for(
                        call_llm_chat_with_replay(
                            target_llm,
                            messages,
                            response_format={"type": "json_object"},
                        ),
                        timeout=call_timeout,
                    )
                    if getattr(res, "error", None):
                        last_raw = str(res.error)
                        if self._is_non_format_llm_error(last_raw):
                            logger.warning(
                                "PlaybookCIOAgent %s(%s) 遇到底层传输/超时/鉴权错误，停止格式重试: %s",
                                task_label,
                                role,
                                last_raw[:200],
                            )
                            break
                        continue
                    last_raw = str(getattr(res, "content", "") or "")
                    finish_reason = str(getattr(res, "finish_reason", "") or "").lower()
                    parsed = _extract_json_object(last_raw)
                    if parsed is not None:
                        await record_successful_llm_chat_response(
                            target_llm,
                            messages,
                            res,
                            response_format={"type": "json_object"},
                        )
                        return parsed, last_raw
                    if finish_reason == "length":
                        logger.warning(
                            "PlaybookCIOAgent %s(%s) 第 %d 次输出达到 max_tokens 上限被截断(finish_reason=length)，raw_len=%d",
                            task_label,
                            role,
                            attempt + 1,
                            len(last_raw),
                        )
                        last_raw = f"[length_truncated] {last_raw}"
                else:
                    combined = f"{system_prompt}\n\n{prompt_user}"
                    last_raw, _meta = await asyncio.wait_for(
                        call_llm_with_replay(target_llm, combined),
                        timeout=call_timeout,
                    )
                    if self._is_non_format_llm_error(last_raw):
                        logger.warning(
                            "PlaybookCIOAgent %s(%s) 遇到底层传输/超时/鉴权错误，停止格式重试: %s",
                            task_label,
                            role,
                            last_raw[:200],
                        )
                        break
                    parsed = _extract_json_object(last_raw)
                    if parsed is not None:
                        await record_successful_llm_response(target_llm, combined, last_raw)
                        return parsed, last_raw
            except asyncio.TimeoutError:
                last_raw = f"LLM调用超时（超过 {call_timeout:.0f}s）"
                logger.warning("PlaybookCIOAgent %s(%s) 调用超时 (%.0fs)，中止等待并降级处理", task_label, role, call_timeout)
                break
            except Exception as exc:
                logger.warning("PlaybookCIOAgent %s(%s) 第 %d 次调用失败: %s", task_label, role, attempt + 1, exc)
                last_raw = str(exc)
                if self._is_non_format_llm_error(last_raw):
                    break

        return None, last_raw

    async def draft_or_revise_playbook(
        self,
        *,
        agent_id: str,
        session_id: str,
        previous_playbook: Optional[TradingPlaybook],
        snapshot: Any,
        account: Any,
        capital_snapshot: Dict[str, Any],
        symbols: Sequence[str],
        directives: Sequence[CommitteeDirective],
        lessons: Sequence[TraderLesson],
        research_context: Optional[Dict[str, Any]] = None,
        recent_post_mortems: Optional[Sequence[TradePostMortem]] = None,
        trigger_reason: str = "initial_plan",
        scope: Literal["strategic", "tactical"] = "tactical",
        as_of: Optional[datetime] = None,
    ) -> TradingPlaybook:
        now_utc = _aware(as_of)
        sniper_mode = bool(self._trader_cfg.get("sniperMode", False))
        tactical_hours = int(self._trader_cfg.get("tacticalReviewHours") or 12)
        strategic_days = int(self._trader_cfg.get("strategicReviewDays") or 7)
        default_tp1_ratio = float(self._trader_cfg.get("defaultTp1CloseRatio") or 0.5)
        default_be_on_tp1 = bool(self._trader_cfg.get("moveSlToBreakevenOnTp1", True))
        authorized_symbols = [str(s).strip().upper() for s in symbols if str(s).strip()]
        base_risk_pct = float(
            self._trader_cfg.get("baseRiskPerTradePct")
            or (
                float(self.policy.max_risk_per_trade_pct)
                if self.policy.max_risk_per_trade_pct is not None
                else 2.0
            )
        )
        consecutive_losses = count_consecutive_losses_from_history(
            recent_stop_outs=(previous_playbook.recent_stop_outs if previous_playbook else None),
            recent_trade_outcomes=(previous_playbook.recent_trade_outcomes if previous_playbook else None),
        )
        if consecutive_losses == 0 and recent_post_mortems:
            fb_tmp = _build_recent_performance_feedback(recent_post_mortems)
            if isinstance(fb_tmp, dict):
                consecutive_losses = int(fb_tmp.get("consecutive_losses") or 0)

        # 拆分长短期计划：仅当存在上一版且本轮为短期战术复核时，走轻量 Tactical Prompt（不重复生成长期战略，大幅省 Token）
        is_tactical_only = (scope == "tactical" and previous_playbook is not None)
        effective_scope: Literal["strategic", "tactical"] = "tactical" if is_tactical_only else "strategic"

        # 提取联网资讯与结构化高危宏观财经日历（用于独立置顶注入 Prompt 与落盘展示）
        raw_ctx = dict(research_context or {})
        web_news_bundle = raw_ctx.pop("web_news", None)
        standalone_macro = raw_ctx.pop("macro_calendar", None)
        news_references: List[NewsReference] = []
        macro_calendar_events: List[MacroCalendarEvent] = []
        web_news_fetched_at: Optional[datetime] = None
        web_news_sources: List[str] = []
        live_web_news_text = ""
        macro_calendar_text = ""
        raw_macro_list: List[Dict[str, Any]] = []
        if isinstance(web_news_bundle, dict):
            live_web_news_text = str(web_news_bundle.get("digest_text") or "").strip()
            macro_calendar_text = str(web_news_bundle.get("macro_calendar_digest") or "").strip()
            if isinstance(web_news_bundle.get("macro_calendar"), list):
                raw_macro_list = list(web_news_bundle.get("macro_calendar") or [])
            web_news_sources = [str(x) for x in (web_news_bundle.get("sources_succeeded") or []) if x]
            fetched_raw = web_news_bundle.get("fetched_at")
            if fetched_raw:
                try:
                    web_news_fetched_at = _aware(datetime.fromisoformat(str(fetched_raw).replace("Z", "+00:00")))
                except Exception:
                    web_news_fetched_at = now_utc
            for raw_item in (web_news_bundle.get("items") or [])[:12]:
                if isinstance(raw_item, dict) and raw_item.get("title"):
                    try:
                        news_references.append(NewsReference.model_validate(raw_item))
                    except Exception:
                        continue
        if not raw_macro_list and isinstance(standalone_macro, list):
            raw_macro_list = list(standalone_macro)
        elif not raw_macro_list and isinstance(standalone_macro, dict):
            raw_macro_list = list(standalone_macro.get("events") or [])
            if not macro_calendar_text:
                macro_calendar_text = str(standalone_macro.get("digest_text") or "").strip()
        for raw_ev in raw_macro_list[:16]:
            if isinstance(raw_ev, dict) and raw_ev.get("title"):
                try:
                    macro_calendar_events.append(MacroCalendarEvent.model_validate(raw_ev))
                except Exception:
                    continue
        if macro_calendar_events and not macro_calendar_text:
            from trader.playbook.live_news_fetcher import format_macro_events_for_prompt
            macro_calendar_text = format_macro_events_for_prompt(
                [e.model_dump(mode="json") for e in macro_calendar_events],
                now=now_utc,
            )

        goal_rm = capital_snapshot.get("goal_roadmap")
        if not isinstance(goal_rm, dict) or not goal_rm.get("stage"):
            goal_rm = build_goal_roadmap(
                equity_usdt=float(capital_snapshot.get("current_equity_usdt") or 1000.0),
                target_profit_usdt=float(capital_snapshot.get("target_profit_usdt") or 0.0),
                current_profit_usdt=float(capital_snapshot.get("current_profit_usdt") or 0.0),
                goal_progress_pct=float(capital_snapshot.get("goal_progress_pct") or 0.0),
                remaining_profit_usdt=float(capital_snapshot.get("remaining_profit_usdt") or 0.0),
                posture=str(capital_snapshot.get("capital_posture") or "normal_accumulation"),  # type: ignore[arg-type]
                recommended_deployable_margin_usdt=float(capital_snapshot.get("recommended_deployable_margin_usdt") or 0.0),
                policy=self.policy,
                trading_style=str(self.strategy_config.get("tradingStyle") or "balanced").lower(),
            )
            capital_snapshot = {**capital_snapshot, "goal_roadmap": goal_rm}

        tm_range = goal_rm.get("target_margin_range_usdt") or [0.0, 0.0]
        tl_range = goal_rm.get("target_leverage_range") or [float(self.policy.min_leverage), float(self.policy.max_leverage)]
        ex_reserve = round(float(capital_snapshot.get("recommended_cash_reserve_pct") or 40.0), 1)
        ex_deploy = round(
            float(
                tm_range[1]
                if len(tm_range) >= 2 and float(tm_range[1]) > 0
                else capital_snapshot.get("recommended_deployable_margin_usdt") or 300.0
            ),
            1,
        )
        ex_sym_margin = round(ex_deploy if len(authorized_symbols) <= 1 else ex_deploy * 0.65, 1)
        ex_risk = round(float(capital_snapshot.get("recommended_max_single_trade_risk_pct") or 1.5), 2)
        ex_lev = round((float(tl_range[0]) + float(tl_range[1])) / 2.0, 1)
        ex_sym = authorized_symbols[0] if authorized_symbols else "BTCUSDT"
        ex_stage_label = str(goal_rm.get("stage_label") or "筑底安全垫期")
        ex_wave_profit = round(float(goal_rm.get("target_profit_per_wave_usdt") or 0.0), 1)
        ex_waves = int(goal_rm.get("planned_waves_to_goal") or 6)
        ex_next_ms = round(float(goal_rm.get("next_milestone_profit_usdt") or 0.0), 1)
        ex_goal_role = (
            "临门锁盈收官"
            if goal_rm.get("stage") == "sprint_lock"
            else ("主趋势波段推进" if goal_rm.get("stage") in {"acceleration", "steady_push"} else "筑底建安全垫")
        )

        common_rules = (
            "你是一位极其冷静、注重资金安全与赔率纪律的首席投资官（CIO 主脑 Planner），负责制定全盘连贯的加密合约作战计划表（Trading Playbook）。\n"
            "【主脑唯一核心使命：专注寻找 4H 级别以上的高价值大波段（High-Value 4H+/1D Swing）】\n"
            "- 你的全部价值在于识别并规划 **4H / 1D / 1W 级别的大结构主波段**，把盘中短线执行核验交给辅助执行层与交易所 OCO，**绝不要在 15m/1H 级窄幅震荡噪音里做 1%~2% 的短平快碎单**！\n"
            "- 每一条 `action_plans` 必须满足 4H+ 波段筛选门槛：① 入场区锚定 4H/1D 关键结构位（4H/1D 摆动高低点、4H EMA50/200、日线颈线/筹码密集成交区、或 4H 旗形/箱体边界）；② 硬止损置于 4H 摆动池安全外侧；③ TP2 锚定 4H/1D 级主波段终点，**自然盈亏比目标 >= 2.5R（常见主流币至少对应 4%~8%+ 价格波段空间）**。\n"
            "- 若当下盘面仅处于 1H 无序中轴震荡、缺少 4H/1D 级别高价值波段与清晰结构位，必须坦然输出 `action_plans: []`，仅在 4H 关键边界挂 0-2 条 `wakeup_triggers` 等待大结构到位，绝不降格打低价值短线单！\n"
            "核心原则：\n"
            "1. 【正期望结构优先 + 回撤防火墙（Drawdown Ratchet）保护，严禁盈利进度催单】\n"
            "   - `capital_snapshot` 中的盈利目标与阶段仅用于「达标守盈」与「回撤防火墙锁仓（`firewall_locked_usdt` / `combat_capital_usdt`）」风控，**绝不是业绩指标或交易配额**！严禁为了“凑够几波/每波必赚多少 U/赶盈利进度”而在低质量震荡区间强行开单或放大风险。\n"
            "   - 严禁“蚊子肉式敷衍碎仓”与“频繁交易蚂蚁搬家”：你必须坚持【低频狙击 + 吃足大波段 + 宁缺毋滥】原则——只有在 4H/1D 清晰结构位与高自然赔率同时成立时才计划开仓；无高赔率机会时必须坦然空仓等待，严禁在震荡中枢反复开平仓消耗胜率与手续费。\n"
            "   - 【先定结构止损、再看自然赔率，严禁为凑 R 倍数压紧止损】：\n"
            "     · 制定单笔计划的顺序必须是：①先选结构入场区 → ②结合波动率与市场结构定出“不被正常噪音扫掉”的硬止损 → ③再按真实结构位定 TP1/TP2 并核算自然赔率。如果把止损放到安全外侧后自然赔率不够好，宁可放弃或等更好的入场价，严禁为了凑出 3R 漂亮数字而把止损死压在摆动高低点旁几美元！\n"
            "     · 波动率与防扫损铁律：结合 `market_overview.timeframes[\"1h\"].atr14` 与 `[\"4h\"].swing_resistances / swing_supports` 评估正常噪音与流动性止损池。硬止损必须位于最近 4H 摆动高低点外侧至少 `0.5× 1H ATR`（引擎会在代码层校验防扫损缓冲），避免停在摆动极值内侧或 `1× 1H ATR` 以内的猎杀靶心区。\n"
            "     · 牢记系统执行【以损定仓】：把止损放宽到真正破坏结构的安全位时，系统会自动等比例缩小开仓张数，单笔最大亏损额仍锁死在 `risk_pct_equity` 红线内（不会亏更多钱），但能显著减少“方向看对却被插针洗出局”的假止损；常规 3x~5x 杠杆即可。\n"
            "   - 【务实分层止盈，让安全垫与波段利润兼得】：\n"
            "     · TP1 锚定最近一级清晰结构位（约 `1.0R ~ 1.5R` 即可，不必强凑高位），用于减仓 `35%~50%` 锁定基础安全垫并自动移保本；\n"
            "     · TP2 锚定 `4H / 1D` 级别大结构目标位（如 `strategic_view.key_supports / key_resistances`），让零风险保本余仓自然博弈 `2.0R ~ 3.5R+` 主波段，严禁在毫无理由的中途主观平仓！\n"
            "   - 【持仓静守与原生浮盈滚仓（Pyramiding）纪律】：\n"
            "     · 常规单边仓位持仓期间（`in_position` / `tp1_hit`），核心任务是持有保本仓吃足 TP2/TP3 主波段，交由交易所原生 OCO 执行止损/止盈，严禁对同一标的重复生成新的独立开仓计划；\n"
            "     · 当投委会指令（`active_directives`）明确要求【浮盈滚仓 / 金字塔加仓】或大趋势破位结构极清晰时，可在主行动计划的 `scale_in_steps` 中配置 1-2 阶浮盈加仓阶梯（滚仓不过三）：必须严格位于顺势浮盈一侧（做空触发价 `< entry_zone_low`、做多 `> entry_zone_high`），采用倒金字塔递减比例（`size_ratio_to_initial <= 1.0`），避开大筹码峰（POC）绞肉机、仅在击穿进入低成交量真空带时加仓，并填写加仓后锁死零本金风险/利润的 `trailing_stop_loss_price`（引擎会代码级强制校验新止损不劣于新合并均价，绝不浮亏补仓）；\n"
            "     · 若指令要求三梯队分批抢跑止盈，可在计划中同时设置 `tp1_price`、`tp2_price`（配合 `tp2_close_ratio`）与终极目标 `tp3_price`。\n"
            "   - 回撤防火墙动态约束：80-100%（临门锁盈期）主动降杠杆防利润回吐；>=100%（已达标守盈期）高现金留存守盈；回撤防御期（`defensive_drawdown`）强制低频止血修复净值。若 `directive_policy_conflicts` 非空，必须在 `revision_summary` 中明确提示投委会硬风控与指令的冲突，切忌隐瞒。\n"
            "2. 强制重视高危宏观财经日历与最新资讯：\n"
            "   - 输入中的 upcoming_macro_calendar（未来 72h / 过去 6h 高危宏观日历，如美国非农 NFP、失业率、CPI、PCE、FOMC 利率决议、鲍威尔讲话等）优先级高于普通新闻，严禁忽略！\n"
            "   - 若未来 6 小时内有【高危 ★★★】美国重磅数据（如非农/CPI/FOMC），必须在 tactical_view.key_catalysts 中明确写出具体北京时间与倒计时，且必须主动采取事件风控（例如：降低杠杆与单笔风险、避免贴近现价挂紧止损单防天地针双杀，或仅挂远端极端插针流动性位）；\n"
            "   - 若高危数据刚刚公布，必须对比【公布值 vs 预期值】判断宏观利多/利空方向，严禁沿用过时旧逻辑逆势扛单。\n"
            "   - 同时结合 live_web_news 最新市场快讯综合评估。\n"
            "2.5 【结合永续衍生品流动性与拥挤度（`market_overview[sym].derivatives`）研判止损池与真假突破】：\n"
            "   - 当输入包含 `derivatives`（OKX 实盘永续的资金费率 `funding_rate_pct`、合约持仓量及 1H/4H/24H 变化 `oi_*_change_pct`、散户与大户多空人数比 `retail_ls_ratio / top_trader_ls_ratio`、主动买卖比与净买量 `taker_*_buy_ratio_pct / taker_*_net_usd_m` 及近 4H 强平簇 `recent_4h_liq_*_zone`）时，必须将其与 K 线结构交叉印证：\n"
            "     · 识别拥挤度与逼空/多杀多风险：负费率 + 空头强平密集 + 主动买盘占比 > 54% 时，反抽往往伴随逼空扫损，做空必须退守更高一级结构或放宽止损避开强平扫荡区；反之高正费率 + 散户高多空比 + OI 激增而价格滞涨时，警惕多杀多洗盘；\n"
            "     · 识别真假资金流：价格反弹但 `oi_4h_change_pct` 明显下降且主动买盘不强，多属空头回补；若价格突破伴随 OI 上升 + 主动买卖量同向净流入，则趋势延续概率显著更高。\n"
            "3. 情景化、点位化的低频精品计划：每个标的默认优先制定 **1 条最高确定性主计划**（另一侧未成型情景优先用 0 Token `wakeup_triggers` 价格警报线守望，仅在双边结构都极清晰或强趋势双轨捕获时才设 2 条同 `scenario_group` 互斥情景）；明确入场区间、硬止损、TP1（OKX 原生条件单减仓 35%~50% 并自动移保本）、TP2（OKX 原生条件单对齐 4H/1D 大结构）、失效价与核心逻辑；无高赔率机会、已有持仓静守期、重大数据落地前或需守盈时宁可 `action_plans` 为空，绝不为了凑计划而硬下单。\n"
            "   - 【单边强趋势双轨捕获铁律（杜绝死等远端深回抽踏空 & 逆势接飞刀）】：\n"
            "     · 当 4H/1D 均线已明确单边趋势且放量突破/跌破后走出 `>= 4~6` 根 1H 横盘旗形整理时，**严禁**将顺势入场区长期高悬在现价 `+3.5%~+5%` 之外干等深反抽：主计划必须贴合 `1H EMA20` 或旗形上下沿设可触达的浅回抽区，并可在同 `scenario_group` 搭配 1 条 `breakdown_below` / `breakout_above` 顺势破位接力计划捕获二段加速；\n"
            "     · 反之，在 4H 明确单边空头趋势下，未出现 4H 底背离与放量实体收回关键前低前，**严禁**逆势挂低吸多单接飞刀。\n"
            "   - 【统一触价终审 + 交易所原生 OCO 执行纪律】：所有入场均由本地 30s 零 Token 守望，价格进入入场区后唤醒你终审（可选择 `execute` / `wait` 等收线 / `cancel`），通过后以市价单入场并立即挂出 OKX 原生分批 TP1/TP2 + SL 条件单。\n"
            "   - 【反整百插针止损缓冲 & 区分失效价与硬止损 & 止损后禁入真空带纪律】：\n"
            "     · 严禁把 `stop_loss_price` 恰好设在整百/整千心理关口（如 ETH `1500.0`、`1600.0` 或 BTC `85000.0`）或明显前高/前低上方仅几美元处！主力极易拉针猎杀止损池，必须向安全外侧留足结构与 ATR 缓冲，依靠系统“以损定仓”自动微缩张数把总亏损额锁在风险红线内；\n"
            "     · 清晰区分 `invalidation_price` 与 `stop_loss_price`：`invalidation_price` 用于未入场前判断原情景提前失效、或持仓后以 1H/4H 实体收盘确认大结构反转，**严禁**把它设在入场区外仅几美元（小于正常 1H 噪音）充当比硬止损更紧的“盘中毛刺止损线”；若无独立的前置作废逻辑，直接与 `stop_loss_price` 对齐即可；\n"
            "     · 每条计划必须提前想好“若被打止损怎么办”：在 `no_chase_vacuum_zone` 标明止损外侧绝不赌气追补的价格真空带，在 `retreat_structure_zone` 标明忍住手退守的下一级大周期高赔率结构区（结合 `recent_stop_outs` 刚止损记录，严禁在刚扫损点位旁几美元原地赌气重开同向单）。\n"
            "   - 【趋势末端防陷阱降杠杆 & 战斗盘/防火墙双账本意识】：\n"
            "     · 核对 `capital_snapshot.firewall_locked_usdt`（锁死保护资金）与 `combat_capital_usdt`（可承受风险的战斗盘），里程碑越高越要保护已锁定安全垫；\n"
            "     · 当价格已深入战略目标末端衰竭区（`exhaustion_zone`）时，哪怕单边趋势看着再吓人，也严禁继续高倍杠杆滚仓追尾单，必须主动降杠杆收口，防逼空/多杀多反扑。\n"
            "   - 【近绩统计与连损降温闭环】：制定计划前必须核对 `recent_performance_feedback`（近 10 笔胜率、净盈亏、连损次数 `consecutive_losses`、多空抽风标记 `whipsaw_detected` 与最近复盘改进建议）；一旦 `consecutive_losses >= 3` 或 `whipsaw_detected=true`，严禁情绪化急于回本或原地反手，必须主动降温、减少出手频率并收紧杠杆风险，优先空仓等待大周期清晰结构。\n"
            "3.5 【极简条件唤醒哨兵（wakeup_triggers）——仅保留两类确定性触发器】：\n"
            "   - 严控数量与间距：非入场用途的 `replan` 价格警报线仅设 **0-2 条**，且目标价必须距离现价至少 **`>= 1.8 × 1H ATR`**（位于真正的 4H 摆动结构外侧），严禁将紧贴现价的小幅破前低/噪音价位设为 `replan` 哨兵，以免频繁推翻已有且尚未失效的 `watching` 主计划自毁好单；\n"
            "   - `price_cross`（关键价格警报线）：现价 `direction`(`above`|`below`) 突破/跌破 `target_price` 时立即唤醒重估或持仓防守；\n"
            "   - `scheduled_time`（定时闹钟）：指定 `wake_at`（UTC ISO 时间）或 `wake_after_minutes`（如重要数据落地后 15 分钟）准时唤醒。\n"
            "4. 绝对服从投委会人工指令（active_directives）、硬风控边界（hard_risk_policy）与人工经验纪律（lessons_learned）。\n"
        )

        if sniper_mode:
            raw_style_cfg = self.strategy_config.get("tradingStyle")
            active_style_raw = str(raw_style_cfg or "balanced").strip().lower()
            style_loss_cap = (
                STYLE_MAX_SINGLE_TRADE_LOSS_PCT.get(active_style_raw)
                if raw_style_cfg
                else None
            )
            sniper_risk_hint = round(
                float(style_loss_cap if style_loss_cap is not None else base_risk_pct),
                2,
            )
            style_prompt_map = {
                "conservative": "保守风格（≤1x 实际杠杆，无附加杠杆 / 现货等价）",
                "balanced": "平衡风格（0~5x 实际杠杆，A级5x / B级3.75x / C级2.5x）",
                "aggressive": "激进风格（5~10x 实际杠杆，A级10x / B级7.5x / C级5x）",
                "ultra_aggressive": f"超激进风格（≥20x 实际杠杆，上限≤{float(self.policy.max_leverage):g}x，高倍下硬止损必须严守预估强平线内侧）",
            }
            active_style_desc = style_prompt_map.get(active_style_raw, style_prompt_map["balanced"])
            sniper_lev_hint = round(
                min(
                    float(self.policy.max_leverage),
                    max(
                        float(self.policy.min_leverage),
                        20.0 if active_style_raw == "ultra_aggressive" else (10.0 if active_style_raw == "aggressive" else (5.0 if active_style_raw == "balanced" else 1.0)),
                    ),
                ),
                1,
            )
            system_prompt = (
                "你是唯一顶级主脑交易员（4H+ 极简波段狙击模式）。你的全部任务只有一个：看清 1D 大周期气候与 4H 核心结构，输出一张干净、可执行、可直接挂上交易所的 4H+ 波段狙击卡（JSON）。\n"
                "【第一性原理硬纪律】\n"
                "1. 只做 4H/1D 级别大结构波段（目标自然赔率 >= 2.0R~3.0R，主流币常见 4%~8%+ 波段空间）。若当前仅在 1H 无序中轴震荡，必须输出 `action_plans: []`，只挂 0-2 条 4H 关键位 `wakeup_triggers` 等待，绝不强行开碎单！\n"
                f"2. 【纯 AI 自主决策 × 纯物理资金底线（当前策略：{active_style_desc}）】\n"
                "   - **交易判断权 100% 归你**：方向、是否博弈逆势大底/大顶、区间双边 OCO、以及具体的入场/止损/TP1/TP2 价位完全由你结合 1D/4H 结构、量能、衍生品拥挤度与消息面自主决定，引擎**不会**用滞后均线强行删单或擅自改写你的止盈止损结构位。\n"
                "   - **引擎只负责 4 条纯物理资金底线**：① 按你诚实声明的 `trend_alignment`（A级 `with_macro` 满档 / B级 `range_boundary` 中档 / C级 `counter_macro` 下沿）与资金阶段自动映射账户实际杠杆与安全逐仓倍数；② 单笔最大亏损硬封顶（保守≤3% / 平衡≤5% / 激进≤10%，超限时优先柔降杠杆而不否决你的方向）；③ 高倍杠杆（≥10x）防爆仓止损校验（确保止损严格位于预估逐仓强平线内侧 80%）；④ 总回撤硬熔断保护。\n"
                "   - **实战建议（软参考）**：顺大势主浪胜率通常高于逆势接飞刀，仅当出现清晰大周期强支撑/阻力、放量插针或底/顶背离共振时再轻仓博弈逆势 C 级单；高倍杠杆下请精准锚定有效结构止损、避开整百整数插针位，避免给出无意义的 4%~5% 过宽止损。\n"
                "2.5 【反死多 / 死空锚定、防衰竭末端追单与逻辑自洽自检铁律】\n"
                "   - **切勿迷信滞后均线排列**：急跌 V 反或急涨破位初期，`ema_alignment` 会滞后保持旧方向。每次决策前**必须**核对 `4h.momentum_structure`（`bullish_reclaim` / `bearish_breakdown` / `rebound_above_ema20` / `pullback_below_ema20`）、`price_vs_ema20_pct`、`price_vs_ema50_pct`、`change_6_bars_pct` 以及 `4h/1h.recent_3_candles`（最近 3 根 K 线量价形态序列）：若 4H 出现 `bullish_reclaim`（现价强势站回 EMA20 与 EMA50 上方且近 6 根大涨），即便 1D `ema_alignment` 仍为 `bearish_bias`，也必须正视逼空反转风险，严禁惯性机械做空；反之 `bearish_breakdown` 时严禁机械抄底。\n"
                "   - **严防衰竭末端地板追空 / 天花板追多**：核对 `4h.atr_distance_from_ema20` 与 `1h.rsi6`：当 `4h.atr_distance_from_ema20 <= -2.0`（或 `price_vs_ema20_pct <= -5%`）且 `1h.rsi6 < 20`（或对称极度超买 `>= +2.0 ATR` / `+5%` 且 `1h.rsi6 > 80`）时，说明短线已严重乖离进入衰竭区，**严禁**为了防踏空把顺势单压在远离 4H EMA20 的地板/天花板位置盲接反转第一针！必须耐心等回抽至 4H EMA20 结构带用 `zone_rejection` 右侧确认，或空仓观望。\n"
                "   - **同向连损必须清零旧偏见**：若 `recent_performance_feedback.same_direction_consecutive_losses.count >= 2` 或出现 `bias_reset_warning`，说明原方向判断已被市场连续证伪（例如空单止损价节节抬高），必须彻底放弃旧方向执念，优先空仓观望或基于最新 4H 结构重新独立判断。\n"
                "   - **强制逻辑自洽**：**严禁**在 `summary`/`report_md` 中写出“原空头/多头结构已被突破失效”的同时，又在 `action_plans` 里继续挂原方向的摸顶空单或抄底多单！若原结构已失效，必须撤退观望（`action_plans: []`）或顺新结构切换方向。\n"
                "3. 【0-Token 三类物理触发武器（按结构自主选用）与未成交作废价】\n"
                "   - **`zone_rejection`（常规 4H 反抽/回踩推荐主力）**：你只需画出 4H/1H 结构带 `[entry_zone_low, entry_zone_high]`，本地哨兵在 **1H 收盘零 Token 校验右侧确认形态**（做空需刺入阻力带后收出净长上影滞涨或阴线反包；做多需刺入支撑带后收出净长下影企稳或阳线反包；自动剔除对称十字陀螺与缩量反向假针）后立即市价进场——**彻底避免盲接光头大阳/大阴飞刀，且自带区间容差避免差 0.2 U 踏空！**\n"
                "   - **`breakout_above` / `breakdown_below`（强单边不回踩启动浪专用）**：当 4H 刚启动强单边（如 `bullish_reclaim`、`bearish_breakdown` 放量突破/破位）不给深回踩时，可选用突破触发——本地哨兵会等待 **1H 放量实体收盘站稳突破位、非长影假突破、且实际盈亏比达标（不追暴涨暴跌后的尾浪）**后立即右侧切入；\n"
                "   - **强单边双轨 OCO 推荐配置**：当 4H 明确处于强单边启动/延续（或刚因 `cancel_if_price` 踏空一次后行情继续单边推进）时，**强烈推荐在同 `scenario_group` 下并行配置 2 条互斥（OCO）计划**：① A 轨 `zone_rejection` 守 4H/1H 浅回抽结构带右侧确认；② B 轨 `breakout_above`（顺多）或 `breakdown_below`（顺空）锚定当前盘整箱体上/下沿或前高/前低破位口等待 1H 放量实体接力——任一轨成交引擎会自动作废另一轨，彻底避免单边主浪连续踏空、反复重规划刷版！\n"
                "   - **`pullback_zone`（纯左侧 Maker 限价裸挂）**：计划制定后**立即**按入场区间中值在交易所挂出 Maker 限价单（支持震荡区间同 `scenario_group` 双向 OCO 互斥挂单），仅建议用于极端大周期铁底/铁顶插针博弈或极清晰震荡箱体边界；若希望保留上一版未成交的 `order_resting` 挂单，必须在 `action_plans` 中保留该挂单条目（零撤单续存排队优先权）；仅当要撤销在途挂单并空仓观望时才输出 `action_plans: []`；\n"
                "   - `tp1_price` 建议锚定第一道 4H 结构支撑/阻力（通常 `1.0R ~ 1.5R`）用于锁盈移保本，把大波段空间留给尾仓 `tp2_price`（引擎会原样尊重你的 TP1 与减仓比例；TP1 成交后尾仓自动开启 0-Token **4H 结构移动止损 + TP2 利润地板动态延展**，因此 `tp2_price` 是保底里程碑而非利润天花板）；\n"
                "   - 强烈建议填写 `cancel_if_price`（未成交作废价）：例如挂空单等反弹至 1535，若价格未反弹就直接跌到 1450，则提前自动撤单作废，防止跌透后反抽时再盲目接单；注意 `cancel_if_price` 必须距现价至少 `>= 1.5 × 1H ATR`（锚定下一级 4H 关键结构），严禁在瀑布单边行情中贴着现价反复设过近的作废价或与 `cancel_if_price` 重叠的同向 `replan` 哨兵引发重复撤挂刷版；若刚触发 `cancel_if_price` 撤单重估且行情已延续破位，应随新结构同步调整入场区，严禁原地保留同入场价仅下移/上移作废价造成反复撤挂；\n"
                "   - 开仓后完全交由交易所原生 SL/TP1/TP2 执行，盘中零情绪干预。\n"
                "4. 重视 `upcoming_macro_calendar` 高危宏观事件（非农/CPI/FOMC 前 15 分钟引擎会自动撤除未成交挂单避险）与 `active_directives` 投委会人工指令。\n"
                "5. 严禁写长篇宏观论文：`tactical_view.report_md` 严格控制在 200 字以内（仅列 1D 气候、4H 结构、核心价位与风控要点）。\n"
                "请全部使用中文，并严格仅输出以下极简 JSON：\n"
                "{\n"
                '  "revision_summary": "一句话说明本版狙击计划核心逻辑（<=60字）",\n'
                '  "capital_plan": {\n'
                f'    "cash_reserve_pct": {ex_reserve},\n'
                f'    "deployable_margin_usdt": {ex_deploy},\n'
                f'    "max_single_trade_risk_pct": {sniper_risk_hint},\n'
                f'    "symbol_budgets": [{{"symbol": "{ex_sym}", "max_margin_usdt": {ex_sym_margin}, "max_risk_pct": {sniper_risk_hint}, "priority_note": "4H+主狙击标的"}}]\n'
                "  },\n"
                '  "strategic_view": {\n'
                '    "horizon": "1D-1W",\n'
                '    "bias": "bullish|bearish|neutral",\n'
                '    "falsification_price": 98500.0,\n'
                '    "falsification_condition": "1D/4H 实体有效击穿此价位即推翻当前大周期判断",\n'
                '    "key_supports": [80000.0],\n'
                '    "key_resistances": [95000.0],\n'
                '    "positioning_bias": "依据当前 1D/4H 最新结构与动量方向客观定调（多/空/震荡均可，严禁照抄旧方向）"\n'
                "  },\n"
                '  "tactical_view": {\n'
                '    "horizon": "4H-3D",\n'
                '    "regime": "trend|range|transition",\n'
                '    "summary": "一句话核心判断（<=60字）",\n'
                '    "report_md": "极简 3-4 条要点（<=200字）：1D 气候 / 4H 结构 / 狙击位与作废逻辑",\n'
                '    "key_catalysts": ["关键宏观事件或结构催化（0-2条）"]\n'
                "  },\n"
                '  "action_plans": [\n'
                "    {\n"
                f'      "symbol": "{ex_sym}",\n'
                f'      "scenario_group": "{ex_sym}:sniper",\n'
                '      "scenario_name": "4H 结构位顺势狙击",\n'
                '      "direction": "long|short",\n'
                '      "macro_1d_trend": "bullish|bearish|range",\n'
                '      "trend_alignment": "with_macro|range_boundary|counter_macro",\n'
                '      "trigger_type": "zone_rejection|breakout_above|breakdown_below|pullback_zone",\n'
                '      "entry_zone_low": 84500.0,\n'
                '      "entry_zone_high": 85200.0,\n'
                f'      "risk_pct_equity": {sniper_risk_hint},\n'
                f'      "requested_leverage": {sniper_lev_hint},\n'
                '      "stop_loss_price": 83200.0,\n'
                '      "tp1_price": 87200.0,\n'
                '      "tp1_close_ratio": 0.4,\n'
                '      "move_sl_to_breakeven_on_tp1": true,\n'
                '      "tp2_price": 89800.0,\n'
                '      "invalidation_price": 83200.0,\n'
                '      "cancel_if_price": 88500.0,\n'
                '      "expires_hours": 48,\n'
                '      "thesis": "一句话写清 4H 结构依据与盈亏比"\n'
                "    }\n"
                "  ],\n"
                '  "wakeup_triggers": [\n'
                "    {\n"
                f'      "symbol": "{ex_sym}",\n'
                '      "kind": "price_cross|scheduled_time",\n'
                '      "purpose": "replan",\n'
                '      "label": "4H 关键结构位告警",\n'
                '      "direction": "above|below",\n'
                '      "target_price": 88500.0,\n'
                '      "expires_hours": 48\n'
                "    }\n"
                "  ]\n"
                "}"
            )
        elif is_tactical_only:
            system_prompt = (
                common_rules
                + "5. 【短期战术轻量更新模式（极速结构化输出）】长期战略方向已在 strategic_anchor 中提供参考，本轮不重复生成 strategic_view 字段，结合最新资讯与多周期盘面快速输出极简 JSON（总输出控制在 1,200 Tokens 以内，report_md 严格 <=300 字要点，严禁长篇大论）：\n"
                "   - 优先顺应战略主方向寻找高胜率顺势波段；**但严禁机械单边锚定**：若 1H/4H 盘面已处于明显宽幅震荡、深跌超卖底背离或强势逼空反抽阶段，请尊重当下结构——宁可空仓等待更高级别强阻力/强支撑，或在结构与赔率清晰时客观评估双向机会，绝不在反弹途中逢小阻力就无脑硬做空。\n"
                "请全部使用中文撰写分析与理由，并严格仅输出以下精简 JSON 结构（示例数值仅作当前账户量级参考，请按实际盘面与风控严谨决策）：\n"
                "{\n"
                '  "revision_summary": "相对上一版短期计划的变化摘要（<=80字，若有风控冲突必须标出）",\n'
                '  "capital_plan": {\n'
                f'    "cash_reserve_pct": {ex_reserve},\n'
                f'    "deployable_margin_usdt": {ex_deploy},\n'
                f'    "max_single_trade_risk_pct": {ex_risk},\n'
                '    "goal_strategy_note": "基于回撤防火墙与战斗盘安全边界的资金配置理由（<=60字）",\n'
                f'    "goal_roadmap_note": "当前处于{ex_stage_label}，坚守回撤防火墙，仅在清晰结构位低频出击",\n'
                f'    "symbol_budgets": [{{"symbol": "{ex_sym}", "max_margin_usdt": {ex_sym_margin}, "max_risk_pct": {ex_risk}, "priority_note": "主关注标的"}}]\n'
                "  },\n"
                '  "tactical_view": {\n'
                '    "horizon": "1d-3d",\n'
                '    "regime": "trend|range|transition",\n'
                '    "report_md": "极简中文 Markdown 要点（<=300字，3-5条：当前结构、关键价位、催化与风控边界，严禁写长篇研报）",\n'
                '    "summary": "一句话精炼总结（<=60字，供交易台窄栏速览）",\n'
                '    "key_catalysts": ["最关键的1-3条短期催化"]\n'
                "  },\n"
                '  "action_plans": [\n'
                "    {\n"
                f'      "symbol": "{ex_sym}",\n'
                f'      "scenario_group": "{ex_sym}:main",\n'
                '      "scenario_name": "回踩支撑做多",\n'
                f'      "goal_role": "{ex_goal_role}",\n'
                '      "direction": "long",\n'
                '      "trigger_type": "zone_rejection|pullback_zone|breakout_above|breakdown_below",\n'
                '      "entry_zone_low": 84500.0,\n'
                '      "entry_zone_high": 85200.0,\n'
                '      "order_type": "market",\n'
                '      "require_confirmation": true,\n'
                f'      "risk_pct_equity": {ex_risk},\n'
                f'      "requested_leverage": {ex_lev},\n'
                '      "stop_loss_price": 83200.0,\n'
                '      "tp1_price": 87200.0,\n'
                '      "tp1_close_ratio": 0.4,\n'
                '      "move_sl_to_breakeven_on_tp1": true,\n'
                '      "tp2_price": 89500.0,\n'
                '      "tp2_close_ratio": 0.5,\n'
                '      "tp3_price": null,\n'
                '      "scale_in_steps": [],\n'
                '      "invalidation_price": 82800.0,\n'
                '      "expires_hours": 36,\n'
                '      "thesis": "回踩 4H 支撑带且赔率 > 2:1，兑现后可实质推进当前阶段盈利目标",\n'
                '      "invalidation_reason": "有效跌破支撑结构",\n'
                '      "no_chase_vacuum_zone": "若止损被打穿，82500-83100 真空带严禁赌气原地补多",\n'
                '      "retreat_structure_zone": "退守周线级强支撑 80200-81000 出现企稳信号再评估"\n'
                "    }\n"
                "  ],\n"
                '  "wakeup_triggers": [\n'
                "    {\n"
                f'      "symbol": "{ex_sym}",\n'
                '      "kind": "price_cross|scheduled_time",\n'
                '      "purpose": "replan|entry_check|position_guard",\n'
                '      "label": "触及关键结构支撑/阻力位时唤醒复核",\n'
                '      "direction": "below",\n'
                '      "target_price": 84000.0,\n'
                '      "wake_after_minutes": null,\n'
                '      "expires_hours": 24,\n'
                '      "note": "触及后结合量能与多周期结构决定是否重估或执行"\n'
                "    }\n"
                "  ]\n"
                "}"
            )
        else:
            system_prompt = (
                common_rules
                + "5. 【全量战略+战术规划模式（Markdown 机构研报范式）】本轮需要同时输出长期战略计划（`strategic_view.report_md`）与短期战术计划（`tactical_view.report_md`）以及可执行 `action_plans`：\n"
                "   - 长期战略计划 `strategic_view.report_md` 必须直接用结构优雅的中文 Markdown 撰写（不要堆碎 JSON 字段），涵盖四大板块：\n"
                "     1) `### 一、核心路径与四大底层驱动`：把【宏观流动性、链上供需/解锁抛压、机构/ETF资金流、协议升级与叙事时间锚】拼在同一张时间轴上，拒绝单边一根筋，明确主路径形态（如先超卖诱多抽针 -> 主跌寻底 -> 末期共振反转的 N 型结构）；\n"
                "     2) `### 二、分阶段走势推演`：用 Markdown 表格（时间阶段 | 核心催化剂 | 推演区间与关键位 | 盘面心理与战术姿态）拆解 2-3 个清晰阶段；\n"
                "     3) `### 三、概率剧本与核心证伪线`：列出主剧本（如55%）、次剧本（如30%，写明首仓止损后绝不在真空带赌气补单、退守哪一级大结构颈线再战）、小概率证伪剧本（如15%，标出“我错了”的硬开关）；\n"
                "     4) `### 四、账户节奏与反转共振信号`：对齐盈利目标里程碑与防火墙锁仓、标出深水区降杠杆过渡纪律及 2-3 条反手共振发令枪。\n"
                "   - 同时在 `strategic_view` 中填写少量机器可执行数值锚点：`falsification_price`（触及即强制升级全量战略重审）、`exhaustion_zone_low` / `exhaustion_zone_high`（深水末端降杠杆区）、`key_supports`、`key_resistances`、`target_range`。\n"
                "   - 【大周期锚定铁律】`market_overview.timeframes` 已提供 `1w`（周线）与 `1d`（日线）及 `ema200 / rsi6 / swing_resistances / swing_supports`：制定 1M-3M 长期战略时，`falsification_price`、`exhaustion_zone` 与季度目标区间必须锚定 `1d/1w` 级别关键结构（日线/周线颈线、EMA50/EMA200 或周线摆动高低点），严禁用仅 1-2 天波动幅度的 4H 局部小高点充当季度战略证伪线！\n"
                "   - 短期战术计划 `tactical_view.report_md` 同样直接用精炼 Markdown 撰写（当前多周期结构、未来 72h 催化、盯盘重心与本版修订变化）。\n"
                "请全部使用中文撰写分析与理由，并严格仅输出以下精简 JSON 结构（示例数值仅作当前账户量级参考，请按实际盘面与风控严谨决策）：\n"
                "{\n"
                '  "revision_summary": "一句精炼的变化摘要（<=80字）",\n'
                '  "capital_plan": {\n'
                f'    "cash_reserve_pct": {ex_reserve},\n'
                f'    "deployable_margin_usdt": {ex_deploy},\n'
                f'    "max_single_trade_risk_pct": {ex_risk},\n'
                '    "goal_strategy_note": "基于当前战斗盘/防火墙资金边界的简洁资金说明",\n'
                f'    "goal_roadmap_note": "当前处于{ex_stage_label}，坚守回撤防火墙，仅在清晰大结构位低频狙击",\n'
                f'    "symbol_budgets": [{{"symbol": "{ex_sym}", "max_margin_usdt": {ex_sym_margin}, "max_risk_pct": {ex_risk}, "priority_note": "主关注标的"}}]\n'
                "  },\n"
                '  "strategic_view": {\n'
                '    "horizon": "1M-3M",\n'
                '    "bias": "bullish|bearish|neutral",\n'
                '    "report_md": "完整结构化的中文 Markdown 长期战略计划（含四大底层驱动、分阶段推演表格、三种概率剧本与硬证伪线、账户节奏与反转共振信号）",\n'
                '    "falsification_price": 98500.0,\n'
                '    "falsification_condition": "周线放巨量实体站稳证伪价且机构资金连续净流入",\n'
                '    "exhaustion_zone_low": 78000.0,\n'
                '    "exhaustion_zone_high": 81500.0,\n'
                '    "key_supports": [80000.0],\n'
                '    "key_resistances": [95000.0],\n'
                '    "target_range": "82000-96000",\n'
                '    "positioning_bias": "逢回踩分批做多为主"\n'
                "  },\n"
                '  "tactical_view": {\n'
                '    "horizon": "1d-3d",\n'
                '    "regime": "trend|range|transition",\n'
                '    "report_md": "清晰简洁的中文 Markdown 短期战术计划（含当前结构与催化、关键点位与盯盘重心、相对上版变化与风控纪律）",\n'
                '    "summary": "一句话精炼总结（<=60字）",\n'
                '    "key_catalysts": ["最关键的1-3条短期催化"]\n'
                "  },\n"
                '  "action_plans": [\n'
                "    {\n"
                f'      "symbol": "{ex_sym}",\n'
                f'      "scenario_group": "{ex_sym}:main",\n'
                '      "scenario_name": "回踩支撑做多",\n'
                f'      "goal_role": "{ex_goal_role}",\n'
                '      "direction": "long",\n'
                '      "trigger_type": "zone_rejection|pullback_zone|breakout_above|breakdown_below",\n'
                '      "entry_zone_low": 84500.0,\n'
                '      "entry_zone_high": 85200.0,\n'
                '      "order_type": "market",\n'
                '      "require_confirmation": true,\n'
                f'      "risk_pct_equity": {ex_risk},\n'
                f'      "requested_leverage": {ex_lev},\n'
                '      "stop_loss_price": 83200.0,\n'
                '      "tp1_price": 87200.0,\n'
                '      "tp1_close_ratio": 0.4,\n'
                '      "move_sl_to_breakeven_on_tp1": true,\n'
                '      "tp2_price": 89500.0,\n'
                '      "tp2_close_ratio": 0.5,\n'
                '      "tp3_price": null,\n'
                '      "scale_in_steps": [],\n'
                '      "invalidation_price": 82800.0,\n'
                '      "expires_hours": 36,\n'
                '      "thesis": "回踩 4H 支撑带且赔率 > 2:1，兑现后可实质推进当前阶段盈利目标",\n'
                '      "invalidation_reason": "有效跌破支撑结构",\n'
                '      "no_chase_vacuum_zone": "若止损被打穿，82500-83100 真空带严禁赌气原地补多",\n'
                '      "retreat_structure_zone": "退守周线级强支撑 80200-81000 出现企稳信号再评估"\n'
                "    }\n"
                "  ],\n"
                '  "wakeup_triggers": [\n'
                "    {\n"
                f'      "symbol": "{ex_sym}",\n'
                '      "kind": "price_cross|scheduled_time",\n'
                '      "purpose": "replan|entry_check|position_guard",\n'
                '      "label": "触及关键结构支撑/阻力位时唤醒复核",\n'
                '      "direction": "below",\n'
                '      "target_price": 84000.0,\n'
                '      "wake_after_minutes": null,\n'
                '      "expires_hours": 24,\n'
                '      "note": "触及后结合量能与多周期结构决定是否重估或执行"\n'
                "    }\n"
                "  ]\n"
                "}"
            )

        prev_summary: Optional[Dict[str, Any]] = None
        preserved_open_plans: List[ActionPlanItem] = []
        preserved_human_triggers: List[WakeupTrigger] = []
        preserved_all_active_triggers: List[WakeupTrigger] = []
        preserved_recent_triggered: List[WakeupTrigger] = []
        if previous_playbook is not None:
            preserved_open_plans = [
                p.model_copy(deep=True)
                for p in previous_playbook.action_plans
                if p.status in {"in_position", "tp1_hit", "confirming"}
            ]
            for wt in previous_playbook.wakeup_triggers:
                if wt.status == "triggered":
                    fired_at = _aware(wt.last_triggered_at) if wt.last_triggered_at else _aware(previous_playbook.as_of)
                    if (now_utc - fired_at).total_seconds() <= 24 * 3600:
                        preserved_recent_triggered.append(wt.model_copy(deep=True))
                    continue
                if wt.status not in {"watching", "armed"}:
                    continue
                if wt.expires_at is not None and _aware(wt.expires_at) <= now_utc:
                    continue
                preserved_all_active_triggers.append(wt.model_copy(deep=True))
                if wt.source == "human":
                    preserved_human_triggers.append(wt.model_copy(deep=True))
            preserved_recent_triggered.sort(
                key=lambda w: _aware(w.last_triggered_at) if w.last_triggered_at else datetime.min.replace(tzinfo=timezone.utc),
                reverse=True,
            )
            preserved_recent_triggered = preserved_recent_triggered[:5]
            if is_tactical_only:
                # 轻量战术模式：仅传压缩的长期战略锚点，不传冗长历史叙述
                sv = previous_playbook.strategic_view
                prev_summary = {
                    "version": previous_playbook.version,
                    "capital_posture": previous_playbook.capital_plan.capital_posture,
                    "strategic_anchor": {
                        "horizon": sv.horizon,
                        "bias": sv.bias,
                        "target_range": sv.target_range,
                        "key_supports": sv.key_supports[:4],
                        "key_resistances": sv.key_resistances[:4],
                        "positioning_bias": sv.positioning_bias,
                        "falsification_price": sv.falsification_price,
                        "falsification_condition": sv.falsification_condition,
                        "exhaustion_zone": (
                            [sv.exhaustion_zone_low, sv.exhaustion_zone_high]
                            if (sv.exhaustion_zone_low or sv.exhaustion_zone_high)
                            else None
                        ),
                        "report_md_excerpt": (sv.report_md or sv.macro_narrative or "")[:700],
                    },
                    "prev_tactical_summary": (previous_playbook.tactical_view.summary or "")[:240],
                    "active_open_plans": [
                        {
                            "plan_id": p.plan_id,
                            "symbol": p.symbol,
                            "direction": p.direction,
                            "status": p.status,
                            "entry_price": p.entry_price,
                            "entry_quantity": p.entry_quantity,
                            "stop_loss_price": p.current_stop_loss or p.stop_loss_price,
                            "tp1_price": p.tp1_price,
                            "tp2_price": p.tp2_price,
                            "tp3_price": p.tp3_price,
                            "scale_in_count": p.scale_in_count,
                            "scale_in_steps": [
                                {
                                    "step_index": st.step_index,
                                    "trigger_price": st.trigger_price,
                                    "size_ratio_to_initial": st.size_ratio_to_initial,
                                    "trailing_stop_loss_price": st.trailing_stop_loss_price,
                                    "status": st.status,
                                }
                                for st in p.scale_in_steps
                            ],
                        }
                        for p in preserved_open_plans
                    ],
                    "recent_plans": [
                        {
                            "symbol": p.symbol,
                            "direction": p.direction,
                            "scenario_name": p.scenario_name,
                            "status": p.status,
                            **(
                                {
                                    "entry_zone_low": p.entry_zone_low,
                                    "entry_zone_high": p.entry_zone_high,
                                    "resting_order_price": p.resting_order_price,
                                    "stop_loss_price": p.stop_loss_price,
                                    "tp1_price": p.tp1_price,
                                    "tp2_price": p.tp2_price,
                                    "cancel_if_price": p.cancel_if_price,
                                }
                                if p.status == "order_resting"
                                else {}
                            ),
                            "status_reason": (p.status_reason or "")[:100],
                        }
                        for p in previous_playbook.action_plans[:5]
                    ],
                    "recent_wakeup_triggers": [
                        {
                            "symbol": wt.symbol,
                            "kind": wt.kind,
                            "purpose": wt.purpose,
                            "source": wt.source,
                            "status": wt.status,
                            "label": wt.label,
                            "triggered_reason": wt.triggered_reason,
                        }
                        for wt in previous_playbook.wakeup_triggers[:6]
                    ],
                }
            else:
                prev_summary = {
                    "version": previous_playbook.version,
                    "as_of": previous_playbook.as_of.isoformat(),
                    "capital_posture": previous_playbook.capital_plan.capital_posture,
                    "strategic_view": previous_playbook.strategic_view.model_dump(mode="json"),
                    "tactical_view": previous_playbook.tactical_view.model_dump(mode="json"),
                    "active_open_plans": [
                        {
                            "plan_id": p.plan_id,
                            "symbol": p.symbol,
                            "direction": p.direction,
                            "status": p.status,
                            "entry_price": p.entry_price,
                            "entry_quantity": p.entry_quantity,
                            "stop_loss_price": p.current_stop_loss or p.stop_loss_price,
                            "tp1_price": p.tp1_price,
                            "tp2_price": p.tp2_price,
                            "tp3_price": p.tp3_price,
                            "scale_in_count": p.scale_in_count,
                            "scale_in_steps": [
                                {
                                    "step_index": st.step_index,
                                    "trigger_price": st.trigger_price,
                                    "size_ratio_to_initial": st.size_ratio_to_initial,
                                    "trailing_stop_loss_price": st.trailing_stop_loss_price,
                                    "status": st.status,
                                }
                                for st in p.scale_in_steps
                            ],
                        }
                        for p in preserved_open_plans
                    ],
                    "recent_plans": [
                        {
                            "plan_id": p.plan_id,
                            "symbol": p.symbol,
                            "direction": p.direction,
                            "scenario_name": p.scenario_name,
                            "status": p.status,
                            **(
                                {
                                    "entry_zone_low": p.entry_zone_low,
                                    "entry_zone_high": p.entry_zone_high,
                                    "resting_order_price": p.resting_order_price,
                                    "stop_loss_price": p.stop_loss_price,
                                    "tp1_price": p.tp1_price,
                                    "tp2_price": p.tp2_price,
                                    "cancel_if_price": p.cancel_if_price,
                                }
                                if p.status == "order_resting"
                                else {}
                            ),
                            "status_reason": p.status_reason,
                        }
                        for p in previous_playbook.action_plans[:8]
                    ],
                    "recent_wakeup_triggers": [
                        {
                            "symbol": wt.symbol,
                            "kind": wt.kind,
                            "purpose": wt.purpose,
                            "source": wt.source,
                            "status": wt.status,
                            "label": wt.label,
                            "triggered_reason": wt.triggered_reason,
                        }
                        for wt in previous_playbook.wakeup_triggers[:8]
                    ],
                }

        lesson_cap = 10 if is_tactical_only else 20
        market_overview_data = _summarize_klines(snapshot, authorized_symbols)
        # 传递给 LLM 的资金快照仅保留阶段/回撤防火墙边界，剥离“分几波、每波必赚多少 U”的催单配额字段
        llm_capital_snapshot = dict(capital_snapshot)
        raw_style_payload = self.strategy_config.get("tradingStyle")
        use_style_eff_lev = bool(sniper_mode and raw_style_payload)
        active_style_payload = str(raw_style_payload).strip().lower() if raw_style_payload else ""
        if use_style_eff_lev:
            llm_capital_snapshot.pop("recommended_max_single_trade_risk_pct", None)
            llm_capital_snapshot.pop("goal_roadmap", None)
        if isinstance(llm_capital_snapshot.get("goal_roadmap"), dict):
            sanitized_rm = dict(llm_capital_snapshot["goal_roadmap"])
            for _quota_key in (
                "planned_waves_to_goal",
                "target_profit_per_wave_usdt",
                "next_milestone_profit_usdt",
            ):
                sanitized_rm.pop(_quota_key, None)
            llm_capital_snapshot["goal_roadmap"] = sanitized_rm

        directive_conflicts = _detect_directive_policy_conflicts(
            directives,
            self.policy,
            float(capital_snapshot.get("current_equity_usdt") or 0.0),
        )

        perf_feedback = _build_recent_performance_feedback(recent_post_mortems)
        if perf_feedback is None and previous_playbook and previous_playbook.recent_trade_outcomes:
            outcomes_recent = list(previous_playbook.recent_trade_outcomes[-10:])
            w_cnt = sum(1 for r in outcomes_recent if float(r.get("realized_pnl") or 0.0) > 0)
            l_cnt = sum(1 for r in outcomes_recent if float(r.get("realized_pnl") or 0.0) < 0)
            decided_cnt = w_cnt + l_cnt
            perf_feedback = {
                "sample_size": len(outcomes_recent),
                "wins": w_cnt,
                "losses": l_cnt,
                "win_rate_pct": round((w_cnt / decided_cnt) * 100.0, 1) if decided_cnt > 0 else 0.0,
                "net_realized_pnl_usdt": round(sum(float(r.get("realized_pnl") or 0.0) for r in outcomes_recent), 2),
                "consecutive_losses": consecutive_losses,
                "recent_outcomes": outcomes_recent[-5:],
            }

        same_dir_loss_streak = _compute_same_direction_loss_streak(
            recent_trade_outcomes=(previous_playbook.recent_trade_outcomes if previous_playbook else None),
            recent_post_mortems=recent_post_mortems,
            recent_stop_outs=(previous_playbook.recent_stop_outs if previous_playbook else None),
        )
        if same_dir_loss_streak:
            if perf_feedback is None:
                perf_feedback = {
                    "consecutive_losses": consecutive_losses,
                }
            perf_feedback["same_direction_consecutive_losses"] = same_dir_loss_streak
            streak_cnt = int(same_dir_loss_streak.get("count") or 0)
            streak_dir = str(same_dir_loss_streak.get("direction") or "")
            if streak_cnt >= 2:
                dir_cn = "做空(short)" if streak_dir == "short" else "做多(long)"
                stops = same_dir_loss_streak.get("stop_prices") or []
                stops_str = f"，止损价序列={stops}" if stops else ""
                perf_feedback["bias_reset_warning"] = (
                    f"你已连续 {streak_cnt} 笔{dir_cn}被打止损{stops_str}！"
                    "原方向假设大概率已被盘面证伪，系统已清零上一版旧方向偏见。"
                    "本轮必须基于当前最新 1D/4H 价格位置、momentum_structure 与 EMA20/EMA50 偏离度完全独立重新定调，"
                    "严禁惯性继续同向摸顶/抄底。"
                )
                # 仅在发给 LLM 的 prev_summary 副本中清零同向催眠旧偏见，保留在途挂单/持仓/关键价位
                if isinstance(prev_summary, dict) and previous_playbook is not None:
                    prev_bias = str(previous_playbook.strategic_view.bias or "").strip().lower()
                    bias_matches = (
                        (streak_dir == "short" and prev_bias == "bearish")
                        or (streak_dir == "long" and prev_bias == "bullish")
                    )
                    if bias_matches:
                        reset_note = "原同向偏见已因连续止损自动清零，请完全依据当前最新盘面重新独立定调"
                        if isinstance(prev_summary.get("strategic_anchor"), dict):
                            prev_summary["strategic_anchor"]["bias"] = "neutral_reset_after_consecutive_same_side_losses"
                            prev_summary["strategic_anchor"]["positioning_bias"] = reset_note
                            prev_summary["strategic_anchor"]["report_md_excerpt"] = ""
                            prev_summary["prev_tactical_summary"] = ""
                        if isinstance(prev_summary.get("strategic_view"), dict):
                            prev_summary["strategic_view"]["bias"] = "neutral_reset_after_consecutive_same_side_losses"
                            prev_summary["strategic_view"]["positioning_bias"] = reset_note
                            prev_summary["strategic_view"]["report_md"] = ""
                            prev_summary["strategic_view"]["macro_narrative"] = ""
                        if isinstance(prev_summary.get("tactical_view"), dict):
                            prev_summary["tactical_view"]["summary"] = ""
                            prev_summary["tactical_view"]["report_md"] = ""

        user_payload: Dict[str, Any] = {
            "as_of": now_utc.isoformat(),
            "review_scope": effective_scope,
            "sniper_mode": sniper_mode,
            **(
                {"style_max_single_trade_loss_pct": STYLE_MAX_SINGLE_TRADE_LOSS_PCT.get(active_style_payload)}
                if use_style_eff_lev
                else {"base_risk_per_trade_pct": round(base_risk_pct, 2)}
            ),
            "consecutive_losses": consecutive_losses,
            "trigger_reason": trigger_reason,
            "authorized_symbols": authorized_symbols,
            "trading_style": self.strategy_config.get("tradingStyle", "balanced"),
            "trading_cycle": self.strategy_config.get("tradingCycle", "short_term"),
            "capital_snapshot": llm_capital_snapshot,
            "hard_risk_policy": self.policy.public_summary(),
            "open_positions": _summarize_positions(account),
            "market_overview": market_overview_data,
            "upcoming_macro_calendar": macro_calendar_text or "（未来 72 小时暂无高危宏观财经日历事件或当前未启用实时日历）",
            "live_web_news": live_web_news_text or "（本次未启用联网资讯或暂无可用结果）",
            "research_context": raw_ctx,
            "active_directives": [
                {
                    "scope": d.scope,
                    "symbol": d.symbol,
                    "content": d.content,
                }
                for d in directives
                if d.active
            ],
            "directive_policy_conflicts": directive_conflicts,
            "lessons_learned": [
                {
                    "title": ls.title,
                    "category": ls.category,
                    "pinned": ls.pinned,
                    "rule_text": ls.rule_text,
                }
                for ls in lessons
                if ls.enabled
            ][:lesson_cap],
            "recent_stop_outs": (list(previous_playbook.recent_stop_outs[-5:]) if previous_playbook else []),
            "recent_performance_feedback": perf_feedback,
            "previous_playbook": prev_summary,
        }

        replan_timeout = min(300.0, max(30.0, float(self._trader_cfg.get("cioReplanTimeoutSeconds") or 210.0)))
        parsed, raw_resp = await self._call_json_llm(
            system_prompt=system_prompt,
            user_payload=user_payload,
            task_label=f"draft_playbook({effective_scope})",
            timeout_seconds=replan_timeout,
            role="planner",
        )

        new_version = (previous_playbook.version + 1) if previous_playbook else 1
        next_tactical = compute_next_tactical_review_at(
            now_utc,
            self._trader_cfg,
            tactical_review_hours=tactical_hours,
        )
        if not is_tactical_only or previous_playbook is None or previous_playbook.next_strategic_review_at is None:
            next_strategic = now_utc + timedelta(days=max(1, strategic_days))
        else:
            next_strategic = _aware(previous_playbook.next_strategic_review_at)

        directive_texts = [d.content.strip() for d in directives if d.active and d.content.strip()]

        if parsed is None:
            is_len_trunc = str(raw_resp or "").startswith("[length_truncated]")
            logger.warning("PlaybookCIOAgent 规划 JSON 解析失败，回退至安全观望计划表: %s", raw_resp[:200])
            cap_plan = self._build_capital_plan({}, capital_snapshot, authorized_symbols)
            strat_view = (
                previous_playbook.strategic_view.model_copy(deep=True)
                if previous_playbook
                else StrategicHorizonView(updated_at=now_utc, next_review_at=next_strategic)
            )
            fallback_summary = (
                "模型本次输出达到最大输出 Token 上限被截断，系统安全回退至空仓观察状态（可在模型管理调大最大输出 Tokens）。"
                if is_len_trunc
                else "模型本次输出格式异常，系统安全回退至空仓观察状态，等待下次复核。"
            )
            return TradingPlaybook(
                agent_id=agent_id,
                session_id=session_id,
                version=new_version,
                capital_plan=cap_plan,
                strategic_view=strat_view,
                tactical_view=TacticalHorizonView(
                    regime="range",
                    summary=fallback_summary,
                    updated_at=now_utc,
                ),
                action_plans=preserved_open_plans,
                wakeup_triggers=preserved_all_active_triggers,
                revision_summary=f"规划解析回退（触发原因：{trigger_reason}），已保留在持仓计划并暂停新增挂单。",
                trigger_reason=trigger_reason,
                last_update_scope=effective_scope,
                author_source="ai_planner",
                planner_model_name=self.planner_model_name,
                manual_lock=False,
                manual_lock_breach_policy=str(
                    self._trader_cfg.get("manualLockBreachPolicy") or "alert_and_pause"
                ),
                active_directives_snapshot=directive_texts,
                news_references=news_references,
                web_news_fetched_at=web_news_fetched_at,
                web_news_sources=web_news_sources,
                vision_charts_used=False,
                chart_snapshots=[],
                as_of=now_utc,
                next_tactical_review_at=next_tactical,
                next_strategic_review_at=next_strategic,
                goal_cooldown_until=previous_playbook.goal_cooldown_until if previous_playbook else None,
                recent_stop_outs=list(previous_playbook.recent_stop_outs[-10:]) if previous_playbook else [],
                recent_trade_outcomes=list(previous_playbook.recent_trade_outcomes[-10:]) if previous_playbook else [],
                last_falsification_alert_at=(
                    previous_playbook.last_falsification_alert_at if previous_playbook else None
                ),
                last_volatility_shock_alert_at=(
                    previous_playbook.last_volatility_shock_alert_at if previous_playbook else None
                ),
                last_news_shock_alert_at=(
                    previous_playbook.last_news_shock_alert_at if previous_playbook else None
                ),
            )

        capital_plan = self._build_capital_plan(
            parsed.get("capital_plan") if isinstance(parsed.get("capital_plan"), dict) else {},
            capital_snapshot,
            authorized_symbols,
        )
        strategic_view = self._build_strategic_view(
            (
                parsed.get("strategic_view")
                if isinstance(parsed.get("strategic_view"), dict)
                else {}
            )
            if (sniper_mode or not is_tactical_only)
            else {},
            previous_playbook=previous_playbook,
            scope="strategic" if sniper_mode else effective_scope,
            now_utc=now_utc,
            next_strategic=next_strategic,
        )
        tactical_view = self._build_tactical_view(
            parsed.get("tactical_view") if isinstance(parsed.get("tactical_view"), dict) else {},
            now_utc=now_utc,
        )

        # 合并在持仓计划 + 新生成的 watching 行动计划
        action_plans: List[ActionPlanItem] = list(preserved_open_plans)
        open_symbol_dirs = {(p.symbol, p.direction) for p in preserved_open_plans}
        raw_plans = parsed.get("action_plans") if isinstance(parsed.get("action_plans"), list) else []
        per_symbol_count: Dict[str, int] = {}
        sniper_blocked_notes: List[str] = []

        for raw_item in raw_plans:
            if not isinstance(raw_item, dict):
                continue
            sym = str(raw_item.get("symbol") or "").strip().upper()
            if authorized_symbols and sym not in authorized_symbols:
                continue
            direction = str(raw_item.get("direction") or "").strip().lower()
            if direction not in self.policy.allowed_directions:
                continue
            if (sym, direction) in open_symbol_dirs:
                continue
            if per_symbol_count.get(sym, 0) >= 2:
                continue

            sanitized = self._sanitize_action_plan(
                raw_item=raw_item,
                capital_plan=capital_plan,
                now_utc=now_utc,
                default_expires_hours=max(24, tactical_hours * 3),
                default_tp1_ratio=default_tp1_ratio,
                default_be_on_tp1=default_be_on_tp1,
                symbol_overview=market_overview_data.get(sym) if isinstance(market_overview_data, dict) else None,
                sniper_mode=sniper_mode,
                base_risk_pct=base_risk_pct,
                consecutive_losses=consecutive_losses,
                macro_1d_bias_fallback=strategic_view.bias,
                blocked_notes_out=sniper_blocked_notes,
            )
            if sanitized is not None:
                action_plans.append(sanitized)
                per_symbol_count[sym] = per_symbol_count.get(sym, 0) + 1

        # 合并人工保留的条件唤醒哨兵 + AI 新设的唤醒哨兵（最多 6 条 AI 哨兵）+ 近 24h 已触发留痕哨兵（便于前端明确展示哪些哨兵曾唤醒过 AI）
        wakeup_triggers: List[WakeupTrigger] = list(preserved_human_triggers)
        raw_triggers = parsed.get("wakeup_triggers") if isinstance(parsed.get("wakeup_triggers"), list) else []
        ai_trigger_count = 0
        for raw_wt in raw_triggers:
            if not isinstance(raw_wt, dict) or ai_trigger_count >= 6:
                continue
            sanitized_wt = self._sanitize_wakeup_trigger(
                raw_wt=raw_wt,
                authorized_symbols=authorized_symbols,
                open_plans=preserved_open_plans,
                now_utc=now_utc,
                default_expires_hours=max(24, tactical_hours * 3),
            )
            if sanitized_wt is not None:
                wakeup_triggers.append(sanitized_wt)
                ai_trigger_count += 1
        existing_wt_ids = {wt.trigger_id for wt in wakeup_triggers}
        for fired_wt in preserved_recent_triggered:
            if fired_wt.trigger_id not in existing_wt_ids:
                wakeup_triggers.append(fired_wt)
                existing_wt_ids.add(fired_wt.trigger_id)

        revision_summary = str(parsed.get("revision_summary") or "").strip()
        if not revision_summary:
            revision_summary = f"第 v{new_version} 版作战计划（{trigger_reason}），包含 {len(action_plans)} 条行动计划。"
        if sniper_blocked_notes:
            revision_summary = f"{revision_summary}（三维风控过滤：{'; '.join(sniper_blocked_notes[:2])}）"

        prev_pre_slots = list(previous_playbook.macro_pre_reviewed_slots[-30:]) if previous_playbook else []
        prev_post_slots = list(previous_playbook.macro_post_replanned_slots[-30:]) if previous_playbook else []
        prev_stop_outs = list(previous_playbook.recent_stop_outs[-10:]) if previous_playbook else []
        prev_outcomes = list(previous_playbook.recent_trade_outcomes[-10:]) if previous_playbook else []
        prev_cooldown = previous_playbook.goal_cooldown_until if previous_playbook else None
        prev_falsif_at = previous_playbook.last_falsification_alert_at if previous_playbook else None
        prev_vol_shock_at = previous_playbook.last_volatility_shock_alert_at if previous_playbook else None
        prev_news_shock_at = previous_playbook.last_news_shock_alert_at if previous_playbook else None
        return TradingPlaybook(
            agent_id=agent_id,
            session_id=session_id,
            version=new_version,
            capital_plan=capital_plan,
            strategic_view=strategic_view,
            tactical_view=tactical_view,
            action_plans=action_plans,
            wakeup_triggers=wakeup_triggers,
            revision_summary=revision_summary,
            trigger_reason=trigger_reason,
            last_update_scope=effective_scope,
            author_source="ai_planner",
            planner_model_name=self.planner_model_name,
            manual_lock=False,
            manual_lock_breach_policy=str(
                self._trader_cfg.get("manualLockBreachPolicy") or "alert_and_pause"
            ),
            active_directives_snapshot=directive_texts,
            news_references=news_references,
            macro_calendar_events=macro_calendar_events,
            macro_pre_reviewed_slots=prev_pre_slots,
            macro_post_replanned_slots=prev_post_slots,
            web_news_fetched_at=web_news_fetched_at,
            web_news_sources=web_news_sources,
            vision_charts_used=False,
            chart_snapshots=[],
            as_of=now_utc,
            next_tactical_review_at=next_tactical,
            next_strategic_review_at=next_strategic,
            goal_cooldown_until=prev_cooldown,
            recent_stop_outs=prev_stop_outs,
            recent_trade_outcomes=prev_outcomes,
            last_falsification_alert_at=prev_falsif_at,
            last_volatility_shock_alert_at=prev_vol_shock_at,
            last_news_shock_alert_at=prev_news_shock_at,
        )

    def _build_capital_plan(
        self,
        raw: Dict[str, Any],
        snap: Dict[str, Any],
        authorized_symbols: Sequence[str],
    ) -> CapitalAllocationPlan:
        available = max(0.0, float(snap.get("available_balance_usdt") or 0.0))
        rec_reserve = float(snap.get("recommended_cash_reserve_pct") or 40.0)
        default_risk_ref = float(self.policy.max_risk_per_trade_pct) if self.policy.max_risk_per_trade_pct is not None else 2.0
        rec_risk = float(snap.get("recommended_max_single_trade_risk_pct") or default_risk_ref)
        rec_deploy = float(snap.get("recommended_deployable_margin_usdt") or 0.0)

        try:
            cash_reserve = float(raw.get("cash_reserve_pct", rec_reserve))
        except (TypeError, ValueError):
            cash_reserve = rec_reserve
        # 在回撤防御或达标守盈模式下，强制保留比例不低于系统推荐下限
        posture = str(snap.get("capital_posture") or "normal_accumulation")
        if posture in {"defensive_drawdown", "profit_protection", "goal_achieved"}:
            cash_reserve = max(cash_reserve, rec_reserve)
        cash_reserve = max(0.0, min(95.0, cash_reserve))

        max_deployable_by_reserve = available * (100.0 - cash_reserve) / 100.0
        try:
            req_deploy = float(raw.get("deployable_margin_usdt", rec_deploy))
        except (TypeError, ValueError):
            req_deploy = rec_deploy
        deployable = max(0.0, min(req_deploy, max_deployable_by_reserve, available))

        policy_max_risk = float(self.policy.max_risk_per_trade_pct) if self.policy.max_risk_per_trade_pct is not None else 50.0
        try:
            req_risk = float(raw.get("max_single_trade_risk_pct", rec_risk))
        except (TypeError, ValueError):
            req_risk = rec_risk
        # 若显式配置了单笔风险硬上限则严格服从；未配置时允许按可用保证金与杠杆弹性规划
        if self.policy.max_risk_per_trade_pct is not None:
            cap_risk = policy_max_risk if posture == "normal_accumulation" else min(policy_max_risk, rec_risk)
        else:
            cap_risk = 50.0 if posture == "normal_accumulation" else min(50.0, max(rec_risk, 5.0))
        max_single_risk = max(0.05, min(req_risk, cap_risk))

        budgets: List[SymbolCapitalBudget] = []
        raw_budgets = raw.get("symbol_budgets") if isinstance(raw.get("symbol_budgets"), list) else []
        seen_syms = set()
        for item in raw_budgets:
            if not isinstance(item, dict):
                continue
            sym = str(item.get("symbol") or "").strip().upper()
            if not sym or (authorized_symbols and sym not in authorized_symbols) or sym in seen_syms:
                continue
            try:
                m_usdt = max(0.0, min(float(item.get("max_margin_usdt", deployable)), deployable if deployable > 0 else available))
                r_pct = max(0.05, min(float(item.get("max_risk_pct", max_single_risk)), max_single_risk))
                budgets.append(
                    SymbolCapitalBudget(
                        symbol=sym,
                        max_margin_usdt=round(m_usdt, 2),
                        max_risk_pct=round(r_pct, 3),
                        priority_note=str(item.get("priority_note") or "")[:200],
                    )
                )
                seen_syms.add(sym)
            except Exception:
                continue

        goal_note = str(raw.get("goal_strategy_note") or "").strip()
        if not goal_note:
            goal_note = (
                f"当前资金姿态 {posture}，目标盈利完成度 {snap.get('goal_progress_pct', 0)}%，"
                f"保留 {cash_reserve:.0f}% 现金缓冲，单笔风险上限 {max_single_risk:.2f}%。"
            )

        rm = snap.get("goal_roadmap") if isinstance(snap.get("goal_roadmap"), dict) else {}
        roadmap_note = str(raw.get("goal_roadmap_note") or "").strip() or str(rm.get("stage_guidance") or "")

        return CapitalAllocationPlan(
            initial_capital_usdt=float(snap.get("initial_capital_usdt") or 1000.0),
            current_equity_usdt=float(snap.get("current_equity_usdt") or 1000.0),
            available_balance_usdt=round(available, 2),
            margin_used_usdt=float(snap.get("margin_used_usdt") or 0.0),
            drawdown_pct=float(snap.get("drawdown_pct") or 0.0),
            target_profit_usdt=float(snap.get("target_profit_usdt") or 0.0),
            target_profit_pct=float(snap.get("target_profit_pct") or 0.0),
            current_profit_usdt=float(snap.get("current_profit_usdt") or 0.0),
            goal_progress_pct=float(snap.get("goal_progress_pct") or 0.0),
            remaining_profit_usdt=float(snap.get("remaining_profit_usdt") or 0.0),
            capital_posture=posture,  # type: ignore[arg-type]
            cash_reserve_pct=round(cash_reserve, 2),
            deployable_margin_usdt=round(deployable, 2),
            max_single_trade_risk_pct=round(max_single_risk, 3),
            symbol_budgets=budgets,
            goal_strategy_note=goal_note,
            goal_stage=str(rm.get("stage") or "foundation"),
            goal_stage_label=str(rm.get("stage_label") or ""),
            next_milestone_pct=float(rm.get("next_milestone_pct") or 25.0),
            next_milestone_profit_usdt=float(rm.get("next_milestone_profit_usdt") or 0.0),
            remaining_to_next_milestone_usdt=float(rm.get("remaining_to_next_milestone_usdt") or 0.0),
            planned_waves_to_goal=int(rm.get("planned_waves_to_goal") or 0),
            target_profit_per_wave_usdt=float(rm.get("target_profit_per_wave_usdt") or 0.0),
            goal_roadmap_note=roadmap_note,
            firewall_locked_usdt=float(snap.get("firewall_locked_usdt") or 0.0),
            combat_capital_usdt=float(snap.get("combat_capital_usdt") or 0.0),
        )

    @staticmethod
    def _build_strategic_view(
        raw: Dict[str, Any],
        *,
        previous_playbook: Optional[TradingPlaybook],
        scope: Literal["strategic", "tactical"],
        now_utc: datetime,
        next_strategic: datetime,
    ) -> StrategicHorizonView:
        if scope == "tactical" and previous_playbook is not None and not raw.get("report_md") and not raw.get("macro_narrative"):
            prev = previous_playbook.strategic_view.model_copy(deep=True)
            prev.next_review_at = next_strategic
            return prev

        bias = str(raw.get("bias") or "neutral").strip().lower()
        if bias not in {"bullish", "bearish", "neutral"}:
            bias = "neutral"

        def _floats(val: Any) -> List[float]:
            if not isinstance(val, list):
                return []
            out: List[float] = []
            for x in val[:6]:
                try:
                    f = float(x)
                    if f > 0:
                        out.append(round(f, 6))
                except (TypeError, ValueError):
                    pass
            return out

        def _opt_pos_float(val: Any) -> Optional[float]:
            if val is None or val == "":
                return None
            try:
                f = float(val)
                return round(f, 6) if f > 0 else None
            except (TypeError, ValueError):
                return None

        raw_drivers = raw.get("fundamental_drivers")
        drivers: Dict[str, str] = {}
        if isinstance(raw_drivers, dict):
            for k in ("macro_liquidity", "onchain_supply_demand", "institutional_flows", "protocol_narrative"):
                txt = str(raw_drivers.get(k) or "").strip()
                if txt:
                    drivers[k] = txt[:400]

        phases: List[StrategicPhaseItem] = []
        raw_phases = raw.get("phases")
        if isinstance(raw_phases, list):
            for p_item in raw_phases[:5]:
                if not isinstance(p_item, dict):
                    continue
                p_name = str(p_item.get("phase_name") or "").strip()
                if not p_name:
                    continue
                cats = p_item.get("catalysts")
                cat_list = [str(c).strip() for c in cats[:6] if str(c).strip()] if isinstance(cats, list) else []
                phases.append(
                    StrategicPhaseItem(
                        phase_name=p_name[:100],
                        time_window=str(p_item.get("time_window") or "").strip()[:80],
                        catalysts=cat_list,
                        price_zone=str(p_item.get("price_zone") or "").strip()[:160],
                        crowd_psychology=str(p_item.get("crowd_psychology") or "").strip()[:240],
                        tactical_posture=str(p_item.get("tactical_posture") or "").strip()[:240],
                    )
                )

        scenarios: List[StrategicScenarioBranch] = []
        raw_scenarios = raw.get("scenarios")
        if isinstance(raw_scenarios, list):
            for s_item in raw_scenarios[:4]:
                if not isinstance(s_item, dict):
                    continue
                s_name = str(s_item.get("name") or "").strip()
                if not s_name:
                    continue
                s_role = str(s_item.get("role") or "primary").strip().lower()
                if s_role not in {"primary", "secondary", "falsification"}:
                    s_role = "secondary"
                try:
                    prob = max(0.0, min(100.0, float(s_item.get("probability_pct") or 0.0)))
                except (TypeError, ValueError):
                    prob = 30.0
                scenarios.append(
                    StrategicScenarioBranch(
                        name=s_name[:100],
                        role=s_role,  # type: ignore[arg-type]
                        probability_pct=round(prob, 1),
                        path_summary=str(s_item.get("path_summary") or "").strip()[:300],
                        key_zone=str(s_item.get("key_zone") or "").strip()[:120],
                        action_response=str(s_item.get("action_response") or "").strip()[:260],
                    )
                )
            total_prob = sum(sc.probability_pct for sc in scenarios)
            if total_prob > 0 and abs(total_prob - 100.0) > 1.5:
                for sc in scenarios:
                    sc.probability_pct = round(sc.probability_pct / total_prob * 100.0, 1)

        raw_rev = raw.get("reversal_triggers")
        rev_triggers = [str(x).strip()[:160] for x in raw_rev[:6] if str(x).strip()] if isinstance(raw_rev, list) else []
        try:
            min_conf = max(1, min(5, int(raw.get("reversal_min_confluence") or 2)))
        except (TypeError, ValueError):
            min_conf = 2

        ex_low = _opt_pos_float(raw.get("exhaustion_zone_low"))
        ex_high = _opt_pos_float(raw.get("exhaustion_zone_high"))
        if ex_low is not None and ex_high is not None and ex_low > ex_high:
            ex_low, ex_high = ex_high, ex_low

        report_md = str(raw.get("report_md") or "").strip()
        macro_narr = str(raw.get("macro_narrative") or "").strip()
        if not macro_narr and report_md:
            plain = re.sub(r"[#*_`|>\-]+", " ", report_md)
            plain = re.sub(r"\s+", " ", plain).strip()
            macro_narr = plain[:320]

        return StrategicHorizonView(
            horizon=str(raw.get("horizon") or "1w-1M"),
            bias=bias,  # type: ignore[arg-type]
            report_md=report_md,
            structure_archetype=str(raw.get("structure_archetype") or "").strip()[:140],
            macro_narrative=macro_narr,
            fundamental_drivers=drivers,
            phases=phases,
            scenarios=scenarios,
            falsification_price=_opt_pos_float(raw.get("falsification_price")),
            falsification_condition=str(raw.get("falsification_condition") or "").strip()[:260],
            exhaustion_zone_low=ex_low,
            exhaustion_zone_high=ex_high,
            reversal_triggers=rev_triggers,
            reversal_min_confluence=min_conf,
            key_supports=_floats(raw.get("key_supports")),
            key_resistances=_floats(raw.get("key_resistances")),
            target_range=str(raw.get("target_range") or "").strip(),
            positioning_bias=str(raw.get("positioning_bias") or "").strip(),
            updated_at=now_utc,
            next_review_at=next_strategic,
        )

    @staticmethod
    def _build_tactical_view(
        raw: Dict[str, Any],
        *,
        now_utc: Optional[datetime] = None,
    ) -> TacticalHorizonView:
        regime = str(raw.get("regime") or "range").strip().lower()
        if regime not in {"trend", "range", "transition"}:
            regime = "range"

        def _strs(val: Any) -> List[str]:
            if not isinstance(val, list):
                return []
            return [str(x).strip() for x in val[:8] if str(x).strip()]

        report_md = str(raw.get("report_md") or "").strip()
        summary_txt = str(raw.get("summary") or "").strip()
        if not summary_txt and report_md:
            plain = re.sub(r"[#*_`|>\-]+", " ", report_md)
            plain = re.sub(r"\s+", " ", plain).strip()
            summary_txt = plain[:240]

        return TacticalHorizonView(
            horizon=str(raw.get("horizon") or "1d-3d"),
            regime=regime,  # type: ignore[arg-type]
            report_md=report_md,
            summary=summary_txt,
            liquidity_zones=_strs(raw.get("liquidity_zones")),
            key_catalysts=_strs(raw.get("key_catalysts")),
            invalidation_narrative=str(raw.get("invalidation_narrative") or "").strip(),
            updated_at=now_utc or datetime.now(timezone.utc),
        )

    def _sanitize_action_plan(
        self,
        *,
        raw_item: Dict[str, Any],
        capital_plan: CapitalAllocationPlan,
        now_utc: datetime,
        default_expires_hours: int,
        default_tp1_ratio: float,
        default_be_on_tp1: bool,
        symbol_overview: Optional[Dict[str, Any]] = None,
        sniper_mode: bool = False,
        base_risk_pct: Optional[float] = None,
        consecutive_losses: int = 0,
        macro_1d_bias_fallback: Optional[str] = None,
        blocked_notes_out: Optional[List[str]] = None,
    ) -> Optional[ActionPlanItem]:
        try:
            direction = str(raw_item.get("direction") or "").strip().lower()
            entry_low = float(raw_item.get("entry_zone_low") or 0)
            entry_high = float(raw_item.get("entry_zone_high") or entry_low)
            stop_loss = float(raw_item.get("stop_loss_price") or 0)
            if entry_low <= 0 or entry_high <= 0 or stop_loss <= 0:
                return None

            raw_sl = stop_loss
            raw_invalidation = float(raw_item.get("invalidation_price") or 0)
            raw_style_cfg = self.strategy_config.get("tradingStyle")
            active_trading_style = str(raw_style_cfg).strip().lower() if raw_style_cfg else None
            pure_ai_style_mode = bool(sniper_mode and active_trading_style in STYLE_EFFECTIVE_LEVERAGE_BANDS)
            # 纯 AI 狙击模式下完全尊重主脑给出的原始结构止损，不自动外推（仅由下方物理强平线与单笔亏损硬上限兜底）
            if not pure_ai_style_mode and bool(self._trader_cfg.get("enableAntiStopHuntBuffer", True)):
                stop_loss = apply_anti_stop_hunt_buffer(
                    stop_loss,
                    direction,
                    min(entry_low, entry_high),
                    max(entry_low, entry_high),
                )
                stop_loss = _apply_atr_and_swing_stop_buffer(
                    stop_loss,
                    direction,
                    min(entry_low, entry_high),
                    max(entry_low, entry_high),
                    symbol_overview,
                )

            invalidation = raw_invalidation if raw_invalidation > 0 else stop_loss
            # 若止损被防扫损缓冲外推，且原失效价本与原止损对齐或卡在新止损内侧，则同步外推失效价
            if abs(stop_loss - raw_sl) > 1e-6 and raw_invalidation > 0:
                inv_aligned = abs(raw_invalidation - raw_sl) <= max(1e-6, raw_sl * 1e-4)
                inv_tighter = (direction == "long" and stop_loss < raw_invalidation) or (
                    direction == "short" and stop_loss > raw_invalidation
                )
                if inv_aligned or inv_tighter:
                    invalidation = stop_loss

            tp1 = raw_item.get("tp1_price")
            tp1_val = float(tp1) if tp1 is not None and float(tp1) > 0 else None
            tp2 = raw_item.get("tp2_price")
            tp2_val = float(tp2) if tp2 is not None and float(tp2) > 0 else None
            tp3 = raw_item.get("tp3_price")
            tp3_val = float(tp3) if tp3 is not None and float(tp3) > 0 else None
            tp2_ratio = float(raw_item.get("tp2_close_ratio") or 0.5)
            tp2_ratio = max(0.1, min(1.0, tp2_ratio))

            # 校验并清洗浮盈滚仓阶梯（仅保留合法、位于顺势浮盈一侧、倒金字塔递减的子阶梯，最多 3 阶）
            lo_e = min(entry_low, entry_high)
            hi_e = max(entry_low, entry_high)
            clean_scale_ins: List[ScaleInStep] = []
            raw_scale_ins = raw_item.get("scale_in_steps")
            if isinstance(raw_scale_ins, list):
                for raw_st in raw_scale_ins[:3]:
                    if not isinstance(raw_st, dict):
                        continue
                    try:
                        trig_px = float(raw_st.get("trigger_price") or 0.0)
                        if trig_px <= 0:
                            continue
                        if direction == "long" and trig_px <= hi_e:
                            continue
                        if direction == "short" and trig_px >= lo_e:
                            continue
                        ratio_val = float(raw_st.get("size_ratio_to_initial") or 0.75)
                        ratio_val = max(0.05, min(1.0, ratio_val))
                        tr_sl_raw = raw_st.get("trailing_stop_loss_price")
                        tr_sl = float(tr_sl_raw) if tr_sl_raw is not None and str(tr_sl_raw).strip() != "" and float(tr_sl_raw) > 0 else None
                        min_fp = float(raw_st.get("min_floating_profit_pct", 1.0) or 0.0)
                        min_fp = max(0.0, min(50.0, min_fp))
                        clean_scale_ins.append(
                            ScaleInStep(
                                trigger_price=trig_px,
                                size_ratio_to_initial=round(ratio_val, 3),
                                trailing_stop_loss_price=tr_sl,
                                require_floating_profit=True,
                                min_floating_profit_pct=round(min_fp, 2),
                                require_confirmation=bool(raw_st.get("require_confirmation", False)),
                                note=str(raw_st.get("note") or "").strip()[:160],
                            )
                        )
                    except Exception:
                        continue

            min_lev = float(self.policy.min_leverage)
            max_lev = float(self.policy.max_leverage)
            req_lev = float(raw_item.get("requested_leverage") or min_lev)
            req_lev = max(min_lev, min(max_lev, req_lev))

            max_risk = (
                min(capital_plan.max_single_trade_risk_pct, float(self.policy.max_risk_per_trade_pct))
                if self.policy.max_risk_per_trade_pct is not None
                else capital_plan.max_single_trade_risk_pct
            )
            req_risk = float(raw_item.get("risk_pct_equity") or max_risk)
            req_risk = max(0.05, min(max_risk, req_risk))

            tp1_ratio = float(raw_item.get("tp1_close_ratio") or default_tp1_ratio)
            tp1_ratio = max(0.1, min(1.0, tp1_ratio))

            expires_hours = int(raw_item.get("expires_hours") or default_expires_hours)
            expires_hours = max(4, min(24 * 14, expires_hours))
            expires_at = now_utc + timedelta(hours=expires_hours)

            trigger_type = str(raw_item.get("trigger_type") or "pullback_zone").strip().lower()
            if trigger_type not in {"pullback_zone", "zone_rejection", "breakout_above", "breakdown_below"}:
                trigger_type = "pullback_zone"

            order_type = str(raw_item.get("order_type") or "market").strip().lower()
            if order_type not in {"market", "limit"}:
                order_type = "market"

            scen_name = str(raw_item.get("scenario_name") or "").strip()
            thesis_txt = str(raw_item.get("thesis") or "").strip()
            rationale_txt = str(raw_item.get("rationale") or thesis_txt).strip()
            req_confirm = bool(raw_item.get("require_confirmation", False)) or text_implies_right_side_confirmation(
                scen_name, thesis_txt, rationale_txt
            )
            if req_confirm and order_type == "limit":
                order_type = "market"

            raw_cancel_px = raw_item.get("cancel_if_price")
            cancel_if_val: Optional[float] = None
            if raw_cancel_px is not None and str(raw_cancel_px).strip() != "":
                try:
                    c_f = float(raw_cancel_px)
                    if c_f > 0:
                        cancel_if_val = round(c_f, 6)
                except (TypeError, ValueError):
                    cancel_if_val = None

            # 瀑布/急拉防刷版护栏：极简狙击模式下，确保 cancel_if_price 距现价至少留出 1.5×1H ATR 呼吸带，避免单根 K 线波动触发“刚挂就撤→重挂同单”
            if sniper_mode and cancel_if_val is not None and isinstance(symbol_overview, dict):
                tfs_c = symbol_overview.get("timeframes") if isinstance(symbol_overview.get("timeframes"), dict) else {}
                tf1h_c = tfs_c.get("1h") if isinstance(tfs_c.get("1h"), dict) else {}
                try:
                    cur_px_c = float(symbol_overview.get("current_price") or tf1h_c.get("close") or 0.0)
                    atr_1h_c = float(tf1h_c.get("atr14") or 0.0)
                except (TypeError, ValueError):
                    cur_px_c, atr_1h_c = 0.0, 0.0
                mid_e_c = (lo_e + hi_e) / 2.0
                if cur_px_c > 0 and atr_1h_c > 0:
                    min_cancel_gap = 1.5 * atr_1h_c
                    if cancel_if_val < mid_e_c and cancel_if_val <= cur_px_c and (cur_px_c - cancel_if_val) < min_cancel_gap:
                        cancel_if_val = round(max(1e-6, cur_px_c - min_cancel_gap), 6)
                    elif cancel_if_val > mid_e_c and cancel_if_val >= cur_px_c and (cancel_if_val - cur_px_c) < min_cancel_gap:
                        cancel_if_val = round(cur_px_c + min_cancel_gap, 6)

            raw_align = str(raw_item.get("trend_alignment") or "").strip().lower()
            trend_alignment_val: Literal["with_macro", "range_boundary", "counter_macro"] = (
                raw_align  # type: ignore[assignment]
                if raw_align in {"with_macro", "range_boundary", "counter_macro"}
                else "with_macro"
            )
            raw_macro_1d = str(raw_item.get("macro_1d_trend") or "").strip().lower()
            macro_1d_val: Literal["bullish", "bearish", "range"] = (
                raw_macro_1d  # type: ignore[assignment]
                if raw_macro_1d in {"bullish", "bearish", "range"}
                else infer_1d_macro_trend(symbol_overview, fallback_bias=macro_1d_bias_fallback)
            )
            sniper_grade_val = ""
            applied_mult_val: Optional[float] = None
            target_eff_lev_val: Optional[float] = None

            if sniper_mode:
                mid_entry = (lo_e + hi_e) / 2.0
                sl_dist_s = abs(mid_entry - stop_loss)
                # 仅旧版兼容模式启用 TP1 强制拉回 1.15R；纯 AI 模式下原样保留主脑锚定的结构 TP1
                move_be_flag = bool(raw_item.get("move_sl_to_breakeven_on_tp1", default_be_on_tp1))
                try:
                    max_tp1_r = max(1.0, min(3.0, float(self._trader_cfg.get("sniperMaxTp1R") or 1.50)))
                except (TypeError, ValueError):
                    max_tp1_r = 1.50
                try:
                    cap_tp1_r = max(0.8, min(max_tp1_r, float(self._trader_cfg.get("sniperTp1CapR") or 1.15)))
                except (TypeError, ValueError):
                    cap_tp1_r = 1.15
                if not pure_ai_style_mode and tp1_val is not None and move_be_flag and sl_dist_s > 0:
                    tp1_on_profit_side = (
                        (direction == "long" and tp1_val > mid_entry)
                        or (direction == "short" and tp1_val < mid_entry)
                    )
                    if tp1_on_profit_side:
                        tp1_rr = abs(tp1_val - mid_entry) / sl_dist_s
                        if tp1_rr > max_tp1_r:
                            capped_tp1 = (
                                round(mid_entry + sl_dist_s * cap_tp1_r, 6)
                                if direction == "long"
                                else round(max(1e-6, mid_entry - sl_dist_s * cap_tp1_r), 6)
                            )
                            # 若存在 TP2，确保拉回后的 TP1 仍严格位于 TP2 内侧
                            tp2_allows = (
                                tp2_val is None
                                or (direction == "long" and capped_tp1 < tp2_val)
                                or (direction == "short" and capped_tp1 > tp2_val)
                            )
                            if tp2_allows:
                                logger.info(
                                    "PlaybookCIOAgent V8.1 TP1 保本解锁校准 %s %s: 原 TP1=%.4f (%.2fR > %.2fR) -> 校准至 %.4f (%.2fR)",
                                    raw_item.get("symbol"),
                                    direction,
                                    tp1_val,
                                    tp1_rr,
                                    max_tp1_r,
                                    capped_tp1,
                                    cap_tp1_r,
                                )
                                tp1_val = capped_tp1

                tp_ref_s = tp2_val or tp1_val
                rr_tp2 = (
                    round(abs(tp_ref_s - mid_entry) / sl_dist_s, 2)
                    if (tp_ref_s is not None and sl_dist_s > 0)
                    else None
                )
                eff_base_r = float(base_risk_pct or req_risk or 2.0)
                directive = evaluate_sniper_3d_sizing(
                    direction=direction,
                    base_risk_pct=eff_base_r,
                    max_leverage=max_lev,
                    capital_posture=str(capital_plan.capital_posture or "normal_accumulation"),
                    declared_alignment=raw_align or None,
                    declared_macro_1d_trend=raw_macro_1d or macro_1d_bias_fallback,
                    symbol_overview=symbol_overview,
                    consecutive_losses=consecutive_losses,
                    rr_to_tp2=rr_tp2,
                    trading_style=active_trading_style,
                    order_type=order_type,
                    trigger_type=trigger_type,
                )
                if directive.blocked_reason:
                    logger.info(
                        "PlaybookCIOAgent 极简狙击三维风控拦截计划 %s %s: %s",
                        raw_item.get("symbol"),
                        direction,
                        directive.blocked_reason,
                    )
                    if blocked_notes_out is not None:
                        blocked_notes_out.append(f"{str(raw_item.get('symbol') or '').upper()} {directive.blocked_reason}")
                    return None
                trend_alignment_val = directive.trend_alignment
                macro_1d_val = directive.macro_1d_trend
                sniper_grade_val = directive.grade_label
                applied_mult_val = round(directive.trend_multiplier * directive.capital_multiplier, 3)
                hard_risk_cap = (
                    float(self.policy.max_risk_per_trade_pct)
                    if self.policy.max_risk_per_trade_pct is not None
                    else 100.0
                )
                if directive.target_effective_leverage is not None and directive.safe_exchange_leverage is not None:
                    target_eff_lev_val = float(directive.target_effective_leverage)
                    req_lev = max(min_lev, min(max_lev, float(directive.safe_exchange_leverage)))
                    # 高倍杠杆防爆仓止损护栏（>= 10x）：确保硬止损严格位于预估逐仓强平距离内侧（80% 安全带），先止损绝不先爆仓
                    if req_lev >= 10.0 and mid_entry > 0:
                        est_liq_dist_pct = max(0.008, (1.0 / req_lev) - 0.005)
                        sl_dist_pct_cur = abs(mid_entry - stop_loss) / mid_entry
                        if sl_dist_pct_cur >= est_liq_dist_pct * 0.85:
                            safe_sl_dist_pct = est_liq_dist_pct * 0.80
                            old_sl_for_inv = stop_loss
                            if direction == "long":
                                clamped_sl = round(mid_entry * (1.0 - safe_sl_dist_pct), 6)
                                if clamped_sl >= lo_e:
                                    clamped_sl = round(lo_e * (1.0 - min(0.005, safe_sl_dist_pct * 0.5)), 6)
                            else:
                                clamped_sl = round(mid_entry * (1.0 + safe_sl_dist_pct), 6)
                                if clamped_sl <= hi_e:
                                    clamped_sl = round(hi_e * (1.0 + min(0.005, safe_sl_dist_pct * 0.5)), 6)
                            logger.info(
                                "PlaybookCIOAgent 高倍防爆仓止损校准 %s %s (lev=%gx): 原止损=%.4f (%.2f%%) 超出安全强平带(%.2f%%) -> 收紧至 %.4f (%.2f%%)",
                                raw_item.get("symbol"),
                                direction,
                                req_lev,
                                old_sl_for_inv,
                                sl_dist_pct_cur * 100.0,
                                est_liq_dist_pct * 85.0,
                                clamped_sl,
                                abs(mid_entry - clamped_sl) / mid_entry * 100.0,
                            )
                            stop_loss = clamped_sl
                            sl_dist_s = abs(mid_entry - stop_loss)
                            # 若原失效价与原止损对齐或在被收紧止损之外，同步拉回至新止损位
                            if (
                                abs(invalidation - old_sl_for_inv) <= max(1e-6, old_sl_for_inv * 1e-4)
                                or (direction == "long" and invalidation < stop_loss)
                                or (direction == "short" and invalidation > stop_loss)
                            ):
                                invalidation = stop_loss
                    # 风格单笔最大亏损软封顶（按 m_trend × m_capital 同步缩放）：优先在区间下沿内柔降杠杆，若仍超限再收紧止损
                    max_loss_pct = resolve_effective_style_loss_cap_pct(active_trading_style, applied_mult_val)
                    if max_loss_pct is not None and mid_entry > 0 and sl_dist_s > 0:
                        sl_dist_pct_cur = sl_dist_s / mid_entry
                        implied_loss_pct = target_eff_lev_val * sl_dist_pct_cur * 100.0
                        if implied_loss_pct > max_loss_pct:
                            if active_trading_style == "conservative":
                                band_floor = 0.25
                            elif active_trading_style == "balanced":
                                band_floor = (
                                    0.25
                                    if (applied_mult_val is not None and applied_mult_val < 0.75)
                                    else 0.5
                                )
                            else:
                                band_floor = min(5.0, max_lev)
                            flex_eff = round(max(band_floor, max_loss_pct / (sl_dist_pct_cur * 100.0)), 2)
                            old_eff_lev = target_eff_lev_val
                            target_eff_lev_val = min(target_eff_lev_val, flex_eff)
                            if active_trading_style == "conservative":
                                req_lev = 1.0
                            else:
                                req_lev = max(min_lev, min(max_lev, float(math.ceil(target_eff_lev_val / 0.85))))
                            if target_eff_lev_val * sl_dist_pct_cur * 100.0 > max_loss_pct + 0.05:
                                max_sl_dist_pct = max_loss_pct / (target_eff_lev_val * 100.0)
                                old_sl_for_cap = stop_loss
                                if direction == "long":
                                    clamped_sl = round(mid_entry * (1.0 - max_sl_dist_pct), 6)
                                    if clamped_sl >= lo_e:
                                        clamped_sl = round(lo_e * (1.0 - min(0.005, max_sl_dist_pct * 0.5)), 6)
                                else:
                                    clamped_sl = round(mid_entry * (1.0 + max_sl_dist_pct), 6)
                                    if clamped_sl <= hi_e:
                                        clamped_sl = round(hi_e * (1.0 + min(0.005, max_sl_dist_pct * 0.5)), 6)
                                stop_loss = clamped_sl
                                sl_dist_s = abs(mid_entry - stop_loss)
                                if (
                                    abs(invalidation - old_sl_for_cap) <= max(1e-6, old_sl_for_cap * 1e-4)
                                    or (direction == "long" and invalidation < stop_loss)
                                    or (direction == "short" and invalidation > stop_loss)
                                ):
                                    invalidation = stop_loss
                            logger.info(
                                "PlaybookCIOAgent 单笔亏损封顶校准 %s %s (%s <= %g%%): 原预估亏损=%.2f%% -> 实际杠杆 %gx->%gx, 止损=%.4f",
                                raw_item.get("symbol"),
                                direction,
                                active_trading_style,
                                max_loss_pct,
                                implied_loss_pct,
                                old_eff_lev,
                                target_eff_lev_val,
                                stop_loss,
                            )
                    implied_risk_pct = (
                        target_eff_lev_val * (sl_dist_s / mid_entry) * 100.0
                        if mid_entry > 0 and sl_dist_s > 0
                        else directive.effective_risk_pct
                    )
                    req_risk = max(0.05, min(hard_risk_cap, round(implied_risk_pct, 3)))
                else:
                    req_risk = max(0.05, min(hard_risk_cap, directive.effective_risk_pct))
                    req_lev = max(min_lev, min(req_lev, directive.effective_leverage_cap))
                if not pure_ai_style_mode:
                    tp1_ratio = max(tp1_ratio, directive.min_tp1_close_ratio)
                if not directive.allow_scale_in:
                    clean_scale_ins = []
                # 极简狙击模式：0 套娃无盘中二次终审，pullback_zone 默认直挂 Maker 限价单
                req_confirm = False
                if trigger_type == "pullback_zone":
                    order_type = "limit"

            item = ActionPlanItem(
                symbol=str(raw_item.get("symbol") or "").strip().upper(),
                scenario_group=str(raw_item.get("scenario_group") or "").strip(),
                scenario_name=scen_name,
                direction=direction,  # type: ignore[arg-type]
                trigger_type=trigger_type,  # type: ignore[arg-type]
                entry_zone_low=entry_low,
                entry_zone_high=entry_high,
                order_type=order_type,  # type: ignore[arg-type]
                require_confirmation=req_confirm,
                risk_pct_equity=round(req_risk, 3),
                requested_leverage=round(req_lev, 2),
                target_effective_leverage=round(target_eff_lev_val, 2) if target_eff_lev_val is not None else None,
                stop_loss_price=stop_loss,
                tp1_price=tp1_val,
                tp1_close_ratio=round(tp1_ratio, 2),
                move_sl_to_breakeven_on_tp1=bool(raw_item.get("move_sl_to_breakeven_on_tp1", default_be_on_tp1)),
                tp2_price=tp2_val,
                tp2_close_ratio=round(tp2_ratio, 2),
                tp3_price=tp3_val,
                scale_in_steps=clean_scale_ins,
                invalidation_price=invalidation,
                cancel_if_price=cancel_if_val,
                trend_alignment=trend_alignment_val,
                macro_1d_trend=macro_1d_val,
                sniper_grade=sniper_grade_val,
                applied_risk_multiplier=applied_mult_val,
                created_at=now_utc,
                expires_at=expires_at,
                thesis=thesis_txt,
                invalidation_reason=str(raw_item.get("invalidation_reason") or "").strip(),
                rationale=rationale_txt,
                goal_role=str(raw_item.get("goal_role") or "").strip()[:60],
                no_chase_vacuum_zone=str(raw_item.get("no_chase_vacuum_zone") or "").strip()[:180],
                retreat_structure_zone=str(raw_item.get("retreat_structure_zone") or "").strip()[:180],
                status="watching",
            )
            econ = estimate_action_plan_economics(item, capital_plan, self.policy)
            item.estimated_margin_usdt = econ["estimated_margin_usdt"]
            item.estimated_notional_usdt = econ["estimated_notional_usdt"]
            item.estimated_risk_usdt = econ["estimated_risk_usdt"]
            item.estimated_profit_usdt = econ["estimated_profit_usdt"]
            item.goal_contribution_pct = econ["goal_contribution_pct"]
            return item
        except Exception as exc:
            logger.debug("过滤非法行动计划条目: %s (%s)", raw_item, exc)
            return None

    def _sanitize_wakeup_trigger(
        self,
        *,
        raw_wt: Dict[str, Any],
        authorized_symbols: Sequence[str],
        open_plans: Sequence[ActionPlanItem],
        now_utc: datetime,
        default_expires_hours: int,
    ) -> Optional[WakeupTrigger]:
        try:
            kind = str(raw_wt.get("kind") or "").strip().lower()
            # 极简哨兵：仅保留 price_cross 与 scheduled_time；若模型偶发输出旧类型则自动降级为 price_cross
            if kind in {"breakout_retest", "candle_close"}:
                kind = "price_cross"
            if kind not in {"price_cross", "scheduled_time"}:
                return None

            purpose = str(raw_wt.get("purpose") or "replan").strip().lower()
            if purpose not in {"replan", "entry_check", "position_guard"}:
                purpose = "replan"

            sym = str(raw_wt.get("symbol") or "").strip().upper() or None
            if kind != "scheduled_time":
                if not sym:
                    sym = authorized_symbols[0] if len(authorized_symbols) == 1 else None
                if not sym or (authorized_symbols and sym not in authorized_symbols):
                    return None
            elif sym and authorized_symbols and sym not in authorized_symbols:
                sym = None

            def _pos_float(v: Any) -> Optional[float]:
                if v is None or v == "":
                    return None
                try:
                    f = float(v)
                    return f if f > 0 else None
                except (TypeError, ValueError):
                    return None

            wake_at_dt: Optional[datetime] = None
            if kind == "scheduled_time":
                raw_wake = raw_wt.get("wake_at")
                if isinstance(raw_wake, str) and raw_wake.strip():
                    txt = raw_wake.strip().replace("Z", "+00:00")
                    try:
                        wake_at_dt = _aware(datetime.fromisoformat(txt))
                    except ValueError:
                        wake_at_dt = None
                if wake_at_dt is None and raw_wt.get("wake_after_minutes") is not None:
                    try:
                        mins = max(2, min(72 * 60, int(float(raw_wt["wake_after_minutes"]))))
                        wake_at_dt = now_utc + timedelta(minutes=mins)
                    except (TypeError, ValueError):
                        wake_at_dt = None
                if wake_at_dt is None or wake_at_dt <= now_utc:
                    return None

            try:
                exp_hours = int(raw_wt.get("expires_hours") or default_expires_hours)
            except (TypeError, ValueError):
                exp_hours = default_expires_hours
            exp_hours = max(2, min(24 * 14, exp_hours))
            expires_at = now_utc + timedelta(hours=exp_hours)
            if wake_at_dt is not None and expires_at <= wake_at_dt:
                expires_at = wake_at_dt + timedelta(hours=2)

            try:
                consec = max(1, min(5, int(raw_wt.get("consecutive_bars") or 1)))
            except (TypeError, ValueError):
                consec = 1

            try:
                cooldown_min = max(5, min(1440, int(raw_wt.get("cooldown_minutes") or 30)))
            except (TypeError, ValueError):
                cooldown_min = 30

            direction = str(raw_wt.get("direction") or "").strip().lower() or None
            if direction not in {"above", "below"}:
                direction = None
            break_dir = str(raw_wt.get("break_direction") or "").strip().lower() or None
            if break_dir not in {"above", "below"}:
                break_dir = direction

            linked_plan_id = str(raw_wt.get("linked_plan_id") or "").strip() or None
            if purpose == "position_guard" and not linked_plan_id and sym:
                matched_open = next((p for p in open_plans if p.symbol == sym), None)
                if matched_open is not None:
                    linked_plan_id = matched_open.plan_id

            return WakeupTrigger(
                symbol=sym,
                kind=kind,  # type: ignore[arg-type]
                purpose=purpose,  # type: ignore[arg-type]
                label=str(raw_wt.get("label") or "").strip()[:120],
                note=str(raw_wt.get("note") or "").strip()[:300],
                direction=direction or break_dir,  # type: ignore[arg-type]
                target_price=_pos_float(raw_wt.get("target_price")) or _pos_float(raw_wt.get("break_level")),
                wake_at=wake_at_dt,
                linked_plan_id=linked_plan_id,
                source="ai",
                status="watching",
                one_shot=bool(raw_wt.get("one_shot", True)),
                cooldown_minutes=cooldown_min,
                created_at=now_utc,
                expires_at=expires_at,
            )
        except Exception as exc:
            logger.debug("过滤非法唤醒哨兵条目: %s (%s)", raw_wt, exc)
            return None

    async def confirm_entry_trigger(
        self,
        *,
        plan: ActionPlanItem,
        playbook: TradingPlaybook,
        snapshot: Any,
        account: Any,
        capital_snapshot: Dict[str, Any],
        directives: Sequence[CommitteeDirective],
        lessons: Optional[Sequence[TraderLesson]] = None,
        trigger_context: str = "",
        recent_news: Optional[List[str]] = None,
        as_of: Optional[datetime] = None,
    ) -> EntryConfirmationResult:
        """价格触达预设入场点后，执行 1 次轻量终审确认（execute | adjust | wait | cancel）。"""
        now_utc = _aware(as_of)
        prices = getattr(snapshot, "prices", None) or {}
        cur_price = float(prices.get(plan.symbol) or 0.0)

        system_prompt = (
            "你是 CIO 交易执行的入场终审官（盘中辅助执行小脑 Executor）。主脑（顶级模型或投委会人工）已经制定好 4H+ 级别主作战计划，当前价格已触达预设入场区间。\n"
            "你的唯一职责是做【客观、极速的 4 项盘中 Checklist 核验】，严禁推翻主脑的大周期方向判断：\n"
            "1) 盘口/K 线是否正以极端反向巨量实体强行贯穿入场区、毫无减速迹象；\n"
            "2) 突发新闻或高危宏观数据是否彻底破坏原计划前提；\n"
            "3) 当前止损空间相对最新 `1h.atr14` 是否足以抗正常噪音（如波动放大可用 `adjust` 向安全外侧适度放宽止损，系统会自动以损定仓缩减张数）；\n"
            "4) 账户安全缓冲与投委会人工指令是否满足。\n"
            "决策选项（平衡胜率与成交率，避免因过度追求教科书形态而反复踏空好点位）：\n"
            "- 【铁律：严禁向内砍窄结构止损】原计划 `stop_loss_price` 是基于 4H 摆动池与 1H ATR 计算的防扫损物理边界。`adjust` 只允许维持原止损或向安全外侧放宽止损，**严禁为了凑盈亏比把止损向入场价方向收紧**！若现价已偏离入场区优价位置导致按原防扫损止损计算的赔率不足，必须选择 `wait` 等待更优回抽或 `cancel`，绝不削足适履砍止损强行入场；\n"
            "- execute：价格落入计划区且核心逻辑与结构未破，立即入场执行（无需机械强求每一根 15m 都必须走出完美长影线）；\n"
            "- adjust：方向与逻辑成立，但需结合最新 `1h.atr14` 或盘面结构维持/适度放宽止损、微调止盈/风险/杠杆后立即执行；\n"
            "- wait：仅当价格正以极端反向巨量实体强行贯穿入场区、毫无减速迹象，或处于重大宏观数据落地前后的剧烈脉冲期时才暂缓观察；指定 `wait_for_timeframe_close`（\"15m\"|\"1h\"|\"4h\"）或 `wait_minutes`（5-720），系统将在零 Token 暂缓期结束后再次唤醒你终审；\n"
            "- cancel：前提已被彻底破坏、大周期放量逆势击穿关键结构位或违背指令，直接作废本计划。\n"
            "请仅输出 JSON：\n"
            '{"decision": "execute|adjust|wait|cancel", "reason": "简明中文理由", '
            '"adjusted_stop_loss_price": null, "adjusted_tp1_price": null, "adjusted_tp2_price": null, '
            '"adjusted_risk_pct": null, "adjusted_leverage": null, '
            '"wait_for_timeframe_close": null, "wait_minutes": null}'
        )

        entry_lessons = [
            {"title": ls.title, "category": ls.category, "pinned": ls.pinned, "rule_text": ls.rule_text}
            for ls in (lessons or [])
            if ls.enabled and ls.category in {"entry", "risk", "psychology", "sizing"}
        ][:10]

        payload = {
            "as_of": now_utc.isoformat(),
            "current_price": cur_price,
            "trigger_context": trigger_context or "价格进入预设入场区间",
            "entry_wait_count": int(plan.entry_wait_count or 0),
            "triggered_plan": plan.model_dump(mode="json"),
            "playbook_version": playbook.version,
            "strategic_bias": playbook.strategic_view.bias,
            "tactical_summary": playbook.tactical_view.summary,
            "capital_snapshot": capital_snapshot,
            "open_positions": _summarize_positions(account),
            "market_snapshot": _summarize_klines(snapshot, [plan.symbol]),
            "active_directives": [d.content for d in directives if d.active],
            "lessons_learned": entry_lessons,
            "recent_news": recent_news or [],
        }

        parsed, raw_resp = await self._call_json_llm(
            system_prompt=system_prompt,
            user_payload=payload,
            task_label=f"confirm_entry({plan.symbol})",
            timeout_seconds=45.0,
        )
        if parsed is None:
            return EntryConfirmationResult(
                decision="cancel",
                reason=f"入场终审解析失败，出于资金安全自动取消本次入场（{raw_resp[:80]}）",
            )

        decision = str(parsed.get("decision") or "cancel").strip().lower()
        if decision not in {"execute", "adjust", "wait", "cancel"}:
            decision = "cancel"
        reason = str(parsed.get("reason") or "CIO 入场终审完成").strip()

        def _opt_pos_float(key: str) -> Optional[float]:
            v = parsed.get(key)
            if v is None or v == "":
                return None
            try:
                f = float(v)
                return f if f > 0 else None
            except (TypeError, ValueError):
                return None

        adj_sl = _opt_pos_float("adjusted_stop_loss_price")
        adj_tp1 = _opt_pos_float("adjusted_tp1_price")
        adj_tp2 = _opt_pos_float("adjusted_tp2_price")
        adj_risk = _opt_pos_float("adjusted_risk_pct")
        adj_lev = _opt_pos_float("adjusted_leverage")

        wait_tf_raw = str(parsed.get("wait_for_timeframe_close") or "").strip().lower()
        wait_tf: Optional[Literal["15m", "1h", "4h"]] = (
            wait_tf_raw if wait_tf_raw in {"15m", "1h", "4h"} else None  # type: ignore[assignment]
        )
        wait_mins: Optional[int] = None
        if parsed.get("wait_minutes") is not None and parsed.get("wait_minutes") != "":
            try:
                wait_mins = max(5, min(720, int(float(parsed["wait_minutes"]))))
            except (TypeError, ValueError):
                wait_mins = None

        # 校验调整后的止损方向合法性（防止模型写反止损导致误开）
        if adj_sl is not None and cur_price > 0:
            if (plan.direction == "long" and adj_sl >= cur_price) or (
                plan.direction == "short" and adj_sl <= cur_price
            ):
                adj_sl = None
        if adj_risk is not None and self.policy.max_risk_per_trade_pct is not None:
            adj_risk = min(adj_risk, float(self.policy.max_risk_per_trade_pct))
        if adj_lev is not None:
            adj_lev = max(float(self.policy.min_leverage), min(float(self.policy.max_leverage), adj_lev))

        return EntryConfirmationResult(
            decision=decision,  # type: ignore[arg-type]
            reason=reason,
            adjusted_stop_loss_price=adj_sl,
            adjusted_tp1_price=adj_tp1,
            adjusted_tp2_price=adj_tp2,
            adjusted_risk_pct=adj_risk,
            adjusted_leverage=adj_lev,
            wait_minutes=wait_mins,
            wait_for_timeframe_close=wait_tf,
        )

    async def confirm_scale_in_trigger(
        self,
        *,
        plan: ActionPlanItem,
        step: ScaleInStep,
        position: Any,
        playbook: TradingPlaybook,
        snapshot: Any,
        account: Any,
        capital_snapshot: Dict[str, Any],
        directives: Sequence[CommitteeDirective],
        lessons: Optional[Sequence[TraderLesson]] = None,
        as_of: Optional[datetime] = None,
    ) -> ScaleInConfirmationResult:
        """浮盈滚仓子阶梯触发且要求 AI 终审时的快速确认（execute | adjust | skip | wait）。"""
        now_utc = _aware(as_of)
        prices = getattr(snapshot, "prices", None) or {}
        cur_price = float(prices.get(plan.symbol) or 0.0)

        system_prompt = (
            "你是 CIO 交易执行的浮盈滚仓终审官。当前在持仓盈利头寸已触达预设的【浮盈滚仓阶梯触发价】。\n"
            "请结合多周期 K 线动能、是否真有效突破/跌破进入低成交量真空带、资金费率拥挤度与投委会指令做简洁裁决：\n"
            "- execute：动能延续且结构确认，立即按计划比例加仓并由系统强制收紧全仓止损至零本金风险线；\n"
            "- adjust：方向确认但需微调 `adjusted_size_ratio`（0.05~1.0）或 `adjusted_trailing_stop_loss`；\n"
            "- wait：暂缓观察等 K 线实体收盘确认，不消耗本次滚仓阶梯；\n"
            "- skip：当前量能背离或已接近强支撑/阻力墙，永久跳过本次滚仓阶梯，专注保护现有盈利。\n"
            "请严格仅输出 JSON：\n"
            '{"decision": "execute|adjust|skip|wait", "reason": "简明中文理由", '
            '"adjusted_size_ratio": null, "adjusted_trailing_stop_loss": null}'
        )

        payload = {
            "as_of": now_utc.isoformat(),
            "current_price": cur_price,
            "plan": plan.model_dump(mode="json"),
            "scale_in_step": step.model_dump(mode="json"),
            "position": {
                "symbol": plan.symbol,
                "side": plan.direction,
                "quantity": float(getattr(position, "quantity", 0) or 0.0),
                "entry_price": float(getattr(position, "entry_price", 0) or 0.0),
                "unrealized_pnl": float(getattr(position, "unrealized_pnl", 0) or 0.0),
            },
            "capital_snapshot": capital_snapshot,
            "market_snapshot": _summarize_klines(snapshot, [plan.symbol]),
            "active_directives": [d.content for d in directives if d.active],
        }

        parsed, raw_resp = await self._call_json_llm(
            system_prompt=system_prompt,
            user_payload=payload,
            task_label=f"confirm_scale_in({plan.symbol}#s{step.step_index})",
            timeout_seconds=40.0,
        )
        if parsed is None:
            return ScaleInConfirmationResult(
                decision="skip",
                reason=f"滚仓终审解析失败，保守跳过本次加仓（{raw_resp[:80]}）",
            )

        dec = str(parsed.get("decision") or "skip").strip().lower()
        if dec not in {"execute", "adjust", "skip", "wait"}:
            dec = "skip"
        adj_ratio = None
        if parsed.get("adjusted_size_ratio") not in (None, ""):
            try:
                adj_ratio = max(0.05, min(1.0, float(parsed["adjusted_size_ratio"])))
            except (TypeError, ValueError):
                adj_ratio = None
        adj_sl = None
        if parsed.get("adjusted_trailing_stop_loss") not in (None, ""):
            try:
                v = float(parsed["adjusted_trailing_stop_loss"])
                if v > 0:
                    adj_sl = v
            except (TypeError, ValueError):
                adj_sl = None
        return ScaleInConfirmationResult(
            decision=dec,  # type: ignore[arg-type]
            reason=str(parsed.get("reason") or "CIO 滚仓终审完成").strip(),
            adjusted_size_ratio=adj_ratio,
            adjusted_trailing_stop_loss=adj_sl,
        )

    async def review_active_position(
        self,
        *,
        trigger: WakeupTrigger,
        plan: Optional[ActionPlanItem],
        position: Any,
        playbook: TradingPlaybook,
        snapshot: Any,
        account: Any,
        capital_snapshot: Dict[str, Any],
        directives: Sequence[CommitteeDirective],
        lessons: Optional[Sequence[TraderLesson]] = None,
        as_of: Optional[datetime] = None,
    ) -> PositionGuardReviewResult:
        """持仓期间触发 position_guard 哨兵（如破位失败连续收盘站回关键位）时的快速主动风控决策。"""
        now_utc = _aware(as_of)
        sym = str(trigger.symbol or getattr(position, "symbol", "") or "").upper()
        prices = getattr(snapshot, "prices", None) or {}
        cur_price = float(prices.get(sym) or getattr(position, "mark_price", 0) or 0.0)
        pos_side = str(getattr(position, "side", "") or (plan.direction if plan else "long")).lower()

        system_prompt = (
            "你是 CIO 交易执行的持仓风控复核官。当前一笔在持仓头寸触发了你或投委会预设的【持仓防守唤醒哨兵（position_guard）】。\n"
            "请结合触发事实、最新多周期 K 线收盘结构（重点看 1H/4H 实体收盘是否真破坏结构，切忌仅因 15m 盘中单根毛刺/正常波动恐慌提前割肉）、经验纪律（lessons_learned）与投委会人工指令，做出冷静风控决策：\n"
            "- 【交易所保护性止损核验红线】当前持仓是否挂有交易所原生保护性止损/分批止盈条件单，必须严格且唯一以 `position.protective_orders`（`has_exchange_protective_stop` / `stop_loss_price` / `algo_id` / `algo_ids`）为准；若 `has_exchange_protective_stop=true`，说明交易所硬止损已真实生效，严禁臆测“裸仓/无止损保护”并因此恐慌提前市价平仓。\n"
            "- hold：仅属正常波动洗盘或单根影线试探，1H/4H 结构未破，尊重原计划硬止损，维持持仓不动；\n"
            "- reduce：1H/4H 收盘确认动能明显衰减或假破位风险显著上升，主动市价减仓 `reduce_ratio`（如 0.5 即减半仓），可选同时调整 `new_stop_loss_price`；\n"
            "- close：大周期实体收盘明确确认逻辑彻底失效或突发重大反向宏观冲击，主动全部市价离场；\n"
            "- tighten_sl：暂不减仓，将交易所保护性止损移至更合理的结构防守位 `new_stop_loss_price`（注意留出防毛刺空间）。\n"
            "请严格仅输出 JSON：\n"
            '{"decision": "hold|reduce|close|tighten_sl", "reason": "简明中文理由", '
            '"reduce_ratio": 0.5, "new_stop_loss_price": null}'
        )

        exit_lessons = [
            {"title": ls.title, "category": ls.category, "pinned": ls.pinned, "rule_text": ls.rule_text}
            for ls in (lessons or [])
            if ls.enabled and ls.category in {"exit", "risk", "entry", "psychology"}
        ][:10]

        raw_trade_plan = getattr(position, "trade_plan", None)
        tp_dict = raw_trade_plan if isinstance(raw_trade_plan, dict) else {}
        raw_pos = getattr(position, "raw", None)
        raw_dict = raw_pos if isinstance(raw_pos, dict) else {}
        ex_algo_id = tp_dict.get("algo_id") or raw_dict.get("algoId")
        ex_algo_ids = [str(a) for a in (tp_dict.get("algo_ids") or []) if a] if isinstance(tp_dict.get("algo_ids"), list) else []
        ex_sl = tp_dict.get("stop_loss_price")
        if ex_sl is None and getattr(position, "stop_loss", None) is not None:
            ex_sl = getattr(position, "stop_loss")
        ex_tp = tp_dict.get("take_profit_price")
        if ex_tp is None and getattr(position, "take_profit", None) is not None:
            ex_tp = getattr(position, "take_profit")
        try:
            ex_sl_val = float(ex_sl) if ex_sl is not None and float(ex_sl) > 0 else None
        except (TypeError, ValueError):
            ex_sl_val = None
        try:
            ex_tp_val = float(ex_tp) if ex_tp is not None and float(ex_tp) > 0 else None
        except (TypeError, ValueError):
            ex_tp_val = None

        def _opt_float(val: Any) -> Optional[float]:
            if val is None or val == "":
                return None
            try:
                f = float(val)
                return f if f > 0 else None
            except (TypeError, ValueError):
                return None

        protective_orders = {
            "has_exchange_protective_stop": bool(ex_algo_id or ex_algo_ids or ex_sl_val is not None),
            "stop_loss_price": ex_sl_val,
            "take_profit_price": ex_tp_val,
            "tp1_price": _opt_float(tp_dict.get("tp1_price")),
            "tp2_price": _opt_float(tp_dict.get("tp2_price")),
            "tp3_price": _opt_float(tp_dict.get("tp3_price")),
            "algo_id": str(ex_algo_id) if ex_algo_id else None,
            "algo_ids": ex_algo_ids,
            "native_split_tp": bool(tp_dict.get("native_split_tp", False)),
            "tp1_natively_filled": bool(tp_dict.get("tp1_natively_filled", False)),
            "breakeven_moved": bool(tp_dict.get("breakeven_moved", False)),
        }

        linked_plan_payload: Optional[Dict[str, Any]] = None
        if plan is not None:
            linked_plan_payload = plan.model_dump(mode="json")
            # 清理开仓前限价预挂单专用字段，避免持仓期 resting_order_id=null 被误读为“交易所无止损保护/裸仓”
            for _entry_only_key in (
                "resting_order_id",
                "resting_order_price",
                "resting_order_quantity",
                "resting_order_placed_at",
            ):
                linked_plan_payload.pop(_entry_only_key, None)

        payload: Dict[str, Any] = {
            "as_of": now_utc.isoformat(),
            "symbol": sym,
            "current_price": cur_price,
            "fired_sentinel": {
                "trigger_id": trigger.trigger_id,
                "kind": trigger.kind,
                "label": trigger.label,
                "note": trigger.note,
                "triggered_reason": trigger.triggered_reason,
            },
            "position": {
                "symbol": sym,
                "side": pos_side,
                "quantity": float(getattr(position, "quantity", 0) or 0.0),
                "entry_price": float(getattr(position, "entry_price", 0) or 0.0),
                "unrealized_pnl": float(getattr(position, "unrealized_pnl", 0) or 0.0),
                "leverage": float(getattr(position, "leverage", 1) or 1.0),
                "protective_orders": protective_orders,
            },
            "linked_plan": linked_plan_payload,
            "capital_snapshot": capital_snapshot,
            "market_snapshot": _summarize_klines(snapshot, [sym]) if sym else {},
            "active_directives": [d.content for d in directives if d.active],
            "lessons_learned": exit_lessons,
        }

        parsed, _ = await self._call_json_llm(
            system_prompt=system_prompt,
            user_payload=payload,
            task_label=f"position_guard({sym})",
            timeout_seconds=45.0,
        )
        if not parsed:
            return PositionGuardReviewResult(
                decision="hold",
                reason="持仓防守复核解析异常，维持交易所硬止损保护",
            )

        dec = str(parsed.get("decision") or "hold").strip().lower()
        if dec not in {"hold", "reduce", "close", "tighten_sl"}:
            dec = "hold"

        ratio = 0.5
        if parsed.get("reduce_ratio") is not None:
            try:
                ratio = max(0.1, min(0.9, float(parsed["reduce_ratio"])))
            except (TypeError, ValueError):
                ratio = 0.5

        new_sl: Optional[float] = None
        if parsed.get("new_stop_loss_price") is not None and parsed.get("new_stop_loss_price") != "":
            try:
                cand_sl = float(parsed["new_stop_loss_price"])
                if cand_sl > 0 and cur_price > 0:
                    if (pos_side == "long" and cand_sl < cur_price) or (pos_side == "short" and cand_sl > cur_price):
                        new_sl = cand_sl
            except (TypeError, ValueError):
                new_sl = None

        if dec == "tighten_sl" and new_sl is None:
            dec = "hold"

        return PositionGuardReviewResult(
            decision=dec,  # type: ignore[arg-type]
            reason=str(parsed.get("reason") or "持仓防守复核完成").strip(),
            reduce_ratio=round(ratio, 2),
            new_stop_loss_price=new_sl,
        )

    async def review_closed_trade(
        self,
        *,
        closed_plan: ActionPlanItem,
        playbook: TradingPlaybook,
        existing_lessons: Sequence[TraderLesson],
        as_of: Optional[datetime] = None,
        max_lessons: int = 20,
        exchange_metrics: Optional[Dict[str, Any]] = None,
    ) -> Tuple[TradePostMortem, List[TraderLesson], List[str]]:
        """单笔平仓后执行对比复盘，并按容量上限提炼/更新长期经验纪律（绝不覆盖人工置顶规则）。"""
        now_utc = _aware(as_of)
        ex = exchange_metrics if isinstance(exchange_metrics, dict) else {}
        planned_entry = round((closed_plan.entry_zone_low + closed_plan.entry_zone_high) / 2.0, 6)
        actual_entry = float(ex.get("open_avg_price") or closed_plan.entry_price or planned_entry)
        exit_price = float(ex.get("exit_price") or closed_plan.closed_price or actual_entry)
        realized_pnl = (
            float(ex["realized_pnl"])
            if ex.get("realized_pnl") is not None
            else float(closed_plan.realized_pnl or 0.0)
        )
        if ex.get("return_pct") is not None:
            return_pct = round(float(ex["return_pct"]), 2)
        else:
            return_pct = 0.0
            if actual_entry and actual_entry > 0 and exit_price:
                raw_ret = (exit_price - actual_entry) / actual_entry * 100.0
                return_pct = round(raw_ret if closed_plan.direction == "long" else -raw_ret, 3)

        close_dt = (
            _aware(ex["closed_at"])
            if isinstance(ex.get("closed_at"), datetime)
            else (_aware(closed_plan.closed_at) if closed_plan.closed_at is not None else now_utc)
        )
        open_dt = (
            _aware(ex["open_time"])
            if isinstance(ex.get("open_time"), datetime)
            else (_aware(closed_plan.entry_time) if closed_plan.entry_time is not None else None)
        )

        if ex.get("holding_hours") is not None:
            holding_hours = round(max(0.0, float(ex["holding_hours"])), 2)
        elif open_dt is not None:
            delta = close_dt - open_dt
            holding_hours = round(max(0.0, delta.total_seconds() / 3600.0), 2)
        else:
            holding_hours = 0.0

        outcome: Literal["win", "loss", "breakeven"] = (
            "win" if realized_pnl > 1e-6 else ("loss" if realized_pnl < -1e-6 else "breakeven")
        )

        system_prompt = (
            "你是 CIO 交易复盘官，负责在每笔交易平仓后进行「原计划 vs 实际执行」的客观复盘，并沉淀精炼的长期交易纪律。\n"
            "要求：\n"
            "1. 对比原定入场区间、止损、TP1/TP2 与实际成交结果，给出 1-5 分纪律分（discipline_score）。\n"
            "2. 只在确有普适复利价值时提炼 0-2 条经验更新（add / reinforce / retire）；切忌生成空泛鸡汤。\n"
            "3. 绝对不得修改或删除 pinned=true 的人工置顶规则。\n"
            "4. 必须严格以 `execution_metrics.execution_legs`（每笔实际成交的 `action` / `exec_type`['T'=主动市价吃单, 'M'=被动限价挂单] / `price` / `realized_pnl`）与 `has_partial_exits` 为事实依据：若 `has_partial_exits=true`，`exit_price` 为分批平仓加权均价，严禁误判为单笔止损或异常滑点；若 `entry_exec_type='T'` 或 `planned_order_type='market'`，严禁将其描述为“被动限价接针”。\n"
            "请仅输出 JSON：\n"
            "{\n"
            '  "discipline_score": 4,\n'
            '  "plan_adherence": "followed|partial|deviated",\n'
            '  "summary": "一句话总结这笔交易的得失",\n'
            '  "what_went_well": ["做得好的点"],\n'
            '  "what_went_wrong": ["需要改进的点"],\n'
            '  "improvement_action": "下次遇到类似行情时的具体改进动作",\n'
            '  "lesson_updates": [\n'
            '    {"op": "add|reinforce|retire", "lesson_id": null, "title": "规则标题", "rule_text": "具体可执行纪律", "category": "entry|exit|risk|regime|sizing|psychology|capital", "confidence": 0.75}\n'
            "  ]\n"
            "}"
        )

        payload = {
            "as_of": now_utc.isoformat(),
            "playbook_version": playbook.version,
            "strategic_bias": playbook.strategic_view.bias,
            "closed_plan": closed_plan.model_dump(mode="json"),
            "execution_metrics": {
                "planned_entry": planned_entry,
                "planned_order_type": closed_plan.order_type,
                "actual_entry": actual_entry,
                "exit_price": exit_price,
                "realized_pnl": realized_pnl,
                "return_pct": return_pct,
                "holding_hours": holding_hours,
                "outcome": outcome,
                "fee": ex.get("fee"),
                "funding_fee": ex.get("funding_fee"),
                "exchange_reconciled": bool(ex),
                "entry_exec_type": ex.get("entry_exec_type"),
                "has_partial_exits": bool(ex.get("has_partial_exits", False)),
                "execution_legs": ex.get("execution_legs") if isinstance(ex.get("execution_legs"), list) else [],
                "tp1_executed": closed_plan.tp1_executed_at is not None,
                "breakeven_moved": closed_plan.breakeven_moved,
            },
            "existing_lessons": [
                {
                    "lesson_id": ls.lesson_id,
                    "title": ls.title,
                    "rule_text": ls.rule_text,
                    "category": ls.category,
                    "confidence": ls.confidence,
                    "evidence_count": ls.evidence_count,
                    "pinned": ls.pinned,
                }
                for ls in existing_lessons
            ],
        }

        parsed, _raw = await self._call_json_llm(
            system_prompt=system_prompt,
            user_payload=payload,
            task_label=f"post_mortem({closed_plan.symbol})",
            timeout_seconds=75.0,
        )

        if parsed is None:
            parsed = {
                "discipline_score": 4 if outcome == "win" else 3,
                "plan_adherence": "followed",
                "summary": f"{closed_plan.symbol} {closed_plan.direction} 计划交易已结束，净盈亏 {realized_pnl:+.2f} USDT（{return_pct:+.2f}%）。",
                "what_went_well": ["严格按既定止损与分批止盈计划执行"] if outcome != "loss" else ["触发预设止损，控制了单笔回撤"],
                "what_went_wrong": [] if outcome == "win" else ["入场时机或止损空间仍需结合大级别结构优化"],
                "improvement_action": "下轮计划重估时核查支撑阻力有效性。",
                "lesson_updates": [],
            }

        try:
            score = max(1, min(5, int(parsed.get("discipline_score") or 3)))
        except (TypeError, ValueError):
            score = 3
        adherence = str(parsed.get("plan_adherence") or "followed").strip().lower()
        if adherence not in {"followed", "partial", "deviated"}:
            adherence = "followed"

        well = [str(x).strip() for x in (parsed.get("what_went_well") or []) if str(x).strip()][:5]
        wrong = [str(x).strip() for x in (parsed.get("what_went_wrong") or []) if str(x).strip()][:5]
        summary = str(parsed.get("summary") or "").strip()
        improvement = str(parsed.get("improvement_action") or "").strip()
        raw_updates = parsed.get("lesson_updates") if isinstance(parsed.get("lesson_updates"), list) else []

        # 严禁 AI 自动改写经验纪律库（防幻觉自责规则污染策略），仅生成复盘报告供人工查阅并按需维护人工白名单纪律
        upserts: List[TraderLesson] = []
        retired_ids: List[str] = []

        review_md = (
            f"### {closed_plan.symbol} {closed_plan.direction.upper()} 计划复盘（v{playbook.version}）\n"
            f"- **结果**：{outcome.upper()} | 盈亏 `{realized_pnl:+.2f} USDT` ({return_pct:+.2f}%) | 持仓 `{holding_hours}h` | 纪律分 `{score}/5`\n"
            f"- **计划 vs 实际**：计划入场 `{closed_plan.entry_zone_low}-{closed_plan.entry_zone_high}` -> 实际 `{actual_entry}`；退出 `{exit_price}`；TP1 `{closed_plan.tp1_price}`（{'已触发并移保本' if closed_plan.breakeven_moved else '未触发'}）\n"
            f"- **核心总结**：{summary}\n"
            + (f"- **执行亮点**：{'；'.join(well)}\n" if well else "")
            + (f"- **改进空间**：{'；'.join(wrong)}\n" if wrong else "")
            + (f"- **下次改进**：{improvement}\n" if improvement else "")
        )

        review = TradePostMortem(
            agent_id=playbook.agent_id,
            session_id=playbook.session_id,
            playbook_id=playbook.playbook_id,
            playbook_version=playbook.version,
            action_plan_id=closed_plan.plan_id,
            symbol=closed_plan.symbol,
            side=closed_plan.direction,
            planned_entry=planned_entry,
            actual_entry=actual_entry,
            planned_sl=closed_plan.stop_loss_price,
            planned_tp1=closed_plan.tp1_price,
            planned_tp2=closed_plan.tp2_price,
            exit_price=exit_price,
            realized_pnl=round(realized_pnl, 4),
            return_pct=return_pct,
            holding_hours=holding_hours,
            discipline_score=score,
            plan_adherence=adherence,  # type: ignore[arg-type]
            outcome=outcome,
            summary=summary,
            what_went_well=well,
            what_went_wrong=wrong,
            improvement_action=improvement,
            review_md=review_md,
            extracted_lessons=[u for u in raw_updates if isinstance(u, dict)][:3],
            created_at=close_dt,
        )
        return review, upserts, retired_ids
