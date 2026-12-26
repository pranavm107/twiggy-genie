"""Automated order-status simulator reusing order_lifecycle_service transitions."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.database.session import SessionLocal
from app.models.transaction import Order
from app.services.order_lifecycle_service import (
    _SIMULATOR_NEXT_STEP,
    advance_order_simulator_step,
)

logger = logging.getLogger("twiggy.order_simulator")

SIMULATABLE_STATUSES: tuple[str, ...] = tuple(_SIMULATOR_NEXT_STEP.keys())


def advance_simulated_orders_once(
    db: Session,
    *,
    min_age_seconds: float = 0.0,
    limit: int = 50,
) -> int:
    """Advance eligible non-terminal orders by one lifecycle step.

    Never touches terminal orders (`delivered`, `cancelled`, `rejected`) and delegates
    every transition to `advance_order_simulator_step` -> `_transition_order`.
    """
    cutoff = datetime.now(UTC) - timedelta(seconds=max(0.0, min_age_seconds))
    order_ids = list(
        db.scalars(
            select(Order.id)
            .where(Order.status.in_(SIMULATABLE_STATUSES), Order.updated_at <= cutoff)
            .order_by(Order.updated_at.asc(), Order.id.asc())
            .limit(limit)
        ).all()
    )
    advanced = 0
    for order_id in order_ids:
        try:
            res = advance_order_simulator_step(db, order_id)
            if res is not None:
                advanced += 1
        except HTTPException as exc:
            db.rollback()
            logger.debug("Simulator skipped order %s (%s)", order_id, exc.detail)
        except Exception:
            db.rollback()
            logger.exception("Simulator failed advancing order %s", order_id)
    return advanced


async def run_order_simulator_loop(stop_event: asyncio.Event) -> None:
    """Background asyncio loop advancing simulated orders until stop_event is set."""
    settings = get_settings()
    poll_seconds = max(0.2, float(settings.order_simulator_poll_seconds))
    step_seconds = max(0.0, float(settings.order_simulator_step_seconds))
    logger.info(
        "Order simulator started (poll=%.2fs, step=%.2fs)", poll_seconds, step_seconds
    )
    while not stop_event.is_set():
        try:
            with SessionLocal() as db:
                advanced = advance_simulated_orders_once(
                    db, min_age_seconds=step_seconds
                )
                if advanced > 0:
                    logger.info("Order simulator advanced %d order(s)", advanced)
        except Exception:
            logger.exception("Order simulator iteration failed")

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=poll_seconds)
        except TimeoutError:
            continue
    logger.info("Order simulator stopped gracefully")

