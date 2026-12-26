from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import DBAPIError

from app.core.rate_limit import rate_limiter
from app.database.session import SessionLocal
from app.main import app
from app.models.catalog import Allergen, Cuisine, Dish, DishAllergen, Restaurant
from app.models.order_lifecycle import (
    DeliveryAssignment,
    NotificationOutbox,
    OrderLifecycleEvent,
    RestaurantStaffAssignment,
)
from app.services.notification_outbox_service import process_pending_notifications
from app.workers.notification_worker import run_worker_loop


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    rate_limiter.reset()


def _admin_engine():
    mig_env = Path(__file__).resolve().parents[2] / ".env.migrations"
    admin_url = os.getenv("MIGRATION_DATABASE_URL") or (
        dotenv_values(mig_env).get("MIGRATION_DATABASE_URL") if mig_env.exists() else None
    )
    assert admin_url, "MIGRATION_DATABASE_URL required for test setup/cleanup"
    return create_engine(str(admin_url))


@pytest.fixture()
def p7_fixtures():
    suffix = uuid4().hex[:8]
    r1_id = f"P7R1_{suffix}"
    r2_id = f"P7R2_{suffix}"
    d1_id = f"P7D1_{suffix}"
    cust_a = f"p7ca.{suffix}@example.com"
    cust_b = f"p7cb.{suffix}@example.com"
    staff_r1 = f"p7s1.{suffix}@example.com"
    staff_r2 = f"p7s2.{suffix}@example.com"
    driver = f"p7dr.{suffix}@example.com"
    driver_b = f"p7drb.{suffix}@example.com"
    admin_email = f"p7adm.{suffix}@example.com"

    with SessionLocal() as db:
        cuisine = db.scalar(select(Cuisine).limit(1))
        peanut = db.scalar(select(Allergen).where(Allergen.code == "peanut"))
        assert cuisine is not None and peanut is not None
        now = datetime.now(UTC)

        db.add_all(
            [
                Restaurant(
                    id=r1_id,
                    name="Lifecycle Kitchen 1",
                    city="Bengaluru",
                    cuisine_id=cuisine.id,
                    description="Primary test restaurant",
                    lat=Decimal("12.971600"),
                    lng=Decimal("77.594600"),
                    rating=Decimal("4.8"),
                    open_hours="10:00-23:00",
                    is_open=True,
                    operating_status="open",
                    price_band=2,
                ),
                Restaurant(
                    id=r2_id,
                    name="Lifecycle Kitchen 2",
                    city="Bengaluru",
                    cuisine_id=cuisine.id,
                    description="Other restaurant",
                    lat=Decimal("12.971600"),
                    lng=Decimal("77.594600"),
                    rating=Decimal("4.5"),
                    open_hours="10:00-23:00",
                    is_open=True,
                    operating_status="open",
                    price_band=2,
                ),
            ]
        )
        db.flush()
        db.add(
            Dish(
                id=d1_id,
                restaurant_id=r1_id,
                name="Original Snapshot Dosa",
                veg_type="veg",
                jain_friendly=True,
                spice_level=2,
                price_paise=30_000,
                prep_minutes=12,
                rating=Decimal("4.7"),
                is_available=True,
                availability_status="available",
                allergen_metadata_status="verified_complete",
                allergen_verification_source="p7_audit",
                allergen_verified_at=now,
            )
        )
        db.flush()
        db.add(DishAllergen(dish_id=d1_id, allergen_id=peanut.id, status="absent_verified"))
        db.commit()

    try:
        yield {
            "r1": r1_id,
            "r2": r2_id,
            "d1": d1_id,
            "cust_a": cust_a,
            "cust_b": cust_b,
            "staff_r1": staff_r1,
            "staff_r2": staff_r2,
            "driver": driver,
            "driver_b": driver_b,
            "admin": admin_email,
        }
    finally:
        eng = _admin_engine()
        with eng.begin() as conn:
            conn.execute(
                text(
                    "ALTER TABLE trustledger_audit_events "
                    "DISABLE TRIGGER trg_trustledger_audit_immutable"
                )
            )
            conn.execute(
                text(
                    "ALTER TABLE order_lifecycle_events DISABLE TRIGGER trg_order_events_immutable"
                )
            )
            try:
                uids = [
                    r[0]
                    for r in conn.execute(
                        text("SELECT id FROM users WHERE email = ANY(:emails)"),
                        {
                            "emails": [
                                cust_a,
                                cust_b,
                                staff_r1,
                                staff_r2,
                                driver,
                                driver_b,
                                admin_email,
                            ]
                        },
                    ).fetchall()
                ]
                if uids:
                    conn.execute(
                        text("DELETE FROM notification_outbox WHERE user_id = ANY(:u)"),
                        {"u": uids},
                    )
                    conn.execute(
                        text(
                            "DELETE FROM delivery_assignments WHERE order_id IN "
                            "(SELECT id FROM orders WHERE user_id = ANY(:u))"
                        ),
                        {"u": uids},
                    )
                    conn.execute(
                        text(
                            "DELETE FROM order_lifecycle_events WHERE order_id IN "
                            "(SELECT id FROM orders WHERE user_id = ANY(:u))"
                        ),
                        {"u": uids},
                    )
                    conn.execute(
                        text("DELETE FROM restaurant_staff_assignments WHERE user_id = ANY(:u)"),
                        {"u": uids},
                    )
                    conn.execute(
                        text("DELETE FROM trustledger_audit_events WHERE user_id = ANY(:u)"),
                        {"u": uids},
                    )
                    conn.execute(text("DELETE FROM orders WHERE user_id = ANY(:u)"), {"u": uids})
                    conn.execute(
                        text("DELETE FROM transaction_authorizations WHERE user_id = ANY(:u)"),
                        {"u": uids},
                    )
                    conn.execute(text("DELETE FROM carts WHERE user_id = ANY(:u)"), {"u": uids})
                    conn.execute(
                        text("DELETE FROM security_audit_events WHERE user_id = ANY(:u)"),
                        {"u": uids},
                    )
                    conn.execute(text("DELETE FROM users WHERE id = ANY(:u)"), {"u": uids})
                conn.execute(text("DELETE FROM dishes WHERE id = :d"), {"d": d1_id})
                conn.execute(
                    text("DELETE FROM restaurants WHERE id = ANY(:r)"), {"r": [r1_id, r2_id]}
                )
            finally:
                conn.execute(
                    text(
                        "ALTER TABLE order_lifecycle_events "
                        "ENABLE TRIGGER trg_order_events_immutable"
                    )
                )
                conn.execute(
                    text(
                        "ALTER TABLE trustledger_audit_events "
                        "ENABLE TRIGGER trg_trustledger_audit_immutable"
                    )
                )
        eng.dispose()


