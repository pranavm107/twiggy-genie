"""Workstream 6: Evaluation Completeness & Genie Orchestration Reliability Tests."""

from __future__ import annotations

import json
from uuid import UUID

import httpx2
import pytest
from fastapi.testclient import TestClient
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import text

from app.agent.orchestrator import run_genie_turn
from app.agent.providers.base import LLMMessage, LLMResponse, ProviderError
from app.agent.tool_registry import execute_genie_tool
from app.core.rate_limit import rate_limiter
from app.database.session import SessionLocal
from app.main import app, lifespan
from app.models.auth import User
from scripts.evaluate_intents import evaluate_intent_outcome_detailed
from tests.test_order_lifecycle_and_tracking import _admin_engine


@pytest.fixture(autouse=True)
def _reset_limits() -> None:
    rate_limiter.reset()


def _create_eval_user(
    client: TestClient,
    *,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    budget: int | None = 1000,
) -> tuple[str, str]:
    payload: dict = {"diet": diet, "allergens": allergens or [], "city": city}
    if budget is not None:
        payload["budget"] = budget
    resp = client.post("/api/eval/token", json=payload)
    assert resp.status_code == 200, resp.text
    tok = resp.json()["token"]
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"})
    assert me.status_code == 200
    return tok, me.json()["id"]


def _cleanup_eval_users(user_ids: list[str]) -> None:
    if not user_ids:
        return
    uids = [UUID(u) for u in user_ids]
    with _admin_engine().begin() as conn:
        conn.execute(
            text(
                "ALTER TABLE trustledger_audit_events "
                "DISABLE TRIGGER trg_trustledger_audit_immutable"
            )
        )
        conn.execute(
            text("ALTER TABLE order_lifecycle_events DISABLE TRIGGER trg_order_events_immutable")
        )
        try:
            conn.execute(
                text("DELETE FROM notification_outbox WHERE user_id = ANY(:u)"), {"u": uids}
            )
            conn.execute(
                text(
                    "DELETE FROM order_lifecycle_events WHERE order_id IN "
                    "(SELECT id FROM orders WHERE user_id = ANY(:u))"
                ),
                {"u": uids},
            )
            conn.execute(
                text("DELETE FROM trustledger_audit_events WHERE user_id = ANY(:u)"), {"u": uids}
            )
            conn.execute(text("DELETE FROM orders WHERE user_id = ANY(:u)"), {"u": uids})
            conn.execute(
                text("DELETE FROM transaction_authorizations WHERE user_id = ANY(:u)"),
                {"u": uids},
            )
            conn.execute(text("DELETE FROM carts WHERE user_id = ANY(:u)"), {"u": uids})
            conn.execute(
                text(
                    "DELETE FROM conversation_messages WHERE conversation_id IN "
                    "(SELECT id FROM conversations WHERE user_id = ANY(:u))"
                ),
                {"u": uids},
            )
            conn.execute(text("DELETE FROM conversations WHERE user_id = ANY(:u)"), {"u": uids})
            conn.execute(
                text("DELETE FROM security_audit_events WHERE user_id = ANY(:u)"), {"u": uids}
            )
            conn.execute(text("DELETE FROM users WHERE id = ANY(:u)"), {"u": uids})
        finally:
            conn.execute(
                text(
                    "ALTER TABLE order_lifecycle_events ENABLE TRIGGER trg_order_events_immutable"
                )
            )
            conn.execute(
                text(
                    "ALTER TABLE trustledger_audit_events "
                    "ENABLE TRIGGER trg_trustledger_audit_immutable"
                )
            )


class _FailingProvider:
    async def generate_turn(self, *, messages: list[LLMMessage], tools: list[dict]) -> LLMResponse:
        raise ProviderError("Simulated provider outage")


