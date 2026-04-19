"""Orchestration schemas."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.models.agent import FlowType


class AgentRef(BaseModel):
    agent_id: uuid.UUID
    role: str = Field(default="worker", max_length=128)
    order: int = Field(default=0, ge=0)

    @field_validator("agent_id", mode="before")
    @classmethod
    def coerce_agent_id(cls, v: Any) -> uuid.UUID:
        return v if isinstance(v, uuid.UUID) else uuid.UUID(str(v))


class OrchestrationBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: str | None = None
    flow_type: FlowType
    agents: list[AgentRef] = Field(default_factory=list)
    routing_config: dict[str, Any] | None = None
    shared_context_schema: dict[str, Any] | None = None
    max_execution_time_seconds: int = Field(default=300, ge=1, le=86400)
    is_active: bool = True

    @field_validator("agents", mode="before")
    @classmethod
    def coerce_agents(cls, v: list[Any]) -> list[Any]:
        if v is None:
            return []
        return v


class OrchestrationCreate(OrchestrationBase):
    pass


class OrchestrationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    flow_type: FlowType | None = None
    agents: list[AgentRef] | None = None
    routing_config: dict[str, Any] | None = None
    shared_context_schema: dict[str, Any] | None = None
    max_execution_time_seconds: int | None = Field(default=None, ge=1, le=86400)
    is_active: bool | None = None


class OrchestrationOut(OrchestrationBase):
    id: uuid.UUID
    created_by: uuid.UUID
    created_at: datetime

    model_config = {"from_attributes": True}


class OrchestrationExecuteRequest(BaseModel):
    input_data: dict[str, Any] = Field(default_factory=dict)
    sync: bool = Field(
        default=False,
        description="If true, run orchestration inline in the API process",
    )
