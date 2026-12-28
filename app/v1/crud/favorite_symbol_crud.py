#!/usr/bin/env python
# -*- coding: utf-8 -*-
# @Time : 2026/03/10
# @Author : Jason
# @Email : Jasonforjob@qq.com
"""
全局自选交易对 CRUD 操作
"""
from datetime import datetime
from typing import List, Optional, Sequence
from sqlalchemy import and_, desc, func, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from models.inner_models.favorite_symbol_model import FavoriteSymbolModel


async def get_user_favorites(
    session: AsyncSession,
    user_id: str,
    group_name: Optional[str] = None,
    asset_class: Optional[str] = None,
    inst_type: Optional[str] = None,
) -> List[FavoriteSymbolModel]:
    """获取用户的全局自选交易对列表（置顶优先，按排序顺序返回）"""
    conditions = [FavoriteSymbolModel.user_id == user_id]
    if group_name and group_name != "all":
        conditions.append(FavoriteSymbolModel.group_name == group_name)
    if asset_class and asset_class != "all":
        conditions.append(FavoriteSymbolModel.asset_class == asset_class)
    if inst_type and inst_type != "all":
        conditions.append(FavoriteSymbolModel.inst_type == inst_type)

    query = (
        select(FavoriteSymbolModel)
        .where(and_(*conditions))
        .order_by(
            desc(FavoriteSymbolModel.pinned),
            FavoriteSymbolModel.sort_order,
            FavoriteSymbolModel.id,
        )
    )
    result = await session.execute(query)
    return list(result.scalars().all())


async def get_favorite_by_symbol(
    session: AsyncSession,
    user_id: str,
    symbol: str,
    alt_symbols: Optional[Sequence[str]] = None,
) -> Optional[FavoriteSymbolModel]:
    """根据交易对获取自选记录（支持精确与兼容别名匹配）"""
    candidates = [s for s in [symbol, *(alt_symbols or [])] if s]
    if not candidates:
        return None
    query = select(FavoriteSymbolModel).where(
        and_(
            FavoriteSymbolModel.user_id == user_id,
            FavoriteSymbolModel.symbol.in_(candidates),
        )
    )
    result = await session.execute(query)
    return result.scalars().first()


async def get_favorite_by_id(
    session: AsyncSession,
    favorite_id: int,
    user_id: str,
) -> Optional[FavoriteSymbolModel]:
    """根据ID获取自选记录"""
    query = select(FavoriteSymbolModel).where(
        and_(
            FavoriteSymbolModel.id == favorite_id,
            FavoriteSymbolModel.user_id == user_id,
        )
    )
    result = await session.execute(query)
    return result.scalar_one_or_none()


async def add_favorite(
    session: AsyncSession,
    user_id: str,
    symbol: str,
    *,
    canonical_symbol: Optional[str] = None,
    name: Optional[str] = None,
    asset_class: str = "crypto",
    inst_type: str = "SPOT",
    group_name: str = "默认自选",
    pinned: bool = False,
    source: str = "manual",
    bias: str = "neutral",
    added_price: Optional[float] = None,
    target_entry_low: Optional[float] = None,
    target_entry_high: Optional[float] = None,
    invalidation_price: Optional[float] = None,
    target_price: Optional[float] = None,
    opportunity_score: Optional[int] = None,
    thesis: Optional[str] = None,
    tags: Optional[List[str]] = None,
) -> FavoriteSymbolModel:
    """添加全局自选交易对"""
    max_order_query = select(func.max(FavoriteSymbolModel.sort_order)).where(
        FavoriteSymbolModel.user_id == user_id
    )
    result = await session.execute(max_order_query)
    max_order = result.scalar() or 0

    if not name:
        name = symbol.split("-")[0] if "-" in symbol else symbol.replace("USDT", "")

    now = datetime.now()
    favorite = FavoriteSymbolModel(
        user_id=user_id,
        symbol=symbol,
        canonical_symbol=canonical_symbol or symbol.replace("-SWAP", "").replace("-", ""),
        name=name,
        asset_class=asset_class,
        inst_type=inst_type,
        group_name=(group_name or "默认自选").strip() or "默认自选",
        pinned=bool(pinned),
        sort_order=max_order + 1,
        source=source or "manual",
        bias=bias or "neutral",
        added_price=added_price,
        target_entry_low=target_entry_low,
        target_entry_high=target_entry_high,
        invalidation_price=invalidation_price,
        target_price=target_price,
        opportunity_score=opportunity_score,
        thesis=(thesis or "").strip() or None,
        tags_json=list(tags) if tags else [],
        created_at=now,
        updated_at=now,
    )
    session.add(favorite)
    await session.flush()
    await session.refresh(favorite)
    return favorite


