from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID, uuid4

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from app.core.config import get_settings

_password_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash."""
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def create_access_token(user_id: UUID, token_version: int) -> tuple[str, int]:
    """Create a short-lived signed JWT access token. Returns (token, expires_in_seconds)."""
    settings = get_settings()
    now = datetime.now(UTC)
    expires_delta = timedelta(minutes=settings.access_token_expire_minutes)
    exp = now + expires_delta
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "ver": token_version,
        "type": "access",
        "jti": str(uuid4()),
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    token = jwt.encode(payload, settings.secret_key, algorithm="HS256")
    return token, int(expires_delta.total_seconds())


def decode_access_token(token: str) -> dict[str, Any]:
    """Decode and validate an access JWT. Raises jwt.PyJWTError on any failure."""
    settings = get_settings()
    payload = jwt.decode(
        token,
        settings.secret_key,
        algorithms=["HS256"],
        options={"require": ["sub", "ver", "type", "exp", "iat", "jti"]},
    )
    if payload.get("type") != "access":
        raise jwt.InvalidTokenError("Invalid token type")
    return payload


def generate_refresh_token() -> str:
    """Generate a cryptographically secure opaque refresh token."""
    return secrets.token_urlsafe(48)


def hash_refresh_token(raw_token: str) -> str:
    """Return the SHA-256 hex digest of a refresh token for database storage."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_mcp_confirmation_id(
    *,
    authorization_id: UUID,
    user_id: UUID,
    cart_id: UUID,
    cart_version: int,
    profile_version: int,
    expires_at: datetime,
    kind: Literal["primary", "secondary"] = "primary",
) -> str:
    """Create an opaque, expiring, user- and version-bound MCP confirmation ID."""
    settings = get_settings()
    now = datetime.now(UTC)
    token_type = "mcp_confirm_secondary" if kind == "secondary" else "mcp_confirm_primary"
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "auth_id": str(authorization_id),
        "cart_id": str(cart_id),
        "cv": int(cart_version),
        "pv": int(profile_version),
        "type": token_type,
        "jti": str(uuid4()),
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    return jwt.encode(payload, settings.secret_key, algorithm="HS256")


def decode_mcp_confirmation_id(
    token: str,
    *,
    expected_kind: Literal["primary", "secondary"] = "primary",
) -> dict[str, Any]:
    """Decode and validate an opaque MCP confirmation ID. Raises jwt.PyJWTError on failure."""
    settings = get_settings()
    expected_type = (
        "mcp_confirm_secondary" if expected_kind == "secondary" else "mcp_confirm_primary"
    )
    payload = jwt.decode(
        token,
        settings.secret_key,
        algorithms=["HS256"],
        options={"require": ["sub", "auth_id", "cart_id", "cv", "pv", "type", "exp", "iat", "jti"]},
    )
    if payload.get("type") != expected_type:
        raise jwt.InvalidTokenError("Invalid MCP confirmation ID type.")
    return payload
