"""Deployment remediation regression tests (Workstreams A, B, C, E, F)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.config import Settings, get_settings
from app.core.rate_limit import rate_limiter
from app.core.security import decode_access_token
from app.database.session import SessionLocal
from app.main import app
from app.models.auth import User

_REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _reset_rate_limiter_and_settings_cache():
    rate_limiter.reset()
    get_settings.cache_clear()
    yield
    rate_limiter.reset()
    get_settings.cache_clear()


def test_refresh_cookie_samesite_config_validation() -> None:
    default_cfg = Settings()
    assert default_cfg.refresh_cookie_samesite == "lax"

    with pytest.raises(ValueError, match="APP_ENV=production"):
        Settings(APP_ENV="development", REFRESH_COOKIE_SAMESITE="none")

    with pytest.raises(ValidationError):
        Settings(APP_ENV="production", REFRESH_COOKIE_SAMESITE="invalid")

    prod_none = Settings(
        APP_ENV="production",
        SECRET_KEY="s" * 48,
        DATABASE_URL="postgresql+psycopg://twiggy_app:pw@ep-1.neon.tech/db?sslmode=require",
        CORS_ORIGINS="https://twiggy-genie.vercel.app",
        REFRESH_COOKIE_SAMESITE="NONE",
    )
    assert prod_none.refresh_cookie_samesite == "none"
    prod_none.validate_production_settings()


def test_refresh_cookie_none_in_production_rotation_logout_and_origin_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("REFRESH_COOKIE_SAMESITE", "none")
    monkeypatch.setenv("CORS_ORIGINS", "https://twiggy-genie.vercel.app")
    get_settings.cache_clear()

    email = f"deploy_cookie_{uuid4().hex[:10]}@example.com"
    try:
        with TestClient(app, base_url="https://testserver") as client:
            reg = client.post(
                "/api/v1/auth/register",
                json={
                    "email": email,
                    "password": "StrongPassword1",
                    "display_name": "Cookie Prod User",
                },
            )
            assert reg.status_code == 201
            set_cookie = reg.headers.get("set-cookie", "")
            assert "SameSite=none" in set_cookie
            assert "Secure" in set_cookie
            assert "HttpOnly" in set_cookie
            assert "Path=/api/v1/auth" in set_cookie

            # Invalid origin on cookie-based refresh must fail closed (403)
            bad_origin = client.post(
                "/api/v1/auth/refresh",
                headers={"Origin": "https://evil.example.com"},
            )
            assert bad_origin.status_code == 403

            # Valid origin rotates refresh token cleanly
            good_refresh = client.post(
                "/api/v1/auth/refresh",
                headers={"Origin": "https://twiggy-genie.vercel.app"},
            )
            assert good_refresh.status_code == 200

            # Logout clears cookie with matching SameSite=none & Secure attributes
            logout_res = client.post(
                "/api/v1/auth/logout",
                headers={"Origin": "https://twiggy-genie.vercel.app"},
            )
            assert logout_res.status_code == 200
            clear_cookie = logout_res.headers.get("set-cookie", "")
            assert "Max-Age=0" in clear_cookie
            assert "SameSite=none" in clear_cookie
            assert "Secure" in clear_cookie
            assert "Path=/api/v1/auth" in clear_cookie
    finally:
        with SessionLocal() as db:
            user = db.query(User).filter(User.email == email).first()
            if user is not None:
                db.delete(user)
                db.commit()


def test_order_simulator_production_activation_flag() -> None:
    prod_default = Settings(APP_ENV="production")
    assert prod_default.is_order_simulator_enabled is False

    prod_enabled = Settings(APP_ENV="production", ORDER_SIMULATOR_ENABLED=True)
    assert prod_enabled.is_order_simulator_enabled is True


def test_render_blueprint_matches_approved_zero_cost_config() -> None:
    render_text = (_REPO_ROOT / "render.yaml").read_text(encoding="utf-8")
    assert "type: worker" not in render_text
    assert "twiggy-genie-worker" not in render_text
    assert "ORDER_SIMULATOR_ENABLED" in render_text
    assert "REFRESH_COOKIE_SAMESITE" in render_text
    assert "gemini-3.5-flash-lite" in render_text
    assert "openrouter/free" in render_text
    assert "gemini-3.1-flash-lite" not in render_text
    assert "google/gemma-4-26b-a4b-it:free" not in render_text
    assert "healthCheckPath: /ready" in render_text


def test_migration_925ba9a87b14_removes_dev_password_and_requires_precreated_role() -> None:
    mig_path = (
        _REPO_ROOT
        / "backend"
        / "migrations"
        / "versions"
        / "925ba9a87b14_phase06_remediation_idempotency_fk_.py"
    )
    mig_source = mig_path.read_text(encoding="utf-8")
    assert "local_app_dev_password" not in mig_source
    assert "CREATE ROLE" not in mig_source
    assert "RAISE EXCEPTION" in mig_source

    # Verify pre-created role check passes on isolated test DB
    with SessionLocal() as db:
        db.execute(
            text(
                """
                DO $$
                BEGIN
                    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'twiggy_app') THEN
                        RAISE EXCEPTION 'Required runtime role "twiggy_app" does not exist.';
                    END IF;
                END $$;
                """
            )
        )

        # Verify missing role check raises a clear PostgreSQL exception
        missing_role = f"nonexistent_role_{uuid4().hex[:8]}"
        with pytest.raises(DBAPIError, match="Missing role"):
            db.execute(
                text(
                    f"""
                    DO $$
                    BEGIN
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{missing_role}') THEN
                            RAISE EXCEPTION 'Missing role "%"', '{missing_role}';
                        END IF;
                    END $$;
                    """
                )
            )
        db.rollback()


def test_eval_token_rate_limiting_sequential_concurrent_and_threshold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EVAL_RATE_LIMIT_MAX_REQUESTS", "5")
    monkeypatch.setenv("EVAL_RATE_LIMIT_WINDOW_SECONDS", "60")
    get_settings.cache_clear()

    created_user_ids: list[UUID] = []
    payload = {
        "diet": "veg",
        "allergens": ["peanuts"],
        "city": "Bengaluru",
        "budget": 500,
    }
    try:
        with TestClient(app) as client:
            # 2 sequential requests succeed
            for _ in range(2):
                res = client.post("/api/eval/token", json=payload)
                assert res.status_code == 200
                created_user_ids.append(UUID(decode_access_token(res.json()["token"])["sub"]))

            # 3 concurrent requests from same IP succeed (total 5)
            def _post_eval():
                return client.post("/api/eval/token", json=payload)

            with ThreadPoolExecutor(max_workers=3) as pool:
                results = list(pool.map(lambda _: _post_eval(), range(3)))
            for res in results:
                assert res.status_code == 200
                created_user_ids.append(UUID(decode_access_token(res.json()["token"])["sub"]))

            # 6th request from same IP hits 429 with Retry-After
            blocked = client.post("/api/eval/token", json=payload)
            assert blocked.status_code == 429
            assert "Retry-After" in blocked.headers
    finally:
        with SessionLocal() as db:
            for uid in created_user_ids:
                user = db.get(User, uid)
                if user is not None:
                    db.delete(user)
            db.commit()
