from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.auth import User
from app.repositories.order_repo import (
    append_order_event,
    get_latest_delivery_assignment,
    get_order_for_update,
    get_order_with_items,
    list_events_for_order,
)
from app.schemas.orders import OrderDetailResponse
from app.services.notification_outbox_service import enqueue_order_notification
from app.services.order_lifecycle_service import _to_order_detail

# Permitted refund workflow transitions (Phase 07 tracks workflow state only;
# no external payment-provider transfer is executed).
# Failed refunds may be retried via failed -> processing.
_ALLOWED_REFUND_TRANSITIONS: dict[str, set[str]] = {
    "pending": {"processing"},
    "processing": {"completed", "failed"},
    "failed": {"processing"},
    "completed": set(),
    "not_applicable": set(),
}


def _transition_refund(
    db: Session,
    *,
    order_id: UUID,
    actor: User,
    target_refund_status: str,
    event_type: str,
    reason: str | None = None,
) -> OrderDetailResponse:
    if actor.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "FORBIDDEN_REFUND_ACTOR",
                "message": "Only authorized administrators can manage refund transitions.",
            },
        )

    order = get_order_for_update(db, order_id)
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "ORDER_NOT_FOUND", "message": "Order not found."},
        )

    if order.status not in ("cancelled", "rejected"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "REFUND_NOT_ELIGIBLE",
                "message": f"Order in status '{order.status}' is not eligible for a refund.",
            },
        )

    if order.refund_status == target_refund_status:
        loaded = get_order_with_items(db, order.id)
        assert loaded is not None
        return _to_order_detail(
            loaded,
            list_events_for_order(db, order.id),
            get_latest_delivery_assignment(db, order.id),
        )

    if target_refund_status not in _ALLOWED_REFUND_TRANSITIONS.get(order.refund_status, set()):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "INVALID_REFUND_TRANSITION",
                "message": (
                    f"Cannot transition refund_status from '{order.refund_status}' "
                    f"to '{target_refund_status}'."
                ),
            },
        )

    prev_refund = order.refund_status
    order.refund_status = target_refund_status
    order.updated_at = datetime.now(UTC)

    append_order_event(
        db,
        order_id=order.id,
        actor_user_id=actor.id,
        event_type=event_type,
        previous_status=order.status,
        new_status=order.status,
        reason=reason,
        correlation_id=uuid4().hex,
        event_metadata={
            "previous_refund_status": prev_refund,
            "new_refund_status": target_refund_status,
            "refund_workflow_only": True,
        },
    )
    enqueue_order_notification(
        db,
        order=order,
        event_type=event_type,
        idempotency_key=f"order:{order.id}:refund:{target_refund_status}:{prev_refund}",
        payload={
            "order_id": str(order.id),
            "refund_status": target_refund_status,
            "reason": reason,
            "refund_workflow_only": True,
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


def mark_refund_processing(
    db: Session,
    *,
    order_id: UUID,
    actor: User,
    reason: str | None = None,
) -> OrderDetailResponse:
    return _transition_refund(
        db,
        order_id=order_id,
        actor=actor,
        target_refund_status="processing",
        event_type="REFUND_PROCESSING",
        reason=reason.strip() if reason else None,
    )


def mark_refund_completed(
    db: Session,
    *,
    order_id: UUID,
    actor: User,
    reason: str | None = None,
) -> OrderDetailResponse:
    return _transition_refund(
        db,
        order_id=order_id,
        actor=actor,
        target_refund_status="completed",
        event_type="REFUND_COMPLETED",
        reason=reason.strip() if reason else None,
    )


def mark_refund_failed(
    db: Session,
    *,
    order_id: UUID,
    actor: User,
    reason: str,
) -> OrderDetailResponse:
    return _transition_refund(
        db,
        order_id=order_id,
        actor=actor,
        target_refund_status="failed",
        event_type="REFUND_FAILED",
        reason=reason.strip(),
    )
