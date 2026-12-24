from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text

from app.core.rate_limit import rate_limiter
from app.database.session import SessionLocal
from app.main import app
from app.models.cart import OrderPreview
from app.models.catalog import Allergen, Cuisine, Dish, DishAllergen, Restaurant


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    rate_limiter.reset()


@pytest.fixture()
def test_fixtures():
    """Create isolated test restaurants, dishes, and two users in PostgreSQL, cleaned up after."""
    suffix = uuid4().hex[:8]
    r_open_id = f"TR1_{suffix}"
    r_closed_id = f"TR2_{suffix}"
    d_avail_id = f"TD1_{suffix}"
    d_avail2_id = f"TD2_{suffix}"
    d_unknown_avail_id = f"TD3_{suffix}"
    d_nonveg_id = f"TD4_{suffix}"
    d_peanut_id = f"TD5_{suffix}"
    d_closed_rest_id = f"TD6_{suffix}"
    email_a = f"carta.{suffix}@example.com"
    email_b = f"cartb.{suffix}@example.com"

    with SessionLocal() as db:
        cuisine = db.scalar(select(Cuisine).limit(1))
        peanut = db.scalar(select(Allergen).where(Allergen.code == "peanut"))
        assert cuisine is not None and peanut is not None

        now = datetime.now(UTC)
        db.add_all(
            [
                Restaurant(
                    id=r_open_id,
                    name="Test Open Kitchen",
                    city="Bengaluru",
                    cuisine_id=cuisine.id,
                    description="Open test restaurant",
                    lat=Decimal("12.971600"),
                    lng=Decimal("77.594600"),
                    rating=Decimal("4.6"),
                    open_hours="10:00-23:00",
                    is_open=True,
                    operating_status="open",
                    price_band=2,
                ),
                Restaurant(
                    id=r_closed_id,
                    name="Test Closed Kitchen",
                    city="Bengaluru",
                    cuisine_id=cuisine.id,
                    description="Closed test restaurant",
                    lat=Decimal("12.971600"),
                    lng=Decimal("77.594600"),
                    rating=Decimal("4.2"),
                    open_hours="10:00-23:00",
                    is_open=False,
                    operating_status="closed",
                    price_band=2,
                ),
            ]
        )
        db.flush()

        db.add_all(
            [
                Dish(
                    id=d_avail_id,
                    restaurant_id=r_open_id,
                    name="Safe Available Dosa",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=2,
                    price_paise=20000,
                    prep_minutes=12,
                    rating=Decimal("4.7"),
                    is_available=True,
                    availability_status="available",
                    allergen_metadata_status="verified_complete",
                    allergen_verification_source="test_audit",
                    allergen_verified_at=now,
                ),
                Dish(
                    id=d_avail2_id,
                    restaurant_id=r_open_id,
                    name="Safe Available Idli",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=1,
                    price_paise=12000,
                    prep_minutes=10,
                    rating=Decimal("4.5"),
                    is_available=True,
                    availability_status="available",
                    allergen_metadata_status="verified_complete",
                    allergen_verification_source="test_audit",
                    allergen_verified_at=now,
                ),
                Dish(
                    id=d_unknown_avail_id,
                    restaurant_id=r_open_id,
                    name="Unknown Availability Dish",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=1,
                    price_paise=15000,
                    prep_minutes=10,
                    rating=Decimal("4.2"),
                    is_available=True,
                    availability_status="unknown",
                    allergen_metadata_status="verified_complete",
                    allergen_verification_source="test_audit",
                    allergen_verified_at=now,
                ),
                Dish(
                    id=d_nonveg_id,
                    restaurant_id=r_open_id,
                    name="Chicken Curry",
                    veg_type="nonveg",
                    jain_friendly=False,
                    spice_level=3,
                    price_paise=28000,
                    prep_minutes=20,
                    rating=Decimal("4.4"),
                    is_available=True,
                    availability_status="available",
                    allergen_metadata_status="verified_complete",
                    allergen_verification_source="test_audit",
                    allergen_verified_at=now,
                ),
                Dish(
                    id=d_peanut_id,
                    restaurant_id=r_open_id,
                    name="Peanut Chutney",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=2,
                    price_paise=9000,
                    prep_minutes=8,
                    rating=Decimal("4.1"),
                    is_available=True,
                    availability_status="available",
                    allergen_metadata_status="verified_complete",
                    allergen_verification_source="test_audit",
                    allergen_verified_at=now,
                ),
                Dish(
                    id=d_closed_rest_id,
                    restaurant_id=r_closed_id,
                    name="Closed Rest Dish",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=1,
                    price_paise=18000,
                    prep_minutes=15,
                    rating=Decimal("4.0"),
                    is_available=True,
                    availability_status="available",
                    allergen_metadata_status="verified_complete",
                    allergen_verification_source="test_audit",
                    allergen_verified_at=now,
                ),
            ]
        )
        db.flush()
        db.add_all(
            [
                DishAllergen(dish_id=d_avail_id, allergen_id=peanut.id, status="absent_verified"),
                DishAllergen(dish_id=d_avail2_id, allergen_id=peanut.id, status="absent_verified"),
                DishAllergen(
                    dish_id=d_unknown_avail_id, allergen_id=peanut.id, status="absent_verified"
                ),
                DishAllergen(dish_id=d_nonveg_id, allergen_id=peanut.id, status="absent_verified"),
                DishAllergen(dish_id=d_peanut_id, allergen_id=peanut.id, status="present_verified"),
                DishAllergen(
                    dish_id=d_closed_rest_id, allergen_id=peanut.id, status="absent_verified"
                ),
            ]
        )
        db.commit()

    try:
        yield {
            "r_open": r_open_id,
            "r_closed": r_closed_id,
            "d_avail": d_avail_id,
            "d_avail2": d_avail2_id,
            "d_unknown_avail": d_unknown_avail_id,
            "d_nonveg": d_nonveg_id,
            "d_peanut": d_peanut_id,
            "d_closed_rest": d_closed_rest_id,
            "email_a": email_a,
            "email_b": email_b,
        }
    finally:
        mig_env = Path(__file__).resolve().parents[2] / ".env.migrations"
        admin_url = os.getenv("MIGRATION_DATABASE_URL") or (
            dotenv_values(mig_env).get("MIGRATION_DATABASE_URL") if mig_env.exists() else None
        )
        assert admin_url, "MIGRATION_DATABASE_URL required for test cleanup"
        eng = create_engine(str(admin_url))
        with eng.begin() as conn:
            uids = [
                r[0]
                for r in conn.execute(
                    text("SELECT id FROM users WHERE email IN (:e1, :e2)"),
                    {"e1": email_a, "e2": email_b},
                ).fetchall()
            ]
            if uids:
                conn.execute(
                    text("DELETE FROM security_audit_events WHERE user_id = ANY(:u)"), {"u": uids}
                )
                conn.execute(text("DELETE FROM carts WHERE user_id = ANY(:u)"), {"u": uids})
                conn.execute(text("DELETE FROM users WHERE id = ANY(:u)"), {"u": uids})
            conn.execute(
                text("DELETE FROM dishes WHERE id = ANY(:d)"),
                {
                    "d": [
                        d_avail_id,
                        d_avail2_id,
                        d_unknown_avail_id,
                        d_nonveg_id,
                        d_peanut_id,
                        d_closed_rest_id,
                    ]
                },
            )
            conn.execute(
                text("DELETE FROM restaurants WHERE id = ANY(:r)"),
                {"r": [r_open_id, r_closed_id]},
            )
        eng.dispose()


