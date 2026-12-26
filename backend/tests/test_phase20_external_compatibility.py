"""Phase 20: Competition external compatibility, 8-tool HTTP MCP & TrustLedger boundary tests."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager

import httpx2
import jwt
import pytest
from fastapi.testclient import TestClient
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.core.config import get_settings
from app.core.rate_limit import rate_limiter
from app.main import app, lifespan
from tests.phase11_fixtures import isolated_p11_catalog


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


def test_eval_token_boundary_validation_and_malformed_requests() -> None:
    client = TestClient(app)

    # Unsupported diet must be rejected (422), never silently defaulted
    r_bad_diet = client.post(
        "/api/eval/token",
        json={"diet": "vegan", "allergens": [], "city": "Bengaluru", "budget": 500},
    )
    assert r_bad_diet.status_code == 422

    # Zero or negative budget rejected
    r_zero_budget = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 0},
    )
    assert r_zero_budget.status_code == 422

    r_neg_budget = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": -50},
    )
    assert r_neg_budget.status_code == 422

    # Blank city rejected
    r_blank_city = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "   ", "budget": 500},
    )
    assert r_blank_city.status_code == 422

    # Malformed JSON rejected
    r_malformed = client.post(
        "/api/eval/token",
        content="{not-json",
        headers={"Content-Type": "application/json"},
    )
    assert r_malformed.status_code == 422

    # Valid boundary request: budget=1, duplicate/plural allergens normalized, no secret leaks
    r_ok = client.post(
        "/api/eval/token",
        json={
            "diet": "eggetarian",
            "allergens": ["Peanuts", "peanuts", "Shellfish"],
            "city": "Mumbai",
            "budget": 1,
        },
    )
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert set(body.keys()) == {"token"}
    prof = client.get(
        "/api/v1/users/me/profile", headers={"Authorization": f"Bearer {body['token']}"}
    ).json()
    assert prof["city"] == "Mumbai"
    assert prof["budget_paise"] == 100
    assert prof["allergen_preferences"] == ["peanut", "shellfish"]


def test_tampered_jwt_rejected_on_api_and_mcp() -> None:
    client = TestClient(app)
    tok = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
    ).json()["token"]

    # Tamper signature
    tampered = tok[:-4] + ("aaaa" if not tok.endswith("aaaa") else "bbbb")
    assert (
        client.get("/api/v1/cart", headers={"Authorization": f"Bearer {tampered}"}).status_code
        == 401
    )

    # Wrong signing secret
    settings = get_settings()
    bad_jwt = jwt.encode(
        {"sub": "00000000-0000-0000-0000-000000000001", "type": "access"},
        settings.secret_key + "-wrong",
        algorithm="HS256",
    )
    assert (
        client.get("/api/v1/cart", headers={"Authorization": f"Bearer {bad_jwt}"}).status_code
        == 401
    )


@pytest.mark.asyncio
async def test_mcp_all_eight_tools_e2e_isolation_and_preview_invalidation() -> None:
    from sqlalchemy import text

    from tests.test_order_lifecycle_and_tracking import _admin_engine

    with isolated_p11_catalog():
        client = TestClient(app)
        tok_a = client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": ["peanuts"], "city": "Bengaluru", "budget": 1000},
        ).json()["token"]
        tok_b = client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 1000},
        ).json()["token"]
        uid_a = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok_a}"}).json()[
            "id"
        ]
        uid_b = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok_b}"}).json()[
            "id"
        ]

        try:
            async with _mcp_session(tok_a) as session_a:
                # 1. Tool discovery: exact 8 tools & schemas
                tools_res = await session_a.list_tools()
                names = [t.name for t in tools_res.tools]
                assert names == [
                    "search_restaurants",
                    "get_menu",
                    "add_to_cart",
                    "view_cart",
                    "preview_order",
                    "place_order",
                    "track_order",
                    "cancel_order",
                ]
                for t in tools_res.tools:
                    assert t.input_schema is not None

                # 2. search_restaurants
                s_res = await session_a.call_tool(
                    "search_restaurants",
                    {
                            "city": "Bengaluru",
                            "operating_status": "open",
                            "use_profile": True,
                        },
                )
                assert s_res.is_error is False
                s_data = json.loads(s_res.content[0].text)
                assert any(item["id"] == "P11R01" for item in s_data["items"])

                # 3. get_menu
                m_res = await session_a.call_tool(
                    "get_menu", {"restaurant_id": "P11R01"}
                )
                assert m_res.is_error is False
                m_data = json.loads(m_res.content[0].text)
                assert m_data["restaurant"]["id"] == "P11R01"
                dish_id = "P11D01"

                # 4. add_to_cart
                a_res = await session_a.call_tool(
                    "add_to_cart", {"dish_id": dish_id, "quantity": 1}
                )
                assert a_res.is_error is False

                # 5. view_cart
                v_res = await session_a.call_tool("view_cart", {})
                assert v_res.is_error is False
                v_data = json.loads(v_res.content[0].text)
                assert v_data["items"][0]["dish_id"] == dish_id

                # 6. preview_order over MCP must NEVER expose confirmation_token
                p1_res = await session_a.call_tool(
                    "preview_order", {"delivery_address": "12 MG Road, Bengaluru"}
                )
                assert p1_res.is_error is False
                p1_data = json.loads(p1_res.content[0].text)
                assert "confirmation_token" not in p1_data["transaction_authorization"]

                # Out-of-band human approval via REST preview endpoint, then invalidate by cart edit
                headers_a = {"Authorization": f"Bearer {tok_a}"}
                rest_p1 = client.post(
                    "/api/v1/transactions/preview",
                    headers=headers_a,
                    json={
                        "order_preview_id": p1_data["order_preview"]["preview_id"],
                        "delivery_address": "12 MG Road, Bengaluru",
                    },
                )
                assert rest_p1.status_code in (200, 201)
                stale_auth = rest_p1.json()

                a2_res = await session_a.call_tool(
                    "add_to_cart", {"dish_id": dish_id, "quantity": 1}
                )
                assert a2_res.is_error is False

                stale_place = await session_a.call_tool(
                    "place_order",
                    {
                            "authorization_id": stale_auth["authorization_id"],
                            "confirmation_token": stale_auth["confirmation_token"],
                        },
                )
                assert stale_place.is_error is True

                # Fresh MCP preview_order + out-of-band human approval + MCP place_order
                p2_res = await session_a.call_tool(
                    "preview_order",
                    {
                            "delivery_address": "12 MG Road, Bengaluru",
                            "idempotency_key": "phase20-mcp-e2e-1",
                        },
                )
                assert p2_res.is_error is False
                p2_data = json.loads(p2_res.content[0].text)
                rest_p2 = client.post(
                    "/api/v1/transactions/preview",
                    headers=headers_a,
                    json={
                        "order_preview_id": p2_data["order_preview"]["preview_id"],
                        "delivery_address": "12 MG Road, Bengaluru",
                        "idempotency_key": "phase20-mcp-e2e-2",
                    },
                )
                assert rest_p2.status_code in (200, 201)
                auth = rest_p2.json()

                pl_res = await session_a.call_tool(
                    "place_order",
                    {
                            "authorization_id": auth["authorization_id"],
                            "confirmation_token": auth["confirmation_token"],
                        },
                )
                assert pl_res.is_error is False
                pl_data = json.loads(pl_res.content[0].text)
                order_id = pl_data["order"]["id"]
                assert order_id

                # 7. track_order
                tr_res = await session_a.call_tool(
                    "track_order", {"order_id": order_id}
                )
                assert tr_res.is_error is False
                tr_data = json.loads(tr_res.content[0].text)
                assert tr_data["id"] == order_id

                # Malformed tool argument check returns is_error=True cleanly
                bad_arg = await session_a.call_tool("add_to_cart", {"quantity": -5})
                assert bad_arg.is_error is True

            # Cross-user isolation over /mcp: User B cannot view/track/cancel User A's order
            async with _mcp_session(tok_b) as session_b:
                vb_res = await session_b.call_tool("view_cart", {})
                assert vb_res.is_error is False
                assert json.loads(vb_res.content[0].text)["items"] == []

                tr_b = await session_b.call_tool("track_order", {"order_id": order_id})
                assert tr_b.is_error is True

                ca_b = await session_b.call_tool(
                    "cancel_order",
                    {"order_id": order_id, "reason": "Unauthorized attempt"},
                )
                assert ca_b.is_error is True

            # 8. Owner A cancels their own order via MCP
            async with _mcp_session(tok_a) as session_a2:
                ca_res = await session_a2.call_tool(
                    "cancel_order",
                    {"order_id": order_id, "reason": "Phase 20 E2E validation"},
                )
                assert ca_res.is_error is False
                ca_data = json.loads(ca_res.content[0].text)
                assert ca_data["status"] == "cancelled"
        finally:
            eng = _admin_engine()
            with eng.begin() as conn:
                uids = [uid_a, uid_b]
                conn.execute(
                    text(
                        "ALTER TABLE order_lifecycle_events "
                        "DISABLE TRIGGER trg_order_events_immutable"
                    )
                )
                conn.execute(
                    text(
                        "ALTER TABLE trustledger_audit_events "
                        "DISABLE TRIGGER trg_trustledger_audit_immutable"
                    )
                )
                try:
                    conn.execute(
                        text(
                            "DELETE FROM notification_outbox WHERE order_id IN "
                            "(SELECT id FROM orders WHERE user_id = ANY(:u))"
                        ),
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
