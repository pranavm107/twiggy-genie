from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.integrations.notifications import NotificationDeliveryError, dispatch_outbox_notification
from app.models.order_lifecycle import NotificationOutbox
from app.models.transaction import Order


def enqueue_order_notification(
    db: Session,
    *,
    order: Order,
    event_type: str,
    idempotency_key: str,
    payload: dict[str, Any],
    channel: str = "in_app_outbox",
) -> NotificationOutbox | None:
    """Persist an outbox notification inside the caller's transaction."""
    existing = db.scalar(
        select(NotificationOutbox).where(NotificationOutbox.idempotency_key == idempotency_key)
    )
    if existing is not None:
        return existing

    record = NotificationOutbox(
        order_id=order.id,
        user_id=order.user_id,
        event_type=event_type,
        channel=channel,
        payload=payload,
        status="pending",
        attempts=0,
        max_attempts=3,
        idempotency_key=idempotency_key,
    )
    db.add(record)
    return record


def process_pending_notifications(
    db: Session,
    *,
    batch_size: int = 20,
    processing_timeout_seconds: int = 60,
    fail_ids: set[UUID] | None = None,
) -> dict[str, int]:
    """Claim and process pending (or stale processing) outbox rows with bounded retries.

    For channel='in_app_outbox', status='delivered' means the notification was processed
    by the in-app outbox mechanism; no external email/SMS/push delivery is claimed.
    """
    now = datetime.now(UTC)
    stale_cutoff = now - timedelta(seconds=processing_timeout_seconds)

    rows = list(
        db.scalars(
            select(NotificationOutbox)
            .where(
                or_(
                    (NotificationOutbox.status == "pending")
                    & (NotificationOutbox.next_attempt_at <= now),
                    (NotificationOutbox.status == "processing")
                    & (NotificationOutbox.locked_at <= stale_cutoff),
                )
            )
            .order_by(NotificationOutbox.created_at.asc())
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        ).all()
    )

    delivered = 0
    retried = 0
    failed = 0

    for row in rows:
        if row.status == "processing" and row.attempts >= row.max_attempts:
            row.status = "failed"
            row.locked_at = None
            row.last_error = "Processing timed out after reaching max_attempts."
            row.processed_at = now
            failed += 1
            continue

        row.status = "processing"
        row.locked_at = now
        row.attempts += 1

        if fail_ids and row.id in fail_ids:
            row.last_error = "Simulated in-app outbox processing failure."
            row.locked_at = None
            if row.attempts >= row.max_attempts:
                row.status = "failed"
                row.processed_at = now
                failed += 1
            else:
                row.status = "pending"
                row.next_attempt_at = now + timedelta(seconds=30 * row.attempts)
                retried += 1
        else:
            try:
                dispatch_outbox_notification(
                    channel=row.channel,
                    event_type=row.event_type,
                    payload=row.payload or {},
                )
            except NotificationDeliveryError as exc:
                row.last_error = str(exc)
                row.locked_at = None
                if row.attempts >= row.max_attempts:
                    row.status = "failed"
                    row.processed_at = now
                    failed += 1
                else:
                    row.status = "pending"
                    row.next_attempt_at = now + timedelta(seconds=30 * row.attempts)
                    retried += 1
                continue

            row.status = "delivered"
            row.locked_at = None
            row.last_error = None
            row.processed_at = now
            delivered += 1

    db.commit()
    return {
        "claimed": len(rows),
        "delivered": delivered,
        "retried": retried,
        "failed": failed,
    }
