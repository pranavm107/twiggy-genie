from __future__ import annotations

import math
from typing import Literal

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.auth import User
from app.models.catalog import Dish, Restaurant
from app.repositories.discovery_repo import (
    DishQuery,
    RestaurantQuery,
    get_dish_by_id,
    get_restaurant_by_id,
    list_dishes,
    list_restaurants,
)
from app.schemas.discovery import (
    AllergenInfo,
    AllergenSafetySummary,
    DishListResponse,
    DishSummary,
    MenuCategoryGroup,
    PaginationMeta,
    RestaurantListResponse,
    RestaurantMenuResponse,
    RestaurantSummary,
)
from app.services.auth_service import get_or_create_profile
from app.services.delivery_simulation_service import (
    estimate_dish_eta_minutes,
    estimate_restaurant_travel,
)


def _validate_filter_ranges(
    *,
    min_price_paise: int | None = None,
    max_price_paise: int | None = None,
    min_spice_level: int | None = None,
    max_spice_level: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
) -> None:
    if (
        min_price_paise is not None
        and max_price_paise is not None
        and min_price_paise > max_price_paise
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="min_price_paise cannot exceed max_price_paise.",
        )
    if (
        min_spice_level is not None
        and max_spice_level is not None
        and min_spice_level > max_spice_level
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="min_spice_level cannot exceed max_spice_level.",
        )
    if min_rating is not None and not (0.0 <= min_rating <= 5.0):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="min_rating must be between 0.0 and 5.0.",
        )
    if max_eta_minutes is not None and max_eta_minutes < 1:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="max_eta_minutes must be >= 1.",
        )


def _pagination_meta(page: int, page_size: int, total_items: int) -> PaginationMeta:
    total_pages = math.ceil(total_items / page_size) if total_items > 0 else 0
    return PaginationMeta(
        page=page,
        page_size=page_size,
        total_items=total_items,
        total_pages=total_pages,
    )


def _to_restaurant_summary(restaurant: Restaurant) -> RestaurantSummary:
    travel = estimate_restaurant_travel(restaurant)
    return RestaurantSummary(
        id=restaurant.id,
        name=restaurant.name,
        city=restaurant.city,
        cuisine=restaurant.cuisine.name,
        description=restaurant.description,
        lat=restaurant.lat,
        lng=restaurant.lng,
        rating=restaurant.rating,
        open_hours=restaurant.open_hours,
        operating_status=restaurant.operating_status,  # type: ignore[arg-type]
        price_band=restaurant.price_band,
        estimated_travel_minutes=travel.travel_minutes,
        eta_is_simulated=True,
        eta_source=travel.source,
    )


def _build_allergen_safety(
    dish: Dish, excluded_allergens: tuple[str, ...]
) -> AllergenSafetySummary:
    if not excluded_allergens:
        note = (
            "Verified complete allergen profile."
            if dish.allergen_metadata_status == "verified_complete"
            else "Allergen metadata is partial or unverified; verify before ordering."
        )
        return AllergenSafetySummary(
            status=dish.allergen_metadata_status,  # type: ignore[arg-type]
            is_safe_for_restrictions=None,
            verification_source=dish.allergen_verification_source,
            verified_at=dish.allergen_verified_at,
            note=note,
        )

    restricted = {c.strip().lower() for c in excluded_allergens if c.strip()}
    if dish.allergen_metadata_status != "verified_complete":
        return AllergenSafetySummary(
            status=dish.allergen_metadata_status,  # type: ignore[arg-type]
            is_safe_for_restrictions=False,
            verification_source=dish.allergen_verification_source,
            verified_at=dish.allergen_verified_at,
            note="Fail-closed: allergen profile is not verified complete for your restrictions.",
        )

    verified_absent_codes = {
        link.allergen.code for link in dish.allergen_links if link.status == "absent_verified"
    }
    if not restricted.issubset(verified_absent_codes):
        return AllergenSafetySummary(
            status=dish.allergen_metadata_status,  # type: ignore[arg-type]
            is_safe_for_restrictions=False,
            verification_source=dish.allergen_verification_source,
            verified_at=dish.allergen_verified_at,
            note=(
                "Excluded: restricted allergen is present, unknown, or missing "
                "explicit verified-absent confirmation."
            ),
        )

    return AllergenSafetySummary(
        status="verified_complete",
        is_safe_for_restrictions=True,
        verification_source=dish.allergen_verification_source,
        verified_at=dish.allergen_verified_at,
        note="Verified complete allergen metadata confirms restricted allergens are absent.",
    )


