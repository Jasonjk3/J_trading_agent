#!/usr/bin/env python
# -*- coding: utf-8 -*-
# @Time : 2026/03/10
# @Author : Jason
# @Email : Jasonforjob@qq.com
"""
市场数据相关Schema
"""
from pydantic import BaseModel, Field
from typing import List, Optional, Literal


class MarketSymbolItem(BaseModel):
    """交易对信息"""
    symbol: str = Field(..., description="交易对ID，如 BTC-USDT")
    baseAsset: str = Field(..., description="基础币种，如 BTC")
    quoteAsset: str = Field(..., description="计价币种，如 USDT")


class MarketSymbolListResponse(BaseModel):
    """交易对列表响应"""
    list: List[MarketSymbolItem]


class KlineItem(BaseModel):
    """K线数据项"""
    time: str = Field(..., description="时间戳")
    open: str = Field(..., description="开盘价")
    high: str = Field(..., description="最高价")
    low: str = Field(..., description="最低价")
    close: str = Field(..., description="收盘价")
    volume: str = Field(..., description="成交量")


class KlineListResponse(BaseModel):
    """K线数据响应"""
    list: List[KlineItem]


MarketInterval = Literal["15m", "1h", "4h", "1d"]
RecommendationType = Literal["bullish", "bearish", "neutral"]


class MarketIndicators(BaseModel):
    """市场指标数据"""
    symbol: str = Field(..., description="交易对")
    interval: MarketInterval = Field(..., description="时间周期")
    latestPrice: str = Field(..., description="最新价格")
    change24h: str = Field(..., description="24小时涨跌幅")
    high24h: str = Field(..., description="24小时最高价")
    low24h: str = Field(..., description="24小时最低价")
    volume24h: str = Field(..., description="24小时成交量")
    ma5: str = Field(default="0", description="5日均线")
    ma10: str = Field(default="0", description="10日均线")
    ma20: str = Field(default="0", description="20日均线")
    rsi14: str = Field(default="0", description="14日RSI")
    macd: str = Field(default="0", description="MACD")
    signal: str = Field(default="0", description="Signal线")
    histogram: str = Field(default="0", description="MACD柱状图")
    volatility: str = Field(default="0", description="波动率")
    recommendation: RecommendationType = Field(default="neutral", description="建议: bullish/bearish/neutral")


class KlineQueryParams(BaseModel):
    """K线查询参数"""
    symbol: str = Field(..., description="交易对，如 BTC-USDT")
    interval: MarketInterval = Field(..., description="时间周期")
    limit: Optional[int] = Field(default=100, ge=1, le=300, description="获取数量")


class IndicatorsQueryParams(BaseModel):
    """指标查询参数"""
    symbol: str = Field(..., description="交易对，如 BTC-USDT")
    interval: MarketInterval = Field(..., description="时间周期")


# ============================================================================
# 自选交易对相关 Schema
# ============================================================================

FavoriteBias = Literal["long", "short", "neutral"]
FavoriteSource = Literal["manual", "opportunity", "deep_research"]


class FavoriteSymbolItem(BaseModel):
    """自选交易对项"""
    id: int = Field(..., description="自选ID")
    symbol: str = Field(..., description="交易对，如 BTC-USDT-SWAP / BTC-USDT")
    canonicalSymbol: Optional[str] = Field(None, description="规范简称，如 BTCUSDT")
    name: str = Field(..., description="显示名称，如 BTC")
    assetClass: str = Field(default="crypto", description="资产类别：crypto / us_stock")
    instType: str = Field(default="SPOT", description="市场类型：SWAP / SPOT")
    groupName: str = Field(default="默认自选", description="自选分组")
    pinned: bool = Field(default=False, description="是否置顶")
    sortOrder: int = Field(default=0, description="排序顺序")
    source: str = Field(default="manual", description="来源")
    bias: str = Field(default="neutral", description="方向倾向")
    addedPrice: Optional[float] = Field(None, description="加入自选时价格")
    targetEntryLow: Optional[float] = Field(None, description="关注区间下沿")
    targetEntryHigh: Optional[float] = Field(None, description="关注区间上沿")
    invalidationPrice: Optional[float] = Field(None, description="失效参考位")
    targetPrice: Optional[float] = Field(None, description="目标参考位")
    opportunityScore: Optional[int] = Field(None, description="机会评分")
    thesis: str = Field(default="", description="入池逻辑/备注")
    tags: List[str] = Field(default_factory=list, description="标签")
    createdAt: Optional[str] = Field(None, description="创建时间")
    updatedAt: Optional[str] = Field(None, description="更新时间")
    # 实时数据（可选）
    price: Optional[str] = Field(None, description="最新价格")
    change: Optional[str] = Field(None, description="24小时涨跌幅")


