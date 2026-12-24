from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session, selectinload

from app.models.order_lifecycle import (
    DeliveryAssignment,
    OrderLifecycleEvent,
    RestaurantStaffAssignment,
)
from app.models.transaction import Order


def get_order_for_update(db: Session, order_id: UUID) -> Order | None:
    return db.scalar(select(Order).where(Order.id == order_id).with_for_update())


def get_order_with_items(db: Session, order_id: UUID) -> Order | None:
    return db.scalar(select(Order).options(selectinload(Order.items)).where(Order.id == order_id))


def list_orders_for_user(
    db: Session,
    user_id: UUID,
    *,
    status_filter: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[Order], int]:
    filters = [Order.user_id == user_id]
    if status_filter:
        filters.append(Order.status == status_filter)
    if date_from:
        filters.append(Order.created_at >= date_from)
    if date_to:
        filters.append(Order.created_at <= date_to)

    total = int(db.scalar(select(func.count(Order.id)).where(*filters)) or 0)
    if total == 0:
        return [], 0

    offset = (page - 1) * page_size
    items = list(
        db.scalars(
            select(Order)
            .options(selectinload(Order.items))
            .where(*filters)
            .order_by(desc(Order.created_at), desc(Order.id))
            .offset(offset)
            .limit(page_size)
        ).all()
    )
    return items, total


def list_events_for_order(
    db: Session,
    order_id: UUID,
    *,
    after_event_id: int | None = None,
) -> list[OrderLifecycleEvent]:
    filters = [OrderLifecycleEvent.order_id == order_id]
    if after_event_id is not None:
        filters.append(OrderLifecycleEvent.id > after_event_id)
    return list(
        db.scalars(
            select(OrderLifecycleEvent).where(*filters).order_by(OrderLifecycleEvent.id.asc())
        ).all()
    )


def append_order_event(
    db: Session,
    *,
    order_id: UUID,
    actor_user_id: UUID | None,
    event_type: str,
    previous_status: str | None,
    new_status: str,
    correlation_id: str,
    reason: str | None = None,
    event_metadata: dict[str, Any] | None = None,
) -> OrderLifecycleEvent:
    ev = OrderLifecycleEvent(
        order_id=order_id,
        actor_user_id=actor_user_id,
        event_type=event_type,
        previous_status=previous_status,
        new_status=new_status,
        reason=reason,
        event_metadata=event_metadata,
        correlation_id=correlation_id,
    )
    db.add(ev)
    return ev


def list_all_orders(
    db: Session,
    *,
    status_filter: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[Order], int]:
    filters = []
    if status_filter:
        filters.append(Order.status == status_filter)
    if date_from:
        filters.append(Order.created_at >= date_from)
    if date_to:
        filters.append(Order.created_at <= date_to)

    total = int(db.scalar(select(func.count(Order.id)).where(*filters)) or 0)
    if total == 0:
        return [], 0

    offset = (page - 1) * page_size
    items = list(
        db.scalars(
            select(Order)
            .options(selectinload(Order.items))
            .where(*filters)
            .order_by(desc(Order.created_at), desc(Order.id))
            .offset(offset)
            .limit(page_size)
        ).all()
    )
    return items, total


def get_active_delivery_assignment_for_update(
    db: Session, order_id: UUID
) -> DeliveryAssignment | None:
    return db.scalar(
        select(DeliveryAssignment)
        .where(
            DeliveryAssignment.order_id == order_id,
            DeliveryAssignment.status.in_(("assigned", "accepted")),
        )
        .with_for_update()
    )


def get_latest_delivery_assignment(db: Session, order_id: UUID) -> DeliveryAssignment | None:
    return db.scalar(
        select(DeliveryAssignment)
        .where(DeliveryAssignment.order_id == order_id)
        .order_by(desc(DeliveryAssignment.created_at))
        .limit(1)
    )


def is_restaurant_staff(db: Session, user_id: UUID, restaurant_id: str) -> bool:
    assignment = db.scalar(
        select(RestaurantStaffAssignment).where(
            RestaurantStaffAssignment.user_id == user_id,
            RestaurantStaffAssignment.restaurant_id == restaurant_id,
            RestaurantStaffAssignment.is_active.is_(True),
        )
    )
    return assignment is not None
