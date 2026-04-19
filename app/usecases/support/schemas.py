"""Pydantic schemas for the customer support API."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.models.support import (
    ConversationStatus,
    SupportChannel,
    SupportMessageRole,
    TicketPriority,
    TicketStatus,
)


class ConversationCreate(BaseModel):
    channel: SupportChannel
    customer_email: EmailStr | None = None
    customer_name: str | None = None
    priority: str = "medium"
    metadata: dict[str, Any] = Field(default_factory=dict)


class MessageCreate(BaseModel):
    role: SupportMessageRole
    content: str = Field(..., min_length=1, max_length=65000)
    metadata: dict[str, Any] = Field(default_factory=dict)


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: uuid.UUID
    conversation_id: uuid.UUID
    role: SupportMessageRole
    content: str
    metadata: dict[str, Any] = Field(validation_alias="extra_metadata")
    created_at: datetime


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: uuid.UUID
    channel: SupportChannel
    customer_email: str | None
    customer_name: str | None
    status: ConversationStatus
    assigned_agent_id: uuid.UUID | None
    priority: str
    metadata: dict[str, Any] = Field(validation_alias="extra_metadata")
    created_at: datetime
    updated_at: datetime
    messages: list[MessageOut] = Field(default_factory=list)


class ConversationListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: uuid.UUID
    channel: SupportChannel
    customer_email: str | None
    customer_name: str | None
    status: ConversationStatus
    assigned_agent_id: uuid.UUID | None
    priority: str
    metadata: dict[str, Any] = Field(validation_alias="extra_metadata")
    created_at: datetime
    updated_at: datetime
    message_count: int = 0


class KnowledgeUploadRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=512)
    content: str = Field(..., min_length=1)
    doc_type: str = "article"
    source_url: str | None = None


class TicketOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    conversation_id: uuid.UUID
    title: str
    description: str
    status: TicketStatus
    priority: TicketPriority
    assigned_to: uuid.UUID | None
    resolution: str | None
    created_at: datetime
    resolved_at: datetime | None


class TicketPatch(BaseModel):
    status: TicketStatus | None = None
    priority: TicketPriority | None = None
    assigned_to: uuid.UUID | None = None
    resolution: str | None = Field(None, max_length=65000)


class CRMContactCreate(BaseModel):
    email: EmailStr
    name: str | None = None
    phone: str | None = None
    company: str | None = None
    tags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class CRMContactOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: uuid.UUID
    email: str
    name: str | None
    phone: str | None
    company: str | None
    lead_score: int
    tags: list[Any]
    interaction_count: int
    last_interaction: datetime | None
    metadata: dict[str, Any] = Field(validation_alias="extra_metadata")
    created_at: datetime
