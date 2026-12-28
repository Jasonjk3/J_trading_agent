#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
持仓分析（Position Analysis）请求与响应 Schema
"""
from typing import Literal, Optional

from pydantic import BaseModel, Field


class StressTestRequest(BaseModel):
    """组合极端行情压力测试请求"""

    accountId: Optional[str] = Field(None, description="指定交易账号ID，为空表示全部实盘账号")
    btcShockPct: float = Field(..., ge=-80.0, le=200.0, description="假设 BTC 涨跌幅（%），如 -10 表示下跌 10%")
    respectStopLoss: bool = Field(True, description="是否按交易所已有止损/止盈单截断")
    volatilityMultiplier: float = Field(1.0, ge=0.5, le=3.0, description="波动率放大系数")


class CreatePositionAiDiagnosisRequest(BaseModel):
    """发起 AI 持仓风控官诊断请求"""

    scope: Literal["portfolio", "single"] = Field("portfolio", description="诊断范围：portfolio（组合）或 single（单仓）")
    accountId: Optional[str] = Field(None, description="交易账号ID")
    positionId: Optional[str] = Field(None, description="持仓ID（single 模式可选）")
    symbol: Optional[str] = Field(None, description="交易对（single 模式可选）")
    side: Optional[Literal["long", "short"]] = Field(None, description="持仓方向（single 模式可选）")
    mode: Literal["standard", "deep"] = Field("deep", description="诊断模式：deep（深度对抗）或 standard（标准快速）")
    llmModelId: Optional[int] = Field(None, description="模型管理中的模型 ID")
    llmModelName: Optional[str] = Field(None, description="模型名称展示覆盖")
    userIntent: Optional[str] = Field(None, max_length=1500, description="用户补充的持仓目标或风控底线")
    asyncRun: bool = Field(False, description="是否后台异步执行（默认同步等待完成）")
