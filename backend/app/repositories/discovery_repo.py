from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sqlalchemy import and_, asc, case, desc, exists, false, func, or_, select, text
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models.catalog import Allergen, Cuisine, Dish, DishAllergen, Restaurant
from app.services.delivery_simulation_service import estimate_restaurant_travel


@dataclass(frozen=True)
class RestaurantQuery:
    q: str | None = None
    city: str | None = None
    cuisine: str | None = None
    operating_status: Literal["open", "closed", "unknown"] | None = None
    min_rating: float | None = None
    veg_type: Literal["veg", "egg", "nonveg", "unknown"] | None = None
    jain_friendly: bool | None = None
    min_price_paise: int | None = None
    max_price_paise: int | None = None
    max_eta_minutes: int | None = None
    sort_by: Literal["relevance", "rating", "price_band", "name"] = "relevance"
    sort_order: Literal["asc", "desc"] = "desc"
    page: int = 1
    page_size: int = 20


@dataclass(frozen=True)
class DishQuery:
    restaurant_id: str | None = None
    q: str | None = None
    city: str | None = None
    cuisine: str | None = None
    veg_type: Literal["veg", "egg", "nonveg", "unknown"] | None = None
    jain_friendly: bool | None = None
    min_rating: float | None = None
    min_spice_level: int | None = None
    max_spice_level: int | None = None
    min_price_paise: int | None = None
    max_price_paise: int | None = None
    max_eta_minutes: int | None = None
    availability_status: Literal["available", "unavailable", "unknown"] | None = None
    excluded_allergens: tuple[str, ...] = ()
    sort_by: Literal["relevance", "price_paise", "rating", "prep_minutes", "name"] = "relevance"
    sort_order: Literal["asc", "desc"] = "desc"
    page: int = 1
    page_size: int = 20


def _build_eta_dish_clause(
    db: Session,
    *,
    max_eta_minutes: int,
    restaurant_id: str | None = None,
    city: str | None = None,
):
    """Build SQL predicate matching dishes where prep_minutes + travel_minutes <= max_eta."""
    stmt = select(Restaurant)
    if restaurant_id:
        stmt = stmt.where(Restaurant.id == restaurant_id)
    if city:
        stmt = stmt.where(func.lower(Restaurant.city) == city.strip().lower())
    restaurants = list(db.scalars(stmt).all())
    clauses = []
    for rest in restaurants:
        travel = estimate_restaurant_travel(rest).travel_minutes
        max_prep = max_eta_minutes - travel
        if max_prep >= 1:
            clauses.append(and_(Dish.restaurant_id == rest.id, Dish.prep_minutes <= max_prep))
    if not clauses:
        return false()
    return or_(*clauses)


def _build_restaurant_filters(db: Session, query: RestaurantQuery) -> list:
    filters = []
    if query.city:
        filters.append(func.lower(Restaurant.city) == query.city.strip().lower())
    if query.cuisine:
        filters.append(func.lower(Cuisine.name) == query.cuisine.strip().lower())
    if query.operating_status:
        filters.append(Restaurant.operating_status == query.operating_status)
    if query.min_rating is not None:
        filters.append(Restaurant.rating >= query.min_rating)

    dish_conds = []
    if query.min_price_paise is not None:
        dish_conds.append(Dish.price_paise >= query.min_price_paise)
    if query.max_price_paise is not None:
        dish_conds.append(Dish.price_paise <= query.max_price_paise)
    if query.veg_type:
        dish_conds.append(Dish.veg_type == query.veg_type)
    if query.jain_friendly is not None:
        dish_conds.append(Dish.jain_friendly.is_(query.jain_friendly))
    if query.max_eta_minutes is not None:
        dish_conds.append(
            _build_eta_dish_clause(db, max_eta_minutes=query.max_eta_minutes, city=query.city)
        )
    if dish_conds:
        filters.append(exists().where(Dish.restaurant_id == Restaurant.id, *dish_conds))

    if query.q:
        term = query.q.strip()
        ts_query = func.plainto_tsquery("simple", term)
        filters.append(
            or_(
                Restaurant.search_vector.op("@@")(ts_query),
                Restaurant.name.bool_op("%")(term),
                Restaurant.name.ilike(f"%{term}%"),
            )
        )
    return filters


