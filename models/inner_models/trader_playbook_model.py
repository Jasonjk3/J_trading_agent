"""计划驱动 CIO 交易 Agent 持久化数据模型（作战计划表 / 交易复盘 / 经验库 / 投委会指令）。"""
from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, Float, Index, Integer, JSON, String, Text

from models.inner_models.base import Base


class TraderPlaybookModel(Base):
    __tablename__ = "trader_playbooks"

    playbook_id = Column(String(36), primary_key=True, comment="作战计划表唯一 ID")
    agent_id = Column(String(100), nullable=False, index=True, comment="交易 Agent ID")
    session_id = Column(String(100), nullable=False, index=True, comment="会话 ID")
    version = Column(Integer, nullable=False, default=1, comment="计划版本号 v1/v2/...")
    trigger_reason = Column(String(120), nullable=False, default="initial_plan", comment="触发制定/修订原因")
    revision_summary = Column(Text, nullable=False, default="", comment="本版变化摘要")
    capital_posture = Column(String(32), nullable=False, default="normal_accumulation", comment="资金姿态阶段")
    playbook_json = Column(JSON, nullable=False, comment="完整 TradingPlaybook JSON")
    as_of = Column(DateTime, nullable=False, index=True, comment="计划生效基准时间")
    next_tactical_review_at = Column(DateTime, nullable=True, index=True, comment="下次战术复核时间")
    next_strategic_review_at = Column(DateTime, nullable=True, index=True, comment="下次战略复核时间")
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        Index("idx_trader_playbook_session_ver", "session_id", "version"),
        Index("idx_trader_playbook_agent_created", "agent_id", "created_at"),
    )


class TraderPostMortemModel(Base):
    __tablename__ = "trader_post_mortems"

    review_id = Column(String(36), primary_key=True, comment="复盘报告唯一 ID")
    agent_id = Column(String(100), nullable=False, index=True, comment="交易 Agent ID")
    session_id = Column(String(100), nullable=False, index=True, comment="会话 ID")
    playbook_id = Column(String(36), nullable=True, index=True, comment="关联作战计划表 ID")
    action_plan_id = Column(String(64), nullable=True, index=True, comment="关联行动计划 ID")
    symbol = Column(String(32), nullable=False, index=True, comment="交易对")
    side = Column(String(16), nullable=False, comment="方向 long/short")
    realized_pnl = Column(Float, nullable=False, default=0.0, comment="已实现盈亏(USDT)")
    discipline_score = Column(Integer, nullable=False, default=3, comment="纪律分 1-5")
    outcome = Column(String(16), nullable=False, default="breakeven", comment="win/loss/breakeven")
    review_json = Column(JSON, nullable=False, comment="完整 TradePostMortem JSON")
    created_at = Column(DateTime, nullable=False, default=datetime.now, index=True)

    __table_args__ = (
        Index("idx_trader_post_mortem_agent_time", "agent_id", "created_at"),
    )


class TraderLessonModel(Base):
    __tablename__ = "trader_lessons"

    lesson_id = Column(String(64), primary_key=True, comment="经验规则 ID")
    agent_id = Column(String(100), nullable=False, index=True, comment="交易 Agent ID")
    title = Column(String(200), nullable=False, comment="规则标题")
    rule_text = Column(Text, nullable=False, comment="具体纪律内容")
    category = Column(String(32), nullable=False, default="risk", comment="分类 entry/exit/risk/regime/sizing/psychology/capital")
    confidence = Column(Float, nullable=False, default=0.7, comment="置信度 0-1")
    evidence_count = Column(Integer, nullable=False, default=1, comment="印证次数")
    pinned = Column(Boolean, nullable=False, default=False, comment="人工置顶（AI 不得覆盖或删除）")
    enabled = Column(Boolean, nullable=False, default=True, comment="是否启用注入")
    source = Column(String(16), nullable=False, default="ai", comment="来源 ai/human")
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        Index("idx_trader_lesson_agent_enabled", "agent_id", "enabled"),
    )


class TraderDirectiveModel(Base):
    __tablename__ = "trader_directives"

    directive_id = Column(String(64), primary_key=True, comment="投委会指令 ID")
    agent_id = Column(String(100), nullable=False, index=True, comment="交易 Agent ID")
    content = Column(Text, nullable=False, comment="投委会指令正文")
    scope = Column(String(16), nullable=False, default="global", comment="global/symbol")
    symbol = Column(String(32), nullable=True, comment="限定标的（scope=symbol 时）")
    active = Column(Boolean, nullable=False, default=True, comment="是否生效")
    expires_at = Column(DateTime, nullable=True, index=True, comment="过期时间")
    created_at = Column(DateTime, nullable=False, default=datetime.now, index=True)

    __table_args__ = (
        Index("idx_trader_directive_agent_active", "agent_id", "active"),
    )
