from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from uuid import UUID

import httpx2
import pytest
from fastapi.testclient import TestClient
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import func, select, text

from app.core.rate_limit import rate_limiter
from app.database.session import SessionLocal
from app.main import app, lifespan
from app.models.transaction import Order
from tests.test_mcp_cart_and_checkout import _setup_user, mcp_catalog_fixtures  # noqa: F401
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


@pytest.mark.asyncio
async def test_mcp_track_cancel_cross_user_and_concurrent_checkout(
    mcp_catalog_fixtures: dict[str, str],  # noqa: F811
) -> None:
    tok_a = _setup_user(mcp_catalog_fixtures["user_a"])
    tok_b = _setup_user(mcp_catalog_fixtures["user_b"])

    async with _mcp_session(tok_a) as sa:
        add1 = await sa.call_tool(
            "add_to_cart",
            {"params": {"dish_id": mcp_catalog_fixtures["d_ok"], "quantity": 1}},
        )
        assert not add1.is_error
        ver = json.loads(add1.content[0].text)["cart_version"]

        # Concurrent add_to_cart with same expected_version -> one succeeds, one gets STALE_CART
        r_c1, r_c2 = await asyncio.gather(
            sa.call_tool(
                "add_to_cart",
                {
                    "params": {
                        "dish_id": mcp_catalog_fixtures["d_ok"],
                        "quantity": 1,
                        "expected_version": ver,
                    }
                },
            ),
            sa.call_tool(
                "add_to_cart",
                {
                    "params": {
                        "dish_id": mcp_catalog_fixtures["d_ok"],
                        "quantity": 1,
                        "expected_version": ver,
                    }
                },
            ),
        )
        assert sum(1 for r in (r_c1, r_c2) if not r.is_error) == 1
        assert sum(1 for r in (r_c1, r_c2) if r.is_error and "STALE_CART" in r.content[0].text) == 1

        prev = json.loads((await sa.call_tool("preview_order", {})).content[0].text)
        assert "confirmation_token" not in prev["transaction_authorization"]
        auth_id = prev["transaction_authorization"]["authorization_id"]
        with TestClient(app) as tc:
            app_res = tc.post(
                f"/api/v1/transactions/{auth_id}/approve",
                headers={"Authorization": f"Bearer {tok_a}"},
            )
            assert app_res.status_code == 200
            tok = app_res.json()["confirmation_token"]

        # Concurrent place_order with same confirmation_token -> exactly 1 order created
        p1, p2 = await asyncio.gather(
            sa.call_tool(
                "place_order",
                {"params": {"authorization_id": auth_id, "confirmation_token": tok}},
            ),
            sa.call_tool(
                "place_order",
                {"params": {"authorization_id": auth_id, "confirmation_token": tok}},
            ),
        )
        successes = [r for r in (p1, p2) if not r.is_error]
        failures = [r for r in (p1, p2) if r.is_error]
        assert len(successes) == 1
        assert len(failures) == 1

        order_id = json.loads(successes[0].content[0].text)["order"]["id"]
        with SessionLocal() as db:
            cnt = db.scalar(
                select(func.count(Order.id)).where(Order.authorization_id == UUID(auth_id))
            )
            assert cnt == 1

        # Track order as owner
        trk = await sa.call_tool("track_order", {"params": {"order_id": order_id}})
        assert not trk.is_error
        assert json.loads(trk.content[0].text)["status"] == "confirmed"

    # Cross-user track_order & cancel_order -> RESOURCE_NOT_FOUND
    async with _mcp_session(tok_b) as sb:
        trk_b = await sb.call_tool("track_order", {"params": {"order_id": order_id}})
        assert trk_b.is_error and "RESOURCE_NOT_FOUND" in trk_b.content[0].text

        can_b = await sb.call_tool(
            "cancel_order", {"params": {"order_id": order_id, "reason": "Unauthorized attempt"}}
        )
        assert can_b.is_error and "RESOURCE_NOT_FOUND" in can_b.content[0].text

    # Cancel order as owner -> cancelled & refund pending;
    # cancelling in preparing -> INVALID_ORDER_STATE
    async with _mcp_session(tok_a) as sa:
        can_a = await sa.call_tool(
            "cancel_order",
            {"params": {"order_id": order_id, "reason": "Ordered wrong item"}},
        )
        assert not can_a.is_error
        can_data = json.loads(can_a.content[0].text)
        assert can_data["status"] == "cancelled"
        assert can_data["refund_status"] == "pending"

        # Verify invalid state transition via direct preparing status
        eng = _admin_engine()
        with eng.begin() as conn:
            conn.execute(
                text("UPDATE orders SET status = 'preparing' WHERE id = :id"),
                {"id": UUID(order_id)},
            )
        eng.dispose()
        can_prep = await sa.call_tool(
            "cancel_order",
            {"params": {"order_id": order_id, "reason": "Too late"}},
        )
        assert can_prep.is_error and "INVALID_ORDER_STATE" in can_prep.content[0].text
