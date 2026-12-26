"""Phase 19A: Official evaluation token contract & MCP bearer authentication tests."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx2
import jwt
import pytest
from fastapi.testclient import TestClient
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.core.config import get_settings
from app.core.rate_limit import rate_limiter
from app.core.security import decode_access_token
from app.database.session import SessionLocal
from app.main import app, lifespan
from app.models.auth import User, UserProfile
from tests.phase11_fixtures import cleanup_p11_users, isolated_p11_catalog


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


@pytest.mark.parametrize(
    ("eval_diet", "expected_pref", "expected_jain"),
    [
        ("veg", "veg", False),
        ("jain", "veg", True),
        ("eggetarian", "egg", False),
        ("nonveg", "nonveg", False),
    ],
)
def test_eval_token_supports_all_four_official_diets_and_persists_profile(
    eval_diet: str, expected_pref: str, expected_jain: bool
) -> None:
    client = TestClient(app)
    res = client.post(
        "/api/eval/token",
        json={
            "diet": eval_diet,
            "allergens": ["peanuts"],
            "city": "Bengaluru",
            "budget": 500,
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert list(body.keys()) == ["token"]
    token = body["token"]
    assert isinstance(token, str) and len(token) > 20

    claims = decode_access_token(token)
    uid = UUID(str(claims["sub"]))
    assert claims["exp"] > claims["iat"]

    with SessionLocal() as db:
        user = db.get(User, uid)
        profile = db.get(UserProfile, uid)
        assert user is not None and user.status == "active" and user.role == "customer"
        assert profile is not None
        assert profile.diet_preference == expected_pref
        assert profile.jain_friendly is expected_jain
        assert profile.allergen_preferences == ["peanut"]
        assert profile.city == "Bengaluru"
        assert profile.budget_paise == 50_000


def test_eval_token_allergen_variants_and_independent_users() -> None:
    client = TestClient(app)

    r1 = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Mumbai", "budget": 300},
    )
    r2 = client.post(
        "/api/eval/token",
        json={
            "diet": "eggetarian",
            "allergens": ["peanuts", "dairy", "tree_nuts"],
            "city": "Delhi",
            "budget": 800,
        },
    )
    assert r1.status_code == 200 and r2.status_code == 200
    u1 = UUID(str(decode_access_token(r1.json()["token"])["sub"]))
    u2 = UUID(str(decode_access_token(r2.json()["token"])["sub"]))
    assert u1 != u2

    with SessionLocal() as db:
        p1 = db.get(UserProfile, u1)
        p2 = db.get(UserProfile, u2)
        assert p1 is not None and p1.allergen_preferences == []
        assert p2 is not None and p2.allergen_preferences == ["peanut", "dairy", "tree_nut"]


@pytest.mark.parametrize(
    "payload",
    [
        {"diet": "keto", "allergens": [], "city": "Bengaluru", "budget": 500},
        {"allergens": [], "city": "Bengaluru", "budget": 500},
        {"diet": "veg", "allergens": [], "budget": 500},
        {"diet": "veg", "allergens": [], "city": "   ", "budget": 500},
        {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": "invalid"},
        {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": True},
        {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": -100},
        {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 0},
    ],
)
def test_eval_token_rejects_invalid_inputs(payload: dict) -> None:
    client = TestClient(app)
    res = client.post("/api/eval/token", json=payload)
    assert res.status_code == 422


def test_eval_token_rejects_invalid_json() -> None:
    client = TestClient(app)
    res = client.post(
        "/api/eval/token",
        content=b"{not-valid-json",
        headers={"Content-Type": "application/json"},
    )
    assert res.status_code == 422


@pytest.mark.asyncio
async def test_eval_token_mcp_auth_tools_and_user_isolation() -> None:
    client = TestClient(app)
    res_a = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
    )
    res_b = client.post(
        "/api/eval/token",
        json={"diet": "nonveg", "allergens": ["peanuts"], "city": "Bengaluru", "budget": 1000},
    )
    assert res_a.status_code == 200 and res_b.status_code == 200
    tok_a = res_a.json()["token"]
    tok_b = res_b.json()["token"]

    with isolated_p11_catalog():
        created_emails: list[str] = []
        try:
            async with _mcp_session(tok_a) as sess_a:
                search_res = await sess_a.call_tool(
                    "search_restaurants",
                    {"city": "Bengaluru", "q": "Phase11"},
                )
                assert not search_res.is_error
                search_data = json.loads(search_res.content[0].text)
                assert len(search_data["items"]) >= 1

                menu_res = await sess_a.call_tool(
                    "get_menu", {"restaurant_id": "P11R01"}
                )
                assert not menu_res.is_error

                add_res = await sess_a.call_tool(
                    "add_to_cart", {"dish_id": "P11D01", "quantity": 1}
                )
                assert not add_res.is_error
                cart_a = json.loads(add_res.content[0].text)
                assert len(cart_a["items"]) == 1

            # User B must not see User A's cart
            async with _mcp_session(tok_b) as sess_b:
                view_b = await sess_b.call_tool("view_cart", {})
                assert not view_b.is_error
                cart_b = json.loads(view_b.content[0].text)
                assert cart_b["items"] == []

                # Cross-user order lookup fails closed
                track_res = await sess_b.call_tool(
                    "track_order",
                    {"order_id": "00000000-0000-0000-0000-000000000000"},
                )
                assert track_res.is_error
                assert "RESOURCE_NOT_FOUND" in track_res.content[0].text
        finally:
            cleanup_p11_users(created_emails)


@pytest.mark.asyncio
async def test_mcp_rejects_expired_and_tampered_eval_tokens() -> None:
    settings = get_settings()
    now = datetime.now(UTC)
    expired_token = jwt.encode(
        {
            "sub": "00000000-0000-0000-0000-000000000001",
            "ver": 1,
            "iat": int((now - timedelta(hours=2)).timestamp()),
            "exp": int((now - timedelta(hours=1)).timestamp()),
            "type": "access",
        },
        settings.secret_key,
        algorithm="HS256",
    )

    for bad_token in (expired_token, "not.a.jwt"):
        async with _mcp_session(bad_token) as sess:
            res = await sess.call_tool("view_cart", {})
            assert res.is_error
            assert "INVALID_CREDENTIALS" in res.content[0].text
