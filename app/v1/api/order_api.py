#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
订单与成交记录 API 路由
"""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from app.public.dependencies.auth import get_current_user
from app.public.dependencies.database import get_db_session
from app.public.dependencies.response import ApiResponse, ResponseCode
from app.v1.schemas.order_schema import OrderSide, OrderStatus
from app.v1.services.order_service import OrderService
from app.v1.services.query_contracts import QueryUnavailable
from models.inner_models.user_model import UserModel

router = APIRouter(tags=["订单与成交记录"])


def get_order_service() -> OrderService:
    """获取订单服务实例"""
    return OrderService()


@router.get("/orders", summary="获取订单列表")
async def get_order_list(
    startTime: Optional[str] = Query(None, description="开始时间（ISO 8601）"),
    endTime: Optional[str] = Query(None, description="结束时间（ISO 8601）"),
    exchange: Optional[str] = Query(None, description="交易所标识，如 okx"),
    accountId: Optional[str] = Query(None, description="交易所账户ID"),
    symbol: Optional[str] = Query(None, description="交易对，如 BTC-USDT"),
    side: Optional[str] = Query(None, description="方向：buy/sell"),
    status: Optional[str] = Query(None, description="状态：pending/partial/filled/cancelled/failed"),
    page: int = Query(1, ge=1, description="页码"),
    pageSize: int = Query(10, ge=1, le=100, description="每页数量"),
    session: AsyncSession = Depends(get_db_session),
    service: OrderService = Depends(get_order_service),
    current_user: UserModel = Depends(get_current_user),
):
    """获取当前用户的历史订单与未成交订单列表"""
    try:
        valid_sides = {item.value for item in OrderSide}
        if side and side not in valid_sides:
            return ApiResponse.failed_response(
                msg=f"无效的订单方向: {side}，可选值: buy, sell",
                code=ResponseCode.FAILED.value,
            )

        valid_statuses = {item.value for item in OrderStatus}
        if status and status not in valid_statuses:
            return ApiResponse.failed_response(
                msg=f"无效的订单状态: {status}",
                code=ResponseCode.FAILED.value,
            )

        orders, total, summary = await service.get_orders(
            session=session,
            user_id=current_user.id,
            start_time=startTime,
            end_time=endTime,
            exchange=exchange,
            account_id=accountId,
            symbol=symbol,
            side=side,
            status=status,
            page=page,
            page_size=pageSize,
        )

        return ApiResponse.success_response(
            msg="获取成功",
            data={
                "list": orders,
                "total": total,
                "summary": summary,
            },
        )
    except (ValueError, QueryUnavailable) as e:
        return ApiResponse.failed_response(msg=str(e), code=ResponseCode.FAILED.value)
    except Exception as e:
        logger.error(f"获取订单列表失败: {e}")
        return ApiResponse.failed_response(
            msg="获取订单列表失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )


@router.get("/trades", summary="获取成交明细列表")
async def get_trade_list(
    startTime: Optional[str] = Query(None, description="开始时间（ISO 8601）"),
    endTime: Optional[str] = Query(None, description="结束时间（ISO 8601）"),
    exchange: Optional[str] = Query(None, description="交易所标识，如 okx"),
    accountId: Optional[str] = Query(None, description="交易所账户ID"),
    symbol: Optional[str] = Query(None, description="交易对，如 BTC-USDT"),
    side: Optional[str] = Query(None, description="方向：buy/sell"),
    page: int = Query(1, ge=1, description="页码"),
    pageSize: int = Query(10, ge=1, le=100, description="每页数量"),
    session: AsyncSession = Depends(get_db_session),
    service: OrderService = Depends(get_order_service),
    current_user: UserModel = Depends(get_current_user),
):
    """获取当前用户的成交明细列表"""
    try:
        valid_sides = {item.value for item in OrderSide}
        if side and side not in valid_sides:
            return ApiResponse.failed_response(
                msg=f"无效的成交方向: {side}，可选值: buy, sell",
                code=ResponseCode.FAILED.value,
            )

        trades, total, summary = await service.get_trades(
            session=session,
            user_id=current_user.id,
            start_time=startTime,
            end_time=endTime,
            exchange=exchange,
            account_id=accountId,
            symbol=symbol,
            side=side,
            page=page,
            page_size=pageSize,
        )

        return ApiResponse.success_response(
            msg="获取成功",
            data={
                "list": trades,
                "total": total,
                "summary": summary,
            },
        )
    except (ValueError, QueryUnavailable) as e:
        return ApiResponse.failed_response(msg=str(e), code=ResponseCode.FAILED.value)
    except Exception as e:
        logger.error(f"获取成交明细失败: {e}")
        return ApiResponse.failed_response(
            msg="获取成交明细失败，请稍后重试",
            code=ResponseCode.SYSTEM_ERROR.value,
        )
