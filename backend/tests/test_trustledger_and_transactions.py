from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core.rate_limit import rate_limiter
from app.database.session import SessionLocal
from app.main import app
from app.models.catalog import Allergen, Cuisine, Dish, DishAllergen, Restaurant
from app.models.transaction import (
    Order,
    TransactionAuthorization,
    TrustLedgerAuditEvent,
)


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    rate_limiter.reset()


@pytest.fixture()
def tl_fixtures():
    suffix = uuid4().hex[:8]
    r_id = f"TLR_{suffix}"
    d_500_id = f"TLD1_{suffix}"
    d_2000_id = f"TLD2_{suffix}"
    d_2001_id = f"TLD3_{suffix}"
    email_a = f"tla.{suffix}@example.com"
    email_b = f"tlb.{suffix}@example.com"

    with SessionLocal() as db:
        cuisine = db.scalar(select(Cuisine).limit(1))
        peanut = db.scalar(select(Allergen).where(Allergen.code == "peanut"))
        assert cuisine is not None and peanut is not None
        now = datetime.now(UTC)

        db.add(
            Restaurant(
                id=r_id,
                name="TrustLedger Kitchen",
                city="Bengaluru",
                cuisine_id=cuisine.id,
                description="Verified test restaurant",
                lat=Decimal("12.971600"),
                lng=Decimal("77.594600"),
                rating=Decimal("4.8"),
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
                    id=d_500_id,
                    restaurant_id=r_id,
                    name="Standard Meal",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=2,
                    price_paise=50_000,  # ₹500
                    prep_minutes=15,
                    rating=Decimal("4.7"),
                    is_available=True,
                    availability_status="available",
                    allergen_metadata_status="verified_complete",
                    allergen_verification_source="tl_audit",
                    allergen_verified_at=now,
                ),
                Dish(
                    id=d_2000_id,
                    restaurant_id=r_id,
                    name="Exact Threshold Platter",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=1,
                    price_paise=200_000,  # Exactly ₹2,000
                    prep_minutes=20,
                    rating=Decimal("4.8"),
                    is_available=True,
                    availability_status="available",
                    allergen_metadata_status="verified_complete",
                    allergen_verification_source="tl_audit",
                    allergen_verified_at=now,
                ),
                Dish(
                    id=d_2001_id,
                    restaurant_id=r_id,
                    name="High Value Feast",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=2,
                    price_paise=250_000,  # ₹2,500 (> ₹2,000)
                    prep_minutes=25,
                    rating=Decimal("4.9"),
                    is_available=True,
                    availability_status="available",
                    allergen_metadata_status="verified_complete",
                    allergen_verification_source="tl_audit",
                    allergen_verified_at=now,
                ),
            ]
        )
        db.flush()
        db.add_all(
            [
                DishAllergen(dish_id=d_500_id, allergen_id=peanut.id, status="absent_verified"),
                DishAllergen(dish_id=d_2000_id, allergen_id=peanut.id, status="absent_verified"),
                DishAllergen(dish_id=d_2001_id, allergen_id=peanut.id, status="absent_verified"),
            ]
        )
        db.commit()

    try:
        yield {
            "r_id": r_id,
            "d_500": d_500_id,
            "d_2000": d_2000_id,
            "d_2001": d_2001_id,
            "email_a": email_a,
            "email_b": email_b,
        }
    finally:
        mig_env = Path(__file__).resolve().parents[2] / ".env.migrations"
        admin_url = os.getenv("MIGRATION_DATABASE_URL") or (
            dotenv_values(mig_env).get("MIGRATION_DATABASE_URL") if mig_env.exists() else None
        )
        assert admin_url, "MIGRATION_DATABASE_URL must be available for test fixture teardown"
        admin_engine = create_engine(str(admin_url))
        with admin_engine.begin() as conn:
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
                user_ids = [
                    row[0]
                    for row in conn.execute(
                        text("SELECT id FROM users WHERE email IN (:e1, :e2)"),
                        {"e1": email_a, "e2": email_b},
                    ).fetchall()
                ]
                if user_ids:
                    conn.execute(
                        text(
                            "DELETE FROM notification_outbox "
                            "WHERE order_id IN (SELECT id FROM orders WHERE user_id = ANY(:uids))"
                        ),
                        {"uids": user_ids},
                    )
                    conn.execute(
                        text(
                            "DELETE FROM order_lifecycle_events "
                            "WHERE order_id IN (SELECT id FROM orders WHERE user_id = ANY(:uids))"
                        ),
                        {"uids": user_ids},
                    )
                    conn.execute(
                        text("DELETE FROM trustledger_audit_events WHERE user_id = ANY(:uids)"),
                        {"uids": user_ids},
                    )
                    conn.execute(
                        text("DELETE FROM orders WHERE user_id = ANY(:uids)"),
                        {"uids": user_ids},
                    )
                    conn.execute(
                        text("DELETE FROM transaction_authorizations WHERE user_id = ANY(:uids)"),
                        {"uids": user_ids},
                    )
                    conn.execute(
                        text("DELETE FROM carts WHERE user_id = ANY(:uids)"),
                        {"uids": user_ids},
                    )
                    conn.execute(
                        text("DELETE FROM security_audit_events WHERE user_id = ANY(:uids)"),
                        {"uids": user_ids},
                    )
                    conn.execute(
                        text("DELETE FROM users WHERE id = ANY(:uids)"),
                        {"uids": user_ids},
                    )
                conn.execute(
                    text("DELETE FROM dishes WHERE id = ANY(:dids)"),
                    {"dids": [d_500_id, d_2000_id, d_2001_id]},
                )
                conn.execute(text("DELETE FROM restaurants WHERE id = :rid"), {"rid": r_id})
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
        admin_engine.dispose()


