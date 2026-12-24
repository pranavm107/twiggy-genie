from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.database.session import SessionLocal, get_db
from app.models.auth import User
from app.repositories.order_repo import get_order_with_items, list_events_for_order
from app.schemas.orders import (
    AssignDeliveryRequest,
    AssignStaffRequest,
    CancelOrderRequest,
    DeliveryAssignmentResponse,
    OrderDetailResponse,
    OrderLifecycleEventResponse,
    OrderListResponse,
    OrderStatus,
    RefundFailRequest,
    RefundTransitionRequest,
    RejectOrderRequest,
    RevokeDeliveryRequest,
    RevokeStaffRequest,
    StaffAssignmentResponse,
)
from app.services.delivery_assignment_service import (
    accept_delivery_assignment,
    assign_delivery_partner,
    revoke_delivery_assignment,
)
from app.services.order_lifecycle_service import (
    accept_order,
    cancel_customer_order,
    deliver_order,
    dispatch_order,
    get_customer_order_detail,
    list_customer_orders,
    mark_order_ready,
    reject_order,
    start_preparing_order,
)
from app.services.refund_service import (
    mark_refund_completed,
    mark_refund_failed,
    mark_refund_processing,
)
from app.services.staff_assignment_service import (
    assign_restaurant_staff,
    revoke_restaurant_staff,
)

router = APIRouter(prefix="/api/v1/orders", tags=["orders"])

_TERMINAL_STATUSES = {"delivered", "rejected", "cancelled"}


