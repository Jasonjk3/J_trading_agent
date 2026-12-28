"""交易员工作记忆存储。实盘使用数据库，回测默认使用隔离的内存存储。"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Dict, Optional, Protocol

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from models.inner_models.trader_state_model import TraderStateModel
from trader.schemas import TraderState


class TraderStateConflictError(RuntimeError):
    """乐观锁版本冲突：状态在当前回合保存前已被并发更新。"""


def _db_datetime(value: Optional[datetime]) -> Optional[datetime]:
    """MySQL DATETIME 不保存时区；统一以无时区 UTC 写入。"""
    if value is None or value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


class TraderStateStore(Protocol):
    async def load(self, session_id: str) -> Optional[TraderState]: ...

    async def save(self, state: TraderState, expected_revision: Optional[int] = None) -> None: ...


class InMemoryTraderStateStore:
    def __init__(self) -> None:
        self._states: Dict[str, TraderState] = {}
        self._lock = asyncio.Lock()

    async def load(self, session_id: str) -> Optional[TraderState]:
        async with self._lock:
            state = self._states.get(session_id)
            return state.model_copy(deep=True) if state else None

    async def save(
        self,
        state: TraderState,
        expected_revision: Optional[int] = None,
    ) -> None:
        async with self._lock:
            existing = self._states.get(state.session_id)
            if existing is not None and expected_revision is not None:
                if existing.revision != expected_revision:
                    raise TraderStateConflictError(
                        f"TraderState 乐观锁冲突(session={state.session_id}): "
                        f"expected={expected_revision}, actual={existing.revision}"
                    )
            self._states[state.session_id] = state.model_copy(deep=True)


class SqlTraderStateStore:
    """使用独立短会话保存状态，支持基于 revision 的乐观锁，允许 Agent 重启后安全恢复。"""

    def __init__(self, session_factory, agent_id: str) -> None:
        self._session_factory = session_factory
        self._agent_id = agent_id

    async def load(self, session_id: str) -> Optional[TraderState]:
        async with self._session_factory() as db:
            result = await db.execute(
                select(TraderStateModel).where(TraderStateModel.session_id == session_id)
            )
            row = result.scalar_one_or_none()
            if row is None:
                return None
            return TraderState.model_validate(row.state_json)

    async def save(
        self,
        state: TraderState,
        expected_revision: Optional[int] = None,
    ) -> None:
        payload = state.model_dump(mode="json")
        now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
        next_review_dt = _db_datetime(state.next_review.at)

        async with self._session_factory() as db:
            result = await db.execute(
                select(TraderStateModel.revision).where(
                    TraderStateModel.session_id == state.session_id
                )
            )
            existing_rev = result.scalar_one_or_none()
            if existing_rev is None:
                if expected_revision is not None and expected_revision > 0:
                    raise TraderStateConflictError(
                        f"TraderState 乐观锁冲突(session={state.session_id}): 期望版本 {expected_revision} 但记录不存在"
                    )
                row = TraderStateModel(
                    session_id=state.session_id,
                    agent_id=self._agent_id,
                    revision=state.revision,
                    state_json=payload,
                    next_review_at=next_review_dt,
                )
                db.add(row)
                try:
                    await db.commit()
                except IntegrityError as exc:
                    await db.rollback()
                    raise TraderStateConflictError(
                        f"TraderState 并发首次写入冲突(session={state.session_id})"
                    ) from exc
                return

            expected = (
                expected_revision
                if expected_revision is not None
                else max(0, state.revision - 1)
            )
            stmt = (
                update(TraderStateModel)
                .where(
                    TraderStateModel.session_id == state.session_id,
                    TraderStateModel.revision == expected,
                )
                .values(
                    revision=state.revision,
                    state_json=payload,
                    next_review_at=next_review_dt,
                    updated_at=now_utc,
                )
            )
            update_result = await db.execute(stmt)
            if (update_result.rowcount or 0) == 0:
                await db.rollback()
                raise TraderStateConflictError(
                    f"TraderState 乐观锁冲突(session={state.session_id}): "
                    f"expected={expected}, current={existing_rev}, next={state.revision}"
                )
            await db.commit()
