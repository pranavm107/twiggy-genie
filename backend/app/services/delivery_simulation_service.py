from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.catalog import Dish
from app.models.transaction import Order

# Explicit simulation assumptions (no GPS or live driver integration in Phase 07)
SIMULATED_TRAVEL_MINUTES = 15
DEFAULT_PREP_MINUTES = 15


def compute_simulated_delivery_estimate(
    db: Session, order: Order, *, base_time: datetime | None = None
) -> tuple[int, datetime]:
    """Deterministically estimate prep + simulated travel time without GPS claims."""
    dish_ids = [item.dish_id for item in order.items]
    prep_values = (
        list(db.scalars(select(Dish.prep_minutes).where(Dish.id.in_(dish_ids))).all())
        if dish_ids
        else []
    )
    prep_minutes = max(prep_values) if prep_values else DEFAULT_PREP_MINUTES
    ref = base_time or datetime.now(UTC)
    eta = ref + timedelta(minutes=prep_minutes + SIMULATED_TRAVEL_MINUTES)
    return prep_minutes, eta
