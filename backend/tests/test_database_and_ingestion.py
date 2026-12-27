from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database.session import engine
from app.models.catalog import (
    Allergen,
    Cuisine,
    Dish,
    DishAllergen,
    Restaurant,
)
from app.services.ingestion import DishRecordIn, ingest_dataset


@pytest.fixture()
def pg_session() -> Session:
    """Provide an isolated PostgreSQL session wrapped in a rolled-back transaction."""
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


def test_postgres_connectivity_and_utc_timezone(pg_session: Session) -> None:
    assert pg_session.scalar(text("SELECT 1")) == 1
    tz = pg_session.scalar(text("SHOW TIME ZONE"))
    assert tz == "UTC"


def test_alembic_migration_applied(pg_session: Session) -> None:
    version = pg_session.scalar(text("SELECT version_num FROM alembic_version"))
    assert version == "720cb19d8358"


def test_seeded_record_counts_and_relationships(pg_session: Session) -> None:
    official_rest_filter = (
        Restaurant.id.op("~")("^R[0-9]{3}$"),
        Restaurant.id.between("R001", "R120"),
    )
    official_dish_filter = (
        Dish.id.op("~")("^D[0-9]{4}$"),
        Dish.id.between("D0001", "D3000"),
    )
    assert pg_session.scalar(select(func.count(Restaurant.id)).where(*official_rest_filter)) == 120
    assert pg_session.scalar(select(func.count(Dish.id)).where(*official_dish_filter)) == 3000
    assert pg_session.scalar(select(func.count(Cuisine.id))) == 8
    assert pg_session.scalar(select(func.count(Allergen.id))) == 7

    r001 = pg_session.get(Restaurant, "R001")
    assert r001 is not None
    assert r001.cuisine.name == "South Indian"
    assert len(r001.dishes) == 25

    d0001 = pg_session.get(Dish, "D0001")
    assert d0001 is not None
    assert d0001.restaurant_id == "R001"
    assert d0001.price_paise == 34300
    assert isinstance(d0001.price_paise, int)


def test_allergen_metadata_uncertainty_never_marked_verified_free(pg_session: Session) -> None:
    official_dish_filter = (
        Dish.id.op("~")("^D[0-9]{4}$"),
        Dish.id.between("D0001", "D3000"),
    )
    empty_allergen_count = pg_session.scalar(
        select(func.count(Dish.id)).where(
            *official_dish_filter,
            Dish.allergen_metadata_status == "unverified",
        )
    )
    # Dishes with empty source allergen arrays (875) must remain unverified and never
    # receive absent_verified links without an explicit completeness guarantee.
    unverified_with_absent_links = pg_session.scalar(
        select(func.count(Dish.id)).where(
            *official_dish_filter,
            Dish.allergen_metadata_status == "unverified",
            Dish.allergen_links.any(DishAllergen.status == "absent_verified"),
        )
    )
    assert empty_allergen_count == 875
    assert unverified_with_absent_links == 0


def test_foreign_key_and_unique_constraints(pg_session: Session) -> None:
    # FK violation: dish referencing missing restaurant
    with pytest.raises(IntegrityError):
        pg_session.add(
            Dish(
                id="D9999",
                restaurant_id="R999",
                name="Ghost Dish",
                veg_type="veg",
                jain_friendly=False,
                spice_level=1,
                price_paise=10000,
                prep_minutes=10,
                rating=Decimal("4.0"),
                allergen_metadata_status="unverified",
            )
        )
        pg_session.flush()
    pg_session.rollback()

    # Unique constraint on cuisines.name
    with pytest.raises(IntegrityError):
        pg_session.add(Cuisine(name="South Indian", slug="south-indian-dup"))
        pg_session.flush()
    pg_session.rollback()


def test_check_constraints_enforced(pg_session: Session) -> None:
    # Non-positive price_paise
    with pytest.raises(IntegrityError):
        pg_session.add(
            Dish(
                id="D9998",
                restaurant_id="R001",
                name="Free Dish",
                veg_type="veg",
                jain_friendly=False,
                spice_level=1,
                price_paise=0,
                prep_minutes=10,
                rating=Decimal("4.0"),
                allergen_metadata_status="unverified",
            )
        )
        pg_session.flush()
    pg_session.rollback()

    # Invalid veg_type
    with pytest.raises(IntegrityError):
        pg_session.add(
            Dish(
                id="D9997",
                restaurant_id="R001",
                name="Vegan Dish",
                veg_type="vegan",
                jain_friendly=False,
                spice_level=1,
                price_paise=15000,
                prep_minutes=10,
                rating=Decimal("4.0"),
                allergen_metadata_status="unverified",
            )
        )
        pg_session.flush()
    pg_session.rollback()


def test_transaction_rollback_isolates_failures(pg_session: Session) -> None:
    cuisine = pg_session.scalar(select(Cuisine).limit(1))
    assert cuisine is not None
    with pg_session.begin_nested():
        pg_session.add(
            Restaurant(
                id="R990",
                name="Rollback Bistro",
                city="Bengaluru",
                cuisine_id=cuisine.id,
                description="Temporary test restaurant",
                lat=Decimal("12.971600"),
                lng=Decimal("77.594600"),
                rating=Decimal("4.5"),
                open_hours="10:00-22:00",
                is_open=True,
                price_band=2,
            )
        )
        pg_session.flush()
        # Simulate error & rollback savepoint
        pg_session.rollback()

    assert pg_session.get(Restaurant, "R990") is None


def test_dataset_validation_and_duplicate_invalid_handling(
    pg_session: Session, tmp_path: Path
) -> None:
    restaurants = [
        {
            "id": "R901",
            "name": "Test Kitchen",
            "city": "Pune",
            "cuisine": "South Indian",
            "description": "Valid test restaurant",
            "lat": 18.5204,
            "lng": 73.8567,
            "rating": 4.4,
            "open_hours": "10:00-23:00",
            "is_open": True,
            "price_band": 2,
        },
        # Duplicate restaurant id
        {
            "id": "R901",
            "name": "Duplicate Kitchen",
            "city": "Pune",
            "cuisine": "South Indian",
            "description": "Duplicate ID",
            "lat": 18.5204,
            "lng": 73.8567,
            "rating": 4.4,
            "open_hours": "10:00-23:00",
            "is_open": True,
            "price_band": 2,
        },
    ]
    dishes = [
        {
            "id": "D9001",
            "restaurant_id": "R901",
            "name": "Idli Platter",
            "veg_type": "veg",
            "jain_friendly": True,
            "spice_level": 0,
            "allergens": ["dairy"],
            "price": 150,
            "prep_minutes": 12,
            "rating": 4.5,
        },
        # Invalid: negative price
        {
            "id": "D9002",
            "restaurant_id": "R901",
            "name": "Bad Price Dish",
            "veg_type": "veg",
            "jain_friendly": False,
            "spice_level": 2,
            "allergens": [],
            "price": -50,
            "prep_minutes": 10,
            "rating": 4.0,
        },
        # Invalid: missing restaurant_id
        {
            "id": "D9003",
            "restaurant_id": "R999",
            "name": "Orphan Dish",
            "veg_type": "veg",
            "jain_friendly": False,
            "spice_level": 2,
            "allergens": [],
            "price": 100,
            "prep_minutes": 10,
            "rating": 4.0,
        },
    ]
    (tmp_path / "restaurants.json").write_text(json.dumps(restaurants), encoding="utf-8")
    (tmp_path / "dishes.json").write_text(json.dumps(dishes), encoding="utf-8")

    report = ingest_dataset(pg_session, tmp_path, source_format="json")
    assert report.restaurants_inserted == 1
    assert report.dishes_inserted == 1
    assert report.invalid_records == 3

    # Repeated run on valid subset is idempotent
    (tmp_path / "restaurants.json").write_text(json.dumps([restaurants[0]]), encoding="utf-8")
    (tmp_path / "dishes.json").write_text(json.dumps([dishes[0]]), encoding="utf-8")
    repeat = ingest_dataset(pg_session, tmp_path, source_format="json")
    assert repeat.restaurants_inserted == 0
    assert repeat.restaurants_unchanged == 1
    assert repeat.dishes_inserted == 0
    assert repeat.dishes_unchanged == 1
    assert repeat.invalid_records == 0


def test_monetary_precision_unit() -> None:
    rec = DishRecordIn(
        id="D0001",
        restaurant_id="R001",
        name="Mysore Masala Dosa",
        veg_type="veg",
        jain_friendly=False,
        spice_level=4,
        allergens=[],
        price=343,
        prep_minutes=10,
        rating=4.1,
    )
    assert rec.price_paise == 34300


