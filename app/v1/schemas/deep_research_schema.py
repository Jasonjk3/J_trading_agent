#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
深度研判 API 请求与校验 Schema
"""
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator


class CreateDeepResearchRequest(BaseModel):
    """发起深度研判请求体"""
    symbol: str = Field(..., min_length=2, max_length=64, description="交易对，如 BTC-USDT-SWAP / BTC-USDT")
    mode: Literal["standard", "deep"] = Field("deep", description="研判模式：deep(多空对抗) / standard(标准综合)")
    llmModelId: Optional[int] = Field(None, ge=1, description="模型管理中的模型 ID；为空时使用默认模型")
    llmModelName: Optional[str] = Field(None, max_length=120, description="模型展示名称（可选，后端以模型管理为准）")
    newsAgentIds: List[str] = Field(default_factory=list, description="关联的消息面采集任务 ID 列表，为空则自动匹配全部")
    customContext: Optional[str] = Field(None, max_length=2000, description="手动补充的突发事件或重点关注点")
    asyncRun: bool = Field(
        False,
        description="是否异步后台执行：true 立即返回 running 任务供前端轮询真实进度；false 同步等待完成后返回完整研报",
    )

    @field_validator("symbol")
    @classmethod
    def validate_symbol(cls, value: str) -> str:
        cleaned = (value or "").strip().upper()
        if not cleaned:
            raise ValueError("交易对不能为空")
        return cleaned

    @field_validator("newsAgentIds", mode="before")
    @classmethod
    def normalize_news_agent_ids(cls, value):
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError("newsAgentIds 必须为字符串数组")
        seen = set()
        out: List[str] = []
        for item in value:
            s = str(item or "").strip()
            if s and s not in seen:
                seen.add(s)
                out.append(s)
        return out

    @field_validator("customContext")
    @classmethod
    def normalize_custom_context(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None
