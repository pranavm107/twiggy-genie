"""Phase 12 Production Hardening, Observability & LLM Provider Tests."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from app.agent.providers.openai_compatible import OpenAICompatibleProvider
from app.core.config import Settings
from app.core.rate_limit import extract_client_ip, rate_limiter
from app.main import app


def _fake_request(peer_ip: str, x_forwarded_for: str | None = None):
    headers = {"x-forwarded-for": x_forwarded_for} if x_forwarded_for is not None else {}
    return SimpleNamespace(
        client=SimpleNamespace(host=peer_ip),
        headers=headers,
    )


def test_production_settings_validation_rejects_insecure_defaults() -> None:
    prod_db = (
        "postgresql+psycopg://twiggy_app:strong_pw@ep-123.neon.tech/twiggy_genie?sslmode=require"
    )
    bad_secret = Settings(
        APP_ENV="production",
        SECRET_KEY="dev-only-insecure-change-me",
        DATABASE_URL=prod_db,
        CORS_ORIGINS="https://app.example.com",
    )
    with pytest.raises(ValueError, match="SECRET_KEY"):
        bad_secret.validate_production_settings()

    bad_db_local = Settings(
        APP_ENV="production",
        SECRET_KEY="a" * 40,
        DATABASE_URL="postgresql+psycopg://twiggy_app:local_app_dev_password@localhost:5433/twiggy_genie",
        CORS_ORIGINS="https://app.example.com",
    )
    with pytest.raises(ValueError, match="local dev defaults"):
        bad_db_local.validate_production_settings()

    bad_db_ssl = Settings(
        APP_ENV="production",
        SECRET_KEY="a" * 40,
        DATABASE_URL="postgresql+psycopg://twiggy_app:strong_pw@ep-123.neon.tech/twiggy_genie",
        CORS_ORIGINS="https://app.example.com",
    )
    with pytest.raises(ValueError, match="SSL"):
        bad_db_ssl.validate_production_settings()

    bad_cors_http = Settings(
        APP_ENV="production",
        SECRET_KEY="a" * 40,
        DATABASE_URL=prod_db,
        CORS_ORIGINS="http://app.example.com",
    )
    with pytest.raises(ValueError, match="HTTPS"):
        bad_cors_http.validate_production_settings()

    bad_cors_wildcard = Settings(
        APP_ENV="production",
        SECRET_KEY="a" * 40,
        DATABASE_URL=prod_db,
        CORS_ORIGINS="*",
    )
    with pytest.raises(ValueError, match="CORS_ORIGINS"):
        bad_cors_wildcard.validate_production_settings()

    good = Settings(
        APP_ENV="production",
        SECRET_KEY="s" * 48,
        DATABASE_URL=prod_db,
        CORS_ORIGINS="https://twiggy-genie.vercel.app",
        ALLOWED_HOSTS="api.twiggy-genie.example.com",
        TRUSTED_PROXIES="10.0.0.0/8,100.64.0.0/10",
    )
    good.validate_production_settings()
    assert good.is_production is True
    assert good.allowed_host_list == ["api.twiggy-genie.example.com"]
    assert len(good.trusted_proxy_networks) == 2


def test_trusted_proxy_ip_extraction_and_spoof_prevention() -> None:
    cfg = Settings(
        APP_ENV="production",
        TRUSTED_PROXIES="10.0.0.0/8,100.64.0.0/10",
    )

    # 1. Untrusted direct request with spoofed X-Forwarded-For -> ignores header
    req_direct_spoof = _fake_request("203.0.113.8", "1.2.3.4")
    assert extract_client_ip(req_direct_spoof, cfg) == "203.0.113.8"

    # 2. Trusted proxy request -> uses real client IP
    req_trusted = _fake_request("10.0.0.5", "203.0.113.7")
    assert extract_client_ip(req_trusted, cfg) == "203.0.113.7"

    # 3. Spoofed leftmost IP behind trusted proxy + multiple proxy hops -> picks rightmost untrusted
    req_multi_hop = _fake_request("10.0.0.1", "9.9.9.9, 198.51.100.42, 100.64.0.5")
    assert extract_client_ip(req_multi_hop, cfg) == "198.51.100.42"

    # 4. Malformed X-Forwarded-For behind trusted proxy -> falls back safely to peer IP
    req_malformed = _fake_request("10.0.0.1", "not-an-ip")
    assert extract_client_ip(req_malformed, cfg) == "10.0.0.1"

    # 5. Empty TRUSTED_PROXIES (fail-closed default) -> never trusts X-Forwarded-For
    cfg_empty = Settings(APP_ENV="production", TRUSTED_PROXIES="")
    assert extract_client_ip(_fake_request("10.0.0.1", "203.0.113.7"), cfg_empty) == "10.0.0.1"


def test_rate_limit_cannot_be_bypassed_by_rotating_spoofed_xff() -> None:
    rate_limiter.reset()
    try:
        with TestClient(app) as client:
            for i in range(10):
                res = client.post(
                    "/api/v1/auth/login",
                    headers={"X-Forwarded-For": f"198.51.100.{i + 1}"},
                    json={"email": "nobody@example.com", "password": "WrongPassword1"},
                )
                assert res.status_code == 401

            blocked = client.post(
                "/api/v1/auth/login",
                headers={"X-Forwarded-For": "198.51.100.99"},
                json={"email": "nobody@example.com", "password": "WrongPassword1"},
            )
            assert blocked.status_code == 429
            assert "Retry-After" in blocked.headers
    finally:
        rate_limiter.reset()


def test_readiness_probe_and_security_headers() -> None:
    with TestClient(app) as client:
        res = client.get("/ready", headers={"X-Request-ID": "p12-corr-123"})
        assert res.status_code == 200
        assert res.json() == {"status": "ready", "database": "ok"}
        assert res.headers["X-Request-ID"] == "p12-corr-123"
        assert res.headers["X-Content-Type-Options"] == "nosniff"
        assert res.headers["X-Frame-Options"] == "DENY"
        assert res.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
        assert "Permissions-Policy" in res.headers


@pytest.mark.asyncio
async def test_openai_compatible_provider_records_usage_and_latency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer test-key-not-logged"
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "Safe response"},
                    }
                ],
                "usage": {
                    "prompt_tokens": 42,
                    "completion_tokens": 11,
                    "total_tokens": 53,
                },
            },
        )

    transport = httpx.MockTransport(_handler)
    orig_async_client = httpx.AsyncClient

    def _mock_client(*args, **kwargs):
        kwargs["transport"] = transport
        return orig_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _mock_client)

    provider = OpenAICompatibleProvider(
        base_url="https://api.openai.com/v1",
        api_key="test-key-not-logged",
        model="gpt-4o-mini",
        timeout_seconds=10.0,
        max_retries=1,
    )
    resp = await provider.generate_turn(messages=[], tools=[])
    assert resp.content == "Safe response"
    assert resp.usage == {"prompt_tokens": 42, "completion_tokens": 11, "total_tokens": 53}
    assert resp.latency_ms is not None and resp.latency_ms >= 0
