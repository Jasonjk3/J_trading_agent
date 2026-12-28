#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
交易轨迹与复盘请求/响应 Schema
"""
from typing import List, Optional
from pydantic import BaseModel, Field, field_validator

from models.inner_models.trade_trajectory_model import ReviewEmotion, ReviewPeriodType


ALLOWED_INST_TYPES = {"SPOT", "SWAP", "FUTURES", "MARGIN"}


class SyncTradeTrajectoryRequest(BaseModel):
    """触发实盘成交同步请求"""
    accountId: Optional[str] = Field(None, description="指定交易所账户ID；为空则同步全部已验证启用账户")
    instTypes: Optional[List[str]] = Field(
        default=None,
        description="拉取历史成交的产品类型列表，默认 ['SWAP', 'SPOT', 'FUTURES', 'MARGIN']"
    )
    includeArchive: bool = Field(
        default=True,
        description="是否同时拉取近3个月历史成交（/trade/fills-history）"
    )
    limit: int = Field(default=100, ge=1, le=100, description="单次接口拉取条数上限")

    @field_validator("instTypes")
    @classmethod
    def validate_inst_types(cls, value: Optional[List[str]]) -> Optional[List[str]]:
        if value is None:
            return None
        normalized: List[str] = []
        for item in value:
            code = str(item or "").strip().upper()
            if not code:
                continue
            if code not in ALLOWED_INST_TYPES:
                raise ValueError(f"不支持的产品类型: {item}，可选值: {', '.join(sorted(ALLOWED_INST_TYPES))}")
            if code not in normalized:
                normalized.append(code)
        return normalized or None


class UpsertTradeReviewRequest(BaseModel):
    """创建/更新单笔交易复盘请求"""
    rating: Optional[int] = Field(None, ge=1, le=5, description="执行纪律评分（1-5星）")
    emotion: Optional[str] = Field(None, description="交易情绪")
    positiveTags: List[str] = Field(default_factory=list, description="做对的亮点标签")
    negativeTags: List[str] = Field(default_factory=list, description="问题/失误标签")
    entryReason: Optional[str] = Field(None, max_length=2000, description="当时入场/操作逻辑")
    contentMd: Optional[str] = Field(None, max_length=20000, description="复盘笔记（Markdown）")
    improvementAction: Optional[str] = Field(None, max_length=2000, description="后续改进动作与纪律")

    @field_validator("emotion")
    @classmethod
    def validate_emotion(cls, value: Optional[str]) -> Optional[str]:
        if value is None or str(value).strip() == "":
            return None
        raw = str(value).strip().lower()
        valid = {e.value for e in ReviewEmotion}
        if raw not in valid:
            raise ValueError(f"不支持的情绪类型: {value}，可选值: {', '.join(sorted(valid))}")
        return raw

    @field_validator("positiveTags", "negativeTags")
    @classmethod
    def sanitize_tags(cls, value: List[str]) -> List[str]:
        cleaned: List[str] = []
        for item in value or []:
            tag = str(item or "").strip()
            if not tag:
                continue
            if len(tag) > 30:
                tag = tag[:30]
            if tag not in cleaned:
                cleaned.append(tag)
            if len(cleaned) >= 12:
                break
        return cleaned


class UpsertPeriodicReviewRequest(BaseModel):
    """创建或更新周期复盘请求（日/周/月）"""
    periodType: str = Field(..., description="周期类型：daily/weekly/monthly")
    periodKey: str = Field(..., description="周期键：YYYY-MM-DD / YYYY-Www / YYYY-MM")
    accountId: Optional[str] = Field(None, description="指定实盘账户ID；为空表示全部实盘账户")
    title: Optional[str] = Field(None, max_length=120, description="复盘标题")
    rating: Optional[int] = Field(None, ge=1, le=5, description="本周期执行纪律评分（1-5）")
    highlights: Optional[str] = Field(None, max_length=4000, description="本周期做得好的地方")
    mistakes: Optional[str] = Field(None, max_length=4000, description="本周期暴露的主要问题")
    contentMd: Optional[str] = Field(None, max_length=30000, description="周期详细复盘笔记（Markdown）")
    nextPlan: Optional[str] = Field(None, max_length=4000, description="下一周期交易计划与核心纪律")

    @field_validator("periodType")
    @classmethod
    def validate_period_type(cls, value: str) -> str:
        raw = str(value or "").strip().lower()
        valid = {e.value for e in ReviewPeriodType}
        if raw not in valid:
            raise ValueError(f"不支持的周期类型: {value}，可选值: {', '.join(sorted(valid))}")
        return raw

    @field_validator("periodKey")
    @classmethod
    def validate_period_key(cls, value: str) -> str:
        cleaned = str(value or "").strip()
        if not cleaned:
            raise ValueError("periodKey 不能为空")
        return cleaned


class GenerateTradeAiReviewRequest(BaseModel):
    """生成单笔交易 AI 复盘诊断请求"""
    llmModelId: Optional[int] = Field(None, ge=1, description="指定模型管理中的模型ID；为空使用默认模型")
    saveToReview: bool = Field(default=True, description="是否将 AI 诊断自动持久化到该笔复盘记录")


class GeneratePeriodicAiReportRequest(BaseModel):
    """生成周期 AI 复盘报告请求"""
    periodType: str = Field(..., description="周期类型：daily/weekly/monthly")
    periodKey: str = Field(..., description="周期键：YYYY-MM-DD / YYYY-Www / YYYY-MM")
    accountId: Optional[str] = Field(None, description="指定实盘账户ID；为空表示全部实盘账户")
    llmModelId: Optional[int] = Field(None, ge=1, description="指定模型管理中的模型ID；为空使用默认模型")
    saveToReview: bool = Field(default=True, description="是否将 AI 报告自动持久化到周期复盘记录")

    @field_validator("periodType")
    @classmethod
    def validate_period_type(cls, value: str) -> str:
        raw = str(value or "").strip().lower()
        valid = {e.value for e in ReviewPeriodType}
        if raw not in valid:
            raise ValueError(f"不支持的周期类型: {value}，可选值: {', '.join(sorted(valid))}")
        return raw

    @field_validator("periodKey")
    @classmethod
    def validate_period_key(cls, value: str) -> str:
        cleaned = str(value or "").strip()
        if not cleaned:
            raise ValueError("periodKey 不能为空")
        return cleaned
