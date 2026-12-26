from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

OperatingStatus = Literal["open", "closed", "unknown"]
AvailabilityStatus = Literal["available", "unavailable", "unknown"]
VegType = Literal["veg", "egg", "nonveg", "unknown"]
AllergenVerificationStatus = Literal["verified_complete", "partial", "unverified"]
DishAllergenLinkStatus = Literal[
    "present_declared", "present_verified", "absent_verified", "unknown"
]


class PaginationMeta(BaseModel):
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=100)
    total_items: int = Field(ge=0)
    total_pages: int = Field(ge=0)


class RestaurantSummary(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    description: str
    lat: Decimal
    lng: Decimal
    rating: Decimal
    open_hours: str
    operating_status: OperatingStatus
    price_band: int
    estimated_travel_minutes: int | None = None
    eta_is_simulated: bool = True
    eta_source: str = "simulated"


class RestaurantListResponse(BaseModel):
    items: list[RestaurantSummary]
    pagination: PaginationMeta
    applied_filters: dict[str, Any]


class AllergenInfo(BaseModel):
    code: str
    display_name: str
    status: DishAllergenLinkStatus


class AllergenSafetySummary(BaseModel):
    status: AllergenVerificationStatus
    is_safe_for_restrictions: bool | None
    verification_source: str | None = None
    verified_at: datetime | None = None
    note: str


class DishSummary(BaseModel):
    id: str
    restaurant_id: str
    restaurant_name: str
    city: str
    name: str
    category: str = "unknown"
    veg_type: VegType
    jain_friendly: bool
    spice_level: int
    price_paise: int
    prep_minutes: int
    estimated_travel_minutes: int | None = None
    estimated_eta_minutes: int | None = None
    eta_is_simulated: bool = True
    rating: Decimal
    availability_status: AvailabilityStatus
    allergens: list[AllergenInfo]
    allergen_safety: AllergenSafetySummary


class DishListResponse(BaseModel):
    items: list[DishSummary]
    pagination: PaginationMeta
    applied_filters: dict[str, Any]


class MenuCategoryGroup(BaseModel):
    category: str
    dishes: list[DishSummary]


class RestaurantMenuResponse(BaseModel):
    restaurant: RestaurantSummary
    categories: list[MenuCategoryGroup]
    pagination: PaginationMeta
    applied_filters: dict[str, Any]
