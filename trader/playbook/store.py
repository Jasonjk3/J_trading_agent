"""Playbook、复盘、经验库与投委会指令存储抽象（回测内存 / 实盘 MySQL）。"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Dict, List, Optional, Protocol

from sqlalchemy import desc, select

from trader.playbook.schemas import (
    CommitteeDirective,
    TradePostMortem,
    TraderLesson,
    TradingPlaybook,
)


def _naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


class PlaybookStore(Protocol):
    async def get_latest_playbook(self, session_id: str) -> Optional[TradingPlaybook]: ...
    async def save_playbook(self, playbook: TradingPlaybook) -> None: ...
    async def list_playbooks(self, session_id: str, limit: int = 20) -> List[TradingPlaybook]: ...

    async def save_post_mortem(self, review: TradePostMortem) -> None: ...
    async def list_post_mortems(self, agent_id: str, limit: int = 30) -> List[TradePostMortem]: ...

    async def list_lessons(self, agent_id: str, *, only_enabled: bool = False) -> List[TraderLesson]: ...
    async def upsert_lesson(self, lesson: TraderLesson) -> None: ...
    async def delete_lesson(self, agent_id: str, lesson_id: str) -> bool: ...

    async def list_directives(self, agent_id: str, *, only_active: bool = True) -> List[CommitteeDirective]: ...
    async def save_directive(self, directive: CommitteeDirective) -> None: ...
    async def delete_directive(self, agent_id: str, directive_id: str) -> bool: ...


class InMemoryPlaybookStore:
    """回测与单测使用的完全隔离内存存储。"""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._playbooks: Dict[str, List[TradingPlaybook]] = {}
        self._post_mortems: Dict[str, List[TradePostMortem]] = {}
        self._lessons: Dict[str, Dict[str, TraderLesson]] = {}
        self._directives: Dict[str, Dict[str, CommitteeDirective]] = {}

    async def get_latest_playbook(self, session_id: str) -> Optional[TradingPlaybook]:
        async with self._lock:
            items = self._playbooks.get(session_id) or []
            return items[-1].model_copy(deep=True) if items else None

    async def save_playbook(self, playbook: TradingPlaybook) -> None:
        async with self._lock:
            items = self._playbooks.setdefault(playbook.session_id, [])
            for idx, existing in enumerate(items):
                if existing.playbook_id == playbook.playbook_id:
                    items[idx] = playbook.model_copy(deep=True)
                    return
            items.append(playbook.model_copy(deep=True))

    async def list_playbooks(self, session_id: str, limit: int = 20) -> List[TradingPlaybook]:
        async with self._lock:
            items = list(self._playbooks.get(session_id) or [])
            items.reverse()
            return [item.model_copy(deep=True) for item in items[:limit]]

    async def save_post_mortem(self, review: TradePostMortem) -> None:
        async with self._lock:
            items = self._post_mortems.setdefault(review.agent_id, [])
            items.append(review.model_copy(deep=True))

    async def list_post_mortems(self, agent_id: str, limit: int = 30) -> List[TradePostMortem]:
        async with self._lock:
            items = list(self._post_mortems.get(agent_id) or [])
            items.reverse()
            return [item.model_copy(deep=True) for item in items[:limit]]

    async def list_lessons(self, agent_id: str, *, only_enabled: bool = False) -> List[TraderLesson]:
        async with self._lock:
            items = list((self._lessons.get(agent_id) or {}).values())
            if only_enabled:
                items = [item for item in items if item.enabled]
            items.sort(key=lambda x: (not x.pinned, -x.confidence, -x.evidence_count))
            return [item.model_copy(deep=True) for item in items]

    async def upsert_lesson(self, lesson: TraderLesson) -> None:
        async with self._lock:
            bucket = self._lessons.setdefault(lesson.agent_id, {})
            bucket[lesson.lesson_id] = lesson.model_copy(deep=True)

    async def delete_lesson(self, agent_id: str, lesson_id: str) -> bool:
        async with self._lock:
            bucket = self._lessons.get(agent_id) or {}
            return bucket.pop(lesson_id, None) is not None

    async def list_directives(self, agent_id: str, *, only_active: bool = True) -> List[CommitteeDirective]:
        async with self._lock:
            items = list((self._directives.get(agent_id) or {}).values())
            if only_active:
                now = datetime.now(timezone.utc)
                items = [
                    d for d in items
                    if d.active and (d.expires_at is None or (d.expires_at.replace(tzinfo=timezone.utc) if d.expires_at.tzinfo is None else d.expires_at) > now)
                ]
            items.sort(key=lambda x: x.created_at, reverse=True)
            return [item.model_copy(deep=True) for item in items]

    async def save_directive(self, directive: CommitteeDirective) -> None:
        async with self._lock:
            bucket = self._directives.setdefault(directive.agent_id, {})
            bucket[directive.directive_id] = directive.model_copy(deep=True)

    async def delete_directive(self, agent_id: str, directive_id: str) -> bool:
        async with self._lock:
            bucket = self._directives.get(agent_id) or {}
            return bucket.pop(directive_id, None) is not None


class SqlPlaybookStore:
    """实盘 MySQL/SQLite 持久化存储（独立短会话，重启后无缝恢复）。"""

    def __init__(self, session_factory) -> None:
        self._session_factory = session_factory

    async def get_latest_playbook(self, session_id: str) -> Optional[TradingPlaybook]:
        from models.inner_models.trader_playbook_model import TraderPlaybookModel

        async with self._session_factory() as db:
            result = await db.execute(
                select(TraderPlaybookModel)
                .where(TraderPlaybookModel.session_id == session_id)
                .order_by(desc(TraderPlaybookModel.version), desc(TraderPlaybookModel.created_at))
                .limit(1)
            )
            row = result.scalar_one_or_none()
            if row is None:
                return None
            return TradingPlaybook.model_validate(row.playbook_json)

    async def save_playbook(self, playbook: TradingPlaybook) -> None:
        from models.inner_models.trader_playbook_model import TraderPlaybookModel

        payload = playbook.model_dump(mode="json")
        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        async with self._session_factory() as db:
            result = await db.execute(
                select(TraderPlaybookModel).where(
                    TraderPlaybookModel.playbook_id == playbook.playbook_id
                )
            )
            row = result.scalar_one_or_none()
            if row is None:
                row = TraderPlaybookModel(
                    playbook_id=playbook.playbook_id,
                    agent_id=playbook.agent_id,
                    session_id=playbook.session_id,
                    version=playbook.version,
                    trigger_reason=playbook.trigger_reason[:120],
                    revision_summary=playbook.revision_summary[:2000],
                    capital_posture=playbook.capital_plan.capital_posture,
                    playbook_json=payload,
                    as_of=_naive_utc(playbook.as_of) or now_naive,
                    next_tactical_review_at=_naive_utc(playbook.next_tactical_review_at),
                    next_strategic_review_at=_naive_utc(playbook.next_strategic_review_at),
                    created_at=now_naive,
                    updated_at=now_naive,
                )
                db.add(row)
            else:
                row.version = playbook.version
                row.trigger_reason = playbook.trigger_reason[:120]
                row.revision_summary = playbook.revision_summary[:2000]
                row.capital_posture = playbook.capital_plan.capital_posture
                row.playbook_json = payload
                row.next_tactical_review_at = _naive_utc(playbook.next_tactical_review_at)
                row.next_strategic_review_at = _naive_utc(playbook.next_strategic_review_at)
                row.updated_at = now_naive
            await db.commit()

    async def list_playbooks(self, session_id: str, limit: int = 20) -> List[TradingPlaybook]:
        from models.inner_models.trader_playbook_model import TraderPlaybookModel

        async with self._session_factory() as db:
            result = await db.execute(
                select(TraderPlaybookModel)
                .where(TraderPlaybookModel.session_id == session_id)
                .order_by(desc(TraderPlaybookModel.version), desc(TraderPlaybookModel.created_at))
                .limit(max(1, min(100, int(limit))))
            )
            return [TradingPlaybook.model_validate(row.playbook_json) for row in result.scalars().all()]

    async def save_post_mortem(self, review: TradePostMortem) -> None:
        from models.inner_models.trader_playbook_model import TraderPostMortemModel

        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        async with self._session_factory() as db:
            row = TraderPostMortemModel(
                review_id=review.review_id,
                agent_id=review.agent_id,
                session_id=review.session_id,
                playbook_id=review.playbook_id,
                action_plan_id=review.action_plan_id,
                symbol=review.symbol,
                side=review.side,
                realized_pnl=review.realized_pnl,
                discipline_score=review.discipline_score,
                outcome=review.outcome,
                review_json=review.model_dump(mode="json"),
                created_at=_naive_utc(review.created_at) or now_naive,
            )
            db.add(row)
            await db.commit()

    async def list_post_mortems(self, agent_id: str, limit: int = 30) -> List[TradePostMortem]:
        from models.inner_models.trader_playbook_model import TraderPostMortemModel

        async with self._session_factory() as db:
            result = await db.execute(
                select(TraderPostMortemModel)
                .where(TraderPostMortemModel.agent_id == agent_id)
                .order_by(desc(TraderPostMortemModel.created_at))
                .limit(max(1, min(100, int(limit))))
            )
            return [TradePostMortem.model_validate(row.review_json) for row in result.scalars().all()]

    async def list_lessons(self, agent_id: str, *, only_enabled: bool = False) -> List[TraderLesson]:
        from models.inner_models.trader_playbook_model import TraderLessonModel

        async with self._session_factory() as db:
            stmt = select(TraderLessonModel).where(TraderLessonModel.agent_id == agent_id)
            if only_enabled:
                stmt = stmt.where(TraderLessonModel.enabled.is_(True))
            stmt = stmt.order_by(
                desc(TraderLessonModel.pinned),
                desc(TraderLessonModel.confidence),
                desc(TraderLessonModel.evidence_count),
            )
            result = await db.execute(stmt)
            rows = result.scalars().all()
            return [
                TraderLesson(
                    lesson_id=r.lesson_id,
                    agent_id=r.agent_id,
                    title=r.title,
                    rule_text=r.rule_text,
                    category=r.category,
                    confidence=float(r.confidence),
                    evidence_count=int(r.evidence_count),
                    pinned=bool(r.pinned),
                    enabled=bool(r.enabled),
                    source=r.source,
                    created_at=r.created_at.replace(tzinfo=timezone.utc) if r.created_at.tzinfo is None else r.created_at,
                    updated_at=r.updated_at.replace(tzinfo=timezone.utc) if r.updated_at.tzinfo is None else r.updated_at,
                )
                for r in rows
            ]

    async def upsert_lesson(self, lesson: TraderLesson) -> None:
        from models.inner_models.trader_playbook_model import TraderLessonModel

        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        async with self._session_factory() as db:
            result = await db.execute(
                select(TraderLessonModel).where(TraderLessonModel.lesson_id == lesson.lesson_id)
            )
            row = result.scalar_one_or_none()
            if row is None:
                row = TraderLessonModel(
                    lesson_id=lesson.lesson_id,
                    agent_id=lesson.agent_id,
                    title=lesson.title[:200],
                    rule_text=lesson.rule_text,
                    category=lesson.category,
                    confidence=lesson.confidence,
                    evidence_count=lesson.evidence_count,
                    pinned=lesson.pinned,
                    enabled=lesson.enabled,
                    source=lesson.source,
                    created_at=_naive_utc(lesson.created_at) or now_naive,
                    updated_at=now_naive,
                )
                db.add(row)
            else:
                row.title = lesson.title[:200]
                row.rule_text = lesson.rule_text
                row.category = lesson.category
                row.confidence = lesson.confidence
                row.evidence_count = lesson.evidence_count
                row.pinned = lesson.pinned
                row.enabled = lesson.enabled
                row.source = lesson.source
                row.updated_at = now_naive
            await db.commit()

    async def delete_lesson(self, agent_id: str, lesson_id: str) -> bool:
        from models.inner_models.trader_playbook_model import TraderLessonModel

        async with self._session_factory() as db:
            result = await db.execute(
                select(TraderLessonModel).where(
                    TraderLessonModel.agent_id == agent_id,
                    TraderLessonModel.lesson_id == lesson_id,
                )
            )
            row = result.scalar_one_or_none()
            if row is None:
                return False
            await db.delete(row)
            await db.commit()
            return True

    async def list_directives(self, agent_id: str, *, only_active: bool = True) -> List[CommitteeDirective]:
        from models.inner_models.trader_playbook_model import TraderDirectiveModel

        async with self._session_factory() as db:
            stmt = select(TraderDirectiveModel).where(TraderDirectiveModel.agent_id == agent_id)
            if only_active:
                stmt = stmt.where(TraderDirectiveModel.active.is_(True))
            stmt = stmt.order_by(desc(TraderDirectiveModel.created_at))
            result = await db.execute(stmt)
            now = datetime.now(timezone.utc)
            items: List[CommitteeDirective] = []
            for r in result.scalars().all():
                exp = r.expires_at.replace(tzinfo=timezone.utc) if r.expires_at and r.expires_at.tzinfo is None else r.expires_at
                if only_active and exp is not None and exp <= now:
                    continue
                items.append(
                    CommitteeDirective(
                        directive_id=r.directive_id,
                        agent_id=r.agent_id,
                        content=r.content,
                        scope=r.scope,
                        symbol=r.symbol,
                        active=bool(r.active),
                        expires_at=exp,
                        created_at=r.created_at.replace(tzinfo=timezone.utc) if r.created_at.tzinfo is None else r.created_at,
                    )
                )
            return items

    async def save_directive(self, directive: CommitteeDirective) -> None:
        from models.inner_models.trader_playbook_model import TraderDirectiveModel

        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        async with self._session_factory() as db:
            result = await db.execute(
                select(TraderDirectiveModel).where(
                    TraderDirectiveModel.directive_id == directive.directive_id
                )
            )
            row = result.scalar_one_or_none()
            if row is None:
                row = TraderDirectiveModel(
                    directive_id=directive.directive_id,
                    agent_id=directive.agent_id,
                    content=directive.content,
                    scope=directive.scope,
                    symbol=directive.symbol,
                    active=directive.active,
                    expires_at=_naive_utc(directive.expires_at),
                    created_at=_naive_utc(directive.created_at) or now_naive,
                )
                db.add(row)
            else:
                row.content = directive.content
                row.scope = directive.scope
                row.symbol = directive.symbol
                row.active = directive.active
                row.expires_at = _naive_utc(directive.expires_at)
            await db.commit()

    async def delete_directive(self, agent_id: str, directive_id: str) -> bool:
        from models.inner_models.trader_playbook_model import TraderDirectiveModel

        async with self._session_factory() as db:
            result = await db.execute(
                select(TraderDirectiveModel).where(
                    TraderDirectiveModel.agent_id == agent_id,
                    TraderDirectiveModel.directive_id == directive_id,
                )
            )
            row = result.scalar_one_or_none()
            if row is None:
                return False
            await db.delete(row)
            await db.commit()
            return True
