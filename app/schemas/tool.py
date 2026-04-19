"""Tool definition schemas."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.models.agent import ToolType


class ToolDefinitionBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: str | None = None
    tool_type: ToolType
    config: dict[str, Any] = Field(default_factory=dict)
    input_schema: dict[str, Any] | None = None
    output_schema: dict[str, Any] | None = None
    is_active: bool = True


class ToolDefinitionCreate(ToolDefinitionBase):
    pass


class ToolDefinitionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    tool_type: ToolType | None = None
    config: dict[str, Any] | None = None
    input_schema: dict[str, Any] | None = None
    output_schema: dict[str, Any] | None = None
    is_active: bool | None = None


class ToolDefinitionOut(ToolDefinitionBase):
    id: uuid.UUID
    created_by: uuid.UUID
    created_at: datetime

    model_config = {"from_attributes": True}


class ToolTestRequest(BaseModel):
    input_data: dict[str, Any] = Field(default_factory=dict)


class ToolTestResponse(BaseModel):
    success: bool
    output: dict[str, Any] | None = None
    error: str | None = None
