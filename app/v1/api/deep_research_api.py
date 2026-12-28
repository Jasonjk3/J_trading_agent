#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
深度研判（Deep Research）API 路由
"""
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from app.public.dependencies.auth import get_current_user
from app.public.dependencies.database import get_db_session
from app.public.dependencies.response import ApiResponse, ResponseCode
from app.v1.schemas.deep_research_schema import CreateDeepResearchRequest
from app.v1.services.deep_research_service import DeepResearchService
from models.inner_models.user_model import UserModel


router = APIRouter(prefix="/deep-research", tags=["深度研判"])


def get_deep_research_service() -> DeepResearchService:
    return DeepResearchService()


@router.get("", summary="获取历史深度研报列表")
async def list_deep_research(
    symbol: Optional[str] = Query(None, description="按交易对关键词筛选"),
    page: int = Query(1, ge=1, description="页码"),
    pageSize: int = Query(20, ge=1, le=100, description="每页条数"),
    session: AsyncSession = Depends(get_db_session),
    service: DeepResearchService = Depends(get_deep_research_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        data = await service.list_reports(
            session=session,
            user_id=current_user.id,
            symbol=symbol,
            page=page,
            page_size=pageSize,
        )
        return ApiResponse.success_response(msg="获取成功", data=data)
    except Exception as exc:
        logger.error("获取深度研报列表失败: {}", exc)
        return ApiResponse.failed_response(
            msg="获取深度研报列表失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.get("/{report_id}", summary="获取深度研报详情（含现价复验与任务进度）")
async def get_deep_research_detail(
    report_id: str,
    refreshPrice: bool = Query(True, description="是否尝试拉取最新现价用于复验"),
    session: AsyncSession = Depends(get_db_session),
    service: DeepResearchService = Depends(get_deep_research_service),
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
            return ApiResponse.failed_response(
                msg="深度研报不存在或无权访问",
                code=ResponseCode.NOT_FOUND.value,
            )
        return ApiResponse.success_response(msg="获取成功", data=detail)
    except Exception as exc:
        logger.error("获取深度研报详情失败 (id={}): {}", report_id, exc)
        return ApiResponse.failed_response(
            msg="获取深度研报详情失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.post("", summary="发起深度研判")
async def create_deep_research(
    payload: CreateDeepResearchRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    service: DeepResearchService = Depends(get_deep_research_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        db = getattr(request.app.state, "db", None)
        report = await service.create_and_run(
            session=session,
            user_id=current_user.id,
            symbol=payload.symbol,
            mode=payload.mode,
            llm_model_id=payload.llmModelId,
            news_agent_ids=payload.newsAgentIds,
            custom_context=payload.customContext,
            async_run=payload.asyncRun,
            db=db,
        )
        msg = "深度研判任务已启动" if payload.asyncRun and db is not None else "深度研判已完成"
        return ApiResponse.success_response(msg=msg, data=report)
    except ValueError as exc:
        return ApiResponse.failed_response(msg=str(exc), code=ResponseCode.FAILED.value)
    except Exception as exc:
        logger.error("发起深度研判失败 (symbol={}): {}", payload.symbol, exc)
        return ApiResponse.failed_response(
            msg=f"深度研判执行失败：{exc}",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.delete("/{report_id}", summary="删除历史深度研报")
async def delete_deep_research(
    report_id: str,
    session: AsyncSession = Depends(get_db_session),
    service: DeepResearchService = Depends(get_deep_research_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        deleted = await service.delete_report(
            session=session,
            user_id=current_user.id,
            report_id=report_id,
        )
        if not deleted:
            return ApiResponse.failed_response(
                msg="深度研报不存在或无权删除",
                code=ResponseCode.NOT_FOUND.value,
            )
        return ApiResponse.success_response(msg="删除成功", data={"deleted": True})
    except Exception as exc:
        logger.error("删除深度研报失败 (id={}): {}", report_id, exc)
        return ApiResponse.failed_response(
            msg="删除深度研报失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )
