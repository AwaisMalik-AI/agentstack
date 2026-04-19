"""Support tickets API."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.support import Ticket, TicketStatus
from app.models.user import User
from app.usecases.support.agents import TicketAgent
from app.usecases.support.schemas import TicketOut, TicketPatch

router = APIRouter(prefix="/tickets", tags=["tickets"])


@router.get("/stats")
def ticket_stats(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> dict:
    total = db.scalar(select(func.count()).select_from(Ticket)) or 0
    by_status_rows = db.execute(select(Ticket.status, func.count()).group_by(Ticket.status)).all()
    rows = {str(s.value): int(n) for s, n in by_status_rows}
    return {"total": int(total), "by_status": rows}


@router.get("", response_model=list[TicketOut])
def list_tickets(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
    status_filter: TicketStatus | None = Query(None, alias="status"),
    skip: int = 0,
    limit: int = Query(50, le=200),
) -> list[Ticket]:
    q = select(Ticket)
    if status_filter is not None:
        q = q.where(Ticket.status == status_filter)
    q = q.order_by(Ticket.created_at.desc()).offset(skip).limit(limit)
    return list(db.scalars(q).all())


@router.get("/{ticket_id}", response_model=TicketOut)
def get_ticket(
    ticket_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> Ticket:
    t = db.get(Ticket, ticket_id)
    if t is None:
        raise HTTPException(status_code=404, detail="Ticket not found")
    return t


@router.patch("/{ticket_id}", response_model=TicketOut)
def patch_ticket(
    ticket_id: uuid.UUID,
    body: TicketPatch,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> Ticket:
    t = db.get(Ticket, ticket_id)
    if t is None:
        raise HTTPException(status_code=404, detail="Ticket not found")
    agent = TicketAgent()
    t = agent.update_ticket_fields(
        db,
        ticket_id,
        status=body.status,
        priority=body.priority,
        assigned_to=body.assigned_to,
        resolution=body.resolution,
    )
    db.commit()
    db.refresh(t)
    return t
