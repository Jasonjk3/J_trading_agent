#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
机会分析 API 路由
"""
from fastapi import APIRouter, Depends, Query
from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from app.public.dependencies.auth import get_current_user
from app.public.dependencies.database import get_db_session
from app.public.dependencies.response import ApiResponse, ResponseCode
from app.v1.schemas.opportunity_analysis_schema import (
    OpportunityAiBriefRequest,
    OpportunityScanRequest,
)
from app.v1.services.opportunity_analysis_service import OpportunityAnalysisService
from models.inner_models.user_model import UserModel

router = APIRouter(prefix="/opportunity-analysis", tags=["机会分析"])


def get_opportunity_service() -> OpportunityAnalysisService:
    return OpportunityAnalysisService()


@router.post("/scan", summary="手动触发全市场机会扫描")
async def run_opportunity_scan(
    request: OpportunityScanRequest,
    session: AsyncSession = Depends(get_db_session),
    service: OpportunityAnalysisService = Depends(get_opportunity_service),
    current_user: UserModel = Depends(get_current_user),
):
    """手动触发全市场（加密永续 + 加密现货 + 美股永续）多维量化与消息面机会扫描。"""
    try:
        data = await service.run_scan(
            session=session,
            user_id=current_user.id,
            market_scope=request.marketScope,
            scenario=request.scenario,
            timeframe=request.timeframe,
            direction=request.direction,
            min_volume_usdt=request.minVolumeUsdt,
            max_candidates=request.maxCandidates,
            limit=request.limit,
            keyword=request.keyword,
        )
        return ApiResponse.success_response(msg="扫描完成", data=data)
    except ValueError as exc:
        return ApiResponse.failed_response(msg=str(exc), code=ResponseCode.FAILED.value)
    except Exception as exc:
        logger.error(f"机会分析扫描失败: {exc}")
        return ApiResponse.failed_response(
            msg=f"机会扫描失败：{exc}",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.get("/scans/latest", summary="获取最近一次机会扫描结果")
async def get_latest_opportunity_scan(
    session: AsyncSession = Depends(get_db_session),
    service: OpportunityAnalysisService = Depends(get_opportunity_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        data = await service.get_latest_scan(session=session, user_id=current_user.id)
        return ApiResponse.success_response(msg="获取成功", data=data)
    except Exception as exc:
        logger.error(f"获取最近机会扫描失败: {exc}")
        return ApiResponse.failed_response(
            msg="获取最近机会扫描失败",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.get("/scans", summary="获取历史机会扫描列表")
async def list_opportunity_scans(
    page: int = Query(1, ge=1),
    page_size: int = Query(15, alias="pageSize", ge=1, le=50),
    session: AsyncSession = Depends(get_db_session),
    service: OpportunityAnalysisService = Depends(get_opportunity_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        data = await service.list_scans(
            session=session,
            user_id=current_user.id,
            page=page,
            page_size=page_size,
        )
        return ApiResponse.success_response(msg="获取成功", data=data)
    except Exception as exc:
        logger.error(f"获取历史机会扫描列表失败: {exc}")
        return ApiResponse.failed_response(
            msg="获取历史扫描列表失败",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.get("/scans/{scan_id}", summary="获取指定机会扫描快照详情")
async def get_opportunity_scan_detail(
    scan_id: str,
    session: AsyncSession = Depends(get_db_session),
    service: OpportunityAnalysisService = Depends(get_opportunity_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        data = await service.get_scan_detail(session=session, user_id=current_user.id, scan_id=scan_id)
        if not data:
            return ApiResponse.failed_response(msg="扫描记录不存在", code=ResponseCode.NOT_FOUND.value)
        return ApiResponse.success_response(msg="获取成功", data=data)
    except Exception as exc:
        logger.error(f"获取机会扫描详情失败: {exc}")
        return ApiResponse.failed_response(
            msg="获取扫描详情失败",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.delete("/scans/{scan_id}", summary="删除历史机会扫描记录")
async def delete_opportunity_scan(
    scan_id: str,
    session: AsyncSession = Depends(get_db_session),
    service: OpportunityAnalysisService = Depends(get_opportunity_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        ok = await service.delete_scan(session=session, user_id=current_user.id, scan_id=scan_id)
        if not ok:
            return ApiResponse.failed_response(msg="扫描记录不存在", code=ResponseCode.NOT_FOUND.value)
        return ApiResponse.success_response(msg="删除成功")
    except Exception as exc:
        logger.error(f"删除机会扫描记录失败: {exc}")
        return ApiResponse.failed_response(
            msg="删除失败",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.post("/scans/{scan_id}/ai-brief", summary="按需生成 AI 机会快评")
async def generate_opportunity_ai_brief(
    scan_id: str,
    request: OpportunityAiBriefRequest,
    session: AsyncSession = Depends(get_db_session),
    service: OpportunityAnalysisService = Depends(get_opportunity_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        data = await service.generate_ai_brief(
            session=session,
            user_id=current_user.id,
            scan_id=scan_id,
            llm_model_id=request.llmModelId,
            top_n=request.topN,
        )
        return ApiResponse.success_response(msg="AI 机会快评已生成", data=data)
    except ValueError as exc:
        return ApiResponse.failed_response(msg=str(exc), code=ResponseCode.FAILED.value)
    except Exception as exc:
        logger.error(f"生成 AI 机会快评失败: {exc}")
        return ApiResponse.failed_response(
            msg=f"生成 AI 快评失败：{exc}",
            code=ResponseCode.SYSTEM_ERROR.value,
        )
