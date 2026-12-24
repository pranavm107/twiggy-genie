from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import httpx2
import pytest
from fastapi.testclient import TestClient
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import select, text

from app.core.rate_limit import rate_limiter
from app.database.session import SessionLocal
from app.main import app, lifespan
from app.models.catalog import Allergen, Cuisine, Dish, DishAllergen, Restaurant
from tests.test_order_lifecycle_and_tracking import _admin_engine


@pytest.fixture(autouse=True)
def _reset_limits() -> None:
    rate_limiter.reset()


@asynccontextmanager
async def _mcp_session(token: str):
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


@pytest.fixture()
def mcp_catalog_fixtures():
    suffix = uuid4().hex[:8]
    r_open = f"MRO_{suffix}"
    r_closed = f"MRC_{suffix}"
    d_ok = f"MDO_{suffix}"
    d_high = f"MDH_{suffix}"
    d_unavail = f"MDU_{suffix}"
    d_nonveg = f"MDN_{suffix}"
    d_unverified = f"MDUV_{suffix}"
    d_closed_rest = f"MDCR_{suffix}"
    user_a = f"mcpa.{suffix}@example.com"
    user_b = f"mcpb.{suffix}@example.com"

    with SessionLocal() as db:
        cuisine = db.scalar(select(Cuisine).limit(1))
        peanut = db.scalar(select(Allergen).where(Allergen.code == "peanut"))
        assert cuisine is not None and peanut is not None
        now = datetime.now(UTC)
        db.add_all(
            [
                Restaurant(
                    id=r_open,
                    name="MCP Open Kitchen",
                    city="Bengaluru",
                    cuisine_id=cuisine.id,
                    description="Open",
                    lat=Decimal("12.971600"),
                    lng=Decimal("77.594600"),
                    rating=Decimal("4.8"),
                    open_hours="10:00-23:00",
                    is_open=True,
                    operating_status="open",
                    price_band=2,
                ),
                Restaurant(
                    id=r_closed,
                    name="MCP Closed Kitchen",
                    city="Bengaluru",
                    cuisine_id=cuisine.id,
                    description="Closed",
                    lat=Decimal("12.971600"),
                    lng=Decimal("77.594600"),
                    rating=Decimal("4.2"),
                    open_hours="10:00-23:00",
                    is_open=False,
                    operating_status="closed",
                    price_band=2,
                ),
            ]
        )
        db.flush()
        db.add_all(
            [
                Dish(
                    id=d_ok,
                    restaurant_id=r_open,
                    name="MCP Safe Thali",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=2,
                    price_paise=40_000,
                    prep_minutes=15,
                    rating=Decimal("4.7"),
                    is_available=True,
                    availability_status="available",
                    allergen_metadata_status="verified_complete",
                    allergen_verification_source="mcp_test",
                    allergen_verified_at=now,
                ),
                Dish(
                    id=d_high,
                    restaurant_id=r_open,
                    name="MCP Feast Platter",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=2,
                    price_paise=250_000,
                    prep_minutes=20,
                    rating=Decimal("4.9"),
                    is_available=True,
                    availability_status="available",
                    allergen_metadata_status="verified_complete",
                    allergen_verification_source="mcp_test",
                    allergen_verified_at=now,
                ),
                Dish(
                    id=d_unavail,
                    restaurant_id=r_open,
                    name="MCP Sold Out Dish",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=1,
                    price_paise=20_000,
                    prep_minutes=10,
                    rating=Decimal("4.5"),
                    is_available=False,
                    availability_status="unavailable",
                    allergen_metadata_status="verified_complete",
                    allergen_verification_source="mcp_test",
                    allergen_verified_at=now,
                ),
                Dish(
                    id=d_nonveg,
                    restaurant_id=r_open,
                    name="MCP Chicken Curry",
                    veg_type="nonveg",
                    jain_friendly=False,
                    spice_level=3,
                    price_paise=35_000,
                    prep_minutes=20,
                    rating=Decimal("4.6"),
                    is_available=True,
                    availability_status="available",
                    allergen_metadata_status="verified_complete",
                    allergen_verification_source="mcp_test",
                    allergen_verified_at=now,
                ),
                Dish(
                    id=d_unverified,
                    restaurant_id=r_open,
                    name="MCP Unverified Dish",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=1,
                    price_paise=25_000,
                    prep_minutes=10,
                    rating=Decimal("4.4"),
                    is_available=True,
                    availability_status="available",
                    allergen_metadata_status="unverified",
                ),
                Dish(
                    id=d_closed_rest,
                    restaurant_id=r_closed,
                    name="MCP Closed Rest Dish",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=1,
                    price_paise=25_000,
                    prep_minutes=10,
                    rating=Decimal("4.1"),
                    is_available=True,
                    availability_status="available",
                    allergen_metadata_status="verified_complete",
                    allergen_verification_source="mcp_test",
                    allergen_verified_at=now,
                ),
            ]
        )
        db.flush()
        for did in (d_ok, d_high, d_unavail, d_nonveg, d_closed_rest):
            db.add(DishAllergen(dish_id=did, allergen_id=peanut.id, status="absent_verified"))
        db.commit()

    try:
        yield {
            "d_ok": d_ok,
            "d_high": d_high,
            "d_unavail": d_unavail,
            "d_nonveg": d_nonveg,
            "d_unverified": d_unverified,
            "d_closed_rest": d_closed_rest,
            "user_a": user_a,
            "user_b": user_b,
        }
    finally:
        eng = _admin_engine()
        with eng.begin() as conn:
            conn.execute(
                text(
                    "ALTER TABLE trustledger_audit_events "
                    "DISABLE TRIGGER trg_trustledger_audit_immutable"
                )
            )
            conn.execute(
                text(
                    "ALTER TABLE order_lifecycle_events DISABLE TRIGGER trg_order_events_immutable"
                )
            )
            try:
                uids = [
                    r[0]
                    for r in conn.execute(
                        text("SELECT id FROM users WHERE email = ANY(:e)"),
                        {"e": [user_a, user_b]},
                    ).fetchall()
                ]
                if uids:
                    conn.execute(
                        text("DELETE FROM notification_outbox WHERE user_id = ANY(:u)"),
                        {"u": uids},
                    )
                    conn.execute(
                        text(
                            "DELETE FROM order_lifecycle_events WHERE order_id IN "
                            "(SELECT id FROM orders WHERE user_id = ANY(:u))"
                        ),
                        {"u": uids},
                    )
                    conn.execute(
                        text("DELETE FROM trustledger_audit_events WHERE user_id = ANY(:u)"),
                        {"u": uids},
                    )
                    conn.execute(text("DELETE FROM orders WHERE user_id = ANY(:u)"), {"u": uids})
                    conn.execute(
                        text("DELETE FROM transaction_authorizations WHERE user_id = ANY(:u)"),
                        {"u": uids},
                    )
                    conn.execute(text("DELETE FROM carts WHERE user_id = ANY(:u)"), {"u": uids})
                    conn.execute(
                        text("DELETE FROM security_audit_events WHERE user_id = ANY(:u)"),
                        {"u": uids},
                    )
                    conn.execute(text("DELETE FROM users WHERE id = ANY(:u)"), {"u": uids})
                conn.execute(
                    text("DELETE FROM dishes WHERE id = ANY(:d)"),
                    {"d": [d_ok, d_high, d_unavail, d_nonveg, d_unverified, d_closed_rest]},
                )
                conn.execute(
                    text("DELETE FROM restaurants WHERE id = ANY(:r)"),
                    {"r": [r_open, r_closed]},
                )
            finally:
                conn.execute(
                    text(
                        "ALTER TABLE order_lifecycle_events "
                        "ENABLE TRIGGER trg_order_events_immutable"
                    )
                )
                conn.execute(
                    text(
                        "ALTER TABLE trustledger_audit_events "
                        "ENABLE TRIGGER trg_trustledger_audit_immutable"
                    )
                )
        eng.dispose()


