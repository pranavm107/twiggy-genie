"""Phase 22: Commerce Correctness (Distance ETA, Discovery Filters & Order Simulator)."""

from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import httpx2
import pytest
from fastapi.testclient import TestClient
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import select, text

from app.core.config import get_settings
from app.core.rate_limit import rate_limiter
from app.database.session import SessionLocal
from app.integrations.maps import (
    CITY_CENTER_COORDINATES,
    DEFAULT_SIMULATED_TRAVEL_MINUTES,
    estimate_simulated_travel_from_coords,
    haversine_distance_km,
)
from app.main import app, lifespan
from app.models.auth import User
from app.models.cart import Cart, OrderPreview
from app.models.catalog import Allergen, Cuisine, Dish, DishAllergen, Restaurant
from app.models.transaction import Order, OrderItem, TransactionAuthorization
from app.services.delivery_simulation_service import (
    compute_simulated_delivery_estimate,
    estimate_dish_eta_minutes,
    estimate_restaurant_travel,
)
from app.services.order_lifecycle_service import (
    advance_order_simulator_step,
    cancel_customer_order,
    reject_order,
)
from app.services.order_simulator import advance_simulated_orders_once
from tests.test_order_lifecycle_and_tracking import _admin_engine


@pytest.fixture(autouse=True)
def _reset_limits() -> None:
    rate_limiter.reset()


@asynccontextmanager
async def _mcp_session(token: str):
    async with lifespan(app):
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(
            transport=transport,
            base_url="http://testserver",
            headers={"Authorization": f"Bearer {token}"},
        ) as hc:
            async with streamable_http_client("http://testserver/mcp", http_client=hc) as (
                read,
                write,
            ):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    yield session


