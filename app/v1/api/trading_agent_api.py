#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
交易 Agent 管理 API
"""
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Body, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.public.dependencies.database import get_db_session
from app.public.dependencies.auth import get_current_user
from app.public.dependencies.response import ApiResponse, ResponseCode
from models.inner_models.user_model import UserModel
from models.inner_models.trading_agent_model import TradingAgentStatus
from app.v1.services.trading_agent_service import TradingAgentService
from app.v1.schemas.trading_agent_schema import (
    CreateTradingAgentRequest,
    UpdateTradingAgentRequest,
    UpdateStrategyConfigRequest,
    StrategyConfigSchema
)


router = APIRouter(prefix="/trading-agents", tags=["交易Agent管理"])

_service = TradingAgentService()


def get_trading_agent_service() -> TradingAgentService:
    """获取交易 Agent 服务实例"""
    return _service


@router.get("", summary="获取交易 Agent 列表")
async def get_trading_agent_list(
    status: Optional[TradingAgentStatus] = Query(None, description="运行状态"),
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service)
):
    """
    获取当前用户的交易 Agent 列表
    
    - **status**: 可选，筛选运行状态 (running/stopped)
    """
    try:
        agents, total = await service.get_list(
            session=session,
            user_id=current_user.id,
            status=status,
        )
        
        exchange_map = await service.get_exchange_info_map(
            session, [agent.exchange_account_id for agent in agents]
        )
        agent_list = [
            service.model_to_response(
                agent,
                exchange_info=exchange_map.get(str(agent.exchange_account_id))
                if agent.exchange_account_id
                else None,
            )
            for agent in agents
        ]
        
        return ApiResponse.success_response(
            msg="获取成功",
            data={"list": agent_list, "total": total}
        )
    except Exception as e:
        return ApiResponse.failed_response(
            msg=f"获取列表失败: {str(e)}",
            code=ResponseCode.SYSTEM_ERROR.value
        )


@router.get("/{agent_id}", summary="获取交易 Agent 详情")
async def get_trading_agent_detail(
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service)
):
    """
    获取指定交易 Agent 的详细信息
    """
    try:
        agent = await service.get_by_id(
            session=session,
            agent_id=agent_id,
            user_id=current_user.id
        )
        
        if not agent:
            return ApiResponse.failed_response(
                msg="Agent 不存在",
                code=ResponseCode.NOT_FOUND.value
            )
        
        exchange_map = await service.get_exchange_info_map(
            session, [agent.exchange_account_id]
        )
        return ApiResponse.success_response(
            msg="获取成功",
            data=service.model_to_response(
                agent,
                exchange_info=exchange_map.get(str(agent.exchange_account_id))
                if agent.exchange_account_id
                else None,
            )
        )
    except Exception as e:
        return ApiResponse.failed_response(
            msg=f"获取详情失败: {str(e)}",
            code=ResponseCode.SYSTEM_ERROR.value
        )


@router.post("", summary="创建交易 Agent")
async def create_trading_agent(
    request: CreateTradingAgentRequest,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service)
):
    """
    创建新的交易 Agent
    """
    try:
        strategy_config = None
        if request.strategyConfig:
            strategy_config = request.strategyConfig.model_dump()
        
        agent = await service.create(
            session=session,
            user_id=current_user.id,
            name=request.name,
            exchange_account_id=request.exchangeId,
            llm_model_id=request.llmModelId,
            strategy_config=strategy_config,
            remark=request.remark
        )
        
        await session.commit()
        exchange_map = await service.get_exchange_info_map(
            session, [agent.exchange_account_id]
        )
        return ApiResponse.success_response(
            msg="创建成功",
            data=service.model_to_response(
                agent,
                exchange_info=exchange_map.get(str(agent.exchange_account_id))
                if agent.exchange_account_id
                else None,
            )
        )
    except Exception as e:
        await session.rollback()
        return ApiResponse.failed_response(
            msg=f"创建失败: {str(e)}",
            code=ResponseCode.SYSTEM_ERROR.value
        )


@router.put("/{agent_id}", summary="更新交易 Agent")
async def update_trading_agent(
    agent_id: str,
    request: UpdateTradingAgentRequest,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service)
):
    """
    更新指定交易 Agent 的信息
    """
    try:
        strategy_config = None
        if request.strategyConfig:
            strategy_config = request.strategyConfig.model_dump()
        
        agent = await service.update(
            session=session,
            agent_id=agent_id,
            user_id=current_user.id,
            name=request.name,
            exchange_account_id=request.exchangeId,
            llm_model_id=request.llmModelId,
            strategy_config=strategy_config,
            remark=request.remark
        )
        
        if not agent:
            return ApiResponse.failed_response(
                msg="Agent 不存在",
                code=ResponseCode.NOT_FOUND.value
            )
        
        await session.commit()
        await service.notify_agent_config_updated(agent_id)
        exchange_map = await service.get_exchange_info_map(
            session, [agent.exchange_account_id]
        )
        
        return ApiResponse.success_response(
            msg="更新成功",
            data=service.model_to_response(
                agent,
                exchange_info=exchange_map.get(str(agent.exchange_account_id))
                if agent.exchange_account_id
                else None,
            )
        )
    except Exception as e:
        await session.rollback()
        return ApiResponse.failed_response(
            msg=f"更新失败: {str(e)}",
            code=ResponseCode.SYSTEM_ERROR.value
        )


@router.delete("/{agent_id}", summary="删除交易 Agent")
async def delete_trading_agent(
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service)
):
    """
    删除指定交易 Agent
    
    注意：运行中的 Agent 无法删除，需要先停止
    """
    try:
        result = await service.delete(
            session=session,
            agent_id=agent_id,
            user_id=current_user.id
        )
        
        if not result:
            return ApiResponse.failed_response(
                msg="Agent 不存在或正在运行中",
                code=ResponseCode.FAILED.value
            )
        
        await session.commit()
        
        return ApiResponse.success_response(msg="删除成功")
    except Exception as e:
        await session.rollback()
        return ApiResponse.failed_response(
            msg=f"删除失败: {str(e)}",
            code=ResponseCode.SYSTEM_ERROR.value
        )


@router.post("/{agent_id}/start", summary="启动交易 Agent")
async def start_trading_agent(
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service)
):
    """
    启动指定交易 Agent
    """
    try:
        success, message = await service.start(
            session=session,
            agent_id=agent_id,
            user_id=current_user.id,
            register_scheduler=False,
        )
        
        if not success:
            return ApiResponse.failed_response(
                msg=message,
                code=ResponseCode.FAILED.value
            )
        
        await session.commit()
        await service.register_started_agent(agent_id)
        
        return ApiResponse.success_response(
            msg=message,
            data={"success": True, "message": message}
        )
    except Exception as e:
        await session.rollback()
        return ApiResponse.failed_response(
            msg=f"启动失败: {str(e)}",
            code=ResponseCode.SYSTEM_ERROR.value
        )


@router.post("/{agent_id}/pin", summary="置顶/取消置顶 Agent（设为默认进入）")
async def pin_trading_agent(
    agent_id: str,
    body: Optional[Dict[str, Any]] = Body(default=None),
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service),
):
    """置顶指定交易 Agent（同用户仅保留一个置顶，作为进入 Agent 交易页时的默认 Agent），传 pinned=false 可取消置顶。"""
    try:
        pinned = True if body is None or body.get("pinned") is None else bool(body.get("pinned"))
        agent = await service.set_pinned(
            session=session,
            agent_id=agent_id,
            user_id=current_user.id,
            pinned=pinned,
        )
        if not agent:
            return ApiResponse.failed_response(
                msg="Agent 不存在",
                code=ResponseCode.NOT_FOUND.value,
            )
        await session.commit()
        return ApiResponse.success_response(
            msg="已置顶并设为默认进入" if agent.is_pinned else "已取消置顶",
            data={"id": agent.id, "isPinned": bool(agent.is_pinned)},
        )
    except Exception as e:
        await session.rollback()
        return ApiResponse.failed_response(
            msg=f"更新置顶状态失败: {str(e)}",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.post("/{agent_id}/stop", summary="停止交易 Agent")
async def stop_trading_agent(
    agent_id: str,
    close_positions: bool = Query(False, description="是否同时平掉所有持仓"),
    cancel_pending_orders: bool = Query(True, description="停止时是否自动撤销本 Agent 托管的在途入场挂单（不影响持仓止盈止损保护单）"),
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service)
):
    """
    停止指定交易 Agent
    
    - **close_positions**: 是否同时平掉所有持仓并撤销未成交订单
    - **cancel_pending_orders**: 停止时是否自动撤销本 Agent 托管的在途入场挂单（不影响持仓止盈止损保护单）
    """
    try:
        success, message = await service.stop(
            session=session,
            agent_id=agent_id,
            user_id=current_user.id,
            close_positions=close_positions,
            cancel_pending_orders=cancel_pending_orders,
        )
        
        if not success:
            # 若 stop 过程中已经更新状态并记录了失败操作，仍提交状态以防 Agent 继续跑单
            await session.commit()
            return ApiResponse.failed_response(
                msg=message,
                code=ResponseCode.FAILED.value
            )
        
        await session.commit()
        
        return ApiResponse.success_response(
            msg=message,
            data={"success": True, "message": message}
        )
    except Exception as e:
        await session.rollback()
        return ApiResponse.failed_response(
            msg=f"停止失败: {str(e)}",
            code=ResponseCode.SYSTEM_ERROR.value
        )


@router.get("/{agent_id}/live-status", summary="获取实盘运行状态")
async def get_live_status(
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service)
):
    """
    获取 Agent 的实盘运行状态（含环境标识与执行模式，严格校验归属权）。
    """
    try:
        agent = await service.get_by_id(
            session=session,
            agent_id=agent_id,
            user_id=current_user.id,
        )
        if not agent:
            return ApiResponse.failed_response(
                msg="Agent 不存在",
                code=ResponseCode.NOT_FOUND.value,
            )

        from app.v1.crud.exchange_account_crud import get_exchange_account_by_id
        from app.v1.services.query_contracts import resolve_account_is_sandbox
        from lib.okx.okx_base import get_okx_transport_health

        okx_health = get_okx_transport_health()
        cfg = agent.strategy_config or {}
        trader_cfg = cfg.get("traderConfig") or {}
        hard_risk = cfg.get("hardRiskPolicy") or {}
        bound_account = (
            await get_exchange_account_by_id(session, agent.exchange_account_id)
            if agent.exchange_account_id
            else None
        )
        environment = "sandbox" if resolve_account_is_sandbox(bound_account) else "live"
        execution_mode = str(trader_cfg.get("executionMode") or "shadow").lower()
        margin_mode = str(cfg.get("marginMode") or "isolated").lower()
        kill_switch = bool(hard_risk.get("killSwitch", False))

        status = service.get_live_status(agent_id)
        if not status:
            return ApiResponse.success_response(
                msg="获取成功",
                data={
                    "inScheduler": False,
                    "environment": environment,
                    "executionMode": execution_mode,
                    "marginMode": margin_mode,
                    "killSwitch": kill_switch,
                    "okxHealth": okx_health,
                    "message": "Agent 未在调度器中运行",
                },
            )

        effective_env = status.get("environment") or environment
        return ApiResponse.success_response(
            msg="获取成功",
            data={
                "inScheduler": True,
                "environment": effective_env,
                "executionMode": execution_mode,
                "marginMode": margin_mode,
                "killSwitch": kill_switch,
                "state": status.get("state"),
                "lastDecisionTime": status.get("last_decision_time"),
                "lastSuccessTime": status.get("last_success_time"),
                "lastTickDurationMs": status.get("last_tick_duration_ms"),
                "nextDecisionTime": status.get("next_decision_time"),
                "consecutiveErrors": status.get("consecutive_errors"),
                "lastError": status.get("last_error"),
                "cooldownUntil": status.get("cooldown_until"),
                "skippedTicksCount": status.get("skipped_ticks_count", 0),
                "lastSkipReason": status.get("last_skip_reason"),
                "lastWakeupTrigger": status.get("last_wakeup_trigger"),
                "lastLlmTime": status.get("last_llm_time"),
                "playbookMode": bool(status.get("playbook_mode", False)),
                "playbookVersion": status.get("playbook_version"),
                "capitalPosture": status.get("capital_posture"),
                "watchingPlansCount": status.get("watching_plans_count", 0),
                "inPositionPlansCount": status.get("in_position_plans_count", 0),
                "lastPlaybookSummary": status.get("last_playbook_summary"),
                "okxHealth": okx_health,
            },
        )
    except Exception as e:
        return ApiResponse.failed_response(
            msg=f"获取状态失败: {str(e)}",
            code=ResponseCode.SYSTEM_ERROR.value
        )


@router.get("/{agent_id}/account-snapshot", summary="获取实时账户快照")
async def get_account_snapshot(
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service)
):
    """
    获取 Agent 绑定交易所账户的实时快照
    
    返回：
    - **timestamp**: 快照时间
    - **equity**: 账户总权益
    - **availableBalance**: 可用余额
    - **positions**: 当前持仓列表
    - **prices**: 配置交易对的当前价格
    """
    try:
        snapshot = await service.get_live_account_snapshot(
            session=session,
            agent_id=agent_id,
            user_id=current_user.id
        )
        
        if not snapshot:
            return ApiResponse.failed_response(
                msg="无法获取账户快照，请检查 Agent 是否绑定了交易所账户",
                code=ResponseCode.FAILED.value
            )
        
        return ApiResponse.success_response(
            msg="获取成功",
            data=snapshot
        )
    except Exception as e:
        return ApiResponse.failed_response(
            msg=f"获取账户快照失败: {str(e)}",
            code=ResponseCode.SYSTEM_ERROR.value
        )


@router.get("/{agent_id}/trader-runtime", summary="获取 AI 交易员当前状态与审计事件")
async def get_trader_runtime(
    agent_id: str,
    limit: int = Query(20, ge=1, le=100, description="回合和事件返回数量"),
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service),
):
    """返回结构化工作记忆、最近 TraderTurn 和事件，不返回隐藏思维链。"""
    try:
        runtime = await service.get_trader_runtime(
            session=session,
            agent_id=agent_id,
            user_id=current_user.id,
            limit=limit,
        )
        if runtime is None:
            return ApiResponse.failed_response(
                msg="Agent 不存在",
                code=ResponseCode.NOT_FOUND.value,
            )
        return ApiResponse.success_response(msg="获取成功", data=runtime)
    except Exception as e:
        return ApiResponse.failed_response(
            msg=f"获取交易员状态失败: {str(e)}",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.post("/{agent_id}/trigger-decision", summary="触发交易决策并执行（可能下单）")
async def trigger_manual_decision(
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service)
):
    """
    手动触发一次决策执行
    
    用于测试或紧急情况下手动触发 Agent 进行一次决策。
    Agent 必须处于运行状态才能触发。
    
    返回决策结果，包括 action、reason、confidence 等。
    """
    try:
        success, message, decision = await service.trigger_manual_decision(
            session=session,
            agent_id=agent_id,
            user_id=current_user.id
        )
        
        await session.commit()
        
        if not success:
            return ApiResponse.failed_response(
                msg=message,
                code=ResponseCode.FAILED.value
            )
        
        return ApiResponse.success_response(
            msg=message,
            data={
                "success": True,
                "decision": decision
            }
        )
    except Exception as e:
        await session.rollback()
        return ApiResponse.failed_response(
            msg=f"触发决策失败: {str(e)}",
            code=ResponseCode.SYSTEM_ERROR.value
        )


@router.get("/{agent_id}/strategy-config", summary="获取策略配置")
async def get_strategy_config(
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service)
):
    """
    获取指定 Agent 的策略配置
    返回用户配置的简化参数
    """
    try:
        agent = await service.get_by_id(
            session=session,
            agent_id=agent_id,
            user_id=current_user.id
        )
        
        if not agent:
            return ApiResponse.failed_response(
                msg="Agent 不存在",
                code=ResponseCode.NOT_FOUND.value
            )
        
        return ApiResponse.success_response(
            msg="获取成功",
            data={"strategyConfig": agent.strategy_config}
        )
    except Exception as e:
        return ApiResponse.failed_response(
            msg=f"获取策略配置失败: {str(e)}",
            code=ResponseCode.SYSTEM_ERROR.value
        )


@router.get("/{agent_id}/strategy-config/full", summary="获取完整策略配置（含推导参数）")
async def get_full_strategy_config(
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service)
):
    """
    获取指定 Agent 的完整策略配置
    包含用户配置的简化参数以及系统自动推导的详细参数
    
    推导参数包括：
    - maxPositionRatio: 最大持仓比例
    - maxDailyTrades: 单日最大交易次数
    - priceDeviationUpper/Lower: 挂单价格偏离范围
    - leverage: 杠杆倍数
    - holdingPeriodHours: 预期持仓时长
    - analysisTimeframe: 分析K线周期
    - signalSensitivity: 信号敏感度
    - targetProfitAmount: 目标利润绝对值
    - targetProfitPercentage: 目标利润百分比
    """
    try:
        agent = await service.get_by_id(
            session=session,
            agent_id=agent_id,
            user_id=current_user.id
        )
        
        if not agent:
            return ApiResponse.failed_response(
                msg="Agent 不存在",
                code=ResponseCode.NOT_FOUND.value
            )
        
        # 获取用户配置
        user_config = agent.strategy_config or {}
        
        # 转换为 Schema 并获取推导参数
        from app.v1.schemas.trading_agent_schema import StrategyConfigSchema
        try:
            config_schema = StrategyConfigSchema(**user_config)
            derived_params = config_schema.get_derived_params()
        except Exception:
            derived_params = {}
        
        return ApiResponse.success_response(
            msg="获取成功",
            data={
                "userConfig": user_config,
                "derivedParams": derived_params,
                "fullConfig": {**user_config, **derived_params}
            }
        )
    except Exception as e:
        return ApiResponse.failed_response(
            msg=f"获取完整策略配置失败: {str(e)}",
            code=ResponseCode.SYSTEM_ERROR.value
        )


@router.put("/{agent_id}/strategy-config", summary="更新策略配置")
async def update_strategy_config(
    agent_id: str,
    request: UpdateStrategyConfigRequest,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service)
):
    """
    更新指定 Agent 的策略配置
    """
    try:
        strategy_config = request.strategyConfig.model_dump()
        
        success, agent = await service.update_strategy_config(
            session=session,
            agent_id=agent_id,
            user_id=current_user.id,
            strategy_config=strategy_config
        )
        
        if not success:
            return ApiResponse.failed_response(
                msg="Agent 不存在",
                code=ResponseCode.NOT_FOUND.value
            )
        
        await session.commit()
        await service.notify_agent_config_updated(agent_id)
        
        return ApiResponse.success_response(
            msg="更新成功",
            data={"success": True}
        )
    except Exception as e:
        await session.rollback()
        return ApiResponse.failed_response(
            msg=f"更新策略配置失败: {str(e)}",
            code=ResponseCode.SYSTEM_ERROR.value
        )


@router.get("/{agent_id}/profit-curve", summary="获取收益曲线")
async def get_profit_curve(
    agent_id: str,
    period: Optional[str] = Query(None, description="时间周期: all/1d/7d/30d/90d"),
    startDate: Optional[str] = Query(None, description="自定义开始日期 YYYY-MM-DD"),
    endDate: Optional[str] = Query(None, description="自定义结束日期 YYYY-MM-DD"),
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service)
):
    """
    获取指定 Agent 开启后的累计盈亏收益曲线数据
    """
    try:
        records = await service.get_profit_curve(
            session=session,
            agent_id=agent_id,
            user_id=current_user.id,
            period=period,
            start_date=startDate,
            end_date=endDate,
        )
        
        points = [service.profit_record_to_response(r) for r in records]
        
        return ApiResponse.success_response(
            msg="获取成功",
            data={"points": points, "period": period}
        )
    except Exception as e:
        return ApiResponse.failed_response(
            msg=f"获取收益曲线失败: {str(e)}",
            code=ResponseCode.SYSTEM_ERROR.value
        )


@router.get("/{agent_id}/operations", summary="获取操作记录")
async def get_operations(
    agent_id: str,
    limit: int = Query(50, description="返回数量限制"),
    period: Optional[str] = Query(None, description="时间周期: 1d/7d/30d/90d"),
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service)
):
    """
    获取指定 Agent 的操作记录（含思维链）
    """
    try:
        operations, total = await service.get_operations(
            session=session,
            agent_id=agent_id,
            user_id=current_user.id,
            limit=limit
        )
        
        operation_list = [service.operation_to_response(op) for op in operations]
        
        return ApiResponse.success_response(
            msg="获取成功",
            data={"list": operation_list, "total": total}
        )
    except Exception as e:
        return ApiResponse.failed_response(
            msg=f"获取操作记录失败: {str(e)}",
            code=ResponseCode.SYSTEM_ERROR.value
        )


@router.get("/{agent_id}/positions", summary="获取当前持仓")
async def get_positions(
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service)
):
    """
    获取 Agent 绑定账户的当前持仓信息
    
    返回持仓列表，每个持仓包含：
    - symbol: 交易对
    - side: 持仓方向 (long/short)
    - size: 持仓数量
    - avgPrice: 开仓均价
    - unrealizedPnl: 未实现盈亏
    - unrealizedPnlRatio: 未实现盈亏比例
    - leverage: 杠杆倍数
    - liquidationPrice: 强平价格
    """
    try:
        agent = await service.get_by_id(
            session=session,
            agent_id=agent_id,
            user_id=current_user.id
        )
        
        if not agent:
            return ApiResponse.failed_response(
                msg="Agent 不存在",
                code=ResponseCode.NOT_FOUND.value
            )
        
        if not agent.exchange_account_id:
            return ApiResponse.success_response(
                msg="获取成功",
                data={"list": [], "total": 0, "message": "Agent 未绑定交易所账户"}
            )
        
        try:
            import asyncio
            from decimal import Decimal
            from app.v1.services.live_trading_executor import create_live_executor, _position_key

            executor = await create_live_executor(session, agent, allow_read_only=True)
            cfg = agent.strategy_config or {}
            symbols = cfg.get("symbols", [])

            await executor.load_runtime_state(session)

            # 仅并发拉取持仓与保护单（不拉取全量 balance/ticker/orders-pending），将耗时从 ~15s 压降至 ~2s 防前端超时
            async def _safe_algos():
                try:
                    return await executor.adapter.get_pending_algo_orders()
                except Exception:
                    return []

            norm_positions, algo_orders = await asyncio.gather(
                executor.adapter.get_swap_positions(symbols or None),
                _safe_algos(),
            )
            algo_by_pos_key = executor._index_algo_orders(algo_orders)

            positions = []
            for norm_pos in norm_positions:
                pos = norm_pos.to_snapshot_dict()
                key = _position_key(norm_pos.symbol, norm_pos.side)
                meta = dict(executor._positions_meta.get(key) or {})
                exchange_algos = algo_by_pos_key.get(key) or []
                if exchange_algos:
                    first_algo = exchange_algos[0]
                    sl_raw = first_algo.get("slTriggerPx")
                    tp_raw = first_algo.get("tpTriggerPx")
                    if sl_raw and not meta.get("stop_loss_price"):
                        try:
                            meta["stop_loss_price"] = float(sl_raw)
                        except (TypeError, ValueError):
                            pass
                    if tp_raw and not meta.get("take_profit_price"):
                        try:
                            meta["take_profit_price"] = float(tp_raw)
                        except (TypeError, ValueError):
                            pass
                    meta["algo_id"] = str(first_algo.get("algoId") or meta.get("algo_id") or "")

                sym = pos.get("symbol") or ""
                qty = Decimal(str(pos.get("quantity") or pos.get("pos") or "0"))
                mark_px = Decimal(str(pos.get("markPx") or pos.get("avgPx") or "0"))
                notional = qty * mark_px
                positions.append({
                    "symbol": sym,
                    "instId": pos.get("instId"),
                    "side": pos.get("side") or pos.get("posSide"),
                    "quantity": str(qty),
                    "size": str(qty),
                    "contracts": pos.get("contracts"),
                    "notional": str(notional.quantize(Decimal("0.01"))) if notional > 0 else "0",
                    "avgPrice": pos.get("avgPx"),
                    "markPrice": str(mark_px) if mark_px > 0 else None,
                    "unrealizedPnl": pos.get("upl"),
                    "unrealizedPnlRatio": pos.get("uplRatio"),
                    "leverage": pos.get("lever"),
                    "liquidationPrice": pos.get("liqPx"),
                    "margin": pos.get("margin"),
                    "marginMode": pos.get("mgnMode"),
                    "stopLossPrice": meta.get("stop_loss_price"),
                    "takeProfitPrice": meta.get("take_profit_price"),
                    "algoId": meta.get("algo_id"),
                })

            return ApiResponse.success_response(
                msg="获取成功",
                data={"list": positions, "total": len(positions)}
            )
        except Exception as e:
            return ApiResponse.success_response(
                msg="获取成功",
                data={"list": [], "total": 0, "message": f"获取持仓失败: {str(e)}"}
            )
    except Exception as e:
        return ApiResponse.failed_response(
            msg=f"获取持仓失败: {str(e)}",
            code=ResponseCode.SYSTEM_ERROR.value
        )


_OKX_POS_CLOSE_TYPE_MAP = {
    "1": "partially_closed",
    "2": "closed",
    "3": "liquidated",
    "4": "partial_liquidated",
    "5": "adl",
    "6": "partial_liquidated",
    "manual": "closed",
    "liquidation": "liquidated",
    "partial_liquidation": "partial_liquidated",
    "adl": "adl",
    "delivery": "delivery",
}


def _normalize_okx_position_history_row(
    row: Dict[str, Any],
    *,
    ct_val: Optional[Any] = None,
) -> Dict[str, Any]:
    """将 OKX /account/positions-history 单条记录标准化为前后端统一结构（张数自动换算为币数量）。"""
    from decimal import Decimal
    from app.v1.services.okx_swap_adapter import format_decimal, _dec, to_canonical_symbol

    inst_id = str(row.get("instId") or "").strip()
    canonical_sym = to_canonical_symbol(inst_id) if inst_id else ""

    raw_dir = str(row.get("direction") or "").strip().lower()
    raw_pos_side = str(row.get("posSide") or "").strip().lower()
    raw_open_max = _dec(row.get("openMaxPos"), "0")
    raw_close_total = _dec(row.get("closeTotalPos"), "0")

    if raw_dir in ("long", "short"):
        side = raw_dir
    elif raw_pos_side in ("long", "short"):
        side = raw_pos_side
    else:
        side = "short" if raw_open_max < 0 else "long"

    contracts = abs(raw_close_total) if raw_close_total != 0 else abs(raw_open_max)
    max_contracts = abs(raw_open_max) if raw_open_max != 0 else contracts

    ct_val_dec = _dec(ct_val, "0") if ct_val is not None else Decimal("0")
    if ct_val_dec > 0:
        base_qty = contracts * ct_val_dec
        max_base_qty = max_contracts * ct_val_dec
    else:
        base_qty = contracts
        max_base_qty = max_contracts

    def _ms_to_iso(ms_val: Any) -> Optional[str]:
        if ms_val is None or str(ms_val).strip() == "":
            return None
        try:
            return datetime.fromtimestamp(int(str(ms_val)) / 1000.0, tz=timezone.utc).isoformat()
        except (ValueError, TypeError, OSError):
            return None

    open_time = _ms_to_iso(row.get("cTime"))
    close_time = _ms_to_iso(row.get("uTime") or row.get("closeTime"))

    raw_realized = row.get("realizedPnl")
    raw_gross = row.get("pnl")
    realized_dec = _dec(raw_realized, "0") if str(raw_realized or "").strip() != "" else _dec(raw_gross, "0")
    gross_dec = _dec(raw_gross, "0") if str(raw_gross or "").strip() != "" else realized_dec
    pnl_ratio_raw = row.get("pnlRatio")
    pnl_ratio_str = None
    if pnl_ratio_raw is not None and str(pnl_ratio_raw).strip() != "":
        try:
            pnl_ratio_str = format_decimal(_dec(pnl_ratio_raw, "0"))
        except Exception:
            pnl_ratio_str = str(pnl_ratio_raw)

    fee_raw = row.get("fee")
    funding_raw = row.get("fundingFee")
    fee_str = format_decimal(_dec(fee_raw, "0")) if str(fee_raw or "").strip() not in ("", "0", "0.0") else None
    funding_str = format_decimal(_dec(funding_raw, "0")) if str(funding_raw or "").strip() not in ("", "0", "0.0") else None

    raw_type = str(row.get("type") or "").strip().lower()
    close_type = _OKX_POS_CLOSE_TYPE_MAP.get(raw_type, "closed")

    return {
        "posId": str(row.get("posId") or ""),
        "symbol": canonical_sym or inst_id,
        "instId": inst_id,
        "side": side,
        "quantity": format_decimal(base_qty),
        "maxQuantity": format_decimal(max_base_qty),
        "contracts": format_decimal(contracts),
        "openAvgPrice": _clean_opt_price(row.get("openAvgPx")) or "0",
        "closeAvgPrice": _clean_opt_price(row.get("closeAvgPx")) or "0",
        "realizedPnl": format_decimal(realized_dec),
        "pnl": format_decimal(gross_dec),
        "pnlRatio": pnl_ratio_str,
        "fee": fee_str,
        "fundingFee": funding_str,
        "leverage": str(row.get("lever") or "").strip() or None,
        "marginMode": str(row.get("mgnMode") or "").strip().lower() or None,
        "closeType": close_type,
        "openTime": open_time,
        "closeTime": close_time,
    }


def _naive_local_to_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """将数据库中使用 datetime.now() 写入的本地无时区时间统一转为 UTC aware datetime。"""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.astimezone(timezone.utc)
    return dt.astimezone(timezone.utc)


def _naive_utc_to_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """将数据库中使用 utcnow/_utc_now().replace(tzinfo=None) 写入的 UTC 无时区时间转为 UTC aware datetime。"""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_iso_to_utc(iso_val: Any) -> Optional[datetime]:
    if not iso_val:
        return None
    if isinstance(iso_val, datetime):
        return _naive_utc_to_utc(iso_val)
    try:
        dt = datetime.fromisoformat(str(iso_val).strip().replace("Z", "+00:00"))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def _okx_row_event_time_utc(row: Dict[str, Any]) -> Optional[datetime]:
    """提取 OKX 历史仓位原始行的时间线时间戳（优先平仓/更新时间 uTime/closeTime，其次开仓时间 cTime）。"""
    ms_val = row.get("uTime") or row.get("closeTime") or row.get("cTime")
    if ms_val is None or str(ms_val).strip() == "":
        return None
    try:
        return datetime.fromtimestamp(int(str(ms_val)) / 1000.0, tz=timezone.utc)
    except (ValueError, TypeError, OSError):
        return None


def _is_position_after_agent_start(
    item: Dict[str, Any],
    started_at_utc: Optional[datetime],
) -> bool:
    """判断标准化历史仓位是否位于开启 Agent 之后的时间线。"""
    if started_at_utc is None:
        return False
    pos_dt = _parse_iso_to_utc(item.get("closeTime") or item.get("openTime"))
    if pos_dt is None:
        return False
    return pos_dt >= started_at_utc


async def _resolve_agent_started_at_utc(
    session: AsyncSession,
    agent: Any,
) -> Optional[datetime]:
    """解析 Agent 首次开启（启动运行）的 UTC 时间戳，用于界定 Agent 开启后的时间线。

    优先级（取可用信号中的最早时间，保证首次启动当次 tick 开平仓不被误过滤）：
    1. agent_operations 表中最早一条成功启动记录（reason == 'Agent 启动'）
    2. trader_live_runtime.created_at（首次实盘运行时状态落库时间）
    3. agent_profit_records 最早一条净值采样时间（与“开启后累计盈亏”曲线基线一致）
    兜底：若以上均缺失但 Agent 已运行过（last_run_at 非空或当前 RUNNING），回退 last_run_at / created_at。
    从未开启过的 Agent 返回 None。
    """
    from sqlalchemy import func as sa_func, select as sa_select
    from models.inner_models.trader_state_model import TraderLiveRuntimeModel
    from models.inner_models.trading_agent_model import (
        AgentOperationModel,
        AgentProfitRecordModel,
        OperationResult,
        OperationType,
    )

    candidates: List[datetime] = []

    try:
        first_start_op = (
            await session.execute(
                sa_select(sa_func.min(AgentOperationModel.created_at)).where(
                    AgentOperationModel.agent_id == agent.id,
                    AgentOperationModel.type == OperationType.OTHER,
                    AgentOperationModel.result == OperationResult.SUCCESS,
                    AgentOperationModel.reason == "Agent 启动",
                )
            )
        ).scalar_one_or_none()
        dt_op = _naive_local_to_utc(first_start_op)
        if dt_op is not None:
            candidates.append(dt_op)
    except Exception:
        pass

    try:
        runtime_created_at = (
            await session.execute(
                sa_select(TraderLiveRuntimeModel.created_at).where(
                    TraderLiveRuntimeModel.agent_id == agent.id
                )
            )
        ).scalar_one_or_none()
        dt_rt = _naive_utc_to_utc(runtime_created_at)
        if dt_rt is not None:
            candidates.append(dt_rt)
    except Exception:
        pass

    try:
        first_profit_time = (
            await session.execute(
                sa_select(sa_func.min(AgentProfitRecordModel.record_time)).where(
                    AgentProfitRecordModel.agent_id == agent.id
                )
            )
        ).scalar_one_or_none()
        dt_pf = _naive_utc_to_utc(first_profit_time)
        if dt_pf is not None:
            candidates.append(dt_pf)
    except Exception:
        pass

    if candidates:
        return min(candidates)

    last_run_at = getattr(agent, "last_run_at", None)
    if last_run_at is not None:
        return _naive_utc_to_utc(last_run_at)

    if getattr(agent, "status", None) == TradingAgentStatus.RUNNING:
        return _naive_local_to_utc(getattr(agent, "created_at", None))

    return None


@router.get("/{agent_id}/positions/history", summary="获取Agent历史仓位")
async def get_agent_positions_history(
    agent_id: str,
    limit: int = Query(50, ge=1, le=100, description="返回数量（最多100条）"),
    symbol: Optional[str] = Query(None, description="可选交易对筛选，如 ETHUSDT"),
    onlyAgentSymbols: bool = Query(True, description="是否仅看当前 Agent 配置的交易对"),
    onlyAfterAgentStart: bool = Query(True, description="是否仅看开启 Agent 之后时间线的历史仓位"),
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service),
):
    """获取 Agent 绑定交易所账户的永续合约历史已平仓位列表及胜率/盈亏统计。"""
    try:
        agent = await service.get_by_id(
            session=session,
            agent_id=agent_id,
            user_id=current_user.id,
        )
        if not agent:
            return ApiResponse.failed_response(
                msg="Agent 不存在",
                code=ResponseCode.NOT_FOUND.value,
            )

        empty_summary = {
            "total": 0,
            "winCount": 0,
            "lossCount": 0,
            "breakevenCount": 0,
            "winRate": 0.0,
            "totalRealizedPnl": "0",
        }
        agent_started_at = await _resolve_agent_started_at_utc(session, agent)
        started_at_iso = agent_started_at.isoformat() if agent_started_at else None

        if not agent.exchange_account_id:
            return ApiResponse.success_response(
                msg="获取成功",
                data={
                    "list": [],
                    "total": 0,
                    "summary": empty_summary,
                    "agentStartedAt": started_at_iso,
                    "onlyAfterAgentStart": onlyAfterAgentStart,
                    "message": "Agent 未绑定交易所账户",
                },
            )

        if onlyAfterAgentStart and agent_started_at is None:
            return ApiResponse.success_response(
                msg="获取成功",
                data={
                    "list": [],
                    "total": 0,
                    "summary": empty_summary,
                    "agentStartedAt": None,
                    "onlyAfterAgentStart": True,
                    "message": "Agent 尚未开启，暂无开启后的历史仓位",
                },
            )

        try:
            import asyncio
            from decimal import Decimal
            from app.v1.services.live_trading_executor import create_live_executor
            from app.v1.services.okx_swap_adapter import to_canonical_symbol

            executor = await create_live_executor(session, agent, allow_read_only=True)
            cfg = agent.strategy_config or {}
            configured_syms = {to_canonical_symbol(s) for s in (cfg.get("symbols") or []) if s}
            query_sym = to_canonical_symbol(symbol) if symbol else None

            raw_rows = await executor.adapter.get_positions_history(
                symbol=query_sym,
                limit=limit,
            )

            # 过滤交易对（默认只看该 Agent 配置的标的）与开启 Agent 后的时间线
            filtered_rows: List[Dict[str, Any]] = []
            for r in raw_rows or []:
                if not isinstance(r, dict):
                    continue
                inst_id = str(r.get("instId") or "")
                canon = to_canonical_symbol(inst_id) if inst_id else ""
                if query_sym and canon != query_sym:
                    continue
                if not query_sym and onlyAgentSymbols and configured_syms and canon not in configured_syms:
                    continue
                if onlyAfterAgentStart:
                    row_dt = _okx_row_event_time_utc(r)
                    if row_dt is None or (agent_started_at is not None and row_dt < agent_started_at):
                        continue
                filtered_rows.append(r)

            # 并发拉取涉及合约的 ctVal 规格，把张数准确换算为币数量
            distinct_syms = sorted(
                {to_canonical_symbol(str(r.get("instId") or "")) for r in filtered_rows if r.get("instId")}
            )

            async def _safe_spec(sym: str):
                try:
                    spec = await executor.adapter.get_instrument_spec(sym)
                    return sym, spec.ct_val
                except Exception:
                    return sym, None

            spec_pairs = await asyncio.gather(*(_safe_spec(s) for s in distinct_syms)) if distinct_syms else []
            ct_val_map = {sym: ct for sym, ct in spec_pairs}

            items: List[Dict[str, Any]] = []
            win_count = 0
            loss_count = 0
            breakeven_count = 0
            total_pnl = Decimal("0")

            for r in filtered_rows:
                inst_id = str(r.get("instId") or "")
                canon = to_canonical_symbol(inst_id) if inst_id else ""
                item = _normalize_okx_position_history_row(r, ct_val=ct_val_map.get(canon))
                if onlyAfterAgentStart and not _is_position_after_agent_start(item, agent_started_at):
                    continue
                items.append(item)

                rpnl = Decimal(str(item["realizedPnl"] or "0"))
                total_pnl += rpnl
                if rpnl > 0:
                    win_count += 1
                elif rpnl < 0:
                    loss_count += 1
                else:
                    breakeven_count += 1

            # 按平仓时间倒序排列
            items.sort(key=lambda x: str(x.get("closeTime") or x.get("openTime") or ""), reverse=True)
            total = len(items)
            win_rate = round(win_count / total * 100.0, 1) if total > 0 else 0.0
            summary = {
                "total": total,
                "winCount": win_count,
                "lossCount": loss_count,
                "breakevenCount": breakeven_count,
                "winRate": win_rate,
                "totalRealizedPnl": str(total_pnl.quantize(Decimal("0.01"))),
            }

            return ApiResponse.success_response(
                msg="获取成功",
                data={
                    "list": items,
                    "total": total,
                    "summary": summary,
                    "agentStartedAt": started_at_iso,
                    "onlyAfterAgentStart": onlyAfterAgentStart,
                },
            )
        except Exception as e:
            return ApiResponse.success_response(
                msg="获取成功",
                data={
                    "list": [],
                    "total": 0,
                    "summary": empty_summary,
                    "agentStartedAt": started_at_iso,
                    "onlyAfterAgentStart": onlyAfterAgentStart,
                    "message": f"获取历史仓位失败: {str(e)}",
                },
            )
    except Exception as e:
        return ApiResponse.failed_response(
            msg=f"获取历史仓位失败: {str(e)}",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


def _clean_opt_price(val: Any) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip()
    if not s or s in ("0", "0.0", "-1", "None", "null"):
        return None
    try:
        from decimal import Decimal
        d = Decimal(s)
        if d <= 0:
            return None
        return format(d.normalize(), "f")
    except Exception:
        return s


def _extract_okx_order_tp_sl(raw: Any) -> tuple[Optional[str], Optional[str]]:
    """从 OKX 原始订单对象（attachAlgoOrds 或顶层 slTriggerPx/tpTriggerPx）提取止盈与止损触发价。"""
    if not isinstance(raw, dict):
        return None, None
    tp_px = _clean_opt_price(raw.get("tpTriggerPx"))
    sl_px = _clean_opt_price(raw.get("slTriggerPx"))
    attach_list = raw.get("attachAlgoOrds")
    if isinstance(attach_list, list):
        for ao in attach_list:
            if not isinstance(ao, dict):
                continue
            if not tp_px:
                tp_px = _clean_opt_price(ao.get("tpTriggerPx"))
            if not sl_px:
                sl_px = _clean_opt_price(ao.get("slTriggerPx"))
    return tp_px, sl_px


def _order_status_bucket(status_val: Any) -> str:
    s = str(status_val or "").strip().lower()
    if s in ("open", "live", "pending", "partial", "partially_filled"):
        return "open"
    if s == "filled":
        return "filled"
    if s in ("cancelled", "canceled"):
        return "cancelled"
    return s or "other"


@router.get("/{agent_id}/orders", summary="获取订单记录")
async def get_orders(
    agent_id: str,
    status: Optional[str] = Query(None, description="状态筛选: all|open|filled|cancelled"),
    page: int = Query(1, description="页码"),
    pageSize: int = Query(20, description="每页数量"),
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service)
):
    """
    获取 Agent 的订单记录（含活动挂单、止盈止损策略单、历史已成交/已撤销订单），支持按状态筛选与止盈止损展示。
    """
    try:
        agent = await service.get_by_id(
            session=session,
            agent_id=agent_id,
            user_id=current_user.id
        )
        
        if not agent:
            return ApiResponse.failed_response(
                msg="Agent 不存在",
                code=ResponseCode.NOT_FOUND.value
            )
        
        if not agent.exchange_account_id:
            return ApiResponse.success_response(
                msg="获取成功",
                data={
                    "list": [],
                    "total": 0,
                    "page": page,
                    "pageSize": pageSize,
                    "statusCounts": {"all": 0, "open": 0, "filled": 0, "cancelled": 0},
                    "message": "Agent 未绑定交易所账户",
                }
            )
        
        try:
            import asyncio
            from sqlalchemy import select as sa_select
            from app.v1.services.live_trading_executor import create_live_executor
            from app.v1.services.okx_swap_adapter import format_decimal, _dec, to_canonical_symbol, to_okx_swap_inst_id
            from models.inner_models.trader_state_model import TraderExecutionEventModel

            executor = await create_live_executor(session, agent, allow_read_only=True)
            cfg = agent.strategy_config or {}
            symbols = cfg.get("symbols", [])
            await executor.load_runtime_state(session)
            orders_meta = dict(getattr(executor, "_orders_meta", None) or {})

            async def _safe_pending_orders():
                try:
                    return await executor.adapter.get_pending_orders(symbols or None)
                except Exception:
                    return []

            async def _safe_pending_algos():
                try:
                    return await executor.adapter.get_pending_algo_orders()
                except Exception:
                    return []

            history_limit = max(30, min(100, int(pageSize or 20) * 2))

            async def _safe_symbol_history(sym: str):
                try:
                    spec = await executor.adapter.get_instrument_spec(sym)
                    hist = await executor.adapter.get_orders_history(sym, limit=history_limit)
                    return sym, spec, (hist or [])
                except Exception:
                    return sym, None, []

            pending_orders, pending_algos, *hist_results = await asyncio.gather(
                _safe_pending_orders(),
                _safe_pending_algos(),
                *(_safe_symbol_history(sym) for sym in symbols),
            )

            # 批量查询本地执行事件，补充每笔订单（含市价历史单）下单时的止盈/止损/杠杆/执行角色元数据
            all_ord_ids: list[str] = []
            for o in pending_orders:
                if o.order_id:
                    all_ord_ids.append(str(o.order_id))
            for _, _, hist in hist_results:
                for row in hist:
                    oid = str(row.get("ordId") or "")
                    if oid:
                        all_ord_ids.append(oid)

            event_meta_by_oid: dict[str, dict[str, Any]] = {}
            if all_ord_ids:
                try:
                    ev_rows = (
                        await session.execute(
                            sa_select(TraderExecutionEventModel)
                            .where(TraderExecutionEventModel.exchange_order_id.in_(list(set(all_ord_ids))))
                            .order_by(TraderExecutionEventModel.occurred_at.desc())
                        )
                    ).scalars().all()
                    for ev in ev_rows:
                        oid = str(ev.exchange_order_id or "")
                        if not oid or oid in event_meta_by_oid:
                            continue
                        payload = ev.payload_json if isinstance(ev.payload_json, dict) else {}
                        dec = payload.get("decision") if isinstance(payload.get("decision"), dict) else {}
                        prot = payload.get("protectiveOrder") if isinstance(payload.get("protectiveOrder"), dict) else {}
                        event_meta_by_oid[oid] = {
                            "stop_loss_price": _clean_opt_price(
                                prot.get("stopLossPrice") or dec.get("stop_loss_price")
                            ),
                            "take_profit_price": _clean_opt_price(
                                prot.get("takeProfitPrice") or dec.get("take_profit_price") or dec.get("tp1_price")
                            ),
                            "leverage": dec.get("leverage"),
                            "action": dec.get("action"),
                            "execution_role": dec.get("execution_role"),
                            "reason": dec.get("reason"),
                        }
                except Exception:
                    pass

            def _merge_meta(order_id: str, raw_obj: Any) -> dict[str, Any]:
                okx_tp, okx_sl = _extract_okx_order_tp_sl(raw_obj)
                om = orders_meta.get(order_id) or {}
                em = event_meta_by_oid.get(order_id) or {}
                sl_px = okx_sl or _clean_opt_price(om.get("stop_loss_price")) or em.get("stop_loss_price")
                tp_px = okx_tp or _clean_opt_price(om.get("take_profit_price")) or em.get("take_profit_price")
                lever_raw = (raw_obj.get("lever") if isinstance(raw_obj, dict) else None) or om.get("leverage") or em.get("leverage")
                lever_str: Optional[str] = None
                if lever_raw is not None and str(lever_raw).strip() not in ("", "0"):
                    try:
                        lever_str = format(_dec(lever_raw, "0").normalize(), "f").rstrip("0").rstrip(".") or None
                    except Exception:
                        lever_str = str(lever_raw)
                return {
                    "stopLossPrice": sl_px,
                    "takeProfitPrice": tp_px,
                    "leverage": lever_str,
                    "action": om.get("action") or em.get("action"),
                    "executionRole": om.get("execution_role") or em.get("execution_role"),
                }

            all_orders: list[dict[str, Any]] = []
            seen_keys: set[tuple[bool, str]] = set()

            # 1) 活动普通挂单
            for order in pending_orders:
                oid = str(order.order_id or "")
                if not oid or (False, oid) in seen_keys:
                    continue
                seen_keys.add((False, oid))
                raw_obj = order.raw if isinstance(order.raw, dict) else {}
                meta_info = _merge_meta(oid, raw_obj)
                all_orders.append({
                    "id": oid,
                    "orderId": oid,
                    "symbol": order.symbol,
                    "instId": order.inst_id,
                    "side": order.side,
                    "posSide": order.position_side,
                    "action": meta_info["action"],
                    "type": order.order_type,
                    "orderType": order.order_type,
                    "quantity": format_decimal(order.remaining_quantity),
                    "size": format_decimal(order.contracts),
                    "price": format_decimal(order.limit_price) if order.limit_price else None,
                    "avgFilledPrice": _clean_opt_price(raw_obj.get("avgPx")),
                    "status": "open" if order.status == "live" else order.status,
                    "state": order.status,
                    "filledSize": format_decimal(order.filled_quantity),
                    "stopLossPrice": meta_info["stopLossPrice"],
                    "takeProfitPrice": meta_info["takeProfitPrice"],
                    "leverage": meta_info["leverage"],
                    "reduceOnly": bool(order.reduce_only),
                    "executionRole": meta_info["executionRole"],
                    "isAlgoOrder": False,
                    "createdAt": order.created_at or "",
                })

            # 2) 活动止盈止损策略委托单（OCO / Conditional）
            allowed_insts = {to_okx_swap_inst_id(sym) for sym in symbols} if symbols else None
            spec_by_sym = {sym.upper(): spec for sym, spec, _ in hist_results if spec is not None}
            for algo in pending_algos:
                if not isinstance(algo, dict):
                    continue
                algo_id = str(algo.get("algoId") or "")
                inst_id = str(algo.get("instId") or "").upper()
                if not algo_id or not inst_id:
                    continue
                if allowed_insts is not None and inst_id not in allowed_insts:
                    continue
                if (True, algo_id) in seen_keys:
                    continue
                seen_keys.add((True, algo_id))
                sym_canon = to_canonical_symbol(inst_id)
                spec = spec_by_sym.get(sym_canon.upper())
                if spec is None:
                    try:
                        spec = await executor.adapter.get_instrument_spec(inst_id)
                    except Exception:
                        spec = None
                sz_contracts = _dec(algo.get("sz"), "0")
                qty_base = spec.contracts_to_base_qty(sz_contracts) if spec is not None and sz_contracts > 0 else sz_contracts
                tp_px = _clean_opt_price(algo.get("tpTriggerPx"))
                sl_px = _clean_opt_price(algo.get("slTriggerPx"))
                ord_type = str(algo.get("ordType") or "conditional").lower()
                lever_str = _clean_opt_price(algo.get("lever"))
                created_iso = executor.adapter._ms_to_iso(algo.get("cTime")) or ""
                all_orders.append({
                    "id": algo_id,
                    "orderId": algo_id,
                    "symbol": sym_canon,
                    "instId": inst_id,
                    "side": str(algo.get("side") or "").lower(),
                    "posSide": str(algo.get("posSide") or "").lower() or None,
                    "action": None,
                    "type": ord_type,
                    "orderType": ord_type,
                    "quantity": format_decimal(qty_base) if qty_base > 0 else "全仓",
                    "size": str(algo.get("sz") or ""),
                    "price": None,
                    "avgFilledPrice": None,
                    "status": "open",
                    "state": str(algo.get("state") or "live").lower(),
                    "filledSize": "0",
                    "stopLossPrice": sl_px,
                    "takeProfitPrice": tp_px,
                    "leverage": lever_str,
                    "reduceOnly": str(algo.get("reduceOnly") or "true").lower() == "true",
                    "executionRole": "protective_algo",
                    "isAlgoOrder": True,
                    "createdAt": created_iso,
                })

            # 3) 历史订单（已成交 / 已撤销）
            for symbol, spec, history in hist_results:
                if spec is None:
                    continue
                for order in history:
                    oid = str(order.get("ordId") or "")
                    if not oid or (False, oid) in seen_keys:
                        continue
                    seen_keys.add((False, oid))
                    sz_base = spec.contracts_to_base_qty(_dec(order.get("sz"), "0"))
                    filled_base = spec.contracts_to_base_qty(_dec(order.get("accFillSz"), "0"))
                    raw_state = str(order.get("state") or "")
                    norm_status = "cancelled" if raw_state == "canceled" else raw_state
                    created_iso = executor.adapter._ms_to_iso(order.get("cTime")) or ""
                    meta_info = _merge_meta(oid, order)
                    reduce_only = str(order.get("reduceOnly") or "false").lower() == "true"
                    pnl_raw = str(order.get("pnl") or "").strip()
                    pnl_val = pnl_raw if pnl_raw and pnl_raw not in ("0", "0.0") else None
                    fee_raw = str(order.get("fee") or "").strip()
                    fee_val = fee_raw if fee_raw and fee_raw not in ("0", "0.0") else None
                    all_orders.append({
                        "id": oid,
                        "orderId": oid,
                        "symbol": symbol,
                        "instId": order.get("instId"),
                        "side": str(order.get("side") or "").lower(),
                        "posSide": order.get("posSide"),
                        "action": meta_info["action"],
                        "type": str(order.get("ordType") or "").lower(),
                        "orderType": str(order.get("ordType") or "").lower(),
                        "quantity": format_decimal(sz_base),
                        "size": order.get("sz"),
                        "price": _clean_opt_price(order.get("px")) or _clean_opt_price(order.get("avgPx")),
                        "status": norm_status,
                        "state": raw_state,
                        "filledSize": format_decimal(filled_base),
                        "avgFilledPrice": _clean_opt_price(order.get("avgPx")),
                        "stopLossPrice": meta_info["stopLossPrice"],
                        "takeProfitPrice": meta_info["takeProfitPrice"],
                        "leverage": meta_info["leverage"],
                        "reduceOnly": reduce_only,
                        "executionRole": meta_info["executionRole"],
                        "isAlgoOrder": False,
                        "fee": fee_val,
                        "pnl": pnl_val,
                        "createdAt": created_iso,
                        "updatedAt": executor.adapter._ms_to_iso(order.get("uTime")) or "",
                    })

            all_orders.sort(key=lambda x: str(x.get("createdAt") or ""), reverse=True)

            status_counts = {
                "all": len(all_orders),
                "open": sum(1 for o in all_orders if _order_status_bucket(o.get("status")) == "open"),
                "filled": sum(1 for o in all_orders if _order_status_bucket(o.get("status")) == "filled"),
                "cancelled": sum(1 for o in all_orders if _order_status_bucket(o.get("status")) == "cancelled"),
            }

            status_filter = str(status or "").strip().lower()
            if status_filter and status_filter != "all":
                target_bucket = _order_status_bucket(status_filter)
                filtered_orders = [
                    o for o in all_orders
                    if _order_status_bucket(o.get("status")) == target_bucket
                ]
            else:
                filtered_orders = all_orders

            start = (page - 1) * pageSize
            end = start + pageSize
            paged_orders = filtered_orders[start:end]

            return ApiResponse.success_response(
                msg="获取成功",
                data={
                    "list": paged_orders,
                    "total": len(filtered_orders),
                    "page": page,
                    "pageSize": pageSize,
                    "statusCounts": status_counts,
                }
            )
        except Exception as e:
            return ApiResponse.success_response(
                msg="获取成功",
                data={
                    "list": [],
                    "total": 0,
                    "page": page,
                    "pageSize": pageSize,
                    "statusCounts": {"all": 0, "open": 0, "filled": 0, "cancelled": 0},
                    "message": f"获取订单失败: {str(e)}",
                }
            )
    except Exception as e:
        return ApiResponse.failed_response(
            msg=f"获取订单失败: {str(e)}",
            code=ResponseCode.SYSTEM_ERROR.value
        )


from pydantic import BaseModel as _ActionBaseModel, Field as _ActionField


class AgentCancelOrderRequest(_ActionBaseModel):
    symbol: str = _ActionField(..., min_length=1, description="交易对，如 ETHUSDT")
    orderId: str = _ActionField(..., min_length=1, description="交易所订单 ID")
    instId: Optional[str] = _ActionField(default=None, description="可选 OKX 合约 ID，如 ETH-USDT-SWAP")


class AgentClosePositionRequest(_ActionBaseModel):
    symbol: str = _ActionField(..., min_length=1, description="交易对，如 ETHUSDT")
    side: str = _ActionField(..., description="持仓方向：long 或 short")
    ratio: float = _ActionField(default=1.0, gt=0.0, le=1.0, description="平仓比例（0-1，1.0 为全平，0.5 为平半仓）")


@router.post("/{agent_id}/orders/cancel", summary="手动撤销单笔委托")
async def cancel_agent_order(
    agent_id: str,
    request: AgentCancelOrderRequest,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service),
):
    try:
        agent = await service.get_by_id(session=session, agent_id=agent_id, user_id=current_user.id)
        if not agent:
            return ApiResponse.failed_response(msg="Agent 不存在", code=ResponseCode.NOT_FOUND.value)
        if not agent.exchange_account_id:
            return ApiResponse.failed_response(msg="Agent 未绑定交易所账户", code=ResponseCode.FAILED.value)

        from app.v1.crud.trading_agent_crud import create_agent_operation
        from app.v1.services.live_trading_executor import create_live_executor
        from app.v1.services.live_trading_scheduler import get_agent_execution_lock
        from models.inner_models.trading_agent_model import OperationResult, OperationType

        lock = get_agent_execution_lock(agent_id)
        async with lock:
            executor = await create_live_executor(session, agent)
            await executor.load_runtime_state(session)
            target_sym = request.instId or request.symbol
            result = await executor.adapter.cancel_order(target_sym, request.orderId)
            executor._orders_meta.pop(str(request.orderId), None)
            await executor.save_runtime_state(session)
            await create_agent_operation(
                session=session,
                agent_id=agent_id,
                operation_type=OperationType.CANCEL_ORDER,
                symbol=request.symbol,
                reason=f"人工撤单：撤销 {request.symbol} 委托 {request.orderId}",
                result=OperationResult.SUCCESS,
            )
            await session.commit()
        return ApiResponse.success_response(msg="撤单成功", data={"orderId": request.orderId, "raw": result})
    except ValueError as e:
        await session.rollback()
        return ApiResponse.failed_response(msg=str(e), code=ResponseCode.FAILED.value)
    except Exception as e:
        await session.rollback()
        return ApiResponse.failed_response(msg=f"撤单失败: {str(e)}", code=ResponseCode.SYSTEM_ERROR.value)


@router.post("/{agent_id}/orders/cancel-all", summary="一键撤销 Agent 全部未成交委托")
async def cancel_all_agent_orders(
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service),
):
    try:
        agent = await service.get_by_id(session=session, agent_id=agent_id, user_id=current_user.id)
        if not agent:
            return ApiResponse.failed_response(msg="Agent 不存在", code=ResponseCode.NOT_FOUND.value)
        if not agent.exchange_account_id:
            return ApiResponse.failed_response(msg="Agent 未绑定交易所账户", code=ResponseCode.FAILED.value)

        from app.v1.crud.trading_agent_crud import create_agent_operation
        from app.v1.services.live_trading_executor import create_live_executor
        from app.v1.services.live_trading_scheduler import get_agent_execution_lock
        from models.inner_models.trading_agent_model import OperationResult, OperationType

        lock = get_agent_execution_lock(agent_id)
        async with lock:
            executor = await create_live_executor(session, agent)
            await executor.load_runtime_state(session)
            cfg = agent.strategy_config or {}
            symbols = cfg.get("symbols") or []
            pending = await executor.adapter.get_pending_orders(symbols or None)
            cancelled_ids = []
            errors = []
            for order in pending:
                try:
                    await executor.adapter.cancel_order(order.inst_id or order.symbol, order.order_id)
                    executor._orders_meta.pop(str(order.order_id), None)
                    cancelled_ids.append(order.order_id)
                except Exception as exc:
                    errors.append(f"{order.symbol}({order.order_id}): {exc}")
            await executor.save_runtime_state(session)
            if cancelled_ids:
                await create_agent_operation(
                    session=session,
                    agent_id=agent_id,
                    operation_type=OperationType.CANCEL_ORDER,
                    symbol=",".join(sorted({o.symbol for o in pending}))[:64] if pending else None,
                    reason=f"人工一键全撤：已撤销 {len(cancelled_ids)} 笔委托"
                    + (f"（{len(errors)} 笔失败）" if errors else ""),
                    result=OperationResult.PARTIAL if errors else OperationResult.SUCCESS,
                )
            await session.commit()
        if errors and not cancelled_ids:
            return ApiResponse.failed_response(msg=f"撤单失败: {'; '.join(errors)}", code=ResponseCode.FAILED.value)
        msg = f"已撤销 {len(cancelled_ids)} 笔委托" + (f"，但部分失败: {'; '.join(errors)}" if errors else "")
        return ApiResponse.success_response(msg=msg, data={"cancelledIds": cancelled_ids, "errors": errors})
    except ValueError as e:
        await session.rollback()
        return ApiResponse.failed_response(msg=str(e), code=ResponseCode.FAILED.value)
    except Exception as e:
        await session.rollback()
        return ApiResponse.failed_response(msg=f"一键撤单失败: {str(e)}", code=ResponseCode.SYSTEM_ERROR.value)


@router.post("/{agent_id}/positions/close", summary="手动市价平仓（支持平半仓或全平）")
async def close_agent_position(
    agent_id: str,
    request: AgentClosePositionRequest,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    service: TradingAgentService = Depends(get_trading_agent_service),
):
    try:
        side_norm = str(request.side or "").strip().lower()
        if side_norm not in {"long", "short"}:
            return ApiResponse.failed_response(msg="side 仅支持 long 或 short", code=ResponseCode.FAILED.value)

        agent = await service.get_by_id(session=session, agent_id=agent_id, user_id=current_user.id)
        if not agent:
            return ApiResponse.failed_response(msg="Agent 不存在", code=ResponseCode.NOT_FOUND.value)
        if not agent.exchange_account_id:
            return ApiResponse.failed_response(msg="Agent 未绑定交易所账户", code=ResponseCode.FAILED.value)

        from decimal import Decimal
        from app.v1.crud.trading_agent_crud import create_agent_operation
        from app.v1.services.live_trading_executor import create_live_executor
        from app.v1.services.live_trading_scheduler import get_agent_execution_lock
        from app.v1.services.okx_swap_adapter import format_decimal, to_canonical_symbol
        from models.inner_models.trading_agent_model import OperationResult, OperationType

        lock = get_agent_execution_lock(agent_id)
        async with lock:
            executor = await create_live_executor(session, agent)
            canonical_sym = to_canonical_symbol(request.symbol)
            positions = await executor.adapter.get_swap_positions([canonical_sym])
            target_pos = next(
                (p for p in positions if p.side == side_norm and p.contracts > 0),
                None,
            )
            if target_pos is None:
                return ApiResponse.failed_response(
                    msg=f"未找到 {canonical_sym} ({'多' if side_norm == 'long' else '空'}) 活动持仓",
                    code=ResponseCode.FAILED.value,
                )

            is_full = float(request.ratio) >= 0.999
            mgn_mode = target_pos.mgn_mode or executor.margin_mode
            if is_full:
                try:
                    await executor.adapter.cancel_all_algo_orders(canonical_sym, position_side=side_norm)
                except Exception:
                    pass
                action = "close_long" if side_norm == "long" else "close_short"
                res = await executor.adapter.place_swap_order(
                    action=action,
                    symbol=canonical_sym,
                    base_quantity=target_pos.quantity,
                    order_type="market",
                    margin_mode=mgn_mode,
                    exact_contracts=target_pos.contracts,
                )
                executor._positions_meta.pop(f"{canonical_sym}:{side_norm}", None)
            else:
                action = "reduce_long" if side_norm == "long" else "reduce_short"
                reduce_qty = target_pos.quantity * Decimal(str(request.ratio))
                res = await executor.adapter.place_swap_order(
                    action=action,
                    symbol=canonical_sym,
                    base_quantity=reduce_qty,
                    order_type="market",
                    margin_mode=mgn_mode,
                )

            await executor.save_runtime_state(session)
            op_type = (
                (OperationType.CLOSE_LONG if side_norm == "long" else OperationType.CLOSE_SHORT)
                if is_full
                else OperationType.ADJUST
            )
            label = "市价全平" if is_full else f"市价减仓 {int(round(request.ratio * 100))}%"
            await create_agent_operation(
                session=session,
                agent_id=agent_id,
                operation_type=op_type,
                symbol=canonical_sym,
                side="sell" if side_norm == "long" else "buy",
                quantity=format_decimal(res.base_quantity),
                price=format_decimal(res.avg_price) if res.avg_price else None,
                reason=f"人工{label}：{canonical_sym} {'多仓' if side_norm == 'long' else '空仓'}",
                result=OperationResult.SUCCESS,
            )
            await session.commit()

        return ApiResponse.success_response(
            msg=f"{label}成功",
            data={
                "orderId": res.order_id,
                "symbol": canonical_sym,
                "side": side_norm,
                "quantity": format_decimal(res.base_quantity),
                "avgPrice": format_decimal(res.avg_price) if res.avg_price else None,
            },
        )
    except ValueError as e:
        await session.rollback()
        return ApiResponse.failed_response(msg=str(e), code=ResponseCode.FAILED.value)
    except Exception as e:
        await session.rollback()
        return ApiResponse.failed_response(msg=f"平仓失败: {str(e)}", code=ResponseCode.SYSTEM_ERROR.value)


@router.post("/preview-config", summary="预览策略配置推导结果")
async def preview_strategy_config(
    request: StrategyConfigSchema,
    current_user: UserModel = Depends(get_current_user)
):
    """
    预览策略配置的推导结果
    
    用户可以在创建 Agent 前，通过此接口预览系统会如何根据简化参数推导详细的交易策略参数。
    
    **简化配置参数说明：**
    
    1. **symbols** - 交易对列表，如 ["BTCUSDT", "ETHUSDT"]
    2. **tradingStyle** - 交易风格
       - aggressive: 激进（高频率、高仓位、高杠杆）
       - balanced: 均衡（适中的风险收益比）
       - conservative: 稳定（低频率、低仓位、无杠杆）
    3. **initialCapital** - 初始本金(USDT)
    4. **targetProfit** - 目标利润配置
       - type: "fixed"(固定金额) 或 "percentage"(本金百分比)
       - value: 对应的数值
    5. **tradingCycle** - 交易周期
       - short_term: 短线（日内/几天，1小时K线分析）
       - medium_term: 中线（数周，4小时K线分析）
       - long_term: 长线（数月，日K线分析）
    6. **minOrderAmount / maxOrderAmount** - 单次交易金额上下限(USDT)
    """
    try:
        # 获取推导参数
        derived_params = request.get_derived_params()
        user_config = request.model_dump()
        
        return ApiResponse.success_response(
            msg="预览成功",
            data={
                "userConfig": user_config,
                "derivedParams": derived_params,
                "fullConfig": {**user_config, **derived_params},
                "explanation": {
                    "tradingStyle": _get_style_explanation(request.tradingStyle),
                    "tradingCycle": _get_cycle_explanation(request.tradingCycle),
                    "targetProfit": _get_profit_explanation(request.targetProfit, request.initialCapital)
                }
            }
        )
    except Exception as e:
        return ApiResponse.failed_response(
            msg=f"预览失败: {str(e)}",
            code=ResponseCode.SYSTEM_ERROR.value
        )


def _get_style_explanation(style) -> str:
    """获取交易风格说明"""
    from models.inner_models.trading_agent_model import TradingStyle
    explanations = {
        TradingStyle.CONSERVATIVE: "保守风格：0 附加实际杠杆（≤1x 现货等价，名义价值不超过本金），追求稳健低波动",
        TradingStyle.BALANCED: "平衡风格：0~5x 实际杠杆，按大周期顺逆与资金姿态动态调仓，兼顾收益与安全垫",
        TradingStyle.AGGRESSIVE: "激进风格：5~10x 实际杠杆，主趋势波段放大仓位弹性，追求高收益成长",
        TradingStyle.ULTRA_AGGRESSIVE: "超激进风格：≥20x 实际杠杆（上限不超过最大杠杆配置），极高弹性且强制开启防爆仓止损护栏",
    }
    return explanations.get(style, "")


def _get_cycle_explanation(cycle) -> str:
    """获取交易周期说明"""
    from models.inner_models.trading_agent_model import TradingCycle
    explanations = {
        TradingCycle.SHORT_TERM: "短线交易：基于1小时K线分析，预期持仓1天内，高敏感度信号",
        TradingCycle.MEDIUM_TERM: "中线交易：基于4小时K线分析，预期持仓约1周，中等敏感度信号",
        TradingCycle.LONG_TERM: "长线交易：基于日K线分析，预期持仓约1个月，低敏感度信号"
    }
    return explanations.get(cycle, "")


def _get_profit_explanation(target_profit, initial_capital: float) -> str:
    """获取目标利润说明"""
    if target_profit.type == "percentage":
        amount = initial_capital * target_profit.value / 100
        return f"目标利润：本金的{target_profit.value}%，即{amount:.2f} USDT"
    else:
        percentage = (target_profit.value / initial_capital) * 100
        return f"目标利润：{target_profit.value:.2f} USDT，占本金的{percentage:.2f}%"


# ==================== CIO 作战计划表 / 投委会指令 / 复盘 / 经验库 API ====================

from datetime import datetime as _datetime
from pydantic import BaseModel as _PydanticBaseModel, Field as _PydanticField
from app.v1.services.playbook_service import PlaybookService, get_playbook_service


class PlaybookReplanRequest(_PydanticBaseModel):
    scope: str = _PydanticField(default="tactical", description="tactical | strategic")
    reason: str = _PydanticField(default="投委会手动触发重估计划表", max_length=200)


class PlanManualActionRequest(_PydanticBaseModel):
    action: str = _PydanticField(..., description="pause | resume | void")
    reason: str = _PydanticField(default="", max_length=200)


class CreateWakeupTriggerRequest(_PydanticBaseModel):
    kind: str = _PydanticField(..., description="breakout_retest | candle_close | price_cross | scheduled_time")
    purpose: str = _PydanticField(default="replan", description="replan | entry_check | position_guard")
    symbol: Optional[str] = None
    label: str = _PydanticField(default="", max_length=120)
    note: str = _PydanticField(default="", max_length=300)
    direction: Optional[str] = _PydanticField(default=None, description="above | below")
    target_price: Optional[float] = None
    timeframe: Optional[str] = _PydanticField(default="1h", description="15m | 1h | 4h | 1d")
    consecutive_bars: int = _PydanticField(default=1, ge=1, le=5)
    break_direction: Optional[str] = _PydanticField(default=None, description="above | below")
    break_level: Optional[float] = None
    retest_zone_low: Optional[float] = None
    retest_zone_high: Optional[float] = None
    require_break_close: bool = False
    invalidation_price: Optional[float] = None
    wake_at: Optional[_datetime] = None
    wake_after_minutes: Optional[int] = _PydanticField(default=None, ge=1, le=4320)
    linked_plan_id: Optional[str] = None
    expires_hours: int = _PydanticField(default=24, ge=1, le=336)
    one_shot: bool = True
    cooldown_minutes: int = _PydanticField(default=30, ge=5, le=1440)


class CreateDirectiveRequest(_PydanticBaseModel):
    content: str = _PydanticField(..., min_length=1, max_length=10000)
    scope: str = _PydanticField(default="global", description="global | symbol")
    symbol: Optional[str] = None
    expiresAt: Optional[_datetime] = None


class CreateLessonRequest(_PydanticBaseModel):
    title: str = _PydanticField(..., min_length=1, max_length=180)
    rule_text: str = _PydanticField(..., min_length=1, max_length=5000)
    category: str = _PydanticField(default="risk")
    pinned: bool = True


class UpdateLessonRequest(_PydanticBaseModel):
    title: Optional[str] = None
    rule_text: Optional[str] = None
    category: Optional[str] = None
    pinned: Optional[bool] = None
    enabled: Optional[bool] = None


class ManualPlaybookPayloadRequest(_PydanticBaseModel):
    """人工录入 / 外部顶级模型 JSON 导入 / 原地微调主计划请求体。"""
    raw_json: Optional[str] = None
    revision_summary: Optional[str] = None
    strategic_view: Optional[Dict[str, Any]] = None
    tactical_view: Optional[Dict[str, Any]] = None
    action_plans: Optional[List[Dict[str, Any]]] = None
    wakeup_triggers: Optional[List[Dict[str, Any]]] = None
    author_source: Optional[str] = "manual_form"
    planner_model_name: Optional[str] = None
    manual_lock: bool = True
    manual_lock_breach_policy: Optional[str] = None
    preserve_open_positions: bool = True

    class Config:
        extra = "allow"


class PlaybookLockUpdateRequest(_PydanticBaseModel):
    manual_lock: bool
    manual_lock_breach_policy: Optional[str] = None
    resume_paused_plans: bool = False


@router.get("/{agent_id}/playbook", summary="获取当前生效 CIO 作战计划表")
async def get_current_playbook(
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    pb_service: PlaybookService = Depends(get_playbook_service),
):
    found, data = await pb_service.get_latest_playbook(session, agent_id, current_user.id)
    if not found:
        return ApiResponse.failed_response(msg="Agent 不存在", code=ResponseCode.NOT_FOUND.value)
    return ApiResponse.success_response(msg="获取成功", data=data)


@router.get("/{agent_id}/playbook/history", summary="获取作战计划表修订历史")
async def get_playbook_history(
    agent_id: str,
    limit: int = Query(20, ge=1, le=100),
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    pb_service: PlaybookService = Depends(get_playbook_service),
):
    found, items = await pb_service.list_playbook_history(session, agent_id, current_user.id, limit=limit)
    if not found:
        return ApiResponse.failed_response(msg="Agent 不存在", code=ResponseCode.NOT_FOUND.value)
    return ApiResponse.success_response(msg="获取成功", data={"list": items, "total": len(items)})


@router.post("/{agent_id}/playbook/replan", summary="立即触发 CIO 作战计划表重估")
async def trigger_playbook_replan(
    agent_id: str,
    request: PlaybookReplanRequest = PlaybookReplanRequest(),
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    pb_service: PlaybookService = Depends(get_playbook_service),
):
    scope = "strategic" if str(request.scope).lower() == "strategic" else "tactical"
    ok, msg, data = await pb_service.trigger_replan(
        session, agent_id, current_user.id, scope=scope, reason=request.reason
    )
    if not ok:
        return ApiResponse.failed_response(msg=msg, code=ResponseCode.FAILED.value)
    return ApiResponse.success_response(msg=msg, data=data)


@router.post("/{agent_id}/playbook/plans/{plan_id}/action", summary="暂停/恢复/作废单条行动计划")
async def act_on_playbook_plan(
    agent_id: str,
    plan_id: str,
    request: PlanManualActionRequest,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    pb_service: PlaybookService = Depends(get_playbook_service),
):
    act = str(request.action or "").strip().lower()
    if act not in {"pause", "resume", "void"}:
        return ApiResponse.failed_response(msg="action 仅支持 pause/resume/void", code=ResponseCode.FAILED.value)
    ok, msg, data = await pb_service.apply_plan_action(
        session, agent_id, current_user.id, plan_id=plan_id, action=act, reason=request.reason
    )
    if not ok:
        return ApiResponse.failed_response(msg=msg, code=ResponseCode.FAILED.value)
    return ApiResponse.success_response(msg=msg, data=data)


@router.post("/{agent_id}/playbook/triggers", summary="新增零 Token 条件唤醒哨兵 / 定时闹钟")
async def create_playbook_wakeup_trigger(
    agent_id: str,
    request: CreateWakeupTriggerRequest,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    pb_service: PlaybookService = Depends(get_playbook_service),
):
    ok, msg, data = await pb_service.create_wakeup_trigger(
        session,
        agent_id,
        current_user.id,
        payload=request.model_dump(exclude_none=True),
    )
    if not ok:
        return ApiResponse.failed_response(msg=msg, code=ResponseCode.FAILED.value)
    return ApiResponse.success_response(msg=msg, data=data)


@router.get("/{agent_id}/playbook/export-prompt", summary="一键导出 OKX 实时多周期盘面与 4H+ 波段主脑规划 Prompt")
async def export_playbook_planner_prompt(
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    pb_service: PlaybookService = Depends(get_playbook_service),
):
    ok, msg, data = await pb_service.export_external_planner_prompt(session, agent_id, current_user.id)
    if not ok:
        return ApiResponse.failed_response(msg=msg, code=ResponseCode.FAILED.value)
    return ApiResponse.success_response(msg=msg, data=data)


@router.post("/{agent_id}/playbook/dry-run", summary="0-Token 预演校验人工/导入主计划（以损定仓、防扫损提示与 4H+ 赔率评级）")
async def dry_run_manual_playbook(
    agent_id: str,
    request: ManualPlaybookPayloadRequest,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    pb_service: PlaybookService = Depends(get_playbook_service),
):
    ok, msg, data = await pb_service.dry_run_manual_playbook(
        session, agent_id, current_user.id, payload=request.model_dump(exclude_none=True)
    )
    if not ok:
        return ApiResponse.failed_response(msg=msg, code=ResponseCode.FAILED.value)
    return ApiResponse.success_response(msg=msg, data=data)


@router.put("/{agent_id}/playbook/manual", summary="发布人工录入 / 外部顶级模型 JSON 导入 / 原地微调的主计划表")
async def save_manual_playbook(
    agent_id: str,
    request: ManualPlaybookPayloadRequest,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    pb_service: PlaybookService = Depends(get_playbook_service),
):
    ok, msg, data = await pb_service.save_manual_playbook(
        session, agent_id, current_user.id, payload=request.model_dump(exclude_none=True)
    )
    if not ok:
        return ApiResponse.failed_response(msg=msg, code=ResponseCode.FAILED.value)
    return ApiResponse.success_response(msg=msg, data=data)


@router.put("/{agent_id}/playbook/lock", summary="一键锁定 / 解锁当前主计划表及切换证伪熔断策略")
async def update_playbook_lock(
    agent_id: str,
    request: PlaybookLockUpdateRequest,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    pb_service: PlaybookService = Depends(get_playbook_service),
):
    ok, msg, data = await pb_service.update_playbook_lock(
        session,
        agent_id,
        current_user.id,
        manual_lock=request.manual_lock,
        breach_policy=request.manual_lock_breach_policy,
        resume_paused_plans=request.resume_paused_plans,
    )
    if not ok:
        return ApiResponse.failed_response(msg=msg, code=ResponseCode.FAILED.value)
    return ApiResponse.success_response(msg=msg, data=data)


@router.delete("/{agent_id}/playbook/triggers/{trigger_id}", summary="取消或移除唤醒哨兵")
async def cancel_playbook_wakeup_trigger(
    agent_id: str,
    trigger_id: str,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    pb_service: PlaybookService = Depends(get_playbook_service),
):
    ok, msg, data = await pb_service.cancel_wakeup_trigger(
        session,
        agent_id,
        current_user.id,
        trigger_id=trigger_id,
    )
    if not ok:
        return ApiResponse.failed_response(msg=msg, code=ResponseCode.FAILED.value)
    return ApiResponse.success_response(msg=msg, data=data)


@router.get("/{agent_id}/directives", summary="获取投委会人工指令列表")
async def get_directives(
    agent_id: str,
    only_active: bool = Query(False),
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    pb_service: PlaybookService = Depends(get_playbook_service),
):
    found, items = await pb_service.list_directives(session, agent_id, current_user.id, only_active=only_active)
    if not found:
        return ApiResponse.failed_response(msg="Agent 不存在", code=ResponseCode.NOT_FOUND.value)
    return ApiResponse.success_response(msg="获取成功", data={"list": items, "total": len(items)})


@router.post("/{agent_id}/directives", summary="下达投委会人工指令")
async def create_directive(
    agent_id: str,
    request: CreateDirectiveRequest,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    pb_service: PlaybookService = Depends(get_playbook_service),
):
    ok, msg, data = await pb_service.create_directive(
        session,
        agent_id,
        current_user.id,
        content=request.content,
        scope="symbol" if request.scope == "symbol" else "global",
        symbol=request.symbol,
        expires_at=request.expiresAt,
    )
    if not ok:
        return ApiResponse.failed_response(msg=msg, code=ResponseCode.FAILED.value)
    return ApiResponse.success_response(msg=msg, data=data)


@router.delete("/{agent_id}/directives/{directive_id}", summary="撤销投委会人工指令")
async def delete_directive(
    agent_id: str,
    directive_id: str,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    pb_service: PlaybookService = Depends(get_playbook_service),
):
    ok, msg = await pb_service.delete_directive(session, agent_id, current_user.id, directive_id)
    if not ok:
        return ApiResponse.failed_response(msg=msg, code=ResponseCode.FAILED.value)
    return ApiResponse.success_response(msg=msg, data={"success": True})


@router.get("/{agent_id}/post-mortems", summary="获取单笔交易平仓对比复盘报告")
async def get_post_mortems(
    agent_id: str,
    limit: int = Query(30, ge=1, le=100),
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    pb_service: PlaybookService = Depends(get_playbook_service),
):
    found, items = await pb_service.list_post_mortems(session, agent_id, current_user.id, limit=limit)
    if not found:
        return ApiResponse.failed_response(msg="Agent 不存在", code=ResponseCode.NOT_FOUND.value)
    return ApiResponse.success_response(msg="获取成功", data={"list": items, "total": len(items)})


@router.post("/{agent_id}/post-mortems/reconcile", summary="按交易所历史仓位校准复盘金额与持仓时长")
async def reconcile_post_mortems(
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    pb_service: PlaybookService = Depends(get_playbook_service),
):
    ok, msg, data = await pb_service.reconcile_post_mortems(session, agent_id, current_user.id)
    if not ok:
        return ApiResponse.failed_response(msg=msg, code=ResponseCode.FAILED.value)
    return ApiResponse.success_response(msg=msg, data=data)


@router.get("/{agent_id}/lessons", summary="获取 Agent 长期经验纪律库")
async def get_lessons(
    agent_id: str,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    pb_service: PlaybookService = Depends(get_playbook_service),
):
    found, items = await pb_service.list_lessons(session, agent_id, current_user.id)
    if not found:
        return ApiResponse.failed_response(msg="Agent 不存在", code=ResponseCode.NOT_FOUND.value)
    return ApiResponse.success_response(msg="获取成功", data={"list": items, "total": len(items)})


@router.post("/{agent_id}/lessons", summary="新增人工置顶交易纪律")
async def create_lesson(
    agent_id: str,
    request: CreateLessonRequest,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    pb_service: PlaybookService = Depends(get_playbook_service),
):
    ok, msg, data = await pb_service.create_lesson(
        session,
        agent_id,
        current_user.id,
        title=request.title,
        rule_text=request.rule_text,
        category=request.category,
        pinned=request.pinned,
    )
    if not ok:
        return ApiResponse.failed_response(msg=msg, code=ResponseCode.FAILED.value)
    return ApiResponse.success_response(msg=msg, data=data)


@router.put("/{agent_id}/lessons/{lesson_id}", summary="编辑/置顶/启停经验纪律")
async def update_lesson(
    agent_id: str,
    lesson_id: str,
    request: UpdateLessonRequest,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    pb_service: PlaybookService = Depends(get_playbook_service),
):
    ok, msg, data = await pb_service.update_lesson(
        session,
        agent_id,
        current_user.id,
        lesson_id,
        request.model_dump(exclude_none=True),
    )
    if not ok:
        return ApiResponse.failed_response(msg=msg, code=ResponseCode.FAILED.value)
    return ApiResponse.success_response(msg=msg, data=data)


@router.delete("/{agent_id}/lessons/{lesson_id}", summary="删除经验纪律")
async def delete_lesson(
    agent_id: str,
    lesson_id: str,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
    pb_service: PlaybookService = Depends(get_playbook_service),
):
    ok, msg = await pb_service.delete_lesson(session, agent_id, current_user.id, lesson_id)
    if not ok:
        return ApiResponse.failed_response(msg=msg, code=ResponseCode.FAILED.value)
    return ApiResponse.success_response(msg=msg, data={"success": True})


class AckMissedExecutionsRequest(_PydanticBaseModel):
    alertIds: List[str] = _PydanticField(default_factory=list)
    ackAll: bool = False


@router.get("/{agent_id}/missed-executions", summary="获取应执行未落地与逾期/拦截提醒清单")
async def get_missed_executions(
    agent_id: str,
    days: int = Query(7, ge=1, le=30),
    limit: int = Query(60, ge=10, le=120),
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
):
    from app.v1.services.missed_execution_service import get_missed_execution_service

    svc = get_missed_execution_service()
    found, data = await svc.list_missed_executions(
        session,
        agent_id,
        current_user.id,
        days=days,
        limit=limit,
    )
    if not found:
        return ApiResponse.failed_response(msg="Agent 不存在", code=ResponseCode.NOT_FOUND.value)
    return ApiResponse.success_response(msg="获取成功", data=data)


@router.post("/{agent_id}/missed-executions/ack", summary="将未执行提醒标记为已读")
async def acknowledge_missed_executions(
    agent_id: str,
    request: AckMissedExecutionsRequest,
    session: AsyncSession = Depends(get_db_session),
    current_user: UserModel = Depends(get_current_user),
):
    from app.v1.services.missed_execution_service import get_missed_execution_service

    svc = get_missed_execution_service()
    ok, msg, updated = await svc.acknowledge_missed_executions(
        session,
        agent_id,
        current_user.id,
        alert_ids=request.alertIds,
        ack_all=request.ackAll,
    )
    if not ok:
        return ApiResponse.failed_response(msg=msg, code=ResponseCode.FAILED.value)
    return ApiResponse.success_response(msg=msg, data={"updated": updated})
