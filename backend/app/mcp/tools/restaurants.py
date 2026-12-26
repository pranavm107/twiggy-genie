from __future__ import annotations

from typing import Annotated, Literal

from fastapi import HTTPException
from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field, ValidationError

from app.mcp.auth import authenticate_mcp_user, authenticate_optional_mcp_user
from app.mcp.context import mcp_db_session
from app.mcp.errors import (
    MCPDomainError,
    MCPErrorCode,
    map_http_exception_to_tool_error,
    raise_mcp_error,
)
from app.mcp.schemas import SearchRestaurantsInput, SearchRestaurantsOutput
from app.schemas.discovery import OperatingStatus, VegType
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
        q: Annotated[str | None, Field(min_length=1, max_length=100)] = None,
        city: Annotated[str | None, Field(min_length=1, max_length=80)] = None,
        cuisine: Annotated[str | None, Field(min_length=1, max_length=64)] = None,
        operating_status: OperatingStatus | None = None,
        min_rating: Annotated[float | None, Field(ge=0.0, le=5.0)] = None,
        veg_type: VegType | None = None,
        jain_friendly: bool | None = None,
        min_price_paise: Annotated[int | None, Field(ge=1)] = None,
        max_price_paise: Annotated[int | None, Field(ge=1)] = None,
        max_eta_minutes: Annotated[int | None, Field(ge=1)] = None,
        use_profile: bool = False,
        sort_by: Literal["relevance", "rating", "price_band", "name"] = "relevance",
        sort_order: Literal["asc", "desc"] = "desc",
        page: Annotated[int, Field(ge=1)] = 1,
        page_size: Annotated[int, Field(ge=1, le=100)] = 20,
        ctx: Context | None = None,
    ) -> SearchRestaurantsOutput:
        try:
            params = SearchRestaurantsInput(
                q=q,
                city=city,
                cuisine=cuisine,
                operating_status=operating_status,
                min_rating=min_rating,
                veg_type=veg_type,
                jain_friendly=jain_friendly,
                min_price_paise=min_price_paise,
                max_price_paise=max_price_paise,
                max_eta_minutes=max_eta_minutes,
                use_profile=use_profile,
                sort_by=sort_by,
                sort_order=sort_order,
                page=page,
                page_size=page_size,
            )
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
                        min_rating=params.min_rating,
                        veg_type=params.veg_type,
                        jain_friendly=params.jain_friendly,
                        max_price_paise=params.max_price_paise,
                        max_eta_minutes=params.max_eta_minutes,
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
                    min_rating=params.min_rating,
                    veg_type=params.veg_type,
                    jain_friendly=params.jain_friendly,
                    min_price_paise=params.min_price_paise,
                    max_price_paise=params.max_price_paise,
                    max_eta_minutes=params.max_eta_minutes,
                    sort_by=params.sort_by,
                    sort_order=params.sort_order,
                    page=params.page,
                    page_size=params.page_size,
                )
        except ValidationError as exc:
            raise raise_mcp_error(MCPErrorCode.INVALID_ARGUMENT, str(exc)) from exc
        except MCPDomainError as exc:
            raise exc.to_tool_error() from exc
        except HTTPException as exc:
            raise map_http_exception_to_tool_error(exc) from exc
        except Exception as exc:
            raise raise_mcp_error(MCPErrorCode.INTERNAL_ERROR, "Unexpected error.") from exc