def list_restaurants(db: Session, query: RestaurantQuery) -> tuple[list[Restaurant], int]:
    if query.q:
        db.execute(text("SET LOCAL pg_trgm.similarity_threshold = 0.2"))
    filters = _build_restaurant_filters(db, query)

    count_stmt = (
        select(func.count(Restaurant.id))
        .select_from(Restaurant)
        .join(Restaurant.cuisine)
        .where(*filters)
    )
    total = int(db.scalar(count_stmt) or 0)
    if total == 0:
        return [], 0

    stmt = (
        select(Restaurant)
        .join(Restaurant.cuisine)
        .options(joinedload(Restaurant.cuisine))
        .where(*filters)
    )

    order_fn = asc if query.sort_order == "asc" else desc
    if query.sort_by == "relevance":
        open_rank = case(
            (Restaurant.operating_status == "open", 2),
            (Restaurant.operating_status == "unknown", 1),
            else_=0,
        )
        if query.q:
            term = query.q.strip()
            ts_query = func.plainto_tsquery("simple", term)
            relevance = func.ts_rank_cd(Restaurant.search_vector, ts_query) + func.similarity(
                Restaurant.name, term
            )
            stmt = stmt.order_by(
                desc(relevance),
                desc(open_rank),
                desc(Restaurant.rating),
                asc(Restaurant.id),
            )
        else:
            stmt = stmt.order_by(
                desc(open_rank),
                desc(Restaurant.rating),
                asc(Restaurant.id),
            )
    elif query.sort_by == "rating":
        stmt = stmt.order_by(order_fn(Restaurant.rating), asc(Restaurant.id))
    elif query.sort_by == "price_band":
        stmt = stmt.order_by(order_fn(Restaurant.price_band), asc(Restaurant.id))
    else:
        stmt = stmt.order_by(order_fn(Restaurant.name), asc(Restaurant.id))

    offset = (query.page - 1) * query.page_size
    items = list(db.scalars(stmt.offset(offset).limit(query.page_size)).all())
    return items, total


def get_restaurant_by_id(db: Session, restaurant_id: str) -> Restaurant | None:
    return db.scalar(
        select(Restaurant)
        .options(joinedload(Restaurant.cuisine))
        .where(Restaurant.id == restaurant_id)
    )


