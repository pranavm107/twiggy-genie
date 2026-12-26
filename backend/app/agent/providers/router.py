"""Zero-cost multi-provider LLM router with cooldowns, budgets, and fallback."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urlparse

from app.agent.providers.base import (
    LLMMessage,
    LLMProvider,
    LLMResponse,
    ProviderAuthenticationError,
    ProviderError,
    ProviderRateLimitError,
    ProviderUnavailableError,
)

logger = logging.getLogger("twiggy.llm_router")

GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
GROQ_OPENAI_BASE_URL = "https://api.groq.com/openai/v1"
OPENROUTER_OPENAI_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_OLLAMA_BASE_URL = "http://localhost:11434/v1"


class PaidProviderBlockedError(ProviderError):
    """Raised when a paid model or non-zero-cost endpoint is blocked by policy."""


@dataclass
class ProviderHealth:
    provider_name: str
    model: str
    daily_budget: int
    budget_date: date = field(default_factory=lambda: datetime.now(UTC).date())
    requests_today: int = 0
    tokens_today: int = 0
    consecutive_failures: int = 0
    cooldown_until: float = 0.0
    last_error: str | None = None

    def roll_day_if_needed(self) -> None:
        today = datetime.now(UTC).date()
        if self.budget_date != today:
            self.budget_date = today
            self.requests_today = 0
            self.tokens_today = 0

    def in_cooldown(self, now_mono: float | None = None) -> bool:
        now = time.monotonic() if now_mono is None else now_mono
        return now < self.cooldown_until

    def has_budget(self) -> bool:
        self.roll_day_if_needed()
        return self.daily_budget <= 0 or self.requests_today < self.daily_budget


@dataclass(frozen=True)
class ProviderSlot:
    name: str
    base_url: str
    model: str
    provider: LLMProvider
    daily_budget: int = 1000
    is_local: bool = False


def validate_zero_cost_target(*, name: str, base_url: str, model: str, allow_paid: bool) -> None:
    """Enforce strict zero-cost routing rules unless allow_paid=True is explicitly authorized."""
    if allow_paid:
        return
    host = (urlparse(base_url).hostname or "").lower()
    norm_name = name.lower()
    if norm_name == "gemini" and host == "generativelanguage.googleapis.com":
        return
    if norm_name == "groq" and host == "api.groq.com":
        return
    if norm_name == "openrouter" and host == "openrouter.ai":
        norm_model = model.strip()
        if norm_model != "openrouter/free" and not norm_model.endswith(":free"):
            raise PaidProviderBlockedError(
                f"OpenRouter model '{model}' must be 'openrouter/free' or end with ':free' "
                "under zero-cost policy."
            )
        return
    if norm_name == "ollama" and host in ("localhost", "127.0.0.1"):
        return
    raise PaidProviderBlockedError(
        f"Provider '{name}' ({host or 'unknown'}) is not an approved zero-cost target."
    )


class ZeroCostProviderRouter:
    """Routes LLM turns across free providers (Gemini -> Groq -> OpenRouter :free -> Ollama)."""

    def __init__(
        self,
        *,
        slots: list[ProviderSlot],
        cooldown_seconds: float = 60.0,
        auth_cooldown_seconds: float = 3600.0,
        allow_paid: bool = False,
    ) -> None:
        self.slots: list[ProviderSlot] = []
        self.health: dict[str, ProviderHealth] = {}
        self.cooldown_seconds = max(1.0, float(cooldown_seconds))
        self.auth_cooldown_seconds = max(10.0, float(auth_cooldown_seconds))
        self.allow_paid = allow_paid

        for slot in slots:
            validate_zero_cost_target(
                name=slot.name,
                base_url=slot.base_url,
                model=slot.model,
                allow_paid=allow_paid,
            )
            self.slots.append(slot)
            self.health[slot.name] = ProviderHealth(
                provider_name=slot.name,
                model=slot.model,
                daily_budget=slot.daily_budget,
            )

    def get_health_snapshot(self) -> list[dict[str, Any]]:
        """Return sanitized per-provider health and budget counters (never secrets)."""
        now_mono = time.monotonic()
        snapshot: list[dict[str, Any]] = []
        for slot in self.slots:
            h = self.health[slot.name]
            h.roll_day_if_needed()
            snapshot.append(
                {
                    "provider": slot.name,
                    "model": slot.model,
                    "healthy": (not h.in_cooldown(now_mono)) and h.has_budget(),
                    "in_cooldown": h.in_cooldown(now_mono),
                    "requests_today": h.requests_today,
                    "daily_budget": h.daily_budget,
                    "tokens_today": h.tokens_today,
                    "consecutive_failures": h.consecutive_failures,
                    "last_error": h.last_error,
                }
            )
        return snapshot

    async def generate_turn(
        self,
        *,
        messages: list[LLMMessage],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        if not self.slots:
            raise ProviderUnavailableError("No zero-cost LLM providers are configured.")

        now_mono = time.monotonic()
        errors: list[str] = []

        for slot in self.slots:
            h = self.health[slot.name]
            h.roll_day_if_needed()
            if h.in_cooldown(now_mono):
                errors.append(f"{slot.name}:cooldown")
                continue
            if not h.has_budget():
                errors.append(f"{slot.name}:daily_budget_exhausted")
                continue

            try:
                h.requests_today += 1
                resp = await slot.provider.generate_turn(messages=messages, tools=tools)
                h.consecutive_failures = 0
                h.last_error = None
                if resp.usage and isinstance(resp.usage.get("total_tokens"), int):
                    h.tokens_today += resp.usage["total_tokens"]
                logger.info(
                    "ZeroCostRouter succeeded provider=%s model=%s req_today=%d/%d tokens_today=%d",
                    slot.name,
                    slot.model,
                    h.requests_today,
                    h.daily_budget,
                    h.tokens_today,
                )
                return resp
            except ProviderAuthenticationError as exc:
                h.consecutive_failures += 1
                h.cooldown_until = time.monotonic() + self.auth_cooldown_seconds
                h.last_error = type(exc).__name__
                errors.append(f"{slot.name}:auth_failed")
                logger.warning("Provider %s failed authentication; cooling down", slot.name)
            except ProviderRateLimitError as exc:
                h.consecutive_failures += 1
                cooldown = max(self.cooldown_seconds, exc.retry_after_seconds or 0.0)
                h.cooldown_until = time.monotonic() + cooldown
                h.last_error = type(exc).__name__
                errors.append(f"{slot.name}:rate_limited")
                logger.warning(
                    "Provider %s hit rate limit (429); cooling down for %.1fs",
                    slot.name,
                    cooldown,
                )
            except ProviderError as exc:
                h.consecutive_failures += 1
                h.cooldown_until = time.monotonic() + self.cooldown_seconds
                h.last_error = type(exc).__name__
                errors.append(f"{slot.name}:{type(exc).__name__}")
                logger.warning(
                    "Provider %s failed (%s); falling back to next provider",
                    slot.name,
                    type(exc).__name__,
                )

        raise ProviderUnavailableError(
            "All zero-cost LLM providers unavailable (" + ", ".join(errors) + ")."
        )
