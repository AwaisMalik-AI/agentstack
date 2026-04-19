"""Celery tasks for support follow-ups and batch CRM summaries."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.models.support import Conversation, Message, SupportMessageRole
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="agentstack.support.scheduled_followup", bind=True, max_retries=3)
def scheduled_followup(self, conversation_id: str, message: str) -> dict[str, str]:
    from app.core.database import SessionLocal

    try:
        cid = uuid.UUID(conversation_id)
    except ValueError:
        logger.error("Invalid conversation_id for follow-up: %s", conversation_id)
        return {"status": "error", "reason": "invalid_id"}

    db = SessionLocal()
    try:
        conv = db.get(Conversation, cid)
        if conv is None:
            logger.warning("Follow-up: conversation %s not found", conversation_id)
            return {"status": "skipped", "reason": "not_found"}
        msg = Message(
            conversation_id=conv.id,
            role=SupportMessageRole.system,
            content=f"[Scheduled follow-up]\n{message}",
            extra_metadata={"kind": "scheduled_followup"},
        )
        db.add(msg)
        db.commit()
        logger.info("Scheduled follow-up stored for conversation %s", conversation_id)
        return {"status": "ok", "conversation_id": conversation_id}
    except Exception as exc:
        logger.exception("scheduled_followup failed")
        db.rollback()
        raise self.retry(exc=exc, countdown=60) from exc
    finally:
        db.close()


@celery_app.task(name="agentstack.support.daily_summary_generation")
def daily_summary_generation() -> dict[str, int | str]:
    from app.core.database import SessionLocal
    from app.usecases.support.agents import CRMAgent

    since = datetime.now(UTC) - timedelta(hours=24)
    db = SessionLocal()
    try:
        convs = db.scalars(
            select(Conversation)
            .options(selectinload(Conversation.messages))
            .where(Conversation.updated_at >= since),
        ).all()
        crm = CRMAgent()
        count = 0
        for conv in convs:
            try:
                crm.sync_conversation_summary(db, conv.id)
                count += 1
            except Exception as e:
                logger.warning("Daily summary failed for %s: %s", conv.id, e)
        db.commit()
        return {"status": "ok", "conversations_summarized": count}
    except Exception as e:
        logger.exception("daily_summary_generation failed")
        db.rollback()
        return {"status": "error", "detail": str(e)}
    finally:
        db.close()
