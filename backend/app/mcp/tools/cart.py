from __future__ import annotations

from typing import Annotated

from fastapi import HTTPException
from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field, ValidationError

from app.mcp.auth import authenticate_mcp_user
from app.mcp.context import mcp_db_session
from app.mcp.errors import (
    MCPDomainError,
    MCPErrorCode,
    map_http_exception_to_tool_error,
    raise_mcp_error,
)
from app.mcp.schemas import AddToCartInput, CartOutput
from app.schemas.cart import MAX_ITEM_QUANTITY, AddCartItemRequest
from app.services.cart_service import add_item_to_cart, get_active_cart


def register_cart_tools(mcp: MCPServer) -> None:
    @mcp.tool(
        name="add_to_cart",
        description=(
            "Add a dish to the authenticated user's persistent cart with server-side "
            "pricing, single-restaurant, availability, dietary, and allergen checks."
        ),
    )
    def add_to_cart(
        dish_id: Annotated[str, Field(min_length=1, max_length=16)],
        quantity: Annotated[int, Field(ge=1, le=MAX_ITEM_QUANTITY)] = 1,
        expected_version: Annotated[int | None, Field(ge=1)] = None,
        ctx: Context | None = None,
    ) -> CartOutput:
        try:
            params = AddToCartInput(
                dish_id=dish_id,
                quantity=quantity,
                expected_version=expected_version,
            )
            with mcp_db_session() as db:
                user = authenticate_mcp_user(db, ctx)
                req = AddCartItemRequest(
                    dish_id=params.dish_id,
                    quantity=params.quantity,
                    expected_version=params.expected_version,
                )
                return add_item_to_cart(db, user, req)
        except ValidationError as exc:
            raise raise_mcp_error(MCPErrorCode.INVALID_ARGUMENT, str(exc)) from exc
        except MCPDomainError as exc:
            raise exc.to_tool_error() from exc
        except HTTPException as exc:
            raise map_http_exception_to_tool_error(exc) from exc
        except Exception as exc:
            raise raise_mcp_error(MCPErrorCode.INTERNAL_ERROR, "Unexpected error.") from exc

    @mcp.tool(
        name="view_cart",
        description="Retrieve the authenticated user's active cart and server-side totals.",
    )
    def view_cart(ctx: Context | None = None) -> CartOutput:
        try:
            with mcp_db_session() as db:
                user = authenticate_mcp_user(db, ctx)
                return get_active_cart(db, user)
        except MCPDomainError as exc:
            raise exc.to_tool_error() from exc
        except HTTPException as exc:
            raise map_http_exception_to_tool_error(exc) from exc
        except Exception as exc:
            raise raise_mcp_error(MCPErrorCode.INTERNAL_ERROR, "Unexpected error.") from exc
