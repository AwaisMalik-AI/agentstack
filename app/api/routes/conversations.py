"""Conversations API — drives the support orchestrator on customer messages."""

from __future__ import annotations

import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.support import (
    Conversation,
    ConversationStatus,
    Message,
    SupportChannel,
    SupportMessageRole,
)
from app.models.user import User
from app.usecases.support.orchestrator import SupportOrchestrator
from app.usecases.support.schemas import (
    ConversationCreate,
    ConversationListItem,
    ConversationOut,
    MessageCreate,
    MessageOut,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/conversations", tags=["conversations"])


def _load_conversation(db: Session, conversation_id: uuid.UUID) -> Conversation:
    conv = db.scalars(
        select(Conversation)
        .options(selectinload(Conversation.messages))
        .where(Conversation.id == conversation_id),
    ).first()
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conv


def _to_conversation_out(conv: Conversation) -> ConversationOut:
    msgs = sorted(conv.messages or [], key=lambda m: m.created_at)
    base = ConversationOut.model_validate(conv)
    base.messages = [MessageOut.model_validate(m) for m in msgs]
    return base


@router.post("", response_model=ConversationOut, status_code=status.HTTP_201_CREATED)
def create_conversation(
    body: ConversationCreate,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> ConversationOut:
    conv = Conversation(
        channel=body.channel,
        customer_email=str(body.customer_email).lower() if body.customer_email else None,
        customer_name=body.customer_name,
        status=ConversationStatus.open,
        priority=body.priority,
        extra_metadata=body.metadata,
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    conv = _load_conversation(db, conv.id)
    return _to_conversation_out(conv)


@router.get("", response_model=list[ConversationListItem])
def list_conversations(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
    status_filter: ConversationStatus | None = Query(None, alias="status"),
    channel: SupportChannel | None = None,
    assigned_agent_id: uuid.UUID | None = None,
    skip: int = 0,
    limit: int = Query(50, le=200),
) -> list[ConversationListItem]:
    q = select(Conversation)
    if status_filter is not None:
        q = q.where(Conversation.status == status_filter)
    if channel is not None:
        q = q.where(Conversation.channel == channel)
    if assigned_agent_id is not None:
        q = q.where(Conversation.assigned_agent_id == assigned_agent_id)
    q = q.order_by(Conversation.updated_at.desc()).offset(skip).limit(limit)
    rows = list(db.scalars(q).all())
    counts: dict[uuid.UUID, int] = {}
    if rows:
        ids = [r.id for r in rows]
        cq = (
            select(Message.conversation_id, func.count(Message.id))
            .where(Message.conversation_id.in_(ids))
            .group_by(Message.conversation_id)
        )
        for cid, n in db.execute(cq).all():
            counts[cid] = int(n)
    out: list[ConversationListItem] = []
    for r in rows:
        item = ConversationListItem.model_validate(r)
        item.message_count = counts.get(r.id, 0)
        out.append(item)
    return out


@router.get("/{conversation_id}", response_model=ConversationOut)
def get_conversation(
    conversation_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> ConversationOut:
    conv = _load_conversation(db, conversation_id)
    return _to_conversation_out(conv)


@router.post("/{conversation_id}/messages")
def send_message(
    conversation_id: uuid.UUID,
    body: MessageCreate,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> dict:
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    if conv.assigned_agent_id is None:
        conv.assigned_agent_id = user.id
        if conv.status == ConversationStatus.open:
            conv.status = ConversationStatus.assigned

    msg = Message(
        conversation_id=conv.id,
        role=body.role,
        content=body.content,
        extra_metadata=body.metadata,
    )
    db.add(msg)
    db.flush()

    pipeline: dict = {"skipped": True, "response": None}
    if body.role == SupportMessageRole.customer:
        try:
            orch = SupportOrchestrator(db)
            pipeline = orch.process_message(conv.id, body.content)
        except Exception as e:
            logger.exception("Support pipeline failed: %s", e)
            db.rollback()
            raise HTTPException(status_code=500, detail="Support pipeline failed") from e
        bot = Message(
            conversation_id=conv.id,
            role=SupportMessageRole.bot,
            content=pipeline["response"],
            extra_metadata={
                "router": pipeline.get("router"),
                "supervisor": pipeline.get("supervisor"),
                "execution_time_ms": pipeline.get("execution_time_ms"),
            },
        )
        db.add(bot)
        db.flush()
        pipeline["bot_message_id"] = str(bot.id)

    db.commit()
    try:
        from app.api.routes.monitoring import SUPPORT_CUSTOMER_MESSAGES

        if body.role == SupportMessageRole.customer:
            SUPPORT_CUSTOMER_MESSAGES.inc()
    except Exception:
        pass

    logger.info("Message recorded on conversation %s", conversation_id)
    return {
        "customer_message_id": str(msg.id),
        "pipeline": pipeline,
    }


@router.post("/{conversation_id}/escalate", response_model=ConversationOut)
def escalate_conversation(
    conversation_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> ConversationOut:
    conv = _load_conversation(db, conversation_id)
    conv.status = ConversationStatus.escalated
    sys_msg = Message(
        conversation_id=conv.id,
        role=SupportMessageRole.system,
        content="Conversation manually escalated by agent.",
        extra_metadata={"kind": "manual_escalation"},
    )
    db.add(sys_msg)
    db.commit()
    conv = _load_conversation(db, conversation_id)
    return _to_conversation_out(conv)


@router.post("/{conversation_id}/resolve", response_model=ConversationOut)
def resolve_conversation(
    conversation_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> ConversationOut:
    conv = _load_conversation(db, conversation_id)
    conv.status = ConversationStatus.resolved
    sys_msg = Message(
        conversation_id=conv.id,
        role=SupportMessageRole.system,
        content="Conversation marked resolved.",
        extra_metadata={"kind": "resolved"},
    )
    db.add(sys_msg)
    db.commit()
    conv = _load_conversation(db, conversation_id)
    return _to_conversation_out(conv)