def _register_with_id(
    client: TestClient,
    email: str,
    role: str = "customer",
    rest_id: str | None = None,
) -> tuple[str, str]:
    reg = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword1", "display_name": email.split("@")[0]},
    )
    assert reg.status_code == 201
    token = reg.json()["access_token"]
    uid = reg.json()["user"]["id"]

    client.put(
        "/api/v1/users/me/profile",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "city": "Bengaluru",
            "delivery_address": "Indiranagar 100ft Rd, Bengaluru",
            "diet_preference": "veg",
            "jain_friendly": True,
            "allergen_preferences": ["peanut"],
        },
    )

    if role != "customer" or rest_id is not None:
        eng = _admin_engine()
        with eng.begin() as conn:
            conn.execute(
                text("UPDATE users SET role = :r WHERE id = :u"),
                {"r": role, "u": UUID(uid)},
            )
            if rest_id is not None:
                conn.execute(
                    text(
                        "INSERT INTO restaurant_staff_assignments (user_id, restaurant_id) "
                        "VALUES (:u, :rid)"
                    ),
                    {"u": UUID(uid), "rid": rest_id},
                )
        eng.dispose()

    return token, uid


def _register(
    client: TestClient,
    email: str,
    role: str = "customer",
    rest_id: str | None = None,
) -> str:
    tok, _ = _register_with_id(client, email, role=role, rest_id=rest_id)
    return tok


