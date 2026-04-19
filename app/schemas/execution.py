"""Execution session, trace, and context schemas."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.models.agent import ExecutionStatus, TraceAction


class ExecutionTraceOut(BaseModel):
    id: uuid.UUID
    session_id: uuid.UUID
    agent_name: str
    step_index: int
    action: TraceAction
    content: str | None
    tool_name: str | None
    tool_input: dict[str, Any] | None
    tool_output: dict[str, Any] | None
    tokens_used: int | None
    latency_ms: int | None
    created_at: datetime

    model_config = {"from_attributes": True}


class SharedContextOut(BaseModel):
    id: uuid.UUID
    session_id: uuid.UUID
    key: str
    value: Any
    set_by_agent: str
    version: int
    created_at: datetime
    updated_at: datetime | None

    model_config = {"from_attributes": True}


class ExecutionSessionListOut(BaseModel):
    id: uuid.UUID
    orchestration_id: uuid.UUID | None
    single_agent_id: uuid.UUID | None
    status: ExecutionStatus
    execution_time_ms: int | None
    error_message: str | None
    created_at: datetime
    completed_at: datetime | None

    model_config = {"from_attributes": True}


class ExecutionSessionDetailOut(BaseModel):
    id: uuid.UUID
    orchestration_id: uuid.UUID | None
    single_agent_id: uuid.UUID | None
    input_data: dict[str, Any]
    status: ExecutionStatus
    output: dict[str, Any] | None
    execution_time_ms: int | None
    error_message: str | None
    created_by: uuid.UUID
    created_at: datetime
    completed_at: datetime | None
    traces: list[ExecutionTraceOut] = Field(default_factory=list)
    shared_context: list[SharedContextOut] = Field(
        default_factory=list,
        validation_alias="shared_context_rows",
    )

    model_config = {"from_attributes": True, "populate_by_name": True}
