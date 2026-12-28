#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
交易轨迹与复盘数据库模型（实盘账户）
"""
from datetime import datetime
from decimal import Decimal
from enum import Enum as PyEnum

from sqlalchemy import (
    Column,
    DateTime,
    DECIMAL,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)

from models.inner_models.base import Base


class TradeAction(str, PyEnum):
    """标准化交易动作"""
    OPEN_LONG = "open_long"
    CLOSE_LONG = "close_long"
    OPEN_SHORT = "open_short"
    CLOSE_SHORT = "close_short"
    BUY = "buy"
    SELL = "sell"


class TradeSource(str, PyEnum):
    """交易触发来源"""
    MANUAL = "manual"
    AGENT = "agent"


class ReviewEmotion(str, PyEnum):
    """复盘交易情绪"""
    CALM = "calm"
    CONFIDENT = "confident"
    FOMO = "fomo"
    ANXIOUS = "anxious"
    FEARFUL = "fearful"
    GREEDY = "greedy"
    REVENGE = "revenge"


class ReviewPeriodType(str, PyEnum):
    """周期复盘粒度"""
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"


class AccountTradeRecordModel(Base):
    """实盘账户成交轨迹记录表"""
    __tablename__ = "account_trade_records"

    id = Column(String(36), primary_key=True, comment="轨迹记录ID")
    user_id = Column(String(36), nullable=False, index=True, comment="所属用户ID")
    exchange_account_id = Column(String(36), nullable=False, index=True, comment="交易所账户ID")
    exchange = Column(String(20), nullable=False, default="okx", comment="交易所标识")
    external_trade_id = Column(String(100), nullable=False, comment="交易所原始成交ID")
    order_id = Column(String(100), nullable=True, index=True, comment="交易所订单ID")
    inst_type = Column(String(20), nullable=True, comment="产品类型：SPOT/SWAP/FUTURES/MARGIN")
    symbol = Column(String(50), nullable=False, index=True, comment="交易对，如 BTC-USDT-SWAP")
    side = Column(String(10), nullable=False, comment="买卖方向：buy/sell")
    pos_side = Column(String(20), nullable=True, comment="持仓方向：long/short/net")
    action = Column(String(30), nullable=False, comment="标准化交易动作")
    exec_type = Column(String(10), nullable=True, comment="成交类型：T(Taker)/M(Maker)")
    price = Column(DECIMAL(28, 10), nullable=False, default=Decimal("0"), comment="成交价格")
    quantity = Column(DECIMAL(28, 12), nullable=False, default=Decimal("0"), comment="成交数量")
    amount = Column(DECIMAL(28, 10), nullable=False, default=Decimal("0"), comment="成交额")
    fee = Column(DECIMAL(28, 10), nullable=False, default=Decimal("0"), comment="手续费")
    fee_ccy = Column(String(20), nullable=True, comment="手续费币种")
    realized_pnl = Column(DECIMAL(28, 10), nullable=False, default=Decimal("0"), comment="已实现盈亏")
    source = Column(String(20), nullable=False, default=TradeSource.MANUAL.value, comment="交易来源：manual/agent")
    agent_id = Column(String(36), nullable=True, index=True, comment="关联的交易 Agent ID")
    agent_operation_id = Column(String(36), nullable=True, comment="关联的 Agent 操作记录ID")
    decision_id = Column(String(36), nullable=True, index=True, comment="关联的交易员决策ID")
    executed_at = Column(DateTime, nullable=False, index=True, comment="实际成交时间")
    raw_payload = Column(JSON, nullable=True, comment="交易所原始成交快照")
    synced_at = Column(DateTime, nullable=False, default=datetime.now, comment="最近同步时间")
    created_at = Column(DateTime, nullable=False, default=datetime.now, comment="创建时间")
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now, comment="更新时间")

    __table_args__ = (
        UniqueConstraint("exchange_account_id", "external_trade_id", name="uq_account_trade_ext"),
        Index("idx_account_trade_user_time", "user_id", "executed_at"),
        Index("idx_account_trade_acc_time", "exchange_account_id", "executed_at"),
        Index("idx_account_trade_user_symbol", "user_id", "symbol"),
        {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"},
    )

    def __repr__(self) -> str:
        return (
            f"<AccountTradeRecordModel(id={self.id}, account={self.exchange_account_id}, "
            f"symbol={self.symbol}, action={self.action})>"
        )


class TradeReviewModel(Base):
    """实盘交易复盘记录表"""
    __tablename__ = "trade_reviews"

    id = Column(String(36), primary_key=True, comment="复盘记录ID")
    user_id = Column(String(36), nullable=False, index=True, comment="所属用户ID")
    trade_record_id = Column(String(36), nullable=False, unique=True, index=True, comment="关联交易轨迹ID")
    rating = Column(Integer, nullable=True, comment="执行纪律评分（1-5）")
    emotion = Column(String(30), nullable=True, comment="交易情绪状态")
    positive_tags = Column(JSON, nullable=False, default=list, comment="做对的亮点标签")
    negative_tags = Column(JSON, nullable=False, default=list, comment="问题/失误标签")
    entry_reason = Column(Text, nullable=True, comment="入场/操作逻辑")
    content_md = Column(Text, nullable=True, comment="复盘笔记（Markdown）")
    improvement_action = Column(Text, nullable=True, comment="改进动作与后续纪律")
    ai_review_md = Column(Text, nullable=True, comment="AI 复盘诊断（Markdown）")
    ai_model_name = Column(String(100), nullable=True, comment="生成 AI 诊断的模型名称")
    ai_generated_at = Column(DateTime, nullable=True, comment="AI 诊断生成时间")
    reviewed_at = Column(DateTime, nullable=False, default=datetime.now, index=True, comment="复盘时间")
    created_at = Column(DateTime, nullable=False, default=datetime.now, comment="创建时间")
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now, comment="更新时间")

    __table_args__ = (
        Index("idx_trade_review_user_time", "user_id", "reviewed_at"),
        {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"},
    )

    def __repr__(self) -> str:
        return f"<TradeReviewModel(id={self.id}, trade_record_id={self.trade_record_id}, rating={self.rating})>"


class PeriodicReviewModel(Base):
    """实盘周期复盘记录表（日/周/月）"""
    __tablename__ = "periodic_reviews"

    id = Column(String(36), primary_key=True, comment="周期复盘ID")
    user_id = Column(String(36), nullable=False, index=True, comment="所属用户ID")
    account_scope = Column(String(36), nullable=False, default="__all__", comment="账户范围：__all__ 或具体 exchange_account_id")
    period_type = Column(String(20), nullable=False, index=True, comment="周期类型：daily/weekly/monthly")
    period_key = Column(String(20), nullable=False, index=True, comment="周期键：YYYY-MM-DD / YYYY-Www / YYYY-MM")
    period_start = Column(DateTime, nullable=False, comment="周期起始时间")
    period_end = Column(DateTime, nullable=False, comment="周期结束时间")
    title = Column(String(120), nullable=True, comment="周期复盘标题")
    rating = Column(Integer, nullable=True, comment="周期执行评分（1-5）")
    summary_snapshot = Column(JSON, nullable=True, comment="周期交易统计快照")
    highlights = Column(Text, nullable=True, comment="本周期亮点总结")
    mistakes = Column(Text, nullable=True, comment="本周期主要问题")
    content_md = Column(Text, nullable=True, comment="周期复盘笔记（Markdown）")
    next_plan = Column(Text, nullable=True, comment="下周期交易计划与核心纪律")
    ai_summary_md = Column(Text, nullable=True, comment="AI 周期复盘报告（Markdown）")
    ai_model_name = Column(String(100), nullable=True, comment="生成 AI 周期报告的模型名称")
    ai_generated_at = Column(DateTime, nullable=True, comment="AI 周期报告生成时间")
    reviewed_at = Column(DateTime, nullable=False, default=datetime.now, index=True, comment="复盘时间")
    created_at = Column(DateTime, nullable=False, default=datetime.now, comment="创建时间")
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now, comment="更新时间")

    __table_args__ = (
        UniqueConstraint("user_id", "account_scope", "period_type", "period_key", name="uq_periodic_review_key"),
        Index("idx_periodic_review_user_type_time", "user_id", "period_type", "period_start"),
        {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"},
    )

    def __repr__(self) -> str:
        return (
            f"<PeriodicReviewModel(id={self.id}, period_type={self.period_type}, "
            f"period_key={self.period_key}, account_scope={self.account_scope})>"
        )
