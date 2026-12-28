#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
持仓分析（Position Analysis）AI 诊断报告数据库模型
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


class PositionAnalysisScope(str, PyEnum):
    """诊断范围"""

    PORTFOLIO = "portfolio"
    SINGLE = "single"


class PositionAnalysisMode(str, PyEnum):
    """诊断模式"""

    STANDARD = "standard"
    DEEP = "deep"


class PositionAnalysisStatus(str, PyEnum):
    """任务状态"""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class PositionAnalysisReportModel(Base):
    """持仓分析 AI 诊断报告持久化表"""

    __tablename__ = "position_analysis_reports"

    id = Column(String(36), primary_key=True, comment="报告ID")
    user_id = Column(String(36), nullable=False, index=True, comment="所属用户ID")
    account_id = Column(String(64), nullable=True, index=True, comment="关联交易账号ID（为空表示全部账号汇总）")
    account_remark = Column(String(120), nullable=False, default="", comment="交易账号备注")
    scope = Column(String(20), nullable=False, default=PositionAnalysisScope.PORTFOLIO.value, comment="范围：portfolio/single")
    position_id = Column(String(128), nullable=True, comment="持仓ID（单仓诊断时填写）")
    symbol = Column(String(64), nullable=True, index=True, comment="交易对（单仓诊断时填写）")
    side = Column(String(16), nullable=True, comment="持仓方向：long/short")

    mode = Column(String(20), nullable=False, default=PositionAnalysisMode.DEEP.value, comment="诊断模式：deep/standard")
    status = Column(
        String(20),
        nullable=False,
        default=PositionAnalysisStatus.PENDING.value,
        index=True,
        comment="任务状态：pending/running/completed/failed",
    )
    progress_step = Column(String(255), nullable=False, default="", comment="当前执行阶段说明")
    progress_percent = Column(Integer, nullable=False, default=0, comment="执行进度百分比（0-100）")

    llm_model_id = Column(Integer, nullable=True, comment="使用的模型管理主键 ID")
    llm_model_name = Column(String(120), nullable=False, default="", comment="使用的模型展示名称")
    user_intent = Column(Text, nullable=True, comment="用户补充的持仓目标或风控底线")

    health_score_at_analysis = Column(Integer, nullable=False, default=0, comment="诊断发起时的组合健康评分")
    verdict_action = Column(String(40), nullable=False, default="HOLD", comment="核心处置动作枚举")
    verdict_label = Column(String(120), nullable=False, default="", comment="核心处置动作中文标签")
    confidence = Column(Integer, nullable=False, default=70, comment="置信度（0-100）")
    executive_summary = Column(Text, nullable=False, default="", comment="核心一句话裁决")

    price_at_analysis = Column(Float, nullable=True, comment="诊断发起时的标记价格（单仓）")
    current_price = Column(Float, nullable=True, comment="最近一次复验价格（单仓）")
    unrealized_pnl_at_analysis = Column(Float, nullable=False, default=0.0, comment="诊断发起时的未实现盈亏")

    position_snapshot_json = Column(JSON, nullable=False, default=dict, comment="发起诊断时的持仓与组合量化快照")
    structured_json = Column(JSON, nullable=False, default=dict, comment="结构化风控裁决/论据/剧本/止盈止损建议")
    report_md = Column(Text, nullable=False, default="", comment="完整 Markdown 报告")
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
        Index("idx_pos_analysis_user_created", "user_id", "created_at"),
        Index("idx_pos_analysis_user_symbol", "user_id", "symbol"),
        {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"},
    )

    def __repr__(self) -> str:
        return (
            f"<PositionAnalysisReportModel(id={self.id}, scope={self.scope}, "
            f"symbol={self.symbol}, verdict={self.verdict_action}, status={self.status})>"
        )