def _build_dish_filters(db: Session, query: DishQuery) -> list:
    filters = []
    if query.restaurant_id:
        filters.append(Dish.restaurant_id == query.restaurant_id)
    if query.city:
        filters.append(func.lower(Restaurant.city) == query.city.strip().lower())
    if query.cuisine:
        filters.append(func.lower(Cuisine.name) == query.cuisine.strip().lower())
    if query.veg_type:
        filters.append(Dish.veg_type == query.veg_type)
    if query.jain_friendly is not None:
        filters.append(Dish.jain_friendly.is_(query.jain_friendly))
    if query.min_rating is not None:
        filters.append(Dish.rating >= query.min_rating)
    if query.min_spice_level is not None:
        filters.append(Dish.spice_level >= query.min_spice_level)
    if query.max_spice_level is not None:
        filters.append(Dish.spice_level <= query.max_spice_level)
    if query.min_price_paise is not None:
        filters.append(Dish.price_paise >= query.min_price_paise)
    if query.max_price_paise is not None:
        filters.append(Dish.price_paise <= query.max_price_paise)
    if query.max_eta_minutes is not None:
        filters.append(
            _build_eta_dish_clause(
                db,
                max_eta_minutes=query.max_eta_minutes,
                restaurant_id=query.restaurant_id,
                city=query.city,
            )
        )
    if query.availability_status:
        filters.append(Dish.availability_status == query.availability_status)

    # Mandatory fail-closed allergen safety enforcement:
    # A dish is only eligible when allergen_metadata_status == 'verified_complete'
    # AND every restricted allergen has an explicit 'absent_verified' link.
    if query.excluded_allergens:
        restricted = sorted(
            {code.strip().lower() for code in query.excluded_allergens if code.strip()}
        )
        if restricted:
            filters.append(Dish.allergen_metadata_status == "verified_complete")
            for code in restricted:
                filters.append(
                    exists().where(
                        DishAllergen.dish_id == Dish.id,
                        DishAllergen.allergen_id == Allergen.id,
                        Allergen.code == code,
                        DishAllergen.status == "absent_verified",
                    )
                )

    if query.q:
        term = query.q.strip()
        ts_query = func.plainto_tsquery("simple", term)
        filters.append(
            or_(
                Dish.search_vector.op("@@")(ts_query),
                Dish.name.bool_op("%")(term),
                Dish.name.ilike(f"%{term}%"),
            )
        )
    return filters


def list_dishes(db: Session, query: DishQuery) -> tuple[list[Dish], int]:
    if query.q:
        db.execute(text("SET LOCAL pg_trgm.similarity_threshold = 0.2"))
    filters = _build_dish_filters(db, query)

    count_stmt = (
        select(func.count(Dish.id))
        .select_from(Dish)
        .join(Dish.restaurant)
        .join(Restaurant.cuisine)
        .where(*filters)
    )
    total = int(db.scalar(count_stmt) or 0)
    if total == 0:
        return [], 0

    stmt = (
        select(Dish)
        .join(Dish.restaurant)
        .join(Restaurant.cuisine)
        .options(
            joinedload(Dish.restaurant).joinedload(Restaurant.cuisine),
            selectinload(Dish.allergen_links).joinedload(DishAllergen.allergen),
        )
        .where(*filters)
    )

    order_fn = asc if query.sort_order == "asc" else desc
    if query.sort_by == "relevance":
        avail_rank = case(
            (Dish.availability_status == "available", 2),
            (Dish.availability_status == "unknown", 1),
            else_=0,
        )
        if query.q:
            term = query.q.strip()
            ts_query = func.plainto_tsquery("simple", term)
            relevance = func.ts_rank_cd(Dish.search_vector, ts_query) + func.similarity(
                Dish.name, term
            )
            stmt = stmt.order_by(
                desc(relevance),
                desc(avail_rank),
                desc(Dish.rating),
                asc(Dish.id),
            )
        else:
            stmt = stmt.order_by(
                desc(avail_rank),
                desc(Dish.rating),
                asc(Dish.price_paise),
                asc(Dish.id),
            )
    elif query.sort_by == "price_paise":
        stmt = stmt.order_by(order_fn(Dish.price_paise), asc(Dish.id))
    elif query.sort_by == "rating":
        stmt = stmt.order_by(order_fn(Dish.rating), asc(Dish.id))
    elif query.sort_by == "prep_minutes":
        stmt = stmt.order_by(order_fn(Dish.prep_minutes), asc(Dish.id))
    else:
        stmt = stmt.order_by(order_fn(Dish.name), asc(Dish.id))

    offset = (query.page - 1) * query.page_size
    items = list(db.scalars(stmt.offset(offset).limit(query.page_size)).all())
    return items, total


def get_dish_by_id(db: Session, dish_id: str) -> Dish | None:
    return db.scalar(
        select(Dish)
        .options(
            joinedload(Dish.restaurant).joinedload(Restaurant.cuisine),
            selectinload(Dish.allergen_links).joinedload(DishAllergen.allergen),
        )
        .where(Dish.id == dish_id)
    )