def _place_order_via_trustledger(client: TestClient, token: str, dish_id: str) -> str:
    h = {"Authorization": f"Bearer {token}"}
    assert (
        client.post(
            "/api/v1/cart/items", headers=h, json={"dish_id": dish_id, "quantity": 1}
        ).status_code
        == 200
    )
    preview_id = client.post("/api/v1/cart/preview", headers=h).json()["preview_id"]
    tx = client.post(
        "/api/v1/transactions/preview",
        headers=h,
        json={"order_preview_id": preview_id},
    ).json()
    conf = client.post(
        f"/api/v1/transactions/{tx['authorization_id']}/confirm",
        headers=h,
        json={"confirmation_token": tx["confirmation_token"]},
    )
    assert conf.status_code == 200
    return conf.json()["order"]["id"]


def test_full_order_lifecycle_role_auth_snapshots_sse_and_outbox(
    p7_fixtures: dict[str, str],
) -> None:
    with TestClient(app) as client:
        tok_a = _register(client, p7_fixtures["cust_a"])
        tok_b = _register(client, p7_fixtures["cust_b"])
        tok_s1 = _register(client, p7_fixtures["staff_r1"], "restaurant_staff", p7_fixtures["r1"])
        tok_s2 = _register(client, p7_fixtures["staff_r2"], "restaurant_staff", p7_fixtures["r2"])
        tok_drv, drv_id = _register_with_id(client, p7_fixtures["driver"], "delivery_partner")
        tok_adm = _register(client, p7_fixtures["admin"], "admin")

        h_a = {"Authorization": f"Bearer {tok_a}"}
        h_b = {"Authorization": f"Bearer {tok_b}"}
        h_s1 = {"Authorization": f"Bearer {tok_s1}"}
        h_s2 = {"Authorization": f"Bearer {tok_s2}"}
        h_drv = {"Authorization": f"Bearer {tok_drv}"}
        h_adm = {"Authorization": f"Bearer {tok_adm}"}

        # Order created exclusively via TrustLedger (explicit flush regression: ETA populated)
        order_id = _place_order_via_trustledger(client, tok_a, p7_fixtures["d1"])
        initial = client.get(f"/api/v1/orders/{order_id}", headers=h_a).json()
        assert initial["estimated_prep_minutes"] == 12
        assert initial["estimated_delivery_at"] is not None
        assert initial["is_delivery_simulated"] is True

        # Cross-user isolation -> 404 (no ownership leak)
        assert client.get(f"/api/v1/orders/{order_id}", headers=h_b).status_code == 404
        assert (
            client.get(f"/api/v1/orders/{order_id}/stream?once=true", headers=h_b).status_code
            == 404
        )
        assert client.get("/api/v1/orders", headers=h_b).json()["items"] == []

        # Customer & wrong-restaurant staff cannot accept/dispatch -> 403
        assert client.post(f"/api/v1/orders/{order_id}/accept", headers=h_a).status_code == 403
        assert client.post(f"/api/v1/orders/{order_id}/accept", headers=h_s2).status_code == 403
        assert client.post(f"/api/v1/orders/{order_id}/dispatch", headers=h_s1).status_code == 403

        # Invalid transition: confirmed -> preparing -> 409
        assert client.post(f"/api/v1/orders/{order_id}/preparing", headers=h_s1).status_code == 409

        # Accept order -> idempotent duplicate accept creates 0 extra events
        acc1 = client.post(f"/api/v1/orders/{order_id}/accept", headers=h_s1)
        assert acc1.status_code == 200
        assert acc1.json()["status"] == "accepted"
        assert acc1.json()["is_delivery_simulated"] is True
        assert acc1.json()["estimated_prep_minutes"] == 12
        event_count_after_accept = len(acc1.json()["events"])

        acc2 = client.post(f"/api/v1/orders/{order_id}/accept", headers=h_s1)
        assert acc2.status_code == 200
        assert len(acc2.json()["events"]) == event_count_after_accept

        # Progress through preparing -> ready -> dispatch -> deliver
        assert (
            client.post(f"/api/v1/orders/{order_id}/preparing", headers=h_s1).json()["status"]
            == "preparing"
        )
        # Cancellation in preparing is rejected -> 409
        assert (
            client.post(
                f"/api/v1/orders/{order_id}/cancel",
                headers=h_a,
                json={"reason": "Changed my mind"},
            ).status_code
            == 409
        )
        assert (
            client.post(f"/api/v1/orders/{order_id}/ready", headers=h_s1).json()["status"]
            == "ready_for_pickup"
        )
        # Unassigned delivery partner cannot dispatch -> 403
        assert client.post(f"/api/v1/orders/{order_id}/dispatch", headers=h_drv).status_code == 403

        # Admin assigns delivery partner -> partner accepts -> dispatches -> delivers
        assign_res = client.post(
            f"/api/v1/orders/{order_id}/delivery-assignment",
            headers=h_adm,
            json={"delivery_partner_id": drv_id},
        )
        assert assign_res.status_code == 200
        assert assign_res.json()["status"] == "assigned"
        assert (
            client.post(
                f"/api/v1/orders/{order_id}/delivery-assignment/accept", headers=h_drv
            ).json()["status"]
            == "accepted"
        )
        assert (
            client.post(f"/api/v1/orders/{order_id}/dispatch", headers=h_drv).json()["status"]
            == "out_for_delivery"
        )
        deliv = client.post(f"/api/v1/orders/{order_id}/deliver", headers=h_drv)
        assert deliv.status_code == 200
        assert deliv.json()["status"] == "delivered"
        assert deliv.json()["delivery_assignment"]["status"] == "completed"
        assert len(deliv.json()["events"]) == 8

        # Idempotent retry of deliver by completing partner succeeds with 0 extra events
        deliv_retry = client.post(f"/api/v1/orders/{order_id}/deliver", headers=h_drv)
        assert deliv_retry.status_code == 200
        assert len(deliv_retry.json()["events"]) == 8

        # Mutating Dish price/name in DB must NOT alter historical Order snapshot
        eng = _admin_engine()
        with eng.begin() as conn:
            conn.execute(
                text("UPDATE dishes SET name = 'Mutated Dish', price_paise = 99900 WHERE id = :d"),
                {"d": p7_fixtures["d1"]},
            )
        eng.dispose()

        hist = client.get(f"/api/v1/orders/{order_id}", headers=h_a).json()
        assert hist["total_paise"] == 30_000
        assert hist["items"][0]["dish_name_snapshot"] == "Original Snapshot Dosa"
        assert hist["items"][0]["unit_price_paise"] == 30_000

        # SSE stream + Last-Event-ID reconnect
        sse_all = client.get(f"/api/v1/orders/{order_id}/stream?once=true", headers=h_a)
        assert sse_all.status_code == 200
        assert "event: ORDER_CONFIRMED" in sse_all.text
        assert "event: ORDER_DELIVERED" in sse_all.text

        first_ev_id = hist["events"][0]["id"]
        sse_resume = client.get(
            f"/api/v1/orders/{order_id}/stream?once=true",
            headers={**h_a, "Last-Event-ID": str(first_ev_id)},
        )
        assert sse_resume.status_code == 200
        assert "event: ORDER_CONFIRMED" not in sse_resume.text
        assert "event: ORDER_ACCEPTED" in sse_resume.text

        # Notification outbox processing, retry, and failure
        with SessionLocal() as db:
            outbox_rows = db.scalars(
                select(NotificationOutbox).where(NotificationOutbox.order_id == UUID(order_id))
            ).all()
            assert len(outbox_rows) == 6
            pre_pending = db.scalar(
                select(func.count(NotificationOutbox.id)).where(
                    NotificationOutbox.order_id != UUID(order_id),
                    NotificationOutbox.status == "pending",
                    NotificationOutbox.next_attempt_at <= datetime.now(UTC),
                )
            ) or 0
            for r in outbox_rows:
                r.status = "pending"
                r.attempts = 0
                r.next_attempt_at = datetime.now(UTC)
            db.commit()
            fail_id = outbox_rows[0].id
            res1 = process_pending_notifications(
                db, batch_size=max(20, pre_pending + 10), fail_ids={fail_id}
            )
            assert res1["retried"] == 1
            assert res1["delivered"] == 5 + pre_pending
            db.expire_all()
            assert db.get(NotificationOutbox, fail_id).status == "pending"
            for r in outbox_rows[1:]:
                assert db.get(NotificationOutbox, r.id).status == "delivered"

            # OrderLifecycleEvent append-only trigger check (UPDATE, DELETE, TRUNCATE)
            ev_row = db.scalar(
                select(OrderLifecycleEvent)
                .where(OrderLifecycleEvent.order_id == UUID(order_id))
                .limit(1)
            )
            assert ev_row is not None
            with pytest.raises(DBAPIError):
                db.execute(
                    text(
                        "UPDATE order_lifecycle_events SET new_status = 'cancelled' WHERE id = :i"
                    ),
                    {"i": ev_row.id},
                )
            db.rollback()
            with pytest.raises(DBAPIError):
                db.execute(
                    text("DELETE FROM order_lifecycle_events WHERE id = :i"),
                    {"i": ev_row.id},
                )
            db.rollback()
            with pytest.raises(DBAPIError):
                db.execute(text("TRUNCATE TABLE order_lifecycle_events"))
            db.rollback()


