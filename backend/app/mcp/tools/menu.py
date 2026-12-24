from __future__ import annotations

from fastapi import HTTPException
from mcp.server.mcpserver import Context, MCPServer

from app.mcp.auth import authenticate_optional_mcp_user
from app.mcp.context import mcp_db_session
from app.mcp.errors import (
    MCPDomainError,
    MCPErrorCode,
    map_http_exception_to_tool_error,
    raise_mcp_error,
)
from app.mcp.schemas import GetMenuInput, GetMenuOutput
from app.services.discovery_service import get_restaurant_menu


def register_menu_tools(mcp: MCPServer) -> None:
    @mcp.tool(
        name="get_menu",
        description=(
            "Retrieve a restaurant's menu with dietary, price, availability, and "
            "fail-closed allergen verification metadata."
        ),
    )
    def get_menu(
        params: GetMenuInput,
        ctx: Context | None = None,
    ) -> GetMenuOutput:
        try:
            with mcp_db_session() as db:
                authenticate_optional_mcp_user(db, ctx)
                return get_restaurant_menu(
                    db,
                    params.restaurant_id,
                    q=params.q,
                    veg_type=params.veg_type,
                    jain_friendly=params.jain_friendly,
                    min_price_paise=params.min_price_paise,
                    max_price_paise=params.max_price_paise,
                    excluded_allergens=tuple(params.exclude_allergens),
                    sort_by=params.sort_by,
                    sort_order=params.sort_order,
                    page=params.page,
                    page_size=params.page_size,
                )
        except MCPDomainError as exc:
            raise exc.to_tool_error() from exc
        except HTTPException as exc:
            raise map_http_exception_to_tool_error(exc) from exc
        except Exception as exc:
            raise raise_mcp_error(MCPErrorCode.INTERNAL_ERROR, "Unexpected error.") from exc
