#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
机会分析 API 请求与响应 Schema
"""
from typing import Literal, Optional
from pydantic import BaseModel, Field

OpportunityMarketScope = Literal["all", "crypto_swap", "crypto_spot", "us_stock_swap"]
OpportunityScenario = Literal[
    "all",
    "breakout",
    "reversion",
    "squeeze",
    "derivatives",
    "relative_strength",
    "news_catalyst",
]
OpportunityTimeframe = Literal["15m", "1h", "4h", "1d"]
OpportunityDirection = Literal["all", "long", "short", "neutral"]


class OpportunityScanRequest(BaseModel):
    """手动触发全市场机会扫描请求"""
    marketScope: OpportunityMarketScope = Field(
        default="all",
        description="标的池：all(全部) / crypto_swap(加密永续) / crypto_spot(加密现货) / us_stock_swap(美股永续)",
    )
    scenario: OpportunityScenario = Field(
        default="all",
        description="机会场景：all / breakout / reversion / squeeze / derivatives / relative_strength / news_catalyst",
    )
    timeframe: OpportunityTimeframe = Field(default="4h", description="主分析周期：15m / 1h / 4h / 1d")
    direction: OpportunityDirection = Field(default="all", description="方向筛选：all / long / short / neutral")
    minVolumeUsdt: float = Field(
        default=5_000_000.0,
        ge=0,
        description="24H 最小成交额门槛（USDT），美股永续自动按低门槛兼容",
    )
    maxCandidates: int = Field(default=32, ge=8, le=60, description="深度精算候选上限")
    limit: int = Field(default=24, ge=5, le=50, description="最终输出机会条数上限")
    keyword: Optional[str] = Field(default=None, max_length=40, description="可选关键词过滤，如 BTC / NVDA")


class OpportunityAiBriefRequest(BaseModel):
    """按需生成 AI 机会快评请求"""
    llmModelId: Optional[int] = Field(default=None, description="指定 LLM 模型 ID，留空使用系统默认模型")
    topN: int = Field(default=8, ge=3, le=15, description="纳入 AI 快评的 Top 候选数量")
