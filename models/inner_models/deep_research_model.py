#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
深度研判（Deep Research）数据库模型
"""
from datetime import datetime
from enum import Enum as PyEnum

from sqlalchemy import (
    Column,
    DateTime,
    Float,
    Index,
    Integer,
    JSON,
    String,
    Text,
)

from models.inner_models.base import Base


class DeepResearchMode(str, PyEnum):
    """深度研判模式"""
    STANDARD = "standard"
    DEEP = "deep"


class DeepResearchStatus(str, PyEnum):
    """深度研判任务状态"""
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class DeepResearchBias(str, PyEnum):
    """综合研判方向"""
    STRONG_BULLISH = "strong_bullish"
    BULLISH = "bullish"
    NEUTRAL = "neutral"
    BEARISH = "bearish"
    STRONG_BEARISH = "strong_bearish"


class DeepResearchReportModel(Base):
    """深度研判报告持久化表"""
    __tablename__ = "deep_research_reports"

    id = Column(String(36), primary_key=True, comment="研报ID")
    user_id = Column(String(36), nullable=False, index=True, comment="所属用户ID")
    symbol = Column(String(64), nullable=False, index=True, comment="标准化交易对，如 BTC-USDT-SWAP")
    inst_type = Column(String(20), nullable=False, default="SWAP", comment="产品类型：SWAP/SPOT")
    mode = Column(String(20), nullable=False, default=DeepResearchMode.DEEP.value, comment="研判模式：deep/standard")
    status = Column(
        String(20),
        nullable=False,
        default=DeepResearchStatus.PENDING.value,
        index=True,
        comment="任务状态：pending/running/completed/failed",
    )
    progress_step = Column(String(255), nullable=False, default="", comment="当前执行阶段说明")
    progress_percent = Column(Integer, nullable=False, default=0, comment="执行进度百分比（0-100）")

    llm_model_id = Column(Integer, nullable=True, comment="使用的模型管理主键 ID")
    llm_model_name = Column(String(120), nullable=False, default="", comment="使用的模型展示名称")
    news_agent_ids = Column(JSON, nullable=False, default=list, comment="关联的消息面采集任务 ID 列表")
    custom_context = Column(Text, nullable=True, comment="用户手动补充的突发事件或关注点")

    price_at_analysis = Column(Float, nullable=False, default=0.0, comment="研判发起时的基准价格")
    current_price = Column(Float, nullable=False, default=0.0, comment="最近一次记录或复验价格")
    change_24h_pct = Column(Float, nullable=False, default=0.0, comment="发起研判时的 24h 涨跌幅(%)")
    overall_bias = Column(
        String(24),
        nullable=False,
        default=DeepResearchBias.NEUTRAL.value,
        comment="综合研判倾向",
    )
    confidence = Column(Integer, nullable=False, default=50, comment="综合研判置信度（0-100）")
    executive_summary = Column(Text, nullable=False, default="", comment="核心一句话研判结论")

    timeframes_json = Column(JSON, nullable=False, default=list, comment="多周期共振指标快照")
    kline_series_json = Column(JSON, nullable=False, default=dict, comment="多周期 K 线序列快照")
    derivatives_json = Column(JSON, nullable=True, comment="衍生品资金费率/OI/多空比快照")
    news_items_json = Column(JSON, nullable=False, default=list, comment="匹配到的消息面与宏观事件")
    structured_json = Column(JSON, nullable=False, default=dict, comment="结构化情景推演/多空论据/关键位")
    report_md = Column(Text, nullable=False, default="", comment="完整深度研报 Markdown")
    error_message = Column(Text, nullable=True, comment="失败原因说明")

    created_at = Column(DateTime, nullable=False, default=datetime.now, index=True, comment="创建时间")
    completed_at = Column(DateTime, nullable=True, comment="完成时间")
    updated_at = Column(
        DateTime,
        nullable=False,
        default=datetime.now,
        onupdate=datetime.now,
        comment="更新时间",
    )

    __table_args__ = (
        Index("idx_deep_research_user_created", "user_id", "created_at"),
        Index("idx_deep_research_user_symbol", "user_id", "symbol"),
        {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"},
    )

    def __repr__(self) -> str:
        return (
            f"<DeepResearchReportModel(id={self.id}, symbol={self.symbol}, "
            f"mode={self.mode}, status={self.status}, bias={self.overall_bias})>"
        )
