#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
交易 Agent 服务
"""
import asyncio
from datetime import datetime, timezone
from typing import Optional, List, Tuple, Dict, Any

from app.v1.services.trading_analysis_context_service import build_trading_analysis_context
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from loguru import logger

from models.inner_models.trading_agent_model import (
    TradingAgentModel,
    TradingAgentStatus,
    StrategyType,
    AgentOperationModel,
    AgentProfitRecordModel,
    OperationType,
    OperationResult
)
from models.inner_models.trader_state_model import (
    TraderEventModel,
    TraderStateModel,
    TraderTurnModel,
)
from app.v1.crud.trading_agent_crud import (
    get_trading_agents,
    get_trading_agent_by_id_and_user,
    get_trading_agent_by_id,
    create_trading_agent,
    update_trading_agent,
    delete_trading_agent,
    update_trading_agent_status,
    set_trading_agent_pinned,
    count_trading_agents,
    get_agent_operations,
    count_agent_operations,
    get_agent_profit_records,
    create_agent_operation
)
from app.v1.schemas.trading_agent_schema import StrategyConfigSchema


class TradingAgentService:
    """交易 Agent 服务"""
    
    async def get_list(
        self,
        session: AsyncSession,
        user_id: str,
        status: Optional[TradingAgentStatus] = None,
    ) -> Tuple[List[TradingAgentModel], int]:
        """获取交易 Agent 列表"""
        agents = await get_trading_agents(
            session=session,
            user_id=user_id,
            status=status,
        )
        total = await count_trading_agents(
            session=session,
            user_id=user_id,
            status=status,
        )
        return agents, total
    
    async def get_by_id(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str
    ) -> Optional[TradingAgentModel]:
        """根据ID获取交易 Agent"""
        return await get_trading_agent_by_id_and_user(session, agent_id, user_id)

    async def get_trader_runtime(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        limit: int = 20,
    ) -> Optional[Dict[str, Any]]:
        """读取当前工作记忆和最近审计记录，不暴露隐藏思维链。"""
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if agent is None:
            return None
        session_id = f"live:{agent_id}"
        safe_limit = min(100, max(1, int(limit)))

        state_result = await session.execute(
            select(TraderStateModel).where(TraderStateModel.session_id == session_id)
        )
        state = state_result.scalar_one_or_none()
        turns_result = await session.execute(
            select(TraderTurnModel)
            .where(TraderTurnModel.session_id == session_id)
            .order_by(desc(TraderTurnModel.as_of))
            .limit(safe_limit)
        )
        events_result = await session.execute(
            select(TraderEventModel)
            .where(TraderEventModel.session_id == session_id)
            .order_by(desc(TraderEventModel.occurred_at))
            .limit(safe_limit)
        )
        return {
            "sessionId": session_id,
            "state": state.state_json if state else None,
            "stateRevision": state.revision if state else 0,
            "nextReviewAt": state.next_review_at.isoformat() if state and state.next_review_at else None,
            "turns": [row.turn_json for row in turns_result.scalars().all()],
            "events": [
                {
                    "id": row.id,
                    "decisionId": row.decision_id,
                    "type": row.event_type,
                    "payload": row.payload_json,
                    "occurredAt": row.occurred_at.isoformat(),
                }
                for row in events_result.scalars().all()
            ],
        }
    
    async def _validate_exchange_account_ownership(
        self,
        session: AsyncSession,
        user_id: str,
        exchange_account_id: Optional[str],
    ) -> None:
        if not exchange_account_id:
            return
        from app.v1.crud.exchange_account_crud import get_exchange_account_by_id
        account = await get_exchange_account_by_id(session, exchange_account_id)
        if not account or account.user_id != user_id:
            raise ValueError("交易所账户不存在或不属于当前用户")

    async def create(
        self,
        session: AsyncSession,
        user_id: str,
        name: str,
        exchange_account_id: Optional[str] = None,
        llm_model_id: Optional[int] = None,
        strategy_config: Optional[Dict[str, Any]] = None,
        remark: Optional[str] = None
    ) -> TradingAgentModel:
        """创建交易 Agent"""
        await self._validate_exchange_account_ownership(session, user_id, exchange_account_id)
        agent = await create_trading_agent(
            session=session,
            user_id=user_id,
            name=name,
            strategy_type=StrategyType.MOMENTUM,
            exchange_account_id=exchange_account_id,
            llm_model_id=llm_model_id,
            strategy_config=strategy_config,
            remark=remark
        )
        logger.info(f"创建交易 Agent: {agent.id}, 名称: {name}, 用户: {user_id}")
        return agent
    
    async def update(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        name: Optional[str] = None,
        exchange_account_id: Optional[str] = None,
        llm_model_id: Optional[int] = None,
        strategy_config: Optional[Dict[str, Any]] = None,
        remark: Optional[str] = None
    ) -> Optional[TradingAgentModel]:
        """更新交易 Agent"""
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return None
        if exchange_account_id is not None:
            await self._validate_exchange_account_ownership(session, user_id, exchange_account_id)
        
        update_data = {}
        if name is not None:
            update_data['name'] = name
        if exchange_account_id is not None:
            update_data['exchange_account_id'] = exchange_account_id
        if llm_model_id is not None:
            update_data['llm_model_id'] = llm_model_id
        if strategy_config is not None:
            update_data['strategy_config'] = strategy_config
        if remark is not None:
            update_data['remark'] = remark
        
        if not update_data:
            return agent
        
        updated_agent = await update_trading_agent(session, agent_id, update_data)
        logger.info(f"更新交易 Agent: {agent_id}, 更新字段: {list(update_data.keys())}")
        return updated_agent
    
    async def delete(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str
    ) -> bool:
        """删除交易 Agent"""
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False
        
        if agent.status == TradingAgentStatus.RUNNING:
            logger.warning(f"尝试删除运行中的 Agent: {agent_id}")
            return False
        
        result = await delete_trading_agent(session, agent_id)
        if result:
            logger.info(f"删除交易 Agent: {agent_id}")
        return result

    async def set_pinned(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        pinned: bool = True,
    ) -> Optional[TradingAgentModel]:
        """置顶或取消置顶交易 Agent（设为默认进入的 Agent）"""
        agent = await set_trading_agent_pinned(
            session=session,
            agent_id=agent_id,
            user_id=user_id,
            pinned=pinned,
        )
        if agent:
            logger.info(f"{'置顶' if pinned else '取消置顶'}交易 Agent: {agent_id}, 用户: {user_id}")
        return agent
    
    async def start(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        *,
        register_scheduler: bool = True,
    ) -> Tuple[bool, str]:
        """启动交易 Agent（调用方在 commit 后可调用 register_started_agent 避免事务可见性竞态）。"""
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "Agent 不存在"
        
        if agent.status == TradingAgentStatus.RUNNING:
            return False, "Agent 已在运行中"
        
        if not agent.exchange_account_id:
            return False, "请先绑定交易所账户"
        
        from app.v1.crud.exchange_account_crud import get_exchange_account_by_id
        exchange_account = await get_exchange_account_by_id(session, agent.exchange_account_id)
        if not exchange_account or exchange_account.user_id != user_id:
            return False, "绑定的交易所账户不存在或不属于当前用户"
        
        if not exchange_account.enabled:
            return False, "交易所账户已禁用"
        
        if exchange_account.read_only:
            return False, "交易所账户为只读模式，无法进行实盘交易"

        cfg = agent.strategy_config or {}
        from decision.types import resolve_decision_mode
        if resolve_decision_mode(cfg) == "trader":
            from app.v1.services.managed_llm_service import build_decision_llm
            llm, _, _ = await build_decision_llm(
                session, cfg, agent_llm_model_id=agent.llm_model_id
            )
            if llm is None:
                return False, "决策 LLM 模型不可用，请先在策略或 Agent 中选择有效的托管模型"
        
        await update_trading_agent_status(
            session=session,
            agent_id=agent_id,
            status=TradingAgentStatus.RUNNING,
            last_run_at=datetime.now(timezone.utc).replace(tzinfo=None)
        )
        
        await create_agent_operation(
            session=session,
            agent_id=agent_id,
            operation_type=OperationType.OTHER,
            reason="Agent 启动",
            result=OperationResult.SUCCESS,
        )
        
        if register_scheduler:
            await self.register_started_agent(agent_id)
        
        return True, "Agent 已启动"

    async def register_started_agent(self, agent_id: str) -> None:
        """在 DB 事务提交后再注册到实盘调度器，确保新会话立即可见 RUNNING 状态。"""
        from app.v1.services.live_trading_scheduler import get_live_trading_scheduler
        scheduler = get_live_trading_scheduler()
        if scheduler and scheduler.is_running:
            added = await scheduler.add_agent(agent_id)
            logger.info(f"启动交易 Agent 并加入调度器: {agent_id}, added={added}")
        else:
            logger.info(f"启动交易 Agent (调度器未运行): {agent_id}")

    async def notify_agent_config_updated(self, agent_id: str) -> None:
        """在 DB 事务提交后热更新正在运行中的 Agent 配置。"""
        from app.v1.services.live_trading_scheduler import get_live_trading_scheduler
        scheduler = get_live_trading_scheduler()
        if scheduler and scheduler.is_running:
            await scheduler.reload_agent(agent_id)
    
    async def stop(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        close_positions: bool = False,
        cancel_pending_orders: bool = True,
    ) -> Tuple[bool, str]:
        """
        停止交易 Agent。
        - close_positions=True：无论调度器是否在运行，均直接执行撤单与合约全平，并如实汇报平仓结果。
        - close_positions=False 且 cancel_pending_orders=True：仅自动撤销本 Agent 托管的在途普通入场挂单，
          不动持仓、不动止盈止损保护单（algo）、不动其他 Agent 或手动挂单；撤单失败不阻塞停止状态更新。
        """
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "Agent 不存在"
        
        if agent.status == TradingAgentStatus.STOPPED and not close_positions:
            return False, "Agent 已停止"
        
        from app.v1.services.live_trading_scheduler import get_live_trading_scheduler
        scheduler = get_live_trading_scheduler()

        if scheduler and scheduler.is_running:
            await scheduler.remove_agent(agent_id)

        close_errors: List[str] = []
        closed_any = False
        cancelled_entry_orders: List[Dict[str, Any]] = []
        cancel_entry_errors: List[str] = []
        if close_positions:
            if not agent.exchange_account_id:
                close_errors.append("Agent 未绑定交易所账户，无法平仓")
            else:
                try:
                    from app.v1.services.live_trading_executor import create_live_executor
                    executor = await create_live_executor(session, agent)
                    cfg = agent.strategy_config or {}
                    symbols = list(cfg.get("symbols") or [])
                    # 同时检查账户上可能存在的未列入 symbols 的持仓不做误平，只处理本 Agent 授权标的
                    for symbol in symbols:
                        try:
                            await executor.cancel_all_pending_orders(symbol)
                        except Exception as exc:
                            close_errors.append(f"{symbol} 撤单失败: {exc}")
                        try:
                            results, errs = await executor.close_all_positions(symbol)
                            if results:
                                closed_any = True
                            close_errors.extend(errs)
                        except Exception as exc:
                            close_errors.append(f"{symbol} 平仓失败: {exc}")
                    await executor.save_runtime_state(session)
                except Exception as exc:
                    close_errors.append(f"平仓初始化失败: {exc}")
                    logger.error(f"Agent {agent_id} 平仓失败: {exc}")
        elif cancel_pending_orders and agent.exchange_account_id:
            try:
                from app.v1.services.live_trading_executor import create_live_executor
                executor = await create_live_executor(session, agent)
                cfg = agent.strategy_config or {}
                symbols = list(cfg.get("symbols") or [])
                if hasattr(executor, "cancel_agent_entry_pending_orders"):
                    cancelled_entry_orders, cancel_entry_errors = await executor.cancel_agent_entry_pending_orders(
                        session, symbols=symbols
                    )
            except Exception as exc:
                cancel_entry_errors.append(f"在途挂单撤销初始化失败: {exc}")
                logger.warning(f"Agent {agent_id} 停止时撤销在途入场挂单异常: {exc}")

        await update_trading_agent_status(
            session=session,
            agent_id=agent_id,
            status=TradingAgentStatus.STOPPED
        )

        if close_positions and close_errors:
            err_msg = "; ".join(close_errors)
            await create_agent_operation(
                session=session,
                agent_id=agent_id,
                operation_type=OperationType.OTHER,
                reason=f"Agent 停止（平仓部分/全部失败）: {err_msg}",
                result=OperationResult.FAILED,
                error_message=err_msg,
            )
            logger.error(f"停止交易 Agent {agent_id} 但平仓存在失败: {err_msg}")
            return False, f"Agent 已停止，但平仓未完全成功，请立即在交易所核查: {err_msg}"

        reason_parts: List[str] = []
        if close_positions:
            reason_parts.append("已撤单并平仓")
        else:
            if cancelled_entry_orders:
                reason_parts.append(f"已自动撤销 {len(cancelled_entry_orders)} 笔在途入场挂单")
            if cancel_entry_errors:
                reason_parts.append(f"在途挂单撤销存在异常，请在交易所核查: {'; '.join(cancel_entry_errors)}")
        reason_suffix = f" ({'；'.join(reason_parts)})" if reason_parts else ""
        await create_agent_operation(
            session=session,
            agent_id=agent_id,
            operation_type=OperationType.OTHER,
            reason=f"Agent 停止{reason_suffix}",
            result=OperationResult.SUCCESS,
            error_message="; ".join(cancel_entry_errors) if cancel_entry_errors else None,
        )

        logger.info(
            f"停止交易 Agent: {agent_id}, close_positions={close_positions}, "
            f"closed_any={closed_any}, cancelled_entry={len(cancelled_entry_orders)}, "
            f"cancel_entry_errors={len(cancel_entry_errors)}"
        )
        return True, f"Agent 已停止{reason_suffix}"
    
    async def update_strategy_config(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        strategy_config: Dict[str, Any]
    ) -> Tuple[bool, Optional[TradingAgentModel]]:
        """更新策略配置"""
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, None
        
        updated_agent = await update_trading_agent(
            session=session,
            agent_id=agent_id,
            data={'strategy_config': strategy_config}
        )
        
        logger.info(f"更新 Agent 策略配置: {agent_id}")
        return True, updated_agent
    
    async def get_operations(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        limit: int = 50
    ) -> Tuple[List[AgentOperationModel], int]:
        """获取操作记录"""
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return [], 0
        
        operations = await get_agent_operations(
            session=session,
            agent_id=agent_id,
            limit=limit
        )
        total = await count_agent_operations(session=session, agent_id=agent_id)
        return operations, total
    
    async def get_profit_curve(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        period: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> List[AgentProfitRecordModel]:
        """获取收益曲线（支持 all/1d/7d/30d/90d 或自定义起止日期 YYYY-MM-DD）"""
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return []

        start_time: Optional[datetime] = None
        end_time: Optional[datetime] = None
        if start_date or end_date:
            if start_date:
                try:
                    start_time = datetime.strptime(start_date.strip()[:10], "%Y-%m-%d")
                except ValueError:
                    start_time = None
            if end_date:
                try:
                    end_time = datetime.strptime(end_date.strip()[:10], "%Y-%m-%d").replace(
                        hour=23, minute=59, second=59
                    )
                except ValueError:
                    end_time = None
        elif period and period != "all":
            from datetime import timedelta
            now = datetime.now()
            period_map = {
                '1d': timedelta(days=1),
                '7d': timedelta(days=7),
                '30d': timedelta(days=30),
                '90d': timedelta(days=90),
            }
            if period in period_map:
                start_time = now - period_map[period]

        records = await get_agent_profit_records(
            session=session,
            agent_id=agent_id,
            start_time=start_time,
            end_time=end_time,
        )
        return records

    async def build_trading_analysis_context_for_agent(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str,
        as_of: Optional[datetime] = None,
        readonly: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """
        按 Agent 当前 strategy_config 从数据库组装消息面/技术面文本，供实盘调度或调试调用。
        """
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return None
        cfg = agent.strategy_config or {}
        symbols = cfg.get("symbols") if isinstance(cfg.get("symbols"), list) else []
        return await build_trading_analysis_context(
            session, user_id, cfg, symbols or [], as_of=as_of, readonly=readonly
        )

    def get_live_status(self, agent_id: str) -> Optional[Dict[str, Any]]:
        """
        获取 Agent 的实盘运行状态
        
        Returns:
            运行状态信息，包括：
            - state: 当前状态 (idle/running/error/cooldown)
            - last_decision_time: 上次决策时间
            - next_decision_time: 下次决策时间
            - consecutive_errors: 连续错误次数
            - last_error: 最后错误信息
        """
        from app.v1.services.live_trading_scheduler import get_live_trading_scheduler
        scheduler = get_live_trading_scheduler()
        if not scheduler:
            return None
        return scheduler.get_agent_status(agent_id)

    async def get_live_account_snapshot(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str
    ) -> Optional[Dict[str, Any]]:
        """
        获取 Agent 绑定账户的实时快照
        
        Returns:
            账户快照，包括余额、持仓、价格等
        """
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return None
        
        if not agent.exchange_account_id:
            return None
        
        try:
            from app.v1.services.live_trading_executor import create_live_executor
            executor = await create_live_executor(session, agent, allow_read_only=True)
            
            cfg = agent.strategy_config or {}
            symbols = cfg.get("symbols", [])
            
            snapshot = await executor.get_account_snapshot(
                symbols,
                session=session,
                fetch_klines=False,
                maintain_orders=False,
            )
            
            return {
                "timestamp": snapshot.timestamp.isoformat(),
                "equity": str(snapshot.equity),
                "availableBalance": str(snapshot.available_balance),
                "peakEquity": str(snapshot.peak_equity),
                "positions": snapshot.positions,
                "pendingOrders": snapshot.pending_orders,
                "prices": {k: str(v) for k, v in snapshot.prices.items()},
            }
        except Exception as e:
            logger.error(f"获取账户快照失败: {e}")
            return None

    async def trigger_manual_decision(
        self,
        session: AsyncSession,
        agent_id: str,
        user_id: str
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """
        手动触发一次交易决策并经过实际执行路径（与后台调度器共用单 Agent 互斥锁）。
        """
        agent = await get_trading_agent_by_id_and_user(session, agent_id, user_id)
        if not agent:
            return False, "Agent 不存在", None
        
        if agent.status != TradingAgentStatus.RUNNING:
            return False, "Agent 未运行", None

        from app.v1.services.live_trading_scheduler import get_agent_execution_lock
        lock = get_agent_execution_lock(agent_id)
        async with lock:
            try:
                from app.v1.services.live_trading_executor import create_live_executor
                from app.v1.schemas.trading_agent_schema import expand_strategy_config
                from agent_applications.service_agents.trading_decision_agent import TradingDecisionAgent
                from app.v1.services.managed_llm_service import build_decision_llm
                from decision.rule_context_builder import build_rule_decision_context
                from decision.types import resolve_decision_mode
                from trader.event_store import SqlTraderEventStore
                from trader.state_store import SqlTraderStateStore
                
                raw_cfg = agent.strategy_config or {}
                interval = str(
                    raw_cfg.get("technicalAnalysisTimeframe")
                    or raw_cfg.get("interval")
                    or "15m"
                ).strip().lower()
                cfg = expand_strategy_config(raw_cfg, interval=interval)
                agent.strategy_config = cfg

                executor = await create_live_executor(session, agent)
                symbols = cfg.get("symbols", [])
                decision_mode = resolve_decision_mode(cfg)
                
                account_snapshot = await executor.get_account_snapshot(
                    symbols,
                    session=session,
                    fetch_klines=True,
                    maintain_orders=True,
                )
                await session.commit()
                live_account = executor.build_live_account(account_snapshot)
                market_snapshot = executor.build_market_snapshot(account_snapshot)
                
                if decision_mode == "rule":
                    analysis_context = build_rule_decision_context(
                        market_snapshot,
                        cfg,
                        symbols,
                    )
                else:
                    analysis_context = await build_trading_analysis_context(
                        session=session,
                        user_id=user_id,
                        strategy_config=cfg,
                        symbols=symbols,
                        as_of=datetime.now(timezone.utc),
                        market_snapshot=market_snapshot,
                    )
                    analysis_context["open_orders"] = list(
                        account_snapshot.pending_orders or []
                    )
                
                llm = None
                managed_model_id = None
                managed_model_name = None
                if decision_mode == "trader":
                    llm, managed_model_id, managed_model_name = await build_decision_llm(
                        session,
                        cfg,
                        agent_llm_model_id=agent.llm_model_id,
                    )
                    if managed_model_id is not None:
                        cfg = dict(cfg)
                        cfg["_managedDecisionLlmModelId"] = managed_model_id
                        cfg["_managedDecisionLlmModelName"] = managed_model_name

                    cfg = dict(cfg)
                    trader_config = dict(cfg.get("traderConfig") or {})
                    trader_config["stateScope"] = "live"
                    trader_config["sessionId"] = f"live:{agent.id}"
                    cfg["traderConfig"] = trader_config

                state_store = None
                event_store = None
                if decision_mode == "trader":
                    isolated_sessions = async_sessionmaker(
                        session.bind, expire_on_commit=False, autoflush=False
                    )
                    state_store = SqlTraderStateStore(isolated_sessions, agent.id)
                    event_store = SqlTraderEventStore(isolated_sessions)
                
                decision_agent = TradingDecisionAgent(
                    agent_id=agent.id,
                    agent_name=f"Manual-{agent.name}",
                    llm=llm,
                    strategy_config=cfg,
                    state_store=state_store,
                    event_store=event_store,
                )
                
                decision_call = decision_agent.make_decision(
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
                else:
                    decision = await decision_call
                
                success, error, _ = await executor.execute_decision(
                    session=session,
                    decision=decision,
                    account_snapshot=account_snapshot,
                )
                
                if success:
                    return True, f"决策执行成功: {decision.get('action')}", decision
                return False, f"决策执行失败: {error}", decision
                    
            except Exception as e:
                logger.error(f"手动触发决策失败: {e}")
                return False, str(e), None

    async def get_exchange_info_map(
        self,
        session: AsyncSession,
        exchange_ids: List[Optional[str]],
    ) -> Dict[str, Dict[str, Any]]:
        """批量查询交易所账号展示信息（名称、交易所、实盘/模拟盘环境、脱敏 Key）。"""
        ids = [eid for eid in {x for x in exchange_ids if x}]
        if not ids:
            return {}
        from models.inner_models.exchange_account_model import ExchangeAccountModel

        result = await session.execute(
            select(ExchangeAccountModel).where(ExchangeAccountModel.id.in_(ids))
        )
        accounts = result.scalars().all()
        info_map: Dict[str, Dict[str, Any]] = {}
        for acc in accounts:
            is_sandbox = bool(getattr(acc, "is_sandbox", False))
            exchange_val = acc.exchange.value if acc.exchange else None
            default_name = f"{exchange_val.upper()} 账户" if exchange_val else "交易所账户"
            info_map[str(acc.id)] = {
                "exchange": exchange_val,
                "remark": (acc.remark or "").strip() or default_name,
                "isSandbox": is_sandbox,
                "environment": "sandbox" if is_sandbox else "live",
                "apiKeyMasked": acc.get_api_key_masked(),
                "readOnly": bool(acc.read_only),
            }
        return info_map

    def model_to_response(
        self, 
        agent: TradingAgentModel,
        exchange_info: Optional[Dict] = None,
        llm_model_info: Optional[Dict] = None
    ) -> dict:
        """将模型转换为响应格式"""
        strategy_config = None
        if agent.strategy_config:
            try:
                strategy_config = StrategyConfigSchema(**agent.strategy_config).model_dump()
            except Exception:
                strategy_config = agent.strategy_config
        
        return {
            "id": agent.id,
            "name": agent.name,
            "exchangeId": agent.exchange_account_id,
            "exchange": exchange_info.get('exchange') if exchange_info else None,
            "exchangeAccountName": exchange_info.get('remark') if exchange_info else None,
            "exchangeIsSandbox": exchange_info.get('isSandbox') if exchange_info else None,
            "exchangeEnvironment": exchange_info.get('environment') if exchange_info else None,
            "exchangeApiKeyMasked": exchange_info.get('apiKeyMasked') if exchange_info else None,
            "exchangeReadOnly": exchange_info.get('readOnly') if exchange_info else None,
            "llmModelId": agent.llm_model_id,
            "llmModelName": llm_model_info.get('name') if llm_model_info else None,
            "status": agent.status.value,
            "remark": agent.remark,
            "isPinned": bool(getattr(agent, "is_pinned", False)),
            "lastRunAt": agent.last_run_at.isoformat() if agent.last_run_at else None,
            "createdAt": agent.created_at.isoformat(),
            "updatedAt": agent.updated_at.isoformat() if agent.updated_at else None,
            "strategyConfig": strategy_config
        }
    
    def operation_to_response(self, operation: AgentOperationModel) -> dict:
        """将操作记录模型转换为响应格式"""
        return {
            "id": operation.id,
            "agentId": operation.agent_id,
            "type": operation.type.value,
            "symbol": operation.symbol,
            "side": operation.side,
            "quantity": operation.quantity,
            "price": operation.price,
            "reason": operation.reason,
            "result": operation.result.value if operation.result else None,
            "createdAt": operation.created_at.isoformat(),
            "chainOfThought": operation.chain_of_thought
        }
    
    def profit_record_to_response(self, record: AgentProfitRecordModel) -> dict:
        """将收益记录模型转换为响应格式（含开启 Agent 后的累计盈亏与累计收益率）"""
        cum_rate: Optional[str] = None
        if record.cumulative is not None and record.equity is not None:
            base_eq = record.equity - record.cumulative
            if base_eq > 0:
                cum_rate = f"{(record.cumulative / base_eq * 100):.4f}"
        return {
            "time": record.record_time.isoformat(),
            "value": str(record.value),
            "cumulative": str(record.cumulative) if record.cumulative is not None else None,
            "cumulativeRate": cum_rate,
            "equity": str(record.equity) if record.equity is not None else None,
            "unrealizedPnl": str(record.unrealized_pnl) if record.unrealized_pnl is not None else None,
            "unrealizedPnlRate": str(record.unrealized_pnl_rate) if record.unrealized_pnl_rate is not None else None,
        }