@router.get("", response_model=OrderListResponse)
def list_orders_endpoint(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    status_filter: Annotated[OrderStatus | None, Query(alias="status")] = None,
    date_from: Annotated[datetime | None, Query()] = None,
    date_to: Annotated[datetime | None, Query()] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> OrderListResponse:
    return list_customer_orders(
        db,
        current_user,
        status_filter=status_filter,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size,
    )


@router.get("/{order_id}", response_model=OrderDetailResponse)
def get_order_endpoint(
    order_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> OrderDetailResponse:
    return get_customer_order_detail(db, order_id, current_user)


@router.post("/{order_id}/cancel", response_model=OrderDetailResponse)
def cancel_order_endpoint(
    order_id: UUID,
    payload: CancelOrderRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> OrderDetailResponse:
    return cancel_customer_order(db, order_id, current_user, payload.reason)


@router.post("/{order_id}/accept", response_model=OrderDetailResponse)
def accept_order_endpoint(
    order_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> OrderDetailResponse:
    return accept_order(db, order_id, current_user)


@router.post("/{order_id}/reject", response_model=OrderDetailResponse)
def reject_order_endpoint(
    order_id: UUID,
    payload: RejectOrderRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> OrderDetailResponse:
    return reject_order(db, order_id, current_user, payload.reason)


@router.post("/{order_id}/preparing", response_model=OrderDetailResponse)
def start_preparing_endpoint(
    order_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> OrderDetailResponse:
    return start_preparing_order(db, order_id, current_user)


@router.post("/{order_id}/ready", response_model=OrderDetailResponse)
def mark_ready_endpoint(
    order_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> OrderDetailResponse:
    return mark_order_ready(db, order_id, current_user)


@router.post("/{order_id}/dispatch", response_model=OrderDetailResponse)
def dispatch_order_endpoint(
    order_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> OrderDetailResponse:
    return dispatch_order(db, order_id, current_user)


@router.post("/{order_id}/deliver", response_model=OrderDetailResponse)
def deliver_order_endpoint(
    order_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> OrderDetailResponse:
    return deliver_order(db, order_id, current_user)


@router.post("/{order_id}/delivery-assignment", response_model=DeliveryAssignmentResponse)
def assign_delivery_endpoint(
    order_id: UUID,
    payload: AssignDeliveryRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> DeliveryAssignmentResponse:
    return assign_delivery_partner(
        db,
        order_id=order_id,
        delivery_partner_id=payload.delivery_partner_id,
        actor=current_user,
        reason=payload.reason,
    )


@router.post("/{order_id}/delivery-assignment/accept", response_model=DeliveryAssignmentResponse)
def accept_delivery_assignment_endpoint(
    order_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> DeliveryAssignmentResponse:
    return accept_delivery_assignment(db, order_id=order_id, actor=current_user)


@router.post("/{order_id}/delivery-assignment/revoke", response_model=DeliveryAssignmentResponse)
def revoke_delivery_assignment_endpoint(
    order_id: UUID,
    payload: RevokeDeliveryRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> DeliveryAssignmentResponse:
    return revoke_delivery_assignment(
        db,
        order_id=order_id,
        actor=current_user,
        reason=payload.reason,
    )


@router.post("/{order_id}/refund/processing", response_model=OrderDetailResponse)
def refund_processing_endpoint(
    order_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    payload: RefundTransitionRequest | None = None,
) -> OrderDetailResponse:
    return mark_refund_processing(
        db,
        order_id=order_id,
        actor=current_user,
        reason=payload.reason if payload else None,
    )


@router.post("/{order_id}/refund/complete", response_model=OrderDetailResponse)
def refund_complete_endpoint(
    order_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    payload: RefundTransitionRequest | None = None,
) -> OrderDetailResponse:
    return mark_refund_completed(
        db,
        order_id=order_id,
        actor=current_user,
        reason=payload.reason if payload else None,
    )


@router.post("/{order_id}/refund/fail", response_model=OrderDetailResponse)
def refund_fail_endpoint(
    order_id: UUID,
    payload: RefundFailRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> OrderDetailResponse:
    return mark_refund_failed(
        db,
        order_id=order_id,
        actor=current_user,
        reason=payload.reason,
    )


@router.post(
    "/admin/restaurants/{restaurant_id}/staff",
    response_model=StaffAssignmentResponse,
)
def assign_staff_endpoint(
    restaurant_id: str,
    payload: AssignStaffRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> StaffAssignmentResponse:
    return assign_restaurant_staff(
        db,
        restaurant_id=restaurant_id,
        target_user_id=payload.user_id,
        actor=current_user,
    )


@router.post(
    "/admin/restaurants/{restaurant_id}/staff/{user_id}/revoke",
    response_model=StaffAssignmentResponse,
)
def revoke_staff_endpoint(
    restaurant_id: str,
    user_id: UUID,
    payload: RevokeStaffRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> StaffAssignmentResponse:
    return revoke_restaurant_staff(
        db,
        restaurant_id=restaurant_id,
        target_user_id=user_id,
        actor=current_user,
        reason=payload.reason,
    )


@router.get("/{order_id}/stream")
async def stream_order_events_endpoint(
    order_id: UUID,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    last_event_id_header: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
    once: bool = Query(default=False),
) -> StreamingResponse:
    # Verify ownership before opening stream; do not hold this session open during streaming.
    order = get_order_with_items(db, order_id)
    if order is None or (order.user_id != current_user.id and current_user.role != "admin"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "ORDER_NOT_FOUND", "message": "Order not found."},
        )

    cursor_id: int | None = None
    if last_event_id_header is not None and last_event_id_header.strip():
        try:
            cursor_id = int(last_event_id_header.strip())
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Invalid Last-Event-ID header.",
            ) from exc
        if cursor_id <= 0:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Last-Event-ID must be a positive integer.",
            )

    settings = get_settings()
    max_duration = settings.sse_max_duration_seconds
    poll_interval = settings.sse_poll_interval_seconds

    async def event_generator():
        nonlocal cursor_id
        deadline = time.monotonic() + max_duration
        while True:
            if await request.is_disconnected():
                break

            with SessionLocal() as poll_db:
                events = list_events_for_order(poll_db, order_id, after_event_id=cursor_id)
                current_order = get_order_with_items(poll_db, order_id)
                current_status = current_order.status if current_order else None

            for ev in events:
                payload = OrderLifecycleEventResponse.model_validate(
                    ev, from_attributes=True
                ).model_dump(mode="json")
                yield f"id: {ev.id}\nevent: {ev.event_type}\ndata: {json.dumps(payload)}\n\n"
                cursor_id = ev.id

            if once or (current_status in _TERMINAL_STATUSES) or time.monotonic() >= deadline:
                break

            yield ": heartbeat\n\n"
            await asyncio.sleep(poll_interval)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