def test_cancellation_rejection_and_concurrent_accept_cancel(
    p7_fixtures: dict[str, str],
) -> None:
    with TestClient(app) as client:
        tok_a = _register(client, p7_fixtures["cust_a"])
        tok_s1 = _register(client, p7_fixtures["staff_r1"], "restaurant_staff", p7_fixtures["r1"])
        h_a = {"Authorization": f"Bearer {tok_a}"}
        h_s1 = {"Authorization": f"Bearer {tok_s1}"}

        # 1. Restaurant rejection sets refund_status='pending' and blocks further transitions
        oid_rej = _place_order_via_trustledger(client, tok_a, p7_fixtures["d1"])
        rej = client.post(
            f"/api/v1/orders/{oid_rej}/reject",
            headers=h_s1,
            json={"reason": "Kitchen closing early"},
        )
        assert rej.status_code == 200
        assert rej.json()["status"] == "rejected"
        assert rej.json()["refund_status"] == "pending"
        assert client.post(f"/api/v1/orders/{oid_rej}/accept", headers=h_s1).status_code == 409

        # 2. Concurrent accept vs cancel -> row lock serializes cleanly
        oid_conc = _place_order_via_trustledger(client, tok_a, p7_fixtures["d1"])

        def _accept() -> int:
            with TestClient(app) as lc:
                return lc.post(f"/api/v1/orders/{oid_conc}/accept", headers=h_s1).status_code

        def _cancel() -> int:
            with TestClient(app) as lc:
                return lc.post(
                    f"/api/v1/orders/{oid_conc}/cancel",
                    headers=h_a,
                    json={"reason": "Ordered by mistake"},
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_accept)
            f2 = pool.submit(_cancel)
            s_acc, s_can = f1.result(), f2.result()

        # Either cancel won first (cancel=200, accept=409)
        # or accept won first (both=200 -> final cancelled)
        assert s_can == 200
        assert s_acc in (200, 409)
        final = client.get(f"/api/v1/orders/{oid_conc}", headers=h_a).json()
        assert final["status"] == "cancelled"
        assert final["refund_status"] == "pending"


