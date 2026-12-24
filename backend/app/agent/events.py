from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

AgentEventType = Literal[
    "message_start",
    "text_delta",
    "tool_started",
    "tool_completed",
    "tool_failed",
    "clarification_required",
    "preview_ready",
    "message_completed",
    "error",
]


@dataclass(frozen=True)
class AgentEvent:
    event: AgentEventType
    data: dict[str, Any] = field(default_factory=dict)
