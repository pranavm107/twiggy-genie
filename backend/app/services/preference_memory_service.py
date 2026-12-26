"""User-scoped historical preference memory aggregated from recent eligible orders."""

from __future__ import annotations

import statistics
from collections import Counter
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import desc, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models.auth import User
from app.models.catalog import Dish, DishAllergen, Restaurant
from app.models.transaction import Order
from app.services.auth_service import get_or_create_profile
from app.services.cart_service import _check_dietary_and_allergens

MAX_HISTORY_ORDERS = 20
EXCLUDED_ORDER_STATUSES = ("cancelled", "rejected")


@dataclass(frozen=True)
class HistoricalRestaurantPref:
    restaurant_id: str
    restaurant_name: str
    city: str
    cuisine: str
    order_count: int
    last_ordered_at: datetime


@dataclass(frozen=True)
class HistoricalDishPref:
    dish_id: str
    dish_name: str
    restaurant_id: str
    restaurant_name: str
    order_count: int
    total_quantity: int
    last_ordered_at: datetime


@dataclass(frozen=True)
class RecommendableUsualDish:
    dish_id: str
    dish_name: str
    restaurant_id: str
    restaurant_name: str
    city: str
    price_paise: int
    spice_level: int
    order_count: int
    last_ordered_at: datetime


@dataclass(frozen=True)
class PreferenceMemorySummary:
    eligible_order_count: int
    recurring_cuisines: list[str]
    top_restaurants: list[HistoricalRestaurantPref]
    frequent_dishes: list[HistoricalDishPref]
    recommendable_dishes: list[RecommendableUsualDish]
    typical_budget_paise: int | None
    typical_spice_level: int | None