def _to_dish_summary(dish: Dish, excluded_allergens: tuple[str, ...] = ()) -> DishSummary:
    travel = estimate_restaurant_travel(dish.restaurant)
    total_eta = estimate_dish_eta_minutes(dish.prep_minutes, travel.travel_minutes)
    allergens = sorted(
        [
            AllergenInfo(
                code=link.allergen.code,
                display_name=link.allergen.display_name,
                status=link.status,  # type: ignore[arg-type]
            )
            for link in dish.allergen_links
        ],
        key=lambda a: a.code,
    )
    return DishSummary(
        id=dish.id,
        restaurant_id=dish.restaurant_id,
        restaurant_name=dish.restaurant.name,
        city=dish.restaurant.city,
        name=dish.name,
        category="unknown",
        veg_type=dish.veg_type,  # type: ignore[arg-type]
        jain_friendly=dish.jain_friendly,
        spice_level=dish.spice_level,
        price_paise=dish.price_paise,
        prep_minutes=dish.prep_minutes,
        estimated_travel_minutes=travel.travel_minutes,
        estimated_eta_minutes=total_eta,
        eta_is_simulated=True,
        rating=dish.rating,
        availability_status=dish.availability_status,  # type: ignore[arg-type]
        allergens=allergens,
        allergen_safety=_build_allergen_safety(dish, excluded_allergens),
    )


def discover_restaurants(
    db: Session,
    *,
    q: str | None = None,
    city: str | None = None,
    cuisine: str | None = None,
    operating_status: Literal["open", "closed", "unknown"] | None = None,
    min_rating: float | None = None,
    veg_type: Literal["veg", "egg", "nonveg", "unknown"] | None = None,
    jain_friendly: bool | None = None,
    min_price_paise: int | None = None,
    max_price_paise: int | None = None,
    max_eta_minutes: int | None = None,
    sort_by: Literal["relevance", "rating", "price_band", "name"] = "relevance",
    sort_order: Literal["asc", "desc"] = "desc",
    page: int = 1,
    page_size: int = 20,
) -> RestaurantListResponse:
    _validate_filter_ranges(
        min_price_paise=min_price_paise,
        max_price_paise=max_price_paise,
        min_rating=min_rating,
        max_eta_minutes=max_eta_minutes,
    )
    query = RestaurantQuery(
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
    items, total = list_restaurants(db, query)
    return RestaurantListResponse(
        items=[_to_restaurant_summary(r) for r in items],
        pagination=_pagination_meta(page, page_size, total),
        applied_filters={
            "q": q,
            "city": city,
            "cuisine": cuisine,
            "operating_status": operating_status,
            "min_rating": min_rating,
            "veg_type": veg_type,
            "jain_friendly": jain_friendly,
            "min_price_paise": min_price_paise,
            "max_price_paise": max_price_paise,
            "max_eta_minutes": max_eta_minutes,
            "sort_by": sort_by,
            "sort_order": sort_order,
        },
    )


def get_restaurant_detail(db: Session, restaurant_id: str) -> RestaurantSummary:
    restaurant = get_restaurant_by_id(db, restaurant_id)
    if restaurant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Restaurant '{restaurant_id}' not found.",
        )
    return _to_restaurant_summary(restaurant)