def _setup_user(
    client: TestClient,
    email: str,
    *,
    city: str = "Bengaluru",
    address: str = "Indiranagar 100ft Rd, Bengaluru",
    budget_paise: int = 500_000,
) -> str:
    reg = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword1", "display_name": "TL Tester"},
    )
    assert reg.status_code == 201
    token = reg.json()["access_token"]
    prof = client.put(
        "/api/v1/users/me/profile",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "city": city,
            "delivery_address": address,
            "diet_preference": "veg",
            "jain_friendly": True,
            "allergen_preferences": ["peanut"],
            "budget_paise": budget_paise,
        },
    )
    assert prof.status_code == 200
    return token


def test_single_confirmation_flow_at_and_below_2000_and_replay_protection(
    tl_fixtures: dict[str, str],
) -> None:
    with TestClient(app) as client:
        # Unauthenticated rejected
        assert (
            client.post(
                "/api/v1/transactions/preview",
                json={"order_preview_id": str(uuid4())},
            ).status_code
            == 401
        )

        token_a = _setup_user(client, tl_fixtures["email_a"])
        token_b = _setup_user(client, tl_fixtures["email_b"])
        h_a = {"Authorization": f"Bearer {token_a}"}
        h_b = {"Authorization": f"Bearer {token_b}"}

        # Add exactly ₹2,000 item -> requires_secondary_confirmation must be False
        assert (
            client.post(
                "/api/v1/cart/items",
                headers=h_a,
                json={"dish_id": tl_fixtures["d_2000"], "quantity": 1},
            ).status_code
            == 200
        )
        prev = client.post("/api/v1/cart/preview", headers=h_a)
        assert prev.status_code == 200
        preview_id = prev.json()["preview_id"]

        tx_prev = client.post(
            "/api/v1/transactions/preview",
            headers=h_a,
            json={"order_preview_id": preview_id},
        )
        assert tx_prev.status_code == 201
        auth_data = tx_prev.json()
        assert auth_data["amount_paise"] == 200_000
        assert auth_data["requires_secondary_confirmation"] is False
        assert auth_data["authorization_status"] == "pending_primary"
        auth_id = auth_data["authorization_id"]
        conf_token = auth_data["confirmation_token"]
        assert conf_token is not None

        # Cross-user status & confirmation rejected (403)
        assert client.get(f"/api/v1/transactions/{auth_id}", headers=h_b).status_code == 403
        assert (
            client.post(
                f"/api/v1/transactions/{auth_id}/confirm",
                headers=h_b,
                json={"confirmation_token": conf_token},
            ).status_code
            == 403
        )

        # GET never leaks raw confirmation_token
        status_res = client.get(f"/api/v1/transactions/{auth_id}", headers=h_a)
        assert status_res.status_code == 200
        assert status_res.json()["confirmation_token"] is None

        # Invalid confirmation token -> 401
        bad_conf = client.post(
            f"/api/v1/transactions/{auth_id}/confirm",
            headers=h_a,
            json={"confirmation_token": "invalid-token-value-12345"},
        )
        assert bad_conf.status_code == 401
        assert bad_conf.json()["detail"]["code"] == "CONFIRMATION_INVALID"

        # Valid primary confirmation -> consumes authorization & creates Order atomically
        conf = client.post(
            f"/api/v1/transactions/{auth_id}/confirm",
            headers=h_a,
            json={"confirmation_token": conf_token},
        )
        assert conf.status_code == 200
        conf_body = conf.json()
        assert conf_body["authorization_status"] == "consumed"
        assert conf_body["order"] is not None
        assert conf_body["order"]["total_paise"] == 200_000
        assert conf_body["order"]["status"] == "confirmed"
        assert len(conf_body["order"]["items"]) == 1

        # Replay of same confirmation token -> 409 REPLAY_DETECTED
        replay = client.post(
            f"/api/v1/transactions/{auth_id}/confirm",
            headers=h_a,
            json={"confirmation_token": conf_token},
        )
        assert replay.status_code == 409
        assert replay.json()["detail"]["code"] == "REPLAY_DETECTED"