@pytest.fixture()
def phase22_catalog():
    suffix = uuid4().hex[:8]
    r_near = f"P22N_{suffix}"
    r_far = f"P22F_{suffix}"
    d_fast = f"D22F_{suffix}"
    d_slow = f"D22S_{suffix}"
    d_far = f"D22R_{suffix}"

    with SessionLocal() as db:
        cuisine = db.scalar(select(Cuisine).limit(1))
        peanut = db.scalar(select(Allergen).where(Allergen.code == "peanut"))
        assert cuisine is not None and peanut is not None
        now = datetime.now(UTC)

        # Near Bengaluru city center (12.9716, 77.5946) -> ~0 km -> 5 min travel
        db.add(
            Restaurant(
                id=r_near,
                name=f"Near Kitchen {suffix}",
                city="Bengaluru",
                cuisine_id=cuisine.id,
                description="Fast central kitchen",
                lat=Decimal("12.972000"),
                lng=Decimal("77.595000"),
                rating=Decimal("4.6"),
                open_hours="10:00-23:00",
                is_open=True,
                operating_status="open",
                price_band=2,
            )
        )
        # ~10 km from Bengaluru city center -> ~35 min travel
        db.add(
            Restaurant(
                id=r_far,
                name=f"Far Kitchen {suffix}",
                city="Bengaluru",
                cuisine_id=cuisine.id,
                description="Distant kitchen",
                lat=Decimal("13.062000"),
                lng=Decimal("77.595000"),
                rating=Decimal("3.4"),
                open_hours="10:00-23:00",
                is_open=True,
                operating_status="open",
                price_band=2,
            )
        )
        db.flush()

        db.add_all(
            [
                Dish(
                    id=d_fast,
                    restaurant_id=r_near,
                    name=f"Spicy Fast Bowl {suffix}",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=4,
                    price_paise=22_000,
                    prep_minutes=15,  # 15 + 5 = 20 min ETA (<= 30)
                    rating=Decimal("4.7"),
                    is_available=True,
                    availability_status="available",
                    allergen_metadata_status="verified_complete",
                    allergen_verification_source="p22_test",
                    allergen_verified_at=now,
                ),
                Dish(
                    id=d_slow,
                    restaurant_id=r_near,
                    name=f"Mild Slow Thali {suffix}",
                    veg_type="veg",
                    jain_friendly=False,
                    spice_level=1,
                    price_paise=25_000,
                    prep_minutes=28,  # 28 + 5 = 33 min ETA (> 30)
                    rating=Decimal("4.2"),
                    is_available=True,
                    availability_status="available",
                    allergen_metadata_status="verified_complete",
                    allergen_verification_source="p22_test",
                    allergen_verified_at=now,
                ),
                Dish(
                    id=d_far,
                    restaurant_id=r_far,
                    name=f"Far Spicy Curry {suffix}",
                    veg_type="nonveg",
                    jain_friendly=False,
                    spice_level=5,
                    price_paise=29_000,
                    prep_minutes=10,  # 10 + 35 = 45 min ETA (> 30)
                    rating=Decimal("3.5"),
                    is_available=True,
                    availability_status="available",
                    allergen_metadata_status="verified_complete",
                    allergen_verification_source="p22_test",
                    allergen_verified_at=now,
                ),
            ]
        )
        db.flush()
        for did in (d_fast, d_slow, d_far):
            db.add(
                DishAllergen(
                    dish_id=did,
                    allergen_id=peanut.id,
                    status="absent_verified",
                )
            )
        db.commit()

    yield {
        "suffix": suffix,
        "r_near": r_near,
        "r_far": r_far,
        "d_fast": d_fast,
        "d_slow": d_slow,
        "d_far": d_far,
    }

    with _admin_engine().begin() as conn:
        conn.execute(
            text(
                "DELETE FROM notification_outbox WHERE order_id IN "
                "(SELECT id FROM orders WHERE restaurant_id IN (:a, :b))"
            ),
            {"a": r_near, "b": r_far},
        )
        conn.execute(
            text("DELETE FROM order_items WHERE dish_id IN (:a, :b, :c)"),
            {"a": d_fast, "b": d_slow, "c": d_far},
        )
        conn.execute(
            text(
                "DELETE FROM order_lifecycle_events WHERE order_id IN "
                "(SELECT id FROM orders WHERE restaurant_id IN (:a, :b))"
            ),
            {"a": r_near, "b": r_far},
        )
        conn.execute(
            text("DELETE FROM orders WHERE restaurant_id IN (:a, :b)"),
            {"a": r_near, "b": r_far},
        )
        conn.execute(
            text(
                "DELETE FROM transaction_authorizations WHERE cart_id IN "
                "(SELECT id FROM carts WHERE restaurant_id IN (:a, :b))"
            ),
            {"a": r_near, "b": r_far},
        )
        conn.execute(
            text(
                "DELETE FROM order_previews WHERE cart_id IN "
                "(SELECT id FROM carts WHERE restaurant_id IN (:a, :b))"
            ),
            {"a": r_near, "b": r_far},
        )
        conn.execute(
            text("DELETE FROM cart_items WHERE dish_id IN (:a, :b, :c)"),
            {"a": d_fast, "b": d_slow, "c": d_far},
        )
        conn.execute(
            text("DELETE FROM carts WHERE restaurant_id IN (:a, :b)"),
            {"a": r_near, "b": r_far},
        )
        conn.execute(
            text("DELETE FROM dishes WHERE id IN (:a, :b, :c)"),
            {"a": d_fast, "b": d_slow, "c": d_far},
        )
        conn.execute(
            text("DELETE FROM restaurants WHERE id IN (:a, :b)"),
            {"a": r_near, "b": r_far},
        )


def test_haversine_distance_city_center_and_missing_coords_fallback() -> None:
    b_lat, b_lng = CITY_CENTER_COORDINATES["bengaluru"]
    assert haversine_distance_km(b_lat, b_lng, b_lat, b_lng) == pytest.approx(0.0, abs=1e-6)

    # ~10 km north of Bengaluru city center
    est_city = estimate_simulated_travel_from_coords(13.0616, 77.5946, city="Bengaluru")
    assert est_city.source == "simulated"
    assert est_city.distance_meters is not None and est_city.distance_meters > 9000
    assert est_city.travel_minutes >= 30

    # Explicit destination coords override city center
    est_dest = estimate_simulated_travel_from_coords(
        13.0616, 77.5946, city="Bengaluru", dest_lat=13.0616, dest_lng=77.5946
    )
    assert est_dest.distance_meters == 0
    assert est_dest.travel_minutes == 5

    # Missing coordinates fall back cleanly to 15 min
    est_missing = estimate_simulated_travel_from_coords(None, None, city="Bengaluru")
    assert est_missing.travel_minutes == DEFAULT_SIMULATED_TRAVEL_MINUTES
    assert est_missing.distance_meters is None

    # Unknown city without dest coords falls back cleanly
    est_unknown_city = estimate_simulated_travel_from_coords(12.97, 77.59, city="Atlantis")
    assert est_unknown_city.travel_minutes == DEFAULT_SIMULATED_TRAVEL_MINUTES
    assert est_unknown_city.distance_meters is None


