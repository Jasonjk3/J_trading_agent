#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
交易账号管理 API 路由
"""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from app.public.dependencies.auth import get_current_user
from app.public.dependencies.database import get_db_session
from app.public.dependencies.response import ApiResponse, ResponseCode
from app.v1.services.trading_account_service import TradingAccountService
from models.inner_models.user_model import UserModel

router = APIRouter(prefix="/trading-accounts", tags=["交易账号管理"])


def get_trading_account_service() -> TradingAccountService:
    """获取交易账号管理服务实例"""
    return TradingAccountService()


@router.get("/overview", summary="获取交易账号总览（余额与近期收益）")
async def get_trading_accounts_overview(
    days: int = Query(30, description="近期收益统计天数：7/30/90"),
    period: str = Query("day", description="收益趋势汇总周期：day/week"),
    accountId: Optional[str] = Query(None, description="指定交易所账户ID（为空则汇总全部）"),
    session: AsyncSession = Depends(get_db_session),
    service: TradingAccountService = Depends(get_trading_account_service),
    current_user: UserModel = Depends(get_current_user),
):
    """
    获取当前用户的交易账号资产余额、各账号卡片摘要及近期收益趋势
    """
    try:
        data = await service.get_overview(
            session=session,
            user_id=current_user.id,
            days=days,
            period=period,
            account_id=accountId,
        )
        return ApiResponse.success_response(msg="获取成功", data=data)
    except ValueError as e:
        return ApiResponse.failed_response(msg=str(e), code=ResponseCode.FAILED.value)
    except Exception as e:
        logger.error(f"获取交易账号总览失败: {e}")
        return ApiResponse.failed_response(
            msg="获取交易账号总览失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )
