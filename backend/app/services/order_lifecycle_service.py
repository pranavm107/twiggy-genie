from __future__ import annotations

import math
from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.auth import User
from app.models.order_lifecycle import DeliveryAssignment
from app.models.transaction import Order
from app.repositories.order_repo import (
    append_order_event,
    get_active_delivery_assignment_for_update,
    get_latest_delivery_assignment,
    get_order_for_update,
    get_order_with_items,
    is_restaurant_staff,
    list_all_orders,
    list_events_for_order,
    list_orders_for_user,
)
from app.schemas.discovery import PaginationMeta
from app.schemas.orders import (
    DeliveryAssignmentResponse,
    OrderDetailResponse,
    OrderLifecycleEventResponse,
    OrderListResponse,
)
from app.schemas.transaction import OrderItemResponse
from app.services.delivery_simulation_service import compute_simulated_delivery_estimate
from app.services.notification_outbox_service import enqueue_order_notification

_ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "confirmed": {"accepted", "rejected", "cancelled"},
    "accepted": {"preparing", "cancelled"},
    "preparing": {"ready_for_pickup"},
    "ready_for_pickup": {"out_for_delivery"},
    "out_for_delivery": {"delivered"},
    "delivered": set(),
    "rejected": set(),
    "cancelled": set(),
}

_TERMINAL_STATES = {"delivered", "rejected", "cancelled"}


def _to_order_detail(
    order: Order,
    events: list | None = None,
    delivery_assignment: DeliveryAssignment | None = None,
) -> OrderDetailResponse:
    assignment_resp = (
        DeliveryAssignmentResponse(
            id=delivery_assignment.id,
            order_id=delivery_assignment.order_id,
            delivery_partner_id=delivery_assignment.delivery_partner_id,
            assigned_by_user_id=delivery_assignment.assigned_by_user_id,
            status=delivery_assignment.status,  # type: ignore[arg-type]
            assigned_at=delivery_assignment.assigned_at,
            accepted_at=delivery_assignment.accepted_at,
            revoked_at=delivery_assignment.revoked_at,
            revocation_reason=delivery_assignment.revocation_reason,
            completed_at=delivery_assignment.completed_at,
        )
        if delivery_assignment is not None
        else None
    )
    return OrderDetailResponse(
        id=order.id,
        authorization_id=order.authorization_id,
        restaurant_id=order.restaurant_id,
        restaurant_name_snapshot=order.restaurant_name_snapshot,
        delivery_city=order.delivery_city,
        address_snapshot=order.address_snapshot,
        status=order.status,  # type: ignore[arg-type]
        refund_status=order.refund_status,  # type: ignore[arg-type]
        subtotal_paise=order.subtotal_paise,
        charges_total_paise=order.charges_total_paise,
        total_paise=order.total_paise,
        currency=order.currency,
        estimated_prep_minutes=order.estimated_prep_minutes,
        estimated_delivery_at=order.estimated_delivery_at,
        is_delivery_simulated=order.is_delivery_simulated,
        rejection_reason=order.rejection_reason,
        cancellation_reason=order.cancellation_reason,
        accepted_at=order.accepted_at,
        preparing_at=order.preparing_at,
        ready_for_pickup_at=order.ready_for_pickup_at,
        out_for_delivery_at=order.out_for_delivery_at,
        delivered_at=order.delivered_at,
        rejected_at=order.rejected_at,
        cancelled_at=order.cancelled_at,
        created_at=order.created_at,
        updated_at=order.updated_at,
        items=[
            OrderItemResponse(
                id=item.id,
                dish_id=item.dish_id,
                dish_name_snapshot=item.dish_name_snapshot,
                quantity=item.quantity,
                unit_price_paise=item.unit_price_paise,
                line_total_paise=item.line_total_paise,
            )
            for item in order.items
        ],
        events=[
            OrderLifecycleEventResponse.model_validate(ev, from_attributes=True)
            for ev in (events or [])
        ],
        delivery_assignment=assignment_resp,
    )


def _require_restaurant_actor(db: Session, user: User, restaurant_id: str) -> None:
    if user.role == "admin":
        return
    if user.role == "restaurant_staff" and is_restaurant_staff(db, user.id, restaurant_id):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={
            "code": "FORBIDDEN_RESTAURANT_ACTOR",
            "message": "You are not authorized to act for this restaurant.",
        },
    )