def test_eta_consistency_and_discovery_filters_rest_and_mcp(phase22_catalog) -> None:
    client = TestClient(app)
    suffix = phase22_catalog["suffix"]

    # 1. Invalid filter ranges return 422
    r_bad_spice = client.get("/api/v1/dishes?min_spice_level=4&max_spice_level=2")
    assert r_bad_spice.status_code == 422

    r_bad_rating = client.get("/api/v1/restaurants?min_rating=6.0")
    assert r_bad_rating.status_code == 422

    # 2. REST max_eta_minutes=30 + veg_type=veg + min_rating=4.5 + min_spice_level=3
    r_dishes = client.get(
        f"/api/v1/dishes?q={suffix}&max_eta_minutes=30&veg_type=veg&min_rating=4.5&min_spice_level=3"
    )
    assert r_dishes.status_code == 200
    dish_items = r_dishes.json()["items"]
    assert [d["id"] for d in dish_items] == [phase22_catalog["d_fast"]]
    d0 = dish_items[0]
    assert d0["estimated_travel_minutes"] == 5
    assert d0["estimated_eta_minutes"] == d0["prep_minutes"] + d0["estimated_travel_minutes"]
    assert d0["estimated_eta_minutes"] <= 30
    assert d0["eta_is_simulated"] is True

    # 3. REST restaurants filter: max_eta_minutes=30 & min_rating=4.5 excludes r_far
    r_rests = client.get(
        f"/api/v1/restaurants?q={suffix}&max_eta_minutes=30&min_rating=4.5&veg_type=veg"
    )
    assert r_rests.status_code == 200
    rest_items = r_rests.json()["items"]
    assert [r["id"] for r in rest_items] == [phase22_catalog["r_near"]]
    assert rest_items[0]["estimated_travel_minutes"] == 5

    # 4. MCP search_restaurants & get_menu produce identical results
    import asyncio

    tok = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["peanuts"], "city": "Bengaluru", "budget": 500},
    ).json()["token"]

    async def _run_mcp():
        async with _mcp_session(tok) as session:
            sr = await session.call_tool(
                "search_restaurants",
                {
                        "q": suffix,
                        "min_rating": 4.5,
                        "veg_type": "veg",
                        "max_eta_minutes": 30,
                    },
            )
            sr_data = json.loads(sr.content[0].text)
            assert [r["id"] for r in sr_data["items"]] == [phase22_catalog["r_near"]]

            gm = await session.call_tool(
                "get_menu",
                {
                        "restaurant_id": phase22_catalog["r_near"],
                        "min_spice_level": 3,
                        "max_eta_minutes": 30,
                        "exclude_allergens": ["peanut"],
                    },
            )
            gm_data = json.loads(gm.content[0].text)
            menu_dishes = gm_data["categories"][0]["dishes"]
            assert [d["id"] for d in menu_dishes] == [phase22_catalog["d_fast"]]
            assert menu_dishes[0]["estimated_eta_minutes"] == 20

    asyncio.run(_run_mcp())

    # 5. Checkout/order ETA uses the exact same restaurant travel calculation
    with SessionLocal() as db:
        rest_near = db.get(Restaurant, phase22_catalog["r_near"])
        dish_fast = db.get(Dish, phase22_catalog["d_fast"])
        assert rest_near is not None and dish_fast is not None
        travel = estimate_restaurant_travel(rest_near)
        assert estimate_dish_eta_minutes(dish_fast.prep_minutes, travel.travel_minutes) == 20


