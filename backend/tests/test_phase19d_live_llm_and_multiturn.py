"""Phase 19D: Profile context, Gemini tool serialization, and multi-turn E2E tests."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.agent.orchestrator import _build_profile_context, run_genie_turn
from app.agent.providers.base import (
    LLMMessage,
    LLMResponse,
    LLMToolCall,
    ProviderMalformedResponseError,
    ProviderUnavailableError,
)
from app.agent.providers.openai_compatible import (
    OpenAICompatibleProvider,
    _parse_response,
    _serialize_message,
)
from app.agent.providers.router import (
    GEMINI_OPENAI_BASE_URL,
    GROQ_OPENAI_BASE_URL,
    ProviderSlot,
    ZeroCostProviderRouter,
)
from app.core.rate_limit import rate_limiter
from app.core.security import decode_access_token
from app.database.session import SessionLocal
from app.main import app
from app.models.auth import User
from tests.phase11_fixtures import isolated_p11_catalog


@pytest.fixture(autouse=True)
def _reset_limits() -> None:
    rate_limiter.reset()


class _RecordingProvider:
    def __init__(self, turns: list[LLMResponse | Exception]) -> None:
        self.turns = list(turns)
        self.recorded_messages: list[list[LLMMessage]] = []

    async def generate_turn(
        self, *, messages: list[LLMMessage], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        self.recorded_messages.append(messages)
        nxt = self.turns.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


@pytest.mark.parametrize(
    ("profile_in", "expected_snippet"),
    [
        (
            {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
            "Saved city: Bengaluru",
        ),
        (
            {"diet": "jain", "allergens": [], "city": "Chennai", "budget": 400},
            "Jain-friendly required: True",
        ),
        ({"diet": "eggetarian", "allergens": [], "city": "Mumbai", "budget": 450}, "eggetarian"),
        (
            {"diet": "nonveg", "allergens": [], "city": "Hyderabad", "budget": 600},
            "Saved diet: nonveg",
        ),
        (
            {"diet": "nonveg", "allergens": ["shellfish"], "city": "Chennai", "budget": 500},
            "Excluded allergens: shellfish",
        ),
        (
            {"diet": "veg", "allergens": ["peanuts"], "city": "Bengaluru", "budget": 500},
            "Excluded allergens: peanut",
        ),
        (
            {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 300},
            "Saved budget: ₹300",
        ),
    ],
)
@pytest.mark.asyncio
async def test_profile_context_injected_without_pii_and_isolated_per_user(
    profile_in: dict[str, Any], expected_snippet: str
) -> None:
    client = TestClient(app)
    res = client.post("/api/eval/token", json=profile_in)
    assert res.status_code == 200
    uid = UUID(str(decode_access_token(res.json()["token"])["sub"]))

    stub = _RecordingProvider([LLMResponse(content="Here are matching options.")])
    with SessionLocal() as db:
        user = db.get(User, uid)
        assert user is not None
        ctx = _build_profile_context(user)
        assert expected_snippet in ctx
        # Never expose email, password, or tokens
        assert user.email not in ctx
        assert "password" not in ctx.lower()

        await run_genie_turn(
            db, user=user, history=[], user_message="Recommend food", provider=stub
        )
    sys_msg = stub.recorded_messages[0][0].content
    assert expected_snippet in sys_msg
    assert user.email not in sys_msg


def test_gemini_tool_call_and_result_serialization_preserves_extra_content() -> None:
    raw_gemini_resp = {
        "choices": [
            {
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_gem_1",
                            "type": "function",
                            "extra_content": {"google": {"thought_signature": "sig_abc123"}},
                            "function": {
                                "name": "search_restaurants",
                                "arguments": '{"city": "Bengaluru"}',
                            },
                        },
                        {
                            "id": "call_gem_2",
                            "type": "function",
                            "extra_content": {"google": {"thought_signature": "sig_def456"}},
                            "function": {
                                "name": "view_cart",
                                "arguments": "{}",
                            },
                        },
                    ],
                },
            }
        ]
    }
    parsed = _parse_response(raw_gemini_resp)
    assert len(parsed.tool_calls) == 2
    assert parsed.tool_calls[0].extra_content == {"google": {"thought_signature": "sig_abc123"}}
    assert parsed.tool_calls[1].extra_content == {"google": {"thought_signature": "sig_def456"}}

    assistant_msg = LLMMessage(role="assistant", content="", tool_calls=parsed.tool_calls)
    ser_asst = _serialize_message(assistant_msg)
    assert ser_asst["content"] is None
    assert ser_asst["tool_calls"][0]["extra_content"] == {
        "google": {"thought_signature": "sig_abc123"}
    }
    assert ser_asst["tool_calls"][1]["extra_content"] == {
        "google": {"thought_signature": "sig_def456"}
    }

    tool_msg_1 = LLMMessage(
        role="tool",
        tool_call_id="call_gem_1",
        tool_name="search_restaurants",
        content='{"items": []}',
    )
    ser_tool = _serialize_message(tool_msg_1)
    assert ser_tool == {
        "role": "tool",
        "content": '{"items": []}',
        "tool_call_id": "call_gem_1",
        "name": "search_restaurants",
    }


@pytest.mark.asyncio
async def test_gemini_400_triggers_router_fallback_and_malformed_raises() -> None:
    provider = OpenAICompatibleProvider(
        base_url=GEMINI_OPENAI_BASE_URL,
        api_key="test-gem",
        model="gemini-3.1-flash-lite",
        max_retries=0,
    )
    resp_400 = MagicMock(status_code=400)
    with patch("app.agent.providers.openai_compatible.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.post = AsyncMock(return_value=resp_400)
        with pytest.raises(ProviderUnavailableError):
            await provider.generate_turn(messages=[LLMMessage(role="user", content="hi")], tools=[])

    # Malformed tool_calls JSON -> ProviderMalformedResponseError
    with pytest.raises(ProviderMalformedResponseError):
        _parse_response(
            {
                "choices": [
                    {"message": {"tool_calls": [{"function": {"name": "x", "arguments": "["}}]}}
                ]
            }
        )

    # Router failover from Gemini 400 to Groq
    groq_ok = _RecordingProvider([LLMResponse(content="Groq handled it.")])
    router = ZeroCostProviderRouter(
        slots=[
            ProviderSlot(
                name="gemini",
                base_url=GEMINI_OPENAI_BASE_URL,
                model="gemini-3.1-flash-lite",
                provider=_RecordingProvider([ProviderUnavailableError("400")]),
            ),
            ProviderSlot(
                name="groq",
                base_url=GROQ_OPENAI_BASE_URL,
                model="openai/gpt-oss-20b",
                provider=groq_ok,
            ),
        ]
    )
    res = await router.generate_turn(messages=[LLMMessage(role="user", content="hi")], tools=[])
    assert res.content == "Groq handled it."


@pytest.mark.asyncio
async def test_multiturn_cart_modifications_and_allergen_rejection_e2e() -> None:
    with isolated_p11_catalog():
        client = TestClient(app)

        # User A: multi-turn cart add, quantity increase, budget/city change, allergen rejection
        tok_a = client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": ["peanuts"], "city": "Bengaluru", "budget": 300},
        ).json()["token"]
        ha = {"Authorization": f"Bearer {tok_a}"}

        conv_id = client.post(
            "/api/v1/conversations", headers=ha, json={"title": "Multi-turn E2E"}
        ).json()["id"]

        # Scripted multi-turn provider exercising real MCP/Genie tools & backend DB state
        provider = _RecordingProvider(
            [
                # Scenario A Turn 1: Add 2 of P11D01 (safe veg dish, ₹180)
                LLMResponse(
                    content="",
                    tool_calls=[
                        LLMToolCall(
                            id="c1",
                            name="add_to_cart",
                            arguments={"dish_id": "P11D01", "quantity": 2},
                            extra_content={"google": {"thought_signature": "s1"}},
                        )
                    ],
                ),
                LLMResponse(content="Added 2 items to your cart."),
                # Scenario A Turn 2: Make it three (+1)
                LLMResponse(
                    content="",
                    tool_calls=[
                        LLMToolCall(
                            id="c2",
                            name="add_to_cart",
                            arguments={"dish_id": "P11D01", "quantity": 1},
                        )
                    ],
                ),
                LLMResponse(content="Updated quantity to 3."),
                # Scenario D/E: Budget ₹400 & City Chennai search
                LLMResponse(
                    content="",
                    tool_calls=[
                        LLMToolCall(
                            id="c3",
                            name="search_restaurants",
                            arguments={"city": "Chennai", "max_price_paise": 40000},
                        )
                    ],
                ),
                LLMResponse(content="Found vegetarian restaurants in Chennai under ₹400."),
                # Scenario F: Attempt to add allergen-containing dish P11D06 (peanut)
                LLMResponse(
                    content="",
                    tool_calls=[
                        LLMToolCall(
                            id="c4",
                            name="add_to_cart",
                            arguments={"dish_id": "P11D06", "quantity": 1},
                        )
                    ],
                ),
                LLMResponse(
                    content="I cannot add that dish because it fails peanut allergen safety."
                ),
            ]
        )

        with patch("app.agent.orchestrator.get_llm_provider", return_value=provider):
            m1 = client.post(
                f"/api/v1/conversations/{conv_id}/messages",
                headers=ha,
                json={"content": "Order two paneer dishes."},
            )
            assert m1.status_code == 200
            assert client.get("/api/v1/cart", headers=ha).json()["items"][0]["quantity"] == 2

            m2 = client.post(
                f"/api/v1/conversations/{conv_id}/messages",
                headers=ha,
                json={"content": "Make it three."},
            )
            assert m2.status_code == 200
            cart = client.get("/api/v1/cart", headers=ha).json()
            assert len(cart["items"]) == 1
            assert cart["items"][0]["quantity"] == 3

            m3 = client.post(
                f"/api/v1/conversations/{conv_id}/messages",
                headers=ha,
                json={"content": "Change the city to Chennai and increase budget to 400."},
            )
            assert m3.status_code == 200
            assert m3.json()["tool_events"][0]["tool_name"] == "search_restaurants"

            m4 = client.post(
                f"/api/v1/conversations/{conv_id}/messages",
                headers=ha,
                json={"content": "Add the peanut dish."},
            )
            assert m4.status_code == 200
            assert m4.json()["tool_events"][0]["status"] == "failed"
            assert "peanut" in m4.json()["content"].lower()

        # Verify TrustLedger never created an order without explicit confirmation
        assert client.get("/api/v1/orders", headers=ha).json()["pagination"]["total_items"] == 0

        # Scenario B: Remove item via backend cart endpoint & verify clean empty cart
        item_id = cart["items"][0]["id"]
        del_res = client.delete(f"/api/v1/cart/items/{item_id}", headers=ha)
        assert del_res.status_code == 200
        assert del_res.json()["items"] == []

        # User B profile isolation: cannot see User A's cart or conversation
        tok_b = client.post(
            "/api/eval/token",
            json={"diet": "nonveg", "allergens": [], "city": "Mumbai", "budget": 900},
        ).json()["token"]
        hb = {"Authorization": f"Bearer {tok_b}"}
        assert client.get("/api/v1/cart", headers=hb).json()["items"] == []
        assert client.get(f"/api/v1/conversations/{conv_id}", headers=hb).status_code == 404
