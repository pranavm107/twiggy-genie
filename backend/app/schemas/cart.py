from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.discovery import (
    AllergenVerificationStatus,
    AvailabilityStatus,
    OperatingStatus,
    RestaurantSummary,
    VegType,
)

MAX_ITEM_QUANTITY = 20


class CreateCartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    restaurant_id: str | None = Field(default=None, min_length=1, max_length=16)


class AddCartItemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dish_id: str = Field(min_length=1, max_length=16)
    quantity: int = Field(ge=1, le=MAX_ITEM_QUANTITY)
    expected_version: int | None = Field(default=None, ge=1)


class UpdateCartItemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quantity: int = Field(ge=1, le=MAX_ITEM_QUANTITY)
    expected_version: int | None = Field(default=None, ge=1)


class ChargeLineItem(BaseModel):
    code: str
    label: str
    amount_paise: int = Field(ge=0)
    rule_status: Literal["defined", "not_defined"]
    note: str


class CartItemResponse(BaseModel):
    id: UUID
    dish_id: str
    dish_name: str
    quantity: int
    unit_price_paise_snapshot: int
    current_unit_price_paise: int
    price_changed: bool
    line_total_paise: int
    availability_status: AvailabilityStatus
    veg_type: VegType
    jain_friendly: bool
    allergen_metadata_status: AllergenVerificationStatus


class CartResponse(BaseModel):
    id: UUID
    user_id: UUID
    restaurant_id: str | None
    restaurant_name: str | None
    restaurant_operating_status: OperatingStatus | None
    status: str
    cart_version: int
    items: list[CartItemResponse]
    subtotal_paise: int
    charges: list[ChargeLineItem]
    estimated_total_paise: int
    has_stale_prices: bool
    created_at: datetime
    updated_at: datetime


class PreviewValidationSummary(BaseModel):
    availability_ok: bool
    dietary_ok: bool
    allergen_safety_ok: bool
    prices_current: bool
    issues: list[str]


class OrderPreviewResponse(BaseModel):
    preview_id: UUID
    cart_id: UUID
    cart_version: int
    profile_version: int
    status: str
    is_informational_only: bool = True
    restaurant: RestaurantSummary
    items: list[CartItemResponse]
    subtotal_paise: int
    charges: list[ChargeLineItem]
    estimated_total_paise: int
    validation: PreviewValidationSummary
    estimated_prep_minutes: int | None
    delivery_eta_note: str
    created_at: datetime
    expires_at: datetime
