"""Shared key/value context for a session, versioned per write."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.models.agent import SharedContext


class ContextManager:
    def __init__(self, db: Session, session_id: uuid.UUID) -> None:
        self.db = db
        self.session_id = session_id

    def get(self, key: str) -> Any | None:
        row = self._latest_row(key)
        return row.value if row else None

    def get_all(self) -> dict[str, Any]:
        stmt = select(SharedContext).where(SharedContext.session_id == self.session_id)
        rows = list(self.db.scalars(stmt).all())
        latest: dict[str, SharedContext] = {}
        for r in rows:
            cur = latest.get(r.key)
            if cur is None or r.version > cur.version:
                latest[r.key] = r
        return {k: v.value for k, v in latest.items()}

    def set(self, key: str, value: Any, set_by_agent: str) -> SharedContext:
        row = self._latest_row(key)
        ver = (row.version + 1) if row else 1
        sc = SharedContext(
            session_id=self.session_id,
            key=key,
            value=value,
            set_by_agent=set_by_agent,
            version=ver,
        )
        self.db.add(sc)
        self.db.flush()
        return sc

    def merge(self, updates: dict[str, Any], set_by_agent: str) -> None:
        for k, v in updates.items():
            self.set(k, v, set_by_agent)

    def _latest_row(self, key: str) -> SharedContext | None:
        stmt = (
            select(SharedContext)
            .where(
                SharedContext.session_id == self.session_id,
                SharedContext.key == key,
            )
            .order_by(desc(SharedContext.version))
            .limit(1)
        )
        return self.db.scalars(stmt).first()
