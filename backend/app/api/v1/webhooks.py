"""Authenticated, idempotent external webhook endpoints."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from collections import OrderedDict

from fastapi import APIRouter, Header, HTTPException, Request, status

from app.core.config import get_settings
from app.integrations.payments import get_payment_provider

logger = logging.getLogger("twiggy.webhooks")

router = APIRouter(prefix="/api/v1/webhooks", tags=["webhooks"])

_MAX_SEEN_WEBHOOK_IDS = 4096
_seen_lock = threading.Lock()
_seen_webhook_ids: OrderedDict[str, None] = OrderedDict()


def reset_webhook_idempotency_cache() -> None:
    """Clear in-memory webhook idempotency cache (used in tests)."""
    with _seen_lock:
        _seen_webhook_ids.clear()


def _record_or_detect_duplicate(event_key: str) -> bool:
    """Return True if event_key was already processed, else record it."""
    with _seen_lock:
        if event_key in _seen_webhook_ids:
            return True
        _seen_webhook_ids[event_key] = None
        if len(_seen_webhook_ids) > _MAX_SEEN_WEBHOOK_IDS:
            _seen_webhook_ids.popitem(last=False)
        return False


@router.post("/payments/razorpay", status_code=status.HTTP_202_ACCEPTED)
async def razorpay_payment_webhook(
    request: Request,
    x_razorpay_signature: str | None = Header(default=None),
    x_razorpay_event_id: str | None = Header(default=None),
) -> dict[str, str]:
    """Authenticate and deduplicate Razorpay payment webhooks without bypassing TrustLedger."""
    settings = get_settings()
    if (
        settings.payment_provider.lower() != "razorpay"
        or not settings.razorpay_webhook_secret.strip()
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Payment webhook verification is not configured.",
        )

    raw_body = await request.body()
    provider = get_payment_provider()
    if not x_razorpay_signature or not provider.verify_webhook_signature(
        raw_body=raw_body, signature=x_razorpay_signature
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid payment webhook signature.",
        )

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed webhook JSON payload.",
        ) from exc

    event_key = (
        x_razorpay_event_id.strip()
        if x_razorpay_event_id and x_razorpay_event_id.strip()
        else hashlib.sha256(raw_body).hexdigest()
    )
    if _record_or_detect_duplicate(event_key):
        return {"status": "duplicate_ignored", "event_id": event_key}

    event_name = str(payload.get("event", "unknown"))
    logger.info(
        "Authenticated Razorpay webhook received event=%s event_id=%s", event_name, event_key
    )
    return {"status": "accepted", "event": event_name, "event_id": event_key}