def _require_delivery_actor(
    db: Session, user: User, order_id: UUID, *, current_order_status: str
) -> DeliveryAssignment | None:
    if user.role == "admin":
        return get_active_delivery_assignment_for_update(db, order_id)
    if user.role == "delivery_partner":
        assignment = get_active_delivery_assignment_for_update(db, order_id)
        if assignment is not None and assignment.delivery_partner_id == user.id:
            return assignment
        # Allow idempotent retry of deliver by the partner whose assignment completed this order
        if current_order_status == "delivered":
            latest = get_latest_delivery_assignment(db, order_id)
            if (
                latest is not None
                and latest.status == "completed"
                and latest.delivery_partner_id == user.id
            ):
                return latest
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={
            "code": "FORBIDDEN_DELIVERY_ACTOR",
            "message": "You are not assigned to perform delivery transitions for this order.",
        },
    )


def _transition_order(
    db: Session,
    *,
    order_id: UUID,
    actor: User | None,
    target_status: str,
    event_type: str,
    reason: str | None = None,
    system_simulator: bool = False,
) -> OrderDetailResponse:
    now = datetime.now(UTC)
    order = get_order_for_update(db, order_id)
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "ORDER_NOT_FOUND", "message": "Order not found."},
        )

    # Actor permission checks (skipped only for internal trusted order_simulator)
    active_assignment: DeliveryAssignment | None = None
    if not system_simulator:
        assert actor is not None
        if target_status in ("accepted", "rejected", "preparing", "ready_for_pickup"):
            _require_restaurant_actor(db, actor, order.restaurant_id)
        elif target_status in ("out_for_delivery", "delivered"):
            active_assignment = _require_delivery_actor(
                db, actor, order.id, current_order_status=order.status
            )
        elif target_status == "cancelled":
            if order.user_id != actor.id and actor.role != "admin":
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail={"code": "ORDER_NOT_FOUND", "message": "Order not found."},
                )

    # Idempotent duplicate transition: return current state without duplicate event
    if order.status == target_status:
        loaded = get_order_with_items(db, order.id)
        assert loaded is not None
        return _to_order_detail(
            loaded,
            list_events_for_order(db, order.id),
            get_latest_delivery_assignment(db, order.id),
        )

    if target_status not in _ALLOWED_TRANSITIONS.get(order.status, set()):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "INVALID_STATE_TRANSITION",
                "message": f"Cannot transition order from '{order.status}' to '{target_status}'.",
            },
        )

    previous_status = order.status
    order.status = target_status
    order.updated_at = now

    if target_status == "accepted":
        order.accepted_at = now
        loaded_for_eta = get_order_with_items(db, order.id)
        assert loaded_for_eta is not None
        prep_mins, eta = compute_simulated_delivery_estimate(db, loaded_for_eta, base_time=now)
        order.estimated_prep_minutes = prep_mins
        order.estimated_delivery_at = eta
        order.is_delivery_simulated = True
    elif target_status == "preparing":
        order.preparing_at = now
    elif target_status == "ready_for_pickup":
        order.ready_for_pickup_at = now
    elif target_status == "out_for_delivery":
        order.out_for_delivery_at = now
        if active_assignment is not None and active_assignment.status == "assigned":
            active_assignment.status = "accepted"
            active_assignment.accepted_at = now
            active_assignment.updated_at = now
    elif target_status == "delivered":
        order.delivered_at = now
        if active_assignment is not None:
            active_assignment.status = "completed"
            active_assignment.completed_at = now
            active_assignment.updated_at = now
    elif target_status == "rejected":
        order.rejected_at = now
        order.rejection_reason = reason
        order.refund_status = "pending"
    elif target_status == "cancelled":
        order.cancelled_at = now
        order.cancellation_reason = reason
        order.refund_status = "pending"

    correlation_id = uuid4().hex
    append_order_event(
        db,
        order_id=order.id,
        actor_user_id=actor.id if actor is not None else None,
        event_type=event_type,
        previous_status=previous_status,
        new_status=target_status,
        reason=reason,
        correlation_id=correlation_id,
        event_metadata={
            "refund_status": order.refund_status,
            "is_delivery_simulated": order.is_delivery_simulated,
            "admin_override": bool(actor is not None and actor.role == "admin"),
            "simulated_lifecycle": system_simulator,
        },
    )
    enqueue_order_notification(
        db,
        order=order,
        event_type=event_type,
        idempotency_key=f"order:{order.id}:{target_status}",
        payload={
            "order_id": str(order.id),
            "previous_status": previous_status,
            "new_status": target_status,
            "refund_status": order.refund_status,
            "reason": reason,
        },
    )
    db.commit()

    loaded = get_order_with_items(db, order.id)
    assert loaded is not None
    return _to_order_detail(
        loaded,
        list_events_for_order(db, order.id),
        get_latest_delivery_assignment(db, order.id),
    )


