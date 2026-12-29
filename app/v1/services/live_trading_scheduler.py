#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
实盘交易调度器

负责管理多个 Agent 的实盘交易循环，包括：
- 定时触发决策（按 Agent 粒度并发执行，同 Agent 互斥加锁）
- 管理 Agent 生命周期与配置热更新（killSwitch / executionMode / 策略参数）
- 全链路统一 UTC 时间戳
- 处理异常和重试冷却
"""
from __future__ import annotations

import asyncio
import hashlib
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple

from loguru import logger
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_applications.service_agents.trading_decision_agent import TradingDecisionAgent
from app.v1.crud.trading_agent_crud import (
    get_trading_agent_by_id,
    get_trading_agents,
)
from app.v1.schemas.trading_agent_schema import expand_strategy_config
from app.v1.services.live_trading_executor import (
    LiveTradingExecutor,
    create_live_executor,
)
from app.v1.services.managed_llm_service import build_decision_llm
from app.v1.services.trading_analysis_context_service import build_trading_analysis_context
from core.infrastructure.database.async_database import (
    dispose_engine_safely,
    is_db_disconnect_error,
    is_db_lock_timeout_error,
)
from decision.rule_context_builder import build_rule_decision_context
from decision.types import resolve_decision_mode
from lib.okx.okx_base import close_okx_http_clients, get_okx_transport_health
from models.inner_models.trading_agent_model import TradingAgentModel, TradingAgentStatus
from trader.event_store import SqlTraderEventStore
from trader.state_store import SqlTraderStateStore
from trader.wakeup_gate import WakeupGateConfig, evaluate_wakeup


_AGENT_EXECUTION_LOCKS: Dict[str, asyncio.Lock] = {}


def get_agent_execution_lock(agent_id: str) -> asyncio.Lock:
    """返回指定 Agent 的全局协程执行锁（定时调度与手动触发共用，防止并发重复下单）。"""
    lock = _AGENT_EXECUTION_LOCKS.get(agent_id)
    if lock is None:
        lock = asyncio.Lock()
        _AGENT_EXECUTION_LOCKS[agent_id] = lock
    return lock


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class AgentState(str, Enum):
    """Agent 运行状态"""
    IDLE = "idle"
    RUNNING = "running"
    ERROR = "error"
    COOLDOWN = "cooldown"


class LiveAgentRunner:
    """单个 Agent 的实盘运行器"""

    DEFAULT_DECISION_INTERVAL = 900  # 默认决策间隔 15 分钟
    MAX_CONSECUTIVE_ERRORS = 5
    ERROR_COOLDOWN_SECONDS = 300  # 错误后冷却 5 分钟

    def __init__(
        self,
        agent: TradingAgentModel,
        executor: LiveTradingExecutor,
        decision_agent: TradingDecisionAgent,
        decision_interval: Optional[int] = None,
        playbook_coordinator: Optional[Any] = None,
    ):
        self.agent = agent
        self.executor = executor
        self.decision_agent = decision_agent
        self.decision_interval = decision_interval or self.DEFAULT_DECISION_INTERVAL
        self.playbook_coordinator = playbook_coordinator

        self.state = AgentState.IDLE
        self.last_decision_time: Optional[datetime] = None
        self.last_success_time: Optional[datetime] = None
        self.last_tick_duration_ms: Optional[float] = None
        self.next_decision_time: Optional[datetime] = None
        self.consecutive_errors = 0
        self.last_error: Optional[str] = None
        self.cooldown_until: Optional[datetime] = None

        # 事件驱动零 Token 预筛选网关状态
        self.last_llm_time: Optional[datetime] = None
        self.last_llm_prices: Dict[str, Decimal] = {}
        self.last_position_count: int = 0
        self.last_pending_order_count: int = 0
        self.last_news_marker: Optional[str] = None
        self.skipped_ticks_count: int = 0
        self.last_skip_reason: Optional[str] = None
        self.last_wakeup_trigger: Optional[str] = None

        # 计划驱动 CIO 状态摘要
        self.playbook_version: Optional[int] = None
        self.capital_posture: Optional[str] = None
        self.watching_plans_count: int = 0
        self.in_position_plans_count: int = 0
        self.last_playbook_summary: Optional[str] = None
        self.last_kline_fetch_at: Optional[datetime] = None
        self._cached_klines: Dict[str, List[Any]] = {}
        self._cached_multi_tf_klines: Dict[str, Dict[str, List[Any]]] = {}

    @property
    def agent_id(self) -> str:
        return self.agent.id

    @property
    def symbols(self) -> List[str]:
        cfg = self.agent.strategy_config or {}
        return list(cfg.get("symbols") or [])

    def is_ready_for_decision(self) -> bool:
        """判断是否可以进行决策（统一 UTC 比较）"""
        now = _utc_now()
        if self.state == AgentState.RUNNING:
            return False
        if self.state == AgentState.COOLDOWN:
            if self.cooldown_until and now >= self.cooldown_until:
                self.state = AgentState.IDLE
                self.cooldown_until = None
            else:
                return False

        if self.next_decision_time is None:
            return True

        return now >= self.next_decision_time

    def record_decision(
        self,
        success: bool,
        error: Optional[str] = None,
        requested_next_review: Optional[datetime] = None,
    ) -> None:
        """记录决策结果（统一 UTC 时间戳）"""
        now = _utc_now()
        self.last_decision_time = now
        if requested_next_review is not None:
            if requested_next_review.tzinfo is None:
                requested_next_review = requested_next_review.replace(tzinfo=timezone.utc)
            else:
                requested_next_review = requested_next_review.astimezone(timezone.utc)

        self.next_decision_time = (
            requested_next_review
            if requested_next_review and requested_next_review > now
            else now + timedelta(seconds=self.decision_interval)
        )

        if success:
            self.consecutive_errors = 0
            self.last_error = None
            self.last_success_time = now
            self.state = AgentState.IDLE
        else:
            self.consecutive_errors += 1
            self.last_error = error

            if self.consecutive_errors >= self.MAX_CONSECUTIVE_ERRORS:
                self.state = AgentState.COOLDOWN
                self.cooldown_until = now + timedelta(seconds=self.ERROR_COOLDOWN_SECONDS)
                logger.warning(
                    f"[LiveAgentRunner] Agent {self.agent_id} 连续错误 {self.consecutive_errors} 次，"
                    f"进入冷却期至 {self.cooldown_until.isoformat()} | 最近错误: {self.last_error or '未知原因'}"
                )
            else:
                self.state = AgentState.ERROR
                logger.warning(
                    f"[LiveAgentRunner] Agent {self.agent_id} 本轮执行失败 "
                    f"({self.consecutive_errors}/{self.MAX_CONSECUTIVE_ERRORS}): {self.last_error or '未知原因'}"
                )

    def get_status(self) -> Dict[str, Any]:
        """获取运行状态"""
        return {
            "agent_id": self.agent_id,
            "state": self.state.value,
            "last_decision_time": self.last_decision_time.isoformat() if self.last_decision_time else None,
            "last_success_time": self.last_success_time.isoformat() if self.last_success_time else None,
            "last_tick_duration_ms": self.last_tick_duration_ms,
            "next_decision_time": self.next_decision_time.isoformat() if self.next_decision_time else None,
            "consecutive_errors": self.consecutive_errors,
            "last_error": self.last_error,
            "cooldown_until": self.cooldown_until.isoformat() if self.cooldown_until else None,
            "skipped_ticks_count": self.skipped_ticks_count,
            "last_skip_reason": self.last_skip_reason,
            "last_wakeup_trigger": self.last_wakeup_trigger,
            "last_llm_time": self.last_llm_time.isoformat() if self.last_llm_time else None,
            "playbook_mode": self.playbook_coordinator is not None,
            "playbook_version": self.playbook_version,
            "capital_posture": self.capital_posture,
            "watching_plans_count": self.watching_plans_count,
            "in_position_plans_count": self.in_position_plans_count,
            "last_playbook_summary": self.last_playbook_summary,
            "is_sandbox": bool(getattr(self.executor, "is_sandbox", True)),
            "environment": "sandbox" if bool(getattr(self.executor, "is_sandbox", True)) else "live",
        }


class LiveTradingScheduler:
    """实盘交易调度器"""

    SCAN_INTERVAL = 10  # 扫描间隔（秒）
    PROFIT_RECORD_INTERVAL = 3600  # 收益记录间隔（秒）
    MAX_CONCURRENT_AGENTS = 5
    DEFAULT_TICK_WATCHDOG_SECONDS = 210  # 单 Agent 单轮硬看门狗超时（秒），防止单个慢请求永久卡死锁

    def __init__(
        self,
        db_session_factory,
        is_sandbox: bool = True,
    ):
        self.db_session_factory = db_session_factory
        self.is_sandbox = bool(is_sandbox)

        self._runners: Dict[str, LiveAgentRunner] = {}
        self._agent_tasks: Dict[str, asyncio.Task] = {}
        self._running = False
        self._main_task: Optional[asyncio.Task] = None
        self._profit_task: Optional[asyncio.Task] = None
        self._semaphore = asyncio.Semaphore(self.MAX_CONCURRENT_AGENTS)

        logger.info(f"[LiveTradingScheduler] 初始化: sandbox={self.is_sandbox}")

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def active_agents(self) -> Set[str]:
        return set(self._runners.keys())

    async def start(self) -> None:
        """启动调度器"""
        if self._running:
            logger.warning("[LiveTradingScheduler] 调度器已在运行中")
            return

        self._running = True
        self._main_task = asyncio.create_task(self._main_loop())
        self._profit_task = asyncio.create_task(self._profit_record_loop())
        logger.info("[LiveTradingScheduler] 调度器已启动")

    async def stop(self) -> None:
        """停止调度器"""
        if not self._running:
            return

        self._running = False
        pending_tasks: List[asyncio.Task] = [
            t for t in (self._main_task, self._profit_task, *self._agent_tasks.values())
            if t is not None and not t.done()
        ]
        for task in pending_tasks:
            task.cancel()
        for task in pending_tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass

        self._agent_tasks.clear()
        self._runners.clear()
        await close_okx_http_clients()
        logger.info("[LiveTradingScheduler] 调度器已停止")

    async def add_agent(self, agent_id: str, *, force_reload: bool = False) -> bool:
        """添加或热重载 Agent 到调度器。"""
        if agent_id in self._runners and not force_reload:
            logger.info(f"[LiveTradingScheduler] Agent {agent_id} 已在调度器中")
            return True

        async with self.db_session_factory() as session:
            agent = await get_trading_agent_by_id(session, agent_id)
            if not agent:
                logger.error(f"[LiveTradingScheduler] Agent {agent_id} 不存在")
                return False

            if agent.status != TradingAgentStatus.RUNNING:
                logger.warning(f"[LiveTradingScheduler] Agent {agent_id} 状态不是 RUNNING")
                return False

            try:
                expanded_cfg = self._expanded_strategy_config(agent.strategy_config or {})
                agent.strategy_config = expanded_cfg

                executor = await create_live_executor(session, agent, self.is_sandbox)
                decision_agent = await self._create_decision_agent(session, agent, expanded_cfg)
                planner_llm_inst = getattr(decision_agent, "llm", None)
                executor_llm_inst = planner_llm_inst
                planner_model_name = expanded_cfg.get("_managedDecisionLlmModelName")
                executor_model_name = planner_model_name
                if resolve_decision_mode(expanded_cfg) == "trader":
                    try:
                        from app.v1.services.managed_llm_service import build_playbook_llm_pair

                        p_llm, e_llm, pair_meta = await build_playbook_llm_pair(
                            session,
                            expanded_cfg,
                            agent_llm_model_id=agent.llm_model_id,
                        )
                        if p_llm is not None:
                            planner_llm_inst = p_llm
                            executor_llm_inst = e_llm or p_llm
                            planner_model_name = pair_meta.get("planner_model_name")
                            executor_model_name = pair_meta.get("executor_model_name")
                    except Exception as pair_exc:
                        logger.warning(f"[LiveTradingScheduler] 构造双脑 Playbook LLM 失败，回退单模型: {pair_exc}")
                playbook_coordinator = self._create_playbook_coordinator(
                    agent=agent,
                    expanded_cfg=expanded_cfg,
                    llm=executor_llm_inst,
                    planner_llm=planner_llm_inst,
                    planner_model_name=planner_model_name,
                    executor_model_name=executor_model_name,
                    executor=executor,
                )
                interval = self._get_decision_interval(expanded_cfg)

                previous = self._runners.get(agent_id)
                runner = LiveAgentRunner(
                    agent=agent,
                    executor=executor,
                    decision_agent=decision_agent,
                    decision_interval=interval,
                    playbook_coordinator=playbook_coordinator,
                )
                if previous is not None and force_reload:
                    runner.last_decision_time = previous.last_decision_time
                    runner.next_decision_time = previous.next_decision_time
                    runner.last_llm_time = previous.last_llm_time
                    runner.last_llm_prices = dict(previous.last_llm_prices)
                    runner.last_position_count = previous.last_position_count
                    runner.last_pending_order_count = previous.last_pending_order_count
                    runner.last_news_marker = previous.last_news_marker
                    runner.skipped_ticks_count = previous.skipped_ticks_count
                    runner.last_skip_reason = previous.last_skip_reason
                    runner.last_wakeup_trigger = previous.last_wakeup_trigger
                    runner.playbook_version = previous.playbook_version
                    runner.capital_posture = previous.capital_posture
                    runner.watching_plans_count = previous.watching_plans_count
                    runner.in_position_plans_count = previous.in_position_plans_count
                    runner.last_playbook_summary = previous.last_playbook_summary
                    runner.last_kline_fetch_at = previous.last_kline_fetch_at
                    runner._cached_klines = dict(previous._cached_klines)
                    runner._cached_multi_tf_klines = dict(previous._cached_multi_tf_klines)

                self._runners[agent_id] = runner
                action_label = "已热重载" if force_reload else "已添加到调度器"
                logger.info(f"[LiveTradingScheduler] Agent {agent_id} {action_label}")
                return True
            except Exception as exc:
                logger.error(f"[LiveTradingScheduler] 添加/重载 Agent {agent_id} 失败: {exc}")
                return False

    async def reload_agent(self, agent_id: str) -> bool:
        """热更新正在调度器中运行的 Agent（刷新策略配置、killSwitch、executionMode 与模型）。"""
        if agent_id not in self._runners:
            return False
        lock = get_agent_execution_lock(agent_id)
        async with lock:
            return await self.add_agent(agent_id, force_reload=True)

    async def reload_agents_for_exchange_account(self, exchange_account_id: str) -> int:
        """当交易所账号的环境（实盘/模拟盘）或密钥更新时，热重载所有绑定该账号的运行中 Agent。"""
        target_ids = [
            agent_id
            for agent_id, runner in list(self._runners.items())
            if getattr(runner.agent, "exchange_account_id", None) == exchange_account_id
            or getattr(runner.executor.exchange_account, "id", None) == exchange_account_id
        ]
        reloaded = 0
        for agent_id in target_ids:
            if await self.reload_agent(agent_id):
                reloaded += 1
        return reloaded

    async def remove_agent(self, agent_id: str) -> bool:
        """从调度器移除 Agent"""
        if agent_id not in self._runners:
            return True
        self._runners.pop(agent_id, None)
        logger.info(f"[LiveTradingScheduler] Agent {agent_id} 已从调度器移除")
        return True

    def get_agent_status(self, agent_id: str) -> Optional[Dict[str, Any]]:
        runner = self._runners.get(agent_id)
        return runner.get_status() if runner else None

    def get_all_status(self) -> Dict[str, Any]:
        return {
            "is_running": self._running,
            "is_sandbox": self.is_sandbox,
            "active_agents": list(self._runners.keys()),
            "agents": {
                agent_id: runner.get_status()
                for agent_id, runner in self._runners.items()
            },
        }

    async def _main_loop(self) -> None:
        logger.info("[LiveTradingScheduler] 主循环启动")
        while self._running:
            try:
                await self._sync_running_agents()
                await self._process_decisions()
                await asyncio.sleep(self.SCAN_INTERVAL)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                if is_db_disconnect_error(exc):
                    logger.warning(f"[LiveTradingScheduler] 主循环检测到数据库连接断开，正在重建连接池: {exc}")
                    await dispose_engine_safely(self.db_session_factory)
                else:
                    logger.error(f"[LiveTradingScheduler] 主循环异常: {exc}")
                await asyncio.sleep(self.SCAN_INTERVAL)
        logger.info("[LiveTradingScheduler] 主循环结束")

    async def _profit_record_loop(self) -> None:
        logger.info("[LiveTradingScheduler] 收益记录循环启动")
        while self._running:
            try:
                await asyncio.sleep(self.PROFIT_RECORD_INTERVAL)
                await self._record_all_profits()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                if is_db_disconnect_error(exc):
                    logger.warning(f"[LiveTradingScheduler] 收益记录循环检测到数据库连接断开，正在重建连接池: {exc}")
                    await dispose_engine_safely(self.db_session_factory)
                else:
                    logger.error(f"[LiveTradingScheduler] 收益记录循环异常: {exc}")

    async def _sync_running_agents(self) -> None:
        """同步数据库中所有用户处于 RUNNING 状态的 Agent（user_id=None 表示全量用户）。"""
        for attempt in range(2):
            try:
                async with self.db_session_factory() as session:
                    agents = await get_trading_agents(
                        session=session,
                        user_id=None,
                        status=TradingAgentStatus.RUNNING,
                        limit=500,
                    )

                    db_agent_ids = {a.id for a in agents}
                    current_ids = set(self._runners.keys())

                    for agent_id in db_agent_ids - current_ids:
                        await self.add_agent(agent_id)

                    for agent_id in current_ids - db_agent_ids:
                        await self.remove_agent(agent_id)
                return
            except Exception as exc:
                if is_db_disconnect_error(exc) and attempt == 0:
                    logger.warning(
                        f"[LiveTradingScheduler] 同步运行中 Agent 时数据库断开，重建连接池后重试: {exc}"
                    )
                    await dispose_engine_safely(self.db_session_factory)
                    await asyncio.sleep(1.0)
                    continue
                raise

    def _resolve_tick_watchdog_seconds(self, runner: LiveAgentRunner) -> float:
        cfg = runner.agent.strategy_config or {}
        mode = resolve_decision_mode(cfg)
        if mode == "rule":
            return 60.0
        trader_cfg = cfg.get("traderConfig") if isinstance(cfg.get("traderConfig"), dict) else {}
        try:
            custom = float(trader_cfg.get("tickWatchdogSeconds") or 0)
            if custom > 0:
                return min(360.0, max(45.0, custom))
        except (TypeError, ValueError):
            pass
        return float(self.DEFAULT_TICK_WATCHDOG_SECONDS)

    async def _record_scheduler_missed_alert(
        self,
        *,
        agent_id: str,
        event_code: str,
        title: str,
        expected_desc: str,
        reason: str,
        dedup_key: Optional[str] = None,
    ) -> None:
        try:
            from app.v1.services.missed_execution_service import record_missed_execution_event

            async with self.db_session_factory() as session:
                await record_missed_execution_event(
                    session,
                    agent_id=agent_id,
                    event_code=event_code,
                    severity="critical",
                    category="overdue",
                    target_type="scheduler",
                    title=title,
                    expected_desc=expected_desc,
                    reason=reason,
                    action_hint={"type": "replan_tactical", "label": "立即手动重估"},
                    dedup_key=dedup_key,
                    dedup_minutes=20,
                )
                await session.commit()
        except Exception:
            pass

    async def _process_decisions(self, *, wait: bool = False) -> None:
        """非阻塞并发派发所有就绪 Agent 的决策（单 Agent 独立 Task + 硬看门狗超时，避免互相阻塞主循环）。"""
        ready_runners = [
            runner for runner in list(self._runners.values())
            if runner.is_ready_for_decision()
        ]
        if not ready_runners:
            return

        async def _run_one(runner: LiveAgentRunner) -> None:
            lock = get_agent_execution_lock(runner.agent_id)
            if lock.locked():
                logger.debug(f"[LiveTradingScheduler] Agent {runner.agent_id} 正在执行中，跳过本轮触发")
                return
            watchdog_sec = self._resolve_tick_watchdog_seconds(runner)
            started_mono = asyncio.get_running_loop().time()
            async with self._semaphore:
                async with lock:
                    if runner.agent_id not in self._runners:
                        return
                    try:
                        runner.state = AgentState.RUNNING
                        success, error, next_review_at = await asyncio.wait_for(
                            self._execute_single_decision(runner),
                            timeout=watchdog_sec,
                        )
                        runner.last_tick_duration_ms = round(
                            (asyncio.get_running_loop().time() - started_mono) * 1000.0, 1
                        )
                        runner.record_decision(success, error, next_review_at)
                    except asyncio.TimeoutError:
                        runner.last_tick_duration_ms = round(
                            (asyncio.get_running_loop().time() - started_mono) * 1000.0, 1
                        )
                        msg = f"单轮执行触发看门狗超时（>{watchdog_sec:.0f}s），已安全中止并将在下轮恢复"
                        logger.error(f"[LiveTradingScheduler] Agent {runner.agent_id} {msg}")
                        runner.record_decision(False, msg)
                        await self._record_scheduler_missed_alert(
                            agent_id=runner.agent_id,
                            event_code="scheduler_watchdog_timeout",
                            title="调度轮次触发看门狗超时中止",
                            expected_desc="原定完成本轮行情巡检、计划重估或下单执行",
                            reason=msg,
                            dedup_key=f"wd_timeout:{runner.agent_id}",
                        )
                    except asyncio.CancelledError:
                        runner.state = AgentState.IDLE
                        raise
                    except Exception as exc:
                        runner.last_tick_duration_ms = round(
                            (asyncio.get_running_loop().time() - started_mono) * 1000.0, 1
                        )
                        logger.error(f"[LiveTradingScheduler] Agent {runner.agent_id} 决策异常: {exc}")
                        runner.record_decision(False, str(exc))
                        await self._record_scheduler_missed_alert(
                            agent_id=runner.agent_id,
                            event_code="scheduler_tick_error",
                            title="调度轮次执行异常中断",
                            expected_desc="原定完成本轮自动巡检与交易执行",
                            reason=str(exc),
                            dedup_key=f"tick_err:{runner.agent_id}:{str(exc)[:40]}",
                        )

        spawned: List[asyncio.Task] = []
        for runner in ready_runners:
            existing = self._agent_tasks.get(runner.agent_id)
            if existing is not None and not existing.done():
                continue
            if get_agent_execution_lock(runner.agent_id).locked():
                continue
            task = asyncio.create_task(_run_one(runner), name=f"agent-tick-{runner.agent_id[:8]}")
            self._agent_tasks[runner.agent_id] = task

            def _cleanup(done_task: asyncio.Task, aid: str = runner.agent_id) -> None:
                if self._agent_tasks.get(aid) is done_task:
                    self._agent_tasks.pop(aid, None)

            task.add_done_callback(_cleanup)
            spawned.append(task)

        if wait and spawned:
            await asyncio.gather(*spawned, return_exceptions=True)

    async def _execute_single_decision(
        self, runner: LiveAgentRunner
    ) -> Tuple[bool, Optional[str], Optional[datetime]]:
        """执行单个 Agent 的一次完整决策与下单周期。"""
        agent_id = runner.agent_id
        symbols = runner.symbols
        if not symbols:
            return True, None, None

        for attempt in range(2):
            pre_order_phase = True
            async with self.db_session_factory() as session:
                try:
                    agent_model = await get_trading_agent_by_id(session, agent_id)
                    if not agent_model or agent_model.status != TradingAgentStatus.RUNNING:
                        await self.remove_agent(agent_id)
                        return True, None, None

                    cfg = self._expanded_strategy_config(agent_model.strategy_config or {})
                    runner.agent.strategy_config = cfg
                    runner.executor.agent.strategy_config = cfg

                    decision_mode = resolve_decision_mode(cfg)
                    now_utc = _utc_now()

                    # 计划驱动 CIO 模式（零 Token 高频守望 + 事件触发规划/终审/复盘）
                    if decision_mode == "trader" and runner.playbook_coordinator is not None:
                        pre_order_phase = False
                        return await self._execute_playbook_tick(
                            session=session,
                            agent_model=agent_model,
                            runner=runner,
                            cfg=cfg,
                            symbols=symbols,
                            now_utc=now_utc,
                        )

                    account_snapshot = await runner.executor.get_account_snapshot(
                        symbols,
                        session=session,
                        fetch_klines=True,
                        maintain_orders=True,
                    )
                    # 立即提交快照期对 trader_live_runtime 的更新，避免后续 LLM 耗时期间长持行锁
                    await session.commit()
                    live_account = runner.executor.build_live_account(account_snapshot)
                    market_snapshot = runner.executor.build_market_snapshot(account_snapshot)

                    if decision_mode == "rule":
                        analysis_context = build_rule_decision_context(
                            market_snapshot,
                            cfg,
                            symbols,
                        )
                    else:
                        analysis_context = await build_trading_analysis_context(
                            session=session,
                            user_id=agent_model.user_id,
                            strategy_config=cfg,
                            symbols=symbols,
                            as_of=now_utc,
                            market_snapshot=market_snapshot,
                        )
                        analysis_context["open_orders"] = list(
                            account_snapshot.pending_orders or []
                        )

                        # 事件驱动零 Token 预筛选网关（挂单到期/止损补挂等维护已在 get_account_snapshot 中完成）
                        news_marker = self._news_fingerprint(analysis_context)
                        has_new_news = bool(
                            news_marker and runner.last_news_marker is not None and news_marker != runner.last_news_marker
                        )
                        gate_cfg = WakeupGateConfig.from_strategy_config(cfg)
                        wakeup = evaluate_wakeup(
                            config=gate_cfg,
                            now=now_utc,
                            prices=account_snapshot.prices,
                            klines=account_snapshot.klines,
                            positions=account_snapshot.positions,
                            pending_orders=account_snapshot.pending_orders,
                            last_llm_time=runner.last_llm_time,
                            last_llm_prices=runner.last_llm_prices,
                            last_position_count=runner.last_position_count,
                            last_pending_order_count=runner.last_pending_order_count,
                            has_new_news=has_new_news,
                        )
                        if not wakeup.should_wake:
                            runner.skipped_ticks_count += 1
                            runner.last_skip_reason = wakeup.reason
                            runner.last_wakeup_trigger = "skipped"
                            await session.commit()
                            logger.info(
                                f"[LiveTradingScheduler] Agent {agent_id} 预筛选跳过本次 LLM 调用 "
                                f"(累计省流 {runner.skipped_ticks_count} 次): {wakeup.reason}"
                            )
                            return True, None, None

                        analysis_context["_wake_reason"] = wakeup.trigger_type
                        runner.last_wakeup_trigger = wakeup.trigger_type
                        runner.last_skip_reason = None
                        if news_marker:
                            runner.last_news_marker = news_marker

                    decision_call = runner.decision_agent.make_decision(
                        snapshot=market_snapshot,
                        account=live_account,
                        risk_manager=None,
                        analysis_context=analysis_context,
                        decision_mode=decision_mode,
                    )
                    if decision_mode == "trader":
                        trader_config = cfg.get("traderConfig") or {}
                        try:
                            timeout_seconds = min(
                                300, max(5, int(trader_config.get("turnTimeoutSeconds") or 60))
                            )
                        except (TypeError, ValueError):
                            timeout_seconds = 60
                        decision = await asyncio.wait_for(decision_call, timeout=timeout_seconds)
                        runner.last_llm_time = now_utc
                        runner.last_llm_prices = dict(account_snapshot.prices)
                        runner.last_position_count = len(account_snapshot.positions)
                        runner.last_pending_order_count = len(account_snapshot.pending_orders)
                    else:
                        decision = await decision_call

                    next_review_at = self._parse_next_review_at(decision.get("next_review"))

                    logger.info(
                        f"[LiveTradingScheduler] Agent {agent_id} 决策: "
                        f"action={decision.get('action')}, reason={str(decision.get('reason', ''))[:80]}"
                    )

                    pre_order_phase = False
                    success, error, _ = await runner.executor.execute_decision(
                        session=session,
                        decision=decision,
                        account_snapshot=account_snapshot,
                    )

                    agent_model.last_run_at = now_utc.replace(tzinfo=None)
                    await session.commit()

                    # 若执行期间触发了应急止损熔断并自动将 Agent 置为 STOPPED，立刻移出调度器
                    refreshed = await get_trading_agent_by_id(session, agent_id)
                    if refreshed and refreshed.status != TradingAgentStatus.RUNNING:
                        await self.remove_agent(agent_id)

                    if (
                        success
                        and str(decision.get("action") or "hold").lower()
                        in {"open_long", "open_short", "add_long", "add_short", "close_long", "close_short", "reduce_long", "reduce_short"}
                        and refreshed
                        and refreshed.exchange_account_id
                    ):
                        await self._best_effort_sync_trade_trajectory(
                            user_id=refreshed.user_id,
                            account_id=refreshed.exchange_account_id,
                        )

                    return success, error, next_review_at

                except Exception as exc:
                    try:
                        await session.rollback()
                    except Exception as rb_exc:
                        logger.debug(f"[LiveTradingScheduler] Agent {agent_id} 断线回滚忽略: {rb_exc}")

                    if is_db_disconnect_error(exc):
                        await dispose_engine_safely(self.db_session_factory)
                        if attempt == 0 and pre_order_phase:
                            logger.warning(
                                f"[LiveTradingScheduler] Agent {agent_id} 下单前遇到数据库断开，重建连接池后重试: {exc}"
                            )
                            await asyncio.sleep(1.5)
                            continue
                        logger.warning(
                            f"[LiveTradingScheduler] Agent {agent_id} 执行期间数据库连接断开，已重置连接池等待下一轮恢复: {exc}"
                        )
                    elif is_db_lock_timeout_error(exc) and attempt == 0 and pre_order_phase:
                        logger.warning(
                            f"[LiveTradingScheduler] Agent {agent_id} 下单前遇到数据库行锁等待超时，1.5s 后自动重试: {exc}"
                        )
                        await asyncio.sleep(1.5)
                        continue
                    else:
                        logger.error(f"[LiveTradingScheduler] Agent {agent_id} 执行失败: {exc}")
                    return False, str(exc), None

        return False, "数据库连接异常重试失败", None

    async def _execute_playbook_tick(
        self,
        *,
        session: AsyncSession,
        agent_model: TradingAgentModel,
        runner: LiveAgentRunner,
        cfg: Dict[str, Any],
        symbols: List[str],
        now_utc: datetime,
        force_replan: bool = False,
        force_replan_scope: str = "tactical",
        force_replan_reason: str = "人工触发重估计划表",
    ) -> Tuple[bool, Optional[str], Optional[datetime]]:
        coordinator = runner.playbook_coordinator
        assert coordinator is not None
        coordinator.strategy_config = cfg
        coordinator.cio_agent.strategy_config = cfg

        # K 线每 5 分钟、跨 15 分钟收线边界（供 candle_close 唤醒哨兵即时读取刚收盘 K 线）或首次/强刷时拉取
        crossed_15m_boundary = (
            runner.last_kline_fetch_at is not None
            and int(now_utc.timestamp() // 900) != int(runner.last_kline_fetch_at.timestamp() // 900)
        )
        need_klines = bool(
            force_replan
            or not runner._cached_klines
            or runner.last_kline_fetch_at is None
            or crossed_15m_boundary
            or (now_utc - runner.last_kline_fetch_at).total_seconds() >= 300
        )
        account_snapshot = await runner.executor.get_account_snapshot(
            symbols,
            session=session,
            fetch_klines=need_klines,
            maintain_orders=True,
        )
        # 立即提交快照与挂单维护产生的运行时状态更新，释放 trader_live_runtime 行锁，
        # 防止后续新闻/日历拉取与 CIO LLM 推理期间阻塞收益记录或其他接口（避免 1205 Lock wait timeout）
        await session.commit()
        if need_klines and account_snapshot.klines:
            runner._cached_klines = dict(account_snapshot.klines)
            runner._cached_multi_tf_klines = dict(account_snapshot.multi_tf_klines)
            runner.last_kline_fetch_at = now_utc
        elif not account_snapshot.klines and runner._cached_klines:
            account_snapshot.klines = dict(runner._cached_klines)
            account_snapshot.multi_tf_klines = dict(runner._cached_multi_tf_klines)

        live_account = runner.executor.build_live_account(account_snapshot)
        market_snapshot = runner.executor.build_market_snapshot(account_snapshot)

        has_new_news = False
        research_context: Dict[str, Any] = {}
        if cfg.get("useNewsAnalysis"):
            analysis_context = await build_trading_analysis_context(
                session=session,
                user_id=agent_model.user_id,
                strategy_config=cfg,
                symbols=symbols,
                as_of=now_utc,
                market_snapshot=market_snapshot,
            )
            news_marker = self._news_fingerprint(analysis_context)
            has_new_news = bool(
                news_marker and runner.last_news_marker is not None and news_marker != runner.last_news_marker
            )
            if news_marker:
                runner.last_news_marker = news_marker
            if analysis_context.get("news_text"):
                research_context["news_summary"] = str(analysis_context["news_text"])[:2000]

        macro_events_for_tick: Optional[List[Dict[str, Any]]] = None
        trader_cfg_for_tick = cfg.get("traderConfig") if isinstance(cfg.get("traderConfig"), dict) else {}
        if bool(trader_cfg_for_tick.get("enableMacroCalendarGuard", True)):
            try:
                from app.v1.services.news_intelligence_service import get_macro_calendar_events_for_trading

                macro_events_for_tick = await get_macro_calendar_events_for_trading(
                    session,
                    user_id=agent_model.user_id,
                    news_agent_id=cfg.get("newsIntelligenceAgentId"),
                    now=now_utc,
                    lookback_hours=6.0,
                    lookahead_hours=72.0,
                )
            except Exception as cal_err:
                logger.debug(f"[LiveTradingScheduler] 读取「消息面分析」宏观日历失败（忽略）: {cal_err}")

        step_out = await coordinator.step(
            snapshot=market_snapshot,
            account=live_account,
            now=now_utc,
            research_context=research_context or None,
            has_new_news=has_new_news,
            force_replan=force_replan,
            force_replan_scope="strategic" if force_replan_scope == "strategic" else "tactical",
            force_replan_reason=force_replan_reason,
            pending_orders=account_snapshot.pending_orders,
            macro_events=macro_events_for_tick,
        )

        pb = step_out.playbook
        if pb is not None:
            runner.playbook_version = pb.version
            runner.capital_posture = pb.capital_plan.capital_posture
            runner.watching_plans_count = sum(
                1 for p in pb.action_plans if p.status in {"watching", "order_resting"}
            )
            runner.in_position_plans_count = sum(
                1 for p in pb.action_plans if p.status in {"in_position", "tp1_hit"}
            )
        runner.last_playbook_summary = step_out.summary

        if step_out.llm_calls_made > 0:
            runner.last_llm_time = now_utc
            runner.last_llm_prices = dict(account_snapshot.prices)
            runner.last_wakeup_trigger = "playbook_cio"
            runner.last_skip_reason = None
        else:
            runner.skipped_ticks_count += 1
            runner.last_wakeup_trigger = "playbook_watcher_0token"
            runner.last_skip_reason = step_out.summary

        runner.last_position_count = len(account_snapshot.positions)
        runner.last_pending_order_count = len(account_snapshot.pending_orders)

        all_ok = True
        errors: List[str] = []
        has_trade_fill_or_close = any(
            ev.get("type") in {"post_mortem_completed", "plan_closed"} for ev in step_out.events
        )
        for dec in step_out.decisions:
            if dec.get("shadow_only"):
                continue
            ok, err, res = await runner.executor.execute_decision(
                session=session,
                decision=dec,
                account_snapshot=account_snapshot,
            )
            act = str(dec.get("action") or "").lower()
            if ok and act in {"open_long", "open_short", "add_long", "add_short", "close_long", "close_short", "reduce_long", "reduce_short"}:
                has_trade_fill_or_close = True
            plan_id = str(dec.get("plan_id") or "")
            if act in {"open_long", "open_short"} and plan_id:
                if ok:
                    fill_px = float(
                        (res or {}).get("avgPx")
                        or (res or {}).get("avgPrice")
                        or (res or {}).get("avg_price")
                        or dec.get("limit_price")
                        or account_snapshot.prices.get(dec.get("symbol"))
                        or 0.0
                    )
                    fill_qty = float(
                        (res or {}).get("baseQuantity")
                        or (res or {}).get("base_quantity")
                        or dec.get("quantity")
                        or 0.0
                    )
                    dec_ord_type = str(dec.get("order_type") or "market").lower()
                    exec_status = str((res or {}).get("status") or "").lower()
                    if dec_ord_type in {"limit", "post_only"} and exec_status not in {"filled", "partially_filled"}:
                        ord_id = str((res or {}).get("order_id") or (res or {}).get("ordId") or "")
                        await coordinator.mark_plan_pullback_limit_submitted(
                            plan_id=plan_id,
                            order_id=ord_id,
                            limit_price=float(dec.get("limit_price") or fill_px),
                            quantity=fill_qty,
                            as_of=now_utc,
                        )
                    else:
                        await coordinator.mark_plan_filled(
                            plan_id=plan_id,
                            entry_price=fill_px,
                            entry_quantity=fill_qty,
                            as_of=now_utc,
                        )
                else:
                    await coordinator.mark_plan_entry_failed(
                        plan_id=plan_id,
                        reason=err or "实盘下单失败",
                    )
            elif act in {"add_long", "add_short"} and plan_id:
                step_id = str(dec.get("scale_in_step_id") or "")
                if ok:
                    fill_px = float(
                        (res or {}).get("avgPx")
                        or (res or {}).get("avgPrice")
                        or (res or {}).get("avg_price")
                        or account_snapshot.prices.get(dec.get("symbol"))
                        or 0.0
                    )
                    fill_qty = float(
                        (res or {}).get("baseQuantity")
                        or (res or {}).get("base_quantity")
                        or dec.get("quantity")
                        or 0.0
                    )
                    prot_obj = (res or {}).get("protectiveOrder") if isinstance((res or {}).get("protectiveOrder"), dict) else {}
                    applied_sl = float(
                        prot_obj.get("stop_loss_price")
                        or prot_obj.get("stopLossPrice")
                        or dec.get("stop_loss_price")
                        or 0.0
                    ) or None
                    merged_avg = float((res or {}).get("positionAvgPx") or 0.0) or None
                    merged_qty = float((res or {}).get("positionTotalQty") or 0.0) or None
                    await coordinator.mark_scale_in_filled(
                        plan_id=plan_id,
                        step_id=step_id,
                        fill_price=fill_px,
                        fill_quantity=fill_qty,
                        new_avg_entry_price=merged_avg,
                        new_total_quantity=merged_qty,
                        applied_stop_loss=applied_sl,
                        as_of=now_utc,
                    )
                else:
                    await coordinator.mark_scale_in_failed(
                        plan_id=plan_id,
                        step_id=step_id,
                        reason=err or "实盘浮盈滚仓下单失败",
                    )
            elif act in {"close_long", "close_short"} and plan_id and ok:
                exit_px = float(
                    (res or {}).get("avgPx")
                    or (res or {}).get("avgPrice")
                    or account_snapshot.prices.get(dec.get("symbol"))
                    or 0.0
                )
                coordinator.record_exit_metrics(plan_id=plan_id, exit_price=exit_px)

            if not ok:
                is_resting_limit_dec = (
                    act in {"open_long", "open_short"}
                    and (
                        dec.get("execution_role") in {"playbook_resting_limit", "playbook_post_confirm_limit"}
                        or str(dec.get("order_type") or "").lower() in {"limit", "post_only"}
                    )
                )
                err_lower = str(err or "").lower()
                is_transport_or_system_err = any(
                    kw in err_lower
                    for kw in ("timeout", "超时", "网络", "connect", "状态未知", "500", "502", "503")
                )
                is_api_auth_or_perm_err = any(
                    kw in err_lower
                    for kw in (
                        "50120", "50123", "50111", "50113", "50101",
                        "http错误: 401", "http错误: 403",
                        "doesn't have permission", "does not have trading permission",
                        "invalid api", "api key",
                    )
                )
                if is_resting_limit_dec and not is_transport_or_system_err and not is_api_auth_or_perm_err:
                    # 单个计划预挂限价单的业务拦截（如余额不足/已有挂单/风控拦截）仅记录在计划状态上，
                    # 不应触发全 Agent 冷却而导致在持仓止损/TP1 守望失明
                    logger.warning(
                        f"[LiveTradingScheduler] Agent {agent_model.id} 预挂限价单未提交（不触发全局冷却）: "
                        f"action={act}, symbol={dec.get('symbol')}, reason={err}"
                    )
                else:
                    logger.warning(
                        f"[LiveTradingScheduler] Agent {agent_model.id} 执行动作失败: "
                        f"action={act}, symbol={dec.get('symbol')}, reason={err}"
                    )
                    all_ok = False
                    if err:
                        errors.append(err)

                try:
                    from app.v1.services.missed_execution_service import record_missed_execution_event

                    act_cn_map = {
                        "open_long": "开多",
                        "open_short": "开空",
                        "add_long": "浮盈加多",
                        "add_short": "浮盈加空",
                        "close_long": "平多",
                        "close_short": "平空",
                        "reduce_long": "减多仓",
                        "reduce_short": "减空仓",
                        "cancel_order": "撤单",
                    }
                    act_cn = act_cn_map.get(act, act)
                    sym_str = str(dec.get("symbol") or "").upper() or None
                    await record_missed_execution_event(
                        session,
                        agent_id=agent_model.id,
                        event_code="resting_limit_submit_failed" if is_resting_limit_dec else "order_execute_failed",
                        severity="warning" if (is_resting_limit_dec and not is_transport_or_system_err) else "critical",
                        category="blocked",
                        target_type="action_plan",
                        symbol=sym_str,
                        plan_id=plan_id or None,
                        title=(
                            f"{sym_str or ''} 预挂{act_cn}限价单未提交"
                            if is_resting_limit_dec
                            else f"{sym_str or ''} {act_cn}实盘委托执行失败"
                        ).strip(),
                        expected_desc=(
                            f"原定在 {dec.get('limit_price')} 挂出 {act_cn}限价单"
                            if is_resting_limit_dec
                            else f"原定执行 {sym_str or ''} {act_cn} 委托"
                        ),
                        reason=err or "交易所或风控返回执行失败",
                        expected_at=now_utc,
                        occurred_at=now_utc,
                        action_hint={"type": "focus_plan", "label": "查看计划", "plan_id": plan_id} if plan_id else None,
                        dedup_key=f"exec_fail:{act}:{plan_id or sym_str}:{str(err or '')[:40]}",
                        dedup_minutes=30,
                    )
                except Exception:
                    pass

        # 持久化本轮协调器产生的未执行/风控拦截/暂缓/作废审计事件
        try:
            from app.v1.services.missed_execution_service import (
                map_coordinator_event_to_missed,
                record_missed_execution_event,
            )

            for ev in step_out.events:
                mapped = map_coordinator_event_to_missed(ev, now_utc=now_utc)
                if mapped is not None:
                    await record_missed_execution_event(
                        session,
                        agent_id=agent_model.id,
                        occurred_at=now_utc,
                        **mapped,
                    )
        except Exception:
            pass

        # 同步持仓防守哨兵（position_guard）仅收紧保护性止损的动作至交易所委托
        for ev in step_out.events:
            if ev.get("type") == "position_guard_tighten_sl" and ev.get("new_stop_loss_price"):
                try:
                    from decimal import Decimal as _Dec

                    sl_dec = _Dec(str(ev["new_stop_loss_price"]))
                    tp_dec = _Dec(str(ev["tp2_price"])) if ev.get("tp2_price") else None
                    await runner.executor._sync_reduced_position_protection(
                        str(ev.get("symbol") or ""),
                        str(ev.get("side") or "long"),
                        override_stop_loss=sl_dec if sl_dec > 0 else None,
                        override_take_profit=tp_dec if (tp_dec and tp_dec > 0) else None,
                        raise_on_error=True,
                    )
                    await runner.executor.save_runtime_state(session)
                except Exception as sl_err:
                    logger.warning(
                        f"[LiveTradingScheduler] Agent {agent_model.id} 同步持仓防守收紧止损失败: {sl_err}"
                    )
                    try:
                        from app.v1.services.missed_execution_service import record_missed_execution_event

                        await record_missed_execution_event(
                            session,
                            agent_id=agent_model.id,
                            event_code="position_guard_sl_sync_failed",
                            severity="critical",
                            category="blocked",
                            target_type="position_guard",
                            symbol=str(ev.get("symbol") or "").upper() or None,
                            plan_id=ev.get("plan_id"),
                            trigger_id=ev.get("trigger_id"),
                            title=f"{ev.get('symbol') or ''} 持仓防守收紧止损同步失败",
                            expected_desc=f"原定将交易所保护性止损收紧至 {ev.get('new_stop_loss_price')}",
                            reason=str(sl_err),
                            expected_at=now_utc,
                            occurred_at=now_utc,
                            action_hint={"type": "open_warroom", "label": "查看持仓与计划"},
                            dedup_key=f"sl_sync_fail:{ev.get('symbol')}:{ev.get('new_stop_loss_price')}",
                            dedup_minutes=20,
                        )
                    except Exception:
                        pass

        naive_now = now_utc.replace(tzinfo=None)
        prev_last_run = getattr(agent_model, "last_run_at", None)
        if (
            step_out.llm_calls_made > 0
            or step_out.decisions
            or prev_last_run is None
            or abs((naive_now - prev_last_run).total_seconds()) >= 60
        ):
            hb_agent = await get_trading_agent_by_id(session, agent_model.id)
            if hb_agent is not None:
                hb_agent.last_run_at = naive_now

        await session.commit()

        refreshed = await get_trading_agent_by_id(session, agent_model.id)
        if refreshed and refreshed.status != TradingAgentStatus.RUNNING:
            await self.remove_agent(agent_model.id)

        if has_trade_fill_or_close and refreshed and refreshed.exchange_account_id:
            await self._best_effort_sync_trade_trajectory(
                user_id=refreshed.user_id,
                account_id=refreshed.exchange_account_id,
            )

        trader_cfg = cfg.get("traderConfig") or {}
        try:
            poll_sec = min(300, max(60, int(trader_cfg.get("watcherPollSeconds") or 60)))
        except (TypeError, ValueError):
            poll_sec = 60
        return all_ok, ("; ".join(errors) if errors else None), now_utc + timedelta(seconds=poll_sec)

    async def trigger_playbook_replan(
        self,
        agent_id: str,
        *,
        scope: str = "tactical",
        reason: str = "人工触发重估计划表",
    ) -> Optional[Dict[str, Any]]:
        """立即触发运行中 Agent 的 CIO 计划表重估。"""
        runner = self._runners.get(agent_id)
        if runner is None or runner.playbook_coordinator is None:
            return None
        lock = get_agent_execution_lock(agent_id)
        async with lock:
            async with self.db_session_factory() as session:
                agent_model = await get_trading_agent_by_id(session, agent_id)
                if not agent_model:
                    return None
                cfg = self._expanded_strategy_config(agent_model.strategy_config or {})
                ok, err, _ = await self._execute_playbook_tick(
                    session=session,
                    agent_model=agent_model,
                    runner=runner,
                    cfg=cfg,
                    symbols=runner.symbols,
                    now_utc=_utc_now(),
                    force_replan=True,
                    force_replan_scope=scope,
                    force_replan_reason=reason,
                )
                latest = await runner.playbook_coordinator.store.get_latest_playbook(
                    runner.playbook_coordinator.session_id
                )
                return {
                    "success": ok,
                    "error": err,
                    "playbook": latest.model_dump(mode="json") if latest else None,
                }

    async def _record_all_profits(self) -> None:
        for agent_id, runner in list(self._runners.items()):
            # 若该 Agent 正在执行决策/下单，跳过本轮收益快照，避免与主循环竞争同一行 trader_live_runtime
            if get_agent_execution_lock(agent_id).locked():
                logger.debug(f"[LiveTradingScheduler] Agent {agent_id} 正在执行决策，跳过本轮收益记录")
                continue
            # 先无事务拉取交易所净值与持仓（与数据库异常隔离，避免 OKX 网络超时被误判为 DB 断开）
            try:
                account_snapshot = await runner.executor.get_account_snapshot(
                    runner.symbols,
                    session=None,
                    fetch_klines=False,
                    maintain_orders=False,
                    persist_runtime=False,
                )
            except Exception as exc:
                logger.error(f"[LiveTradingScheduler] Agent {agent_id} 收益记录拉取交易所账户快照失败: {exc}")
                continue

            for attempt in range(2):
                try:
                    async with self.db_session_factory() as session:
                        await runner.executor.record_profit(session, account_snapshot)
                        await session.commit()
                    break
                except Exception as exc:
                    if is_db_disconnect_error(exc):
                        await dispose_engine_safely(self.db_session_factory)
                        if attempt == 0:
                            logger.warning(
                                f"[LiveTradingScheduler] Agent {agent_id} 收益记录写入数据库断开，重建连接池后重试: {exc}"
                            )
                            await asyncio.sleep(1.0)
                            continue
                    elif is_db_lock_timeout_error(exc) and attempt == 0:
                        logger.warning(
                            f"[LiveTradingScheduler] Agent {agent_id} 收益记录遇到行锁超时，1s 后重试: {exc}"
                        )
                        await asyncio.sleep(1.0)
                        continue
                    logger.error(f"[LiveTradingScheduler] Agent {agent_id} 收益记录写入失败: {exc}")
                    break

    async def _create_decision_agent(
        self,
        session: AsyncSession,
        agent: TradingAgentModel,
        expanded_cfg: Optional[Dict[str, Any]] = None,
    ) -> TradingDecisionAgent:
        cfg = dict(expanded_cfg or self._expanded_strategy_config(agent.strategy_config or {}))
        decision_mode = resolve_decision_mode(cfg)
        use_trader = decision_mode == "trader"

        llm = None
        managed_model_id = None
        managed_model_name = None
        if use_trader:
            try:
                llm, managed_model_id, managed_model_name = await build_decision_llm(
                    session,
                    cfg,
                    agent_llm_model_id=agent.llm_model_id,
                )
            except Exception as exc:
                logger.warning(f"[LiveTradingScheduler] 创建 LLM 失败: {exc}")

        if managed_model_id is not None:
            cfg["_managedDecisionLlmModelId"] = managed_model_id
            cfg["_managedDecisionLlmModelName"] = managed_model_name

        trader_config = dict(cfg.get("traderConfig") or {})
        trader_config["stateScope"] = "live"
        trader_config["sessionId"] = f"live:{agent.id}"
        cfg["traderConfig"] = trader_config

        return TradingDecisionAgent(
            agent_id=agent.id,
            agent_name=f"Live-{agent.name}",
            llm=llm,
            strategy_config=cfg,
            state_store=SqlTraderStateStore(self.db_session_factory, agent.id),
            event_store=SqlTraderEventStore(self.db_session_factory),
        )

    def _create_playbook_coordinator(
        self,
        *,
        agent: TradingAgentModel,
        expanded_cfg: Dict[str, Any],
        llm: Any,
        planner_llm: Any = None,
        planner_model_name: Optional[str] = None,
        executor_model_name: Optional[str] = None,
        executor: Optional[LiveTradingExecutor] = None,
    ) -> Optional[Any]:
        if resolve_decision_mode(expanded_cfg) != "trader":
            return None
        trader_cfg = expanded_cfg.get("traderConfig") or {}
        if not bool(trader_cfg.get("usePlaybook", True)):
            return None
        if llm is None:
            return None
        from app.v1.services.news_intelligence_service import build_playbook_news_bundle_from_db
        from trader.playbook.cio_agent import PlaybookCIOAgent
        from trader.playbook.coordinator import PlaybookCoordinator, match_exchange_closed_position
        from trader.playbook.store import SqlPlaybookStore

        coordinator_ref: Dict[str, Any] = {}

        async def _fetch_news(syms, scope):
            active_cfg = (
                coordinator_ref["coordinator"].strategy_config
                if "coordinator" in coordinator_ref and isinstance(coordinator_ref["coordinator"].strategy_config, dict)
                else expanded_cfg
            )
            async with self.db_session_factory() as news_session:
                return await build_playbook_news_bundle_from_db(
                    news_session,
                    user_id=agent.user_id,
                    symbols=list(syms or []),
                    scope=scope,
                    news_agent_id=active_cfg.get("newsIntelligenceAgentId"),
                    max_items=active_cfg.get("newsContextMaxItems"),
                )

        async def _fetch_closed_position(closed_plan):
            if executor is None or not hasattr(executor.adapter, "get_positions_history"):
                return None
            rows = await executor.adapter.get_positions_history(
                symbol=closed_plan.symbol,
                limit=20,
            )
            matched = match_exchange_closed_position(
                rows,
                symbol=closed_plan.symbol,
                side=closed_plan.direction,
                entry_price=closed_plan.entry_price,
                entry_time=closed_plan.entry_time,
                closed_before=closed_plan.closed_at,
            )
            if isinstance(matched, dict):
                await self._enrich_closed_position_execution_legs(
                    matched=matched,
                    closed_plan=closed_plan,
                    agent=agent,
                    executor=executor,
                )
            return matched

        store = SqlPlaybookStore(self.db_session_factory)
        cio = PlaybookCIOAgent(
            llm=llm,
            planner_llm=planner_llm or llm,
            planner_model_name=planner_model_name,
            executor_model_name=executor_model_name,
            strategy_config=expanded_cfg,
        )
        coord = PlaybookCoordinator(
            agent_id=agent.id,
            session_id=f"live:{agent.id}",
            store=store,
            cio_agent=cio,
            strategy_config=expanded_cfg,
            news_fetcher=_fetch_news,
            closed_position_fetcher=_fetch_closed_position if executor is not None else None,
        )
        coordinator_ref["coordinator"] = coord
        return coord

    async def _enrich_closed_position_execution_legs(
        self,
        *,
        matched: Dict[str, Any],
        closed_plan: Any,
        agent: TradingAgentModel,
        executor: LiveTradingExecutor,
    ) -> None:
        """为平仓复盘补充真实分笔执行明细（主动吃单 T vs 被动挂单 M、是否分批平仓、各笔均价与已实现盈亏）。"""
        from app.v1.services.okx_swap_adapter import to_okx_swap_inst_id
        from app.v1.services.trade_trajectory_service import infer_trade_action
        from models.inner_models.trade_trajectory_model import AccountTradeRecordModel

        open_dt = matched.get("open_time") if isinstance(matched.get("open_time"), datetime) else closed_plan.entry_time
        close_dt = matched.get("closed_at") if isinstance(matched.get("closed_at"), datetime) else closed_plan.closed_at
        if not isinstance(open_dt, datetime) or not isinstance(close_dt, datetime):
            return

        open_utc = open_dt.replace(tzinfo=timezone.utc) if open_dt.tzinfo is None else open_dt.astimezone(timezone.utc)
        close_utc = close_dt.replace(tzinfo=timezone.utc) if close_dt.tzinfo is None else close_dt.astimezone(timezone.utc)
        start_ms = int((open_utc - timedelta(minutes=3)).timestamp() * 1000)
        end_ms = int((close_utc + timedelta(minutes=3)).timestamp() * 1000)
        target_side = str(closed_plan.direction or "").lower()

        legs: List[Dict[str, Any]] = []
        # 1) 优先直连 OKX get_fills（实时覆盖刚平仓的成交，不依赖轨迹同步定时任务）
        adapter_api = getattr(executor.adapter, "api", None)
        if adapter_api is not None and hasattr(adapter_api, "get_fills"):
            try:
                inst_id = to_okx_swap_inst_id(closed_plan.symbol)
                raw_fills = await adapter_api.get_fills(inst_type="SWAP", inst_id=inst_id, limit=50)
                if isinstance(raw_fills, list):
                    grouped: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
                    for f in raw_fills:
                        if not isinstance(f, dict):
                            continue
                        try:
                            ts_ms = int(float(str(f.get("ts") or f.get("fillTime") or 0)))
                        except (TypeError, ValueError):
                            continue
                        if ts_ms < start_ms or ts_ms > end_ms:
                            continue
                        pos_side = str(f.get("posSide") or "").strip().lower()
                        if pos_side in ("long", "short") and target_side in ("long", "short") and pos_side != target_side:
                            continue
                        ord_id = str(f.get("ordId") or "").strip() or f"ts:{ts_ms}"
                        side = str(f.get("side") or "").strip().lower()
                        exec_type = str(f.get("execType") or "").strip().upper() or "UNKNOWN"
                        fill_px = float(f.get("fillPx") or 0.0)
                        fill_sz = float(f.get("fillSz") or 0.0)
                        fill_pnl = float(f.get("fillPnl") or 0.0)
                        fee = float(f.get("fee") or 0.0)
                        action = infer_trade_action(
                            side=side,
                            pos_side=pos_side or None,
                            inst_type="SWAP",
                            realized_pnl=Decimal(str(f.get("fillPnl") or "0")),
                        )
                        key = (ord_id, action, exec_type)
                        bucket = grouped.get(key)
                        if bucket is None:
                            grouped[key] = {
                                "ts_ms": ts_ms,
                                "order_id": ord_id,
                                "action": action,
                                "side": side,
                                "exec_type": exec_type,
                                "px_sz_sum": fill_px * fill_sz,
                                "sz_sum": fill_sz,
                                "realized_pnl": fill_pnl,
                                "fee": fee,
                                "fill_count": 1,
                            }
                        else:
                            bucket["ts_ms"] = min(bucket["ts_ms"], ts_ms)
                            bucket["px_sz_sum"] += fill_px * fill_sz
                            bucket["sz_sum"] += fill_sz
                            bucket["realized_pnl"] += fill_pnl
                            bucket["fee"] += fee
                            bucket["fill_count"] += 1

                    for b in sorted(grouped.values(), key=lambda x: x["ts_ms"])[:12]:
                        avg_px = round(b["px_sz_sum"] / b["sz_sum"], 6) if b["sz_sum"] > 0 else 0.0
                        legs.append({
                            "time": datetime.fromtimestamp(b["ts_ms"] / 1000, tz=timezone.utc).isoformat(),
                            "order_id": b["order_id"],
                            "action": b["action"],
                            "side": b["side"],
                            "exec_type": b["exec_type"],
                            "price": avg_px,
                            "contracts": round(b["sz_sum"], 6),
                            "realized_pnl": round(b["realized_pnl"], 4),
                            "fee": round(b["fee"], 4),
                            "fill_count": b["fill_count"],
                        })
            except Exception as exc:
                logger.debug("复盘拉取 OKX 分笔明细失败（降级查库）: %s", exc)

        # 2) 若近3天 fills 为空，降级查本地成交轨迹表
        if not legs and agent.exchange_account_id:
            try:
                start_local = (open_utc - timedelta(minutes=3)).astimezone().replace(tzinfo=None)
                end_local = (close_utc + timedelta(minutes=3)).astimezone().replace(tzinfo=None)
                canon_target = str(closed_plan.symbol or "").upper().replace("-SWAP", "").replace("-", "").replace("/", "")
                async with self.db_session_factory() as leg_session:
                    q = (
                        select(AccountTradeRecordModel)
                        .where(
                            and_(
                                AccountTradeRecordModel.exchange_account_id == agent.exchange_account_id,
                                AccountTradeRecordModel.executed_at >= start_local,
                                AccountTradeRecordModel.executed_at <= end_local,
                            )
                        )
                        .order_by(AccountTradeRecordModel.executed_at.asc())
                    )
                    recs = list((await leg_session.execute(q)).scalars().all())
                    for rec in recs[:12]:
                        rec_canon = str(rec.symbol or "").upper().replace("-SWAP", "").replace("-", "").replace("/", "")
                        if canon_target and rec_canon != canon_target:
                            continue
                        legs.append({
                            "time": rec.executed_at.isoformat() if rec.executed_at else None,
                            "order_id": rec.order_id,
                            "action": rec.action,
                            "side": rec.side,
                            "exec_type": rec.exec_type or "UNKNOWN",
                            "price": float(rec.price or 0),
                            "quantity": float(rec.quantity or 0),
                            "realized_pnl": float(rec.realized_pnl or 0),
                            "fee": float(rec.fee or 0),
                        })
            except Exception as exc:
                logger.debug("复盘查询本地成交轨迹分笔失败（忽略）: %s", exc)

        if legs:
            open_actions = {"open_long", "open_short"}
            close_actions = {"close_long", "close_short"}
            open_legs = [l for l in legs if l.get("action") in open_actions]
            close_legs = [l for l in legs if l.get("action") in close_actions]
            matched["execution_legs"] = legs
            matched["has_partial_exits"] = len(close_legs) > 1
            if open_legs and open_legs[0].get("exec_type") in ("T", "M"):
                matched["entry_exec_type"] = open_legs[0]["exec_type"]

    @staticmethod
    def _news_fingerprint(analysis_context: Dict[str, Any]) -> Optional[str]:
        raw_items = analysis_context.get("news_items")
        raw_text = analysis_context.get("news_text")
        if not raw_items and not raw_text:
            return None
        content = str(raw_items or raw_text)[:4000]
        return hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]

    async def _best_effort_sync_trade_trajectory(
        self,
        *,
        user_id: Optional[str],
        account_id: Optional[str],
    ) -> None:
        """成交/平仓后使用独立短事务增量同步交易所成交至交易轨迹表，不阻塞主调度也不污染主事务。"""
        if not user_id or not account_id:
            return
        try:
            from app.v1.services.trade_trajectory_service import TradeTrajectoryService

            async with self.db_session_factory() as sync_session:
                await TradeTrajectoryService().sync_exchange_trades(
                    session=sync_session,
                    user_id=user_id,
                    account_id=account_id,
                    include_archive=False,
                    limit=50,
                )
        except Exception as sync_err:
            logger.debug(f"[LiveTradingScheduler] 自动同步实盘成交轨迹忽略: {sync_err}")

    @staticmethod
    def _expanded_strategy_config(raw_cfg: Dict[str, Any]) -> Dict[str, Any]:
        interval = str(
            raw_cfg.get("technicalAnalysisTimeframe")
            or raw_cfg.get("interval")
            or "15m"
        ).strip().lower()
        return expand_strategy_config(raw_cfg, interval=interval)

    @staticmethod
    def _parse_next_review_at(value: Any) -> Optional[datetime]:
        if not isinstance(value, dict) or not value.get("at"):
            return None
        try:
            parsed = datetime.fromisoformat(str(value["at"]).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                return parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _get_decision_interval(strategy_config: Dict[str, Any]) -> int:
        if resolve_decision_mode(strategy_config) == "trader":
            trader_config = strategy_config.get("traderConfig") or {}
            if bool(trader_config.get("usePlaybook", True)):
                try:
                    return min(300, max(60, int(trader_config.get("watcherPollSeconds") or 60)))
                except (TypeError, ValueError):
                    return 60
            try:
                review_minutes = int(trader_config.get("defaultReviewIntervalMinutes") or 15)
                return min(1440, max(1, review_minutes)) * 60
            except (TypeError, ValueError):
                return 900

        timeframe = str(strategy_config.get("technicalAnalysisTimeframe") or "15m").lower()
        timeframe_map = {
            "1m": 60,
            "5m": 300,
            "15m": 900,
            "30m": 1800,
            "1h": 3600,
            "4h": 14400,
            "1d": 86400,
        }
        return timeframe_map.get(timeframe, 900)


_scheduler_instance: Optional[LiveTradingScheduler] = None


def get_live_trading_scheduler() -> Optional[LiveTradingScheduler]:
    return _scheduler_instance


async def init_live_trading_scheduler(db_session_factory, is_sandbox: bool = True) -> LiveTradingScheduler:
    global _scheduler_instance

    if _scheduler_instance is not None:
        logger.warning("[LiveTradingScheduler] 调度器已存在，先停止旧实例")
        await _scheduler_instance.stop()

    _scheduler_instance = LiveTradingScheduler(
        db_session_factory=db_session_factory,
        is_sandbox=is_sandbox,
    )
    return _scheduler_instance


async def cleanup_live_trading_scheduler() -> None:
    global _scheduler_instance

    if _scheduler_instance is not None:
        await _scheduler_instance.stop()
        _scheduler_instance = None