def test_search_queries_correctness(pg_session: Session) -> None:
    # 1. Open Bengaluru South Indian restaurants
    open_blr = pg_session.scalars(
        select(Restaurant)
        .join(Restaurant.cuisine)
        .where(
            Restaurant.city == "Bengaluru",
            Cuisine.name == "South Indian",
            Restaurant.is_open.is_(True),
        )
    ).all()
    assert len(open_blr) > 0
    assert all(r.city == "Bengaluru" and r.is_open for r in open_blr)

    # 2. Veg dishes under ₹300 (30000 paise) excluding declared peanut allergen
    peanut_dish_ids = (
        select(DishAllergen.dish_id).join(DishAllergen.allergen).where(Allergen.code == "peanut")
    )
    safe_veg_dishes = pg_session.scalars(
        select(Dish).where(
            Dish.veg_type == "veg",
            Dish.price_paise <= 30000,
            Dish.allergen_metadata_status == "partial",
            ~Dish.id.in_(peanut_dish_ids),
        )
    ).all()
    assert len(safe_veg_dishes) > 0
    assert all(d.veg_type == "veg" and d.price_paise <= 30000 for d in safe_veg_dishes)

    # 3. Trigram similarity / ILIKE dish search
    dosa_matches = pg_session.scalars(select(Dish).where(Dish.name.ilike("%Dosa%")).limit(10)).all()
    assert len(dosa_matches) > 0
    assert all("dosa" in d.name.lower() for d in dosa_matches)


def test_allergen_safety_audit_fail_closed_semantics(pg_session: Session) -> None:
    """Verify fail-closed allergen filtering distinguishes verified absence."""
    peanut = pg_session.scalar(select(Allergen).where(Allergen.code == "peanut"))
    dairy = pg_session.scalar(select(Allergen).where(Allergen.code == "dairy"))
    assert peanut is not None
    assert dairy is not None

    # 1. Empty allergen list (D0001) is 'unverified', never 'verified_free'
    d0001 = pg_session.get(Dish, "D0001")
    assert d0001 is not None
    assert d0001.allergen_metadata_status == "unverified"

    # 2. Declared allergen dish (dairy only) is 'declared', not a verified complete profile
    dish_declared_only = Dish(
        id="D9101",
        restaurant_id="R001",
        name="Declared Dairy Only",
        veg_type="veg",
        jain_friendly=False,
        spice_level=1,
        price_paise=15000,
        prep_minutes=10,
        rating=Decimal("4.2"),
        allergen_metadata_status="partial",
    )
    dish_verified_absent_peanut = Dish(
        id="D9102",
        restaurant_id="R001",
        name="Verified Peanut Absent",
        veg_type="veg",
        jain_friendly=False,
        spice_level=1,
        price_paise=16000,
        prep_minutes=10,
        rating=Decimal("4.5"),
        allergen_metadata_status="verified_complete",
    )
    dish_unknown_peanut = Dish(
        id="D9103",
        restaurant_id="R001",
        name="Unknown Peanut Status",
        veg_type="veg",
        jain_friendly=False,
        spice_level=1,
        price_paise=17000,
        prep_minutes=10,
        rating=Decimal("4.0"),
        allergen_metadata_status="unverified",
    )
    dish_verified_present_peanut = Dish(
        id="D9104",
        restaurant_id="R001",
        name="Verified Peanut Present",
        veg_type="veg",
        jain_friendly=False,
        spice_level=1,
        price_paise=18000,
        prep_minutes=10,
        rating=Decimal("4.1"),
        allergen_metadata_status="verified_complete",
    )
    pg_session.add_all(
        [
            dish_declared_only,
            dish_verified_absent_peanut,
            dish_unknown_peanut,
            dish_verified_present_peanut,
        ]
    )
    pg_session.flush()

    pg_session.add_all(
        [
            DishAllergen(dish_id="D9101", allergen_id=dairy.id, status="present_declared"),
            DishAllergen(dish_id="D9102", allergen_id=peanut.id, status="absent_verified"),
            DishAllergen(dish_id="D9103", allergen_id=peanut.id, status="unknown"),
            DishAllergen(dish_id="D9104", allergen_id=peanut.id, status="present_verified"),
        ]
    )
    pg_session.flush()

    # Fail-closed query for dishes provably safe for a user with a peanut allergy:
    # Must be 'verified_complete' AND have no non-'absent_verified' row for peanut.
    unsafe_peanut_ids = select(DishAllergen.dish_id).where(
        DishAllergen.allergen_id == peanut.id,
        DishAllergen.status != "absent_verified",
    )
    safe_ids = set(
        pg_session.scalars(
            select(Dish.id).where(
                Dish.id.in_(["D0001", "D9101", "D9102", "D9103", "D9104"]),
                Dish.allergen_metadata_status == "verified_complete",
                ~Dish.id.in_(unsafe_peanut_ids),
            )
        ).all()
    )

    assert safe_ids == {"D9102"}