def _setup_user(email: str) -> str:
    with TestClient(app) as tc:
        reg = tc.post(
            "/api/v1/auth/register",
            json={"email": email, "password": "StrongPassword1", "display_name": "MCPUser"},
        )
        assert reg.status_code == 201
        tok = reg.json()["access_token"]
        tc.put(
            "/api/v1/users/me/profile",
            headers={"Authorization": f"Bearer {tok}"},
            json={
                "city": "Bengaluru",
                "delivery_address": "MG Road, Bengaluru",
                "diet_preference": "veg",
                "jain_friendly": True,
                "allergen_preferences": ["peanut"],
            },
        )
        return tok


def _approve_via_rest(token: str, authorization_id: str, expected_status: int = 200) -> dict:
    with TestClient(app) as tc:
        res = tc.post(
            f"/api/v1/transactions/{authorization_id}/approve",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res.status_code == expected_status, res.text
        return res.json()


@pytest.mark.asyncio
async def test_mcp_cart_safety_rejections_and_cross_user_isolation(
    mcp_catalog_fixtures: dict[str, str],
) -> None:
    tok_a = _setup_user(mcp_catalog_fixtures["user_a"])
    tok_b = _setup_user(mcp_catalog_fixtures["user_b"])

    async with lifespan(app):
        async with _mcp_session(tok_a) as sa:
            # Reject client-supplied price_paise
            bad_price = await sa.call_tool(
                "add_to_cart",
                {
                    "params": {
                        "dish_id": mcp_catalog_fixtures["d_ok"],
                        "quantity": 1,
                        "price_paise": 1,
                    }
                },
            )
            assert bad_price.is_error

            # Reject closed restaurant, unavailable dish, dietary mismatch, unverified allergen
            r1 = await sa.call_tool(
                "add_to_cart", {"params": {"dish_id": mcp_catalog_fixtures["d_closed_rest"]}}
            )
            assert r1.is_error and "RESTAURANT_UNAVAILABLE" in r1.content[0].text

            r2 = await sa.call_tool(
                "add_to_cart", {"params": {"dish_id": mcp_catalog_fixtures["d_unavail"]}}
            )
            assert r2.is_error and "DISH_UNAVAILABLE" in r2.content[0].text

            r3 = await sa.call_tool(
                "add_to_cart", {"params": {"dish_id": mcp_catalog_fixtures["d_nonveg"]}}
            )
            assert r3.is_error and "DIETARY_RESTRICTION_FAILED" in r3.content[0].text

            r4 = await sa.call_tool(
                "add_to_cart", {"params": {"dish_id": mcp_catalog_fixtures["d_unverified"]}}
            )
            assert r4.is_error and "ALLERGEN_VALIDATION_FAILED" in r4.content[0].text

            # Add valid dish
            ok = await sa.call_tool(
                "add_to_cart", {"params": {"dish_id": mcp_catalog_fixtures["d_ok"], "quantity": 2}}
            )
            assert not ok.is_error
            cart_a = json.loads(ok.content[0].text)
            assert cart_a["subtotal_paise"] == 80_000

        # User B cannot see User A's cart
        async with _mcp_session(tok_b) as sb:
            vb = await sb.call_tool("view_cart", {})
            assert not vb.is_error
            cart_b = json.loads(vb.content[0].text)
            assert cart_b["items"] == []


@pytest.mark.asyncio
async def test_mcp_trustledger_checkout_secondary_confirmation_replay_and_stale_guards(
    mcp_catalog_fixtures: dict[str, str],
) -> None:
    tok_a = _setup_user(mcp_catalog_fixtures["user_a"])
    tok_b = _setup_user(mcp_catalog_fixtures["user_b"])

    async with lifespan(app), _mcp_session(tok_a) as sa:
        # High-value > ₹2,000 item requires secondary confirmation
        await sa.call_tool(
            "add_to_cart", {"params": {"dish_id": mcp_catalog_fixtures["d_high"], "quantity": 1}}
        )
        prev_res = await sa.call_tool("preview_order", {})
        assert not prev_res.is_error
        prev = json.loads(prev_res.content[0].text)
        tx_summary = prev["transaction_authorization"]
        auth_id = tx_summary["authorization_id"]
        # Critical: preview_order NEVER exposes confirmation tokens to the LLM/MCP client
        assert "confirmation_token" not in tx_summary
        assert "secondary_confirmation_token" not in tx_summary
        assert tx_summary["human_approval_required"] is True
        assert tx_summary["requires_secondary_confirmation"] is True

        # Missing token -> CONFIRMATION_REQUIRED
        no_tok = await sa.call_tool("place_order", {"params": {"authorization_id": auth_id}})
        assert no_tok.is_error and "CONFIRMATION_REQUIRED" in no_tok.content[0].text

        # Spoofed confirmed=true -> rejected
        spoof_conf = await sa.call_tool(
            "place_order", {"params": {"authorization_id": auth_id, "confirmed": True}}
        )
        assert spoof_conf.is_error

        # Even if an AI client fabricates a token without out-of-band human approval -> rejected
        no_human = await sa.call_tool(
            "place_order",
            {
                "params": {
                    "authorization_id": auth_id,
                    "confirmation_token": "x" * 32,
                }
            },
        )
        assert no_human.is_error and "CONFIRMATION_REQUIRED" in no_human.content[0].text

        # User B cannot approve User A's authorization via REST -> 403
        _approve_via_rest(tok_b, auth_id, expected_status=403)

        # Out-of-band human approval by User A issues primary confirmation token
        pri_tok = _approve_via_rest(tok_a, auth_id)["confirmation_token"]

        # User B cannot confirm User A's authorization
        async with _mcp_session(tok_b) as sb:
            cross = await sb.call_tool(
                "place_order",
                {"params": {"authorization_id": auth_id, "confirmation_token": pri_tok}},
            )
            assert cross.is_error

        # Primary confirmation transitions to pending_secondary (no order created, no token leaked)
        p_res = await sa.call_tool(
            "place_order",
            {"params": {"authorization_id": auth_id, "confirmation_token": pri_tok}},
        )
        assert not p_res.is_error
        p_data = json.loads(p_res.content[0].text)
        assert p_data["authorization_status"] == "pending_secondary"
        assert p_data["order"] is None
        assert "secondary_confirmation_token" not in p_data

        # Secondary confirmation also requires out-of-band human approval
        no_sec_human = await sa.call_tool(
            "place_order",
            {
                "params": {
                    "authorization_id": auth_id,
                    "secondary_confirmation_token": "y" * 32,
                }
            },
        )
        assert no_sec_human.is_error and "CONFIRMATION_REQUIRED" in no_sec_human.content[0].text

        sec_tok = _approve_via_rest(tok_a, auth_id)["secondary_confirmation_token"]

        # Secondary confirmation executes order via _execute_order_atomically
        s_res = await sa.call_tool(
            "place_order",
            {"params": {"authorization_id": auth_id, "secondary_confirmation_token": sec_tok}},
        )
        assert not s_res.is_error
        s_data = json.loads(s_res.content[0].text)
        assert s_data["authorization_status"] == "consumed"
        assert s_data["order"]["total_paise"] == 250_000

        # Replay of consumed confirmation or re-approval -> CONFIRMATION_REPLAYED / 409
        replay = await sa.call_tool(
            "place_order",
            {"params": {"authorization_id": auth_id, "secondary_confirmation_token": sec_tok}},
        )
        assert replay.is_error and "CONFIRMATION_REPLAYED" in replay.content[0].text
        _approve_via_rest(tok_a, auth_id, expected_status=409)

        # New cart -> preview -> human approve -> mutate price -> PRICE_CHANGED on place_order
        await sa.call_tool(
            "add_to_cart", {"params": {"dish_id": mcp_catalog_fixtures["d_ok"], "quantity": 1}}
        )
        prev2 = json.loads((await sa.call_tool("preview_order", {})).content[0].text)
        auth2 = prev2["transaction_authorization"]["authorization_id"]
        tok2 = _approve_via_rest(tok_a, auth2)["confirmation_token"]

        # Approval token for auth2 cannot authorize a different authorization (auth3)
        eng = _admin_engine()
        with eng.begin() as conn:
            conn.execute(
                text("UPDATE dishes SET price_paise = 45000 WHERE id = :d"),
                {"d": mcp_catalog_fixtures["d_ok"]},
            )
        eng.dispose()

        price_err = await sa.call_tool(
            "place_order",
            {"params": {"authorization_id": auth2, "confirmation_token": tok2}},
        )
        assert price_err.is_error and "PRICE_CHANGED" in price_err.content[0].text

        # Expired authorization -> PREVIEW_EXPIRED (and REST approval rejects expired with 409)
        eng = _admin_engine()
        with eng.begin() as conn:
            conn.execute(
                text("UPDATE dishes SET price_paise = 40000 WHERE id = :d"),
                {"d": mcp_catalog_fixtures["d_ok"]},
            )
        eng.dispose()
        prev3 = json.loads((await sa.call_tool("preview_order", {})).content[0].text)
        auth3 = prev3["transaction_authorization"]["authorization_id"]
        tok3 = _approve_via_rest(tok_a, auth3)["confirmation_token"]

        # Cross-authorization token reuse rejected
        cross_auth = await sa.call_tool(
            "place_order",
            {"params": {"authorization_id": auth3, "confirmation_token": tok2}},
        )
        assert cross_auth.is_error

        eng = _admin_engine()
        with eng.begin() as conn:
            conn.execute(
                text("UPDATE transaction_authorizations SET expires_at = :e WHERE id = :id"),
                {"e": datetime.now(UTC) - timedelta(minutes=1), "id": UUID(auth3)},
            )
        eng.dispose()
        _approve_via_rest(tok_a, auth3, expected_status=409)
        exp_err = await sa.call_tool(
            "place_order",
            {"params": {"authorization_id": auth3, "confirmation_token": tok3}},
        )
        assert exp_err.is_error and "PREVIEW_EXPIRED" in exp_err.content[0].text
