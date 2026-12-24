from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from app.models.transaction import (
    Order,
    TransactionAuthorization,
    TrustLedgerAuditEvent,
)


def append_audit_event(
    db: Session,
    event_type: str,
    *,
    correlation_id: str,
    user_id: UUID | None = None,
    authorization_id: UUID | None = None,
    rejection_code: str | None = None,
    decision_metadata: dict[str, Any] | None = None,
) -> TrustLedgerAuditEvent:
    event = TrustLedgerAuditEvent(
        user_id=user_id,
        authorization_id=authorization_id,
        event_type=event_type,
        rejection_code=rejection_code,
        correlation_id=correlation_id,
        decision_metadata=decision_metadata,
    )
    db.add(event)
    return event


def revoke_pending_authorizations_for_cart(
    db: Session,
    cart_id: UUID,
    *,
    reason: str,
    exclude_authorization_id: UUID | None = None,
) -> None:
    now = datetime.now(UTC)
    conditions = [
        TransactionAuthorization.cart_id == cart_id,
        TransactionAuthorization.authorization_status.in_(["pending_primary", "pending_secondary"]),
    ]
    if exclude_authorization_id is not None:
        conditions.append(TransactionAuthorization.id != exclude_authorization_id)
    db.execute(
        update(TransactionAuthorization)
        .where(*conditions)
        .values(authorization_status="revoked", revoked_at=now, rejection_reason=reason)
    )


def revoke_pending_authorizations_for_user(db: Session, user_id: UUID, *, reason: str) -> None:
    now = datetime.now(UTC)
    db.execute(
        update(TransactionAuthorization)
        .where(
            TransactionAuthorization.user_id == user_id,
            TransactionAuthorization.authorization_status.in_(
                ["pending_primary", "pending_secondary"]
            ),
        )
        .values(authorization_status="revoked", revoked_at=now, rejection_reason=reason)
    )


def get_authorization_for_update(
    db: Session, authorization_id: UUID
) -> TransactionAuthorization | None:
    return db.scalar(
        select(TransactionAuthorization)
        .where(TransactionAuthorization.id == authorization_id)
        .with_for_update()
    )


def get_authorization_with_order(
    db: Session, authorization_id: UUID
) -> TransactionAuthorization | None:
    return db.scalar(
        select(TransactionAuthorization)
        .options(selectinload(TransactionAuthorization.order).selectinload(Order.items))
        .where(TransactionAuthorization.id == authorization_id)
    )