_SIMULATOR_NEXT_STEP: dict[str, tuple[str, str]] = {
    "confirmed": ("accepted", "ORDER_ACCEPTED"),
    "accepted": ("preparing", "ORDER_PREPARING"),
    "preparing": ("ready_for_pickup", "ORDER_READY_FOR_PICKUP"),
    "ready_for_pickup": ("out_for_delivery", "ORDER_OUT_FOR_DELIVERY"),
    "out_for_delivery": ("delivered", "ORDER_DELIVERED"),
}


def advance_order_simulator_step(db: Session, order_id: UUID) -> OrderDetailResponse | None:
    """Advance an eligible non-terminal order by one lifecycle step via _transition_order."""
    order = get_order_with_items(db, order_id)
    if order is None or order.status in _TERMINAL_STATES:
        return None
    next_step = _SIMULATOR_NEXT_STEP.get(order.status)
    if next_step is None:
        return None
    target_status, event_type = next_step
    return _transition_order(
        db,
        order_id=order_id,
        actor=None,
        target_status=target_status,
        event_type=event_type,
        system_simulator=True,
    )


def accept_order(db: Session, order_id: UUID, actor: User) -> OrderDetailResponse:
    return _transition_order(
        db,
        order_id=order_id,
        actor=actor,
        target_status="accepted",
        event_type="ORDER_ACCEPTED",
    )


def reject_order(db: Session, order_id: UUID, actor: User, reason: str) -> OrderDetailResponse:
    return _transition_order(
        db,
        order_id=order_id,
        actor=actor,
        target_status="rejected",
        event_type="ORDER_REJECTED",
        reason=reason.strip(),
    )


def start_preparing_order(db: Session, order_id: UUID, actor: User) -> OrderDetailResponse:
    return _transition_order(
        db,
        order_id=order_id,
        actor=actor,
        target_status="preparing",
        event_type="ORDER_PREPARING",
    )


def mark_order_ready(db: Session, order_id: UUID, actor: User) -> OrderDetailResponse:
    return _transition_order(
        db,
        order_id=order_id,
        actor=actor,
        target_status="ready_for_pickup",
        event_type="ORDER_READY_FOR_PICKUP",
    )


def dispatch_order(db: Session, order_id: UUID, actor: User) -> OrderDetailResponse:
    return _transition_order(
        db,
        order_id=order_id,
        actor=actor,
        target_status="out_for_delivery",
        event_type="ORDER_OUT_FOR_DELIVERY",
    )


def deliver_order(db: Session, order_id: UUID, actor: User) -> OrderDetailResponse:
    return _transition_order(
        db,
        order_id=order_id,
        actor=actor,
        target_status="delivered",
        event_type="ORDER_DELIVERED",
    )


def cancel_customer_order(
    db: Session, order_id: UUID, customer: User, reason: str
) -> OrderDetailResponse:
    return _transition_order(
        db,
        order_id=order_id,
        actor=customer,
        target_status="cancelled",
        event_type="ORDER_CANCELLED",
        reason=reason.strip(),
    )


def list_customer_orders(
    db: Session,
    customer: User,
    *,
    status_filter: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    page: int = 1,
    page_size: int = 20,
) -> OrderListResponse:
    if customer.role == "admin":
        items, total = list_all_orders(
            db,
            status_filter=status_filter,
            date_from=date_from,
            date_to=date_to,
            page=page,
            page_size=page_size,
        )
    else:
        items, total = list_orders_for_user(
            db,
            customer.id,
            status_filter=status_filter,
            date_from=date_from,
            date_to=date_to,
            page=page,
            page_size=page_size,
        )
    total_pages = math.ceil(total / page_size) if total > 0 else 0
    return OrderListResponse(
        items=[_to_order_detail(o) for o in items],
        pagination=PaginationMeta(
            page=page,
            page_size=page_size,
            total_items=total,
            total_pages=total_pages,
        ),
    )


def get_customer_order_detail(db: Session, order_id: UUID, customer: User) -> OrderDetailResponse:
    order = get_order_with_items(db, order_id)
    if order is None or (order.user_id != customer.id and customer.role != "admin"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "ORDER_NOT_FOUND", "message": "Order not found."},
        )
    events = list_events_for_order(db, order.id)
    return _to_order_detail(order, events, get_latest_delivery_assignment(db, order.id))