class FavoriteSymbolListResponse(BaseModel):
    """自选交易对列表响应"""
    list: List[FavoriteSymbolItem]


class AddFavoriteRequest(BaseModel):
    """添加自选请求"""
    symbol: str = Field(..., description="交易对，如 BTC-USDT-SWAP / BTC-USDT / AAPL-USDT-SWAP")
    name: Optional[str] = Field(None, description="显示名称，如 BTC")
    instType: Optional[Literal["SWAP", "SPOT"]] = Field(None, description="市场类型：SWAP / SPOT")
    groupName: Optional[str] = Field(default="默认自选", max_length=40, description="自选分组")
    pinned: Optional[bool] = Field(default=False, description="是否置顶")
    source: Optional[FavoriteSource] = Field(default="manual", description="入池来源")
    bias: Optional[FavoriteBias] = Field(default="neutral", description="方向倾向")
    addedPrice: Optional[float] = Field(None, description="入池参考价格")
    targetEntryLow: Optional[float] = Field(None, description="关注区间下沿")
    targetEntryHigh: Optional[float] = Field(None, description="关注区间上沿")
    invalidationPrice: Optional[float] = Field(None, description="结构失效/止损参考位")
    targetPrice: Optional[float] = Field(None, description="第一目标参考位")
    opportunityScore: Optional[int] = Field(None, ge=0, le=100, description="机会评分")
    thesis: Optional[str] = Field(None, max_length=1000, description="入池逻辑/备注")
    tags: Optional[List[str]] = Field(None, description="标签列表")


class UpdateFavoriteRequest(BaseModel):
    """编辑自选请求"""
    name: Optional[str] = Field(None, max_length=60, description="显示名称")
    groupName: Optional[str] = Field(None, max_length=40, description="自选分组")
    pinned: Optional[bool] = Field(None, description="是否置顶")
    bias: Optional[FavoriteBias] = Field(None, description="方向倾向")
    addedPrice: Optional[float] = Field(None, description="入池参考价格")
    targetEntryLow: Optional[float] = Field(None, description="关注区间下沿")
    targetEntryHigh: Optional[float] = Field(None, description="关注区间上沿")
    invalidationPrice: Optional[float] = Field(None, description="结构失效/止损参考位")
    targetPrice: Optional[float] = Field(None, description="第一目标参考位")
    opportunityScore: Optional[int] = Field(None, ge=0, le=100, description="机会评分")
    thesis: Optional[str] = Field(None, max_length=1000, description="入池逻辑/备注")
    tags: Optional[List[str]] = Field(None, description="标签列表")


class BatchFavoriteRequest(BaseModel):
    """批量操作自选请求"""
    ids: List[int] = Field(..., min_length=1, description="自选记录ID列表")
    action: Literal["delete", "move_group", "pin", "unpin"] = Field(..., description="批量动作")
    groupName: Optional[str] = Field(None, max_length=40, description="目标分组名称（move_group时必填）")


class RemoveFavoriteRequest(BaseModel):
    """移除自选请求"""
    symbol: str = Field(..., description="交易对，如 BTC-USDT")


class UpdateFavoriteSortRequest(BaseModel):
    """更新自选排序请求"""
    items: List[dict] = Field(..., description="排序列表，如 [{symbol: 'BTC-USDT', sortOrder: 1}]")
