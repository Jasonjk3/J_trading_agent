#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
交易轨迹与复盘 API 路由（实盘账户）
"""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from app.public.dependencies.auth import get_current_user
from app.public.dependencies.database import get_db_session
from app.public.dependencies.response import ApiResponse, ResponseCode
from app.v1.schemas.trade_trajectory_schema import (
    GeneratePeriodicAiReportRequest,
    GenerateTradeAiReviewRequest,
    SyncTradeTrajectoryRequest,
    UpsertPeriodicReviewRequest,
    UpsertTradeReviewRequest,
)
from app.v1.services.trade_review_ai_service import TradeReviewAiService
from app.v1.services.trade_trajectory_service import TradeTrajectoryService
from models.inner_models.user_model import UserModel


router = APIRouter(prefix="/trade-trajectory", tags=["交易轨迹"])


def get_trade_trajectory_service() -> TradeTrajectoryService:
    return TradeTrajectoryService()


def get_trade_review_ai_service() -> TradeReviewAiService:
    return TradeReviewAiService()


@router.get("/accounts", summary="获取实盘账户轨迹概览列表")
async def get_trajectory_accounts(
    session: AsyncSession = Depends(get_db_session),
    service: TradeTrajectoryService = Depends(get_trade_trajectory_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        accounts = await service.get_account_options(session=session, user_id=current_user.id)
        return ApiResponse.success_response(msg="获取成功", data={"list": accounts})
    except Exception as exc:
        logger.error("获取实盘账户轨迹概览失败: {}", exc)
        return ApiResponse.failed_response(
            msg="获取实盘账户列表失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.post("/sync", summary="同步实盘账户成交明细")
async def sync_trade_trajectory(
    payload: Optional[SyncTradeTrajectoryRequest] = None,
    session: AsyncSession = Depends(get_db_session),
    service: TradeTrajectoryService = Depends(get_trade_trajectory_service),
    current_user: UserModel = Depends(get_current_user),
):
    req = payload or SyncTradeTrajectoryRequest()
    try:
        result = await service.sync_exchange_trades(
            session=session,
            user_id=current_user.id,
            account_id=req.accountId,
            inst_types=req.instTypes,
            include_archive=req.includeArchive,
            limit=req.limit,
        )
        return ApiResponse.success_response(msg="同步完成", data=result)
    except ValueError as exc:
        return ApiResponse.failed_response(msg=str(exc), code=ResponseCode.FAILED.value)
    except Exception as exc:
        logger.error("同步实盘成交失败: {}", exc)
        return ApiResponse.failed_response(
            msg="同步实盘成交失败，请检查交易所连接后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.get("/timeline", summary="获取实盘交易轨迹时间轴")
async def get_trade_timeline(
    accountId: Optional[str] = Query(None, description="实盘账户ID"),
    symbol: Optional[str] = Query(None, description="交易对关键词"),
    action: Optional[str] = Query(None, description="动作类型：open_long/close_long/open_short/close_short/buy/sell"),
    side: Optional[str] = Query(None, description="买卖方向：buy/sell"),
    source: Optional[str] = Query(None, description="交易来源：manual/agent"),
    pnlFilter: Optional[str] = Query(None, description="盈亏筛选：profit/loss/flat"),
    reviewStatus: Optional[str] = Query(None, description="复盘状态：reviewed/unreviewed"),
    tag: Optional[str] = Query(None, description="复盘标签"),
    emotion: Optional[str] = Query(None, description="复盘情绪"),
    startTime: Optional[str] = Query(None, description="开始时间（ISO）"),
    endTime: Optional[str] = Query(None, description="结束时间（ISO）"),
    order: str = Query("desc", description="排序方向：desc/asc"),
    page: int = Query(1, ge=1, description="页码"),
    pageSize: int = Query(20, ge=1, le=100, description="每页数量"),
    session: AsyncSession = Depends(get_db_session),
    service: TradeTrajectoryService = Depends(get_trade_trajectory_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        data = await service.get_timeline(
            session=session,
            user_id=current_user.id,
            account_id=accountId,
            symbol=symbol,
            action=action,
            side=side,
            source=source,
            pnl_filter=pnlFilter,
            review_status=reviewStatus,
            tag=tag,
            emotion=emotion,
            start_time=startTime,
            end_time=endTime,
            order=order,
            page=page,
            page_size=pageSize,
        )
        return ApiResponse.success_response(msg="获取成功", data=data)
    except ValueError as exc:
        return ApiResponse.failed_response(msg=str(exc), code=ResponseCode.FAILED.value)
    except Exception as exc:
        logger.error("获取交易轨迹时间轴失败: {}", exc)
        return ApiResponse.failed_response(
            msg="获取交易轨迹失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.get("/review-presets", summary="获取复盘预设选项与模板")
async def get_review_presets(
    session: AsyncSession = Depends(get_db_session),
    service: TradeTrajectoryService = Depends(get_trade_trajectory_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        data = await service.get_review_presets(session=session, user_id=current_user.id)
        return ApiResponse.success_response(msg="获取成功", data=data)
    except Exception as exc:
        logger.error("获取复盘预设失败: {}", exc)
        return ApiResponse.failed_response(
            msg="获取复盘预设失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.get("/trades/{trade_id}", summary="获取单笔交易轨迹详情")
async def get_trade_detail(
    trade_id: str,
    session: AsyncSession = Depends(get_db_session),
    service: TradeTrajectoryService = Depends(get_trade_trajectory_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        detail = await service.get_trade_detail(
            session=session,
            user_id=current_user.id,
            trade_id=trade_id,
        )
        if not detail:
            return ApiResponse.failed_response(msg="交易轨迹记录不存在", code=ResponseCode.NOT_FOUND.value)
        return ApiResponse.success_response(msg="获取成功", data=detail)
    except Exception as exc:
        logger.error("获取交易轨迹详情失败: {}", exc)
        return ApiResponse.failed_response(
            msg="获取交易轨迹详情失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.put("/trades/{trade_id}/review", summary="创建或更新交易复盘")
async def upsert_trade_review(
    trade_id: str,
    payload: UpsertTradeReviewRequest,
    session: AsyncSession = Depends(get_db_session),
    service: TradeTrajectoryService = Depends(get_trade_trajectory_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        review = await service.upsert_review(
            session=session,
            user_id=current_user.id,
            trade_id=trade_id,
            rating=payload.rating,
            emotion=payload.emotion,
            positive_tags=payload.positiveTags,
            negative_tags=payload.negativeTags,
            entry_reason=payload.entryReason,
            content_md=payload.contentMd,
            improvement_action=payload.improvementAction,
        )
        return ApiResponse.success_response(msg="复盘已保存", data=review)
    except ValueError as exc:
        return ApiResponse.failed_response(msg=str(exc), code=ResponseCode.FAILED.value)
    except Exception as exc:
        logger.error("保存交易复盘失败: {}", exc)
        return ApiResponse.failed_response(
            msg="保存交易复盘失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.delete("/trades/{trade_id}/review", summary="删除交易复盘")
async def delete_trade_review(
    trade_id: str,
    session: AsyncSession = Depends(get_db_session),
    service: TradeTrajectoryService = Depends(get_trade_trajectory_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        deleted = await service.delete_review(
            session=session,
            user_id=current_user.id,
            trade_id=trade_id,
        )
        if not deleted:
            return ApiResponse.failed_response(msg="复盘记录不存在", code=ResponseCode.NOT_FOUND.value)
        return ApiResponse.success_response(msg="复盘已删除", data={"deleted": True})
    except Exception as exc:
        logger.error("删除交易复盘失败: {}", exc)
        return ApiResponse.failed_response(
            msg="删除交易复盘失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.get("/episodes", summary="获取实盘交易回合（开平仓自动聚合）")
async def get_trade_episodes(
    accountId: Optional[str] = Query(None, description="实盘账户ID"),
    symbol: Optional[str] = Query(None, description="交易对关键词"),
    direction: Optional[str] = Query(None, description="方向：long/short"),
    status: Optional[str] = Query(None, description="回合状态：open/closed"),
    source: Optional[str] = Query(None, description="触发来源：manual/agent"),
    pnlFilter: Optional[str] = Query(None, description="盈亏筛选：profit/loss/flat"),
    reviewStatus: Optional[str] = Query(None, description="复盘状态：reviewed/unreviewed"),
    tag: Optional[str] = Query(None, description="复盘标签"),
    startTime: Optional[str] = Query(None, description="开始时间（ISO）"),
    endTime: Optional[str] = Query(None, description="结束时间（ISO）"),
    order: str = Query("desc", description="排序方向：desc/asc"),
    page: int = Query(1, ge=1, description="页码"),
    pageSize: int = Query(20, ge=1, le=100, description="每页数量"),
    session: AsyncSession = Depends(get_db_session),
    service: TradeTrajectoryService = Depends(get_trade_trajectory_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        data = await service.get_episodes(
            session=session,
            user_id=current_user.id,
            account_id=accountId,
            symbol=symbol,
            direction=direction,
            status=status,
            source=source,
            pnl_filter=pnlFilter,
            review_status=reviewStatus,
            tag=tag,
            start_time=startTime,
            end_time=endTime,
            order=order,
            page=page,
            page_size=pageSize,
        )
        return ApiResponse.success_response(msg="获取成功", data=data)
    except ValueError as exc:
        return ApiResponse.failed_response(msg=str(exc), code=ResponseCode.FAILED.value)
    except Exception as exc:
        logger.error("获取交易回合失败: {}", exc)
        return ApiResponse.failed_response(
            msg="获取交易回合失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.get("/kline-replay", summary="获取单笔或整回合交易的 K 线买卖点回放")
async def get_kline_replay(
    tradeId: Optional[str] = Query(None, description="单笔交易轨迹ID"),
    tradeIds: Optional[str] = Query(None, description="逗号分隔的一组同标的交易轨迹ID（用于回合回放）"),
    interval: str = Query("auto", description="K线周期：auto/5m/15m/1h/4h/1d"),
    paddingBars: int = Query(36, ge=10, le=120, description="交易窗口前后延伸的K线根数"),
    session: AsyncSession = Depends(get_db_session),
    service: TradeTrajectoryService = Depends(get_trade_trajectory_service),
    current_user: UserModel = Depends(get_current_user),
):
    ids = []
    if tradeIds:
        ids.extend([item.strip() for item in tradeIds.split(",") if item.strip()])
    if tradeId and tradeId.strip() and tradeId.strip() not in ids:
        ids.append(tradeId.strip())

    try:
        data = await service.get_kline_replay(
            session=session,
            user_id=current_user.id,
            trade_ids=ids,
            interval=interval,
            padding_bars=paddingBars,
        )
        return ApiResponse.success_response(msg="获取成功", data=data)
    except ValueError as exc:
        return ApiResponse.failed_response(msg=str(exc), code=ResponseCode.FAILED.value)
    except Exception as exc:
        logger.error("获取 K 线回放失败: {}", exc)
        return ApiResponse.failed_response(
            msg="获取 K 线回放失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.get("/periodic-reviews/workspace", summary="获取周期复盘工作台（统计 + Top 交易 + 已存复盘）")
async def get_periodic_review_workspace(
    periodType: str = Query("weekly", description="周期类型：daily/weekly/monthly"),
    periodKey: Optional[str] = Query(None, description="周期键：YYYY-MM-DD / YYYY-Www / YYYY-MM"),
    accountId: Optional[str] = Query(None, description="实盘账户ID，为空表示全部实盘账户"),
    session: AsyncSession = Depends(get_db_session),
    service: TradeTrajectoryService = Depends(get_trade_trajectory_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        data = await service.get_periodic_review_workspace(
            session=session,
            user_id=current_user.id,
            period_type=periodType,
            period_key=periodKey,
            account_id=accountId,
        )
        return ApiResponse.success_response(msg="获取成功", data=data)
    except ValueError as exc:
        return ApiResponse.failed_response(msg=str(exc), code=ResponseCode.FAILED.value)
    except Exception as exc:
        logger.error("获取周期复盘工作台失败: {}", exc)
        return ApiResponse.failed_response(
            msg="获取周期复盘数据失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.get("/periodic-reviews", summary="获取历史周期复盘归档列表")
async def list_periodic_reviews(
    periodType: Optional[str] = Query(None, description="周期类型筛选：daily/weekly/monthly"),
    accountId: Optional[str] = Query(None, description="账户范围筛选"),
    page: int = Query(1, ge=1, description="页码"),
    pageSize: int = Query(20, ge=1, le=100, description="每页数量"),
    session: AsyncSession = Depends(get_db_session),
    service: TradeTrajectoryService = Depends(get_trade_trajectory_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        data = await service.list_periodic_reviews(
            session=session,
            user_id=current_user.id,
            period_type=periodType,
            account_id=accountId,
            page=page,
            page_size=pageSize,
        )
        return ApiResponse.success_response(msg="获取成功", data=data)
    except Exception as exc:
        logger.error("获取历史周期复盘列表失败: {}", exc)
        return ApiResponse.failed_response(
            msg="获取历史周期复盘失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.put("/periodic-reviews", summary="创建或更新周期复盘")
async def upsert_periodic_review(
    payload: UpsertPeriodicReviewRequest,
    session: AsyncSession = Depends(get_db_session),
    service: TradeTrajectoryService = Depends(get_trade_trajectory_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        data = await service.upsert_periodic_review(
            session=session,
            user_id=current_user.id,
            period_type=payload.periodType,
            period_key=payload.periodKey,
            account_id=payload.accountId,
            title=payload.title,
            rating=payload.rating,
            highlights=payload.highlights,
            mistakes=payload.mistakes,
            content_md=payload.contentMd,
            next_plan=payload.nextPlan,
        )
        return ApiResponse.success_response(msg="周期复盘已保存", data=data)
    except ValueError as exc:
        return ApiResponse.failed_response(msg=str(exc), code=ResponseCode.FAILED.value)
    except Exception as exc:
        logger.error("保存周期复盘失败: {}", exc)
        return ApiResponse.failed_response(
            msg="保存周期复盘失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.delete("/periodic-reviews/{review_id}", summary="删除周期复盘")
async def delete_periodic_review(
    review_id: str,
    session: AsyncSession = Depends(get_db_session),
    service: TradeTrajectoryService = Depends(get_trade_trajectory_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        deleted = await service.delete_periodic_review(
            session=session,
            user_id=current_user.id,
            review_id=review_id,
        )
        if not deleted:
            return ApiResponse.failed_response(msg="周期复盘记录不存在", code=ResponseCode.NOT_FOUND.value)
        return ApiResponse.success_response(msg="周期复盘已删除", data={"deleted": True})
    except Exception as exc:
        logger.error("删除周期复盘失败: {}", exc)
        return ApiResponse.failed_response(
            msg="删除周期复盘失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.post("/trades/{trade_id}/ai-review", summary="一键生成单笔交易 AI 复盘诊断")
async def generate_trade_ai_review(
    trade_id: str,
    payload: Optional[GenerateTradeAiReviewRequest] = None,
    session: AsyncSession = Depends(get_db_session),
    ai_service: TradeReviewAiService = Depends(get_trade_review_ai_service),
    current_user: UserModel = Depends(get_current_user),
):
    req = payload or GenerateTradeAiReviewRequest()
    try:
        data = await ai_service.generate_trade_ai_review(
            session=session,
            user_id=current_user.id,
            trade_id=trade_id,
            llm_model_id=req.llmModelId,
            save_to_review=req.saveToReview,
        )
        return ApiResponse.success_response(msg="AI 复盘诊断已生成", data=data)
    except ValueError as exc:
        return ApiResponse.failed_response(msg=str(exc), code=ResponseCode.FAILED.value)
    except Exception as exc:
        logger.error("生成单笔 AI 复盘诊断失败: {}", exc)
        return ApiResponse.failed_response(
            msg="生成 AI 复盘诊断失败，请检查模型配置或稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.post("/periodic-reviews/ai-report", summary="一键生成周期 AI 复盘报告（日/周/月）")
async def generate_periodic_ai_report(
    payload: GeneratePeriodicAiReportRequest,
    session: AsyncSession = Depends(get_db_session),
    ai_service: TradeReviewAiService = Depends(get_trade_review_ai_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        data = await ai_service.generate_periodic_ai_report(
            session=session,
            user_id=current_user.id,
            period_type=payload.periodType,
            period_key=payload.periodKey,
            account_id=payload.accountId,
            llm_model_id=payload.llmModelId,
            save_to_review=payload.saveToReview,
        )
        return ApiResponse.success_response(msg="AI 周期复盘报告已生成", data=data)
    except ValueError as exc:
        return ApiResponse.failed_response(msg=str(exc), code=ResponseCode.FAILED.value)
    except Exception as exc:
        logger.error("生成周期 AI 复盘报告失败: {}", exc)
        return ApiResponse.failed_response(
            msg="生成 AI 周期报告失败，请检查模型配置或稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.get("/attribution", summary="获取复盘归因与习惯统计看板数据")
async def get_attribution_report(
    accountId: Optional[str] = Query(None, description="实盘账户ID"),
    symbol: Optional[str] = Query(None, description="交易对筛选"),
    startTime: Optional[str] = Query(None, description="开始时间（ISO）"),
    endTime: Optional[str] = Query(None, description="结束时间（ISO）"),
    session: AsyncSession = Depends(get_db_session),
    service: TradeTrajectoryService = Depends(get_trade_trajectory_service),
    current_user: UserModel = Depends(get_current_user),
):
    try:
        data = await service.get_attribution_report(
            session=session,
            user_id=current_user.id,
            account_id=accountId,
            symbol=symbol,
            start_time=startTime,
            end_time=endTime,
        )
        return ApiResponse.success_response(msg="获取成功", data=data)
    except ValueError as exc:
        return ApiResponse.failed_response(msg=str(exc), code=ResponseCode.FAILED.value)
    except Exception as exc:
        logger.error("获取复盘归因统计失败: {}", exc)
        return ApiResponse.failed_response(
            msg="获取复盘归因统计失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )
