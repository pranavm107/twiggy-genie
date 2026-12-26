"""Isolated, test-only Phase 11 PostgreSQL fixtures.

All fixture IDs use the ``P11`` prefix (e.g. ``P11R01``, ``P11D01``) and
``p11.*@example.com`` emails so they never collide with or modify the
original competition dataset (``R001..R200``, ``D0001..D1000``).
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from dotenv import dotenv_values
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from app.models.catalog import Allergen, Cuisine, Dish, DishAllergen, Restaurant

PHASE11_RESTAURANT_IDS = ("P11R01", "P11R02", "P11R03")
PHASE11_DISH_IDS = ("P11D01", "P11D02", "P11D03", "P11D04", "P11D05", "P11D06")


def _get_admin_url() -> str:
    mig_env = Path(__file__).resolve().parents[2] / ".env.migrations"
    admin_url = os.getenv("MIGRATION_DATABASE_URL") or (
        dotenv_values(mig_env).get("MIGRATION_DATABASE_URL") if mig_env.exists() else None
    )
    assert admin_url, "MIGRATION_DATABASE_URL required for isolated Phase 11 fixtures"
    return str(admin_url)


def unique_p11_email(prefix: str = "p11") -> str:
    return f"p11.{prefix}.{uuid4().hex[:8]}@example.com"


def cleanup_p11_users(emails: list[str]) -> None:
    if not emails:
        return
    eng = create_engine(_get_admin_url())
    with eng.begin() as conn:
        conn.execute(
            text(
                "ALTER TABLE trustledger_audit_events "
                "DISABLE TRIGGER trg_trustledger_audit_immutable"
            )
        )
        conn.execute(
            text("ALTER TABLE order_lifecycle_events DISABLE TRIGGER trg_order_events_immutable")
        )
        try:
            for email in emails:
                uid = conn.execute(
                    text("SELECT id FROM users WHERE email = :e"), {"e": email.lower()}
                ).scalar()
                if uid is not None:
                    conn.execute(
                        text(
                            "DELETE FROM order_lifecycle_events "
                            "WHERE order_id IN (SELECT id FROM orders WHERE user_id = :u)"
                        ),
                        {"u": uid},
                    )
                    conn.execute(
                        text(
                            "DELETE FROM notification_outbox "
                            "WHERE order_id IN (SELECT id FROM orders WHERE user_id = :u)"
                        ),
                        {"u": uid},
                    )
                    conn.execute(
                        text(
                            "DELETE FROM delivery_assignments "
                            "WHERE order_id IN (SELECT id FROM orders WHERE user_id = :u)"
                        ),
                        {"u": uid},
                    )
                    conn.execute(
                        text(
                            "DELETE FROM order_items "
                            "WHERE order_id IN (SELECT id FROM orders WHERE user_id = :u)"
                        ),
                        {"u": uid},
                    )
                    conn.execute(text("DELETE FROM orders WHERE user_id = :u"), {"u": uid})
                    conn.execute(
                        text("DELETE FROM trustledger_audit_events WHERE user_id = :u"),
                        {"u": uid},
                    )
                    conn.execute(
                        text("DELETE FROM transaction_authorizations WHERE user_id = :u"),
                        {"u": uid},
                    )
                    conn.execute(text("DELETE FROM order_previews WHERE user_id = :u"), {"u": uid})
                    conn.execute(
                        text(
                            "DELETE FROM cart_items "
                            "WHERE cart_id IN (SELECT id FROM carts WHERE user_id = :u)"
                        ),
                        {"u": uid},
                    )
                    conn.execute(text("DELETE FROM carts WHERE user_id = :u"), {"u": uid})
                    conn.execute(text("DELETE FROM conversations WHERE user_id = :u"), {"u": uid})
                    conn.execute(
                        text("DELETE FROM security_audit_events WHERE user_id = :u"), {"u": uid}
                    )
                    conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": uid})
        finally:
            conn.execute(
                text(
                    "ALTER TABLE trustledger_audit_events "
                    "ENABLE TRIGGER trg_trustledger_audit_immutable"
                )
            )
            conn.execute(
                text("ALTER TABLE order_lifecycle_events ENABLE TRIGGER trg_order_events_immutable")
            )
    eng.dispose()


def cleanup_p11_catalog() -> None:
    eng = create_engine(_get_admin_url())
    with eng.begin() as conn:
        stale_emails = [
            row[0]
            for row in conn.execute(
                text("SELECT email FROM users WHERE email LIKE 'p11.%@example.com'")
            ).fetchall()
        ]
    eng.dispose()
    if stale_emails:
        cleanup_p11_users(stale_emails)

    eng = create_engine(_get_admin_url())
    with eng.begin() as conn:
        conn.execute(
            text("DELETE FROM cart_items WHERE dish_id = ANY(:ids)"),
            {"ids": list(PHASE11_DISH_IDS)},
        )
        conn.execute(
            text("DELETE FROM carts WHERE restaurant_id = ANY(:ids)"),
            {"ids": list(PHASE11_RESTAURANT_IDS)},
        )
        conn.execute(
            text("DELETE FROM dish_allergens WHERE dish_id = ANY(:ids)"),
            {"ids": list(PHASE11_DISH_IDS)},
        )
        conn.execute(
            text("DELETE FROM dishes WHERE id = ANY(:ids)"),
            {"ids": list(PHASE11_DISH_IDS)},
        )
        conn.execute(
            text("DELETE FROM restaurant_staff_assignments WHERE restaurant_id = ANY(:ids)"),
            {"ids": list(PHASE11_RESTAURANT_IDS)},
        )
        conn.execute(
            text("DELETE FROM restaurants WHERE id = ANY(:ids)"),
            {"ids": list(PHASE11_RESTAURANT_IDS)},
        )
    eng.dispose()


def seed_p11_catalog() -> dict[str, str]:
    """Seed isolated test-only restaurants and dishes into PostgreSQL."""
    cleanup_p11_catalog()
    eng = create_engine(_get_admin_url())
    SessionMaker = sessionmaker(bind=eng, autoflush=False, autocommit=False)
    now = datetime.now(UTC)

    with SessionMaker() as db:
        cuisine_si = db.scalar(select(Cuisine).where(Cuisine.slug == "south-indian"))
        if cuisine_si is None:
            cuisine_si = Cuisine(name="South Indian", slug="south-indian")
            db.add(cuisine_si)
            db.flush()

        cuisine_ni = db.scalar(select(Cuisine).where(Cuisine.slug == "north-indian"))
        if cuisine_ni is None:
            cuisine_ni = Cuisine(name="North Indian", slug="north-indian")
            db.add(cuisine_ni)
            db.flush()

        peanut = db.scalar(select(Allergen).where(Allergen.code == "peanut"))
        if peanut is None:
            peanut = Allergen(code="peanut", display_name="Peanut")
            db.add(peanut)
            db.flush()

        restaurants = [
            Restaurant(
                id="P11R01",
                name="Phase11 Spice Garden [TEST]",
                city="Bengaluru",
                cuisine_id=cuisine_si.id,
                description="Test-only verified restaurant in Bengaluru.",
                lat=Decimal("12.971600"),
                lng=Decimal("77.594600"),
                rating=Decimal("4.6"),
                open_hours="09:00-23:00",
                is_open=True,
                operating_status="open",
                price_band=2,
            ),
            Restaurant(
                id="P11R02",
                name="Phase11 Royal Kitchen [TEST]",
                city="Mumbai",
                cuisine_id=cuisine_ni.id,
                description="Test-only North Indian restaurant in Mumbai.",
                lat=Decimal("19.076000"),
                lng=Decimal("72.877700"),
                rating=Decimal("4.4"),
                open_hours="10:00-23:00",
                is_open=True,
                operating_status="open",
                price_band=3,
            ),
            Restaurant(
                id="P11R03",
                name="Phase11 Closed Bistro [TEST]",
                city="Bengaluru",
                cuisine_id=cuisine_si.id,
                description="Test-only closed restaurant.",
                lat=Decimal("12.971600"),
                lng=Decimal("77.594600"),
                rating=Decimal("4.0"),
                open_hours="09:00-11:00",
                is_open=False,
                operating_status="closed",
                price_band=2,
            ),
        ]
        for r in restaurants:
            db.add(r)
        db.flush()

        dishes = [
            # Below 2000 INR (249.00 INR = 24900 paise)
            Dish(
                id="P11D01",
                restaurant_id="P11R01",
                name="P11 Jain Masala Dosa [TEST]",
                veg_type="veg",
                jain_friendly=True,
                spice_level=2,
                price_paise=24900,
                prep_minutes=20,
                rating=Decimal("4.7"),
                is_available=True,
                availability_status="available",
                allergen_metadata_status="verified_complete",
                allergen_verification_source="phase11_test_fixture",
                allergen_verified_at=now,
            ),
            # Exact 2000 INR when qty=2 (1000.00 INR * 2 = 200000 paise)
            Dish(
                id="P11D02",
                restaurant_id="P11R01",
                name="P11 Royal Feast Box [TEST]",
                veg_type="veg",
                jain_friendly=False,
                spice_level=2,
                price_paise=100000,
                prep_minutes=30,
                rating=Decimal("4.8"),
                is_available=True,
                availability_status="available",
                allergen_metadata_status="verified_complete",
                allergen_verification_source="phase11_test_fixture",
                allergen_verified_at=now,
            ),
            # Above 2000 INR (2500.00 INR = 250000 paise)
            Dish(
                id="P11D03",
                restaurant_id="P11R01",
                name="P11 Grand Catering Thali [TEST]",
                veg_type="veg",
                jain_friendly=False,
                spice_level=1,
                price_paise=250000,
                prep_minutes=45,
                rating=Decimal("4.9"),
                is_available=True,
                availability_status="available",
                allergen_metadata_status="verified_complete",
                allergen_verification_source="phase11_test_fixture",
                allergen_verified_at=now,
            ),
            # Unavailable dish
            Dish(
                id="P11D04",
                restaurant_id="P11R01",
                name="P11 Sold Out Special [TEST]",
                veg_type="veg",
                jain_friendly=False,
                spice_level=2,
                price_paise=15000,
                prep_minutes=15,
                rating=Decimal("4.2"),
                is_available=False,
                availability_status="unavailable",
                allergen_metadata_status="verified_complete",
                allergen_verification_source="phase11_test_fixture",
                allergen_verified_at=now,
            ),
            # Incomplete allergen metadata
            Dish(
                id="P11D05",
                restaurant_id="P11R01",
                name="P11 Unverified Bowl [TEST]",
                veg_type="veg",
                jain_friendly=False,
                spice_level=2,
                price_paise=18000,
                prep_minutes=20,
                rating=Decimal("4.1"),
                is_available=True,
                availability_status="available",
                allergen_metadata_status="unverified",
                allergen_verification_source=None,
                allergen_verified_at=None,
            ),
            # Verified peanut allergen
            Dish(
                id="P11D06",
                restaurant_id="P11R02",
                name="P11 Peanut Satay Platter [TEST]",
                veg_type="nonveg",
                jain_friendly=False,
                spice_level=3,
                price_paise=22000,
                prep_minutes=25,
                rating=Decimal("4.5"),
                is_available=True,
                availability_status="available",
                allergen_metadata_status="verified_complete",
                allergen_verification_source="phase11_test_fixture",
                allergen_verified_at=now,
            ),
        ]
        for d in dishes:
            db.add(d)
        db.flush()

        db.add(DishAllergen(dish_id="P11D01", allergen_id=peanut.id, status="absent_verified"))
        db.add(DishAllergen(dish_id="P11D02", allergen_id=peanut.id, status="absent_verified"))
        db.add(DishAllergen(dish_id="P11D03", allergen_id=peanut.id, status="absent_verified"))
        db.add(DishAllergen(dish_id="P11D06", allergen_id=peanut.id, status="present_verified"))
        db.commit()

    eng.dispose()
    return {
        "open_blr_restaurant": "P11R01",
        "open_bom_restaurant": "P11R02",
        "closed_blr_restaurant": "P11R03",
        "dish_under_2000": "P11D01",
        "dish_1000": "P11D02",
        "dish_over_2000": "P11D03",
        "dish_unavailable": "P11D04",
        "dish_unverified_allergen": "P11D05",
        "dish_peanut": "P11D06",
    }


@contextmanager
def isolated_p11_catalog() -> Iterator[dict[str, str]]:
    """Seed isolated test-only restaurants and dishes, and clean up afterwards."""
    ids = seed_p11_catalog()
    try:
        yield ids
    finally:
        cleanup_p11_catalog()
