from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import jwt
import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text

from app.core.config import get_settings
from app.core.rate_limit import rate_limiter
from app.core.security import hash_refresh_token, verify_password
from app.database.session import SessionLocal
from app.main import app
from app.models.auth import RefreshToken, User


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    rate_limiter.reset()


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


def _cleanup_user(email: str) -> None:
    mig_env = Path(__file__).resolve().parents[2] / ".env.migrations"
    admin_url = os.getenv("MIGRATION_DATABASE_URL") or (
        dotenv_values(mig_env).get("MIGRATION_DATABASE_URL") if mig_env.exists() else None
    )
    assert admin_url, "MIGRATION_DATABASE_URL required for test cleanup"
    eng = create_engine(str(admin_url))
    with eng.begin() as conn:
        uid = conn.execute(
            text("SELECT id FROM users WHERE email = :e"), {"e": email.lower()}
        ).scalar()
        if uid is not None:
            conn.execute(text("DELETE FROM security_audit_events WHERE user_id = :u"), {"u": uid})
            conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": uid})
    eng.dispose()


def _unique_email(prefix: str = "testuser") -> str:
    return f"{prefix}.{uuid4().hex[:10]}@example.com"


def test_register_login_and_argon2_hash_verification(client: TestClient) -> None:
    email = _unique_email("reg")
    try:
        res = client.post(
            "/api/v1/auth/register",
            json={
                "email": email,
                "password": "StrongPassword1",
                "display_name": "Aarav Test",
            },
        )
        assert res.status_code == 201
        body = res.json()
        assert body["token_type"] == "bearer"
        assert "access_token" in body
        assert "refresh_token" in body
        assert "password_hash" not in body["user"]
        assert body["user"]["email"] == email

        # Verify password hash in PostgreSQL is Argon2id and not plaintext
        with SessionLocal() as db:
            user = db.scalar(select(User).where(User.email == email))
            assert user is not None
            assert user.password_hash.startswith("$argon2id$")
            assert user.password_hash != "StrongPassword1"
            assert verify_password("StrongPassword1", user.password_hash)

            # Verify raw refresh token is not stored; only SHA-256 hash is stored
            token_hash = hash_refresh_token(body["refresh_token"])
            rt = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == token_hash))
            assert rt is not None

        # Duplicate email rejected
        dup = client.post(
            "/api/v1/auth/register",
            json={
                "email": email.upper(),
                "password": "StrongPassword1",
                "display_name": "Dup User",
            },
        )
        assert dup.status_code == 409

        # Login succeeds
        login_res = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "StrongPassword1"},
        )
        assert login_res.status_code == 200

        # Invalid login returns generic 401
        bad_res = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "WrongPassword1"},
        )
        assert bad_res.status_code == 401
        assert bad_res.json()["detail"] == "Invalid email or password."
    finally:
        _cleanup_user(email)


def test_weak_password_rejected(client: TestClient) -> None:
    for weak in ["short1A", "alllowercase1", "ALLUPPERCASE1", "NoDigitsHere"]:
        res = client.post(
            "/api/v1/auth/register",
            json={
                "email": _unique_email("weak"),
                "password": weak,
                "display_name": "Weak Test",
            },
        )
        assert res.status_code == 422


def test_expired_and_malformed_access_tokens_rejected(client: TestClient) -> None:
    settings = get_settings()
    expired_payload = {
        "sub": str(uuid4()),
        "ver": 1,
        "type": "access",
        "jti": str(uuid4()),
        "iat": int((datetime.now(UTC) - timedelta(hours=2)).timestamp()),
        "exp": int((datetime.now(UTC) - timedelta(hours=1)).timestamp()),
    }
    expired_jwt = jwt.encode(expired_payload, settings.secret_key, algorithm="HS256")

    res_expired = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {expired_jwt}"},
    )
    assert res_expired.status_code == 401

    res_malformed = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": "Bearer not-a-jwt"},
    )
    assert res_malformed.status_code == 401

    res_unauth = client.get("/api/v1/users/me/profile")
    assert res_unauth.status_code == 401


def test_refresh_rotation_replay_and_logout_revocation(client: TestClient) -> None:
    email = _unique_email("rot")
    try:
        reg = client.post(
            "/api/v1/auth/register",
            json={
                "email": email,
                "password": "StrongPassword1",
                "display_name": "Rotate User",
            },
        )
        assert reg.status_code == 201
        rt1 = reg.json()["refresh_token"]

        # Rotate rt1 -> rt2
        ref1 = client.post("/api/v1/auth/refresh", json={"refresh_token": rt1})
        assert ref1.status_code == 200
        rt2 = ref1.json()["refresh_token"]
        assert rt2 != rt1

        # Replay rt1: must fail 401 AND revoke the entire family (including rt2)
        replay = client.post("/api/v1/auth/refresh", json={"refresh_token": rt1})
        assert replay.status_code == 401

        # rt2 must now also be revoked
        ref2 = client.post("/api/v1/auth/refresh", json={"refresh_token": rt2})
        assert ref2.status_code == 401

        # Fresh login + logout revokes session
        login = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "StrongPassword1"},
        )
        assert login.status_code == 200
        rt3 = login.json()["refresh_token"]
        out = client.post("/api/v1/auth/logout", json={"refresh_token": rt3})
        assert out.status_code == 200
        after_out = client.post("/api/v1/auth/refresh", json={"refresh_token": rt3})
        assert after_out.status_code == 401
    finally:
        _cleanup_user(email)