async def update_favorite(
    session: AsyncSession,
    favorite: FavoriteSymbolModel,
    updates: dict,
) -> FavoriteSymbolModel:
    """更新自选字段"""
    field_map = {
        "name": "name",
        "groupName": "group_name",
        "pinned": "pinned",
        "bias": "bias",
        "addedPrice": "added_price",
        "targetEntryLow": "target_entry_low",
        "targetEntryHigh": "target_entry_high",
        "invalidationPrice": "invalidation_price",
        "targetPrice": "target_price",
        "opportunityScore": "opportunity_score",
        "thesis": "thesis",
        "tags": "tags_json",
        "source": "source",
    }
    for api_key, attr in field_map.items():
        if api_key in updates:
            val = updates[api_key]
            if api_key == "groupName":
                val = (val or "默认自选").strip() or "默认自选"
            elif api_key == "thesis":
                val = (val or "").strip() or None
            setattr(favorite, attr, val)
    favorite.updated_at = datetime.now()
    await session.flush()
    await session.refresh(favorite)
    return favorite


async def remove_favorite(
    session: AsyncSession,
    user_id: str,
    symbol: str,
    alt_symbols: Optional[Sequence[str]] = None,
) -> bool:
    """移除自选交易对"""
    favorite = await get_favorite_by_symbol(session, user_id, symbol, alt_symbols=alt_symbols)
    if favorite:
        await session.delete(favorite)
        await session.flush()
        return True
    return False


async def remove_favorite_by_id(
    session: AsyncSession,
    favorite_id: int,
    user_id: str,
) -> bool:
    """根据ID移除自选交易对"""
    favorite = await get_favorite_by_id(session, favorite_id, user_id)
    if favorite:
        await session.delete(favorite)
        await session.flush()
        return True
    return False


async def batch_update_favorites(
    session: AsyncSession,
    user_id: str,
    favorite_ids: List[int],
    action: str,
    group_name: Optional[str] = None,
) -> int:
    """批量操作自选（delete / move_group / pin / unpin）"""
    if not favorite_ids:
        return 0
    rows = list(
        (
            await session.execute(
                select(FavoriteSymbolModel).where(
                    and_(
                        FavoriteSymbolModel.user_id == user_id,
                        FavoriteSymbolModel.id.in_(favorite_ids),
                    )
                )
            )
        ).scalars().all()
    )
    now = datetime.now()
    for row in rows:
        if action == "delete":
            await session.delete(row)
        elif action == "move_group":
            row.group_name = (group_name or "默认自选").strip() or "默认自选"
            row.updated_at = now
        elif action == "pin":
            row.pinned = True
            row.updated_at = now
        elif action == "unpin":
            row.pinned = False
            row.updated_at = now
    await session.flush()
    return len(rows)


async def update_sort_order(
    session: AsyncSession,
    user_id: str,
    symbol_orders: List[dict],
) -> bool:
    """批量更新排序顺序"""
    for item in symbol_orders:
        sym = item.get("symbol")
        if not sym:
            continue
        favorite = await get_favorite_by_symbol(session, user_id, sym)
        if favorite:
            favorite.sort_order = int(item.get("sortOrder", 0))
            favorite.updated_at = datetime.now()
    await session.flush()
    return True


async def is_favorite(
    session: AsyncSession,
    user_id: str,
    symbol: str,
    alt_symbols: Optional[Sequence[str]] = None,
) -> bool:
    """判断是否已自选"""
    favorite = await get_favorite_by_symbol(session, user_id, symbol, alt_symbols=alt_symbols)
    return favorite is not None


async def get_favorites_count(
    session: AsyncSession,
    user_id: str,
) -> int:
    """获取用户自选数量"""
    query = select(func.count(FavoriteSymbolModel.id)).where(
        FavoriteSymbolModel.user_id == user_id
    )
    result = await session.execute(query)
    return result.scalar() or 0
