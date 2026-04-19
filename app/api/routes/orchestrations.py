"""Orchestration CRUD, execute, list executions."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.agent import ExecutionSession, ExecutionStatus, Orchestration
from app.models.user import User
from app.schemas.execution import ExecutionSessionListOut
from app.schemas.orchestration import (
    OrchestrationCreate,
    OrchestrationExecuteRequest,
    OrchestrationOut,
    OrchestrationUpdate,
)
from app.services.orchestrator import run_execution_session
from app.tasks.execution_tasks import run_orchestration_task

router = APIRouter(prefix="/orchestrations", tags=["orchestrations"])


def _agents_to_json(agents: list) -> list[dict]:
    out: list[dict] = []
    for a in agents:
        if hasattr(a, "model_dump"):
            out.append(a.model_dump(mode="json"))
        elif isinstance(a, dict):
            out.append(a)
        else:
            out.append(dict(a))
    return out


@router.post("", response_model=OrchestrationOut, status_code=status.HTTP_201_CREATED)
def create_orchestration(
    body: OrchestrationCreate,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> Orchestration:
    row = Orchestration(
        name=body.name,
        description=body.description,
        flow_type=body.flow_type,
        agents=_agents_to_json(body.agents),
        routing_config=body.routing_config,
        shared_context_schema=body.shared_context_schema,
        max_execution_time_seconds=body.max_execution_time_seconds,
        is_active=body.is_active,
        created_by=user.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.get("", response_model=list[OrchestrationOut])
def list_orchestrations(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
    skip: int = 0,
    limit: int = 100,
) -> list[Orchestration]:
    return list(db.scalars(select(Orchestration).offset(skip).limit(limit)).all())


@router.get("/{orch_id}", response_model=OrchestrationOut)
def get_orchestration(
    orch_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> Orchestration:
    row = db.get(Orchestration, orch_id)
    if not row:
        raise HTTPException(status_code=404, detail="Not found")
    return row


@router.patch("/{orch_id}", response_model=OrchestrationOut)
def update_orchestration(
    orch_id: uuid.UUID,
    body: OrchestrationUpdate,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> Orchestration:
    row = db.get(Orchestration, orch_id)
    if not row:
        raise HTTPException(status_code=404, detail="Not found")
    data = body.model_dump(exclude_unset=True)
    if "agents" in data and data["agents"] is not None:
        data["agents"] = _agents_to_json(data["agents"])
    for k, v in data.items():
        setattr(row, k, v)
    db.commit()
    db.refresh(row)
    return row


@router.delete("/{orch_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_orchestration(
    orch_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> None:
    row = db.get(Orchestration, orch_id)
    if not row:
        raise HTTPException(status_code=404, detail="Not found")
    db.delete(row)
    db.commit()


@router.post("/{orch_id}/execute", response_model=dict)
def execute_orchestration(
    orch_id: uuid.UUID,
    body: OrchestrationExecuteRequest,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> dict:
    orch = db.get(Orchestration, orch_id)
    if not orch or not orch.is_active:
        raise HTTPException(status_code=404, detail="Orchestration not found or inactive")
    session = ExecutionSession(
        orchestration_id=orch_id,
        input_data=body.input_data,
        status=ExecutionStatus.pending,
        created_by=user.id,
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    if body.sync:
        run_execution_session(db, session.id)
        db.refresh(session)
        return {
            "session_id": str(session.id),
            "status": session.status.value,
            "output": session.output,
            "error_message": session.error_message,
        }
    run_orchestration_task.delay(str(session.id))
    return {"session_id": str(session.id), "status": "pending", "message": "Queued"}


@router.get("/{orch_id}/executions", response_model=list[ExecutionSessionListOut])
def list_orchestration_executions(
    orch_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
    skip: int = 0,
    limit: int = 100,
) -> list[ExecutionSession]:
    if not db.get(Orchestration, orch_id):
        raise HTTPException(status_code=404, detail="Orchestration not found")
    q = (
        select(ExecutionSession)
        .where(ExecutionSession.orchestration_id == orch_id)
        .order_by(ExecutionSession.created_at.desc())
        .offset(skip)
        .limit(limit)
    )
    return list(db.scalars(q).all())
