#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
消息面采集 CRUD
"""
import uuid
from datetime import datetime
from typing import Optional, List, Tuple

from sqlalchemy import and_, desc, asc, func, or_, delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from models.inner_models.news_intelligence_model import (
    NewsIntelligenceAgentModel,
    NewsIntelligenceItemModel,
    NewsIntelligenceAgentStatus,
)


async def get_agent_by_id(session: AsyncSession, agent_id: str) -> Optional[NewsIntelligenceAgentModel]:
    q = select(NewsIntelligenceAgentModel).where(NewsIntelligenceAgentModel.id == agent_id)
    r = await session.execute(q)
    return r.scalar_one_or_none()


async def get_agent_by_id_and_user(
    session: AsyncSession, agent_id: str, user_id: str
) -> Optional[NewsIntelligenceAgentModel]:
    q = select(NewsIntelligenceAgentModel).where(
        and_(NewsIntelligenceAgentModel.id == agent_id, NewsIntelligenceAgentModel.user_id == user_id)
    )
    r = await session.execute(q)
    return r.scalar_one_or_none()


async def list_running_agents_all_users(session: AsyncSession) -> List[NewsIntelligenceAgentModel]:
    """所有处于运行中的采集任务（后台 Worker 使用）"""
    q = (
        select(NewsIntelligenceAgentModel)
        .where(NewsIntelligenceAgentModel.status == NewsIntelligenceAgentStatus.RUNNING)
        .order_by(NewsIntelligenceAgentModel.updated_at)
    )
    r = await session.execute(q)
    return list(r.scalars().all())


async def list_agents_by_user(
    session: AsyncSession,
    user_id: str,
    status: Optional[NewsIntelligenceAgentStatus] = None,
) -> List[NewsIntelligenceAgentModel]:
    cond = [NewsIntelligenceAgentModel.user_id == user_id]
    if status is not None:
        cond.append(NewsIntelligenceAgentModel.status == status)
    q = select(NewsIntelligenceAgentModel).where(and_(*cond)).order_by(desc(NewsIntelligenceAgentModel.created_at))
    r = await session.execute(q)
    return list(r.scalars().all())


async def count_agents_by_user(
    session: AsyncSession,
    user_id: str,
    status: Optional[NewsIntelligenceAgentStatus] = None,
) -> int:
    cond = [NewsIntelligenceAgentModel.user_id == user_id]
    if status is not None:
        cond.append(NewsIntelligenceAgentModel.status == status)
    q = select(func.count(NewsIntelligenceAgentModel.id)).where(and_(*cond))
    r = await session.execute(q)
    return r.scalar() or 0


async def create_agent(
    session: AsyncSession,
    user_id: str,
    name: str,
    sectors: List[str],
    llm_model_id: Optional[int],
    interval_minutes: int,
    max_items_per_batch: int,
    temperature: float,
    remark: Optional[str] = None,
    custom_keywords: Optional[str] = None,
    symbol_codes: Optional[str] = None,
    collection_mode: str = "api_hybrid",
    initial_status: NewsIntelligenceAgentStatus = NewsIntelligenceAgentStatus.STOPPED,
) -> NewsIntelligenceAgentModel:
    now = datetime.now()
    agent = NewsIntelligenceAgentModel(
        id=str(uuid.uuid4()),
        user_id=user_id,
        name=name,
        remark=remark,
        sectors=sectors,
        custom_keywords=custom_keywords,
        symbol_codes=symbol_codes,
        collection_mode=collection_mode or "api_hybrid",
        llm_model_id=llm_model_id,
        interval_minutes=interval_minutes,
        max_items_per_batch=max_items_per_batch,
        temperature=temperature,
        status=initial_status,
        last_run_at=None,
        created_at=now,
        updated_at=now,
    )
    session.add(agent)
    await session.flush()
    await session.refresh(agent)
    return agent


async def update_agent(
    session: AsyncSession, agent_id: str, data: dict
) -> Optional[NewsIntelligenceAgentModel]:
    agent = await get_agent_by_id(session, agent_id)
    if not agent:
        return None
    for k, v in data.items():
        if v is not None:
            setattr(agent, k, v)
        elif k == "last_run_at":
            setattr(agent, k, None)
    agent.updated_at = datetime.now()
    await session.flush()
    await session.refresh(agent)
    return agent


async def delete_agent(session: AsyncSession, agent_id: str) -> bool:
    agent = await get_agent_by_id(session, agent_id)
    if not agent:
        return False
    await session.delete(agent)
    return True


async def delete_items_by_agent(session: AsyncSession, agent_id: str) -> None:
    await session.execute(
        delete(NewsIntelligenceItemModel).where(NewsIntelligenceItemModel.agent_id == agent_id)
    )


async def delete_item_by_id(
    session: AsyncSession, agent_id: str, item_id: str
) -> bool:
    result = await session.execute(
        delete(NewsIntelligenceItemModel).where(
            and_(
                NewsIntelligenceItemModel.agent_id == agent_id,
                NewsIntelligenceItemModel.id == item_id,
            )
        )
    )
    return (result.rowcount or 0) > 0


async def delete_items_by_ids(
    session: AsyncSession, agent_id: str, item_ids: List[str]
) -> int:
    clean_ids = [str(x).strip() for x in item_ids if str(x).strip()]
    if not clean_ids:
        return 0
    result = await session.execute(
        delete(NewsIntelligenceItemModel).where(
            and_(
                NewsIntelligenceItemModel.agent_id == agent_id,
                NewsIntelligenceItemModel.id.in_(clean_ids),
            )
        )
    )
    return int(result.rowcount or 0)


async def list_items(
    session: AsyncSession,
    agent_id: str,
    order: str = "desc",
    page: int = 1,
    page_size: int = 20,
    keyword: Optional[str] = None,
    time_from: Optional[datetime] = None,
    time_to: Optional[datetime] = None,
    sentiment: Optional[str] = None,
    min_importance: Optional[int] = None,
    event_type: Optional[str] = None,
) -> Tuple[List[NewsIntelligenceItemModel], int]:
    cond = [NewsIntelligenceItemModel.agent_id == agent_id]
    if time_from is not None:
        cond.append(NewsIntelligenceItemModel.sort_time >= time_from)
    if time_to is not None:
        cond.append(NewsIntelligenceItemModel.sort_time <= time_to)
    if sentiment and sentiment.strip().lower() in ("bullish", "bearish", "neutral"):
        cond.append(NewsIntelligenceItemModel.sentiment == sentiment.strip().lower())
    if min_importance is not None and int(min_importance) >= 1:
        cond.append(NewsIntelligenceItemModel.importance >= int(min_importance))
    if event_type and event_type.strip().lower() in ("news", "macro_calendar"):
        cond.append(NewsIntelligenceItemModel.event_type == event_type.strip().lower())
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        cond.append(
            or_(
                NewsIntelligenceItemModel.title.like(kw),
                NewsIntelligenceItemModel.summary.like(kw),
            )
        )

    count_q = select(func.count(NewsIntelligenceItemModel.id)).where(and_(*cond))
    total_r = await session.execute(count_q)
    total = total_r.scalar() or 0

    q = select(NewsIntelligenceItemModel).where(and_(*cond))
    if order == "asc":
        q = q.order_by(asc(NewsIntelligenceItemModel.sort_time))
    else:
        q = q.order_by(desc(NewsIntelligenceItemModel.sort_time))

    skip = max(0, (page - 1) * page_size)
    q = q.offset(skip).limit(page_size)
    r = await session.execute(q)
    return list(r.scalars().all()), total


async def list_recent_items_for_user(
    session: AsyncSession,
    user_id: str,
    *,
    agent_id: Optional[str] = None,
    since: Optional[datetime] = None,
    event_types: Optional[List[str]] = None,
    limit: int = 80,
) -> Tuple[List[NewsIntelligenceItemModel], List[str]]:
    """供交易 Agent 异步消费「消息面分析」已落库资讯：
    - 若指定 agent_id，仅查询该用户的指定采集任务；
    - 否则自动汇总该用户下所有消息面采集任务（优先运行中任务）的近期资讯。
    返回 (items, agent_ids)。
    """
    target_agent_ids: List[str] = []
    if agent_id and str(agent_id).strip():
        bound = await get_agent_by_id_and_user(session, str(agent_id).strip(), user_id)
        if not bound:
            return [], []
        target_agent_ids = [bound.id]
    else:
        user_agents = await list_agents_by_user(session, user_id)
        if not user_agents:
            return [], []
        running_ids = [a.id for a in user_agents if a.status == NewsIntelligenceAgentStatus.RUNNING]
        target_agent_ids = running_ids or [a.id for a in user_agents]

    cond = [NewsIntelligenceItemModel.agent_id.in_(target_agent_ids)]
    if since is not None:
        since_naive = since.astimezone().replace(tzinfo=None) if since.tzinfo is not None else since
        cond.append(
            or_(
                NewsIntelligenceItemModel.sort_time >= since_naive,
                NewsIntelligenceItemModel.ingested_at >= since_naive,
            )
        )
    if event_types:
        clean_types = [str(t).strip().lower() for t in event_types if str(t).strip()]
        if clean_types:
            cond.append(NewsIntelligenceItemModel.event_type.in_(clean_types))

    q = (
        select(NewsIntelligenceItemModel)
        .where(and_(*cond))
        .order_by(desc(NewsIntelligenceItemModel.sort_time), desc(NewsIntelligenceItemModel.ingested_at))
        .limit(max(1, min(200, int(limit or 80))))
    )
    r = await session.execute(q)
    return list(r.scalars().all()), target_agent_ids


async def item_dedup_exists(
    session: AsyncSession,
    agent_id: str,
    dedup_hash: str,
) -> bool:
    if not dedup_hash:
        return False
    q = select(func.count(NewsIntelligenceItemModel.id)).where(
        and_(
            NewsIntelligenceItemModel.agent_id == agent_id,
            NewsIntelligenceItemModel.dedup_hash == dedup_hash,
        )
    )
    r = await session.execute(q)
    return (r.scalar() or 0) > 0


async def create_item(
    session: AsyncSession,
    agent_id: str,
    title: str,
    summary: Optional[str],
    source_url: Optional[str],
    source_name: Optional[str],
    event_time: Optional[datetime],
    ingested_at: datetime,
    sort_time: datetime,
    dedup_hash: Optional[str] = None,
    sentiment: Optional[str] = None,
    importance: int = 1,
    event_type: str = "news",
    related_symbols: Optional[List[str]] = None,
) -> NewsIntelligenceItemModel:
    """单条写入资讯（支持免 Key 多源 API 与 AI 情绪/星级结构化字段）"""
    row = NewsIntelligenceItemModel(
        id=str(uuid.uuid4()),
        agent_id=agent_id,
        title=title[:500],
        summary=summary,
        source_url=source_url[:2000] if source_url else None,
        source_name=source_name[:200] if source_name else None,
        event_time=event_time,
        ingested_at=ingested_at,
        sort_time=sort_time,
        sentiment=(sentiment or "neutral")[:16],
        importance=max(1, min(3, int(importance or 1))),
        event_type=(event_type or "news")[:32],
        related_symbols=list(related_symbols) if related_symbols else [],
        dedup_hash=dedup_hash,
    )
    session.add(row)
    await session.flush()
    await session.refresh(row)
    return row
