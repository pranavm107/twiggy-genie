from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.database.session import get_db
from app.models.auth import User
from app.schemas.discovery import (
    AvailabilityStatus,
    DishListResponse,
    DishSummary,
    VegType,
)
from app.services.discovery_service import (
    discover_dishes,
    discover_personalized_dishes,
    get_dish_detail,
)

router = APIRouter(prefix="/api/v1/dishes", tags=["dishes"])


@router.get("", response_model=DishListResponse)
def list_dishes_endpoint(
    db: Annotated[Session, Depends(get_db)],
    q: str | None = Query(default=None, min_length=1, max_length=100),
    city: str | None = Query(default=None, min_length=1, max_length=80),
    cuisine: str | None = Query(default=None, min_length=1, max_length=64),
    restaurant_id: str | None = Query(default=None, min_length=1, max_length=16),
    veg_type: Annotated[VegType | None, Query()] = None,
    jain_friendly: bool | None = Query(default=None),
    min_rating: float | None = Query(default=None, ge=0.0, le=5.0),
    min_spice_level: int | None = Query(default=None, ge=0, le=5),
    max_spice_level: int | None = Query(default=None, ge=0, le=5),
    min_price_paise: int | None = Query(default=None, ge=1),
    max_price_paise: int | None = Query(default=None, ge=1),
    max_eta_minutes: int | None = Query(default=None, ge=1),
    availability_status: Annotated[AvailabilityStatus | None, Query()] = None,
    exclude_allergens: Annotated[list[str] | None, Query()] = None,
    sort_by: Literal["relevance", "price_paise", "rating", "prep_minutes", "name"] = Query(
        default="relevance"
    ),
    sort_order: Literal["asc", "desc"] = Query(default="desc"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> DishListResponse:
    return discover_dishes(
        db,
        q=q,
        city=city,
        cuisine=cuisine,
        restaurant_id=restaurant_id,
        veg_type=veg_type,
        jain_friendly=jain_friendly,
        min_rating=min_rating,
        min_spice_level=min_spice_level,
        max_spice_level=max_spice_level,
        min_price_paise=min_price_paise,
        max_price_paise=max_price_paise,
        max_eta_minutes=max_eta_minutes,
        availability_status=availability_status,
        excluded_allergens=tuple(exclude_allergens or ()),
        sort_by=sort_by,
        sort_order=sort_order,
        page=page,
        page_size=page_size,
    )


@router.get("/personalized", response_model=DishListResponse)
def list_personalized_dishes_endpoint(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    q: str | None = Query(default=None, min_length=1, max_length=100),
    city: str | None = Query(default=None, min_length=1, max_length=80),
    cuisine: str | None = Query(default=None, min_length=1, max_length=64),
    veg_type: Annotated[VegType | None, Query()] = None,
    jain_friendly: bool | None = Query(default=None),
    min_rating: float | None = Query(default=None, ge=0.0, le=5.0),
    min_spice_level: int | None = Query(default=None, ge=0, le=5),
    max_spice_level: int | None = Query(default=None, ge=0, le=5),
    max_price_paise: int | None = Query(default=None, ge=1),
    max_eta_minutes: int | None = Query(default=None, ge=1),
    exclude_allergens: Annotated[list[str] | None, Query()] = None,
    sort_by: Literal["relevance", "price_paise", "rating", "prep_minutes", "name"] = Query(
        default="relevance"
    ),
    sort_order: Literal["asc", "desc"] = Query(default="desc"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> DishListResponse:
    return discover_personalized_dishes(
        db,
        current_user,
        q=q,
        city=city,
        cuisine=cuisine,
        veg_type=veg_type,
        jain_friendly=jain_friendly,
        min_rating=min_rating,
        min_spice_level=min_spice_level,
        max_spice_level=max_spice_level,
        max_price_paise=max_price_paise,
        max_eta_minutes=max_eta_minutes,
        excluded_allergens=tuple(exclude_allergens or ()),
        sort_by=sort_by,
        sort_order=sort_order,
        page=page,
        page_size=page_size,
    )


@router.get("/{dish_id}", response_model=DishSummary)
def get_dish_endpoint(
    dish_id: str,
    db: Annotated[Session, Depends(get_db)],
) -> DishSummary:
    return get_dish_detail(db, dish_id)
