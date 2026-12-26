"""Workstream 4: Seeded Catalogue Orderability & Flat MCP Contract Verification."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

import httpx2
import pytest
from fastapi.testclient import TestClient
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import func, select, text

from app.core.rate_limit import rate_limiter
from app.database.session import SessionLocal
from app.main import app, lifespan
from app.models.catalog import Dish, Restaurant
from app.services.ingestion import DishRecordIn, _resolve_dish_availability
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
    diet: str = "nonveg",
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
                text("DELETE FROM conversation_messages WHERE conversation_id IN "
                     "(SELECT id FROM conversations WHERE user_id = ANY(:u))"),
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


def test_w4_ingestion_availability_semantics() -> None:
    """Official seed defaults to available, while explicit unavailable/unknown are preserved."""
    base = {
        "id": "D0001",
        "restaurant_id": "R001",
        "name": "Mysore Masala Dosa",
        "veg_type": "veg",
        "jain_friendly": False,
        "spice_level": 4,
        "allergens": [],
        "price": 343,
        "prep_minutes": 10,
        "rating": "4.1",
    }
    rec_default = DishRecordIn.model_validate(base)
    assert _resolve_dish_availability(rec_default, "available") == (True, "available")
    assert _resolve_dish_availability(rec_default, "unknown") == (False, "unknown")

    rec_unavail = DishRecordIn.model_validate({**base, "availability_status": "unavailable"})
    assert _resolve_dish_availability(rec_unavail, "available") == (False, "unavailable")

    rec_unknown = DishRecordIn.model_validate({**base, "availability_status": "unknown"})
    assert _resolve_dish_availability(rec_unknown, "available") == (False, "unknown")

    rec_flag_false = DishRecordIn.model_validate({**base, "is_available": False})
    assert _resolve_dish_availability(rec_flag_false, "available") == (False, "unavailable")


def test_w4_seeded_catalogue_counts_and_rest_ordering() -> None:
    """Real seeded D0001 can be ordered via REST, while closed/allergen rules remain enforced."""
    with SessionLocal() as db:
        official_dishes = db.scalar(
            select(func.count(Dish.id)).where(
                Dish.id.op("~")("^D[0-9]{4}$"),
                Dish.availability_status == "available",
            )
        )
        assert official_dishes == 3000
        closed_rest = db.scalar(
            select(Restaurant)
            .where(Restaurant.id.op("~")("^R[0-9]{3}$"), Restaurant.operating_status == "closed")
            .limit(1)
        )
        assert closed_rest is not None
        closed_dish = db.scalar(
            select(Dish).where(Dish.restaurant_id == closed_rest.id).limit(1)
        )
        assert closed_dish is not None

    client = TestClient(app)
    created_uids: list[str] = []
    try:
        tok, uid = _create_eval_user(
            client, diet="veg", allergens=[], city="Bengaluru", budget=1000
        )
        created_uids.append(uid)
        headers = {"Authorization": f"Bearer {tok}"}

        # Closed official restaurant dish must be rejected
        closed_add = client.post(
            "/api/v1/cart/items",
            headers=headers,
            json={"dish_id": closed_dish.id, "quantity": 1},
        )
        assert closed_add.status_code == 409

        # Real seeded D0001 (veg, open R001 in Bengaluru) succeeds through full REST checkout
        add_r = client.post(
            "/api/v1/cart/items",
            headers=headers,
            json={"dish_id": "D0001", "quantity": 1},
        )
        assert add_r.status_code == 200, add_r.text

        prev_r = client.post("/api/v1/cart/preview", headers=headers)
        assert prev_r.status_code == 200
        preview_id = prev_r.json()["preview_id"]

        tx_prev = client.post(
            "/api/v1/transactions/preview",
            headers=headers,
            json={"order_preview_id": preview_id},
        )
        assert tx_prev.status_code == 201, tx_prev.text
        auth_id = tx_prev.json()["authorization_id"]

        app_r = client.post(f"/api/v1/transactions/{auth_id}/approve", headers=headers)
        assert app_r.status_code == 200
        conf_tok = app_r.json()["confirmation_token"]

        conf_r = client.post(
            f"/api/v1/transactions/{auth_id}/confirm",
            headers=headers,
            json={"confirmation_token": conf_tok},
        )
        assert conf_r.status_code == 200
        order_id = conf_r.json()["order"]["id"]

        trk_r = client.get(f"/api/v1/orders/{order_id}", headers=headers)
        assert trk_r.status_code == 200
        assert trk_r.json()["items"][0]["dish_id"] == "D0001"

        # Fail-closed allergen check on real seeded D0001 still blocks peanut-allergic user
        tok_allg, uid_allg = _create_eval_user(
            client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=1000
        )
        created_uids.append(uid_allg)
        allg_add = client.post(
            "/api/v1/cart/items",
            headers={"Authorization": f"Bearer {tok_allg}"},
            json={"dish_id": "D0001", "quantity": 1},
        )
        assert allg_add.status_code == 422
    finally:
        _cleanup_eval_users(created_uids)


@pytest.mark.asyncio
async def test_w4_mcp_sdk_flat_schemas_and_real_seeded_checkout() -> None:
    """Official MCP Python SDK verifies flat schemas, rejects params/user_id, and orders D0001."""
    client = TestClient(app)
    created_uids: list[str] = []
    try:
        tok, uid = _create_eval_user(
            client, diet="veg", allergens=[], city="Bengaluru", budget=1000
        )
        created_uids.append(uid)

        async with _mcp_session(tok) as session:
            # 1. Verify tools/list exposes 8 flat schemas with additionalProperties=false
            tools_res = await session.list_tools()
            tools_by_name = {t.name: t for t in tools_res.tools}
            assert set(tools_by_name) == {
                "search_restaurants",
                "get_menu",
                "add_to_cart",
                "view_cart",
                "preview_order",
                "place_order",
                "track_order",
                "cancel_order",
            }
            for name, tool in tools_by_name.items():
                schema = tool.input_schema
                assert "params" not in schema.get("properties", {}), name
                assert schema.get("additionalProperties") is False, name

            # 2. Legacy nested {"params": ...} and spoofed user_id must be rejected
            nested = await session.call_tool(
                "add_to_cart", {"params": {"dish_id": "D0001", "quantity": 1}}
            )
            assert nested.is_error is True

            spoofed = await session.call_tool(
                "add_to_cart",
                {"dish_id": "D0001", "quantity": 1, "user_id": str(uuid4())},
            )
            assert spoofed.is_error is True

            # 3. Full MCP checkout using real seeded R001 / D0001 with flat arguments
            sr = await session.call_tool(
                "search_restaurants", {"city": "Bengaluru", "operating_status": "open"}
            )
            assert sr.is_error is False

            gm = await session.call_tool("get_menu", {"restaurant_id": "R001"})
            assert gm.is_error is False

            add = await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
            assert add.is_error is False

            vc = await session.call_tool("view_cart", {})
            assert vc.is_error is False

            prev = await session.call_tool("preview_order", {})
            assert prev.is_error is False
            prev_data = json.loads(prev.content[0].text)
            conf_id = prev_data["confirmation_id"]

            placed = await session.call_tool("place_order", {"confirmation_id": conf_id})
            assert placed.is_error is False
            placed_data = json.loads(placed.content[0].text)
            order_id = placed_data["order"]["id"]

            # Replay must fail
            replay = await session.call_tool("place_order", {"confirmation_id": conf_id})
            assert replay.is_error is True

            trk = await session.call_tool("track_order", {"order_id": order_id})
            assert trk.is_error is False

            can = await session.call_tool(
                "cancel_order",
                {"order_id": order_id, "reason": "Workstream 4 protocol test"},
            )
            assert can.is_error is False
    finally:
        _cleanup_eval_users(created_uids)


def test_w4_genie_seeded_multiturn_without_synthetic_dishes() -> None:
    """Genie discovers, adds, updates quantity, and removes real seeded dishes."""
    client = TestClient(app)
    created_uids: list[str] = []
    try:
        tok, uid = _create_eval_user(
            client, diet="veg", allergens=[], city="Bengaluru", budget=1000
        )
        created_uids.append(uid)
        headers = {"Authorization": f"Bearer {tok}"}

        conv = client.post("/api/v1/conversations", headers=headers, json={"title": "W4 Genie"})
        assert conv.status_code == 201
        cid = conv.json()["id"]

        m1 = client.post(
            f"/api/v1/conversations/{cid}/messages",
            headers=headers,
            json={"content": "Order Mysore Masala Dosa in Bengaluru"},
        )
        assert m1.status_code == 200
        assert all(t["tool_name"] != "place_order" for t in m1.json()["tool_events"])

        # Add real seeded D0001 to cart via REST then test Genie multi-turn quantity & removal
        add_r = client.post(
            "/api/v1/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1}
        )
        assert add_r.status_code == 200

        m2 = client.post(
            f"/api/v1/conversations/{cid}/messages",
            headers=headers,
            json={"content": "Make it two"},
        )
        assert m2.status_code == 200
        cart2 = client.get("/api/v1/cart", headers=headers).json()
        assert cart2["items"][0]["dish_id"] == "D0001"
        assert cart2["items"][0]["quantity"] == 2

        m3 = client.post(
            f"/api/v1/conversations/{cid}/messages",
            headers=headers,
            json={"content": "Remove the previous item"},
        )
        assert m3.status_code == 200
        cart3 = client.get("/api/v1/cart", headers=headers).json()
        assert len(cart3["items"]) == 0
    finally:
        _cleanup_eval_users(created_uids)