def test_high_value_above_2000_requires_secondary_confirmation(
    tl_fixtures: dict[str, str],
) -> None:
    with TestClient(app) as client:
        token = _setup_user(client, tl_fixtures["email_a"])
        headers = {"Authorization": f"Bearer {token}"}

        client.post(
            "/api/v1/cart/items",
            headers=headers,
            json={"dish_id": tl_fixtures["d_2001"], "quantity": 1},
        )
        preview_id = client.post("/api/v1/cart/preview", headers=headers).json()["preview_id"]

        tx_prev = client.post(
            "/api/v1/transactions/preview",
            headers=headers,
            json={"order_preview_id": preview_id},
        )
        assert tx_prev.status_code == 201
        auth_data = tx_prev.json()
        assert auth_data["amount_paise"] == 250_000
        assert auth_data["requires_secondary_confirmation"] is True
        auth_id = auth_data["authorization_id"]
        primary_tok = auth_data["confirmation_token"]

        # Cannot call confirm-secondary before primary confirmation
        early_sec = client.post(
            f"/api/v1/transactions/{auth_id}/confirm-secondary",
            headers=headers,
            json={"secondary_confirmation_token": primary_tok},
        )
        assert early_sec.status_code == 409

        # Primary confirmation advances to pending_secondary (no Order yet!)
        prim = client.post(
            f"/api/v1/transactions/{auth_id}/confirm",
            headers=headers,
            json={"confirmation_token": primary_tok},
        )
        assert prim.status_code == 200
        prim_body = prim.json()
        assert prim_body["authorization_status"] == "pending_secondary"
        assert prim_body["order"] is None
        sec_tok = prim_body["secondary_confirmation_token"]
        assert sec_tok is not None and sec_tok != primary_tok

        # Primary token cannot be reused as secondary token
        wrong_sec = client.post(
            f"/api/v1/transactions/{auth_id}/confirm-secondary",
            headers=headers,
            json={"secondary_confirmation_token": primary_tok},
        )
        assert wrong_sec.status_code == 401

        # Valid secondary confirmation consumes authorization and creates Order
        sec = client.post(
            f"/api/v1/transactions/{auth_id}/confirm-secondary",
            headers=headers,
            json={"secondary_confirmation_token": sec_tok},
        )
        assert sec.status_code == 200
        assert sec.json()["authorization_status"] == "consumed"
        assert sec.json()["order"]["total_paise"] == 250_000

        # Replaying secondary token fails with REPLAY_DETECTED
        replay_sec = client.post(
            f"/api/v1/transactions/{auth_id}/confirm-secondary",
            headers=headers,
            json={"secondary_confirmation_token": sec_tok},
        )
        assert replay_sec.status_code == 409
        assert replay_sec.json()["detail"]["code"] == "REPLAY_DETECTED"