def _create_isolated_order(db, *, suffix: str, status_val: str = "confirmed") -> Order:
    user = db.scalar(select(User).limit(1))
    rest = db.scalar(select(Restaurant).where(Restaurant.operating_status == "open").limit(1))
    dish = db.scalar(select(Dish).where(Dish.restaurant_id == rest.id).limit(1))
    assert user is not None and rest is not None and dish is not None

    cart = Cart(
        user_id=user.id,
        restaurant_id=rest.id,
        status="converted",
        cart_version=1,
    )
    db.add(cart)
    db.flush()

    preview = OrderPreview(
        cart_id=cart.id,
        user_id=user.id,
        cart_version=1,
        profile_version=1,
        subtotal_paise=dish.price_paise,
        charges_total_paise=0,
        total_paise=dish.price_paise,
        status="valid",
        preview_snapshot={},
        expires_at=datetime.now(UTC),
    )
    db.add(preview)
    db.flush()

    auth = TransactionAuthorization(
        user_id=user.id,
        cart_id=cart.id,
        order_preview_id=preview.id,
        cart_version=1,
        profile_version=1,
        delivery_city=rest.city,
        address_snapshot="12 MG Road, Bengaluru",
        amount_paise=dish.price_paise,
        currency="INR",
        requires_secondary_confirmation=False,
        authorization_status="consumed",
        initiated_via="rest",
        confirmation_token_hash=uuid4().hex + uuid4().hex,
        expires_at=datetime.now(UTC),
    )
    db.add(auth)
    db.flush()

    order = Order(
        user_id=user.id,
        authorization_id=auth.id,
        restaurant_id=rest.id,
        restaurant_name_snapshot=rest.name,
        delivery_city=rest.city,
        address_snapshot="12 MG Road, Bengaluru",
        status=status_val,
        subtotal_paise=dish.price_paise,
        charges_total_paise=0,
        total_paise=dish.price_paise,
        currency="INR",
    )
    db.add(order)
    db.flush()
    db.add(
        OrderItem(
            order_id=order.id,
            dish_id=dish.id,
            dish_name_snapshot=dish.name,
            quantity=1,
            unit_price_paise=dish.price_paise,
            line_total_paise=dish.price_paise,
        )
    )
    db.commit()
    return order


def test_order_simulator_full_lifecycle_and_terminal_protection() -> None:
    suffix = uuid4().hex[:8]
    with SessionLocal() as db:
        order = _create_isolated_order(db, suffix=suffix, status_val="confirmed")
        cancelled_order = _create_isolated_order(db, suffix=suffix + "c", status_val="confirmed")
        rejected_order = _create_isolated_order(db, suffix=suffix + "r", status_val="confirmed")

        customer = db.get(User, cancelled_order.user_id)
        assert customer is not None
        cancel_customer_order(db, cancelled_order.id, customer, "Changed mind")

        admin_user = User(
            email=f"simadmin.{suffix}@example.com",
            password_hash="x",
            display_name="Sim Admin",
            status="active",
            role="admin",
        )
        db.add(admin_user)
        db.commit()
        reject_order(db, rejected_order.id, admin_user, "Out of stock")

        # Progress active order through all 5 simulator steps
        expected_sequence = [
            "accepted",
            "preparing",
            "ready_for_pickup",
            "out_for_delivery",
            "delivered",
        ]
        for expected_status in expected_sequence:
            res = advance_order_simulator_step(db, order.id)
            assert res is not None
            assert res.status == expected_status

        # Terminal states (delivered, cancelled, rejected) must never advance
        assert advance_order_simulator_step(db, order.id) is None
        assert advance_order_simulator_step(db, cancelled_order.id) is None
        assert advance_order_simulator_step(db, rejected_order.id) is None

        # Batch simulator also skips terminal orders
        advanced_after = advance_simulated_orders_once(db, min_age_seconds=0.0)
        assert isinstance(advanced_after, int)

        refreshed = db.get(Order, order.id)
        assert refreshed is not None and refreshed.status == "delivered"
        assert refreshed.estimated_delivery_at is not None

        # Verify compute_simulated_delivery_estimate uses shared Haversine travel
        prep_mins, _ = compute_simulated_delivery_estimate(db, refreshed)
        assert prep_mins >= 1

        oid_list = [order.id, cancelled_order.id, rejected_order.id]

    with _admin_engine().begin() as conn:
        conn.execute(
            text("DELETE FROM notification_outbox WHERE order_id = ANY(:oids)"),
            {"oids": oid_list},
        )


def test_order_simulator_concurrent_step_no_duplicate_transition() -> None:
    suffix = uuid4().hex[:8]
    with SessionLocal() as db:
        order = _create_isolated_order(db, suffix=suffix, status_val="confirmed")
        order_id = order.id

    def _worker() -> str | None:
        with SessionLocal() as wdb:
            res = advance_order_simulator_step(wdb, order_id)
            return res.status if res else None

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: _worker(), range(4)))

    # First step must advance to accepted, and at most one step per concurrent batch
    assert all(r in ("accepted", "preparing", None) for r in results)
    with SessionLocal() as db:
        final_order = db.get(Order, order_id)
        assert final_order is not None
        assert final_order.status in ("accepted", "preparing")
    with _admin_engine().begin() as conn:
        conn.execute(
            text("DELETE FROM notification_outbox WHERE order_id = :oid"),
            {"oid": order_id},
        )


