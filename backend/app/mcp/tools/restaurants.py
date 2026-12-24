from __future__ import annotations

from fastapi import HTTPException
from mcp.server.mcpserver import Context, MCPServer

from app.mcp.auth import authenticate_mcp_user, authenticate_optional_mcp_user
from app.mcp.context import mcp_db_session
from app.mcp.errors import (
    MCPDomainError,
    MCPErrorCode,
    map_http_exception_to_tool_error,
    raise_mcp_error,
)
from app.mcp.schemas import SearchRestaurantsInput, SearchRestaurantsOutput
from app.services.discovery_service import discover_personalized_restaurants, discover_restaurants


def register_restaurant_tools(mcp: MCPServer) -> None:
    @mcp.tool(
        name="search_restaurants",
        description=(
            "Search restaurants by query, city, cuisine, operating status, price range, "
            "or authenticated user dietary/allergen profile."
        ),
    )
    def search_restaurants(
        params: SearchRestaurantsInput,
        ctx: Context | None = None,
    ) -> SearchRestaurantsOutput:
        try:
            with mcp_db_session() as db:
                if params.use_profile:
                    user = authenticate_mcp_user(db, ctx)
                    return discover_personalized_restaurants(
                        db,
                        user,
                        q=params.q,
                        city=params.city,
                        cuisine=params.cuisine,
                        operating_status=params.operating_status,
                        max_price_paise=params.max_price_paise,
                        sort_by=params.sort_by,
                        sort_order=params.sort_order,
                        page=params.page,
                        page_size=params.page_size,
                    )

                authenticate_optional_mcp_user(db, ctx)
                return discover_restaurants(
                    db,
                    q=params.q,
                    city=params.city,
                    cuisine=params.cuisine,
                    operating_status=params.operating_status,
                    min_price_paise=params.min_price_paise,
                    max_price_paise=params.max_price_paise,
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