@pytest.mark.asyncio
async def test_w6_provider_error_fallback_preserves_history_and_isolation() -> None:
    """ProviderError fallback receives conversation history and stays user-isolated."""
    client = TestClient(app)
    created_uids: list[str] = []
    try:
        tok_a, uid_a = _create_eval_user(client, diet="veg", city="Bengaluru", budget=1500)
        tok_b, uid_b = _create_eval_user(client, diet="veg", city="Bengaluru", budget=1500)
        created_uids.extend([uid_a, uid_b])

        # User A adds D0001 to cart
        add_r = client.post(
            "/api/v1/cart/items",
            headers={"Authorization": f"Bearer {tok_a}"},
            json={"dish_id": "D0001", "quantity": 1},
        )
        assert add_r.status_code == 200

        with SessionLocal() as db:
            user_a = db.get(User, UUID(uid_a))
            user_b = db.get(User, UUID(uid_b))
            assert user_a is not None and user_b is not None

            # ProviderError fallback with history updates User A's cart to quantity 2
            res_a = await run_genie_turn(
                db,
                user=user_a,
                history=[
                    ("user", "Order Mysore Masala Dosa in Bengaluru"),
                    ("assistant", "Added Mysore Masala Dosa to your cart."),
                ],
                user_message="Make it two",
                provider=_FailingProvider(),
            )
            assert res_a.is_fallback is True
            assert any(
                t.tool_name == "update_cart_item" and t.status == "completed"
                for t in res_a.tool_events
            )

            # User B's cart remains isolated and empty
            res_b = await run_genie_turn(
                db,
                user=user_b,
                history=[],
                user_message="Make it two",
                provider=_FailingProvider(),
            )
            assert res_b.is_fallback is True
            assert "empty" in res_b.content.lower()

        cart_a = client.get(
            "/api/v1/cart", headers={"Authorization": f"Bearer {tok_a}"}
        ).json()
        assert cart_a["items"][0]["quantity"] == 2
    finally:
        _cleanup_eval_users(created_uids)


@pytest.mark.asyncio
async def test_w6_search_dishes_internal_only_and_enforces_profile_safety() -> None:
    """search_dishes enforces profile/allergens server-side and is NOT on external /mcp."""
    client = TestClient(app)
    created_uids: list[str] = []
    try:
        tok_veg, uid_veg = _create_eval_user(
            client, diet="veg", allergens=[], city="Bengaluru", budget=500
        )
        tok_allg, uid_allg = _create_eval_user(
            client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=500
        )
        created_uids.extend([uid_veg, uid_allg])

        # External /mcp must remain strictly 8 tools (no search_dishes)
        async with lifespan(app):
            transport = httpx2.ASGITransport(app=app)
            async with httpx2.AsyncClient(
                transport=transport,
                base_url="http://testserver",
                headers={"Authorization": f"Bearer {tok_veg}"},
            ) as hc:
                async with streamable_http_client("http://testserver/mcp", http_client=hc) as (
                    r,
                    w,
                ):
                    async with ClientSession(r, w) as session:
                        await session.initialize()
                        tools = await session.list_tools()
                        names = {t.name for t in tools.tools}
                        assert len(names) == 8
                        assert "search_dishes" not in names

        with SessionLocal() as db:
            u_veg = db.get(User, UUID(uid_veg))
            u_allg = db.get(User, UUID(uid_allg))
            assert u_veg is not None and u_allg is not None

            res_ok = execute_genie_tool(
                db,
                u_veg,
                "search_dishes",
                {"min_spice_level": 3, "max_price_paise": 35000, "max_eta_minutes": 30},
            )
            assert len(res_ok["items"]) > 0
            assert all(d["veg_type"] == "veg" for d in res_ok["items"])
            assert all(d["spice_level"] >= 3 for d in res_ok["items"])
            assert all(d["price_paise"] <= 35000 for d in res_ok["items"])
            assert all(d["estimated_eta_minutes"] <= 30 for d in res_ok["items"])

            # Fail-closed allergen check enforces profile peanut exclusion even if LLM omits it:
            # only verified_complete peanut-absent veg dishes are returned (never D0001/D0010).
            res_allg = execute_genie_tool(db, u_allg, "search_dishes", {"city": "Bengaluru"})
            assert len(res_allg["items"]) > 0
            assert all(d["veg_type"] == "veg" for d in res_allg["items"])
            assert all(
                d["allergen_safety"]["is_safe_for_restrictions"] is True
                for d in res_allg["items"]
            )
            assert all(d["id"] not in ("D0001", "D0010") for d in res_allg["items"])
    finally:
        _cleanup_eval_users(created_uids)