def test_safety_rejections_city_budget_expiry_and_revocation(
    tl_fixtures: dict[str, str],
) -> None:
    with TestClient(app) as client:
        # City mismatch rejected at transaction preview
        token = _setup_user(
            client,
            tl_fixtures["email_a"],
            city="Mumbai",
            address="Bandra West, Mumbai",
            budget_paise=40_000,  # ₹400 < ₹500 dish
        )
        headers = {"Authorization": f"Bearer {token}"}
        client.post(
            "/api/v1/cart/items",
            headers=headers,
            json={"dish_id": tl_fixtures["d_500"], "quantity": 1},
        )
        preview_id = client.post("/api/v1/cart/preview", headers=headers).json()["preview_id"]

        city_rej = client.post(
            "/api/v1/transactions/preview",
            headers=headers,
            json={"order_preview_id": preview_id},
        )
        assert city_rej.status_code == 422
        assert city_rej.json()["detail"]["code"] == "CITY_MISMATCH"

        # Fix city -> now hits BUDGET_EXCEEDED
        budget_rej = client.post(
            "/api/v1/transactions/preview",
            headers=headers,
            json={
                "order_preview_id": preview_id,
                "delivery_city": "Bengaluru",
                "delivery_address": "MG Road, Bengaluru",
            },
        )
        assert budget_rej.status_code == 422
        assert budget_rej.json()["detail"]["code"] == "BUDGET_EXCEEDED"

        # Raise budget -> authorization succeeds, then cart mutation revokes it
        client.put(
            "/api/v1/users/me/profile",
            headers=headers,
            json={
                "city": "Bengaluru",
                "delivery_address": "MG Road, Bengaluru",
                "diet_preference": "veg",
                "jain_friendly": True,
                "allergen_preferences": ["peanut"],
                "budget_paise": 500_000,
            },
        )
        preview_id2 = client.post("/api/v1/cart/preview", headers=headers).json()["preview_id"]
        tx_ok = client.post(
            "/api/v1/transactions/preview",
            headers=headers,
            json={"order_preview_id": preview_id2},
        )
        assert tx_ok.status_code == 201
        auth_id = tx_ok.json()["authorization_id"]
        conf_tok = tx_ok.json()["confirmation_token"]

        # Mutate cart -> authorization is revoked
        client.post(
            "/api/v1/cart/items",
            headers=headers,
            json={"dish_id": tl_fixtures["d_500"], "quantity": 1},
        )
        revoked_res = client.post(
            f"/api/v1/transactions/{auth_id}/confirm",
            headers=headers,
            json={"confirmation_token": conf_tok},
        )
        assert revoked_res.status_code == 409
        assert revoked_res.json()["detail"]["code"] == "AUTHORIZATION_REVOKED"

        # Test expired authorization
        preview_id3 = client.post("/api/v1/cart/preview", headers=headers).json()["preview_id"]
        tx_exp = client.post(
            "/api/v1/transactions/preview",
            headers=headers,
            json={"order_preview_id": preview_id3},
        )
        exp_id = tx_exp.json()["authorization_id"]
        exp_tok = tx_exp.json()["confirmation_token"]
        with SessionLocal() as db:
            row = db.get(TransactionAuthorization, UUID(exp_id))
            assert row is not None
            row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
            db.commit()

        exp_res = client.post(
            f"/api/v1/transactions/{exp_id}/confirm",
            headers=headers,
            json={"confirmation_token": exp_tok},
        )
        assert exp_res.status_code == 409
        assert exp_res.json()["detail"]["code"] == "AUTHORIZATION_EXPIRED"

        # Validation response semantics: revoked & expired must not claim is_currently_valid=True
        rev_status = client.get(f"/api/v1/transactions/{auth_id}", headers=headers).json()
        assert rev_status["validation_results"]["is_currently_valid"] is False
        assert rev_status["validation_results"]["allergen_safety_ok"] is None

        exp_status = client.get(f"/api/v1/transactions/{exp_id}", headers=headers).json()
        assert exp_status["validation_results"]["is_currently_valid"] is False
        assert exp_status["validation_results"]["ownership_ok"] is None


