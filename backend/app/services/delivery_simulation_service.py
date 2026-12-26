from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.integrations.maps import (
    TravelEstimate,
    estimate_simulated_travel_from_coords,
    get_maps_provider,
)
from app.models.catalog import Dish, Restaurant
from app.models.transaction import Order

# Explicit simulation assumptions (used as deterministic fallback when Maps API is unconfigured)
SIMULATED_TRAVEL_MINUTES = 15
DEFAULT_PREP_MINUTES = 15


def estimate_restaurant_travel(
    restaurant: Restaurant | None,
    *,
    dest_lat: float | None = None,
    dest_lng: float | None = None,
) -> TravelEstimate:
    """Shared deterministic travel-time estimate for a restaurant."""
    if restaurant is None:
        return estimate_simulated_travel_from_coords(None, None)
    return estimate_simulated_travel_from_coords(
        float(restaurant.lat) if restaurant.lat is not None else None,
        float(restaurant.lng) if restaurant.lng is not None else None,
        city=restaurant.city,
        dest_lat=dest_lat,
        dest_lng=dest_lng,
    )


def estimate_dish_eta_minutes(prep_minutes: int, travel_minutes: int) -> int:
    """Compute total dish ETA = preparation time + travel time."""
    return int(prep_minutes) + int(travel_minutes)


def compute_delivery_estimate(
    db: Session,
    order: Order,
    *,
    origin: str = "",
    destination: str = "",
    dest_lat: float | None = None,
    dest_lng: float | None = None,
    base_time: datetime | None = None,
) -> tuple[int, datetime, TravelEstimate]:
    """Estimate prep + travel time via configured MapsProvider or Haversine simulation."""
    dish_ids = [item.dish_id for item in order.items]
    prep_values = (
        list(db.scalars(select(Dish.prep_minutes).where(Dish.id.in_(dish_ids))).all())
        if dish_ids
        else []
    )
    prep_minutes = max(prep_values) if prep_values else DEFAULT_PREP_MINUTES
    provider = get_maps_provider()
    if (
        provider.__class__.__name__ == "GoogleMapsDistanceProvider"
        and origin.strip()
        and destination.strip()
    ):
        travel = provider.estimate_travel(origin=origin, destination=destination)
    else:
        restaurant = db.get(Restaurant, order.restaurant_id)
        travel = estimate_restaurant_travel(restaurant, dest_lat=dest_lat, dest_lng=dest_lng)
    ref = base_time or datetime.now(UTC)
    eta = ref + timedelta(minutes=estimate_dish_eta_minutes(prep_minutes, travel.travel_minutes))
    return prep_minutes, eta, travel


def compute_simulated_delivery_estimate(
    db: Session,
    order: Order,
    *,
    dest_lat: float | None = None,
    dest_lng: float | None = None,
    base_time: datetime | None = None,
) -> tuple[int, datetime]:
    """Deterministically estimate prep + distance-based simulated travel time."""
    dish_ids = [item.dish_id for item in order.items]
    prep_values = (
        list(db.scalars(select(Dish.prep_minutes).where(Dish.id.in_(dish_ids))).all())
        if dish_ids
        else []
    )
    prep_minutes = max(prep_values) if prep_values else DEFAULT_PREP_MINUTES
    restaurant = db.get(Restaurant, order.restaurant_id)
    travel = estimate_restaurant_travel(restaurant, dest_lat=dest_lat, dest_lng=dest_lng)
    ref = base_time or datetime.now(UTC)
    eta = ref + timedelta(minutes=estimate_dish_eta_minutes(prep_minutes, travel.travel_minutes))
    return prep_minutes, eta
