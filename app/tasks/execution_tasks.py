"""Background execution of agent tests and orchestrations."""

import logging
import uuid

from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="agentstack.run_agent_task")
def run_agent_task(session_id: str) -> None:
    _run_session(session_id)


@celery_app.task(name="agentstack.run_orchestration_task")
def run_orchestration_task(session_id: str) -> None:
    _run_session(session_id)


def _run_session(session_id: str) -> None:
    from app.core.database import SessionLocal
    from app.services.orchestrator import run_execution_session

    sid = uuid.UUID(session_id)
    db = SessionLocal()
    try:
        run_execution_session(db, sid)
    except Exception:
        logger.exception("run_execution_session failed for %s", session_id)
        raise
    finally:
        db.close()