def test_concurrent_refresh_attempts_only_one_succeeds(client: TestClient) -> None:
    email = _unique_email("conc")
    try:
        reg = client.post(
            "/api/v1/auth/register",
            json={
                "email": email,
                "password": "StrongPassword1",
                "display_name": "Concurrent User",
            },
        )
        assert reg.status_code == 201
        rt = reg.json()["refresh_token"]

        def _do_refresh() -> int:
            with TestClient(app) as local_client:
                return local_client.post(
                    "/api/v1/auth/refresh", json={"refresh_token": rt}
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = sorted(list(pool.map(lambda _: _do_refresh(), range(2))))

        assert statuses == [200, 401]
    finally:
        _cleanup_user(email)


def test_profile_ownership_mass_assignment_and_validation(client: TestClient) -> None:
    email_a = _unique_email("usera")
    email_b = _unique_email("userb")
    try:
        reg_a = client.post(
            "/api/v1/auth/register",
            json={"email": email_a, "password": "StrongPassword1", "display_name": "User A"},
        )
        reg_b = client.post(
            "/api/v1/auth/register",
            json={"email": email_b, "password": "StrongPassword1", "display_name": "User B"},
        )
        token_a = reg_a.json()["access_token"]
        id_b = reg_b.json()["user"]["id"]

        # Cross-user profile access -> 403 Forbidden
        cross = client.get(
            f"/api/v1/users/{id_b}/profile",
            headers={"Authorization": f"Bearer {token_a}"},
        )
        assert cross.status_code == 403

        # Mass assignment attempt on /users/me -> 422
        mass_user = client.patch(
            "/api/v1/users/me",
            headers={"Authorization": f"Bearer {token_a}"},
            json={"display_name": "Hacker", "status": "suspended", "token_version": 99},
        )
        assert mass_user.status_code == 422

        # Mass assignment attempt on /users/me/profile -> 422
        mass_prof = client.put(
            "/api/v1/users/me/profile",
            headers={"Authorization": f"Bearer {token_a}"},
            json={"diet_preference": "veg", "profile_version": 999},
        )
        assert mass_prof.status_code == 422

        # Invalid diet_preference / negative budget -> 422
        bad_prof = client.put(
            "/api/v1/users/me/profile",
            headers={"Authorization": f"Bearer {token_a}"},
            json={"diet_preference": "keto", "budget_paise": -100},
        )
        assert bad_prof.status_code == 422

        # Valid profile update
        ok_prof = client.put(
            "/api/v1/users/me/profile",
            headers={"Authorization": f"Bearer {token_a}"},
            json={
                "city": "Bengaluru",
                "delivery_address": "Indiranagar",
                "diet_preference": "veg",
                "jain_friendly": True,
                "preferred_cuisines": ["South Indian"],
                "allergen_preferences": ["Peanut", "peanut"],
                "budget_paise": 35000,
            },
        )
        assert ok_prof.status_code == 200
        prof_data = ok_prof.json()
        assert prof_data["profile_version"] == 2
        assert prof_data["allergen_preferences"] == ["peanut"]
        assert prof_data["budget_paise"] == 35000
    finally:
        _cleanup_user(email_a)
        _cleanup_user(email_b)


def test_password_change_revokes_existing_tokens(client: TestClient) -> None:
    email = _unique_email("pwchg")
    try:
        reg = client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": "OldPassword1", "display_name": "PW User"},
        )
        access = reg.json()["access_token"]
        refresh = reg.json()["refresh_token"]

        chg = client.post(
            "/api/v1/auth/change-password",
            headers={"Authorization": f"Bearer {access}"},
            json={"current_password": "OldPassword1", "new_password": "NewPassword2"},
        )
        assert chg.status_code == 200

        # Old access token and refresh token must both be rejected
        assert (
            client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {access}"},
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/v1/auth/refresh",
                json={"refresh_token": refresh},
            ).status_code
            == 401
        )
    finally:
        _cleanup_user(email)


def test_rate_limit_returns_429(client: TestClient) -> None:
    settings = get_settings()
    for _ in range(settings.auth_rate_limit_max_requests):
        res = client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@example.com", "password": "WrongPassword1"},
        )
        assert res.status_code == 401

    limited = client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@example.com", "password": "WrongPassword1"},
    )
    assert limited.status_code == 429
    assert "Retry-After" in limited.headers


def test_logout_revokes_family_and_clears_cookie_with_matching_attributes(
    client: TestClient,
) -> None:
    email = _unique_email("logout")
    settings = get_settings()
    try:
        reg = client.post(
            "/api/v1/auth/register",
            json={
                "email": email,
                "password": "StrongPassword1",
                "display_name": "Logout User",
            },
        )
        assert reg.status_code == 201
        set_cookie_login = reg.headers.get("set-cookie", "")
        assert f"{settings.refresh_cookie_name}=" in set_cookie_login
        assert "HttpOnly" in set_cookie_login
        assert "Path=/api/v1/auth" in set_cookie_login
        assert "SameSite=lax" in set_cookie_login

        old_refresh = reg.json()["refresh_token"]

        # Rotate once so family has 2 tokens
        rot = client.post("/api/v1/auth/refresh")
        assert rot.status_code == 200
        new_refresh = rot.json()["refresh_token"]

        # Logout using cookie
        logout_res = client.post("/api/v1/auth/logout")
        assert logout_res.status_code == 200
        set_cookie_logout = logout_res.headers.get("set-cookie", "")
        assert f'{settings.refresh_cookie_name}=""' in set_cookie_logout
        assert "Max-Age=0" in set_cookie_logout
        assert "Path=/api/v1/auth" in set_cookie_logout
        assert "HttpOnly" in set_cookie_logout
        assert "SameSite=lax" in set_cookie_logout

        # Both old and rotated refresh tokens must be rejected
        assert (
            client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh}).status_code
            == 401
        )
        assert (
            client.post("/api/v1/auth/refresh", json={"refresh_token": new_refresh}).status_code
            == 401
        )
    finally:
        _cleanup_user(email)
