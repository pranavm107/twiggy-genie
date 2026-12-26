"""Phase 23: MCP Confirmation Contract & Evaluation Address Integration Tests."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx2
import pytest
from fastapi.testclient import TestClient
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import func, select, text

from app.core.rate_limit import rate_limiter
from app.core.security import create_mcp_confirmation_id
from app.database.session import SessionLocal
from app.main import app, lifespan
from app.models.catalog import Restaurant
from app.models.transaction import Order, TransactionAuthorization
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


def _create_eval_token(
    client: TestClient,
    *,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    budget: int = 1000,
) -> tuple[str, str]:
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


@pytest.mark.asyncio
async def test_phase23_eval_user_full_mcp_checkout_and_replay_protection() -> None:
    """Eval user completes full MCP checkout without REST /approve, and replay is blocked."""
    with isolated_p11_catalog():
        client = TestClient(app)
        tok, uid = _create_eval_token(
            client, diet="veg", allergens=["peanuts"], city="Bengaluru", budget=1000
        )
        try:
            prof = client.get(
                "/api/v1/users/me/profile", headers={"Authorization": f"Bearer {tok}"}
            ).json()
            assert prof["delivery_address"] == "Bengaluru City Center (Evaluation)"

            async with _mcp_session(tok) as session:
                sr = await session.call_tool(
                    "search_restaurants",
                    {"city": "Bengaluru", "operating_status": "open"},
                )
                assert sr.is_error is False

                gm = await session.call_tool("get_menu", {"restaurant_id": "P11R01"})
                assert gm.is_error is False

                add = await session.call_tool(
                    "add_to_cart", {"dish_id": "P11D01", "quantity": 1}
                )
                assert add.is_error is False

                # Missing confirmation_id must fail
                missing = await session.call_tool("place_order", {})
                assert missing.is_error is True

                # preview_order returns confirmation_id and never exposes confirmation_token
                prev = await session.call_tool("preview_order", {})
                assert prev.is_error is False
                prev_data = json.loads(prev.content[0].text)
                assert "confirmation_token" not in prev_data["transaction_authorization"]
                conf_id = prev_data["confirmation_id"]
                assert isinstance(conf_id, str) and len(conf_id) >= 16

                # Forged confirmation_id must fail
                forged = await session.call_tool(
                    "place_order", {"confirmation_id": conf_id[:-4] + "zzzz"}
                )
                assert forged.is_error is True

                # Valid MCP-only checkout succeeds
                placed = await session.call_tool(
                    "place_order", {"confirmation_id": conf_id}
                )
                assert placed.is_error is False
                placed_data = json.loads(placed.content[0].text)
                assert placed_data["authorization_status"] == "consumed"
                assert placed_data["order"]["status"] == "confirmed"
                order_id = placed_data["order"]["id"]

                # Replay of consumed confirmation_id must fail
                replay = await session.call_tool(
                    "place_order", {"confirmation_id": conf_id}
                )
                assert replay.is_error is True

                # track_order works for the newly created order
                trk = await session.call_tool("track_order", {"order_id": order_id})
                assert trk.is_error is False
                assert json.loads(trk.content[0].text)["id"] == order_id
        finally:
            _cleanup_eval_users([uid])


@pytest.mark.asyncio
async def test_phase23_expiry_cross_user_cart_and_profile_mutation_guards() -> None:
    """Verify expired, cross-user, cart-mutated, profile-mutated, and closed-rest guards."""
    with isolated_p11_catalog():
        client = TestClient(app)
        tok_a, uid_a = _create_eval_token(client, city="Bengaluru", budget=2000)
        tok_b, uid_b = _create_eval_token(client, city="Bengaluru", budget=2000)
        try:
            async with _mcp_session(tok_a) as session_a:
                await session_a.call_tool(
                    "add_to_cart", {"dish_id": "P11D01", "quantity": 1}
                )
                prev1 = json.loads(
                    (await session_a.call_tool("preview_order", {})).content[0].text
                )
                conf1 = prev1["confirmation_id"]
                auth1_id = UUID(prev1["transaction_authorization"]["authorization_id"])

                # 1. Cross-user attempt by user B must fail
                async with _mcp_session(tok_b) as session_b:
                    cross = await session_b.call_tool(
                        "place_order", {"confirmation_id": conf1}
                    )
                    assert cross.is_error is True

                # 2. Cart mutation invalidates conf1
                await session_a.call_tool(
                    "add_to_cart", {"dish_id": "P11D01", "quantity": 1}
                )
                mutated_cart = await session_a.call_tool(
                    "place_order", {"confirmation_id": conf1}
                )
                assert mutated_cart.is_error is True

                # 3. Profile mutation invalidates fresh conf2
                prev2 = json.loads(
                    (await session_a.call_tool("preview_order", {})).content[0].text
                )
                conf2 = prev2["confirmation_id"]
                client.put(
                    "/api/v1/users/me/profile",
                    headers={"Authorization": f"Bearer {tok_a}"},
                    json={
                        "city": "Bengaluru",
                        "delivery_address": "Bengaluru City Center (Evaluation)",
                        "budget_paise": 150_000,
                    },
                )
                mutated_prof = await session_a.call_tool(
                    "place_order", {"confirmation_id": conf2}
                )
                assert mutated_prof.is_error is True

                # 4. Expired confirmation_id (expired JWT + expired DB record) fails
                prev3 = json.loads(
                    (await session_a.call_tool("preview_order", {})).content[0].text
                )
                conf3 = prev3["confirmation_id"]
                auth3_id = UUID(prev3["transaction_authorization"]["authorization_id"])
                with SessionLocal() as db:
                    auth3 = db.get(TransactionAuthorization, auth3_id)
                    assert auth3 is not None
                    expired_id = create_mcp_confirmation_id(
                        authorization_id=auth3.id,
                        user_id=auth3.user_id,
                        cart_id=auth3.cart_id,
                        cart_version=auth3.cart_version,
                        profile_version=auth3.profile_version,
                        expires_at=datetime.now(UTC) - timedelta(minutes=1),
                    )
                    auth3.expires_at = datetime.now(UTC) - timedelta(minutes=1)
                    db.commit()

                exp_jwt_res = await session_a.call_tool(
                    "place_order", {"confirmation_id": expired_id}
                )
                assert exp_jwt_res.is_error is True
                exp_db_res = await session_a.call_tool(
                    "place_order", {"confirmation_id": conf3}
                )
                assert exp_db_res.is_error is True

                # 5. Restaurant closed between preview_order and place_order fails
                prev4 = json.loads(
                    (await session_a.call_tool("preview_order", {})).content[0].text
                )
                conf4 = prev4["confirmation_id"]
                with SessionLocal() as db:
                    rest = db.get(Restaurant, "P11R01")
                    assert rest is not None
                    rest.operating_status = "closed"
                    db.commit()
                try:
                    closed_res = await session_a.call_tool(
                        "place_order", {"confirmation_id": conf4}
                    )
                    assert closed_res.is_error is True
                finally:
                    with SessionLocal() as db:
                        rest = db.get(Restaurant, "P11R01")
                        if rest is not None:
                            rest.operating_status = "open"
                            db.commit()
                assert auth1_id is not None
        finally:
            _cleanup_eval_users([uid_a, uid_b])


@pytest.mark.asyncio
async def test_phase23_high_value_secondary_confirmation_and_concurrency() -> None:
    """Orders > ₹2,000 require explicit secondary confirmation; concurrent place_order creates 1."""
    with isolated_p11_catalog():
        client = TestClient(app)
        tok_hi, uid_hi = _create_eval_token(client, city="Bengaluru", budget=10_000)
        tok_cc, uid_cc = _create_eval_token(client, city="Bengaluru", budget=5_000)
        try:
            # 1. High-value > ₹2,000 (10 * P11D01 = 2,500 INR = 250,000 paise)
            async with _mcp_session(tok_hi) as session_hi:
                await session_hi.call_tool(
                    "add_to_cart", {"dish_id": "P11D01", "quantity": 10}
                )
                prev_hi = json.loads(
                    (await session_hi.call_tool("preview_order", {})).content[0].text
                )
                conf_hi = prev_hi["confirmation_id"]
                tx_auth_hi = prev_hi["transaction_authorization"]
                assert tx_auth_hi["requires_secondary_confirmation"] is True

                # Step 1: primary confirmation transitions to pending_secondary, NO order yet
                step1 = await session_hi.call_tool(
                    "place_order", {"confirmation_id": conf_hi}
                )
                assert step1.is_error is False
                step1_data = json.loads(step1.content[0].text)
                assert step1_data["authorization_status"] == "pending_secondary"
                assert step1_data["order"] is None
                sec_id = step1_data["secondary_confirmation_id"]
                assert isinstance(sec_id, str) and len(sec_id) >= 16

                # Reusing primary confirmation_id must fail
                reuse_prim = await session_hi.call_tool(
                    "place_order", {"confirmation_id": conf_hi}
                )
                assert reuse_prim.is_error is True

                # Passing secondary_confirmation_id WITHOUT confirm_high_value=true must fail
                no_ack = await session_hi.call_tool(
                    "place_order",
                    {"secondary_confirmation_id": sec_id, "confirm_high_value": False},
                )
                assert no_ack.is_error is True

                # Step 2: explicit secondary_confirmation_id + confirm_high_value=true completes
                step2 = await session_hi.call_tool(
                    "place_order",
                    {"secondary_confirmation_id": sec_id, "confirm_high_value": True},
                )
                assert step2.is_error is False
                step2_data = json.loads(step2.content[0].text)
                assert step2_data["authorization_status"] == "consumed"
                assert step2_data["order"]["status"] == "confirmed"

            # 2. Concurrent place_order calls with same confirmation_id create exactly 1 order
            async with _mcp_session(tok_cc) as session_cc:
                await session_cc.call_tool(
                    "add_to_cart", {"dish_id": "P11D01", "quantity": 1}
                )
                prev_cc = json.loads(
                    (await session_cc.call_tool("preview_order", {})).content[0].text
                )
                conf_cc = prev_cc["confirmation_id"]

                results = await asyncio.gather(
                    session_cc.call_tool("place_order", {"confirmation_id": conf_cc}),
                    session_cc.call_tool("place_order", {"confirmation_id": conf_cc}),
                    session_cc.call_tool("place_order", {"confirmation_id": conf_cc}),
                )
                successes = [r for r in results if not r.is_error]
                failures = [r for r in results if r.is_error]
                assert len(successes) == 1
                assert len(failures) == 2

                with SessionLocal() as db:
                    cnt = db.scalar(
                        select(func.count(Order.id)).where(Order.user_id == UUID(uid_cc))
                    )
                    assert cnt == 1
        finally:
            _cleanup_eval_users([uid_hi, uid_cc])
