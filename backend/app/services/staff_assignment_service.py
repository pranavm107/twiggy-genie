from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.auth import SecurityAuditEvent, User
from app.models.catalog import Restaurant
from app.models.order_lifecycle import RestaurantStaffAssignment
from app.schemas.orders import StaffAssignmentResponse


def _to_staff_response(row: RestaurantStaffAssignment) -> StaffAssignmentResponse:
    return StaffAssignmentResponse(
        user_id=row.user_id,
        restaurant_id=row.restaurant_id,
        is_active=row.is_active,
        revoked_at=row.revoked_at,
        revoked_by_user_id=row.revoked_by_user_id,
        revocation_reason=row.revocation_reason,
        created_at=row.created_at,
    )


def assign_restaurant_staff(
    db: Session,
    *,
    restaurant_id: str,
    target_user_id: UUID,
    actor: User,
) -> StaffAssignmentResponse:
    """Assign or reactivate a restaurant_staff user for a restaurant (admin only)."""
    if actor.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "FORBIDDEN_STAFF_ADMIN",
                "message": "Only administrators can manage restaurant staff assignments.",
            },
        )

    restaurant = db.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "RESTAURANT_NOT_FOUND", "message": "Restaurant not found."},
        )

    target_user = db.get(User, target_user_id)
    if (
        target_user is None
        or target_user.status != "active"
        or target_user.role != "restaurant_staff"
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "INVALID_STAFF_USER",
                "message": "Target user must be an active restaurant_staff account.",
            },
        )

    existing = db.scalar(
        select(RestaurantStaffAssignment)
        .where(
            RestaurantStaffAssignment.user_id == target_user_id,
            RestaurantStaffAssignment.restaurant_id == restaurant_id,
        )
        .with_for_update()
    )

    if existing is None:
        existing = RestaurantStaffAssignment(
            user_id=target_user_id,
            restaurant_id=restaurant_id,
            is_active=True,
        )
        db.add(existing)
    else:
        existing.is_active = True
        existing.revoked_at = None
        existing.revoked_by_user_id = None
        existing.revocation_reason = None

    db.add(
        SecurityAuditEvent(
            user_id=actor.id,
            event_type="restaurant_staff_assigned",
            event_metadata={
                "target_user_id": str(target_user_id),
                "restaurant_id": restaurant_id,
            },
        )
    )
    db.commit()
    db.refresh(existing)
    return _to_staff_response(existing)


def revoke_restaurant_staff(
    db: Session,
    *,
    restaurant_id: str,
    target_user_id: UUID,
    actor: User,
    reason: str,
) -> StaffAssignmentResponse:
    """Soft-revoke a restaurant_staff assignment while preserving history (admin only)."""
    if actor.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "FORBIDDEN_STAFF_ADMIN",
                "message": "Only administrators can manage restaurant staff assignments.",
            },
        )

    existing = db.scalar(
        select(RestaurantStaffAssignment)
        .where(
            RestaurantStaffAssignment.user_id == target_user_id,
            RestaurantStaffAssignment.restaurant_id == restaurant_id,
        )
        .with_for_update()
    )
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "STAFF_ASSIGNMENT_NOT_FOUND",
                "message": "Staff assignment not found.",
            },
        )

    if not existing.is_active:
        return _to_staff_response(existing)

    now = datetime.now(UTC)
    existing.is_active = False
    existing.revoked_at = now
    existing.revoked_by_user_id = actor.id
    existing.revocation_reason = reason.strip()

    db.add(
        SecurityAuditEvent(
            user_id=actor.id,
            event_type="restaurant_staff_revoked",
            event_metadata={
                "target_user_id": str(target_user_id),
                "restaurant_id": restaurant_id,
                "reason": existing.revocation_reason,
            },
        )
    )
    db.commit()
    db.refresh(existing)
    return _to_staff_response(existing)