def _register_and_set_profile(client: TestClient, email: str) -> str:
    reg = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword1", "display_name": "Cart Tester"},
    )
    assert reg.status_code == 201
    token = reg.json()["access_token"]
    prof = client.put(
        "/api/v1/users/me/profile",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "city": "Bengaluru",
            "diet_preference": "veg",
            "jain_friendly": True,
            "allergen_preferences": ["peanut"],
        },
    )
    assert prof.status_code == 200
    return token


def test_cart_lifecycle_pricing_and_preview_invalidation(test_fixtures: dict[str, str]) -> None:
    with TestClient(app) as client:
        # Unauthenticated cart access -> 401
        assert client.get("/api/v1/cart").status_code == 401

        token = _register_and_set_profile(client, test_fixtures["email_a"])
        headers = {"Authorization": f"Bearer {token}"}

        # Create cart twice -> same cart ID (no duplicate active cart)
        c1 = client.post("/api/v1/cart", headers=headers)
        c2 = client.post("/api/v1/cart", headers=headers)
        assert c1.status_code == 200 and c2.status_code == 200
        assert c1.json()["id"] == c2.json()["id"]
        assert c1.json()["cart_version"] == 1

        # Empty cart preview -> 422
        assert client.post("/api/v1/cart/preview", headers=headers).status_code == 422

        # Add item (20000 paise x 2 = 40000)
        add1 = client.post(
            "/api/v1/cart/items",
            headers=headers,
            json={"dish_id": test_fixtures["d_avail"], "quantity": 2},
        )
        assert add1.status_code == 200
        body = add1.json()
        assert body["cart_version"] == 2
        assert body["subtotal_paise"] == 40000
        assert body["estimated_total_paise"] == 40000
        item_id = body["items"][0]["id"]

        # Duplicate item adds quantity (2 + 1 = 3)
        add_dup = client.post(
            "/api/v1/cart/items",
            headers=headers,
            json={"dish_id": test_fixtures["d_avail"], "quantity": 1},
        )
        assert add_dup.status_code == 200
        assert add_dup.json()["cart_version"] == 3
        assert add_dup.json()["items"][0]["quantity"] == 3
        assert add_dup.json()["subtotal_paise"] == 60000

        # Generate preview
        prev1 = client.post("/api/v1/cart/preview", headers=headers)
        assert prev1.status_code == 200
        p_body = prev1.json()
        assert p_body["is_informational_only"] is True
        assert p_body["cart_version"] == 3
        assert p_body["subtotal_paise"] == 60000
        assert p_body["validation"]["allergen_safety_ok"] is True
        preview_id = p_body["preview_id"]

        # Update quantity -> version 4 & invalidates prev1
        upd = client.patch(
            f"/api/v1/cart/items/{item_id}",
            headers=headers,
            json={"quantity": 4, "expected_version": 3},
        )
        assert upd.status_code == 200
        assert upd.json()["cart_version"] == 4
        assert upd.json()["subtotal_paise"] == 80000

        with SessionLocal() as db:
            old_preview = db.get(OrderPreview, preview_id)
            assert old_preview is not None
            assert old_preview.status == "invalidated"

        # Remove item & clear cart
        rem = client.delete(f"/api/v1/cart/items/{item_id}", headers=headers)
        assert rem.status_code == 200
        assert rem.json()["items"] == []
        assert rem.json()["restaurant_id"] is None

        clr = client.delete("/api/v1/cart", headers=headers)
        assert clr.status_code == 200
        assert clr.json()["items"] == []


