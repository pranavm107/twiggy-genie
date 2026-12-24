from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx2
import jwt
import pytest
from fastapi.testclient import TestClient
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import text

from app.core.config import get_settings
from app.core.rate_limit import rate_limiter
from app.main import app, lifespan
from tests.test_order_lifecycle_and_tracking import _admin_engine


@pytest.fixture(autouse=True)
def _reset_limits() -> None:
    rate_limiter.reset()


@asynccontextmanager
async def _mcp_session(headers: dict[str, str] | None = None):
    async with lifespan(app):
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(
            transport=transport, base_url="http://testserver", headers=headers or {}
        ) as hc:
            async with streamable_http_client("http://testserver/mcp", http_client=hc) as (
                read,
                write,
            ):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    yield session


@pytest.mark.asyncio
async def test_mcp_auth_rejects_missing_malformed_invalid_expired_and_revoked() -> None:
    # 1. Missing bearer token
    async with _mcp_session() as s:
        res = await s.call_tool("view_cart", {})
        assert res.is_error
        assert "AUTHENTICATION_REQUIRED" in res.content[0].text

    # 2. Malformed Authorization header
    async with _mcp_session({"Authorization": "Basic abc123"}) as s:
        res = await s.call_tool("view_cart", {})
        assert res.is_error
        assert "INVALID_CREDENTIALS" in res.content[0].text

    # 3. Invalid JWT
    async with _mcp_session({"Authorization": "Bearer not.a.jwt"}) as s:
        res = await s.call_tool("view_cart", {})
        assert res.is_error
        assert "INVALID_CREDENTIALS" in res.content[0].text

    # 4. Expired JWT
    settings = get_settings()
    expired_tok = jwt.encode(
        {
            "sub": str(uuid4()),
            "ver": 1,
            "exp": datetime.now(UTC) - timedelta(minutes=5),
        },
        settings.secret_key,
        algorithm="HS256",
    )
    async with _mcp_session({"Authorization": f"Bearer {expired_tok}"}) as s:
        res = await s.call_tool("view_cart", {})
        assert res.is_error
        assert "INVALID_CREDENTIALS" in res.content[0].text

    # 5. Revoked token after password change & spoofed user_id rejection
    email = f"mcpauth.{uuid4().hex[:8]}@example.com"
    with TestClient(app) as tc:
        reg = tc.post(
            "/api/v1/auth/register",
            json={"email": email, "password": "StrongPassword1", "display_name": "AuthUser"},
        )
        assert reg.status_code == 201
        tok = reg.json()["access_token"]
        uid = reg.json()["user"]["id"]

        # Spoofed user_id in tool arguments is rejected by strict Pydantic schema
        async with _mcp_session({"Authorization": f"Bearer {tok}"}) as s:
            spoof = await s.call_tool(
                "add_to_cart",
                {"params": {"dish_id": "D0001", "quantity": 1, "user_id": str(uuid4())}},
            )
            assert spoof.is_error

        # Change password -> increments token_version -> old token revoked
        cp = tc.post(
            "/api/v1/auth/change-password",
            headers={"Authorization": f"Bearer {tok}"},
            json={"current_password": "StrongPassword1", "new_password": "NewStrongPassword2"},
        )
        assert cp.status_code == 200

    try:
        async with _mcp_session({"Authorization": f"Bearer {tok}"}) as s:
            rev = await s.call_tool("view_cart", {})
            assert rev.is_error
            assert "INVALID_CREDENTIALS" in rev.content[0].text
    finally:
        eng = _admin_engine()
        with eng.begin() as conn:
            conn.execute(text("DELETE FROM security_audit_events WHERE user_id = :u"), {"u": uid})
            conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": uid})
        eng.dispose()
