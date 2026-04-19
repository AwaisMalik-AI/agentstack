"""CRM contacts API."""

from __future__ import annotations

from typing import Annotated
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.support import CRMContact
from app.models.user import User
from app.usecases.support.agents import CRMAgent
from app.usecases.support.schemas import CRMContactCreate, CRMContactOut

router = APIRouter(prefix="/crm", tags=["crm"])


@router.get("/contacts", response_model=list[CRMContactOut])
def list_contacts(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
    skip: int = 0,
    limit: int = Query(50, le=200),
) -> list[CRMContact]:
    q = (
        select(CRMContact)
        .order_by(CRMContact.last_interaction.desc().nulls_last(), CRMContact.created_at.desc())
        .offset(skip)
        .limit(limit)
    )
    return list(db.scalars(q).all())


@router.post("/contacts", response_model=CRMContactOut, status_code=status.HTTP_201_CREATED)
def upsert_contact(
    body: CRMContactCreate,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> CRMContact:
    agent = CRMAgent()
    row = agent.create_or_update_contact(
        db,
        str(body.email),
        name=body.name,
        phone=body.phone,
        company=body.company,
        tags=body.tags,
        metadata=body.metadata,
    )
    db.commit()
    db.refresh(row)
    return row


@router.get("/contacts/{email_path:path}", response_model=CRMContactOut)
def get_contact(
    email_path: str,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> CRMContact:
    email = unquote(email_path).strip().lower()
    row = db.scalars(select(CRMContact).where(CRMContact.email == email)).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Contact not found")
    return row