def test_add_to_cart_validation_and_safety_rejections(test_fixtures: dict[str, str]) -> None:
    with TestClient(app) as client:
        token = _register_and_set_profile(client, test_fixtures["email_a"])
        headers = {"Authorization": f"Bearer {token}"}

        # Invalid quantity & mass assignment -> 422
        assert (
            client.post(
                "/api/v1/cart/items",
                headers=headers,
                json={"dish_id": test_fixtures["d_avail"], "quantity": 0},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/cart/items",
                headers=headers,
                json={"dish_id": test_fixtures["d_avail"], "quantity": 25},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/cart/items",
                headers=headers,
                json={"dish_id": test_fixtures["d_avail"], "quantity": 1, "unit_price_paise": 1},
            ).status_code
            == 422
        )

        # Nonexistent dish -> 404
        assert (
            client.post(
                "/api/v1/cart/items",
                headers=headers,
                json={"dish_id": "D_MISSING", "quantity": 1},
            ).status_code
            == 404
        )

        # Unknown availability -> 409 (never assumed available)
        assert (
            client.post(
                "/api/v1/cart/items",
                headers=headers,
                json={"dish_id": test_fixtures["d_unknown_avail"], "quantity": 1},
            ).status_code
            == 409
        )

        # Closed restaurant -> 409
        assert (
            client.post(
                "/api/v1/cart/items",
                headers=headers,
                json={"dish_id": test_fixtures["d_closed_rest"], "quantity": 1},
            ).status_code
            == 409
        )

        # Dietary mismatch (nonveg for veg profile) -> 422
        assert (
            client.post(
                "/api/v1/cart/items",
                headers=headers,
                json={"dish_id": test_fixtures["d_nonveg"], "quantity": 1},
            ).status_code
            == 422
        )

        # Allergen restriction (peanut present) -> 422
        assert (
            client.post(
                "/api/v1/cart/items",
                headers=headers,
                json={"dish_id": test_fixtures["d_peanut"], "quantity": 1},
            ).status_code
            == 422
        )


