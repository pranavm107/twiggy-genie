from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.cart import MAX_ITEM_QUANTITY, CartResponse, OrderPreviewResponse
from app.schemas.discovery import (
    OperatingStatus,
    RestaurantListResponse,
    RestaurantMenuResponse,
    VegType,
)
from app.schemas.orders import OrderDetailResponse
from app.schemas.transaction import OrderResponse


class SearchRestaurantsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    q: str | None = Field(default=None, min_length=1, max_length=100)
    city: str | None = Field(default=None, min_length=1, max_length=80)
    cuisine: str | None = Field(default=None, min_length=1, max_length=64)
    operating_status: OperatingStatus | None = None
    min_price_paise: int | None = Field(default=None, ge=1)
    max_price_paise: int | None = Field(default=None, ge=1)
    use_profile: bool = False
    sort_by: Literal["relevance", "rating", "price_band", "name"] = "relevance"
    sort_order: Literal["asc", "desc"] = "desc"
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)


class GetMenuInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    restaurant_id: str = Field(min_length=1, max_length=16)
    q: str | None = Field(default=None, min_length=1, max_length=100)
    veg_type: VegType | None = None
    jain_friendly: bool | None = None
    min_price_paise: int | None = Field(default=None, ge=1)
    max_price_paise: int | None = Field(default=None, ge=1)
    exclude_allergens: list[str] = Field(default_factory=list, max_length=20)
    sort_by: Literal["relevance", "price_paise", "rating", "prep_minutes", "name"] = "relevance"
    sort_order: Literal["asc", "desc"] = "desc"
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)


class AddToCartInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dish_id: str = Field(min_length=1, max_length=16)
    quantity: int = Field(default=1, ge=1, le=MAX_ITEM_QUANTITY)
    expected_version: int | None = Field(default=None, ge=1)


class PreviewOrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    delivery_address: str | None = Field(default=None, min_length=5, max_length=500)
    budget_paise: int | None = Field(default=None, gt=0, le=50_000_000)
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=128)


class PlaceOrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    authorization_id: UUID
    confirmation_token: str | None = Field(default=None, min_length=16, max_length=256)
    secondary_confirmation_token: str | None = Field(default=None, min_length=16, max_length=256)


class TrackOrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: UUID


class CancelOrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: UUID
    reason: str = Field(min_length=3, max_length=255)


class MCPTransactionAuthorizationSummary(BaseModel):
    """Non-executable authorization summary exposed to MCP clients (no raw tokens)."""

    authorization_id: UUID
    authorization_status: str
    cart_id: UUID
    cart_version: int
    profile_version: int
    delivery_city: str
    address_snapshot: str
    amount_paise: int
    currency: str
    requires_secondary_confirmation: bool
    human_approval_required: bool
    approval_endpoint: str
    expires_at: datetime
    order: OrderResponse | None = None


class PreviewOrderOutput(BaseModel):
    order_preview: OrderPreviewResponse
    transaction_authorization: MCPTransactionAuthorizationSummary


SearchRestaurantsOutput = RestaurantListResponse
GetMenuOutput = RestaurantMenuResponse
CartOutput = CartResponse
PlaceOrderOutput = MCPTransactionAuthorizationSummary
TrackOrderOutput = OrderDetailResponse
CancelOrderOutput = OrderDetailResponse
