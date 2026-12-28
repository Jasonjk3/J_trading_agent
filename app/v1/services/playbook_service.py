"""计划驱动 CIO 作战计划表 REST 服务层（严格校验归属权）。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Dict, List, Literal, Optional, Tuple
import uuid

from loguru import logger
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.v1.crud.trading_agent_crud import get_trading_agent_by_id_and_user
from app.v1.schemas.trading_agent_schema import expand_strategy_config
from app.v1.services.managed_llm_service import build_decision_llm
from models.inner_models.trader_playbook_model import (
    TraderDirectiveModel,
    TraderLessonModel,
    TraderPlaybookModel,
    TraderPostMortemModel,
)


def _naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def _aware_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _session_id(agent_id: str) -> str:
    return f"live:{agent_id}"


def _pb_schemas():
    from trader.playbook import schemas as s
    return s


class PlaybookService:
    """面向 API 层的 CIO Playbook / 投委会指令 / 复盘 / 经验库服务。"""

    @staticmethod
    def _enrich_playbook_goal_economics(pb: Any, strategy_config: Dict[str, Any]) -> None:
        """为旧版或当前计划表补齐目标盈利路线图阶段与单笔计划预期收益/目标贡献度。"""
        try:
            from trader.risk_kernel import HardRiskPolicy

            s = _pb_schemas()
            cfg = expand_strategy_config(
                strategy_config or {},
                interval=str((strategy_config or {}).get("technicalAnalysisTimeframe") or "15m"),
            )
            policy = HardRiskPolicy.from_strategy_config(cfg)
            cp = pb.capital_plan
            if not cp.goal_stage_label or (cp.planned_waves_to_goal or 0) > 8:
                rm = s.build_goal_roadmap(
                    equity_usdt=float(cp.current_equity_usdt or 0.0),
                    target_profit_usdt=float(cp.target_profit_usdt or 0.0),
                    current_profit_usdt=float(cp.current_profit_usdt or 0.0),
                    goal_progress_pct=float(cp.goal_progress_pct or 0.0),
                    remaining_profit_usdt=float(cp.remaining_profit_usdt or 0.0),
                    posture=cp.capital_posture,
                    recommended_deployable_margin_usdt=float(
                        cp.deployable_margin_usdt or cp.available_balance_usdt or 0.0
                    ),
                    policy=policy,
                    trading_style=str(cfg.get("tradingStyle") or "balanced").lower(),
                )
                cp.goal_stage = str(rm.get("stage") or "foundation")
                cp.goal_stage_label = str(rm.get("stage_label") or "")
                cp.next_milestone_pct = float(rm.get("next_milestone_pct") or 25.0)
                cp.next_milestone_profit_usdt = float(rm.get("next_milestone_profit_usdt") or 0.0)
                cp.remaining_to_next_milestone_usdt = float(rm.get("remaining_to_next_milestone_usdt") or 0.0)
                cp.planned_waves_to_goal = int(rm.get("planned_waves_to_goal") or 0)
                cp.target_profit_per_wave_usdt = float(rm.get("target_profit_per_wave_usdt") or 0.0)
                if not cp.goal_roadmap_note:
                    cp.goal_roadmap_note = str(rm.get("stage_guidance") or "")

            for plan in pb.action_plans:
                if plan.estimated_profit_usdt is None or plan.estimated_margin_usdt is None:
                    econ = s.estimate_action_plan_economics(plan, cp, policy)
                    plan.estimated_margin_usdt = econ["estimated_margin_usdt"]
                    plan.estimated_notional_usdt = econ["estimated_notional_usdt"]
                    plan.estimated_risk_usdt = econ["estimated_risk_usdt"]
                    plan.estimated_profit_usdt = econ["estimated_profit_usdt"]
                    plan.goal_contribution_pct = econ["goal_contribution_pct"]
        except Exception as exc:
            logger.debug(f"[PlaybookService] 补齐目标盈利经济指标失败（忽略）: {exc}")

    async def get_latest_playbook(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
    ) -> Tuple[bool, Optional[Dict[str, Any]]]:
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, None

        res = await session.execute(
            select(TraderPlaybookModel)
            .where(TraderPlaybookModel.session_id == _session_id(agent_id))
            .order_by(desc(TraderPlaybookModel.version), desc(TraderPlaybookModel.created_at))
            .limit(1)
        )
        row = res.scalar_one_or_none()
        if row is None:
            return True, None
        pb = _pb_schemas().TradingPlaybook.model_validate(row.playbook_json)
        self._enrich_playbook_goal_economics(pb, agent.strategy_config or {})
        pb_dict = pb.model_dump(mode="json")
        # 实时附加缓存的未来 72h 宏观日历，让作战室始终展示最新高危倒计时（即使尚未到下次战术重估）
        try:
            import asyncio
            from trader.playbook.live_news_fetcher import fetch_macro_economic_calendar

            cal_res = await asyncio.wait_for(
                fetch_macro_economic_calendar(
                    lookback_hours=6.0,
                    lookahead_hours=72.0,
                    timeout=4.0,
                    cache_ttl_seconds=900,
                ),
                timeout=4.5,
            )
            if cal_res.get("events"):
                pb_dict["macro_calendar_events"] = cal_res["events"]
        except Exception:
            pass
        return True, pb_dict

    async def list_playbook_history(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        limit: int = 20,
    ) -> Tuple[bool, List[Dict[str, Any]]]:
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, []

        res = await session.execute(
            select(TraderPlaybookModel)
            .where(TraderPlaybookModel.session_id == _session_id(agent_id))
            .order_by(desc(TraderPlaybookModel.version), desc(TraderPlaybookModel.created_at))
            .limit(max(1, min(100, int(limit))))
        )
        s = _pb_schemas()
        items: List[Dict[str, Any]] = []
        for idx, r in enumerate(res.scalars().all()):
            pb_dict = s.TradingPlaybook.model_validate(r.playbook_json).model_dump(mode="json")
            # 历史列表仅保留最近 3 版内嵌图片，更早版本保留元数据但剥离 base64 以控制响应体积
            if idx >= 3 and isinstance(pb_dict.get("chart_snapshots"), list):
                pb_dict["chart_snapshots"] = [
                    {**snap, "data_url": ""}
                    for snap in pb_dict["chart_snapshots"]
                    if isinstance(snap, dict)
                ]
            items.append(pb_dict)
        return True, items

    async def trigger_replan(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        *,
        scope: Literal["tactical", "strategic"] = "tactical",
        reason: str = "投委会手动触发重估计划表",
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "Agent 不存在", None

        # 若 Agent 已在调度器运行中，委托调度器带锁执行（与实盘无缝同步）
        from app.v1.services.live_trading_scheduler import get_live_trading_scheduler

        scheduler = get_live_trading_scheduler()
        if scheduler is not None:
            sched_res = await scheduler.trigger_playbook_replan(
                agent_id, scope=scope, reason=reason
            )
            if sched_res is not None:
                if sched_res.get("playbook"):
                    return True, "CIO 作战计划表已更新", sched_res["playbook"]
                return False, sched_res.get("error") or "计划表重估失败", None

        # Agent 尚未启动时，也支持即时按当前配置与账户/行情快照试算生成作战计划表
        cfg = expand_strategy_config(agent.strategy_config or {}, interval=str((agent.strategy_config or {}).get("technicalAnalysisTimeframe") or "15m"))
        symbols = list(cfg.get("symbols") or [])
        if not symbols:
            return False, "请先在策略配置中至少选择一个交易对", None

        from app.v1.services.managed_llm_service import build_playbook_llm_pair

        planner_llm, executor_llm, pair_meta = await build_playbook_llm_pair(
            session, cfg, agent_llm_model_id=agent.llm_model_id
        )
        if planner_llm is None:
            return False, "未配置可用的决策 LLM 模型，请在模型管理中配置默认或绑定模型", None

        # 尽量拉取真实账户与行情快照；若未绑定交易所或离线，使用配置本金回退
        now_utc = datetime.now(timezone.utc)
        live_account: Any = None
        market_snapshot: Any = None
        pending_orders_snap: List[Dict[str, Any]] = []
        if agent.exchange_account_id:
            try:
                from app.v1.services.live_trading_executor import create_live_executor

                executor = await create_live_executor(session, agent, allow_read_only=True)
                acct_snap = await executor.get_account_snapshot(
                    symbols, session=session, fetch_klines=True, maintain_orders=False
                )
                live_account = executor.build_live_account(acct_snap)
                market_snapshot = executor.build_market_snapshot(acct_snap)
                pending_orders_snap = list(acct_snap.pending_orders or [])
            except Exception as exc:
                logger.warning(f"[PlaybookService] 拉取实时快照失败，降级使用配置本金试算: {exc}")

        if live_account is None:
            init_cap = Decimal(str(cfg.get("initialCapital") or 1000))
            live_account = SimpleNamespace(
                balance=init_cap,
                equity=init_cap,
                peak_equity=init_cap,
                leverage=Decimal(str(cfg.get("leverage") or 1)),
                get_all_positions=lambda: [],
                get_position=lambda *a, **kw: None,
            )
        if market_snapshot is None:
            market_snapshot = SimpleNamespace(timestamp=now_utc, prices={}, klines={})

        # 读取现有最新计划表、指令与经验库
        s = _pb_schemas()
        _, prev_dict = await self.get_latest_playbook(session, agent_id, user_id)
        prev_pb = s.TradingPlaybook.model_validate(prev_dict) if prev_dict else None
        directives = await self._load_directives(session, agent_id, only_active=True)
        lessons = await self._load_lessons(session, agent_id, only_enabled=True)
        capital_snap = s.compute_capital_snapshot(live_account, cfg)

        from app.v1.services.news_intelligence_service import build_playbook_news_bundle_from_db
        from trader.playbook.cio_agent import PlaybookCIOAgent
        from trader.playbook.coordinator import is_playbook_managed_order

        research_context: Dict[str, Any] = {}
        if pending_orders_snap:
            research_context["open_orders"] = list(pending_orders_snap)
        trader_cfg = cfg.get("traderConfig") if isinstance(cfg.get("traderConfig"), dict) else {}
        if bool(trader_cfg.get("enableWebNewsForPlaybook", True)):
            try:
                research_context["web_news"] = await build_playbook_news_bundle_from_db(
                    session,
                    user_id=user_id,
                    symbols=symbols,
                    scope=scope,
                    news_agent_id=cfg.get("newsIntelligenceAgentId"),
                    max_items=cfg.get("newsContextMaxItems"),
                    now=now_utc,
                )
            except Exception as news_err:
                logger.warning(f"[PlaybookService] 手动重估前读取「消息面分析」资讯失败，继续规划: {news_err}")

        cio = PlaybookCIOAgent(
            llm=executor_llm or planner_llm,
            planner_llm=planner_llm,
            planner_model_name=pair_meta.get("planner_model_name"),
            executor_model_name=pair_meta.get("executor_model_name"),
            strategy_config=cfg,
        )
        new_pb = await cio.draft_or_revise_playbook(
            agent_id=agent_id,
            session_id=_session_id(agent_id),
            previous_playbook=prev_pb,
            snapshot=market_snapshot,
            account=live_account,
            capital_snapshot=capital_snap,
            symbols=symbols,
            directives=directives,
            lessons=lessons,
            research_context=research_context or None,
            trigger_reason=reason,
            scope=scope,
            as_of=now_utc,
        )
        await self._persist_playbook(session, new_pb)
        await session.commit()
        return True, f"已生成作战计划表 v{new_pb.version}", new_pb.model_dump(mode="json")

    async def _load_live_context_for_manual(
        self,
        session: AsyncSession,
        agent: Any,
        cfg: Dict[str, Any],
        symbols: List[str],
    ) -> Tuple[Any, Any, Dict[str, Any], Dict[str, Any]]:
        """拉取人工主计划编排/预演/导出所需的实时账户、行情与多周期盘面摘要（离线安全降级）。"""
        now_utc = datetime.now(timezone.utc)
        live_account: Any = None
        market_snapshot: Any = None
        if getattr(agent, "exchange_account_id", None) and symbols:
            try:
                from app.v1.services.live_trading_executor import create_live_executor

                executor = await create_live_executor(session, agent, allow_read_only=True)
                acct_snap = await executor.get_account_snapshot(
                    symbols, session=session, fetch_klines=True, maintain_orders=False
                )
                live_account = executor.build_live_account(acct_snap)
                market_snapshot = executor.build_market_snapshot(acct_snap)
            except Exception as exc:
                logger.warning(f"[PlaybookService] 人工工作台拉取实时快照失败，降级配置本金: {exc}")

        if live_account is None:
            init_cap = Decimal(str(cfg.get("initialCapital") or 1000))
            live_account = SimpleNamespace(
                balance=init_cap,
                equity=init_cap,
                peak_equity=init_cap,
                leverage=Decimal(str(cfg.get("leverage") or 1)),
                get_all_positions=lambda: [],
                get_position=lambda *a, **kw: None,
            )
        if market_snapshot is None:
            market_snapshot = SimpleNamespace(timestamp=now_utc, prices={}, klines={}, multi_tf_klines={})

        s = _pb_schemas()
        capital_snap = s.compute_capital_snapshot(live_account, cfg)
        from trader.playbook.market_overview import build_multi_tf_market_overview

        market_overview = build_multi_tf_market_overview(market_snapshot, symbols)
        return live_account, market_snapshot, capital_snap, market_overview

    async def export_external_planner_prompt(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """一键导出 OKX 实时多周期盘面 + 4H+ 高价值波段主脑规划 Prompt，供外部顶级模型直接生成可导入 JSON。"""
        import json as _json

        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "Agent 不存在", None

        raw_cfg = agent.strategy_config or {}
        cfg = expand_strategy_config(
            raw_cfg,
            interval=str(raw_cfg.get("technicalAnalysisTimeframe") or "1h"),
        )
        symbols = [str(sym).upper() for sym in (cfg.get("symbols") or []) if sym]
        if not symbols:
            return False, "请先在策略配置中至少选择一个交易对", None

        _, _, capital_snap, market_overview = await self._load_live_context_for_manual(
            session, agent, cfg, symbols
        )
        _, prev_dict = await self.get_latest_playbook(session, agent_id, user_id)

        ex_sym = symbols[0]
        max_lev = float(cfg.get("maxLeverage") or 5.0)
        trader_cfg = cfg.get("traderConfig") if isinstance(cfg.get("traderConfig"), dict) else {}
        schema_template = {
            "revision_summary": "4H+ 主波段作战计划一句话摘要（<=80字）",
            "strategic_view": {
                "bias": "bearish",
                "target_range": "关键4H/1D波段区间",
                "key_supports": [1400.0, 1280.0],
                "key_resistances": [1550.0, 1650.0],
                "falsification_price": 1665.0,
                "falsification_condition": "4H/1D 放量实体站上 1665 确认趋势证伪，立即熔断重审",
                "report_md": "### 4H/1D 大周期结构研判\n- 主方向与结构依据\n- 关键筹码与止损池位置\n- 核心证伪条件",
            },
            "tactical_view": {
                "regime": "trend",
                "summary": "专注4H级关键位反抽/破位主波段，放弃1H噪音",
                "report_md": "- 主计划入场逻辑\n- 防扫损止损与分批止盈布局",
            },
            "action_plans": [
                {
                    "symbol": ex_sym,
                    "scenario_name": "4H阻力带反抽主波段做空",
                    "direction": "short",
                    "macro_1d_trend": "bearish",
                    "trend_alignment": "with_macro",
                    "trigger_type": "pullback_zone",
                    "entry_zone_low": 1520.0,
                    "entry_zone_high": 1545.0,
                    "stop_loss_price": 1588.0,
                    "tp1_price": 1455.0,
                    "tp1_close_ratio": 0.4,
                    "move_sl_to_breakeven_on_tp1": True,
                    "tp2_price": 1360.0,
                    "tp3_price": None,
                    "invalidation_price": 1588.0,
                    "cancel_if_price": 1445.0,
                    "risk_pct_equity": float(trader_cfg.get("baseRiskPerTradePct") or 2.0),
                    "requested_leverage": min(4.0, max_lev),
                    "thesis": "顺 1D 空头，锚定 4H 摆动阻力与 EMA50 共振，止损外置 4H 高点+0.5×1H ATR，TP2 瞄准 4H 前低（>=2.5R）",
                }
            ],
            "wakeup_triggers": [
                {
                    "symbol": ex_sym,
                    "kind": "price_cross",
                    "purpose": "replan",
                    "direction": "above",
                    "target_price": 1665.0,
                    "label": "触及战略证伪边界",
                    "note": "击穿后立即重新评估大周期方向",
                }
            ],
        }

        context_block = {
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "agent_name": agent.name,
            "symbols": symbols,
            "max_leverage": max_lev,
            "capital_snapshot": capital_snap,
            "market_overview": market_overview,
            "previous_playbook_summary": (
                {
                    "version": prev_dict.get("version"),
                    "strategic_bias": (prev_dict.get("strategic_view") or {}).get("bias"),
                    "falsification_price": (prev_dict.get("strategic_view") or {}).get("falsification_price"),
                    "revision_summary": prev_dict.get("revision_summary"),
                }
                if isinstance(prev_dict, dict)
                else None
            ),
        }

        prompt_text = (
            "你是一位机构级加密合约首席投资官（4H+ 极简波段狙击主脑 Planner）。\n"
            "【核心使命：只寻找 4H 级别以上的高价值大波段（High-Value 4H+/1D Swing）】\n"
            "1. 严禁制定 15m/1H 级窄幅震荡碎单！每条 `action_plans` 必须锚定 4H/1D 级别关键结构位（4H/1D 摆动高低点、4H EMA50/200、日线颈线或 4H 旗形/通道边界）。\n"
            "2. 【1D×4H 三维顺逆共振仓位矩阵（引擎将自动做代码级算仓与约束）】\n"
            "   每条计划请声明 `macro_1d_trend`（bullish/bearish/range）与 `trend_alignment`：\n"
            "   - `with_macro`（A级·顺大势主浪）：1.0× 基准风险、满上限杠杆、TP1 减 35%~40% 移保本；\n"
            "   - `range_boundary`（B级·大区间边界）：0.75× 基准风险、杠杆封顶 4x、TP1 减 50% 移保本；\n"
            "   - `counter_macro`（C级·逆大势修复，如 1D 空头但 4H 上涨反弹）：强制 <=0.5× 基准风险、杠杆封顶 3x、TP1 减 >=60% 快收口移保本，且距 TP2 需 >=2.0R。\n"
            "3. 【直挂 Maker 限价单与未成交作废价】先定安全防扫损止损（位于 4H 摆动池外侧并避开整百关口），并强烈建议填写 `cancel_if_price`（若行情未回抽入场区就先跑飞至该价位，0-Token 哨兵将自动撤单作废防踏空追单）；入场后完全由交易所原生 SL/TP1/TP2 执行，盘中 0 情绪干预。\n"
            "4. 若当前处于 1H 无序中轴震荡、缺少 4H+ 高价值机会，请坦然输出 `action_plans: []` 并只在 4H 边界设置 0-2 条 `wakeup_triggers`。\n\n"
            "=== 当前实时盘面与账户数据包 ===\n"
            f"{_json.dumps(context_block, ensure_ascii=False, indent=2, default=str)}\n\n"
            "=== 请严格仅输出符合以下结构的合法 JSON（可直接粘贴导入系统）===\n"
            f"{_json.dumps(schema_template, ensure_ascii=False, indent=2)}\n"
        )

        return True, "已生成实时盘面与 4H+ 波段规划 Prompt", {
            "promptText": prompt_text,
            "marketOverview": market_overview,
            "capitalSnapshot": capital_snap,
            "schemaTemplate": schema_template,
        }

    @staticmethod
    def _parse_manual_payload(payload: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """兼容表单结构化提交与外部顶级模型粘贴的原始 JSON 字符串（自动剥离 Markdown 代码块）。"""
        import json as _json
        import re as _re

        raw_json = payload.get("raw_json") or payload.get("rawJson")
        if isinstance(raw_json, str) and raw_json.strip():
            text = raw_json.strip()
            fence_m = _re.search(r"```(?:json)?\s*([\s\S]*?)```", text, flags=_re.IGNORECASE)
            if fence_m:
                text = fence_m.group(1).strip()
            try:
                parsed = _json.loads(text)
            except Exception as exc:
                return None, f"JSON 解析失败，请检查括号与逗号格式：{exc}"
            if not isinstance(parsed, dict):
                return None, "导入的 JSON 顶层必须是一个对象（包含 strategic_view / action_plans）"
            merged = dict(parsed)
            for meta_k in (
                "manual_lock",
                "manual_lock_breach_policy",
                "author_source",
                "planner_model_name",
                "preserve_open_positions",
            ):
                if meta_k in payload and payload[meta_k] is not None:
                    merged[meta_k] = payload[meta_k]
            merged.setdefault("author_source", "manual_json")
            return merged, None
        return dict(payload), None

    async def dry_run_manual_playbook(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        *,
        payload: Dict[str, Any],
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """0-Token 预演人工/导入主计划：校验方向合法性、4H 防扫损缓冲提示、以损定仓实盘张数/保证金/盈亏比与 4H+ 波段价值评级。"""
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "Agent 不存在", None

        data, err = self._parse_manual_payload(payload)
        if err or data is None:
            return False, err or "无效的主计划数据", None

        raw_cfg = agent.strategy_config or {}
        cfg = expand_strategy_config(
            raw_cfg,
            interval=str(raw_cfg.get("technicalAnalysisTimeframe") or "1h"),
        )
        symbols = [str(sym).upper() for sym in (cfg.get("symbols") or []) if sym]
        live_account, _, capital_snap, market_overview = await self._load_live_context_for_manual(
            session, agent, cfg, symbols
        )

        from trader.playbook.cio_agent import _apply_atr_and_swing_stop_buffer
        from trader.playbook.sniper_sizing import (
            count_consecutive_losses_from_history,
            evaluate_sniper_3d_sizing,
        )

        trader_cfg = cfg.get("traderConfig") if isinstance(cfg.get("traderConfig"), dict) else {}
        base_risk_default = float(trader_cfg.get("baseRiskPerTradePct") or 2.0)
        _, prev_dict_dry = await self.get_latest_playbook(session, agent_id, user_id)
        consecutive_losses = count_consecutive_losses_from_history(
            recent_stop_outs=(prev_dict_dry.get("recent_stop_outs") if isinstance(prev_dict_dry, dict) else None),
            recent_trade_outcomes=(prev_dict_dry.get("recent_trade_outcomes") if isinstance(prev_dict_dry, dict) else None),
        )
        capital_posture = str(capital_snap.get("capital_posture") or "normal_accumulation")

        equity = float(capital_snap.get("current_equity_usdt") or getattr(live_account, "equity", 100.0) or 100.0)
        available = float(capital_snap.get("available_balance_usdt") or getattr(live_account, "balance", equity) or equity)
        max_lev = float(cfg.get("maxLeverage") or 5.0)
        raw_plans = data.get("action_plans") if isinstance(data.get("action_plans"), list) else []

        errors: List[str] = []
        plan_previews: List[Dict[str, Any]] = []

        sv = data.get("strategic_view") if isinstance(data.get("strategic_view"), dict) else {}
        falsif_px = sv.get("falsification_price")
        global_warnings: List[str] = []
        if falsif_px is None or float(falsif_px or 0) <= 0:
            global_warnings.append("未设置战略证伪价 falsification_price：建议填写 4H/1D 破位证伪线，便于极端变盘时自动熔断撤单保护。")

        for idx, rp in enumerate(raw_plans, 1):
            if not isinstance(rp, dict):
                continue
            sym = str(rp.get("symbol") or (symbols[0] if symbols else "")).strip().upper()
            direction = str(rp.get("direction") or "long").strip().lower()
            try:
                ez_lo = float(rp.get("entry_zone_low") or 0)
                ez_hi = float(rp.get("entry_zone_high") or ez_lo)
                if ez_hi < ez_lo:
                    ez_lo, ez_hi = ez_hi, ez_lo
                sl = float(rp.get("stop_loss_price") or 0)
                tp1 = float(rp.get("tp1_price")) if rp.get("tp1_price") not in (None, "") else None
                tp2 = float(rp.get("tp2_price")) if rp.get("tp2_price") not in (None, "") else None
                tp1_ratio = float(rp.get("tp1_close_ratio") or 0.4)
                risk_pct = float(rp.get("risk_pct_equity") or 2.0)
                req_lev = min(max_lev, max(1.0, float(rp.get("requested_leverage") or min(3.0, max_lev))))
            except (TypeError, ValueError) as exc:
                errors.append(f"计划 #{idx} 数值格式无效：{exc}")
                continue

            if not sym:
                errors.append(f"计划 #{idx} 缺少交易对 symbol")
                continue
            if direction not in {"long", "short"}:
                errors.append(f"计划 #{idx} 方向必须为 long 或 short")
                continue
            if ez_lo <= 0 or sl <= 0:
                errors.append(f"计划 #{idx} ({sym}) 入场价与止损价必须大于 0")
                continue

            mid_entry = (ez_lo + ez_hi) / 2.0
            plan_errors: List[str] = []
            plan_warnings: List[str] = []

            if direction == "long":
                if sl >= ez_lo:
                    plan_errors.append(f"做多止损 {sl} 必须低于入场区下沿 {ez_lo}")
                if tp1 is not None and tp1 <= ez_hi:
                    plan_errors.append(f"做多 TP1 ({tp1}) 必须高于入场区上沿 {ez_hi}")
                if tp2 is not None and tp2 <= (tp1 or ez_hi):
                    plan_errors.append(f"做多 TP2 ({tp2}) 必须高于 TP1/入场区")
            else:
                if sl <= ez_hi:
                    plan_errors.append(f"做空止损 {sl} 必须高于入场区上沿 {ez_hi}")
                if tp1 is not None and tp1 >= ez_lo:
                    plan_errors.append(f"做空 TP1 ({tp1}) 必须低于入场区下沿 {ez_lo}")
                if tp2 is not None and tp2 >= (tp1 or ez_lo):
                    plan_errors.append(f"做空 TP2 ({tp2}) 必须低于 TP1/入场区")

            # 防扫损 4H 摆动池 / 1H ATR 安全裕度提示（仅提示不强改人工止损）
            sym_ov = market_overview.get(sym) if isinstance(market_overview, dict) else None
            buffered_sl = _apply_atr_and_swing_stop_buffer(
                stop_loss=sl,
                direction=direction,
                entry_low=ez_lo,
                entry_high=ez_hi,
                symbol_overview=sym_ov,
            )
            if direction == "short" and buffered_sl > sl * 1.001:
                plan_warnings.append(f"防扫损提示：止损 {sl} 偏紧或落入 4H 摆动阻力猎杀区，建议外推至 {round(buffered_sl, 2)}")
            elif direction == "long" and buffered_sl < sl * 0.999:
                plan_warnings.append(f"防扫损提示：止损 {sl} 偏紧或落入 4H 摆动支撑猎杀区，建议外推至 {round(buffered_sl, 2)}")

            sl_dist = abs(mid_entry - sl)
            rr_tp1 = (abs(tp1 - mid_entry) / sl_dist) if (tp1 is not None and sl_dist > 0) else None
            tp_target = tp2 if tp2 is not None else tp1
            rr_tp2 = (abs(tp_target - mid_entry) / sl_dist) if (tp_target is not None and sl_dist > 0) else None
            tp2_move_pct = (abs(tp_target - mid_entry) / mid_entry * 100.0) if (tp_target is not None and mid_entry > 0) else 0.0

            # 三维确定性仓位共振核算（R_final = R_base × M_trend × M_capital）
            directive = evaluate_sniper_3d_sizing(
                direction=direction,
                base_risk_pct=float(rp.get("risk_pct_equity") or base_risk_default),
                max_leverage=max_lev,
                capital_posture=capital_posture,
                declared_alignment=str(rp.get("trend_alignment") or "").strip() or None,
                declared_macro_1d_trend=str(rp.get("macro_1d_trend") or sv.get("bias") or "").strip() or None,
                symbol_overview=sym_ov,
                consecutive_losses=consecutive_losses,
                rr_to_tp2=rr_tp2,
            )
            eff_risk_pct = directive.effective_risk_pct
            eff_lev = min(req_lev, directive.effective_leverage_cap)
            eff_tp1_ratio = max(tp1_ratio, directive.min_tp1_close_ratio)
            if directive.auto_downgraded_from_1d:
                plan_warnings.append(
                    f"1D 均线({directive.macro_1d_trend})与计划方向相反，已自动降级为【{directive.grade_label}】：风险×{directive.trend_multiplier:.2f}、杠杆封顶 {directive.effective_leverage_cap:g}x、TP1 减仓 ≥{int(directive.min_tp1_close_ratio * 100)}%"
                )
            if directive.blocked_reason:
                plan_warnings.append(f"三维风控提醒：{directive.blocked_reason}")

            risk_usdt = equity * (eff_risk_pct / 100.0)
            raw_qty = (risk_usdt / sl_dist) if sl_dist > 0 else 0.0
            notional = raw_qty * mid_entry
            margin_needed = (notional / eff_lev) if eff_lev > 0 else notional
            if available > 0 and margin_needed > available * 0.95:
                scale = (available * 0.95) / margin_needed
                raw_qty *= scale
                notional *= scale
                margin_needed = available * 0.95
                plan_warnings.append(
                    f"按 {eff_risk_pct}% 风险以损定仓需保证金超可用余额，实际执行将受限于可用保证金 {round(margin_needed, 2)} U"
                )
            actual_max_loss = raw_qty * sl_dist

            tp1_profit = (raw_qty * eff_tp1_ratio * abs(tp1 - mid_entry)) if tp1 is not None else 0.0
            rem_ratio = max(0.0, 1.0 - (eff_tp1_ratio if tp1 is not None else 0.0))
            tp2_profit = (raw_qty * rem_ratio * abs(tp2 - mid_entry)) if tp2 is not None else 0.0
            total_target_profit = tp1_profit + tp2_profit

            if rr_tp2 is not None and rr_tp2 >= 2.5 and tp2_move_pct >= 3.5:
                swing_grade = "high_value_4h"
                swing_grade_label = "4H+ 高价值大波段"
            elif rr_tp2 is not None and rr_tp2 >= 1.5:
                swing_grade = "moderate"
                swing_grade_label = "中等波段（建议瞄准 ≥2.5R 4H 目标）"
            else:
                swing_grade = "low_value_short"
                swing_grade_label = "短线窄波段（赔率偏低，不建议主脑出手）"
                plan_warnings.append(f"4H+ 波段价值偏低：当前至 TP2 仅 {round(rr_tp2 or 0, 2)}R / {round(tp2_move_pct, 2)}% 空间，建议优化点位或空仓等待")

            errors.extend(plan_errors)
            plan_previews.append({
                "index": idx,
                "symbol": sym,
                "scenario_name": rp.get("scenario_name") or f"人工计划 #{idx}",
                "direction": direction,
                "mid_entry": round(mid_entry, 6),
                "stop_loss_price": sl,
                "suggested_safe_sl": round(buffered_sl, 6),
                "cancel_if_price": float(rp["cancel_if_price"]) if rp.get("cancel_if_price") not in (None, "") else None,
                "estimated_quantity": round(raw_qty, 6),
                "estimated_notional_usdt": round(notional, 2),
                "estimated_margin_usdt": round(margin_needed, 2),
                "effective_leverage": round(eff_lev, 2),
                "effective_risk_pct": round(eff_risk_pct, 3),
                "effective_tp1_close_ratio": round(eff_tp1_ratio, 2),
                "max_loss_usdt": round(actual_max_loss, 2),
                "tp1_profit_usdt": round(tp1_profit, 2),
                "tp2_profit_usdt": round(tp2_profit, 2),
                "total_target_profit_usdt": round(total_target_profit, 2),
                "rr_tp1": round(rr_tp1, 2) if rr_tp1 is not None else None,
                "rr_tp2": round(rr_tp2, 2) if rr_tp2 is not None else None,
                "tp2_move_pct": round(tp2_move_pct, 2),
                "swing_grade": swing_grade,
                "swing_grade_label": swing_grade_label,
                "sniper_directive": directive.to_dict(),
                "errors": plan_errors,
                "warnings": plan_warnings,
            })

        return True, "预演校验完成", {
            "valid": len(errors) == 0,
            "errors": errors,
            "warnings": global_warnings,
            "accountEquityUsdt": round(equity, 2),
            "availableBalanceUsdt": round(available, 2),
            "plans": plan_previews,
            "parsedPayload": data,
        }

    async def save_manual_playbook(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        *,
        payload: Dict[str, Any],
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """发布人工表单录入 / 外部顶级模型 JSON 导入 / 原地微调的主计划表（自动保护现有在仓计划不丢失）。"""
        ok_dry, msg_dry, dry_res = await self.dry_run_manual_playbook(
            session, agent_id, user_id, payload=payload
        )
        if not ok_dry or dry_res is None:
            return False, msg_dry, None
        if not dry_res.get("valid"):
            first_err = (dry_res.get("errors") or ["主计划参数校验未通过"])[0]
            return False, f"发布失败：{first_err}", None

        data = dry_res["parsedPayload"]
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "Agent 不存在", None

        s = _pb_schemas()
        now_utc = datetime.now(timezone.utc)
        raw_cfg = agent.strategy_config or {}
        cfg = expand_strategy_config(
            raw_cfg,
            interval=str(raw_cfg.get("technicalAnalysisTimeframe") or "1h"),
        )
        trader_cfg = cfg.get("traderConfig") if isinstance(cfg.get("traderConfig"), dict) else {}
        symbols = [str(sym).upper() for sym in (cfg.get("symbols") or []) if sym]
        max_lev = float(cfg.get("maxLeverage") or 5.0)

        _, prev_dict = await self.get_latest_playbook(session, agent_id, user_id)
        prev_pb = s.TradingPlaybook.model_validate(prev_dict) if prev_dict else None

        # 保留现有健康的在仓计划（in_position / tp1_hit），避免发布新计划误丢持仓追踪
        preserve_open = bool(data.get("preserve_open_positions", True))
        preserved_open_plans = (
            [p.model_copy(deep=True) for p in prev_pb.action_plans if p.status in {"in_position", "tp1_hit"}]
            if (prev_pb is not None and preserve_open)
            else []
        )
        open_syms = {p.symbol.upper() for p in preserved_open_plans if p.symbol}

        new_plans: List[Any] = list(preserved_open_plans)
        raw_plans = data.get("action_plans") if isinstance(data.get("action_plans"), list) else []
        preview_by_idx = {
            int(p.get("index")): p
            for p in (dry_res.get("plans") or [])
            if isinstance(p, dict) and p.get("index") is not None
        }
        sniper_mode_on = bool(trader_cfg.get("sniperMode", True))
        for idx, rp in enumerate(raw_plans, 1):
            if not isinstance(rp, dict):
                continue
            sym = str(rp.get("symbol") or (symbols[0] if symbols else "")).strip().upper()
            if not sym:
                continue
            if sym in open_syms and str(rp.get("status") or "watching") in {"watching", "paused"}:
                # 若同标的正有在仓计划，允许导入作为备选计划，但保留原在仓计划不被覆盖
                pass
            ez_lo = float(rp.get("entry_zone_low") or 0)
            ez_hi = float(rp.get("entry_zone_high") or ez_lo)
            if ez_hi < ez_lo:
                ez_lo, ez_hi = ez_hi, ez_lo
            sl = float(rp.get("stop_loss_price") or 0)
            inv = float(rp.get("invalidation_price") or sl)
            tp1 = float(rp["tp1_price"]) if rp.get("tp1_price") not in (None, "") else None
            tp2 = float(rp["tp2_price"]) if rp.get("tp2_price") not in (None, "") else None
            tp3 = float(rp["tp3_price"]) if rp.get("tp3_price") not in (None, "") else None
            cancel_px = (
                float(rp["cancel_if_price"])
                if rp.get("cancel_if_price") not in (None, "") and float(rp.get("cancel_if_price") or 0) > 0
                else None
            )
            direction = "short" if str(rp.get("direction") or "long").lower() == "short" else "long"
            trig_type = str(rp.get("trigger_type") or "pullback_zone").strip().lower()
            if trig_type not in {"pullback_zone", "breakout_above", "breakdown_below"}:
                trig_type = "pullback_zone"
            exp_hours = max(6, min(24 * 30, int(rp.get("expires_hours") or 72)))

            p_prev = preview_by_idx.get(idx) or {}
            s_dir = p_prev.get("sniper_directive") if isinstance(p_prev.get("sniper_directive"), dict) else {}
            eff_risk = float(
                s_dir.get("effective_risk_pct")
                or rp.get("risk_pct_equity")
                or trader_cfg.get("baseRiskPerTradePct")
                or 2.0
            )
            eff_lev_cap = float(s_dir.get("effective_leverage_cap") or max_lev)
            eff_lev = max(1.0, min(max_lev, eff_lev_cap, float(rp.get("requested_leverage") or min(3.0, max_lev))))
            base_tp1_r = float(rp.get("tp1_close_ratio") or trader_cfg.get("defaultTp1CloseRatio") or 0.4)
            eff_tp1_r = max(0.1, min(0.95, max(base_tp1_r, float(s_dir.get("min_tp1_close_ratio") or 0.0))))
            eff_align = str(s_dir.get("trend_alignment") or rp.get("trend_alignment") or "with_macro").strip().lower()
            if eff_align not in {"with_macro", "range_boundary", "counter_macro"}:
                eff_align = "with_macro"
            eff_1d = str(s_dir.get("macro_1d_trend") or rp.get("macro_1d_trend") or "range").strip().lower()
            if eff_1d not in {"bullish", "bearish", "range"}:
                eff_1d = "range"
            eff_mult = (
                round(float(s_dir.get("trend_multiplier") or 1.0) * float(s_dir.get("capital_multiplier") or 1.0), 3)
                if s_dir
                else None
            )

            plan_item = s.ActionPlanItem(
                plan_id=str(rp.get("plan_id") or "").strip() or f"pl_m_{uuid.uuid4().hex[:8]}",
                symbol=sym,
                scenario_group=str(rp.get("scenario_group") or f"{sym}:manual_{idx}"),
                scenario_name=str(rp.get("scenario_name") or f"人工4H+主波段 #{idx}"),
                direction=direction,
                trigger_type=trig_type,
                entry_zone_low=ez_lo,
                entry_zone_high=ez_hi,
                order_type="limit" if (sniper_mode_on and trig_type == "pullback_zone") else "market",
                risk_pct_equity=max(0.2, min(25.0, round(eff_risk, 3))),
                requested_leverage=round(eff_lev, 2),
                stop_loss_price=sl,
                tp1_price=tp1,
                tp1_close_ratio=round(eff_tp1_r, 2),
                move_sl_to_breakeven_on_tp1=bool(rp.get("move_sl_to_breakeven_on_tp1", True)),
                tp2_price=tp2,
                tp2_close_ratio=max(0.1, min(0.9, float(rp.get("tp2_close_ratio") or 0.5))),
                tp3_price=tp3,
                invalidation_price=inv,
                cancel_if_price=cancel_px,
                trend_alignment=eff_align,
                macro_1d_trend=eff_1d,
                sniper_grade=str(s_dir.get("grade_label") or ""),
                applied_risk_multiplier=eff_mult,
                invalidation_reason=str(rp.get("invalidation_reason") or "").strip(),
                thesis=str(rp.get("thesis") or rp.get("rationale") or "人工/顶级模型4H+主波段计划").strip(),
                require_confirmation=False if sniper_mode_on else bool(rp.get("require_confirmation", True)),
                status="watching",
                created_at=now_utc,
                expires_at=now_utc + timedelta(hours=exp_hours),
            )
            new_plans.append(plan_item)

        # 构建战略与战术视图
        raw_sv = data.get("strategic_view") if isinstance(data.get("strategic_view"), dict) else {}
        prev_sv = prev_pb.strategic_view if prev_pb is not None else None
        bias_raw = str(raw_sv.get("bias") or (prev_sv.bias if prev_sv else "neutral")).strip().lower()
        if bias_raw not in {"bullish", "bearish", "neutral"}:
            bias_raw = "neutral"
        strategic_view = s.StrategicHorizonView(
            horizon=str(raw_sv.get("horizon") or "1w-1M"),
            bias=bias_raw,
            macro_narrative=str(raw_sv.get("macro_narrative") or raw_sv.get("report_md") or (prev_sv.macro_narrative if prev_sv else ""))[:1200],
            report_md=str(raw_sv.get("report_md") or (prev_sv.report_md if prev_sv else "")),
            target_range=str(raw_sv.get("target_range") or (prev_sv.target_range if prev_sv else "")),
            key_supports=[float(x) for x in (raw_sv.get("key_supports") or (prev_sv.key_supports if prev_sv else [])) if x],
            key_resistances=[float(x) for x in (raw_sv.get("key_resistances") or (prev_sv.key_resistances if prev_sv else [])) if x],
            falsification_price=(
                float(raw_sv["falsification_price"])
                if raw_sv.get("falsification_price") not in (None, "")
                else (prev_sv.falsification_price if prev_sv else None)
            ),
            falsification_condition=str(
                raw_sv.get("falsification_condition") or (prev_sv.falsification_condition if prev_sv else "")
            ),
            updated_at=now_utc,
            next_review_at=now_utc + timedelta(days=int(trader_cfg.get("strategicReviewDays") or 7)),
        )

        raw_tv = data.get("tactical_view") if isinstance(data.get("tactical_view"), dict) else {}
        regime_raw = str(raw_tv.get("regime") or "trend").strip().lower()
        if regime_raw not in {"trend", "range", "transition"}:
            regime_raw = "trend"
        tactical_view = s.TacticalHorizonView(
            horizon=str(raw_tv.get("horizon") or "4H-3D"),
            regime=regime_raw,
            summary=str(raw_tv.get("summary") or data.get("revision_summary") or "人工4H+主波段作战计划")[:300],
            report_md=str(raw_tv.get("report_md") or ""),
            key_catalysts=[str(x) for x in (raw_tv.get("key_catalysts") or []) if x][:5],
            updated_at=now_utc,
        )

        # 构建唤醒哨兵
        wakeup_triggers: List[Any] = []
        raw_wts = data.get("wakeup_triggers") if isinstance(data.get("wakeup_triggers"), list) else []
        for wt in raw_wts[:6]:
            if not isinstance(wt, dict):
                continue
            wt_sym = str(wt.get("symbol") or (symbols[0] if symbols else "")).strip().upper() or None
            wt_dir = str(wt.get("direction") or "").strip().lower()
            wt_px = float(wt["target_price"]) if wt.get("target_price") not in (None, "") else None
            if wt.get("kind") == "scheduled_time":
                continue
            if wt_sym and wt_dir in {"above", "below"} and wt_px and wt_px > 0:
                wt_purpose = str(wt.get("purpose") or "replan").strip().lower()
                if wt_purpose not in {"replan", "entry_check", "position_guard"}:
                    wt_purpose = "replan"
                wakeup_triggers.append(
                    s.WakeupTrigger(
                        symbol=wt_sym,
                        kind="price_cross",
                        purpose=wt_purpose,
                        direction=wt_dir,
                        target_price=wt_px,
                        label=str(wt.get("label") or f"{wt_sym} 关键价位提醒 {wt_px}")[:80],
                        note=str(wt.get("note") or "")[:200],
                        created_by="human",
                        status="watching",
                        created_at=now_utc,
                        expires_at=now_utc + timedelta(days=7),
                    )
                )

        # 资金分配快照
        equity_val = float(dry_res.get("accountEquityUsdt") or cfg.get("initialCapital") or 100.0)
        avail_val = float(dry_res.get("availableBalanceUsdt") or equity_val)
        cap_plan = (
            prev_pb.capital_plan.model_copy(deep=True)
            if prev_pb is not None
            else s.CapitalAllocationPlan(
                cash_reserve_pct=40.0,
                deployable_margin_usdt=round(avail_val * 0.6, 2),
                max_single_trade_risk_pct=2.0,
                symbol_budgets=[
                    s.SymbolCapitalBudget(symbol=sym, max_margin_usdt=round(avail_val * 0.6, 2), max_risk_pct=2.0)
                    for sym in symbols
                ],
            )
        )

        author_source = str(data.get("author_source") or "manual_form").strip().lower()
        if author_source not in {"manual_form", "manual_json", "manual_edited"}:
            author_source = "manual_form"
        manual_lock = bool(data.get("manual_lock", True))
        breach_policy = str(
            data.get("manual_lock_breach_policy") or trader_cfg.get("manualLockBreachPolicy") or "alert_and_pause"
        ).strip().lower()
        if breach_policy not in {"alert_and_pause", "auto_handover_planner"}:
            breach_policy = "alert_and_pause"

        new_version = (prev_pb.version + 1) if prev_pb is not None else 1
        new_pb = s.TradingPlaybook(
            agent_id=agent_id,
            session_id=_session_id(agent_id),
            version=new_version,
            capital_plan=cap_plan,
            strategic_view=strategic_view,
            tactical_view=tactical_view,
            action_plans=new_plans,
            wakeup_triggers=wakeup_triggers,
            revision_summary=str(data.get("revision_summary") or f"人工发布 4H+ 主作战计划 v{new_version}")[:500],
            trigger_reason="manual_master_playbook_published",
            last_update_scope="strategic",
            author_source=author_source,
            planner_model_name=str(data.get("planner_model_name") or "Manual / External Top Model")[:80],
            manual_lock=manual_lock,
            manual_lock_breach_policy=breach_policy,
            manual_lock_breached_at=None,
            manual_lock_breach_reason=None,
            as_of=now_utc,
            next_tactical_review_at=s.compute_next_tactical_review_at(now_utc, trader_cfg),
            next_strategic_review_at=now_utc + timedelta(days=int(trader_cfg.get("strategicReviewDays") or 7)),
            goal_cooldown_until=prev_pb.goal_cooldown_until if prev_pb else None,
            recent_stop_outs=list(prev_pb.recent_stop_outs[-10:]) if prev_pb else [],
            recent_trade_outcomes=list(prev_pb.recent_trade_outcomes[-10:]) if prev_pb else [],
        )
        await self._persist_playbook(session, new_pb)
        await session.commit()
        lock_tip = "（已锁定保护，AI 不会自动覆盖）" if manual_lock else "（未锁定）"
        return True, f"已发布人工主计划表 v{new_pb.version}{lock_tip}", new_pb.model_dump(mode="json")

    async def update_playbook_lock(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        *,
        manual_lock: bool,
        breach_policy: Optional[str] = None,
        resume_paused_plans: bool = False,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """一键锁定 / 解锁当前生效主计划表，并支持切换证伪熔断处置策略。"""
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "Agent 不存在", None

        res = await session.execute(
            select(TraderPlaybookModel)
            .where(TraderPlaybookModel.session_id == _session_id(agent_id))
            .order_by(desc(TraderPlaybookModel.version), desc(TraderPlaybookModel.created_at))
            .limit(1)
        )
        row = res.scalar_one_or_none()
        if row is None:
            return False, "当前尚无生效作战计划表", None

        pb = _pb_schemas().TradingPlaybook.model_validate(row.playbook_json)
        pb.manual_lock = bool(manual_lock)
        if breach_policy in {"alert_and_pause", "auto_handover_planner"}:
            pb.manual_lock_breach_policy = breach_policy
        if pb.manual_lock:
            pb.manual_lock_breached_at = None
            pb.manual_lock_breach_reason = None
            if resume_paused_plans:
                for p in pb.action_plans:
                    if p.status == "paused":
                        p.status = "watching"
                        p.status_reason = "人工重新锁定并恢复守望"

        row.playbook_json = pb.model_dump(mode="json")
        row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await session.commit()
        msg = "已锁定当前主计划表（常规自动重规划已冻结）" if pb.manual_lock else "已解除主计划锁定（恢复自动巡航重规划）"
        return True, msg, pb.model_dump(mode="json")

    async def apply_plan_action(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        *,
        plan_id: str,
        action: Literal["pause", "resume", "void"],
        reason: str = "",
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "Agent 不存在", None

        res = await session.execute(
            select(TraderPlaybookModel)
            .where(TraderPlaybookModel.session_id == _session_id(agent_id))
            .order_by(desc(TraderPlaybookModel.version), desc(TraderPlaybookModel.created_at))
            .limit(1)
        )
        row = res.scalar_one_or_none()
        if row is None:
            return False, "当前尚无生效作战计划表", None

        pb = _pb_schemas().TradingPlaybook.model_validate(row.playbook_json)
        target = next((p for p in pb.action_plans if p.plan_id == plan_id), None)
        if target is None:
            return False, f"未找到行动计划 {plan_id}", None

        cancel_oid: Optional[str] = None
        if action == "pause" and target.status in {"watching", "order_resting"}:
            cancel_oid = target.resting_order_id if target.status == "order_resting" else None
            target.status = "paused"
            target.resting_order_id = None
            target.status_reason = reason or ("投委会手动暂停并撤销预挂单" if cancel_oid else "投委会手动暂停")
        elif action == "resume" and target.status == "paused":
            target.status = "watching"
            target.status_reason = reason or "投委会手动恢复观察"
        elif action == "void" and target.status in {"watching", "order_resting", "paused", "confirming"}:
            cancel_oid = target.resting_order_id if target.status == "order_resting" else None
            target.status = "voided"
            target.resting_order_id = None
            target.status_reason = reason or ("投委会手动撤销并撤单" if cancel_oid else "投委会手动撤销")
        else:
            return False, f"计划当前状态 {target.status} 不支持执行 {action}", None

        # 若该计划在交易所存在活动预挂单，暂停或撤销时同步撤掉交易所挂单，杜绝僵尸委托
        if cancel_oid and agent.exchange_account_id:
            try:
                from app.v1.services.live_trading_executor import create_live_executor
                from app.v1.services.live_trading_scheduler import get_agent_execution_lock

                lock = get_agent_execution_lock(agent_id)
                async with lock:
                    executor = await create_live_executor(session, agent)
                    await executor.load_runtime_state(session)
                    await executor.adapter.cancel_order(target.symbol, cancel_oid)
                    executor._orders_meta.pop(str(cancel_oid), None)
                    await executor.save_runtime_state(session)
            except Exception as cancel_err:
                logger.warning(f"[PlaybookService] 同步撤销预挂单 {cancel_oid} 失败: {cancel_err}")
                target.status_reason = f"{target.status_reason}（注意：交易所撤单提示 {cancel_err}）"

        row.playbook_json = pb.model_dump(mode="json")
        row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await session.commit()
        return True, "操作成功", pb.model_dump(mode="json")

    async def create_wakeup_trigger(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        *,
        payload: Dict[str, Any],
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "Agent 不存在", None

        from app.v1.services.live_trading_scheduler import get_agent_execution_lock

        lock = get_agent_execution_lock(agent_id)
        async with lock:
            res = await session.execute(
                select(TraderPlaybookModel)
                .where(TraderPlaybookModel.session_id == _session_id(agent_id))
                .order_by(desc(TraderPlaybookModel.version), desc(TraderPlaybookModel.created_at))
                .limit(1)
            )
            row = res.scalar_one_or_none()
            if row is None:
                return False, "当前尚无生效作战计划表，请先点击「战术重估」生成首版计划表", None

            s = _pb_schemas()
            pb = s.TradingPlaybook.model_validate(row.playbook_json)
            now_utc = datetime.now(timezone.utc)

            active_count = sum(1 for wt in pb.wakeup_triggers if wt.status in {"watching", "armed"})
            if active_count >= 12:
                return False, "当前活跃唤醒哨兵已达上限（12 条），请先取消不需要的哨兵", None

            cfg_symbols = [
                str(sym).strip().upper()
                for sym in ((agent.strategy_config or {}).get("symbols") or [])
                if str(sym).strip()
            ]
            raw_sym = str(payload.get("symbol") or "").strip().upper() or None
            if raw_sym and cfg_symbols and raw_sym not in cfg_symbols:
                compact_raw = raw_sym.replace("/", "").replace("-", "")
                matched = next(
                    (cs for cs in cfg_symbols if cs.replace("/", "").replace("-", "") == compact_raw),
                    None,
                )
                if matched:
                    raw_sym = matched
            if not raw_sym and payload.get("kind") != "scheduled_time" and len(cfg_symbols) == 1:
                raw_sym = cfg_symbols[0]

            wake_at_dt: Optional[datetime] = None
            raw_wake = payload.get("wake_at")
            if isinstance(raw_wake, datetime):
                wake_at_dt = _aware_utc(raw_wake)
            elif isinstance(raw_wake, str) and raw_wake.strip():
                try:
                    wake_at_dt = _aware_utc(datetime.fromisoformat(raw_wake.strip().replace("Z", "+00:00")))
                except ValueError:
                    return False, "定时唤醒时间格式无效", None
            if wake_at_dt is None and payload.get("wake_after_minutes") is not None:
                try:
                    mins = max(1, min(72 * 60, int(float(payload["wake_after_minutes"]))))
                    wake_at_dt = now_utc + timedelta(minutes=mins)
                except (TypeError, ValueError):
                    return False, "倒计时分钟数无效", None

            try:
                exp_hours = max(1, min(24 * 14, int(payload.get("expires_hours") or 24)))
            except (TypeError, ValueError):
                exp_hours = 24
            expires_at = now_utc + timedelta(hours=exp_hours)
            if wake_at_dt is not None and expires_at <= wake_at_dt:
                expires_at = wake_at_dt + timedelta(hours=2)

            try:
                new_trigger = s.WakeupTrigger(
                    symbol=raw_sym,
                    kind=str(payload.get("kind") or "").strip().lower(),
                    purpose=str(payload.get("purpose") or "replan").strip().lower(),
                    label=str(payload.get("label") or "").strip()[:120],
                    note=str(payload.get("note") or "").strip()[:300],
                    direction=(str(payload.get("direction")).strip().lower() if payload.get("direction") else None),
                    target_price=payload.get("target_price"),
                    timeframe=(str(payload.get("timeframe")).strip().lower() if payload.get("timeframe") else None),
                    consecutive_bars=int(payload.get("consecutive_bars") or 1),
                    break_direction=(
                        str(payload.get("break_direction")).strip().lower()
                        if payload.get("break_direction")
                        else None
                    ),
                    break_level=payload.get("break_level"),
                    retest_zone_low=payload.get("retest_zone_low"),
                    retest_zone_high=payload.get("retest_zone_high"),
                    require_break_close=bool(payload.get("require_break_close", False)),
                    invalidation_price=payload.get("invalidation_price"),
                    wake_at=wake_at_dt,
                    linked_plan_id=(str(payload.get("linked_plan_id")).strip() if payload.get("linked_plan_id") else None),
                    source="human",
                    status="watching",
                    one_shot=bool(payload.get("one_shot", True)),
                    cooldown_minutes=max(5, min(1440, int(payload.get("cooldown_minutes") or 30))),
                    created_at=now_utc,
                    expires_at=expires_at,
                )
            except Exception as exc:
                return False, f"唤醒哨兵参数校验失败：{exc}", None

            pb.wakeup_triggers.insert(0, new_trigger)
            row.playbook_json = pb.model_dump(mode="json")
            row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
            await session.commit()
            return True, f"已创建唤醒哨兵：{new_trigger.label}", pb.model_dump(mode="json")

    async def cancel_wakeup_trigger(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        *,
        trigger_id: str,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "Agent 不存在", None

        from app.v1.services.live_trading_scheduler import get_agent_execution_lock

        lock = get_agent_execution_lock(agent_id)
        async with lock:
            res = await session.execute(
                select(TraderPlaybookModel)
                .where(TraderPlaybookModel.session_id == _session_id(agent_id))
                .order_by(desc(TraderPlaybookModel.version), desc(TraderPlaybookModel.created_at))
                .limit(1)
            )
            row = res.scalar_one_or_none()
            if row is None:
                return False, "当前尚无生效作战计划表", None

            pb = _pb_schemas().TradingPlaybook.model_validate(row.playbook_json)
            target = next((wt for wt in pb.wakeup_triggers if wt.trigger_id == trigger_id), None)
            if target is None:
                return False, f"未找到唤醒哨兵 {trigger_id}", None
            if target.status in {"watching", "armed"}:
                target.status = "cancelled"
                target.triggered_reason = "投委会手动取消"
            else:
                pb.wakeup_triggers = [wt for wt in pb.wakeup_triggers if wt.trigger_id != trigger_id]

            row.playbook_json = pb.model_dump(mode="json")
            row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
            await session.commit()
            return True, "已取消唤醒哨兵", pb.model_dump(mode="json")

    async def list_directives(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        only_active: bool = False,
    ) -> Tuple[bool, List[Dict[str, Any]]]:
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, []
        items = await self._load_directives(session, agent_id, only_active=only_active)
        return True, [item.model_dump(mode="json") for item in items]

    async def create_directive(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        *,
        content: str,
        scope: Literal["global", "symbol"] = "global",
        symbol: Optional[str] = None,
        expires_at: Optional[datetime] = None,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "Agent 不存在", None
        clean_content = str(content or "").strip()
        if not clean_content:
            return False, "指令内容不能为空", None

        directive = _pb_schemas().CommitteeDirective(
            agent_id=agent_id,
            content=clean_content,
            scope="symbol" if scope == "symbol" else "global",
            symbol=str(symbol).strip().upper() if (scope == "symbol" and symbol) else None,
            active=True,
            expires_at=_aware_utc(expires_at),
        )
        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        session.add(
            TraderDirectiveModel(
                directive_id=directive.directive_id,
                agent_id=agent_id,
                content=directive.content,
                scope=directive.scope,
                symbol=directive.symbol,
                active=True,
                expires_at=_naive_utc(directive.expires_at),
                created_at=now_naive,
            )
        )
        await session.commit()
        return True, "投委会指令已生效", directive.model_dump(mode="json")

    async def delete_directive(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        directive_id: str,
    ) -> Tuple[bool, str]:
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "Agent 不存在"
        res = await session.execute(
            select(TraderDirectiveModel).where(
                TraderDirectiveModel.agent_id == agent_id,
                TraderDirectiveModel.directive_id == directive_id,
            )
        )
        row = res.scalar_one_or_none()
        if row is None:
            return False, "指令不存在"
        await session.delete(row)
        await session.commit()
        return True, "指令已删除"

    async def list_post_mortems(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        limit: int = 30,
    ) -> Tuple[bool, List[Dict[str, Any]]]:
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, []
        res = await session.execute(
            select(TraderPostMortemModel)
            .where(TraderPostMortemModel.agent_id == agent_id)
            .order_by(desc(TraderPostMortemModel.created_at))
            .limit(max(1, min(100, int(limit))))
        )
        s = _pb_schemas()
        items = [
            s.TradePostMortem.model_validate(r.review_json).model_dump(mode="json")
            for r in res.scalars().all()
        ]
        return True, items

    async def reconcile_post_mortems(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """按 OKX 真实历史仓位（positions-history）一键校准已生成复盘的盈亏、收益率、出入场价与持仓时长。"""
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "Agent 不存在", {"updated": 0, "total": 0}
        if not agent.exchange_account_id:
            return False, "Agent 未绑定交易所账户，无法对账校准", {"updated": 0, "total": 0}

        from datetime import timedelta
        from app.v1.services.live_trading_executor import create_live_executor
        from trader.playbook.coordinator import match_exchange_closed_position

        res = await session.execute(
            select(TraderPostMortemModel)
            .where(TraderPostMortemModel.agent_id == agent_id)
            .order_by(desc(TraderPostMortemModel.created_at))
            .limit(100)
        )
        rows = list(res.scalars().all())
        if not rows:
            return True, "暂无需要校准的复盘记录", {"updated": 0, "total": 0}

        executor = await create_live_executor(session, agent, allow_read_only=True)
        okx_rows = await executor.adapter.get_positions_history(symbol=None, limit=100)
        if not okx_rows:
            return True, "交易所暂无历史仓位记录", {"updated": 0, "total": len(rows)}

        s = _pb_schemas()
        used_pos_ids: List[str] = []
        updated_count = 0

        for db_row in rows:
            try:
                pm = s.TradePostMortem.model_validate(db_row.review_json)
            except Exception:
                continue

            ref_created = _aware_utc(pm.created_at) or _aware_utc(db_row.created_at)
            est_entry_time = (
                ref_created - timedelta(hours=float(pm.holding_hours))
                if (ref_created is not None and pm.holding_hours and pm.holding_hours > 0)
                else None
            )
            matched = match_exchange_closed_position(
                okx_rows,
                symbol=pm.symbol,
                side=pm.side,
                entry_price=pm.actual_entry or pm.planned_entry,
                entry_time=est_entry_time,
                closed_before=ref_created,
                exclude_pos_ids=used_pos_ids,
            )
            if not matched:
                continue
            dedup_key = str(matched.get("match_key") or matched.get("pos_id") or "")
            if dedup_key:
                used_pos_ids.append(dedup_key)

            new_entry = float(matched.get("open_avg_price") or pm.actual_entry or 0.0)
            new_exit = float(matched.get("exit_price") or pm.exit_price or 0.0)
            new_pnl = round(float(matched.get("realized_pnl") or 0.0), 4)
            new_ret = (
                round(float(matched["return_pct"]), 2)
                if matched.get("return_pct") is not None
                else pm.return_pct
            )
            new_hold = (
                round(float(matched["holding_hours"]), 2)
                if matched.get("holding_hours") is not None
                else pm.holding_hours
            )
            new_outcome = "win" if new_pnl > 1e-6 else ("loss" if new_pnl < -1e-6 else "breakeven")
            new_created = matched.get("closed_at") if isinstance(matched.get("closed_at"), datetime) else pm.created_at

            if new_entry > 0:
                pm.actual_entry = new_entry
            if new_exit > 0:
                pm.exit_price = new_exit
            pm.realized_pnl = new_pnl
            pm.return_pct = new_ret
            pm.holding_hours = new_hold
            pm.outcome = new_outcome  # type: ignore[assignment]
            pm.created_at = new_created

            db_row.realized_pnl = new_pnl
            db_row.outcome = new_outcome
            db_row.created_at = _naive_utc(new_created) or db_row.created_at
            db_row.review_json = pm.model_dump(mode="json")
            updated_count += 1

        await session.commit()
        return True, f"已按交易所真实历史仓位校准 {updated_count}/{len(rows)} 条复盘记录", {
            "updated": updated_count,
            "total": len(rows),
        }

    async def list_lessons(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
    ) -> Tuple[bool, List[Dict[str, Any]]]:
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, []
        items = await self._load_lessons(session, agent_id, only_enabled=False)
        return True, [item.model_dump(mode="json") for item in items]

    async def create_lesson(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        *,
        title: str,
        rule_text: str,
        category: str = "risk",
        pinned: bool = True,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "Agent 不存在", None
        clean_title = str(title or "").strip()[:180]
        clean_rule = str(rule_text or "").strip()
        if not clean_title or not clean_rule:
            return False, "标题和纪律内容不能为空", None
        valid_cat = category if category in {"entry", "exit", "risk", "regime", "sizing", "psychology", "capital"} else "risk"
        lesson = _pb_schemas().TraderLesson(
            agent_id=agent_id,
            title=clean_title,
            rule_text=clean_rule,
            category=valid_cat,  # type: ignore[arg-type]
            confidence=1.0,
            evidence_count=1,
            pinned=bool(pinned),
            enabled=True,
            source="human",
        )
        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        session.add(
            TraderLessonModel(
                lesson_id=lesson.lesson_id,
                agent_id=agent_id,
                title=lesson.title,
                rule_text=lesson.rule_text,
                category=lesson.category,
                confidence=lesson.confidence,
                evidence_count=lesson.evidence_count,
                pinned=lesson.pinned,
                enabled=lesson.enabled,
                source="human",
                created_at=now_naive,
                updated_at=now_naive,
            )
        )
        await session.commit()
        return True, "纪律规则已添加", lesson.model_dump(mode="json")

    async def update_lesson(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        lesson_id: str,
        updates: Dict[str, Any],
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "Agent 不存在", None
        res = await session.execute(
            select(TraderLessonModel).where(
                TraderLessonModel.agent_id == agent_id,
                TraderLessonModel.lesson_id == lesson_id,
            )
        )
        row = res.scalar_one_or_none()
        if row is None:
            return False, "经验规则不存在", None

        if "title" in updates and str(updates["title"] or "").strip():
            row.title = str(updates["title"]).strip()[:180]
        if "rule_text" in updates and str(updates["rule_text"] or "").strip():
            row.rule_text = str(updates["rule_text"]).strip()
        if "category" in updates and updates["category"] in {"entry", "exit", "risk", "regime", "sizing", "psychology", "capital"}:
            row.category = str(updates["category"])
        if "pinned" in updates and updates["pinned"] is not None:
            row.pinned = bool(updates["pinned"])
        if "enabled" in updates and updates["enabled"] is not None:
            row.enabled = bool(updates["enabled"])
        row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await session.commit()

        lesson = _pb_schemas().TraderLesson(
            lesson_id=row.lesson_id,
            agent_id=row.agent_id,
            title=row.title,
            rule_text=row.rule_text,
            category=row.category,
            confidence=float(row.confidence),
            evidence_count=int(row.evidence_count),
            pinned=bool(row.pinned),
            enabled=bool(row.enabled),
            source=row.source,
            created_at=_aware_utc(row.created_at) or datetime.now(timezone.utc),
            updated_at=_aware_utc(row.updated_at) or datetime.now(timezone.utc),
        )
        return True, "经验规则已更新", lesson.model_dump(mode="json")

    async def delete_lesson(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        lesson_id: str,
    ) -> Tuple[bool, str]:
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "Agent 不存在"
        res = await session.execute(
            select(TraderLessonModel).where(
                TraderLessonModel.agent_id == agent_id,
                TraderLessonModel.lesson_id == lesson_id,
            )
        )
        row = res.scalar_one_or_none()
        if row is None:
            return False, "经验规则不存在"
        await session.delete(row)
        await session.commit()
        return True, "经验规则已删除"

    async def _load_directives(
        self,
        session: AsyncSession,
        agent_id: str,
        *,
        only_active: bool,
    ) -> List[CommitteeDirective]:
        stmt = select(TraderDirectiveModel).where(TraderDirectiveModel.agent_id == agent_id)
        if only_active:
            stmt = stmt.where(TraderDirectiveModel.active.is_(True))
        stmt = stmt.order_by(desc(TraderDirectiveModel.created_at))
        rows = (await session.execute(stmt)).scalars().all()
        now = datetime.now(timezone.utc)
        s = _pb_schemas()
        out: List[Any] = []
        for r in rows:
            exp = _aware_utc(r.expires_at)
            if only_active and exp is not None and exp <= now:
                continue
            out.append(
                s.CommitteeDirective(
                    directive_id=r.directive_id,
                    agent_id=r.agent_id,
                    content=r.content,
                    scope=r.scope,
                    symbol=r.symbol,
                    active=bool(r.active),
                    expires_at=exp,
                    created_at=_aware_utc(r.created_at) or now,
                )
            )
        return out

    async def _load_lessons(
        self,
        session: AsyncSession,
        agent_id: str,
        *,
        only_enabled: bool,
    ) -> List[TraderLesson]:
        stmt = select(TraderLessonModel).where(TraderLessonModel.agent_id == agent_id)
        if only_enabled:
            stmt = stmt.where(TraderLessonModel.enabled.is_(True))
        stmt = stmt.order_by(
            desc(TraderLessonModel.pinned),
            desc(TraderLessonModel.confidence),
            desc(TraderLessonModel.evidence_count),
        )
        rows = (await session.execute(stmt)).scalars().all()
        now = datetime.now(timezone.utc)
        s = _pb_schemas()
        return [
            s.TraderLesson(
                lesson_id=r.lesson_id,
                agent_id=r.agent_id,
                title=r.title,
                rule_text=r.rule_text,
                category=r.category,
                confidence=float(r.confidence),
                evidence_count=int(r.evidence_count),
                pinned=bool(r.pinned),
                enabled=bool(r.enabled),
                source=r.source,
                created_at=_aware_utc(r.created_at) or now,
                updated_at=_aware_utc(r.updated_at) or now,
            )
            for r in rows
        ]

    @staticmethod
    async def _persist_playbook(session: AsyncSession, playbook: TradingPlaybook) -> None:
        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        session.add(
            TraderPlaybookModel(
                playbook_id=playbook.playbook_id,
                agent_id=playbook.agent_id,
                session_id=playbook.session_id,
                version=playbook.version,
                trigger_reason=playbook.trigger_reason[:120],
                revision_summary=playbook.revision_summary[:2000],
                capital_posture=playbook.capital_plan.capital_posture,
                playbook_json=playbook.model_dump(mode="json"),
                as_of=_naive_utc(playbook.as_of) or now_naive,
                next_tactical_review_at=_naive_utc(playbook.next_tactical_review_at),
                next_strategic_review_at=_naive_utc(playbook.next_strategic_review_at),
                created_at=now_naive,
                updated_at=now_naive,
            )
        )


_playbook_service_singleton = PlaybookService()


def get_playbook_service() -> PlaybookService:
    return _playbook_service_singleton