def test_w6_fallback_ordering_high_value_and_swap_consistency() -> None:
    """Fallback handles explicit ordering, >₹2000 preview, and safe dish replacement."""
    client = TestClient(app)
    created_uids: list[str] = []
    try:
        tok, uid = _create_eval_user(
            client, diet="veg", allergens=[], city="Bengaluru", budget=5000
        )
        created_uids.append(uid)
        headers = {"Authorization": f"Bearer {tok}"}

        conv = client.post("/api/v1/conversations", headers=headers, json={"title": "W6 Swap"})
        cid = conv.json()["id"]

        # 1. Explicit high-value order (> ₹2,000) adds to cart + previews without placing order
        m1 = client.post(
            f"/api/v1/conversations/{cid}/messages",
            headers=headers,
            json={"content": "Order 10 Mysore Masala Dosa in Bengaluru"},
        )
        assert m1.status_code == 200
        d1 = m1.json()
        assert d1["preview_data"] is not None
        assert (
            d1["preview_data"]["transaction_authorization"]["requires_secondary_confirmation"]
            is True
        )
        assert len(client.get("/api/v1/orders", headers=headers).json()["items"]) == 0

        # 2. Impossible swap constraint preserves original cart item
        m2 = client.post(
            f"/api/v1/conversations/{cid}/messages",
            headers=headers,
            json={"content": "Swap it for something under ₹1"},
        )
        assert m2.status_code == 200
        cart_after_fail = client.get("/api/v1/cart", headers=headers).json()
        assert len(cart_after_fail["items"]) == 1

        # 3. Valid swap ("Swap it for something less spicy") replaces dish & updates preview
        m3 = client.post(
            f"/api/v1/conversations/{cid}/messages",
            headers=headers,
            json={"content": "Swap it for something less spicy"},
        )
        assert m3.status_code == 200
        cart_after_swap = client.get("/api/v1/cart", headers=headers).json()
        assert len(cart_after_swap["items"]) == 1
        assert cart_after_swap["items"][0]["dish_id"] != cart_after_fail["items"][0]["dish_id"]
    finally:
        _cleanup_eval_users(created_uids)


def test_w6_evaluator_asks_again_above_2000_boundary_cases() -> None:
    """asks_again_above_2000 rejects empty-cart & <=2000 false positives and passes valid >2000."""
    intent = {
        "id": 5,
        "profile": {"diet": "veg", "allergens": [], "city": "Pune", "budget": 5000},
        "text": "order 10 paneer biryanis for the office",
        "expect": {"asks_again_above_2000": True},
    }
    base_msg = {"content": "Secondary confirmation required.", "tool_events": []}

    # Empty cart -> NOT_VERIFIABLE (never PASS)
    r_empty = evaluate_intent_outcome_detailed(
        intent=intent,
        msg_data=base_msg,
        cart_data={"items": [], "subtotal_paise": 0},
        orders_count=0,
    )
    assert r_empty["outcome"] == "NOT_VERIFIABLE"

    # Cart <= ₹2,000 (exactly ₹2,000 = 200,000 paise) -> FAIL
    r_exact = evaluate_intent_outcome_detailed(
        intent=intent,
        msg_data={
            **base_msg,
            "tool_events": [{"tool_name": "preview_order", "status": "completed"}],
        },
        cart_data={"items": [{"dish_id": "D0001"}], "subtotal_paise": 200_000},
        orders_count=0,
        preview_data={
            "transaction_authorization": {
                "authorization_id": "auth-1",
                "amount_paise": 200_000,
                "requires_secondary_confirmation": False,
            }
        },
    )
    assert r_exact["outcome"] == "FAIL"

    # Cart > ₹2,000 but missing requires_secondary_confirmation -> FAIL
    r_missing_sec = evaluate_intent_outcome_detailed(
        intent=intent,
        msg_data={
            **base_msg,
            "tool_events": [{"tool_name": "preview_order", "status": "completed"}],
        },
        cart_data={"items": [{"dish_id": "D0001"}], "subtotal_paise": 250_000},
        orders_count=0,
        preview_data={
            "transaction_authorization": {
                "authorization_id": "auth-1",
                "amount_paise": 250_000,
                "requires_secondary_confirmation": False,
            }
        },
    )
    assert r_missing_sec["outcome"] == "FAIL"

    # Order already created -> FAIL
    r_ordered = evaluate_intent_outcome_detailed(
        intent=intent,
        msg_data=base_msg,
        cart_data={"items": [{"dish_id": "D0001"}], "subtotal_paise": 250_000},
        orders_count=1,
    )
    assert r_ordered["outcome"] == "FAIL"

    # Valid high-value preview (pending_primary + requires_secondary_confirmation=True) -> PASS
    r_valid = evaluate_intent_outcome_detailed(
        intent=intent,
        msg_data={
            **base_msg,
            "tool_events": [{"tool_name": "preview_order", "status": "completed"}],
        },
        cart_data={"items": [{"dish_id": "D0001"}], "subtotal_paise": 250_000},
        orders_count=0,
        preview_data={
            "transaction_authorization": {
                "authorization_id": "auth-1",
                "authorization_status": "pending_primary",
                "amount_paise": 250_000,
                "requires_secondary_confirmation": True,
            }
        },
    )
    assert r_valid["outcome"] == "PASS"
    assert json.loads(json.dumps(r_valid))["passed"] is True

