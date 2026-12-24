from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class ProviderError(Exception):
    """Base normalized LLM provider error."""


class ProviderUnavailableError(ProviderError):
    """Raised when provider credentials or endpoint are missing or unreachable."""


class ProviderTimeoutError(ProviderError):
    """Raised when the LLM provider request times out."""


class ProviderMalformedResponseError(ProviderError):
    """Raised when the LLM provider returns invalid or unparseable output."""


@dataclass(frozen=True)
class LLMToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class LLMMessage:
    role: str  # "system" | "user" | "assistant" | "tool"
    content: str
    tool_call_id: str | None = None
    tool_calls: list[LLMToolCall] = field(default_factory=list)


@dataclass(frozen=True)
class LLMResponse:
    content: str
    tool_calls: list[LLMToolCall] = field(default_factory=list)
    finish_reason: str = "stop"


class LLMProvider(Protocol):
    """Provider-independent contract for structured Genie LLM turns."""

    async def generate_turn(
        self,
        *,
        messages: list[LLMMessage],
        tools: list[dict[str, Any]],
    ) -> LLMResponse: ...
