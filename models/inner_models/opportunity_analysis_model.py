#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
机会分析扫描记录数据库模型
"""
from datetime import datetime
from enum import Enum as PyEnum

from sqlalchemy import Column, DateTime, Float, Index, Integer, JSON, String, Text

from models.inner_models.base import Base


class OpportunityScanStatus(str, PyEnum):
    COMPLETED = "completed"
    FAILED = "failed"


class OpportunityScanRunModel(Base):
    """机会分析扫描快照记录表"""
    __tablename__ = "opportunity_scan_runs"

    id = Column(String(36), primary_key=True, comment="扫描记录ID (UUID)")
    user_id = Column(String(36), nullable=False, index=True, comment="所属用户ID")

    # 扫描配置参数
    market_scope = Column(String(24), nullable=False, default="all", comment="标的池：all / crypto_swap / crypto_spot / us_stock_swap")
    scenario = Column(String(32), nullable=False, default="all", comment="场景：all / breakout / reversion / squeeze / derivatives / relative_strength / news_catalyst")
    timeframe = Column(String(16), nullable=False, default="4h", comment="主分析周期：15m / 1h / 4h / 1d")
    direction = Column(String(16), nullable=False, default="all", comment="方向筛选：all / long / short / neutral")
    min_volume_usdt = Column(Float, nullable=False, default=10_000_000.0, comment="24H最小成交额门槛(USDT)")

    # 扫描状态与统计
    status = Column(String(20), nullable=False, default=OpportunityScanStatus.COMPLETED.value, comment="状态")
    scanned_universe_count = Column(Integer, nullable=False, default=0, comment="初筛标的池总数")
    analyzed_candidate_count = Column(Integer, nullable=False, default=0, comment="深度精算候选数")
    opportunity_count = Column(Integer, nullable=False, default=0, comment="命中机会数")
    duration_ms = Column(Integer, nullable=False, default=0, comment="扫描耗时(ms)")
    error_message = Column(Text, nullable=True, comment="失败原因")

    # 核心结构化快照
    market_regime_json = Column(JSON, nullable=True, comment="市场体制温度计快照")
    signals_json = Column(JSON, nullable=True, comment="机会候选列表快照")
    ai_brief_json = Column(JSON, nullable=True, comment="按需生成的AI机会快评")
    llm_model_name = Column(String(100), nullable=True, comment="AI快评使用的模型名称")

    created_at = Column(DateTime, default=datetime.now, nullable=False, index=True, comment="扫描时间")

    __table_args__ = (
        Index("idx_opportunity_scan_user_created", "user_id", "created_at"),
    )

    def __repr__(self) -> str:
        return f"<OpportunityScanRunModel(id={self.id}, scope={self.market_scope}, count={self.opportunity_count})>"
