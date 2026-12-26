from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class ProviderError(Exception):
    """Base normalized LLM provider error."""


class ProviderUnavailableError(ProviderError):
    """Raised when provider credentials or endpoint are missing or unreachable."""


class ProviderAuthenticationError(ProviderUnavailableError):
    """Raised when the LLM provider rejects authentication (HTTP 401/403)."""


class ProviderRateLimitError(ProviderUnavailableError):
    """Raised when the LLM provider enforces rate limiting (HTTP 429)."""

    def __init__(self, message: str, *, retry_after_seconds: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class ProviderTimeoutError(ProviderError):
    """Raised when the LLM provider request times out."""


class ProviderMalformedResponseError(ProviderError):
    """Raised when the LLM provider returns invalid or unparseable output."""


@dataclass(frozen=True)
class LLMToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    extra_content: dict[str, Any] | None = None


@dataclass(frozen=True)
class LLMMessage:
    role: str  # "system" | "user" | "assistant" | "tool"
    content: str
    tool_call_id: str | None = None
    tool_name: str | None = None
    tool_calls: list[LLMToolCall] = field(default_factory=list)


@dataclass(frozen=True)
class LLMResponse:
    content: str
    tool_calls: list[LLMToolCall] = field(default_factory=list)
    finish_reason: str = "stop"
    usage: dict[str, int] | None = None
    latency_ms: float | None = None


class LLMProvider(Protocol):
    """Provider-independent contract for structured Genie LLM turns."""

    async def generate_turn(
        self,
        *,
        messages: list[LLMMessage],
        tools: list[dict[str, Any]],
    ) -> LLMResponse: ...
