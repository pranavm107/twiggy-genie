from __future__ import annotations

from typing import Annotated, Literal

from fastapi import HTTPException
from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field, ValidationError

from app.mcp.auth import authenticate_optional_mcp_user
from app.mcp.context import mcp_db_session
from app.mcp.errors import (
    MCPDomainError,
    MCPErrorCode,
    map_http_exception_to_tool_error,
    raise_mcp_error,
)
from app.mcp.schemas import GetMenuInput, GetMenuOutput
from app.schemas.discovery import VegType
from app.services.auth_service import get_or_create_profile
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
        restaurant_id: Annotated[str, Field(min_length=1, max_length=16)],
        q: Annotated[str | None, Field(min_length=1, max_length=100)] = None,
        veg_type: VegType | None = None,
        jain_friendly: bool | None = None,
        min_rating: Annotated[float | None, Field(ge=0.0, le=5.0)] = None,
        min_spice_level: Annotated[int | None, Field(ge=0, le=5)] = None,
        max_spice_level: Annotated[int | None, Field(ge=0, le=5)] = None,
        min_price_paise: Annotated[int | None, Field(ge=1)] = None,
        max_price_paise: Annotated[int | None, Field(ge=1)] = None,
        max_eta_minutes: Annotated[int | None, Field(ge=1)] = None,
        exclude_allergens: Annotated[list[str], Field(max_length=20)] | None = None,
        sort_by: Literal[
            "relevance", "price_paise", "rating", "prep_minutes", "name"
        ] = "relevance",
        sort_order: Literal["asc", "desc"] = "desc",
        page: Annotated[int, Field(ge=1)] = 1,
        page_size: Annotated[int, Field(ge=1, le=100)] = 20,
        ctx: Context | None = None,
    ) -> GetMenuOutput:
        try:
            params = GetMenuInput(
                restaurant_id=restaurant_id,
                q=q,
                veg_type=veg_type,
                jain_friendly=jain_friendly,
                min_rating=min_rating,
                min_spice_level=min_spice_level,
                max_spice_level=max_spice_level,
                min_price_paise=min_price_paise,
                max_price_paise=max_price_paise,
                max_eta_minutes=max_eta_minutes,
                exclude_allergens=exclude_allergens or [],
                sort_by=sort_by,
                sort_order=sort_order,
                page=page,
                page_size=page_size,
            )
            with mcp_db_session() as db:
                user = authenticate_optional_mcp_user(db, ctx)
                effective_veg = params.veg_type
                effective_jain = params.jain_friendly
                merged_allergens = tuple(params.exclude_allergens)

                if user is not None:
                    profile = get_or_create_profile(db, user.id)
                    diet_strictness = {"veg": 3, "egg": 2, "nonveg": 1, "unknown": 0}
                    if effective_veg is not None:
                        if diet_strictness.get(effective_veg, 0) < diet_strictness.get(
                            profile.diet_preference, 0
                        ):
                            raise HTTPException(
                                status_code=422,
                                detail=(
                                    "Request veg_type cannot weaken your saved dietary preference."
                                ),
                            )
                    elif profile.diet_preference in ("veg", "egg"):
                        effective_veg = profile.diet_preference  # type: ignore[assignment]

                    if profile.jain_friendly and params.jain_friendly is False:
                        raise HTTPException(
                            status_code=422,
                            detail=(
                                "Request jain_friendly=false cannot weaken your saved "
                                "Jain preference."
                            ),
                        )
                    effective_jain = True if profile.jain_friendly else params.jain_friendly
                    merged_allergens = tuple(
                        sorted(
                            {a.strip().lower() for a in profile.allergen_preferences if a.strip()}
                            | {a.strip().lower() for a in params.exclude_allergens if a.strip()}
                        )
                    )

                return get_restaurant_menu(
                    db,
                    params.restaurant_id,
                    q=params.q,
                    veg_type=effective_veg,
                    jain_friendly=effective_jain,
                    min_rating=params.min_rating,
                    min_spice_level=params.min_spice_level,
                    max_spice_level=params.max_spice_level,
                    min_price_paise=params.min_price_paise,
                    max_price_paise=params.max_price_paise,
                    max_eta_minutes=params.max_eta_minutes,
                    excluded_allergens=merged_allergens,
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