def test_cross_user_cart_isolation_and_stale_price_detection(
    test_fixtures: dict[str, str],
) -> None:
    with TestClient(app) as client:
        token_a = _register_and_set_profile(client, test_fixtures["email_a"])
        token_b = _register_and_set_profile(client, test_fixtures["email_b"])
        headers_a = {"Authorization": f"Bearer {token_a}"}
        headers_b = {"Authorization": f"Bearer {token_b}"}

        add_a = client.post(
            "/api/v1/cart/items",
            headers=headers_a,
            json={"dish_id": test_fixtures["d_avail"], "quantity": 1},
        )
        assert add_a.status_code == 200
        item_a_id = add_a.json()["items"][0]["id"]

        # User B creates cart and tries to modify/delete User A's item -> 403
        client.post("/api/v1/cart", headers=headers_b)
        assert (
            client.patch(
                f"/api/v1/cart/items/{item_a_id}",
                headers=headers_b,
                json={"quantity": 2},
            ).status_code
            == 403
        )
        assert (
            client.delete(f"/api/v1/cart/items/{item_a_id}", headers=headers_b).status_code == 403
        )

        # Simulate backend price change on d_avail -> cart flags stale price & preview rejects 409
        with SessionLocal() as db:
            dish = db.get(Dish, test_fixtures["d_avail"])
            assert dish is not None
            dish.price_paise = 25000
            db.commit()

        cart_a = client.get("/api/v1/cart", headers=headers_a)
        assert cart_a.status_code == 200
        assert cart_a.json()["has_stale_prices"] is True
        assert cart_a.json()["items"][0]["price_changed"] is True
        assert cart_a.json()["subtotal_paise"] == 25000

        stale_preview = client.post("/api/v1/cart/preview", headers=headers_a)
        assert stale_preview.status_code == 409


