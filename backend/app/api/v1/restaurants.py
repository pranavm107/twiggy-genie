from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.database.session import get_db
from app.models.auth import User
from app.schemas.discovery import (
    OperatingStatus,
    RestaurantListResponse,
    RestaurantMenuResponse,
    RestaurantSummary,
    VegType,
)
from app.services.discovery_service import (
    discover_personalized_restaurants,
    discover_restaurants,
    get_restaurant_detail,
    get_restaurant_menu,
)

router = APIRouter(prefix="/api/v1/restaurants", tags=["restaurants"])


@router.get("", response_model=RestaurantListResponse)
def list_restaurants_endpoint(
    db: Annotated[Session, Depends(get_db)],
    q: str | None = Query(default=None, min_length=1, max_length=100),
    city: str | None = Query(default=None, min_length=1, max_length=80),
    cuisine: str | None = Query(default=None, min_length=1, max_length=64),
    operating_status: Annotated[OperatingStatus | None, Query()] = None,
    min_rating: float | None = Query(default=None, ge=0.0, le=5.0),
    veg_type: Annotated[VegType | None, Query()] = None,
    jain_friendly: bool | None = Query(default=None),
    min_price_paise: int | None = Query(default=None, ge=1),
    max_price_paise: int | None = Query(default=None, ge=1),
    max_eta_minutes: int | None = Query(default=None, ge=1),
    sort_by: Literal["relevance", "rating", "price_band", "name"] = Query(default="relevance"),
    sort_order: Literal["asc", "desc"] = Query(default="desc"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> RestaurantListResponse:
    return discover_restaurants(
        db,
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
        sort_by=sort_by,
        sort_order=sort_order,
        page=page,
        page_size=page_size,
    )


@router.get("/personalized", response_model=RestaurantListResponse)
def list_personalized_restaurants_endpoint(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    q: str | None = Query(default=None, min_length=1, max_length=100),
    city: str | None = Query(default=None, min_length=1, max_length=80),
    cuisine: str | None = Query(default=None, min_length=1, max_length=64),
    operating_status: Annotated[OperatingStatus | None, Query()] = None,
    min_rating: float | None = Query(default=None, ge=0.0, le=5.0),
    veg_type: Annotated[VegType | None, Query()] = None,
    jain_friendly: bool | None = Query(default=None),
    max_price_paise: int | None = Query(default=None, ge=1),
    max_eta_minutes: int | None = Query(default=None, ge=1),
    sort_by: Literal["relevance", "rating", "price_band", "name"] = Query(default="relevance"),
    sort_order: Literal["asc", "desc"] = Query(default="desc"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> RestaurantListResponse:
    return discover_personalized_restaurants(
        db,
        current_user,
        q=q,
        city=city,
        cuisine=cuisine,
        operating_status=operating_status,
        min_rating=min_rating,
        veg_type=veg_type,
        jain_friendly=jain_friendly,
        max_price_paise=max_price_paise,
        max_eta_minutes=max_eta_minutes,
        sort_by=sort_by,
        sort_order=sort_order,
        page=page,
        page_size=page_size,
    )


@router.get("/{restaurant_id}", response_model=RestaurantSummary)
def get_restaurant_endpoint(
    restaurant_id: str,
    db: Annotated[Session, Depends(get_db)],
) -> RestaurantSummary:
    return get_restaurant_detail(db, restaurant_id)


@router.get("/{restaurant_id}/menu", response_model=RestaurantMenuResponse)
def get_restaurant_menu_endpoint(
    restaurant_id: str,
    db: Annotated[Session, Depends(get_db)],
    q: str | None = Query(default=None, min_length=1, max_length=100),
    veg_type: Annotated[VegType | None, Query()] = None,
    jain_friendly: bool | None = Query(default=None),
    min_rating: float | None = Query(default=None, ge=0.0, le=5.0),
    min_spice_level: int | None = Query(default=None, ge=0, le=5),
    max_spice_level: int | None = Query(default=None, ge=0, le=5),
    min_price_paise: int | None = Query(default=None, ge=1),
    max_price_paise: int | None = Query(default=None, ge=1),
    max_eta_minutes: int | None = Query(default=None, ge=1),
    exclude_allergens: Annotated[list[str] | None, Query()] = None,
    sort_by: Literal["relevance", "price_paise", "rating", "prep_minutes", "name"] = Query(
        default="relevance"
    ),
    sort_order: Literal["asc", "desc"] = Query(default="desc"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> RestaurantMenuResponse:
    return get_restaurant_menu(
        db,
        restaurant_id,
        q=q,
        veg_type=veg_type,
        jain_friendly=jain_friendly,
        min_rating=min_rating,
        min_spice_level=min_spice_level,
        max_spice_level=max_spice_level,
        min_price_paise=min_price_paise,
        max_price_paise=max_price_paise,
        max_eta_minutes=max_eta_minutes,
        excluded_allergens=tuple(exclude_allergens or ()),
        sort_by=sort_by,
        sort_order=sort_order,
        page=page,
        page_size=page_size,
    )
