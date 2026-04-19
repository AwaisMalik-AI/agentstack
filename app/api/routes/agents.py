"""Agent definition CRUD and test execution."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.agent import AgentDefinition, ExecutionSession, ExecutionStatus
from app.models.user import User
from app.schemas.agent import (
    AgentDefinitionCreate,
    AgentDefinitionOut,
    AgentDefinitionUpdate,
    AgentTestRequest,
    AgentTestResponse,
)
from app.services.context_manager import ContextManager
from app.services.orchestrator import run_execution_session
from app.tasks.execution_tasks import run_agent_task

router = APIRouter(prefix="/agents", tags=["agents"])


@router.post("", response_model=AgentDefinitionOut, status_code=status.HTTP_201_CREATED)
def create_agent(
    body: AgentDefinitionCreate,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> AgentDefinition:
    dup = db.scalars(select(AgentDefinition).where(AgentDefinition.name == body.name)).first()
    if dup:
        raise HTTPException(status_code=400, detail="Name already exists")
    row = AgentDefinition(
        name=body.name,
        description=body.description,
        system_prompt=body.system_prompt,
        llm_provider=body.llm_provider,
        llm_model=body.llm_model,
        tools=body.tools,
        max_iterations=body.max_iterations,
        temperature=body.temperature,
        is_active=body.is_active,
        created_by=user.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.get("", response_model=list[AgentDefinitionOut])
def list_agents(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
    skip: int = 0,
    limit: int = 100,
) -> list[AgentDefinition]:
    q = select(AgentDefinition).order_by(AgentDefinition.created_at.desc()).offset(skip).limit(limit)
    return list(db.scalars(q).all())


@router.get("/{agent_id}", response_model=AgentDefinitionOut)
def get_agent(
    agent_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> AgentDefinition:
    row = db.get(AgentDefinition, agent_id)
    if not row:
        raise HTTPException(status_code=404, detail="Not found")
    return row


@router.patch("/{agent_id}", response_model=AgentDefinitionOut)
def update_agent(
    agent_id: uuid.UUID,
    body: AgentDefinitionUpdate,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> AgentDefinition:
    row = db.get(AgentDefinition, agent_id)
    if not row:
        raise HTTPException(status_code=404, detail="Not found")
    data = body.model_dump(exclude_unset=True)
    if "name" in data:
        dup = db.scalars(
            select(AgentDefinition).where(
                AgentDefinition.name == data["name"],
                AgentDefinition.id != agent_id,
            ),
        ).first()
        if dup:
            raise HTTPException(status_code=400, detail="Name already exists")
    for k, v in data.items():
        setattr(row, k, v)
    db.commit()
    db.refresh(row)
    return row


@router.delete("/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_agent(
    agent_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> None:
    row = db.get(AgentDefinition, agent_id)
    if not row:
        raise HTTPException(status_code=404, detail="Not found")
    db.delete(row)
    db.commit()


@router.post("/{agent_id}/test", response_model=AgentTestResponse)
def test_agent(
    agent_id: uuid.UUID,
    body: AgentTestRequest,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> AgentTestResponse:
    agent = db.get(AgentDefinition, agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    session = ExecutionSession(
        single_agent_id=agent_id,
        input_data=body.input_data,
        status=ExecutionStatus.pending,
        created_by=user.id,
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    if body.shared_context:
        ctx = ContextManager(db, session.id)
        ctx.merge(body.shared_context, "api_test")
        db.commit()
    if body.sync:
        run_execution_session(db, session.id)
        db.refresh(session)
        return AgentTestResponse(
            session_id=session.id,
            message="Completed",
            output=session.output,
        )
    run_agent_task.delay(str(session.id))
    return AgentTestResponse(session_id=session.id, message="Queued")
