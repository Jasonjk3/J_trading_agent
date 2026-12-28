#!/usr/bin/env python
# -*- coding: utf-8 -*-
# @Time : 2026/03/10
# @Author : Jason
# @Email : Jasonforjob@qq.com
"""
自选交易对数据库模型（全局通用自选，含分组与交易计划上下文）
"""
from datetime import datetime
from sqlalchemy import (
    Boolean,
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


class FavoriteSymbolModel(Base):
    """全局自选交易对表模型"""
    __tablename__ = "favorite_symbols"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="自增ID")
    user_id = Column(String(36), nullable=False, index=True, comment="用户ID")
    symbol = Column(String(50), nullable=False, comment="标准交易对（OKX instId，如 BTC-USDT-SWAP / BTC-USDT / AAPL-USDT-SWAP）")
    canonical_symbol = Column(String(50), nullable=True, index=True, comment="规范简称（如 BTCUSDT / AAPLUSDT）")
    name = Column(String(60), nullable=True, comment="显示名称，如 BTC / 苹果")
    asset_class = Column(String(20), nullable=False, default="crypto", comment="资产类别：crypto / us_stock")
    inst_type = Column(String(16), nullable=False, default="SWAP", comment="市场类型：SWAP / SPOT")
    group_name = Column(String(40), nullable=False, default="默认自选", index=True, comment="自选分组")
    pinned = Column(Boolean, nullable=False, default=False, comment="是否置顶")
    sort_order = Column(Integer, default=0, nullable=False, comment="排序顺序")

    # 交易与机会上下文
    source = Column(String(24), nullable=False, default="manual", comment="入池来源：manual / opportunity / deep_research")
    bias = Column(String(16), nullable=False, default="neutral", comment="方向倾向：long / short / neutral")
    added_price = Column(Float, nullable=True, comment="加入自选时的参考价格")
    target_entry_low = Column(Float, nullable=True, comment="计划关注区间下沿")
    target_entry_high = Column(Float, nullable=True, comment="计划关注区间上沿")
    invalidation_price = Column(Float, nullable=True, comment="结构失效/止损参考位")
    target_price = Column(Float, nullable=True, comment="第一目标参考位")
    opportunity_score = Column(Integer, nullable=True, comment="入池时的机会评分（0-100）")
    thesis = Column(Text, nullable=True, comment="入池逻辑/备注")
    tags_json = Column(JSON, nullable=True, comment="机会标签列表")

    created_at = Column(DateTime, default=datetime.now, nullable=False, comment="创建时间")
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, nullable=True, comment="更新时间")

    __table_args__ = (
        Index('ix_favorite_symbols_user_symbol', 'user_id', 'symbol', unique=True),
    )

    def __repr__(self):
        return f"<FavoriteSymbolModel(id={self.id}, user_id={self.user_id}, symbol={self.symbol})>"

    def to_dict(self):
        return {
            "id": self.id,
            "symbol": self.symbol,
            "canonicalSymbol": self.canonical_symbol or self.symbol.replace("-SWAP", "").replace("-", ""),
            "name": self.name or self.symbol.split("-")[0],
            "assetClass": self.asset_class or "crypto",
            "instType": self.inst_type or ("SWAP" if self.symbol.endswith("-SWAP") else "SPOT"),
            "groupName": self.group_name or "默认自选",
            "pinned": bool(self.pinned),
            "sortOrder": self.sort_order,
            "source": self.source or "manual",
            "bias": self.bias or "neutral",
            "addedPrice": self.added_price,
            "targetEntryLow": self.target_entry_low,
            "targetEntryHigh": self.target_entry_high,
            "invalidationPrice": self.invalidation_price,
            "targetPrice": self.target_price,
            "opportunityScore": self.opportunity_score,
            "thesis": self.thesis or "",
            "tags": list(self.tags_json) if isinstance(self.tags_json, list) else [],
            "createdAt": self.created_at.isoformat() if self.created_at else None,
            "updatedAt": self.updated_at.isoformat() if self.updated_at else None,
        }