def get_restaurant_menu(
    db: Session,
    restaurant_id: str,
    *,
    q: str | None = None,
    veg_type: Literal["veg", "egg", "nonveg", "unknown"] | None = None,
    jain_friendly: bool | None = None,
    min_rating: float | None = None,
    min_spice_level: int | None = None,
    max_spice_level: int | None = None,
    min_price_paise: int | None = None,
    max_price_paise: int | None = None,
    max_eta_minutes: int | None = None,
    excluded_allergens: tuple[str, ...] = (),
    sort_by: Literal["relevance", "price_paise", "rating", "prep_minutes", "name"] = "relevance",
    sort_order: Literal["asc", "desc"] = "desc",
    page: int = 1,
    page_size: int = 20,
) -> RestaurantMenuResponse:
    _validate_filter_ranges(
        min_price_paise=min_price_paise,
        max_price_paise=max_price_paise,
        min_spice_level=min_spice_level,
        max_spice_level=max_spice_level,
        min_rating=min_rating,
        max_eta_minutes=max_eta_minutes,
    )
    restaurant = get_restaurant_by_id(db, restaurant_id)
    if restaurant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Restaurant '{restaurant_id}' not found.",
        )

    query = DishQuery(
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
        excluded_allergens=excluded_allergens,
        sort_by=sort_by,
        sort_order=sort_order,
        page=page,
        page_size=page_size,
    )
    items, total = list_dishes(db, query)
    dish_summaries = [_to_dish_summary(d, excluded_allergens) for d in items]
    categories = (
        [MenuCategoryGroup(category="unknown", dishes=dish_summaries)] if dish_summaries else []
    )
    return RestaurantMenuResponse(
        restaurant=_to_restaurant_summary(restaurant),
        categories=categories,
        pagination=_pagination_meta(page, page_size, total),
        applied_filters={
            "q": q,
            "veg_type": veg_type,
            "jain_friendly": jain_friendly,
            "min_rating": min_rating,
            "min_spice_level": min_spice_level,
            "max_spice_level": max_spice_level,
            "min_price_paise": min_price_paise,
            "max_price_paise": max_price_paise,
            "max_eta_minutes": max_eta_minutes,
            "excluded_allergens": list(excluded_allergens),
            "sort_by": sort_by,
            "sort_order": sort_order,
        },
    )


def discover_dishes(
    db: Session,
    *,
    q: str | None = None,
    city: str | None = None,
    cuisine: str | None = None,
    restaurant_id: str | None = None,
    veg_type: Literal["veg", "egg", "nonveg", "unknown"] | None = None,
    jain_friendly: bool | None = None,
    min_rating: float | None = None,
    min_spice_level: int | None = None,
    max_spice_level: int | None = None,
    min_price_paise: int | None = None,
    max_price_paise: int | None = None,
    max_eta_minutes: int | None = None,
    availability_status: Literal["available", "unavailable", "unknown"] | None = None,
    excluded_allergens: tuple[str, ...] = (),
    sort_by: Literal["relevance", "price_paise", "rating", "prep_minutes", "name"] = "relevance",
    sort_order: Literal["asc", "desc"] = "desc",
    page: int = 1,
    page_size: int = 20,
) -> DishListResponse:
    _validate_filter_ranges(
        min_price_paise=min_price_paise,
        max_price_paise=max_price_paise,
        min_spice_level=min_spice_level,
        max_spice_level=max_spice_level,
        min_rating=min_rating,
        max_eta_minutes=max_eta_minutes,
    )
    query = DishQuery(
        restaurant_id=restaurant_id,
        q=q,
        city=city,
        cuisine=cuisine,
        veg_type=veg_type,
        jain_friendly=jain_friendly,
        min_rating=min_rating,
        min_spice_level=min_spice_level,
        max_spice_level=max_spice_level,
        min_price_paise=min_price_paise,
        max_price_paise=max_price_paise,
        max_eta_minutes=max_eta_minutes,
        availability_status=availability_status,
        excluded_allergens=excluded_allergens,
        sort_by=sort_by,
        sort_order=sort_order,
        page=page,
        page_size=page_size,
    )
    items, total = list_dishes(db, query)
    return DishListResponse(
        items=[_to_dish_summary(d, excluded_allergens) for d in items],
        pagination=_pagination_meta(page, page_size, total),
        applied_filters={
            "q": q,
            "city": city,
            "cuisine": cuisine,
            "restaurant_id": restaurant_id,
            "veg_type": veg_type,
            "jain_friendly": jain_friendly,
            "min_rating": min_rating,
            "min_spice_level": min_spice_level,
            "max_spice_level": max_spice_level,
            "min_price_paise": min_price_paise,
            "max_price_paise": max_price_paise,
            "max_eta_minutes": max_eta_minutes,
            "availability_status": availability_status,
            "excluded_allergens": list(excluded_allergens),
            "sort_by": sort_by,
            "sort_order": sort_order,
        },
    )


