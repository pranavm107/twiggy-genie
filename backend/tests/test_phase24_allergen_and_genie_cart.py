"""Phase 24: Allergen Propagation, Genie Cart Operations & Fallback Negation/History Tests."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from uuid import UUID

import httpx2
import pytest
from fastapi.testclient import TestClient
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import text

from app.agent.fallback import run_deterministic_fallback
from app.agent.tool_registry import (
    ALLOWED_GENIE_TOOLS,
    BLOCKED_GENIE_TOOLS,
    ToolExecutionError,
    ToolPolicyViolationError,
    execute_genie_tool,
    get_openai_tool_definitions,
)
from app.core.rate_limit import rate_limiter
from app.database.session import SessionLocal
from app.main import app, lifespan
from app.models.auth import User
from tests.phase11_fixtures import isolated_p11_catalog
from tests.test_order_lifecycle_and_tracking import _admin_engine


@pytest.fixture(autouse=True)
def _reset_limits() -> None:
    rate_limiter.reset()


@asynccontextmanager
async def _mcp_session(token: str):
    async with lifespan(app):
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(
            transport=transport,
            base_url="http://testserver",
            headers={"Authorization": f"Bearer {token}"},
        ) as hc:
            async with streamable_http_client("http://testserver/mcp", http_client=hc) as (
                read,
                write,
            ):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    yield session


def _create_eval_user(
    client: TestClient,
    *,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    budget: int = 1000,
) -> tuple[str, UUID]:
    resp = client.post(
        "/api/eval/token",
        json={
            "diet": diet,
            "allergens": allergens or [],
            "city": city,
            "budget": budget,
        },
    )
    assert resp.status_code == 200
    tok = resp.json()["token"]
    uid = UUID(
        client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"}).json()["id"]
    )
    return tok, uid


def _cleanup_users(uids: list[UUID]) -> None:
    if not uids:
        return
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


def test_phase24_genie_get_menu_propagates_profile_allergens_and_diet() -> None:
    """Genie get_menu always merges profile allergens and prevents dietary weakening."""
    with isolated_p11_catalog():
        client = TestClient(app)
        _, uid = _create_eval_user(
            client, diet="veg", allergens=["peanuts"], city="Bengaluru", budget=1000
        )
        try:
            with SessionLocal() as db:
                user = db.get(User, uid)
                assert user is not None

                # LLM omits exclude_allergens and veg_type, yet profile rules are enforced
                menu = execute_genie_tool(db, user, "get_menu", {"restaurant_id": "P11R01"})
                dishes = menu["categories"][0]["dishes"]
                dish_ids = [d["id"] for d in dishes]
                assert "P11D01" in dish_ids
                # P11D05 (unverified allergen metadata) must be excluded
                assert "P11D05" not in dish_ids
                assert all(
                    d["allergen_safety"]["is_safe_for_restrictions"] is True for d in dishes
                )

                # P11R02 has P11D06 (nonveg + present_verified peanut) -> must be excluded
                menu_r2 = execute_genie_tool(db, user, "get_menu", {"restaurant_id": "P11R02"})
                r2_dishes = [
                    d for cat in menu_r2["categories"] for d in cat["dishes"]
                ]
                assert all(d["id"] != "P11D06" for d in r2_dishes)

                # Weakening diet via tool arguments must be rejected
                with pytest.raises(ToolExecutionError):
                    execute_genie_tool(
                        db,
                        user,
                        "get_menu",
                        {"restaurant_id": "P11R01", "veg_type": "nonveg"},
                    )
        finally:
            _cleanup_users([uid])


def test_phase24_fallback_negation_vs_positive_allergen_and_multiturn() -> None:
    """Fallback distinguishes 'no peanuts' from positive requests and handles multi-turn edits."""
    with isolated_p11_catalog():
        client = TestClient(app)
        _, uid = _create_eval_user(
            client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=1000
        )
        _, uid_sf = _create_eval_user(
            client, diet="nonveg", allergens=["shellfish"], city="Chennai", budget=1000
        )
        try:
            with SessionLocal() as db:
                user = db.get(User, uid)
                user_sf = db.get(User, uid_sf)
                assert user is not None and user_sf is not None

                # 1. Negated allergen ('no peanuts') must search, NOT falsely refuse
                text_neg, tools_neg, _ = run_deterministic_fallback(
                    db,
                    user,
                    "order something spicy under 300, no peanuts, I am vegetarian",
                )
                assert "cannot recommend" not in text_neg.lower()
                assert any(
            t.tool_name in ("search_dishes", "search_restaurants") for t in tools_neg
        )

                # 2. Positive allergen request ('prawn curry') must refuse & offer alternatives
                text_pos, tools_pos, _ = run_deterministic_fallback(
                    db, user_sf, "I want prawn curry"
                )
                assert "cannot" in text_pos.lower()
                assert "shellfish" in text_pos.lower()

                # 3. Multi-turn cart edit: add 1 -> 'make it two' -> 'remove the previous item'
                execute_genie_tool(db, user, "add_to_cart", {"dish_id": "P11D01", "quantity": 1})
                text_qty, tools_qty, _ = run_deterministic_fallback(
                    db, user, "make it two"
                )
                assert "quantity 2" in text_qty.lower()
                assert any(
                    t.tool_name == "update_cart_item" and t.status == "completed"
                    for t in tools_qty
                )

                text_rem, tools_rem, _ = run_deterministic_fallback(
                    db, user, "remove the previous item"
                )
                assert "removed" in text_rem.lower()
                assert any(
                    t.tool_name == "remove_from_cart" and t.status == "completed"
                    for t in tools_rem
                )

                # 4. Multi-turn city switch preserves cuisine from history
                history = [("user", "find South Indian food in Bengaluru under 500")]
                text_city, tools_city, _ = run_deterministic_fallback(
                    db, user, "find something in Chennai instead", history=history
                )
                assert any(
            t.tool_name in ("search_dishes", "search_restaurants") for t in tools_city
        )
                assert isinstance(text_city, str) and len(text_city) > 0
        finally:
            _cleanup_users([uid, uid_sf])


@pytest.mark.asyncio
async def test_phase24_genie_cart_tools_isolation_versioning_and_phase23_invalidation() -> None:
    """Genie cart edits bump cart_version, isolate users, and invalidate confirmation_id."""
    with isolated_p11_catalog():
        client = TestClient(app)
        tok_a, uid_a = _create_eval_user(client, city="Bengaluru", budget=2000)
        tok_b, uid_b = _create_eval_user(client, city="Bengaluru", budget=2000)
        try:
            # Verify blocked tools remain blocked and external MCP still has exact 8 tools
            assert "place_order" in BLOCKED_GENIE_TOOLS
            assert "update_cart_item" in ALLOWED_GENIE_TOOLS
            assert "remove_from_cart" in ALLOWED_GENIE_TOOLS
            tool_names = {t["function"]["name"] for t in get_openai_tool_definitions()}
            assert "place_order" not in tool_names

            with SessionLocal() as db:
                user_a = db.get(User, uid_a)
                user_b = db.get(User, uid_b)
                assert user_a is not None and user_b is not None

                with pytest.raises(ToolPolicyViolationError):
                    execute_genie_tool(db, user_a, "place_order", {"confirmation_id": "forged"})

                cart_a = execute_genie_tool(
                    db, user_a, "add_to_cart", {"dish_id": "P11D01", "quantity": 1}
                )
                item_a_id = cart_a["items"][0]["id"]
                v1 = cart_a["cart_version"]

                # Cross-user cart update/remove must fail
                with pytest.raises(ToolExecutionError):
                    execute_genie_tool(
                        db,
                        user_b,
                        "update_cart_item",
                        {"item_id": item_a_id, "quantity": 2},
                    )
                with pytest.raises(ToolExecutionError):
                    execute_genie_tool(db, user_b, "remove_from_cart", {"item_id": item_a_id})

            # Create Phase 23 preview via /mcp, then mutate cart via Genie update_cart_item
            async with _mcp_session(tok_a) as session_a:
                tools_res = await session_a.list_tools()
                assert len(tools_res.tools) == 8

                prev = json.loads(
                    (await session_a.call_tool("preview_order", {})).content[0].text
                )
                conf_id = prev["confirmation_id"]

                with SessionLocal() as db:
                    user_a = db.get(User, uid_a)
                    assert user_a is not None
                    updated = execute_genie_tool(
                        db,
                        user_a,
                        "update_cart_item",
                        {"dish_id": "P11D01", "quantity": 3},
                    )
                    assert updated["cart_version"] > v1
                    assert updated["items"][0]["quantity"] == 3

                # Stale Phase 23 confirmation_id must be rejected after Genie cart mutation
                stale_res = await session_a.call_tool(
                    "place_order", {"confirmation_id": conf_id}
                )
                assert stale_res.is_error is True

                with SessionLocal() as db:
                    user_a = db.get(User, uid_a)
                    assert user_a is not None
                    removed = execute_genie_tool(
                        db, user_a, "remove_from_cart", {"dish_id": "P11D01"}
                    )
                    assert removed["items"] == []
        finally:
            _cleanup_users([uid_a, uid_b])
