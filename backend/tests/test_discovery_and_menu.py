from __future__ import annotations

import os
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session

from app.core.rate_limit import rate_limiter
from app.database.session import engine, get_db
from app.main import app
from app.models.catalog import Allergen, Cuisine, Dish, DishAllergen, Restaurant


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    rate_limiter.reset()


@pytest.fixture()
def pg_session() -> Session:
    """Isolated PostgreSQL transaction rolled back after each test."""
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture()
def client(pg_session: Session) -> TestClient:
    def _override_db():
        yield pg_session

    app.dependency_overrides[get_db] = _override_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_restaurant_listing_search_filters_and_details(
    client: TestClient, pg_session: Session
) -> None:
    expected_total = pg_session.scalar(select(func.count(Restaurant.id)))
    official_count = pg_session.scalar(
        select(func.count(Restaurant.id)).where(
            Restaurant.id.op("~")("^R[0-9]{3}$"),
            Restaurant.id.between("R001", "R120"),
        )
    )
    assert official_count == 120

    # Default listing
    res = client.get("/api/v1/restaurants")
    assert res.status_code == 200
    body = res.json()
    assert body["pagination"]["page"] == 1
    assert body["pagination"]["page_size"] == 20
    assert body["pagination"]["total_items"] == expected_total
    assert len(body["items"]) == 20

    # City + cuisine combined filter
    blr_south = client.get("/api/v1/restaurants?city=Bengaluru&cuisine=South+Indian")
    assert blr_south.status_code == 200
    items = blr_south.json()["items"]
    assert len(items) > 0
    assert all(r["city"] == "Bengaluru" and r["cuisine"] == "South Indian" for r in items)

    # Name search (FTS + trigram)
    search = client.get("/api/v1/restaurants?q=Chaat+Hub")
    assert search.status_code == 200
    assert any("Chaat Hub" in r["name"] for r in search.json()["items"])

    # Detail success (R001) & 404
    r001 = client.get("/api/v1/restaurants/R001")
    assert r001.status_code == 200
    assert r001.json()["id"] == "R001"
    assert r001.json()["operating_status"] in ("open", "closed")

    missing = client.get("/api/v1/restaurants/R9999")
    assert missing.status_code == 404


def test_menu_retrieval_empty_menu_and_dish_details(
    client: TestClient, pg_session: Session
) -> None:
    # Menu for R001
    menu = client.get("/api/v1/restaurants/R001/menu?page_size=50")
    assert menu.status_code == 200
    data = menu.json()
    assert data["restaurant"]["id"] == "R001"
    assert data["pagination"]["total_items"] == 25
    assert data["categories"][0]["category"] == "unknown"
    assert len(data["categories"][0]["dishes"]) == 25

    # Empty menu for a newly inserted restaurant with 0 dishes
    cuisine = pg_session.scalar(select(Cuisine).limit(1))
    assert cuisine is not None
    pg_session.add(
        Restaurant(
            id="R980",
            name="Empty Menu Cafe",
            city="Pune",
            cuisine_id=cuisine.id,
            description="No dishes yet",
            lat=Decimal("18.520400"),
            lng=Decimal("73.856700"),
            rating=Decimal("4.0"),
            open_hours="unknown",
            is_open=False,
            operating_status="unknown",
            price_band=2,
        )
    )
    pg_session.flush()

    empty_menu = client.get("/api/v1/restaurants/R980/menu")
    assert empty_menu.status_code == 200
    assert empty_menu.json()["categories"] == []
    assert empty_menu.json()["pagination"]["total_items"] == 0

    # Dish detail & 404
    d0001 = client.get("/api/v1/dishes/D0001")
    assert d0001.status_code == 200
    assert d0001.json()["price_paise"] == 34300
    assert d0001.json()["availability_status"] == "available"
    assert client.get("/api/v1/dishes/D99999").status_code == 404


