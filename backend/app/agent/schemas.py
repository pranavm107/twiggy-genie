from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.discovery import PaginationMeta


class CreateConversationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=160)


class SendMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=2000)


class ToolExecutionSummary(BaseModel):
    tool_name: str
    status: Literal["completed", "failed", "blocked"]
    summary: str


class ConversationMessageResponse(BaseModel):
    id: UUID
    conversation_id: UUID
    role: Literal["user", "assistant"]
    content: str
    tool_events: list[ToolExecutionSummary] | None = None
    preview_data: dict[str, Any] | None = None
    is_fallback: bool
    created_at: datetime


class ConversationSummaryResponse(BaseModel):
    id: UUID
    title: str
    status: str
    created_at: datetime
    updated_at: datetime


class ConversationListResponse(BaseModel):
    items: list[ConversationSummaryResponse]
    pagination: PaginationMeta


class ConversationDetailResponse(BaseModel):
    id: UUID
    title: str
    status: str
    created_at: datetime
    updated_at: datetime
    messages: list[ConversationMessageResponse]