def build_user_preference_memory(
    db: Session,
    user: User,
    *,
    max_orders: int = MAX_HISTORY_ORDERS,
) -> PreferenceMemorySummary:
    """Aggregate non-PII preference memory strictly from the user's own recent orders.

    Separates raw historical statistics from currently recommendable dishes, re-validating
    every candidate recommendation against live restaurant status, dish availability,
    saved diet/Jain preferences, and fail-closed allergen metadata.
    """
    bounded_limit = max(1, min(int(max_orders), MAX_HISTORY_ORDERS))
    orders = list(
        db.scalars(
            select(Order)
            .options(selectinload(Order.items))
            .where(
                Order.user_id == user.id,
                Order.status.notin_(EXCLUDED_ORDER_STATUSES),
            )
            .order_by(desc(Order.created_at), desc(Order.id))
            .limit(bounded_limit)
        ).all()
    )

    if not orders:
        return PreferenceMemorySummary(
            eligible_order_count=0,
            recurring_cuisines=[],
            top_restaurants=[],
            frequent_dishes=[],
            recommendable_dishes=[],
            typical_budget_paise=None,
            typical_spice_level=None,
        )

    restaurant_ids = {o.restaurant_id for o in orders}
    dish_ids = {it.dish_id for o in orders for it in o.items}

    restaurants_by_id: dict[str, Restaurant] = {
        r.id: r
        for r in db.scalars(
            select(Restaurant)
            .options(joinedload(Restaurant.cuisine))
            .where(Restaurant.id.in_(restaurant_ids))
        ).all()
    }
    dishes_by_id: dict[str, Dish] = (
        {
            d.id: d
            for d in db.scalars(
                select(Dish)
                .options(
                    joinedload(Dish.restaurant).joinedload(Restaurant.cuisine),
                    selectinload(Dish.allergen_links).joinedload(DishAllergen.allergen),
                )
                .where(Dish.id.in_(dish_ids))
            ).all()
        }
        if dish_ids
        else {}
    )

    cuisine_counts: Counter[str] = Counter()
    rest_counts: Counter[str] = Counter()
    rest_last: dict[str, datetime] = {}
    rest_names: dict[str, str] = {}
    rest_cities: dict[str, str] = {}

    dish_order_counts: Counter[str] = Counter()
    dish_qty_totals: Counter[str] = Counter()
    dish_last: dict[str, datetime] = {}
    dish_names: dict[str, str] = {}
    dish_rest_ids: dict[str, str] = {}
    spice_samples: list[int] = []

    for order in orders:
        rid = order.restaurant_id
        rest_counts[rid] += 1
        if rid not in rest_last or order.created_at > rest_last[rid]:
            rest_last[rid] = order.created_at
        rest_names[rid] = order.restaurant_name_snapshot
        rest_cities[rid] = order.delivery_city

        rest_obj = restaurants_by_id.get(rid)
        if rest_obj is not None and rest_obj.cuisine is not None:
            cuisine_counts[rest_obj.cuisine.name] += 1

        seen_dishes_in_order: set[str] = set()
        for item in order.items:
            did = item.dish_id
            dish_qty_totals[did] += item.quantity
            if did not in seen_dishes_in_order:
                dish_order_counts[did] += 1
                seen_dishes_in_order.add(did)
            if did not in dish_last or order.created_at > dish_last[did]:
                dish_last[did] = order.created_at
            dish_names[did] = item.dish_name_snapshot
            dish_rest_ids[did] = rid

            dish_obj = dishes_by_id.get(did)
            if dish_obj is not None:
                spice_samples.extend([dish_obj.spice_level] * max(1, item.quantity))

    recurring_cuisines = [c for c, _ in cuisine_counts.most_common(5)]

    top_restaurants = [
        HistoricalRestaurantPref(
            restaurant_id=rid,
            restaurant_name=(
                restaurants_by_id[rid].name if rid in restaurants_by_id else rest_names[rid]
            ),
            city=(restaurants_by_id[rid].city if rid in restaurants_by_id else rest_cities[rid]),
            cuisine=(
                restaurants_by_id[rid].cuisine.name
                if rid in restaurants_by_id and restaurants_by_id[rid].cuisine is not None
                else "Unknown"
            ),
            order_count=cnt,
            last_ordered_at=rest_last[rid],
        )
        for rid, cnt in sorted(
            rest_counts.items(),
            key=lambda kv: (-kv[1], -rest_last[kv[0]].timestamp(), kv[0]),
        )[:5]
    ]

    frequent_dishes = [
        HistoricalDishPref(
            dish_id=did,
            dish_name=dishes_by_id[did].name if did in dishes_by_id else dish_names[did],
            restaurant_id=dish_rest_ids[did],
            restaurant_name=rest_names.get(dish_rest_ids[did], ""),
            order_count=cnt,
            total_quantity=dish_qty_totals[did],
            last_ordered_at=dish_last[did],
        )
        for did, cnt in sorted(
            dish_order_counts.items(),
            key=lambda kv: (
                -kv[1],
                -dish_qty_totals[kv[0]],
                -dish_last[kv[0]].timestamp(),
                kv[0],
            ),
        )[:10]
    ]

    profile = get_or_create_profile(db, user.id)
    recommendable_dishes: list[RecommendableUsualDish] = []
    for fd in frequent_dishes:
        dish_obj = dishes_by_id.get(fd.dish_id)
        if dish_obj is None or dish_obj.restaurant is None:
            continue
        if dish_obj.restaurant.operating_status != "open":
            continue
        if dish_obj.availability_status != "available":
            continue
        if _check_dietary_and_allergens(dish_obj, profile):
            continue
        if profile.budget_paise is not None and dish_obj.price_paise > profile.budget_paise:
            continue
        recommendable_dishes.append(
            RecommendableUsualDish(
                dish_id=dish_obj.id,
                dish_name=dish_obj.name,
                restaurant_id=dish_obj.restaurant.id,
                restaurant_name=dish_obj.restaurant.name,
                city=dish_obj.restaurant.city,
                price_paise=dish_obj.price_paise,
                spice_level=dish_obj.spice_level,
                order_count=fd.order_count,
                last_ordered_at=fd.last_ordered_at,
            )
        )

    typical_budget_paise = int(statistics.median([o.total_paise for o in orders]))
    typical_spice_level = round(statistics.mean(spice_samples)) if spice_samples else None

    return PreferenceMemorySummary(
        eligible_order_count=len(orders),
        recurring_cuisines=recurring_cuisines,
        top_restaurants=top_restaurants,
        frequent_dishes=frequent_dishes,
        recommendable_dishes=recommendable_dishes,
        typical_budget_paise=typical_budget_paise,
        typical_spice_level=typical_spice_level,
    )

