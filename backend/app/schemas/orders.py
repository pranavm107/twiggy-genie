from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.discovery import PaginationMeta
from app.schemas.transaction import OrderItemResponse

OrderStatus = Literal[
    "confirmed",
    "accepted",
    "preparing",
    "ready_for_pickup",
    "out_for_delivery",
    "delivered",
    "rejected",
    "cancelled",
]

RefundStatus = Literal["not_applicable", "pending", "processing", "completed", "failed"]


class RejectOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=255)


class CancelOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=255)


class TransitionReasonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=255)


class AssignDeliveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    delivery_partner_id: UUID
    reason: str | None = Field(default=None, max_length=255)


class RevokeDeliveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=255)


class DeliveryAssignmentResponse(BaseModel):
    id: UUID
    order_id: UUID
    delivery_partner_id: UUID
    assigned_by_user_id: UUID
    status: Literal["assigned", "accepted", "revoked", "completed"]
    assigned_at: datetime
    accepted_at: datetime | None = None
    revoked_at: datetime | None = None
    revocation_reason: str | None = None
    completed_at: datetime | None = None


class RefundFailRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=255)


class RefundTransitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=255)


class AssignStaffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: UUID


class RevokeStaffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=255)


class StaffAssignmentResponse(BaseModel):
    user_id: UUID
    restaurant_id: str
    is_active: bool
    revoked_at: datetime | None = None
    revoked_by_user_id: UUID | None = None
    revocation_reason: str | None = None
    created_at: datetime


class OrderLifecycleEventResponse(BaseModel):
    id: int
    order_id: UUID
    actor_user_id: UUID | None
    event_type: str
    previous_status: str | None
    new_status: str
    reason: str | None
    event_metadata: dict[str, Any] | None = None
    correlation_id: str
    created_at: datetime


class OrderDetailResponse(BaseModel):
    id: UUID
    authorization_id: UUID
    restaurant_id: str
    restaurant_name_snapshot: str
    delivery_city: str
    address_snapshot: str
    status: OrderStatus
    refund_status: RefundStatus
    subtotal_paise: int
    charges_total_paise: int
    total_paise: int
    currency: str
    estimated_prep_minutes: int | None
    estimated_delivery_at: datetime | None
    is_delivery_simulated: bool
    rejection_reason: str | None = None
    cancellation_reason: str | None = None
    accepted_at: datetime | None = None
    preparing_at: datetime | None = None
    ready_for_pickup_at: datetime | None = None
    out_for_delivery_at: datetime | None = None
    delivered_at: datetime | None = None
    rejected_at: datetime | None = None
    cancelled_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    items: list[OrderItemResponse]
    events: list[OrderLifecycleEventResponse] = Field(default_factory=list)
    delivery_assignment: DeliveryAssignmentResponse | None = None


class OrderListResponse(BaseModel):
    items: list[OrderDetailResponse]
    pagination: PaginationMeta


class NotificationOutboxResponse(BaseModel):
    id: UUID
    order_id: UUID
    event_type: str
    channel: str
    status: str
    attempts: int
    max_attempts: int
    last_error: str | None = None
    created_at: datetime
    processed_at: datetime | None = None
