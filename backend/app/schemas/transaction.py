from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class TransactionPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_preview_id: UUID
    delivery_city: str | None = Field(default=None, min_length=1, max_length=80)
    delivery_address: str | None = Field(default=None, min_length=3, max_length=500)
    budget_paise: int | None = Field(default=None, gt=0)
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=128)


class TransactionConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation_token: str = Field(min_length=16, max_length=256)


class TransactionSecondaryConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    secondary_confirmation_token: str = Field(min_length=16, max_length=256)


class OrderItemResponse(BaseModel):
    id: UUID
    dish_id: str
    dish_name_snapshot: str
    quantity: int
    unit_price_paise: int
    line_total_paise: int


class OrderResponse(BaseModel):
    id: UUID
    authorization_id: UUID
    restaurant_id: str
    restaurant_name_snapshot: str
    delivery_city: str
    address_snapshot: str
    status: str
    subtotal_paise: int
    charges_total_paise: int
    total_paise: int
    currency: str
    items: list[OrderItemResponse]
    created_at: datetime


class TransactionValidationResults(BaseModel):
    is_currently_valid: bool = True
    ownership_ok: bool | None = True
    availability_ok: bool | None = True
    dietary_ok: bool | None = True
    allergen_safety_ok: bool | None = True
    city_ok: bool | None = True
    budget_ok: bool | None = True
    prices_current: bool | None = True
    note: str = "All safety and pricing checks passed."


class TransactionAuthorizationResponse(BaseModel):
    authorization_id: UUID
    cart_id: UUID
    order_preview_id: UUID
    cart_version: int
    profile_version: int
    delivery_city: str
    address_snapshot: str
    amount_paise: int
    currency: Literal["INR"] = "INR"
    authorization_status: str
    requires_secondary_confirmation: bool
    confirmation_token: str | None = None
    secondary_confirmation_token: str | None = None
    validation_results: TransactionValidationResults
    created_at: datetime
    expires_at: datetime
    consumed_at: datetime | None = None
    revoked_at: datetime | None = None
    order: OrderResponse | None = None
