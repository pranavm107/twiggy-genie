from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.auth import User
from app.models.order_lifecycle import DeliveryAssignment
from app.repositories.order_repo import (
    append_order_event,
    get_active_delivery_assignment_for_update,
    get_order_for_update,
)
from app.schemas.orders import DeliveryAssignmentResponse


def _to_assignment_response(assignment: DeliveryAssignment) -> DeliveryAssignmentResponse:
    return DeliveryAssignmentResponse(
        id=assignment.id,
        order_id=assignment.order_id,
        delivery_partner_id=assignment.delivery_partner_id,
        assigned_by_user_id=assignment.assigned_by_user_id,
        status=assignment.status,  # type: ignore[arg-type]
        assigned_at=assignment.assigned_at,
        accepted_at=assignment.accepted_at,
        revoked_at=assignment.revoked_at,
        revocation_reason=assignment.revocation_reason,
        completed_at=assignment.completed_at,
    )


def assign_delivery_partner(
    db: Session,
    *,
    order_id: UUID,
    delivery_partner_id: UUID,
    actor: User,
    reason: str | None = None,
) -> DeliveryAssignmentResponse:
    """Assign an order in ready_for_pickup/out_for_delivery to a delivery_partner (admin only)."""
    if actor.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "FORBIDDEN_ASSIGNMENT_ACTOR",
                "message": "Only administrators can assign delivery partners.",
            },
        )

    order = get_order_for_update(db, order_id)
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "ORDER_NOT_FOUND", "message": "Order not found."},
        )

    if order.status not in ("ready_for_pickup", "out_for_delivery"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "INVALID_ORDER_STATE_FOR_ASSIGNMENT",
                "message": (
                    f"Order in status '{order.status}' cannot be assigned to a delivery partner."
                ),
            },
        )

    partner = db.get(User, delivery_partner_id)
    if partner is None or partner.status != "active" or partner.role != "delivery_partner":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "INVALID_DELIVERY_PARTNER",
                "message": "Target user is not an active delivery partner.",
            },
        )

    now = datetime.now(UTC)
    active = get_active_delivery_assignment_for_update(db, order.id)

    if active is not None:
        if active.delivery_partner_id == delivery_partner_id:
            return _to_assignment_response(active)
        active.status = "revoked"
        active.revoked_at = now
        active.revocation_reason = (reason or "Reassigned to another delivery partner").strip()
        active.updated_at = now
        append_order_event(
            db,
            order_id=order.id,
            actor_user_id=actor.id,
            event_type="DELIVERY_ASSIGNMENT_REVOKED",
            previous_status=order.status,
            new_status=order.status,
            reason=active.revocation_reason,
            correlation_id=uuid4().hex,
            event_metadata={
                "assignment_id": str(active.id),
                "delivery_partner_id": str(active.delivery_partner_id),
            },
        )
        db.flush()

    assignment = DeliveryAssignment(
        order_id=order.id,
        delivery_partner_id=delivery_partner_id,
        assigned_by_user_id=actor.id,
        status="assigned",
        assigned_at=now,
    )
    db.add(assignment)
    db.flush()

    append_order_event(
        db,
        order_id=order.id,
        actor_user_id=actor.id,
        event_type="DELIVERY_ASSIGNED",
        previous_status=order.status,
        new_status=order.status,
        reason=reason.strip() if reason else None,
        correlation_id=uuid4().hex,
        event_metadata={
            "assignment_id": str(assignment.id),
            "delivery_partner_id": str(delivery_partner_id),
        },
    )
    db.commit()
    db.refresh(assignment)
    return _to_assignment_response(assignment)


def accept_delivery_assignment(
    db: Session,
    *,
    order_id: UUID,
    actor: User,
) -> DeliveryAssignmentResponse:
    """Allow the assigned delivery partner (or admin) to accept an active assignment."""
    if actor.role not in ("delivery_partner", "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "FORBIDDEN_DELIVERY_ACTOR",
                "message": "Only delivery partners or admins can accept delivery assignments.",
            },
        )

    order = get_order_for_update(db, order_id)
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "ORDER_NOT_FOUND", "message": "Order not found."},
        )

    active = get_active_delivery_assignment_for_update(db, order.id)
    if active is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "NO_ACTIVE_DELIVERY_ASSIGNMENT",
                "message": "No active delivery assignment exists for this order.",
            },
        )

    if actor.role != "admin" and active.delivery_partner_id != actor.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "FORBIDDEN_DELIVERY_ACTOR",
                "message": "This order is assigned to a different delivery partner.",
            },
        )

    if active.status == "accepted":
        return _to_assignment_response(active)

    now = datetime.now(UTC)
    active.status = "accepted"
    active.accepted_at = now
    active.updated_at = now
    append_order_event(
        db,
        order_id=order.id,
        actor_user_id=actor.id,
        event_type="DELIVERY_ASSIGNMENT_ACCEPTED",
        previous_status=order.status,
        new_status=order.status,
        correlation_id=uuid4().hex,
        event_metadata={
            "assignment_id": str(active.id),
            "delivery_partner_id": str(active.delivery_partner_id),
            "admin_override": actor.role == "admin",
        },
    )
    db.commit()
    db.refresh(active)
    return _to_assignment_response(active)


def revoke_delivery_assignment(
    db: Session,
    *,
    order_id: UUID,
    actor: User,
    reason: str,
) -> DeliveryAssignmentResponse:
    """Revoke the active delivery assignment for an order (admin only)."""
    if actor.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "FORBIDDEN_ASSIGNMENT_ACTOR",
                "message": "Only administrators can revoke delivery assignments.",
            },
        )

    order = get_order_for_update(db, order_id)
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "ORDER_NOT_FOUND", "message": "Order not found."},
        )

    if order.status == "delivered":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "INVALID_ASSIGNMENT_STATE",
                "message": "Cannot revoke delivery assignment for a delivered order.",
            },
        )

    active = get_active_delivery_assignment_for_update(db, order.id)
    if active is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "NO_ACTIVE_DELIVERY_ASSIGNMENT",
                "message": "No active delivery assignment exists for this order.",
            },
        )

    now = datetime.now(UTC)
    active.status = "revoked"
    active.revoked_at = now
    active.revocation_reason = reason.strip()
    active.updated_at = now
    append_order_event(
        db,
        order_id=order.id,
        actor_user_id=actor.id,
        event_type="DELIVERY_ASSIGNMENT_REVOKED",
        previous_status=order.status,
        new_status=order.status,
        reason=active.revocation_reason,
        correlation_id=uuid4().hex,
        event_metadata={
            "assignment_id": str(active.id),
            "delivery_partner_id": str(active.delivery_partner_id),
        },
    )
    db.commit()
    db.refresh(active)
    return _to_assignment_response(active)