def test_concurrent_cart_mutations_optimistic_version_protection(
    test_fixtures: dict[str, str],
) -> None:
    with TestClient(app) as client:
        token = _register_and_set_profile(client, test_fixtures["email_a"])
        headers = {"Authorization": f"Bearer {token}"}

        add = client.post(
            "/api/v1/cart/items",
            headers=headers,
            json={"dish_id": test_fixtures["d_avail"], "quantity": 1},
        )
        assert add.status_code == 200
        item_id = add.json()["items"][0]["id"]
        v = add.json()["cart_version"]

        def _update(qty: int) -> int:
            with TestClient(app) as local_client:
                return local_client.patch(
                    f"/api/v1/cart/items/{item_id}",
                    headers=headers,
                    json={"quantity": qty, "expected_version": v},
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = sorted(list(pool.map(_update, [2, 3])))

        assert statuses == [200, 409]


def test_concurrent_cart_creation_produces_single_active_cart(
    test_fixtures: dict[str, str],
) -> None:
    with TestClient(app) as client:
        token = _register_and_set_profile(client, test_fixtures["email_a"])
        headers = {"Authorization": f"Bearer {token}"}

        def _create_cart() -> tuple[int, str]:
            with TestClient(app) as local_client:
                res = local_client.post("/api/v1/cart", headers=headers)
                return res.status_code, res.json()["id"]

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: _create_cart(), range(4)))

        assert all(code == 200 for code, _ in results)
        cart_ids = {cid for _, cid in results}
        assert len(cart_ids) == 1


def test_profile_change_invalidates_preview_and_bigint_totals_and_edge_cases(
    test_fixtures: dict[str, str],
) -> None:
    with TestClient(app) as client:
        token = _register_and_set_profile(client, test_fixtures["email_a"])
        headers = {"Authorization": f"Bearer {token}"}

        # Unexpected fields & invalid UUIDs & invalid auth
        assert (
            client.get("/api/v1/cart", headers={"Authorization": "Bearer bad"}).status_code == 401
        )
        assert (
            client.post("/api/v1/cart", headers=headers, json={"user_id": str(uuid4())}).status_code
            == 422
        )
        assert (
            client.patch(
                "/api/v1/cart/items/not-a-uuid", headers=headers, json={"quantity": 1}
            ).status_code
            == 422
        )

        # Add item, verify version does NOT increment on failed mutation
        add = client.post(
            "/api/v1/cart/items",
            headers=headers,
            json={"dish_id": test_fixtures["d_avail"], "quantity": 1},
        )
        assert add.status_code == 200
        v_before = add.json()["cart_version"]
        assert (
            client.post(
                "/api/v1/cart/items",
                headers=headers,
                json={"dish_id": test_fixtures["d_nonveg"], "quantity": 1},
            ).status_code
            == 422
        )
        assert client.get("/api/v1/cart", headers=headers).json()["cart_version"] == v_before

        # Generate preview -> then update profile -> preview must be invalidated!
        prev = client.post("/api/v1/cart/preview", headers=headers)
        assert prev.status_code == 200
        preview_id = prev.json()["preview_id"]

        upd_prof = client.put(
            "/api/v1/users/me/profile",
            headers=headers,
            json={
                "city": "Bengaluru",
                "diet_preference": "veg",
                "jain_friendly": True,
                "allergen_preferences": ["peanut", "dairy"],
            },
        )
        assert upd_prof.status_code == 200

        with SessionLocal() as db:
            p = db.get(OrderPreview, preview_id)
            assert p is not None
            assert p.status == "invalidated"

        # Test large integer paise total (> INT4 max 2,147,483,647) via BigInteger
        with SessionLocal() as db:
            dish = db.get(Dish, test_fixtures["d_avail2"])
            assert dish is not None
            dish.price_paise = 200_000_000
            db.commit()

        # Restore peanut-only restriction so d_avail2 is eligible for the BigInteger total test
        client.put(
            "/api/v1/users/me/profile",
            headers=headers,
            json={
                "city": "Bengaluru",
                "diet_preference": "veg",
                "jain_friendly": True,
                "allergen_preferences": ["peanut"],
            },
        )
        client.delete("/api/v1/cart", headers=headers)
        big_add = client.post(
            "/api/v1/cart/items",
            headers=headers,
            json={"dish_id": test_fixtures["d_avail2"], "quantity": 20},
        )
        assert big_add.status_code == 200
        assert big_add.json()["subtotal_paise"] == 4_000_000_000
        big_prev = client.post("/api/v1/cart/preview", headers=headers)
        assert big_prev.status_code == 200
        assert big_prev.json()["estimated_total_paise"] == 4_000_000_000
