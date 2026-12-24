from __future__ import annotations

from uuid import UUID

import jwt
from mcp.server.mcpserver import Context
from sqlalchemy.orm import Session

from app.core.security import decode_access_token
from app.mcp.errors import MCPDomainError, MCPErrorCode
from app.models.auth import User


def _extract_bearer_token(ctx: Context | None) -> str | None:
    if ctx is None:
        return None
    headers = ctx.headers
    if not headers:
        return None
    auth_header = headers.get("authorization") or headers.get("Authorization")
    if auth_header is None:
        return None
    parts = auth_header.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise MCPDomainError(
            MCPErrorCode.INVALID_CREDENTIALS,
            "Malformed Authorization header; expected 'Bearer <token>'.",
        )
    return parts[1].strip()


def authenticate_mcp_user(db: Session, ctx: Context | None) -> User:
    """Resolve and verify the active User from the per-request Bearer JWT."""
    raw_token = _extract_bearer_token(ctx)
    if raw_token is None:
        raise MCPDomainError(
            MCPErrorCode.AUTHENTICATION_REQUIRED,
            "Bearer JWT authentication is required for this tool.",
        )
    return _verify_token_to_user(db, raw_token)


def authenticate_optional_mcp_user(db: Session, ctx: Context | None) -> User | None:
    """Validate Bearer JWT if Authorization header is present; return None when omitted."""
    raw_token = _extract_bearer_token(ctx)
    if raw_token is None:
        return None
    return _verify_token_to_user(db, raw_token)


def _verify_token_to_user(db: Session, raw_token: str) -> User:
    try:
        payload = decode_access_token(raw_token)
        user_id = UUID(str(payload["sub"]))
        token_version = int(payload["ver"])
    except (jwt.PyJWTError, ValueError, KeyError, TypeError) as exc:
        raise MCPDomainError(
            MCPErrorCode.INVALID_CREDENTIALS,
            "Invalid or expired access token.",
        ) from exc

    user = db.get(User, user_id)
    if user is None or user.status != "active" or user.token_version != token_version:
        raise MCPDomainError(
            MCPErrorCode.INVALID_CREDENTIALS,
            "Invalid, expired, or revoked access token.",
        )
    return user