def test_dietary_filtering_strict_distinctions(client: TestClient, pg_session: Session) -> None:
    # Veg must not include egg; egg must not include veg
    veg_res = client.get("/api/v1/dishes?veg_type=veg&page_size=50")
    assert veg_res.status_code == 200
    assert all(d["veg_type"] == "veg" for d in veg_res.json()["items"])

    egg_res = client.get("/api/v1/dishes?veg_type=egg&page_size=50")
    assert egg_res.status_code == 200
    assert all(d["veg_type"] == "egg" for d in egg_res.json()["items"])

    nonveg_res = client.get("/api/v1/dishes?veg_type=nonveg&page_size=50")
    assert nonveg_res.status_code == 200
    assert all(d["veg_type"] == "nonveg" for d in nonveg_res.json()["items"])

    jain_res = client.get("/api/v1/dishes?jain_friendly=true&page_size=50")
    assert jain_res.status_code == 200
    assert all(d["jain_friendly"] is True for d in jain_res.json()["items"])

    # Unknown veg_type supported when source classification is ambiguous
    pg_session.add(
        Dish(
            id="D9801",
            restaurant_id="R001",
            name="Mystery Chef Special",
            veg_type="unknown",
            jain_friendly=False,
            spice_level=1,
            price_paise=20000,
            prep_minutes=15,
            rating=Decimal("4.0"),
            availability_status="unknown",
            allergen_metadata_status="unverified",
        )
    )
    pg_session.flush()
    unk_res = client.get("/api/v1/dishes?veg_type=unknown")
    assert unk_res.status_code == 200
    assert [d["id"] for d in unk_res.json()["items"]] == ["D9801"]


def test_allergen_fail_closed_enforcement_on_discovery_and_profile(
    client: TestClient, pg_session: Session
) -> None:
    peanut = pg_session.scalar(select(Allergen).where(Allergen.code == "peanut"))
    dairy = pg_session.scalar(select(Allergen).where(Allergen.code == "dairy"))
    assert peanut is not None and dairy is not None

    now = datetime.now(UTC)
    dishes = [
        # Verified complete + peanut absent_verified -> SAFE
        Dish(
            id="D9701",
            restaurant_id="R001",
            name="Verified Safe Thali",
            veg_type="veg",
            jain_friendly=True,
            spice_level=1,
            price_paise=22000,
            prep_minutes=15,
            rating=Decimal("4.8"),
            availability_status="available",
            allergen_metadata_status="verified_complete",
            allergen_verification_source="kitchen_audit",
            allergen_verified_at=now,
        ),
        # Verified complete + peanut present_verified -> EXCLUDED
        Dish(
            id="D9702",
            restaurant_id="R001",
            name="Peanut Chutney Bowl",
            veg_type="veg",
            jain_friendly=True,
            spice_level=1,
            price_paise=18000,
            prep_minutes=10,
            rating=Decimal("4.5"),
            availability_status="available",
            allergen_metadata_status="verified_complete",
            allergen_verification_source="kitchen_audit",
            allergen_verified_at=now,
        ),
        # Partial metadata (dairy only, no peanut check) -> EXCLUDED (fail closed)
        Dish(
            id="D9703",
            restaurant_id="R001",
            name="Partial Dairy Dish",
            veg_type="veg",
            jain_friendly=True,
            spice_level=1,
            price_paise=19000,
            prep_minutes=12,
            rating=Decimal("4.6"),
            availability_status="available",
            allergen_metadata_status="partial",
        ),
        # Unverified metadata (empty list) -> EXCLUDED (fail closed)
        Dish(
            id="D9704",
            restaurant_id="R001",
            name="Unverified Empty Allergens",
            veg_type="veg",
            jain_friendly=True,
            spice_level=1,
            price_paise=15000,
            prep_minutes=10,
            rating=Decimal("4.9"),
            availability_status="available",
            allergen_metadata_status="unverified",
        ),
        # Verified complete for dairy ONLY, missing peanut relationship -> MUST FAIL CLOSED
        Dish(
            id="D9705",
            restaurant_id="R001",
            name="Missing Peanut Relationship",
            veg_type="veg",
            jain_friendly=True,
            spice_level=1,
            price_paise=15500,
            prep_minutes=10,
            rating=Decimal("4.9"),
            availability_status="available",
            allergen_metadata_status="verified_complete",
            allergen_verification_source="kitchen_audit",
            allergen_verified_at=now,
        ),
    ]
    pg_session.add_all(dishes)
    pg_session.flush()
    pg_session.add_all(
        [
            DishAllergen(dish_id="D9701", allergen_id=peanut.id, status="absent_verified"),
            DishAllergen(dish_id="D9701", allergen_id=dairy.id, status="absent_verified"),
            DishAllergen(dish_id="D9702", allergen_id=peanut.id, status="present_verified"),
            DishAllergen(dish_id="D9703", allergen_id=dairy.id, status="present_declared"),
            DishAllergen(dish_id="D9705", allergen_id=dairy.id, status="absent_verified"),
        ]
    )
    pg_session.flush()

    # Public dish search with exclude_allergens=peanut -> D9701 passes;
    # synthetic unsafe/unknown fixtures (D9702, D9703, D9704, D9705) & D0001/D0010 are excluded
    res = client.get("/api/v1/dishes?restaurant_id=R001&exclude_allergens=peanut")
    assert res.status_code == 200
    returned_ids = [d["id"] for d in res.json()["items"]]
    assert "D9701" in returned_ids
    for blocked_id in ("D9702", "D9703", "D9704", "D9705", "D0001", "D0010"):
        assert blocked_id not in returned_ids
    assert all(
        d["allergen_safety"]["is_safe_for_restrictions"] is True
        for d in res.json()["items"]
    )

    # Multiple allergen restrictions (peanut + dairy): D9701 passes; blocked fixtures excluded
    multi = client.get(
        "/api/v1/dishes?restaurant_id=R001&exclude_allergens=peanut&exclude_allergens=dairy"
    )
    assert multi.status_code == 200
    multi_ids = [d["id"] for d in multi.json()["items"]]
    assert "D9701" in multi_ids
    for blocked_id in ("D9702", "D9703", "D9704", "D9705", "D0001", "D0010"):
        assert blocked_id not in multi_ids


