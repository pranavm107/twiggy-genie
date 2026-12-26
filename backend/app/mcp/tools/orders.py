from __future__ import annotations

from typing import Annotated
from uuid import UUID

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
from app.mcp.schemas import (
    CancelOrderInput,
    CancelOrderOutput,
    TrackOrderInput,
    TrackOrderOutput,
)
from app.services.order_lifecycle_service import (
    cancel_customer_order,
    get_customer_order_detail,
)


def register_order_tools(mcp: MCPServer) -> None:
    @mcp.tool(
        name="track_order",
        description=(
            "Retrieve the persisted lifecycle status, items, simulated ETA, and events "
            "for an authenticated user's order."
        ),
    )
    def track_order(
        order_id: UUID,
        ctx: Context | None = None,
    ) -> TrackOrderOutput:
        try:
            params = TrackOrderInput(order_id=order_id)
            with mcp_db_session() as db:
                user = authenticate_mcp_user(db, ctx)
                return get_customer_order_detail(db, params.order_id, user)
        except ValidationError as exc:
            raise raise_mcp_error(MCPErrorCode.INVALID_ARGUMENT, str(exc)) from exc
        except MCPDomainError as exc:
            raise exc.to_tool_error() from exc
        except HTTPException as exc:
            raise map_http_exception_to_tool_error(exc) from exc
        except Exception as exc:
            raise raise_mcp_error(MCPErrorCode.INTERNAL_ERROR, "Unexpected error.") from exc

    @mcp.tool(
        name="cancel_order",
        description=(
            "Cancel an eligible order (confirmed or accepted) for the authenticated owner "
            "with a mandatory reason."
        ),
    )
    def cancel_order(
        order_id: UUID,
        reason: Annotated[str, Field(min_length=3, max_length=255)],
        ctx: Context | None = None,
    ) -> CancelOrderOutput:
        try:
            params = CancelOrderInput(order_id=order_id, reason=reason)
            with mcp_db_session() as db:
                user = authenticate_mcp_user(db, ctx)
                return cancel_customer_order(db, params.order_id, user, params.reason)
        except ValidationError as exc:
            raise raise_mcp_error(MCPErrorCode.INVALID_ARGUMENT, str(exc)) from exc
        except MCPDomainError as exc:
            raise exc.to_tool_error() from exc
        except HTTPException as exc:
            raise map_http_exception_to_tool_error(exc) from exc
        except Exception as exc:
            raise raise_mcp_error(MCPErrorCode.INTERNAL_ERROR, "Unexpected error.") from exc
