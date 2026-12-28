#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
订单与成交记录相关 Schema
"""
from enum import Enum as PyEnum
from typing import List, Optional

from pydantic import BaseModel, Field


class OrderSide(str, PyEnum):
    """订单方向枚举"""
    BUY = "buy"
    SELL = "sell"


class OrderType(str, PyEnum):
    """订单类型枚举"""
    MARKET = "market"
    LIMIT = "limit"


class OrderStatus(str, PyEnum):
    """订单状态枚举"""
    PENDING = "pending"
    PARTIAL = "partial"
    FILLED = "filled"
    CANCELLED = "cancelled"
    FAILED = "failed"


class OrderListItem(BaseModel):
    """订单列表项"""
    id: str = Field(..., description="订单ID")
    exchange: str = Field(..., description="交易所标识")
    symbol: str = Field(..., description="交易对")
    side: str = Field(..., description="方向：buy/sell")
    type: str = Field(..., description="类型：market/limit")
    quantity: str = Field(..., description="委托数量")
    price: Optional[str] = Field(None, description="价格")
    filledQuantity: Optional[str] = Field(None, description="已成交数量")
    amount: Optional[str] = Field(None, description="成交额")
    fee: Optional[str] = Field(None, description="手续费")
    status: str = Field(..., description="订单状态")
    createdAt: str = Field(..., description="创建时间（ISO 8601）")
    updatedAt: Optional[str] = Field(None, description="更新时间（ISO 8601）")


class TradeListItem(BaseModel):
    """成交明细项"""
    id: str = Field(..., description="成交ID")
    orderId: str = Field(..., description="关联订单ID")
    exchange: str = Field(..., description="交易所标识")
    symbol: str = Field(..., description="交易对")
    side: str = Field(..., description="方向：buy/sell")
    quantity: str = Field(..., description="成交数量")
    price: str = Field(..., description="成交价格")
    amount: str = Field(..., description="成交额")
    fee: str = Field(..., description="手续费")
    createdAt: str = Field(..., description="成交时间（ISO 8601）")


class OrderListResponse(BaseModel):
    """订单列表响应"""
    list: List[OrderListItem] = Field(..., description="订单列表")
    total: int = Field(..., description="总数")


class TradeListResponse(BaseModel):
    """成交列表响应"""
    list: List[TradeListItem] = Field(..., description="成交列表")
    total: int = Field(..., description="总数")