def get_dish_detail(db: Session, dish_id: str) -> DishSummary:
    dish = get_dish_by_id(db, dish_id)
    if dish is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Dish '{dish_id}' not found.",
        )
    return _to_dish_summary(dish)


def discover_personalized_dishes(
    db: Session,
    current_user: User,
    *,
    q: str | None = None,
    city: str | None = None,
    cuisine: str | None = None,
    veg_type: Literal["veg", "egg", "nonveg", "unknown"] | None = None,
    jain_friendly: bool | None = None,
    min_rating: float | None = None,
    min_spice_level: int | None = None,
    max_spice_level: int | None = None,
    max_price_paise: int | None = None,
    max_eta_minutes: int | None = None,
    excluded_allergens: tuple[str, ...] = (),
    sort_by: Literal["relevance", "price_paise", "rating", "prep_minutes", "name"] = "relevance",
    sort_order: Literal["asc", "desc"] = "desc",
    page: int = 1,
    page_size: int = 20,
) -> DishListResponse:
    """Personalized dish discovery enforcing saved profile dietary & allergen rules."""
    profile = get_or_create_profile(db, current_user.id)

    diet_strictness = {"veg": 3, "egg": 2, "nonveg": 1, "unknown": 0}
    if veg_type is not None:
        if diet_strictness[veg_type] < diet_strictness.get(profile.diet_preference, 0):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Request veg_type cannot weaken your saved dietary preference.",
            )
        effective_veg = veg_type
    else:
        effective_veg = profile.diet_preference

    if profile.jain_friendly and jain_friendly is False:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Request jain_friendly=false cannot weaken your saved Jain preference.",
        )

    effective_city = city or profile.city
    effective_jain = jain_friendly if jain_friendly is not None else profile.jain_friendly
    effective_max_price = max_price_paise or profile.budget_paise

    # Never allow request parameters to weaken saved allergen restrictions
    merged_allergens = tuple(
        sorted(
            {a.strip().lower() for a in profile.allergen_preferences if a.strip()}
            | {a.strip().lower() for a in excluded_allergens if a.strip()}
        )
    )

    return discover_dishes(
        db,
        q=q,
        city=effective_city,
        cuisine=cuisine,
        veg_type=effective_veg,  # type: ignore[arg-type]
        jain_friendly=effective_jain,
        min_rating=min_rating,
        min_spice_level=min_spice_level,
        max_spice_level=max_spice_level,
        max_price_paise=effective_max_price,
        max_eta_minutes=max_eta_minutes,
        excluded_allergens=merged_allergens,
        sort_by=sort_by,
        sort_order=sort_order,
        page=page,
        page_size=page_size,
    )


def discover_personalized_restaurants(
    db: Session,
    current_user: User,
    *,
    q: str | None = None,
    city: str | None = None,
    cuisine: str | None = None,
    operating_status: Literal["open", "closed", "unknown"] | None = None,
    min_rating: float | None = None,
    veg_type: Literal["veg", "egg", "nonveg", "unknown"] | None = None,
    jain_friendly: bool | None = None,
    max_price_paise: int | None = None,
    max_eta_minutes: int | None = None,
    sort_by: Literal["relevance", "rating", "price_band", "name"] = "relevance",
    sort_order: Literal["asc", "desc"] = "desc",
    page: int = 1,
    page_size: int = 20,
) -> RestaurantListResponse:
    profile = get_or_create_profile(db, current_user.id)
    effective_city = city or profile.city
    effective_cuisine = cuisine or (
        profile.preferred_cuisines[0] if len(profile.preferred_cuisines) == 1 else None
    )
    effective_max_price = max_price_paise or profile.budget_paise
    effective_veg = veg_type or profile.diet_preference
    effective_jain = jain_friendly if jain_friendly is not None else profile.jain_friendly

    return discover_restaurants(
        db,
        q=q,
        city=effective_city,
        cuisine=effective_cuisine,
        operating_status=operating_status,
        min_rating=min_rating,
        veg_type=effective_veg,  # type: ignore[arg-type]
        jain_friendly=effective_jain,
        max_price_paise=effective_max_price,
        max_eta_minutes=max_eta_minutes,
        sort_by=sort_by,
        sort_order=sort_order,
        page=page,
        page_size=page_size,
    )
