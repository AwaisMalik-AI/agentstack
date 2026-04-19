"""Tool definition CRUD and inline test."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.agent import ToolDefinition
from app.models.user import User
from app.schemas.tool import (
    ToolDefinitionCreate,
    ToolDefinitionOut,
    ToolDefinitionUpdate,
    ToolTestRequest,
    ToolTestResponse,
)
from app.services.agents.tool_executor import ToolExecutionError, ToolExecutor

router = APIRouter(prefix="/tools", tags=["tools"])


@router.post("", response_model=ToolDefinitionOut, status_code=status.HTTP_201_CREATED)
def create_tool(
    body: ToolDefinitionCreate,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> ToolDefinition:
    dup = db.scalars(select(ToolDefinition).where(ToolDefinition.name == body.name)).first()
    if dup:
        raise HTTPException(status_code=400, detail="Name already exists")
    row = ToolDefinition(
        name=body.name,
        description=body.description,
        tool_type=body.tool_type,
        config=body.config,
        input_schema=body.input_schema,
        output_schema=body.output_schema,
        is_active=body.is_active,
        created_by=user.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.get("", response_model=list[ToolDefinitionOut])
def list_tools(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
    skip: int = 0,
    limit: int = 100,
) -> list[ToolDefinition]:
    return list(db.scalars(select(ToolDefinition).offset(skip).limit(limit)).all())


@router.get("/{tool_id}", response_model=ToolDefinitionOut)
def get_tool(
    tool_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> ToolDefinition:
    row = db.get(ToolDefinition, tool_id)
    if not row:
        raise HTTPException(status_code=404, detail="Not found")
    return row


@router.patch("/{tool_id}", response_model=ToolDefinitionOut)
def update_tool(
    tool_id: uuid.UUID,
    body: ToolDefinitionUpdate,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> ToolDefinition:
    row = db.get(ToolDefinition, tool_id)
    if not row:
        raise HTTPException(status_code=404, detail="Not found")
    data = body.model_dump(exclude_unset=True)
    if "name" in data:
        dup = db.scalars(
            select(ToolDefinition).where(
                ToolDefinition.name == data["name"],
                ToolDefinition.id != tool_id,
            ),
        ).first()
        if dup:
            raise HTTPException(status_code=400, detail="Name already exists")
    for k, v in data.items():
        setattr(row, k, v)
    db.commit()
    db.refresh(row)
    return row


@router.delete("/{tool_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_tool(
    tool_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> None:
    row = db.get(ToolDefinition, tool_id)
    if not row:
        raise HTTPException(status_code=404, detail="Not found")
    db.delete(row)
    db.commit()


@router.post("/{tool_id}/test", response_model=ToolTestResponse)
def test_tool(
    tool_id: uuid.UUID,
    body: ToolTestRequest,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> ToolTestResponse:
    row = db.get(ToolDefinition, tool_id)
    if not row:
        raise HTTPException(status_code=404, detail="Not found")
    ex = ToolExecutor(db=db)
    try:
        out = ex.execute(row, body.input_data)
        return ToolTestResponse(success=True, output=out)
    except ToolExecutionError as e:
        return ToolTestResponse(success=False, error=str(e))
