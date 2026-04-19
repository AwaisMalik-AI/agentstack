"""Execution sessions: list, detail, trace, shared context."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.agent import ExecutionSession, ExecutionTrace, SharedContext
from app.models.user import User
from app.schemas.execution import (
    ExecutionSessionDetailOut,
    ExecutionSessionListOut,
    ExecutionTraceOut,
    SharedContextOut,
)

router = APIRouter(prefix="/executions", tags=["executions"])


@router.get("", response_model=list[ExecutionSessionListOut])
def list_executions(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
    skip: int = 0,
    limit: int = 100,
) -> list[ExecutionSession]:
    q = (
        select(ExecutionSession)
        .where(ExecutionSession.created_by == user.id)
        .order_by(ExecutionSession.created_at.desc())
        .offset(skip)
        .limit(limit)
    )
    return list(db.scalars(q).all())


@router.get("/{session_id}", response_model=ExecutionSessionDetailOut)
def get_execution(
    session_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> ExecutionSession:
    row = db.scalars(
        select(ExecutionSession)
        .options(
            selectinload(ExecutionSession.traces),
            selectinload(ExecutionSession.shared_context_rows),
        )
        .where(
            ExecutionSession.id == session_id,
            ExecutionSession.created_by == user.id,
        ),
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="Not found")
    return row


@router.get("/{session_id}/trace", response_model=list[ExecutionTraceOut])
def get_trace(
    session_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> list[ExecutionTrace]:
    sess = db.get(ExecutionSession, session_id)
    if not sess or sess.created_by != user.id:
        raise HTTPException(status_code=404, detail="Not found")
    q = (
        select(ExecutionTrace)
        .where(ExecutionTrace.session_id == session_id)
        .order_by(ExecutionTrace.step_index.asc())
    )
    return list(db.scalars(q).all())


@router.get("/{session_id}/context", response_model=list[SharedContextOut])
def get_context(
    session_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> list[SharedContext]:
    sess = db.get(ExecutionSession, session_id)
    if not sess or sess.created_by != user.id:
        raise HTTPException(status_code=404, detail="Not found")
    q = select(SharedContext).where(SharedContext.session_id == session_id)
    return list(db.scalars(q).all())