def test_delivery_assignment_ownership_revocation_reassignment_and_concurrency(
    p7_fixtures: dict[str, str],
) -> None:
    with TestClient(app) as client:
        tok_a = _register(client, p7_fixtures["cust_a"])
        tok_s1 = _register(client, p7_fixtures["staff_r1"], "restaurant_staff", p7_fixtures["r1"])
        tok_d1, d1_uid = _register_with_id(client, p7_fixtures["driver"], "delivery_partner")
        tok_d2, d2_uid = _register_with_id(client, p7_fixtures["driver_b"], "delivery_partner")
        tok_adm = _register(client, p7_fixtures["admin"], "admin")

        h_a = {"Authorization": f"Bearer {tok_a}"}
        h_s1 = {"Authorization": f"Bearer {tok_s1}"}
        h_d1 = {"Authorization": f"Bearer {tok_d1}"}
        h_d2 = {"Authorization": f"Bearer {tok_d2}"}
        h_adm = {"Authorization": f"Bearer {tok_adm}"}

        oid = _place_order_via_trustledger(client, tok_a, p7_fixtures["d1"])

        # Cannot assign before ready_for_pickup -> 409
        assert (
            client.post(
                f"/api/v1/orders/{oid}/delivery-assignment",
                headers=h_adm,
                json={"delivery_partner_id": d1_uid},
            ).status_code
            == 409
        )

        client.post(f"/api/v1/orders/{oid}/accept", headers=h_s1)
        client.post(f"/api/v1/orders/{oid}/preparing", headers=h_s1)
        client.post(f"/api/v1/orders/{oid}/ready", headers=h_s1)

        # Customer and delivery partner cannot self-assign -> 403
        assert (
            client.post(
                f"/api/v1/orders/{oid}/delivery-assignment",
                headers=h_a,
                json={"delivery_partner_id": d1_uid},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/orders/{oid}/delivery-assignment",
                headers=h_d1,
                json={"delivery_partner_id": d1_uid},
            ).status_code
            == 403
        )

        # Concurrent assignment attempts -> only 1 active assignment exists
        def _assign(pid: str) -> int:
            with TestClient(app) as lc:
                return lc.post(
                    f"/api/v1/orders/{oid}/delivery-assignment",
                    headers=h_adm,
                    json={"delivery_partner_id": pid},
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_assign, d1_uid)
            f2 = pool.submit(_assign, d2_uid)
            assert f1.result() == 200
            assert f2.result() == 200

        with SessionLocal() as db:
            active_rows = db.scalars(
                select(DeliveryAssignment).where(
                    DeliveryAssignment.order_id == UUID(oid),
                    DeliveryAssignment.status.in_(("assigned", "accepted")),
                )
            ).all()
            assert len(active_rows) == 1

        # Explicitly assign d1, then verify d2 cannot dispatch -> 403
        assert (
            client.post(
                f"/api/v1/orders/{oid}/delivery-assignment",
                headers=h_adm,
                json={"delivery_partner_id": d1_uid},
            ).status_code
            == 200
        )
        assert client.post(f"/api/v1/orders/{oid}/dispatch", headers=h_d2).status_code == 403

        # Revoke d1 -> d1 cannot dispatch -> 403
        rev = client.post(
            f"/api/v1/orders/{oid}/delivery-assignment/revoke",
            headers=h_adm,
            json={"reason": "Partner unavailable"},
        )
        assert rev.status_code == 200
        assert rev.json()["status"] == "revoked"
        assert client.post(f"/api/v1/orders/{oid}/dispatch", headers=h_d1).status_code == 403

        # Reassign to d2 -> d2 dispatches -> d1 cannot deliver -> 403
        assert (
            client.post(
                f"/api/v1/orders/{oid}/delivery-assignment",
                headers=h_adm,
                json={"delivery_partner_id": d2_uid},
            ).status_code
            == 200
        )
        assert client.post(f"/api/v1/orders/{oid}/dispatch", headers=h_d2).status_code == 200
        assert client.post(f"/api/v1/orders/{oid}/deliver", headers=h_d1).status_code == 403

        # True concurrent dispatch vs revoke race -> row lock serializes cleanly
        def _dispatch_d2() -> int:
            with TestClient(app) as lc:
                return lc.post(f"/api/v1/orders/{oid}/dispatch", headers=h_d2).status_code

        def _revoke() -> int:
            with TestClient(app) as lc:
                return lc.post(
                    f"/api/v1/orders/{oid}/delivery-assignment/revoke",
                    headers=h_adm,
                    json={"reason": "Mid-route reassignment"},
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_disp = pool.submit(_dispatch_d2)
            f_rev = pool.submit(_revoke)
            assert f_disp.result() in (200, 403)
            assert f_rev.result() == 200
        assert client.post(f"/api/v1/orders/{oid}/deliver", headers=h_d2).status_code == 403


def test_refund_lifecycle_staff_revocation_sse_cursor_admin_history_and_rollback(
    p7_fixtures: dict[str, str],
) -> None:
    with TestClient(app) as client:
        tok_a = _register(client, p7_fixtures["cust_a"])
        tok_b = _register(client, p7_fixtures["cust_b"])
        tok_s1, s1_uid = _register_with_id(
            client, p7_fixtures["staff_r1"], "restaurant_staff", p7_fixtures["r1"]
        )
        tok_adm = _register(client, p7_fixtures["admin"], "admin")

        h_a = {"Authorization": f"Bearer {tok_a}"}
        h_b = {"Authorization": f"Bearer {tok_b}"}
        h_s1 = {"Authorization": f"Bearer {tok_s1}"}
        h_adm = {"Authorization": f"Bearer {tok_adm}"}

        oid = _place_order_via_trustledger(client, tok_a, p7_fixtures["d1"])

        # Negative / zero SSE cursor rejected with 422
        assert (
            client.get(
                f"/api/v1/orders/{oid}/stream?once=true",
                headers={**h_a, "Last-Event-ID": "0"},
            ).status_code
            == 422
        )
        assert (
            client.get(
                f"/api/v1/orders/{oid}/stream?once=true",
                headers={**h_a, "Last-Event-ID": "-5"},
            ).status_code
            == 422
        )

        # Admin order history sees all orders; customer B sees none
        assert any(
            o["id"] == oid for o in client.get("/api/v1/orders", headers=h_adm).json()["items"]
        )
        assert client.get("/api/v1/orders", headers=h_b).json()["items"] == []

        # Staff revocation workflow (soft-revoke preserves row and blocks access)
        rev_staff = client.post(
            f"/api/v1/orders/admin/restaurants/{p7_fixtures['r1']}/staff/{s1_uid}/revoke",
            headers=h_adm,
            json={"reason": "Shift ended"},
        )
        assert rev_staff.status_code == 200
        assert rev_staff.json()["is_active"] is False
        assert client.post(f"/api/v1/orders/{oid}/accept", headers=h_s1).status_code == 403

        with SessionLocal() as db:
            staff_row = db.scalar(
                select(RestaurantStaffAssignment).where(
                    RestaurantStaffAssignment.user_id == UUID(s1_uid),
                    RestaurantStaffAssignment.restaurant_id == p7_fixtures["r1"],
                )
            )
            assert staff_row is not None and staff_row.is_active is False

        # Rollback on event/outbox failure leaves order status unchanged
        with patch(
            "app.services.order_lifecycle_service.enqueue_order_notification",
            side_effect=RuntimeError("Simulated outbox failure"),
        ):
            with pytest.raises(RuntimeError):
                client.post(
                    f"/api/v1/orders/{oid}/cancel",
                    headers=h_a,
                    json={"reason": "Rollback test"},
                )
        assert client.get(f"/api/v1/orders/{oid}", headers=h_a).json()["status"] == "confirmed"

        # Cancel order -> refund workflow:
        # pending -> processing -> failed -> processing -> completed
        assert (
            client.post(
                f"/api/v1/orders/{oid}/cancel",
                headers=h_a,
                json={"reason": "Customer cancelled"},
            ).status_code
            == 200
        )

        # Non-admin cannot transition refund -> 403
        assert (
            client.post(f"/api/v1/orders/{oid}/refund/processing", headers=h_a).status_code == 403
        )
        assert (
            client.post(f"/api/v1/orders/{oid}/refund/processing", headers=h_s1).status_code == 403
        )
        # Invalid direct jump pending -> completed -> 409
        assert (
            client.post(f"/api/v1/orders/{oid}/refund/complete", headers=h_adm).status_code == 409
        )

        assert (
            client.post(f"/api/v1/orders/{oid}/refund/processing", headers=h_adm).json()[
                "refund_status"
            ]
            == "processing"
        )
        assert (
            client.post(
                f"/api/v1/orders/{oid}/refund/fail",
                headers=h_adm,
                json={"reason": "Bank timeout"},
            ).json()["refund_status"]
            == "failed"
        )
        assert (
            client.post(f"/api/v1/orders/{oid}/refund/processing", headers=h_adm).json()[
                "refund_status"
            ]
            == "processing"
        )

        # Concurrent refund completion -> both succeed idempotently, only 1 REFUND_COMPLETED event
        def _complete_refund() -> int:
            with TestClient(app) as lc:
                return lc.post(f"/api/v1/orders/{oid}/refund/complete", headers=h_adm).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            r1, r2 = pool.submit(_complete_refund), pool.submit(_complete_refund)
            assert r1.result() == 200
            assert r2.result() == 200

        final_order = client.get(f"/api/v1/orders/{oid}", headers=h_a).json()
        assert final_order["refund_status"] == "completed"
        completed_events = [
            e for e in final_order["events"] if e["event_type"] == "REFUND_COMPLETED"
        ]
        assert len(completed_events) == 1


def test_outbox_worker_retries_three_attempts_crash_recovery_and_concurrency(
    p7_fixtures: dict[str, str],
) -> None:
    with TestClient(app) as client:
        tok_a = _register(client, p7_fixtures["cust_a"])
        oid = _place_order_via_trustledger(client, tok_a, p7_fixtures["d1"])

    with SessionLocal() as db:
        row = db.scalar(select(NotificationOutbox).where(NotificationOutbox.order_id == UUID(oid)))
        assert row is not None
        outbox_id = row.id

        # 3-attempt failure -> terminal failed
        for attempt in (1, 2):
            res = process_pending_notifications(db, fail_ids={outbox_id})
            assert res["retried"] == 1
            db.expire_all()
            row = db.get(NotificationOutbox, outbox_id)
            assert row is not None and row.attempts == attempt and row.status == "pending"
            row.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
            db.commit()

        res3 = process_pending_notifications(db, fail_ids={outbox_id})
        assert res3["failed"] == 1
        db.expire_all()
        row = db.get(NotificationOutbox, outbox_id)
        assert row is not None and row.status == "failed" and row.attempts == 3

        # Crash recovery: simulate stale 'processing' row locked > 60s ago
        row.status = "processing"
        row.attempts = 1
        row.locked_at = datetime.now(UTC) - timedelta(seconds=120)
        db.commit()

    # Worker loop recovers stale processing row and marks delivered
    assert run_worker_loop(max_iterations=1, poll_interval_seconds=0.01) == 1
    with SessionLocal() as db:
        recovered = db.get(NotificationOutbox, outbox_id)
        assert recovered is not None and recovered.status == "delivered"

        # Concurrent outbox workers on fresh pending row -> claimed exactly once
        recovered.status = "pending"
        recovered.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()

    def _run_batch() -> int:
        with SessionLocal() as ldb:
            return process_pending_notifications(ldb)["claimed"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        c1, c2 = pool.submit(_run_batch), pool.submit(_run_batch)
        assert c1.result() + c2.result() == 1