def test_concurrent_confirmations_consume_once_and_audit_is_immutable(
    tl_fixtures: dict[str, str],
) -> None:
    with TestClient(app) as client:
        token = _setup_user(client, tl_fixtures["email_a"])
        headers = {"Authorization": f"Bearer {token}"}

        client.post(
            "/api/v1/cart/items",
            headers=headers,
            json={"dish_id": tl_fixtures["d_500"], "quantity": 1},
        )
        preview_id = client.post("/api/v1/cart/preview", headers=headers).json()["preview_id"]
        tx_prev = client.post(
            "/api/v1/transactions/preview",
            headers=headers,
            json={"order_preview_id": preview_id},
        )
        auth_id = tx_prev.json()["authorization_id"]
        conf_tok = tx_prev.json()["confirmation_token"]

        def _confirm() -> int:
            with TestClient(app) as local_client:
                return local_client.post(
                    f"/api/v1/transactions/{auth_id}/confirm",
                    headers=headers,
                    json={"confirmation_token": conf_tok},
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = sorted(list(pool.map(lambda _: _confirm(), range(2))))

        assert statuses == [200, 409]

        # Verify exactly one Order exists for this authorization
        with SessionLocal() as db:
            orders = db.scalars(select(Order).where(Order.authorization_id == UUID(auth_id))).all()
            assert len(orders) == 1

            # Verify audit events exist and cannot be updated or deleted (ORM + DB trigger)
            audit_row = db.scalar(
                select(TrustLedgerAuditEvent)
                .where(TrustLedgerAuditEvent.authorization_id == UUID(auth_id))
                .limit(1)
            )
            assert audit_row is not None

            with pytest.raises(DBAPIError):
                db.execute(
                    text(
                        "UPDATE trustledger_audit_events SET event_type = 'tampered' WHERE id = :id"
                    ),
                    {"id": audit_row.id},
                )
            db.rollback()

            with pytest.raises(DBAPIError):
                db.execute(
                    text("DELETE FROM trustledger_audit_events WHERE id = :id"),
                    {"id": audit_row.id},
                )
            db.rollback()

            with pytest.raises(DBAPIError):
                db.execute(text("TRUNCATE TABLE trustledger_audit_events"))
            db.rollback()

            # Verify runtime role is non-superuser twiggy_app and audit row still exists
            role_info = db.execute(
                text("SELECT current_user, usesuper FROM pg_user WHERE usename = current_user")
            ).fetchone()
            assert role_info == ("twiggy_app", False)
            assert db.get(TrustLedgerAuditEvent, audit_row.id) is not None


def test_idempotency_key_and_concurrent_preview_and_fk_restrict(
    tl_fixtures: dict[str, str],
) -> None:
    with TestClient(app) as client:
        token_a = _setup_user(client, tl_fixtures["email_a"])
        token_b = _setup_user(client, tl_fixtures["email_b"])
        h_a = {"Authorization": f"Bearer {token_a}"}
        h_b = {"Authorization": f"Bearer {token_b}"}

        client.post(
            "/api/v1/cart/items",
            headers=h_a,
            json={"dish_id": tl_fixtures["d_500"], "quantity": 1},
        )
        preview_a = client.post("/api/v1/cart/preview", headers=h_a).json()["preview_id"]

        client.post(
            "/api/v1/cart/items",
            headers=h_b,
            json={"dish_id": tl_fixtures["d_500"], "quantity": 1},
        )
        preview_b = client.post("/api/v1/cart/preview", headers=h_b).json()["preview_id"]

        idem_key = f"idem-key-{uuid4().hex}"

        # Concurrent preview requests with the same idempotency_key -> only 1 authorization created
        def _call_preview() -> tuple[int, str]:
            with TestClient(app) as local_c:
                r = local_c.post(
                    "/api/v1/transactions/preview",
                    headers=h_a,
                    json={"order_preview_id": preview_a, "idempotency_key": idem_key},
                )
                return r.status_code, r.json()["authorization_id"]

        with ThreadPoolExecutor(max_workers=2) as pool:
            conc = list(pool.map(lambda _: _call_preview(), range(2)))
        assert all(code == 201 for code, _ in conc)
        assert len({aid for _, aid in conc}) == 1
        auth_id = conc[0][1]

        # Same user, same key, different payload -> 409 conflict
        diff_payload = client.post(
            "/api/v1/transactions/preview",
            headers=h_a,
            json={
                "order_preview_id": preview_a,
                "budget_paise": 60_000,
                "idempotency_key": idem_key,
            },
        )
        assert diff_payload.status_code == 409
        assert (
            diff_payload.json()["detail"]["code"] == "IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_PAYLOAD"
        )

        # Different user using the exact same idempotency_key -> succeeds independently
        user_b_res = client.post(
            "/api/v1/transactions/preview",
            headers=h_b,
            json={"order_preview_id": preview_b, "idempotency_key": idem_key},
        )
        assert user_b_res.status_code == 201
        assert user_b_res.json()["authorization_id"] != auth_id

        # Foreign-key RESTRICT: deleting Cart or OrderPreview referenced by authorization fails
        with SessionLocal() as db:
            auth_row = db.get(TransactionAuthorization, UUID(auth_id))
            assert auth_row is not None
            with pytest.raises(IntegrityError):
                db.execute(
                    text("DELETE FROM carts WHERE id = :cid"),
                    {"cid": auth_row.cart_id},
                )
            db.rollback()

            # Mark revoked -> retrying with same key returns 409 IDEMPOTENCY_KEY_ALREADY_USED
            auth_row.authorization_status = "revoked"
            auth_row.revoked_at = datetime.now(UTC)
            db.commit()

        rev_retry = client.post(
            "/api/v1/transactions/preview",
            headers=h_a,
            json={"order_preview_id": preview_a, "idempotency_key": idem_key},
        )
        assert rev_retry.status_code == 409
        assert rev_retry.json()["detail"]["code"] == "IDEMPOTENCY_KEY_ALREADY_USED"


def test_concurrent_secondary_confirmations_and_midflow_revocation_and_atomicity(
    tl_fixtures: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with TestClient(app) as client:
        token = _setup_user(client, tl_fixtures["email_a"])
        headers = {"Authorization": f"Bearer {token}"}

        # 1. High-value cart -> primary confirm -> cart mutation revokes pending_secondary
        client.post(
            "/api/v1/cart/items",
            headers=headers,
            json={"dish_id": tl_fixtures["d_2001"], "quantity": 1},
        )
        prev1 = client.post("/api/v1/cart/preview", headers=headers).json()["preview_id"]
        tx1 = client.post(
            "/api/v1/transactions/preview",
            headers=headers,
            json={"order_preview_id": prev1},
        ).json()
        prim1 = client.post(
            f"/api/v1/transactions/{tx1['authorization_id']}/confirm",
            headers=headers,
            json={"confirmation_token": tx1["confirmation_token"]},
        ).json()
        assert prim1["authorization_status"] == "pending_secondary"

        # Mutate cart between confirmations -> pending_secondary is revoked
        client.post(
            "/api/v1/cart/items",
            headers=headers,
            json={"dish_id": tl_fixtures["d_500"], "quantity": 1},
        )
        sec_after_mut = client.post(
            f"/api/v1/transactions/{tx1['authorization_id']}/confirm-secondary",
            headers=headers,
            json={"secondary_confirmation_token": prim1["secondary_confirmation_token"]},
        )
        assert sec_after_mut.status_code == 409
        assert sec_after_mut.json()["detail"]["code"] == "AUTHORIZATION_REVOKED"

        # 2. Concurrent secondary confirmations -> exactly one succeeds [200, 409]
        prev2 = client.post("/api/v1/cart/preview", headers=headers).json()["preview_id"]
        tx2 = client.post(
            "/api/v1/transactions/preview",
            headers=headers,
            json={"order_preview_id": prev2},
        ).json()
        prim2 = client.post(
            f"/api/v1/transactions/{tx2['authorization_id']}/confirm",
            headers=headers,
            json={"confirmation_token": tx2["confirmation_token"]},
        ).json()
        sec_tok = prim2["secondary_confirmation_token"]

        def _confirm_sec() -> int:
            with TestClient(app) as local_c:
                return local_c.post(
                    f"/api/v1/transactions/{tx2['authorization_id']}/confirm-secondary",
                    headers=headers,
                    json={"secondary_confirmation_token": sec_tok},
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            sec_statuses = sorted(list(pool.map(lambda _: _confirm_sec(), range(2))))
        assert sec_statuses == [200, 409]

        with SessionLocal() as db:
            assert (
                len(
                    db.scalars(
                        select(Order).where(Order.authorization_id == UUID(tx2["authorization_id"]))
                    ).all()
                )
                == 1
            )

        # 3. Atomicity: simulate OrderItem creation failure -> no partial Order or consumption
        client.post(
            "/api/v1/cart/items",
            headers=headers,
            json={"dish_id": tl_fixtures["d_500"], "quantity": 1},
        )
        prev3 = client.post("/api/v1/cart/preview", headers=headers).json()["preview_id"]
        tx3 = client.post(
            "/api/v1/transactions/preview",
            headers=headers,
            json={"order_preview_id": prev3},
        ).json()

        from app.services import transaction_authorization_service as tx_svc

        def _boom(*args, **kwargs):
            raise RuntimeError("Simulated OrderItem failure")

        monkeypatch.setattr(tx_svc, "OrderItem", _boom)
        with pytest.raises(RuntimeError, match="Simulated OrderItem failure"):
            client.post(
                f"/api/v1/transactions/{tx3['authorization_id']}/confirm",
                headers=headers,
                json={"confirmation_token": tx3["confirmation_token"]},
            )

        with SessionLocal() as db:
            auth3 = db.get(TransactionAuthorization, UUID(tx3["authorization_id"]))
            assert auth3 is not None
            assert auth3.authorization_status == "pending_primary"
            assert auth3.consumed_at is None
            assert (
                db.scalar(
                    select(Order).where(Order.authorization_id == UUID(tx3["authorization_id"]))
                )
                is None
            )
