"""Agent definition schemas."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class AgentDefinitionBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: str | None = None
    system_prompt: str
    llm_provider: str = Field(..., max_length=64)
    llm_model: str = Field(..., max_length=128)
    tools: list[str] = Field(default_factory=list, description="Tool definition names")
    max_iterations: int = Field(default=5, ge=1, le=50)
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    is_active: bool = True


class AgentDefinitionCreate(AgentDefinitionBase):
    pass


class AgentDefinitionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    system_prompt: str | None = None
    llm_provider: str | None = Field(default=None, max_length=64)
    llm_model: str | None = Field(default=None, max_length=128)
    tools: list[str] | None = None
    max_iterations: int | None = Field(default=None, ge=1, le=50)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    is_active: bool | None = None


class AgentDefinitionOut(AgentDefinitionBase):
    id: uuid.UUID
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime | None

    model_config = {"from_attributes": True}


class AgentTestRequest(BaseModel):
    input_data: dict[str, Any] = Field(default_factory=dict)
    shared_context: dict[str, Any] = Field(default_factory=dict)
    sync: bool = Field(
        default=False,
        description="If true, run inline (dev only); otherwise enqueue Celery",
    )


class AgentTestResponse(BaseModel):
    session_id: uuid.UUID
    message: str = "Execution started or completed"
    output: dict[str, Any] | None = None
