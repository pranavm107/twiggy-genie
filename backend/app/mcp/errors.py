from __future__ import annotations

import json
from enum import StrEnum
from typing import Any

from fastapi import HTTPException
from mcp.server.mcpserver.exceptions import ToolError


class MCPErrorCode(StrEnum):
    AUTHENTICATION_REQUIRED = "AUTHENTICATION_REQUIRED"
    INVALID_CREDENTIALS = "INVALID_CREDENTIALS"
    RESOURCE_NOT_FOUND = "RESOURCE_NOT_FOUND"
    RESOURCE_FORBIDDEN = "RESOURCE_FORBIDDEN"
    INVALID_ARGUMENT = "INVALID_ARGUMENT"
    CART_VALIDATION_FAILED = "CART_VALIDATION_FAILED"
    RESTAURANT_UNAVAILABLE = "RESTAURANT_UNAVAILABLE"
    DISH_UNAVAILABLE = "DISH_UNAVAILABLE"
    DIETARY_RESTRICTION_FAILED = "DIETARY_RESTRICTION_FAILED"
    ALLERGEN_VALIDATION_FAILED = "ALLERGEN_VALIDATION_FAILED"
    PREVIEW_EXPIRED = "PREVIEW_EXPIRED"
    STALE_CART = "STALE_CART"
    PRICE_CHANGED = "PRICE_CHANGED"
    CONFIRMATION_REQUIRED = "CONFIRMATION_REQUIRED"
    SECONDARY_CONFIRMATION_REQUIRED = "SECONDARY_CONFIRMATION_REQUIRED"
    CONFIRMATION_REPLAYED = "CONFIRMATION_REPLAYED"
    INVALID_ORDER_STATE = "INVALID_ORDER_STATE"
    RATE_LIMITED = "RATE_LIMITED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class MCPDomainError(Exception):
    """Structured domain error raised inside MCP adapters before ToolError conversion."""

    def __init__(self, code: MCPErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def to_tool_error(self) -> ToolError:
        return ToolError(json.dumps({"code": self.code.value, "message": self.message}))


def raise_mcp_error(code: MCPErrorCode, message: str) -> ToolError:
    return ToolError(json.dumps({"code": code.value, "message": message}))


_DETAIL_CODE_MAP: dict[str, MCPErrorCode] = {
    "ALLERGEN_VALIDATION_FAILED": MCPErrorCode.ALLERGEN_VALIDATION_FAILED,
    "DIETARY_RESTRICTION_FAILED": MCPErrorCode.DIETARY_RESTRICTION_FAILED,
    "RESTAURANT_UNAVAILABLE": MCPErrorCode.RESTAURANT_UNAVAILABLE,
    "DISH_UNAVAILABLE": MCPErrorCode.DISH_UNAVAILABLE,
    "PREVIEW_EXPIRED": MCPErrorCode.PREVIEW_EXPIRED,
    "AUTHORIZATION_EXPIRED": MCPErrorCode.PREVIEW_EXPIRED,
    "STALE_CART": MCPErrorCode.STALE_CART,
    "CART_VERSION_CONFLICT": MCPErrorCode.STALE_CART,
    "PRICE_CHANGED": MCPErrorCode.PRICE_CHANGED,
    "CONFIRMATION_REQUIRED": MCPErrorCode.CONFIRMATION_REQUIRED,
    "HUMAN_APPROVAL_REQUIRED": MCPErrorCode.CONFIRMATION_REQUIRED,
    "SECONDARY_CONFIRMATION_REQUIRED": MCPErrorCode.SECONDARY_CONFIRMATION_REQUIRED,
    "SECOND_CONFIRMATION_REQUIRED": MCPErrorCode.SECONDARY_CONFIRMATION_REQUIRED,
    "AUTHORIZATION_ALREADY_CONSUMED": MCPErrorCode.CONFIRMATION_REPLAYED,
    "REPLAY_DETECTED": MCPErrorCode.CONFIRMATION_REPLAYED,
    "CONFIRMATION_REPLAYED": MCPErrorCode.CONFIRMATION_REPLAYED,
    "INVALID_CONFIRMATION_TOKEN": MCPErrorCode.INVALID_CREDENTIALS,
    "INVALID_CONFIRMATION_ID": MCPErrorCode.INVALID_CREDENTIALS,
    "CART_VERSION_MISMATCH": MCPErrorCode.STALE_CART,
    "PROFILE_VERSION_MISMATCH": MCPErrorCode.STALE_CART,
    "AUTHORIZATION_REVOKED": MCPErrorCode.STALE_CART,
    "RESTAURANT_CLOSED": MCPErrorCode.RESTAURANT_UNAVAILABLE,
    "INVALID_STATE_TRANSITION": MCPErrorCode.INVALID_ORDER_STATE,
    "ORDER_NOT_FOUND": MCPErrorCode.RESOURCE_NOT_FOUND,
    "AUTHORIZATION_NOT_FOUND": MCPErrorCode.RESOURCE_NOT_FOUND,
    "FORBIDDEN_RESTAURANT_ACTOR": MCPErrorCode.RESOURCE_FORBIDDEN,
    "FORBIDDEN_DELIVERY_ACTOR": MCPErrorCode.RESOURCE_FORBIDDEN,
    "IDEMPOTENCY_KEY_CONFLICT": MCPErrorCode.INVALID_ARGUMENT,
}


def map_http_exception_to_tool_error(exc: HTTPException) -> ToolError:
    """Map FastAPI HTTPException from shared domain services to structured MCP ToolError."""
    detail: Any = exc.detail
    raw_code = ""
    message = "Request failed."

    if isinstance(detail, dict):
        raw_code = str(detail.get("code", "")).upper()
        message = str(detail.get("message", message))
    elif isinstance(detail, str):
        message = detail

    if raw_code in _DETAIL_CODE_MAP:
        return raise_mcp_error(_DETAIL_CODE_MAP[raw_code], message)

    msg_lower = message.lower()
    if exc.status_code == 401:
        return raise_mcp_error(MCPErrorCode.INVALID_CREDENTIALS, message)
    if exc.status_code == 403:
        return raise_mcp_error(MCPErrorCode.RESOURCE_FORBIDDEN, message)
    if exc.status_code == 404:
        return raise_mcp_error(MCPErrorCode.RESOURCE_NOT_FOUND, message)
    if exc.status_code == 429:
        return raise_mcp_error(MCPErrorCode.RATE_LIMITED, message)

    if "allergen" in msg_lower:
        return raise_mcp_error(MCPErrorCode.ALLERGEN_VALIDATION_FAILED, message)
    if "dietary" in msg_lower or "jain" in msg_lower or "vegetarian" in msg_lower:
        return raise_mcp_error(MCPErrorCode.DIETARY_RESTRICTION_FAILED, message)
    if "already been consumed" in msg_lower or "replayed" in msg_lower:
        return raise_mcp_error(MCPErrorCode.CONFIRMATION_REPLAYED, message)
    if "price" in msg_lower and "changed" in msg_lower:
        return raise_mcp_error(MCPErrorCode.PRICE_CHANGED, message)
    if "expired" in msg_lower:
        return raise_mcp_error(MCPErrorCode.PREVIEW_EXPIRED, message)
    if "version conflict" in msg_lower or "stale" in msg_lower:
        return raise_mcp_error(MCPErrorCode.STALE_CART, message)
    if "restaurant" in msg_lower and (
        "closed" in msg_lower or "open" in msg_lower or "operating_status" in msg_lower
    ):
        return raise_mcp_error(MCPErrorCode.RESTAURANT_UNAVAILABLE, message)
    if "dish" in msg_lower and "available" in msg_lower:
        return raise_mcp_error(MCPErrorCode.DISH_UNAVAILABLE, message)
    if "cart" in msg_lower or "single-restaurant" in msg_lower:
        return raise_mcp_error(MCPErrorCode.CART_VALIDATION_FAILED, message)
    if exc.status_code == 422:
        return raise_mcp_error(MCPErrorCode.INVALID_ARGUMENT, message)
    if exc.status_code == 409:
        return raise_mcp_error(MCPErrorCode.INVALID_ORDER_STATE, message)

    return raise_mcp_error(MCPErrorCode.INVALID_ARGUMENT, message)