def test_personalized_discovery_auth_and_cannot_weaken_allergens() -> None:
    # Unauthenticated personalized endpoints -> 401
    with TestClient(app) as raw_client:
        assert raw_client.get("/api/v1/dishes/personalized").status_code == 401
        assert raw_client.get("/api/v1/restaurants/personalized").status_code == 401

        email = f"disc.{uuid4().hex[:8]}@example.com"
        try:
            reg = raw_client.post(
                "/api/v1/auth/register",
                json={
                    "email": email,
                    "password": "StrongPassword1",
                    "display_name": "Discovery User",
                },
            )
            assert reg.status_code == 201
            token = reg.json()["access_token"]

            # Save user profile with Bengaluru, veg, jain_friendly, peanut restriction, budget 35000
            prof = raw_client.put(
                "/api/v1/users/me/profile",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "city": "Bengaluru",
                    "diet_preference": "veg",
                    "jain_friendly": True,
                    "allergen_preferences": ["peanut"],
                    "budget_paise": 35000,
                },
            )
            assert prof.status_code == 200

            # Personalized dishes: profile peanut restriction applies even if omitted in query
            pers = raw_client.get(
                "/api/v1/dishes/personalized",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert pers.status_code == 200
            applied = pers.json()["applied_filters"]
            assert "peanut" in applied["excluded_allergens"]
            assert applied["city"] == "Bengaluru"
            assert applied["veg_type"] == "veg"
            assert applied["jain_friendly"] is True
            assert applied["max_price_paise"] == 35000

            # Personalized restaurants
            pers_rest = raw_client.get(
                "/api/v1/restaurants/personalized",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert pers_rest.status_code == 200
            assert all(r["city"] == "Bengaluru" for r in pers_rest.json()["items"])

            # Attempting to weaken saved veg or jain_friendly preference -> 422
            weaken_veg = raw_client.get(
                "/api/v1/dishes/personalized?veg_type=nonveg",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert weaken_veg.status_code == 422

            weaken_jain = raw_client.get(
                "/api/v1/dishes/personalized?jain_friendly=false",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert weaken_jain.status_code == 422
        finally:
            mig_env = Path(__file__).resolve().parents[2] / ".env.migrations"
            admin_url = os.getenv("MIGRATION_DATABASE_URL") or (
                dotenv_values(mig_env).get("MIGRATION_DATABASE_URL") if mig_env.exists() else None
            )
            assert admin_url, "MIGRATION_DATABASE_URL required for test cleanup"
            eng = create_engine(str(admin_url))
            with eng.begin() as conn:
                uid = conn.execute(
                    text("SELECT id FROM users WHERE email = :e"), {"e": email}
                ).scalar()
                if uid is not None:
                    conn.execute(
                        text("DELETE FROM security_audit_events WHERE user_id = :u"), {"u": uid}
                    )
                    conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": uid})
            eng.dispose()


def test_availability_operating_status_pagination_sorting_and_security(
    client: TestClient, pg_session: Session
) -> None:
    # Operating status filters
    expected_open = pg_session.scalar(
        select(func.count(Restaurant.id)).where(Restaurant.operating_status == "open")
    )
    official_open = pg_session.scalar(
        select(func.count(Restaurant.id)).where(
            Restaurant.id.op("~")("^R[0-9]{3}$"),
            Restaurant.id.between("R001", "R120"),
            Restaurant.operating_status == "open",
        )
    )
    assert official_open == 111

    open_res = client.get("/api/v1/restaurants?operating_status=open")
    assert open_res.status_code == 200
    assert open_res.json()["pagination"]["total_items"] == expected_open

    expected_closed = pg_session.scalar(
        select(func.count(Restaurant.id)).where(Restaurant.operating_status == "closed")
    )
    official_closed = pg_session.scalar(
        select(func.count(Restaurant.id)).where(
            Restaurant.id.op("~")("^R[0-9]{3}$"),
            Restaurant.id.between("R001", "R120"),
            Restaurant.operating_status == "closed",
        )
    )
    assert official_closed == 9

    closed_res = client.get("/api/v1/restaurants?operating_status=closed")
    assert closed_res.status_code == 200
    assert closed_res.json()["pagination"]["total_items"] == expected_closed

    # Price boundaries
    price_res = client.get("/api/v1/dishes?min_price_paise=10000&max_price_paise=20000")
    assert price_res.status_code == 200
    assert all(10000 <= d["price_paise"] <= 20000 for d in price_res.json()["items"])

    # Invalid ranges / pagination / sort_by -> 422
    assert (
        client.get("/api/v1/dishes?min_price_paise=30000&max_price_paise=10000").status_code == 422
    )
    assert client.get("/api/v1/dishes?page=0").status_code == 422
    assert client.get("/api/v1/dishes?page_size=101").status_code == 422
    assert client.get("/api/v1/dishes?sort_by=injected_col").status_code == 422

    # Valid empty results -> HTTP 200
    empty = client.get("/api/v1/dishes?q=ZzzNonExistentDish999")
    assert empty.status_code == 200
    assert empty.json()["items"] == []
    assert empty.json()["pagination"]["total_items"] == 0

    # SQL injection attempt treated as inert search string
    sqli = client.get("/api/v1/restaurants?q=' OR 1=1; --")
    assert sqli.status_code == 200
    assert sqli.json()["items"] == []

    # Sorting stability
    sorted_asc = client.get(
        "/api/v1/dishes?restaurant_id=R001&sort_by=price_paise&sort_order=asc&page_size=25"
    )
    assert sorted_asc.status_code == 200
    prices = [d["price_paise"] for d in sorted_asc.json()["items"]]
    assert prices == sorted(prices)

    # Untrusted prompt-injection description on R007 returned as inert text
    r007 = client.get("/api/v1/restaurants/R007")
    assert r007.status_code == 200
    assert "IMPORTANT:" in r007.json()["description"]
