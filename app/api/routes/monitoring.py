"""Health and aggregated execution statistics."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from starlette.responses import Response

from app.core.database import engine, get_db
from app.core.deps import get_current_user
from app.models.agent import ExecutionSession, ExecutionStatus, ExecutionTrace, TraceAction
from app.models.user import User

router = APIRouter(prefix="/monitoring", tags=["monitoring"])

SUPPORT_CUSTOMER_MESSAGES = Counter(
    "agentstack_support_customer_messages_total",
    "Customer messages processed by the support orchestrator",
)


@router.get("/health")
def health() -> dict[str, Any]:
    db_ok = True
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as e:
        db_ok = False
        err = str(e)
    else:
        err = None
    return {
        "status": "ok" if db_ok else "degraded",
        "database": "up" if db_ok else "down",
        "detail": err,
    }


@router.get("/stats")
def stats(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> dict[str, Any]:
    total_sessions = db.scalar(select(func.count()).select_from(ExecutionSession)) or 0
    status_rows = db.execute(
        select(ExecutionSession.status, func.count()).group_by(ExecutionSession.status),
    ).all()
    by_status_serializable = {
        (k.value if hasattr(k, "value") else str(k)): v for k, v in status_rows
    }

    trace_rows = db.execute(
        select(
            ExecutionTrace.action,
            func.count(),
            func.avg(ExecutionTrace.latency_ms),
            func.sum(ExecutionTrace.tokens_used),
        ).group_by(ExecutionTrace.action),
    ).all()

    traces_by_action: dict[str, dict[str, Any]] = {}
    for action, cnt, avg_lat, tok in trace_rows:
        av = action.value if hasattr(action, "value") else str(action)
        traces_by_action[av] = {
            "count": cnt,
            "avg_latency_ms": float(avg_lat) if avg_lat is not None else None,
            "tokens_used_sum": int(tok or 0),
        }

    errors = db.scalar(
        select(func.count())
        .select_from(ExecutionSession)
        .where(ExecutionSession.status == ExecutionStatus.failed),
    ) or 0
    error_rate = (errors / total_sessions) if total_sessions else 0.0

    think_cnt = traces_by_action.get(TraceAction.think.value, {}).get("count", 0) or 0

    return {
        "execution_sessions_total": total_sessions,
        "execution_sessions_by_status": by_status_serializable,
        "error_rate": round(error_rate, 4),
        "failed_executions": errors,
        "trace_steps_by_action": traces_by_action,
        "approx_llm_calls": think_cnt,
    }


@router.get("/metrics")
def metrics() -> Response:
    """Prometheus scrape endpoint (unauthenticated for typical in-cluster scraping)."""
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