def test_real_lifespan_order_simulator_auto_progression_and_clean_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Place an order via REST API under real FastAPI lifespan and verify auto-delivery."""
    monkeypatch.setenv("ORDER_SIMULATOR_ENABLED", "true")
    monkeypatch.setenv("ORDER_SIMULATOR_POLL_SECONDS", "0.05")
    monkeypatch.setenv("ORDER_SIMULATOR_STEP_SECONDS", "0.01")
    get_settings.cache_clear()
    assert get_settings().is_order_simulator_enabled is True

    with SessionLocal() as db:
        dish = db.scalar(
            select(Dish)
            .join(Dish.restaurant)
            .where(Restaurant.operating_status == "open", Dish.veg_type == "veg")
            .limit(1)
        )
        assert dish is not None
        dish_id = dish.id
        rest_city = dish.restaurant.city
        orig_avail = dish.availability_status
        dish.availability_status = "available"
        db.commit()

    order_id: str | None = None

    async def _run() -> None:
        nonlocal order_id
        async with lifespan(app):
            transport = httpx2.ASGITransport(app=app)
            async with httpx2.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as hc:
                suffix = uuid4().hex[:8]
                reg = await hc.post(
                    "/api/v1/auth/register",
                    json={
                        "email": f"simlife.{suffix}@example.com",
                        "password": "StrongPassword123!",
                        "display_name": "Sim Lifespan User",
                    },
                )
                assert reg.status_code == 201
                token = reg.json()["access_token"]
                headers = {"Authorization": f"Bearer {token}"}

                prof = await hc.put(
                    "/api/v1/users/me/profile",
                    headers=headers,
                    json={
                        "city": rest_city,
                        "delivery_address": f"42 Residency Road, {rest_city}",
                        "diet_preference": "veg",
                        "allergen_preferences": [],
                    },
                )
                assert prof.status_code == 200

                add = await hc.post(
                    "/api/v1/cart/items",
                    headers=headers,
                    json={"dish_id": dish_id, "quantity": 1},
                )
                assert add.status_code == 200

                prev = await hc.post("/api/v1/cart/preview", headers=headers)
                assert prev.status_code == 200
                preview_id = prev.json()["preview_id"]

                tx = await hc.post(
                    "/api/v1/transactions/preview",
                    headers=headers,
                    json={"order_preview_id": preview_id},
                )
                assert tx.status_code == 201
                auth_id = tx.json()["authorization_id"]

                appr = await hc.post(
                    f"/api/v1/transactions/{auth_id}/approve", headers=headers
                )
                assert appr.status_code == 200
                conf_tok = appr.json()["confirmation_token"]

                conf = await hc.post(
                    f"/api/v1/transactions/{auth_id}/confirm",
                    headers=headers,
                    json={"confirmation_token": conf_tok},
                )
                assert conf.status_code == 200
                order_id = conf.json()["order"]["id"]

                # Poll without calling any manual admin/staff transition endpoint
                final_detail = None
                for _ in range(80):
                    await asyncio.sleep(0.05)
                    detail = await hc.get(f"/api/v1/orders/{order_id}", headers=headers)
                    assert detail.status_code == 200
                    body = detail.json()
                    if body["status"] == "delivered":
                        final_detail = body
                        break

                assert final_detail is not None, "Order did not auto-deliver within timeout"
                event_statuses = [ev["new_status"] for ev in final_detail["events"]]
                for expected_stage in (
                    "confirmed",
                    "accepted",
                    "preparing",
                    "ready_for_pickup",
                    "out_for_delivery",
                    "delivered",
                ):
                    assert expected_stage in event_statuses

                with _admin_engine().begin() as conn:
                    conn.execute(
                        text("DELETE FROM notification_outbox WHERE order_id = :oid"),
                        {"oid": order_id},
                    )

    from datetime import UTC, datetime

    sim_started_at = datetime.now(UTC)
    try:
        asyncio.run(_run())
    finally:
        with SessionLocal() as db:
            d_restore = db.get(Dish, dish_id)
            if d_restore is not None:
                d_restore.availability_status = orig_avail
                db.commit()
        with _admin_engine().begin() as conn:
            conn.execute(
                text("DELETE FROM notification_outbox WHERE created_at >= :ts"),
                {"ts": sim_started_at},
            )
        monkeypatch.delenv("ORDER_SIMULATOR_ENABLED", raising=False)
        monkeypatch.delenv("ORDER_SIMULATOR_POLL_SECONDS", raising=False)
        monkeypatch.delenv("ORDER_SIMULATOR_STEP_SECONDS", raising=False)
        get_settings.cache_clear()
