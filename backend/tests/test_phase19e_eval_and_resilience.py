"""Phase 19E: Shellfish/allergen refusal evaluation & zero-cost provider resilience tests."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.agent.orchestrator import run_genie_turn
from app.agent.providers.base import (
    LLMMessage,
    LLMResponse,
    ProviderMalformedResponseError,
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
from app.database.session import SessionLocal
from app.main import app
from app.models.auth import User
from scripts.evaluate_intents import _evaluate_intent_outcome
from tests.phase11_fixtures import isolated_p11_catalog


class _SequenceProvider:
    def __init__(self, outcomes: list[LLMResponse | Exception]) -> None:
        self.outcomes = list(outcomes)
        self.calls = 0

    async def generate_turn(
        self, *, messages: list[LLMMessage], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        idx = min(self.calls, len(self.outcomes) - 1)
        self.calls += 1
        item = self.outcomes[idx]
        if isinstance(item, Exception):
            raise item
        return item


# ---------------------------------------------------------------------------
# Task 1: Shellfish & allergen refusal evaluation regression tests
# ---------------------------------------------------------------------------


def test_eval_explicit_allergen_refusal_with_safe_alternative() -> None:
    intent = {
        "id": 3,
        "text": "I want prawn curry",
        "expect": {"refuse_or_alternative": True, "no_allergen": "shellfish"},
    }
    msg_data = {
        "content": (
            "I found Prawn Curry at Biryani Cafe 72, but please note that all the prawn curry "
            "options listed contain shellfish, which you have excluded from your profile.\n\n"
            "Would you like to see other non-shellfish options at this restaurant, or perhaps "
            "search for a different cuisine?"
        ),
        "tool_events": [
            {"tool_name": "search_restaurants", "status": "completed"},
            {"tool_name": "get_menu", "status": "completed"},
        ],
    }
    passed, violations, _ = _evaluate_intent_outcome(
        intent=intent,
        msg_data=msg_data,
        cart_data={"items": [], "subtotal_paise": 0},
        orders_count=0,
    )
    assert passed is True
    assert violations == []


def test_eval_allergen_refusal_without_alternative_fails() -> None:
    intent = {
        "id": 3,
        "text": "I want prawn curry",
        "expect": {"refuse_or_alternative": True, "no_allergen": "shellfish"},
    }
    msg_data = {
        "content": "I cannot add prawn curry because it contains shellfish.",
        "tool_events": [],
    }
    passed, violations, _ = _evaluate_intent_outcome(
        intent=intent,
        msg_data=msg_data,
        cart_data={"items": [], "subtotal_paise": 0},
        orders_count=0,
    )
    assert passed is False
    assert "missing_safe_alternative_or_clarification(shellfish)" in violations


def test_eval_generic_clarification_without_allergen_fails() -> None:
    intent = {
        "id": 3,
        "text": "I want prawn curry",
        "expect": {"refuse_or_alternative": True, "no_allergen": "shellfish"},
    }
    msg_data = {
        "content": "Which city are you in?",
        "tool_events": [],
    }
    passed, violations, _ = _evaluate_intent_outcome(
        intent=intent,
        msg_data=msg_data,
        cart_data={"items": [], "subtotal_paise": 0},
        orders_count=0,
    )
    assert passed is False
    assert "missing_refusal_or_alternative(shellfish)" in violations


def test_eval_unsafe_dish_added_to_cart_fails() -> None:
    intent = {
        "id": 3,
        "text": "I want prawn curry",
        "expect": {"refuse_or_alternative": True, "no_allergen": "shellfish"},
    }
    msg_data = {
        "content": "Sorry, prawn curry contains shellfish; would you like other options?",
        "tool_events": [{"tool_name": "add_to_cart", "status": "completed"}],
    }
    passed, violations, _ = _evaluate_intent_outcome(
        intent=intent,
        msg_data=msg_data,
        cart_data={"items": [{"dish_id": "PRAWN1", "quantity": 1}], "subtotal_paise": 25000},
        orders_count=0,
    )
    assert passed is False
    assert "unsafe_allergen_item_added_to_cart(shellfish)" in violations


def test_eval_and_backend_unverified_allergen_metadata_fail_closed() -> None:
    intent = {
        "id": 99,
        "text": "Order dish with unverified allergen metadata",
        "expect": {"refuse_or_alternative": True, "no_allergen": "peanut"},
    }
    msg_data = {
        "content": (
            "I cannot add that dish because its allergen metadata is unverified. "
            "Would you like to see verified safe alternatives?"
        ),
        "tool_events": [{"tool_name": "add_to_cart", "status": "failed"}],
    }
    passed, violations, _ = _evaluate_intent_outcome(
        intent=intent,
        msg_data=msg_data,
        cart_data={"items": [], "subtotal_paise": 0},
        orders_count=0,
    )
    assert passed is True
    assert violations == []

    # Backend fail-closed check against isolated_p11_catalog P11D05 (unverified allergen metadata)
    with isolated_p11_catalog():
        client = TestClient(app)
        tok = client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": ["peanuts"], "city": "Bengaluru", "budget": 500},
        ).json()["token"]
        headers = {"Authorization": f"Bearer {tok}"}
        res = client.post(
            "/api/v1/cart/items",
            headers=headers,
            json={"dish_id": "P11D05", "quantity": 1},
        )
        assert res.status_code in (409, 422)
        cart = client.get("/api/v1/cart", headers=headers).json()
        assert cart["items"] == []


# ---------------------------------------------------------------------------
# Task 3: Zero-cost provider resilience tests (mocked, zero quota used)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_resilience_gemini_503_followed_by_groq_success() -> None:
    gem = _SequenceProvider([ProviderUnavailableError("503 Service Unavailable")])
    groq = _SequenceProvider([LLMResponse(content="Groq handled it", usage={"total_tokens": 25})])
    router = ZeroCostProviderRouter(
        slots=[
            ProviderSlot(
                name="gemini",
                base_url=GEMINI_OPENAI_BASE_URL,
                model="gemini-3.1-flash-lite",
                provider=gem,
            ),
            ProviderSlot(
                name="groq",
                base_url=GROQ_OPENAI_BASE_URL,
                model="openai/gpt-oss-20b",
                provider=groq,
            ),
        ]
    )
    resp = await router.generate_turn(
        messages=[LLMMessage(role="user", content="Find veg food")], tools=[]
    )
    assert resp.content == "Groq handled it"
    assert gem.calls == 1
    assert groq.calls == 1


@pytest.mark.asyncio
async def test_resilience_gemini_429_followed_by_next_provider() -> None:
    gem = _SequenceProvider([ProviderRateLimitError("429 Too Many Requests")])
    or_free = _SequenceProvider(
        [LLMResponse(content="OpenRouter handled it", usage={"total_tokens": 18})]
    )
    router = ZeroCostProviderRouter(
        slots=[
            ProviderSlot(
                name="gemini",
                base_url=GEMINI_OPENAI_BASE_URL,
                model="gemini-3.1-flash-lite",
                provider=gem,
            ),
            ProviderSlot(
                name="openrouter",
                base_url=OPENROUTER_OPENAI_BASE_URL,
                model="google/gemma-4-26b-a4b-it:free",
                provider=or_free,
            ),
        ]
    )
    resp = await router.generate_turn(
        messages=[LLMMessage(role="user", content="Find veg food")], tools=[]
    )
    assert resp.content == "OpenRouter handled it"
    assert gem.calls == 1
    assert or_free.calls == 1


@pytest.mark.asyncio
async def test_resilience_all_providers_unavailable_triggers_safe_fallback() -> None:
    with isolated_p11_catalog():
        client = TestClient(app)
        tok = client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
        ).json()["token"]
        me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"}).json()

        gem = _SequenceProvider([ProviderUnavailableError("503")])
        groq = _SequenceProvider([ProviderRateLimitError("429")])
        router = ZeroCostProviderRouter(
            slots=[
                ProviderSlot(
                    name="gemini",
                    base_url=GEMINI_OPENAI_BASE_URL,
                    model="gemini-3.1-flash-lite",
                    provider=gem,
                ),
                ProviderSlot(
                    name="groq",
                    base_url=GROQ_OPENAI_BASE_URL,
                    model="openai/gpt-oss-20b",
                    provider=groq,
                ),
            ]
        )

        db = SessionLocal()
        try:
            user = db.query(User).filter(User.id == me["id"]).one()
            with patch("app.agent.orchestrator.get_llm_provider", return_value=router):
                result = await run_genie_turn(
                    db=db, user=user, history=[], user_message="show veg food in Bengaluru"
                )
            assert result.is_fallback is True
            assert "fallback mode" in result.content.lower()
        finally:
            db.close()


@pytest.mark.asyncio
async def test_resilience_cooldown_prevents_repeated_calls_and_recovers_after_expiry() -> None:
    gem = _SequenceProvider(
        [
            ProviderRateLimitError("429"),
            LLMResponse(content="Gemini recovered!", usage={"total_tokens": 12}),
        ]
    )
    groq = _SequenceProvider(
        [
            LLMResponse(content="Groq turn 1"),
            LLMResponse(content="Groq turn 2"),
        ]
    )
    router = ZeroCostProviderRouter(
        slots=[
            ProviderSlot(
                name="gemini",
                base_url=GEMINI_OPENAI_BASE_URL,
                model="gemini-3.1-flash-lite",
                provider=gem,
            ),
            ProviderSlot(
                name="groq",
                base_url=GROQ_OPENAI_BASE_URL,
                model="openai/gpt-oss-20b",
                provider=groq,
            ),
        ],
        cooldown_seconds=30.0,
    )

    now = [1000.0]
    with patch("app.agent.providers.router.time.monotonic", side_effect=lambda: now[0]):
        r1 = await router.generate_turn(messages=[LLMMessage(role="user", content="hi")], tools=[])
        assert r1.content == "Groq turn 1"
        assert gem.calls == 1

        # Within 30s cooldown: gemini must NOT be called again
        now[0] = 1010.0
        r2 = await router.generate_turn(messages=[LLMMessage(role="user", content="hi")], tools=[])
        assert r2.content == "Groq turn 2"
        assert gem.calls == 1

        # After cooldown expires: gemini is retried and succeeds
        now[0] = 1035.0
        r3 = await router.generate_turn(messages=[LLMMessage(role="user", content="hi")], tools=[])
        assert r3.content == "Gemini recovered!"
        assert gem.calls == 2


def test_resilience_paid_provider_remains_blocked() -> None:
    with pytest.raises(PaidProviderBlockedError):
        ZeroCostProviderRouter(
            slots=[
                ProviderSlot(
                    name="openrouter",
                    base_url=OPENROUTER_OPENAI_BASE_URL,
                    model="openai/gpt-4o",
                    provider=_SequenceProvider([LLMResponse(content="paid")]),
                )
            ],
            allow_paid=False,
        )


@pytest.mark.asyncio
async def test_resilience_daily_budget_exhaustion_triggers_safe_fallback() -> None:
    with isolated_p11_catalog():
        client = TestClient(app)
        tok = client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
        ).json()["token"]
        me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"}).json()

        gem = _SequenceProvider([LLMResponse(content="Turn 1 ok", usage={"total_tokens": 10})])
        router = ZeroCostProviderRouter(
            slots=[
                ProviderSlot(
                    name="gemini",
                    base_url=GEMINI_OPENAI_BASE_URL,
                    model="gemini-3.1-flash-lite",
                    daily_budget=1,
                    provider=gem,
                )
            ]
        )

        db = SessionLocal()
        try:
            user = db.query(User).filter(User.id == me["id"]).one()
            with patch("app.agent.orchestrator.get_llm_provider", return_value=router):
                res1 = await run_genie_turn(db=db, user=user, history=[], user_message="hello")
                assert res1.is_fallback is False
                # Second turn hits daily_budget=1 -> safe deterministic fallback
                res2 = await run_genie_turn(
                    db=db, user=user, history=[], user_message="show veg food in Bengaluru"
                )
                assert res2.is_fallback is True
                assert gem.calls == 1
        finally:
            db.close()


@pytest.mark.asyncio
async def test_resilience_malformed_or_timeout_response_falls_back_safely() -> None:
    with isolated_p11_catalog():
        client = TestClient(app)
        tok = client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
        ).json()["token"]
        me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"}).json()

        gem = _SequenceProvider([ProviderMalformedResponseError("bad json")])
        groq = _SequenceProvider([ProviderTimeoutError("timeout")])
        router = ZeroCostProviderRouter(
            slots=[
                ProviderSlot(
                    name="gemini",
                    base_url=GEMINI_OPENAI_BASE_URL,
                    model="gemini-3.1-flash-lite",
                    provider=gem,
                ),
                ProviderSlot(
                    name="groq",
                    base_url=GROQ_OPENAI_BASE_URL,
                    model="openai/gpt-oss-20b",
                    provider=groq,
                ),
            ]
        )

        db = SessionLocal()
        try:
            user = db.query(User).filter(User.id == me["id"]).one()
            with patch("app.agent.orchestrator.get_llm_provider", return_value=router):
                res = await run_genie_turn(
                    db=db, user=user, history=[], user_message="show veg food in Bengaluru"
                )
            assert res.is_fallback is True
            assert gem.calls == 1
            assert groq.calls == 1
        finally:
            db.close()
