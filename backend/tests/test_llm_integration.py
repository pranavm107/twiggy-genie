"""Phase 16A: Live LLM provider, error handling, streaming, and security tests."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.agent.provider_factory import get_llm_provider
from app.agent.providers.base import (
    LLMMessage,
    ProviderAuthenticationError,
    ProviderMalformedResponseError,
    ProviderRateLimitError,
    ProviderTimeoutError,
)
from app.agent.providers.openai_compatible import OpenAICompatibleProvider
from app.agent.tool_registry import (
    BLOCKED_GENIE_TOOLS,
    ToolPolicyViolationError,
    execute_genie_tool,
)
from app.core.config import Settings
from app.database.session import SessionLocal
from app.main import app


def test_llm_provider_configuration_requires_all_three_fields() -> None:
    assert (
        get_llm_provider(Settings(_env_file=None, LLM_BASE_URL="", LLM_API_KEY="k", LLM_MODEL="m"))
        is None
    )
    assert (
        get_llm_provider(
            Settings(
                _env_file=None,
                LLM_BASE_URL="https://api.openai.com/v1",
                LLM_API_KEY="  ",
                LLM_MODEL="m",
            )
        )
        is None
    )
    assert (
        get_llm_provider(
            Settings(
                _env_file=None,
                LLM_BASE_URL="https://api.openai.com/v1",
                LLM_API_KEY="k",
                LLM_MODEL="",
            )
        )
        is None
    )

    provider = get_llm_provider(
        Settings(
            _env_file=None,
            LLM_BASE_URL=" https://api.openai.com/v1/ ",
            LLM_API_KEY=" sk-test ",
            LLM_MODEL=" gpt-4o-mini ",
        )
    )
    assert isinstance(provider, OpenAICompatibleProvider)
    assert provider.base_url == "https://api.openai.com/v1"
    assert provider.model == "gpt-4o-mini"


@pytest.mark.asyncio
async def test_openai_compatible_auth_rate_limit_timeout_and_malformed() -> None:
    provider = OpenAICompatibleProvider(
        base_url="https://api.openai.com/v1",
        api_key="sk-test",
        model="gpt-4o-mini",
        timeout_seconds=1.0,
        max_retries=1,
    )
    msgs = [LLMMessage(role="user", content="Find biryani in Bengaluru")]

    # 1. Authentication failure (401) -> no retry, raises ProviderAuthenticationError
    resp_401 = MagicMock(status_code=401)
    with patch("app.agent.providers.openai_compatible.httpx.AsyncClient") as mock_client:
        mock_post = AsyncMock(return_value=resp_401)
        mock_client.return_value.__aenter__.return_value.post = mock_post
        with pytest.raises(ProviderAuthenticationError):
            await provider.generate_turn(messages=msgs, tools=[])
        assert mock_post.await_count == 1

    # 2. Rate limit (429) -> immediate failover (no retry), raises ProviderRateLimitError
    resp_429 = MagicMock(status_code=429, headers={})
    with patch("app.agent.providers.openai_compatible.httpx.AsyncClient") as mock_client:
        mock_post = AsyncMock(return_value=resp_429)
        mock_client.return_value.__aenter__.return_value.post = mock_post
        with pytest.raises(ProviderRateLimitError):
            await provider.generate_turn(messages=msgs, tools=[])
        assert mock_post.await_count == 1

    # 3. Timeout -> retries once then raises ProviderTimeoutError
    with patch("app.agent.providers.openai_compatible.httpx.AsyncClient") as mock_client:
        mock_post = AsyncMock(side_effect=httpx.ReadTimeout("timed out"))
        mock_client.return_value.__aenter__.return_value.post = mock_post
        with pytest.raises(ProviderTimeoutError):
            await provider.generate_turn(messages=msgs, tools=[])
        assert mock_post.await_count == 2

    # 4. Malformed JSON payload -> raises ProviderMalformedResponseError
    resp_bad = MagicMock(status_code=200)
    resp_bad.json.return_value = {"unexpected": "shape"}
    with patch("app.agent.providers.openai_compatible.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.post = AsyncMock(return_value=resp_bad)
        with pytest.raises(ProviderMalformedResponseError):
            await provider.generate_turn(messages=msgs, tools=[])


def test_unauthorized_and_blocked_tools_raise_policy_violation() -> None:
    fake_user = MagicMock()
    with SessionLocal() as db:
        for tool_name in [*sorted(BLOCKED_GENIE_TOOLS), "drop_database", "approve_payment"]:
            with pytest.raises(ToolPolicyViolationError):
                execute_genie_tool(db, fake_user, tool_name, {})


def test_conversation_sse_stream_handles_internal_errors_gracefully() -> None:
    client = TestClient(app)
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "p16a.stream@example.com",
            "password": "StrongPassword1",
            "display_name": "Stream",
        },
    )
    if reg.status_code == 409:
        reg = client.post(
            "/api/v1/auth/login",
            json={"email": "p16a.stream@example.com", "password": "StrongPassword1"},
        )
    assert reg.status_code in (200, 201)
    token = reg.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    conv = client.post("/api/v1/conversations", headers=headers, json={"title": "SSE Error Test"})
    assert conv.status_code == 201
    conv_id = conv.json()["id"]

    with patch(
        "app.api.v1.conversations.process_user_message",
        side_effect=RuntimeError("simulated stream crash"),
    ):
        stream_res = client.post(
            f"/api/v1/conversations/{conv_id}/stream",
            headers=headers,
            json={"content": "hello"},
        )
    assert stream_res.status_code == 200
    assert "event: error" in stream_res.text
    assert "INTERNAL_ERROR" in stream_res.text
