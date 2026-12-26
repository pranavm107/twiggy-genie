"""Phase 16C: Zero-cost multi-provider LLM router, cooldown, budget, and fallback tests."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from app.agent.orchestrator import run_genie_turn
from app.agent.provider_factory import get_zero_cost_provider_router
from app.agent.providers.base import (
    LLMMessage,
    LLMResponse,
    ProviderAuthenticationError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.agent.providers.router import (
    GEMINI_OPENAI_BASE_URL,
    GROQ_OPENAI_BASE_URL,
    OPENROUTER_OPENAI_BASE_URL,
    PaidProviderBlockedError,
    ProviderSlot,
    ZeroCostProviderRouter,
)
from app.core.config import Settings
from app.database.session import SessionLocal
from app.models.auth import User


class _StubProvider:
    def __init__(self, outcome: LLMResponse | Exception) -> None:
        self.outcome = outcome
        self.calls = 0

    async def generate_turn(
        self, *, messages: list[LLMMessage], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        self.calls += 1
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def test_zero_cost_factory_orders_providers_and_blocks_paid_openrouter() -> None:
    cfg = Settings(
        APP_ENV="development",
        GEMINI_API_KEY="gem-key",
        GROQ_API_KEY="groq-key",
        OPENROUTER_API_KEY="or-key",
        OPENROUTER_MODEL="openai/gpt-4o",  # Paid model without :free -> must be skipped
        OLLAMA_MODEL="llama3.2",
    )
    router = get_zero_cost_provider_router(cfg)
    assert router is not None
    assert [s.name for s in router.slots] == ["gemini", "groq", "ollama"]

    # With :free model, OpenRouter is tertiary; in production Ollama is excluded
    prod_cfg = Settings(
        APP_ENV="production",
        GEMINI_API_KEY="gem-key",
        GROQ_API_KEY="groq-key",
        OPENROUTER_API_KEY="or-key",
        OPENROUTER_MODEL="meta-llama/llama-3.3-70b-instruct:free",
        OLLAMA_MODEL="llama3.2",
    )
    prod_router = get_zero_cost_provider_router(prod_cfg)
    assert prod_router is not None
    assert [s.name for s in prod_router.slots] == ["gemini", "groq", "openrouter"]


def test_paid_provider_routing_prevention() -> None:
    with pytest.raises(PaidProviderBlockedError):
        ZeroCostProviderRouter(
            slots=[
                ProviderSlot(
                    name="openai",
                    base_url="https://api.openai.com/v1",
                    model="gpt-4o-mini",
                    provider=_StubProvider(LLMResponse(content="hi")),
                )
            ]
        )

    with pytest.raises(PaidProviderBlockedError):
        ZeroCostProviderRouter(
            slots=[
                ProviderSlot(
                    name="openrouter",
                    base_url=OPENROUTER_OPENAI_BASE_URL,
                    model="anthropic/claude-3.5-sonnet",
                    provider=_StubProvider(LLMResponse(content="hi")),
                )
            ]
        )


@pytest.mark.asyncio
async def test_router_failover_auth_rate_limit_cooldown_and_budget() -> None:
    gem = _StubProvider(ProviderRateLimitError("429 quota"))
    groq = _StubProvider(ProviderAuthenticationError("401 bad key"))
    or_free = _StubProvider(
        LLMResponse(
            content="Here are top biryani spots.",
            usage={"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
        )
    )

    router = ZeroCostProviderRouter(
        slots=[
            ProviderSlot(
                name="gemini",
                base_url=GEMINI_OPENAI_BASE_URL,
                model="gemini-2.5-flash",
                daily_budget=5,
                provider=gem,
            ),
            ProviderSlot(
                name="groq",
                base_url=GROQ_OPENAI_BASE_URL,
                model="llama-3.3-70b-versatile",
                daily_budget=5,
                provider=groq,
            ),
            ProviderSlot(
                name="openrouter",
                base_url=OPENROUTER_OPENAI_BASE_URL,
                model="meta-llama/llama-3.3-70b-instruct:free",
                daily_budget=1,
                provider=or_free,
            ),
        ],
        cooldown_seconds=60.0,
        auth_cooldown_seconds=3600.0,
    )

    msgs = [LLMMessage(role="user", content="Find biryani in Bengaluru")]
    resp = await router.generate_turn(messages=msgs, tools=[])
    assert resp.content == "Here are top biryani spots."
    assert gem.calls == 1
    assert groq.calls == 1
    assert or_free.calls == 1

    # Second call: gemini & groq are in cooldown, openrouter exhausted its daily_budget=1
    with pytest.raises(ProviderUnavailableError, match="All zero-cost LLM providers unavailable"):
        await router.generate_turn(messages=msgs, tools=[])

    # Neither gemini nor groq nor openrouter was called again
    assert gem.calls == 1
    assert groq.calls == 1
    assert or_free.calls == 1

    snap = {item["provider"]: item for item in router.get_health_snapshot()}
    assert snap["gemini"]["in_cooldown"] is True
    assert snap["groq"]["last_error"] == "ProviderAuthenticationError"
    assert snap["openrouter"]["tokens_today"] == 30
    assert snap["openrouter"]["healthy"] is False


@pytest.mark.asyncio
async def test_orchestrator_falls_back_to_deterministic_when_all_free_providers_fail() -> None:
    gem = _StubProvider(ProviderTimeoutError("timeout"))
    router = ZeroCostProviderRouter(
        slots=[
            ProviderSlot(
                name="gemini",
                base_url=GEMINI_OPENAI_BASE_URL,
                model="gemini-2.5-flash",
                provider=gem,
            )
        ]
    )

    fake_user = MagicMock(spec=User)
    fake_user.id = "00000000-0000-0000-0000-000000000001"
    fake_user.city = "Bengaluru"
    fake_user.diet_preference = "veg"
    fake_user.jain_friendly = False
    fake_user.allergen_preferences = []

    with SessionLocal() as db:
        result = await run_genie_turn(
            db,
            user=fake_user,
            history=[],
            user_message="show biryani restaurants in Bengaluru",
            provider=router,
        )

    assert result.is_fallback is True
    assert gem.calls == 1
    assert len(result.content) > 0


def test_w3_openrouter_free_exact_allowlist_and_defaults() -> None:
    """openrouter/free is allowed, paid models are blocked, and defaults match Workstream 3."""
    cfg = Settings(
        APP_ENV="production",
        GEMINI_API_KEY="gem-key",
        GROQ_API_KEY="groq-key",
        OPENROUTER_API_KEY="or-key",
    )
    assert cfg.gemini_model == "gemini-3.5-flash-lite"
    assert cfg.groq_model == "openai/gpt-oss-20b"
    assert cfg.groq_daily_budget == 100
    assert cfg.openrouter_model == "openrouter/free"

    router = get_zero_cost_provider_router(cfg)
    assert router is not None
    assert [s.name for s in router.slots] == ["gemini", "groq", "openrouter"]

    with pytest.raises(PaidProviderBlockedError):
        ZeroCostProviderRouter(
            slots=[
                ProviderSlot(
                    name="openrouter",
                    base_url=OPENROUTER_OPENAI_BASE_URL,
                    model="openrouter/auto",
                    provider=_StubProvider(LLMResponse(content="hi")),
                )
            ]
        )


@pytest.mark.asyncio
async def test_w3_http_429_retry_after_immediate_failover_and_5xx_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """HTTP 429 fails over immediately with Retry-After; 5xx preserves bounded retry."""
    import httpx

    from app.agent.providers.openai_compatible import OpenAICompatibleProvider

    calls_429 = 0
    calls_503 = 0

    class _MockAsyncClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _MockAsyncClient:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def post(self, url: str, **kwargs: Any) -> httpx.Response:
            nonlocal calls_429, calls_503
            model = kwargs["json"]["model"]
            if model == "model-429":
                calls_429 += 1
                return httpx.Response(
                    429,
                    headers={"Retry-After": "120"},
                    request=httpx.Request("POST", url),
                )
            calls_503 += 1
            return httpx.Response(503, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "AsyncClient", _MockAsyncClient)

    p429 = OpenAICompatibleProvider(
        base_url=GEMINI_OPENAI_BASE_URL,
        api_key="test-key",
        model="model-429",
        max_retries=1,
    )
    with pytest.raises(ProviderRateLimitError) as exc_info:
        await p429.generate_turn(messages=[LLMMessage(role="user", content="hi")], tools=[])
    assert calls_429 == 1  # Immediate failover, no same-provider retry on 429
    assert exc_info.value.retry_after_seconds == 120.0

    p503 = OpenAICompatibleProvider(
        base_url=GROQ_OPENAI_BASE_URL,
        api_key="test-key",
        model="model-503",
        max_retries=1,
    )
    with pytest.raises(ProviderUnavailableError):
        await p503.generate_turn(messages=[LLMMessage(role="user", content="hi")], tools=[])
    assert calls_503 == 2  # Bounded retry preserved on 5xx


@pytest.mark.asyncio
async def test_w3_router_retry_after_cooldown_and_recovery() -> None:
    """Router honors Retry-After cooldown and recovers once cooldown expires."""
    import time as _time

    gem = _StubProvider(ProviderRateLimitError("429", retry_after_seconds=0.05))
    groq = _StubProvider(LLMResponse(content="Fallback to groq"))
    router = ZeroCostProviderRouter(
        slots=[
            ProviderSlot(
                name="gemini",
                base_url=GEMINI_OPENAI_BASE_URL,
                model="gemini-3.5-flash-lite",
                provider=gem,
            ),
            ProviderSlot(
                name="groq",
                base_url=GROQ_OPENAI_BASE_URL,
                model="openai/gpt-oss-20b",
                provider=groq,
            ),
        ],
        cooldown_seconds=0.01,
    )
    msgs = [LLMMessage(role="user", content="hi")]
    r1 = await router.generate_turn(messages=msgs, tools=[])
    assert r1.content == "Fallback to groq"
    assert router.health["gemini"].in_cooldown() is True

    # Recover after cooldown expires
    router.health["gemini"].cooldown_until = _time.monotonic() - 0.1
    gem.outcome = LLMResponse(content="Gemini recovered")
    r2 = await router.generate_turn(messages=msgs, tools=[])
    assert r2.content == "Gemini recovered"
    assert router.health["gemini"].in_cooldown() is False
