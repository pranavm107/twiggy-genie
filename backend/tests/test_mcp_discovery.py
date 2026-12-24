from __future__ import annotations

import json
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx2
import pytest
from fastapi.testclient import TestClient
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import text

from app.core.rate_limit import rate_limiter
from app.main import app, lifespan
from tests.test_order_lifecycle_and_tracking import _admin_engine


@pytest.fixture(autouse=True)
def _reset_limits() -> None:
    rate_limiter.reset()


@asynccontextmanager
async def _mcp_session(token: str | None = None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with lifespan(app):
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(
            transport=transport, base_url="http://testserver", headers=headers
        ) as hc:
            async with streamable_http_client("http://testserver/mcp", http_client=hc) as (
                read,
                write,
            ):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    yield session


@pytest.mark.asyncio
async def test_mcp_discovery_eight_tools_and_stateless_catalog() -> None:
    async with lifespan(app):
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url="http://testserver") as hc:
            async with streamable_http_client("http://testserver/mcp", http_client=hc) as (
                read,
                write,
            ):
                async with ClientSession(read, write) as session:
                    init = await session.initialize()
                    assert init.server_info.name == "Twiggy Genie"
                    tools_res = await session.list_tools()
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
                    for tool in tools_res.tools:
                        assert tool.description
                        assert tool.input_schema is not None

    # Independent stateless request for search_restaurants & get_menu
    async with _mcp_session() as session:
        sr = await session.call_tool(
            "search_restaurants",
            {"params": {"city": "Bengaluru", "page_size": 3}},
        )
        assert not sr.is_error
        data = json.loads(sr.content[0].text)
        assert len(data["items"]) >= 1
        rest_id = data["items"][0]["id"]

        gm = await session.call_tool(
            "get_menu",
            {"params": {"restaurant_id": rest_id, "page_size": 5}},
        )
        assert not gm.is_error
        menu_data = json.loads(gm.content[0].text)
        assert menu_data["restaurant"]["id"] == rest_id


@pytest.mark.asyncio
async def test_mcp_personalized_search_requires_auth() -> None:
    email = f"mcpdisc.{uuid4().hex[:8]}@example.com"
    with TestClient(app) as tc:
        reg = tc.post(
            "/api/v1/auth/register",
            json={"email": email, "password": "StrongPassword1", "display_name": "DiscUser"},
        )
        assert reg.status_code == 201
        token = reg.json()["access_token"]
        uid = reg.json()["user"]["id"]
        tc.put(
            "/api/v1/users/me/profile",
            headers={"Authorization": f"Bearer {token}"},
            json={"city": "Bengaluru", "diet_preference": "veg"},
        )

    try:
        async with _mcp_session() as unauth_s:
            res = await unauth_s.call_tool(
                "search_restaurants",
                {"params": {"use_profile": True}},
            )
            assert res.is_error
            assert "AUTHENTICATION_REQUIRED" in res.content[0].text

        async with _mcp_session(token) as auth_s:
            res_ok = await auth_s.call_tool(
                "search_restaurants",
                {"params": {"use_profile": True, "page_size": 2}},
            )
            assert not res_ok.is_error
    finally:
        eng = _admin_engine()
        with eng.begin() as conn:
            conn.execute(text("DELETE FROM security_audit_events WHERE user_id = :u"), {"u": uid})
            conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": uid})
        eng.dispose()
