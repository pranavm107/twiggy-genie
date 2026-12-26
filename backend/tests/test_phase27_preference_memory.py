"""Phase 27: Historical Preference Memory (PWR-11 / G2) tests."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.fallback import run_deterministic_fallback
from app.agent.orchestrator import _build_profile_context, run_genie_turn
from app.agent.providers.base import LLMMessage, LLMResponse
from app.agent.tool_registry import ToolPolicyViolationError, execute_genie_tool
from app.database.session import SessionLocal
from app.models.auth import User
from app.models.cart import Cart, OrderPreview
from app.models.transaction import Order, OrderItem, TransactionAuthorization
from app.schemas.auth import RegisterRequest, UserProfileUpdateRequest
from app.services.auth_service import register_user, update_user_profile
from app.services.preference_memory_service import (
    MAX_HISTORY_ORDERS,
    build_user_preference_memory,
)
from tests.phase11_fixtures import (
    cleanup_p11_users,
    isolated_p11_catalog,
    unique_p11_email,
)


def _create_user_with_profile(
    db: Session,
    *,
    email: str,
    display_name: str,
    city: str = "Bengaluru",
    delivery_address: str = "42 MG Road, Bengaluru",
    diet_preference: str = "veg",
    jain_friendly: bool = False,
    allergens: list[str] | None = None,
    budget_paise: int = 100000,
) -> User:
    auth = register_user(
        db,
        RegisterRequest(email=email, password="Password123!", display_name=display_name),
    )
    user = db.scalar(select(User).where(User.id == auth.user.id))
    assert user is not None
    update_user_profile(
        db,
        user,
        UserProfileUpdateRequest(
            city=city,
            delivery_address=delivery_address,
            diet_preference=diet_preference,
            jain_friendly=jain_friendly,
            allergen_preferences=allergens or [],
            budget_paise=budget_paise,
        ),
    )
    return user


def _seed_order(
    db: Session,
    *,
    user_id: object,
    restaurant_id: str,
    restaurant_name: str = "Phase11 Spice Garden [TEST]",
    dish_id: str,
    dish_name: str,
    unit_price_paise: int,
    quantity: int,
    status: str,
    created_at: datetime,
) -> Order:
    total = unit_price_paise * quantity
    cart = Cart(
        user_id=user_id,
        restaurant_id=restaurant_id,
        status="converted",
        cart_version=1,
    )
    db.add(cart)
    db.flush()

    preview = OrderPreview(
        cart_id=cart.id,
        user_id=user_id,
        cart_version=1,
        profile_version=1,
        subtotal_paise=total,
        charges_total_paise=0,
        total_paise=total,
        status="valid",
        preview_snapshot={"items": [{"dish_id": dish_id, "quantity": quantity}]},
        expires_at=created_at + timedelta(minutes=10),
    )
    db.add(preview)
    db.flush()

    auth = TransactionAuthorization(
        user_id=user_id,
        cart_id=cart.id,
        order_preview_id=preview.id,
        cart_version=1,
        profile_version=1,
        delivery_city="Bengaluru",
        address_snapshot="42 MG Road, Bengaluru",
        amount_paise=total,
        currency="INR",
        requires_secondary_confirmation=False,
        authorization_status="consumed",
        initiated_via="rest",
        confirmation_token_hash=uuid4().hex + uuid4().hex,
        expires_at=created_at + timedelta(minutes=10),
    )
    db.add(auth)
    db.flush()

    order = Order(
        user_id=user_id,
        authorization_id=auth.id,
        restaurant_id=restaurant_id,
        restaurant_name_snapshot=restaurant_name,
        delivery_city="Bengaluru",
        address_snapshot="42 MG Road, Bengaluru",
        status=status,
        subtotal_paise=total,
        charges_total_paise=0,
        total_paise=total,
        currency="INR",
        created_at=created_at,
        updated_at=created_at,
    )
    db.add(order)
    db.flush()
    db.add(
        OrderItem(
            order_id=order.id,
            dish_id=dish_id,
            dish_name_snapshot=dish_name,
            quantity=quantity,
            unit_price_paise=unit_price_paise,
            line_total_paise=total,
        )
    )
    db.flush()
    return order


def test_preference_aggregation_cuisine_restaurant_dish_spend_spice_and_recency() -> None:
    emails: list[str] = []
    with isolated_p11_catalog(), SessionLocal() as db:
        email = unique_p11_email("p27agg")
        emails.append(email)
        user = _create_user_with_profile(
            db,
            email=email,
            display_name="Priya Nair",
            diet_preference="nonveg",
            allergens=[],
            budget_paise=300000,
        )
        now = datetime.now(UTC)

        # 3 eligible orders: totals 22000, 44000, 24000 -> median = 24000
        _seed_order(
            db,
            user_id=user.id,
            restaurant_id="P11R01",
            dish_id="P11D01",
            dish_name="P11 Jain Paneer Bowl [TEST]",
            unit_price_paise=22000,
            quantity=1,
            status="delivered",
            created_at=now - timedelta(days=5),
        )
        _seed_order(
            db,
            user_id=user.id,
            restaurant_id="P11R01",
            dish_id="P11D01",
            dish_name="P11 Jain Paneer Bowl [TEST]",
            unit_price_paise=22000,
            quantity=2,
            status="delivered",
            created_at=now - timedelta(days=2),
        )
        _seed_order(
            db,
            user_id=user.id,
            restaurant_id="P11R02",
            restaurant_name="Phase11 Royal Kitchen [TEST]",
            dish_id="P11D02",
            dish_name="P11 Royal Feast Box [TEST]",
            unit_price_paise=24000,
            quantity=1,
            status="confirmed",
            created_at=now - timedelta(days=1),
        )
        # Cancelled and rejected orders must be excluded from stats and spend
        _seed_order(
            db,
            user_id=user.id,
            restaurant_id="P11R03",
            restaurant_name="Phase11 Closed Bistro [TEST]",
            dish_id="P11D03",
            dish_name="P11 Grand Catering Thali [TEST]",
            unit_price_paise=250000,
            quantity=1,
            status="cancelled",
            created_at=now - timedelta(hours=12),
        )
        _seed_order(
            db,
            user_id=user.id,
            restaurant_id="P11R03",
            restaurant_name="Phase11 Closed Bistro [TEST]",
            dish_id="P11D03",
            dish_name="P11 Grand Catering Thali [TEST]",
            unit_price_paise=250000,
            quantity=1,
            status="rejected",
            created_at=now - timedelta(hours=6),
        )
        db.commit()

        summary = build_user_preference_memory(db, user)
        assert summary.eligible_order_count == 3
        assert summary.recurring_cuisines
        assert summary.top_restaurants[0].restaurant_id == "P11R01"
        assert summary.top_restaurants[0].order_count == 2
        assert summary.frequent_dishes[0].dish_id == "P11D01"
        assert summary.frequent_dishes[0].order_count == 2
        assert summary.frequent_dishes[0].total_quantity == 3
        assert summary.typical_budget_paise == 24000
        assert summary.typical_spice_level is not None
        assert 1 <= summary.typical_spice_level <= 5
        assert all(d.restaurant_id != "P11R03" for d in summary.top_restaurants)

        # Bounded to MAX_HISTORY_ORDERS (20)
        bounded = build_user_preference_memory(db, user, max_orders=50)
        assert bounded.eligible_order_count <= MAX_HISTORY_ORDERS

    cleanup_p11_users(emails)


def test_closed_restaurant_and_unavailable_dish_excluded_from_recommendations() -> None:
    emails: list[str] = []
    with isolated_p11_catalog(), SessionLocal() as db:
        email = unique_p11_email("p27avail")
        emails.append(email)
        user = _create_user_with_profile(
            db,
            email=email,
            display_name="Avail User",
            diet_preference="veg",
        )
        now = datetime.now(UTC)

        # P11R03 is closed, P11D04 is unavailable, P11D01 is open & available
        _seed_order(
            db,
            user_id=user.id,
            restaurant_id="P11R03",
            dish_id="P11D01",
            dish_name="P11 Jain Paneer Bowl [TEST]",
            unit_price_paise=22000,
            quantity=1,
            status="delivered",
            created_at=now - timedelta(days=3),
        )
        _seed_order(
            db,
            user_id=user.id,
            restaurant_id="P11R01",
            dish_id="P11D04",
            dish_name="P11 Sold Out Roll [TEST]",
            unit_price_paise=18000,
            quantity=1,
            status="delivered",
            created_at=now - timedelta(days=2),
        )
        _seed_order(
            db,
            user_id=user.id,
            restaurant_id="P11R01",
            dish_id="P11D01",
            dish_name="P11 Jain Paneer Bowl [TEST]",
            unit_price_paise=22000,
            quantity=1,
            status="delivered",
            created_at=now - timedelta(days=1),
        )
        db.commit()

        summary = build_user_preference_memory(db, user)
        assert summary.eligible_order_count == 3
        rec_ids = [d.dish_id for d in summary.recommendable_dishes]
        assert "P11D01" in rec_ids
        assert "P11D04" not in rec_ids
        assert all(d.restaurant_id != "P11R03" for d in summary.recommendable_dishes)

    cleanup_p11_users(emails)


def test_updated_diet_jain_and_fail_closed_allergen_enforcement() -> None:
    emails: list[str] = []
    with isolated_p11_catalog(), SessionLocal() as db:
        email = unique_p11_email("p27safe")
        emails.append(email)
        user = _create_user_with_profile(
            db,
            email=email,
            display_name="Safety User",
            diet_preference="nonveg",
            allergens=[],
        )
        now = datetime.now(UTC)

        # Past orders include nonveg/peanut (P11D06), unverified allergen (P11D05),
        # veg non-jain (P11D02), and veg jain verified peanut-free (P11D01).
        for idx, (did, dname, price) in enumerate(
            [
                ("P11D06", "P11 Peanut Chicken Skewers [TEST]", 29000),
                ("P11D05", "P11 Unknown Allergen Soup [TEST]", 19000),
                ("P11D02", "P11 Royal Feast Box [TEST]", 24000),
                ("P11D01", "P11 Jain Paneer Bowl [TEST]", 22000),
            ]
        ):
            _seed_order(
                db,
                user_id=user.id,
                restaurant_id="P11R01",
                dish_id=did,
                dish_name=dname,
                unit_price_paise=price,
                quantity=1,
                status="delivered",
                created_at=now - timedelta(days=4 - idx),
            )
        db.commit()

        # Update profile to veg + peanut allergy -> P11D06 & P11D05 (unverified!) must be blocked
        update_user_profile(
            db,
            user,
            UserProfileUpdateRequest(
                city="Bengaluru",
                delivery_address="42 MG Road, Bengaluru",
                diet_preference="veg",
                jain_friendly=False,
                allergen_preferences=["peanut"],
                budget_paise=100000,
            ),
        )
        summary_veg = build_user_preference_memory(db, user)
        veg_ids = {d.dish_id for d in summary_veg.recommendable_dishes}
        assert "P11D06" not in veg_ids
        assert "P11D05" not in veg_ids
        assert "P11D01" in veg_ids
        assert "P11D02" in veg_ids

        # Update profile to jain -> P11D02 (not jain_friendly) must also be excluded
        update_user_profile(
            db,
            user,
            UserProfileUpdateRequest(
                city="Bengaluru",
                delivery_address="42 MG Road, Bengaluru",
                diet_preference="veg",
                jain_friendly=True,
                allergen_preferences=["peanut"],
                budget_paise=100000,
            ),
        )
        summary_jain = build_user_preference_memory(db, user)
        jain_ids = [d.dish_id for d in summary_jain.recommendable_dishes]
        assert jain_ids == ["P11D01"]

    cleanup_p11_users(emails)


def test_cross_user_isolation_and_no_pii_in_llm_context() -> None:
    emails: list[str] = []
    with isolated_p11_catalog(), SessionLocal() as db:
        email_a = unique_p11_email("p27a")
        email_b = unique_p11_email("p27b")
        emails.extend([email_a, email_b])
        user_a = _create_user_with_profile(
            db,
            email=email_a,
            display_name="Secret Alice",
            delivery_address="99 Secret Villa, Indiranagar",
            allergens=["peanut"],
            budget_paise=50000,
        )
        user_b = _create_user_with_profile(
            db,
            email=email_b,
            display_name="Isolated Bob",
            delivery_address="12 Other St",
            allergens=[],
            budget_paise=50000,
        )
        seeded = _seed_order(
            db,
            user_id=user_a.id,
            restaurant_id="P11R01",
            dish_id="P11D01",
            dish_name="P11 Jain Paneer Bowl [TEST]",
            unit_price_paise=22000,
            quantity=1,
            status="delivered",
            created_at=datetime.now(UTC) - timedelta(days=1),
        )
        db.commit()

        # User B must see zero orders from User A
        mem_b = build_user_preference_memory(db, user_b)
        assert mem_b.eligible_order_count == 0
        assert mem_b.recommendable_dishes == []
        assert mem_b.frequent_dishes == []

        # LLM context for User A includes non-PII memory and excludes PII
        ctx_a = _build_profile_context(user_a, db)
        assert "Historical Preference Memory" in ctx_a
        assert "P11 Jain Masala Dosa" in ctx_a
        assert email_a not in ctx_a
        assert "Secret Alice" not in ctx_a
        assert "99 Secret Villa" not in ctx_a
        assert str(seeded.id) not in ctx_a

    cleanup_p11_users(emails)


class _RecordingProvider:
    name = "mock_recording"
    model = "mock-model"

    def __init__(self) -> None:
        self.last_system_prompt: str = ""

    async def generate_turn(
        self,
        *,
        messages: list[LLMMessage],
        tools: list[dict],
    ) -> LLMResponse:
        self.last_system_prompt = messages[0].content if messages else ""
        return LLMResponse(
            content="Here are options in Chennai matching your current request.",
            tool_calls=[],
        )


def test_explicit_current_request_precedence_and_safe_usual_fallback() -> None:
    emails: list[str] = []
    with isolated_p11_catalog(), SessionLocal() as db:
        email = unique_p11_email("p27fb")
        emails.append(email)
        user = _create_user_with_profile(
            db,
            email=email,
            display_name="Usual User",
            diet_preference="veg",
            allergens=["peanut"],
        )
        _seed_order(
            db,
            user_id=user.id,
            restaurant_id="P11R01",
            dish_id="P11D01",
            dish_name="P11 Jain Paneer Bowl [TEST]",
            unit_price_paise=22000,
            quantity=1,
            status="delivered",
            created_at=datetime.now(UTC) - timedelta(days=1),
        )
        db.commit()

        # 1. Explicit current request precedence in orchestrator system prompt
        provider = _RecordingProvider()
        res = asyncio.run(
            run_genie_turn(
                db,
                user=user,
                history=[],
                user_message="Find something in Chennai instead",
                provider=provider,
            )
        )
        assert "Chennai" in res.content
        assert (
            "never overrides saved profile or current explicit user request"
            in provider.last_system_prompt
        )

        # 2. Safe "my usual" fallback: recommends safe available dish, no autonomous order
        orders_before = db.scalars(select(Order).where(Order.user_id == user.id)).all()
        auths_before = db.scalars(
            select(TransactionAuthorization).where(TransactionAuthorization.user_id == user.id)
        ).all()

        for phrase in ("Order my usual", "What do I usually order?", "Reorder my favourite dish"):
            reply, events, preview = run_deterministic_fallback(db, user, phrase, history=[])
            assert "P11 Jain Masala Dosa" in reply
            assert "Would you like me to add any of these to your cart?" in reply
            assert preview is None
            assert all(ev.tool_name != "place_order" for ev in events)

        orders_after = db.scalars(select(Order).where(Order.user_id == user.id)).all()
        auths_after = db.scalars(
            select(TransactionAuthorization).where(TransactionAuthorization.user_id == user.id)
        ).all()
        assert len(orders_after) == len(orders_before)
        assert len(auths_after) == len(auths_before)

        # 3. Unsafe usual is not recommended after diet/allergen tightening
        email2 = unique_p11_email("p27fb2")
        emails.append(email2)
        user2 = _create_user_with_profile(
            db,
            email=email2,
            display_name="Unsafe User",
            diet_preference="veg",
            allergens=["peanut"],
        )
        _seed_order(
            db,
            user_id=user2.id,
            restaurant_id="P11R01",
            dish_id="P11D06",
            dish_name="P11 Peanut Chicken Skewers [TEST]",
            unit_price_paise=29000,
            quantity=1,
            status="delivered",
            created_at=datetime.now(UTC) - timedelta(days=1),
        )
        db.commit()
        reply2, _, preview2 = run_deterministic_fallback(db, user2, "Order my usual", history=[])
        assert "P11 Peanut Chicken Skewers" not in reply2
        assert "do not match your current dietary/allergen profile" in reply2
        assert preview2 is None

    cleanup_p11_users(emails)


def test_cart_and_trustledger_authorization_invariants_preserved() -> None:
    emails: list[str] = []
    with isolated_p11_catalog(), SessionLocal() as db:
        email = unique_p11_email("p27tl")
        emails.append(email)
        user = _create_user_with_profile(
            db,
            email=email,
            display_name="TL User",
            diet_preference="veg",
            allergens=["peanut"],
        )

        execute_genie_tool(db, user, "add_to_cart", {"dish_id": "P11D01", "quantity": 1})
        preview = execute_genie_tool(db, user, "preview_order", {})
        assert preview["transaction_authorization"]["authorization_id"]
        assert preview["transaction_authorization"]["authorization_status"] == "pending_primary"
        # Autonomous place_order remains blocked from Genie tool execution
        try:
            execute_genie_tool(
                db,
                user,
                "place_order",
                {"confirmation_id": "invalid-or-any-id"},
            )
            raise AssertionError("place_order should be blocked from autonomous Genie execution")
        except ToolPolicyViolationError:
            pass

    cleanup_p11_users(emails)
