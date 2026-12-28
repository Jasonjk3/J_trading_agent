#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
持仓分析（Position Analysis）API 路由
"""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from app.public.dependencies.auth import get_current_user
from app.public.dependencies.database import get_db_session
from app.public.dependencies.response import ApiResponse, ResponseCode
from app.v1.schemas.position_analysis_schema import (
    CreatePositionAiDiagnosisRequest,
    StressTestRequest,
)
from app.v1.services.position_analysis_service import PositionAnalysisService
from models.inner_models.user_model import UserModel


router = APIRouter(prefix="/position-analysis", tags=["持仓分析"])


def get_position_analysis_service() -> PositionAnalysisService:
    return PositionAnalysisService()


@router.get("/portfolio", summary="获取组合实时量化持仓体检")
async def get_portfolio_analysis(
    accountId: Optional[str] = Query(None, description="交易账号ID"),
    exchange: Optional[str] = Query(None, description="交易所标识"),
    side: Optional[str] = Query(None, description="方向筛选：long/short"),
    corrWindowDays: int = Query(14, ge=3, le=60, description="相关性计算窗口天数"),
    session: AsyncSession = Depends(get_db_session),
    service: PositionAnalysisService = Depends(get_position_analysis_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        if side and side not in ("long", "short"):
            return ApiResponse.failed_response(msg="无效的方向筛选", code=ResponseCode.FAILED.value)
        data = await service.get_portfolio_analysis(
            session=session,
            user_id=current_user.id,
            account_id=accountId or None,
            exchange=exchange or None,
            side=side or None,
            corr_window_days=corrWindowDays,
        )
        return ApiResponse.success_response(msg="获取成功", data=data)
    except ValueError as exc:
        return ApiResponse.failed_response(msg=str(exc), code=ResponseCode.FAILED.value)
    except Exception as exc:
        logger.error("获取组合持仓分析失败: {}", exc)
        return ApiResponse.failed_response(
            msg="获取组合持仓分析失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.post("/stress-test", summary="运行组合极端行情压力测试")
async def run_stress_test(
    payload: StressTestRequest,
    session: AsyncSession = Depends(get_db_session),
    service: PositionAnalysisService = Depends(get_position_analysis_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        data = await service.run_stress_test(
            session=session,
            user_id=current_user.id,
            account_id=payload.accountId,
            btc_shock_pct=payload.btcShockPct,
            respect_stop_loss=payload.respectStopLoss,
            volatility_multiplier=payload.volatilityMultiplier,
        )
        return ApiResponse.success_response(msg="推演完成", data=data)
    except ValueError as exc:
        return ApiResponse.failed_response(msg=str(exc), code=ResponseCode.FAILED.value)
    except Exception as exc:
        logger.error("组合压力测试失败: {}", exc)
        return ApiResponse.failed_response(
            msg="压力测试执行失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.get("/position-detail", summary="获取单笔持仓深度穿透详情")
async def get_position_detail(
    accountId: Optional[str] = Query(None, description="交易账号ID"),
    positionId: Optional[str] = Query(None, description="持仓ID"),
    symbol: Optional[str] = Query(None, description="交易对"),
    side: Optional[str] = Query(None, description="持仓方向：long/short"),
    session: AsyncSession = Depends(get_db_session),
    service: PositionAnalysisService = Depends(get_position_analysis_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        data = await service.get_position_detail(
            session=session,
            user_id=current_user.id,
            account_id=accountId or None,
            position_id=positionId or None,
            symbol=symbol or None,
            side=side or None,
        )
        return ApiResponse.success_response(msg="获取成功", data=data)
    except ValueError as exc:
        return ApiResponse.failed_response(msg=str(exc), code=ResponseCode.FAILED.value)
    except Exception as exc:
        logger.error("获取单仓深度分析失败 (symbol={}): {}", symbol, exc)
        return ApiResponse.failed_response(
            msg="获取单仓深度分析失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.get("/history-insights", summary="获取历史持仓行为归因")
async def get_history_insights(
    accountId: Optional[str] = Query(None, description="交易账号ID"),
    days: int = Query(30, ge=1, le=365, description="统计天数窗口"),
    session: AsyncSession = Depends(get_db_session),
    service: PositionAnalysisService = Depends(get_position_analysis_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        data = await service.get_history_insights(
            session=session,
            user_id=current_user.id,
            account_id=accountId or None,
            days=days,
        )
        return ApiResponse.success_response(msg="获取成功", data=data)
    except ValueError as exc:
        return ApiResponse.failed_response(msg=str(exc), code=ResponseCode.FAILED.value)
    except Exception as exc:
        logger.error("获取历史持仓归因失败: {}", exc)
        return ApiResponse.failed_response(
            msg="获取历史持仓归因失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.post("/ai-diagnose", summary="发起 AI 持仓风控官深度诊断")
async def create_ai_diagnosis(
    payload: CreatePositionAiDiagnosisRequest,
    session: AsyncSession = Depends(get_db_session),
    service: PositionAnalysisService = Depends(get_position_analysis_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        data = await service.create_and_run_ai_diagnosis(
            session=session,
            user_id=current_user.id,
            scope=payload.scope,
            account_id=payload.accountId,
            position_id=payload.positionId,
            symbol=payload.symbol,
            side=payload.side,
            mode=payload.mode,
            llm_model_id=payload.llmModelId,
            user_intent=payload.userIntent,
        )
        return ApiResponse.success_response(msg="诊断完成", data=data)
    except ValueError as exc:
        return ApiResponse.failed_response(msg=str(exc), code=ResponseCode.FAILED.value)
    except Exception as exc:
        logger.error("发起 AI 持仓诊断失败: {}", exc)
        return ApiResponse.failed_response(
            msg=f"AI 持仓诊断执行失败：{exc}",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.get("/reports", summary="获取历史 AI 持仓诊断报告列表")
async def list_ai_reports(
    scope: Optional[str] = Query(None, description="范围筛选：portfolio/single"),
    symbol: Optional[str] = Query(None, description="交易对筛选"),
    page: int = Query(1, ge=1, description="页码"),
    pageSize: int = Query(20, ge=1, le=100, description="每页数量"),
    session: AsyncSession = Depends(get_db_session),
    service: PositionAnalysisService = Depends(get_position_analysis_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        data = await service.list_reports(
            session=session,
            user_id=current_user.id,
            scope=scope or None,
            symbol=symbol or None,
            page=page,
            page_size=pageSize,
        )
        return ApiResponse.success_response(msg="获取成功", data=data)
    except Exception as exc:
        logger.error("获取历史持仓诊断列表失败: {}", exc)
        return ApiResponse.failed_response(
            msg="获取诊断列表失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.get("/reports/{report_id}", summary="获取历史 AI 持仓诊断报告详情")
async def get_ai_report_detail(
    report_id: str,
    refreshPrice: bool = Query(True, description="是否拉取最新价格复验"),
    session: AsyncSession = Depends(get_db_session),
    service: PositionAnalysisService = Depends(get_position_analysis_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        detail = await service.get_report_detail(
            session=session,
            user_id=current_user.id,
            report_id=report_id,
            refresh_live_price=refreshPrice,
        )
        if not detail:
            return ApiResponse.failed_response(msg="诊断报告不存在或无权访问", code=ResponseCode.NOT_FOUND.value)
        return ApiResponse.success_response(msg="获取成功", data=detail)
    except Exception as exc:
        logger.error("获取持仓诊断详情失败 (id={}): {}", report_id, exc)
        return ApiResponse.failed_response(
            msg="获取诊断详情失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.delete("/reports/{report_id}", summary="删除历史 AI 持仓诊断报告")
async def delete_ai_report(
    report_id: str,
    session: AsyncSession = Depends(get_db_session),
    service: PositionAnalysisService = Depends(get_position_analysis_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        deleted = await service.delete_report(
            session=session,
            user_id=current_user.id,
            report_id=report_id,
        )
        if not deleted:
            return ApiResponse.failed_response(msg="诊断报告不存在或无权删除", code=ResponseCode.NOT_FOUND.value)
        return ApiResponse.success_response(msg="删除成功", data={"deleted": True})
    except Exception as exc:
        logger.error("删除持仓诊断失败 (id={}): {}", report_id, exc)
        return ApiResponse.failed_response(
            msg="删除诊断报告失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )
