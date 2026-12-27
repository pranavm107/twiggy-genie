from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.allergens import normalize_allergen_set
from app.models.auth import User, UserProfile
from app.models.cart import Cart, CartItem, OrderPreview
from app.models.catalog import Dish, DishAllergen, Restaurant
from app.repositories.transaction_repo import revoke_pending_authorizations_for_cart
from app.schemas.cart import (
    MAX_ITEM_QUANTITY,
    AddCartItemRequest,
    CartItemResponse,
    CartResponse,
    OrderPreviewResponse,
    PreviewValidationSummary,
    UpdateCartItemRequest,
)
from app.schemas.discovery import RestaurantSummary
from app.services.auth_service import get_or_create_profile
from app.services.pricing_service import PricedCartLine, calculate_cart_pricing

PREVIEW_TTL_MINUTES = 15


def _load_cart_for_update(db: Session, user_id: UUID) -> Cart | None:
    return db.scalar(
        select(Cart).where(Cart.user_id == user_id, Cart.status == "active").with_for_update()
    )


def _load_cart_with_details(db: Session, cart_id: UUID) -> Cart:
    cart = db.scalar(
        select(Cart)
        .options(
            joinedload(Cart.restaurant).joinedload(Restaurant.cuisine),
            selectinload(Cart.items)
            .joinedload(CartItem.dish)
            .selectinload(Dish.allergen_links)
            .joinedload(DishAllergen.allergen),
        )
        .where(Cart.id == cart_id)
    )
    assert cart is not None
    return cart


def _invalidate_previews(db: Session, cart_id: UUID) -> None:
    db.execute(
        update(OrderPreview)
        .where(OrderPreview.cart_id == cart_id, OrderPreview.status == "valid")
        .values(status="invalidated")
    )
    revoke_pending_authorizations_for_cart(db, cart_id, reason="CART_MUTATED")


def _check_expected_version(cart: Cart, expected_version: int | None) -> None:
    if expected_version is not None and cart.cart_version != expected_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Cart version conflict: expected {expected_version}, actual {cart.cart_version}."
            ),
        )


def _validate_restaurant_open(restaurant: Restaurant) -> None:
    if restaurant.operating_status != "open":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Restaurant '{restaurant.id}' cannot accept cart items "
                f"(operating_status={restaurant.operating_status})."
            ),
        )


def _validate_dish_available(dish: Dish) -> None:
    if dish.availability_status != "available":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Dish '{dish.id}' is not orderable "
                f"(availability_status={dish.availability_status})."
            ),
        )


def _check_dietary_and_allergens(dish: Dish, profile: UserProfile) -> list[str]:
    issues: list[str] = []
    if profile.diet_preference == "veg" and dish.veg_type != "veg":
        issues.append(f"Dish '{dish.id}' ({dish.veg_type}) does not match vegetarian preference.")
    elif profile.diet_preference == "egg" and dish.veg_type not in ("veg", "egg"):
        issues.append(f"Dish '{dish.id}' ({dish.veg_type}) does not match eggetarian preference.")

    if profile.jain_friendly and not dish.jain_friendly:
        issues.append(f"Dish '{dish.id}' is not marked jain_friendly.")

    restricted = set(normalize_allergen_set(profile.allergen_preferences))
    if restricted:
        if dish.allergen_metadata_status != "verified_complete":
            issues.append(
                f"Dish '{dish.id}' fails allergen safety check "
                f"(allergen_metadata_status={dish.allergen_metadata_status})."
            )
        else:
            verified_absent = {
                link.allergen.code
                for link in dish.allergen_links
                if link.status == "absent_verified"
            }
            missing_or_present = sorted(restricted - verified_absent)
            if missing_or_present:
                issues.append(
                    f"Dish '{dish.id}' fails allergen safety for: " + ", ".join(missing_or_present)
                )
    return issues


def _build_cart_response(cart: Cart) -> CartResponse:
    priced_lines: list[PricedCartLine] = []
    item_responses: list[CartItemResponse] = []
    has_stale_prices = False

    for item in cart.items:
        dish = item.dish
        current_price = dish.price_paise
        price_changed = current_price != item.unit_price_paise_snapshot
        if price_changed:
            has_stale_prices = True
        line_total = current_price * item.quantity
        priced_lines.append(PricedCartLine(unit_price_paise=current_price, quantity=item.quantity))
        item_responses.append(
            CartItemResponse(
                id=item.id,
                dish_id=dish.id,
                dish_name=dish.name,
                quantity=item.quantity,
                unit_price_paise_snapshot=item.unit_price_paise_snapshot,
                current_unit_price_paise=current_price,
                price_changed=price_changed,
                line_total_paise=line_total,
                availability_status=dish.availability_status,  # type: ignore[arg-type]
                veg_type=dish.veg_type,  # type: ignore[arg-type]
                jain_friendly=dish.jain_friendly,
                allergen_metadata_status=dish.allergen_metadata_status,  # type: ignore[arg-type]
            )
        )

    pricing = calculate_cart_pricing(priced_lines)
    return CartResponse(
        id=cart.id,
        user_id=cart.user_id,
        restaurant_id=cart.restaurant_id,
        restaurant_name=cart.restaurant.name if cart.restaurant else None,
        restaurant_operating_status=(
            cart.restaurant.operating_status if cart.restaurant else None  # type: ignore[arg-type]
        ),
        status=cart.status,
        cart_version=cart.cart_version,
        items=item_responses,
        subtotal_paise=pricing.subtotal_paise,
        charges=pricing.charges,
        estimated_total_paise=pricing.estimated_total_paise,
        has_stale_prices=has_stale_prices,
        created_at=cart.created_at,
        updated_at=cart.updated_at,
    )


def get_or_create_cart(
    db: Session, user: User, *, restaurant_id: str | None = None
) -> CartResponse:
    if restaurant_id is not None:
        restaurant = db.get(Restaurant, restaurant_id)
        if restaurant is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Restaurant '{restaurant_id}' not found.",
            )

    cart = _load_cart_for_update(db, user.id)
    if cart is None:
        try:
            with db.begin_nested():
                cart = Cart(
                    user_id=user.id,
                    restaurant_id=restaurant_id,
                    status="active",
                    cart_version=1,
                )
                db.add(cart)
                db.flush()
            db.commit()
        except IntegrityError:
            # Concurrent creation hit partial unique index; load the winning cart
            cart = _load_cart_for_update(db, user.id)
            assert cart is not None
    elif restaurant_id is not None and cart.restaurant_id not in (None, restaurant_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Active cart is already scoped to restaurant '{cart.restaurant_id}'. "
                "Clear the cart before switching restaurants."
            ),
        )

    loaded = _load_cart_with_details(db, cart.id)
    return _build_cart_response(loaded)


def get_active_cart(db: Session, user: User) -> CartResponse:
    cart = db.scalar(select(Cart).where(Cart.user_id == user.id, Cart.status == "active"))
    if cart is None:
        return get_or_create_cart(db, user)
    loaded = _load_cart_with_details(db, cart.id)
    return _build_cart_response(loaded)


def add_item_to_cart(db: Session, user: User, payload: AddCartItemRequest) -> CartResponse:
    dish = db.scalar(
        select(Dish)
        .options(
            joinedload(Dish.restaurant),
            selectinload(Dish.allergen_links).joinedload(DishAllergen.allergen),
        )
        .where(Dish.id == payload.dish_id)
    )
    if dish is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Dish '{payload.dish_id}' not found.",
        )

    _validate_restaurant_open(dish.restaurant)
    _validate_dish_available(dish)

    profile = get_or_create_profile(db, user.id)
    safety_issues = _check_dietary_and_allergens(dish, profile)
    if safety_issues:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=" ".join(safety_issues),
        )

    cart = _load_cart_for_update(db, user.id)
    if cart is None:
        cart = Cart(
            user_id=user.id,
            restaurant_id=dish.restaurant_id,
            status="active",
            cart_version=1,
        )
        db.add(cart)
        db.flush()
    else:
        _check_expected_version(cart, payload.expected_version)
        if cart.restaurant_id is None:
            cart.restaurant_id = dish.restaurant_id
        elif cart.restaurant_id != dish.restaurant_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Cart belongs to restaurant '{cart.restaurant_id}'. "
                    f"Cannot add dish from '{dish.restaurant_id}' without clearing cart."
                ),
            )

    existing_item = db.scalar(
        select(CartItem)
        .where(CartItem.cart_id == cart.id, CartItem.dish_id == dish.id)
        .with_for_update()
    )
    if existing_item is not None:
        new_qty = existing_item.quantity + payload.quantity
        if new_qty > MAX_ITEM_QUANTITY:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Maximum quantity per item is {MAX_ITEM_QUANTITY}.",
            )
        existing_item.quantity = new_qty
        existing_item.unit_price_paise_snapshot = dish.price_paise
    else:
        db.add(
            CartItem(
                cart_id=cart.id,
                dish_id=dish.id,
                quantity=payload.quantity,
                unit_price_paise_snapshot=dish.price_paise,
            )
        )

    cart.cart_version += 1
    cart.updated_at = datetime.now(UTC)
    _invalidate_previews(db, cart.id)
    db.commit()

    loaded = _load_cart_with_details(db, cart.id)
    return _build_cart_response(loaded)


def update_cart_item(
    db: Session, user: User, item_id: UUID, payload: UpdateCartItemRequest
) -> CartResponse:
    cart = _load_cart_for_update(db, user.id)
    if cart is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active cart not found.")
    _check_expected_version(cart, payload.expected_version)

    item = db.get(CartItem, item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cart item not found.")
    if item.cart_id != cart.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to modify this cart item.",
        )

    dish = db.get(Dish, item.dish_id)
    assert dish is not None
    _validate_dish_available(dish)

    item.quantity = payload.quantity
    item.unit_price_paise_snapshot = dish.price_paise
    cart.cart_version += 1
    cart.updated_at = datetime.now(UTC)
    _invalidate_previews(db, cart.id)
    db.commit()

    loaded = _load_cart_with_details(db, cart.id)
    return _build_cart_response(loaded)


def remove_cart_item(db: Session, user: User, item_id: UUID) -> CartResponse:
    cart = _load_cart_for_update(db, user.id)
    if cart is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active cart not found.")

    item = db.get(CartItem, item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cart item not found.")
    if item.cart_id != cart.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to remove this cart item.",
        )

    db.delete(item)
    db.flush()

    remaining = db.scalar(select(CartItem.id).where(CartItem.cart_id == cart.id).limit(1))
    if remaining is None:
        cart.restaurant_id = None

    cart.cart_version += 1
    cart.updated_at = datetime.now(UTC)
    _invalidate_previews(db, cart.id)
    db.commit()

    loaded = _load_cart_with_details(db, cart.id)
    return _build_cart_response(loaded)


def clear_active_cart(db: Session, user: User) -> CartResponse:
    cart = _load_cart_for_update(db, user.id)
    if cart is None:
        return get_or_create_cart(db, user)

    for item in list(cart.items):
        db.delete(item)
    cart.restaurant_id = None
    cart.cart_version += 1
    cart.updated_at = datetime.now(UTC)
    _invalidate_previews(db, cart.id)
    db.commit()

    loaded = _load_cart_with_details(db, cart.id)
    return _build_cart_response(loaded)


def generate_order_preview(db: Session, user: User) -> OrderPreviewResponse:
    cart = _load_cart_for_update(db, user.id)
    if cart is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Cannot generate preview: active cart is empty.",
        )

    loaded = _load_cart_with_details(db, cart.id)
    if not loaded.items or loaded.restaurant is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Cannot generate preview: active cart is empty.",
        )

    profile = get_or_create_profile(db, user.id)
    restaurant = loaded.restaurant
    issues: list[str] = []

    availability_ok = restaurant.operating_status == "open"
    if not availability_ok:
        issues.append(
            f"Restaurant '{restaurant.id}' is not open "
            f"(operating_status={restaurant.operating_status})."
        )

    dietary_ok = True
    allergen_ok = True
    prices_current = True
    max_prep_minutes = 0

    for item in loaded.items:
        dish = item.dish
        max_prep_minutes = max(max_prep_minutes, dish.prep_minutes)
        if dish.availability_status != "available":
            availability_ok = False
            issues.append(
                f"Dish '{dish.id}' is not available "
                f"(availability_status={dish.availability_status})."
            )
        if dish.price_paise != item.unit_price_paise_snapshot:
            prices_current = False
            issues.append(
                f"Price changed for '{dish.name}' ({dish.id}): "
                f"was {item.unit_price_paise_snapshot} paise, now {dish.price_paise} paise."
            )
        item_safety_issues = _check_dietary_and_allergens(dish, profile)
        if item_safety_issues:
            for msg in item_safety_issues:
                if "allergen" in msg.lower():
                    allergen_ok = False
                else:
                    dietary_ok = False
                issues.append(msg)

    if issues:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "STALE_OR_INVALID_CART",
                "message": "Cart requires attention before preview can be confirmed.",
                "issues": issues,
            },
        )

    cart_view = _build_cart_response(loaded)
    restaurant_summary = RestaurantSummary(
        id=restaurant.id,
        name=restaurant.name,
        city=restaurant.city,
        cuisine=restaurant.cuisine.name,
        description=restaurant.description,
        lat=restaurant.lat,
        lng=restaurant.lng,
        rating=restaurant.rating,
        open_hours=restaurant.open_hours,
        operating_status=restaurant.operating_status,  # type: ignore[arg-type]
        price_band=restaurant.price_band,
    )
    validation = PreviewValidationSummary(
        availability_ok=availability_ok,
        dietary_ok=dietary_ok,
        allergen_safety_ok=allergen_ok,
        prices_current=prices_current,
        issues=[],
    )

    now = datetime.now(UTC)
    expires_at = now + timedelta(minutes=PREVIEW_TTL_MINUTES)

    _invalidate_previews(db, loaded.id)
    preview = OrderPreview(
        cart_id=loaded.id,
        user_id=user.id,
        cart_version=loaded.cart_version,
        profile_version=profile.profile_version,
        subtotal_paise=cart_view.subtotal_paise,
        charges_total_paise=sum(c.amount_paise for c in cart_view.charges),
        total_paise=cart_view.estimated_total_paise,
        status="valid",
        preview_snapshot={
            "restaurant_id": restaurant.id,
            "items": [i.model_dump(mode="json") for i in cart_view.items],
            "subtotal_paise": cart_view.subtotal_paise,
            "estimated_total_paise": cart_view.estimated_total_paise,
        },
        expires_at=expires_at,
    )
    db.add(preview)
    db.commit()
    db.refresh(preview)

    return OrderPreviewResponse(
        preview_id=preview.id,
        cart_id=loaded.id,
        cart_version=loaded.cart_version,
        profile_version=profile.profile_version,
        status=preview.status,
        is_informational_only=True,
        restaurant=restaurant_summary,
        items=cart_view.items,
        subtotal_paise=cart_view.subtotal_paise,
        charges=cart_view.charges,
        estimated_total_paise=cart_view.estimated_total_paise,
        validation=validation,
        estimated_prep_minutes=max_prep_minutes or None,
        delivery_eta_note=(
            "Prep time is derived from dish metadata; travel time requires "
            "delivery-distance calculation not yet active in Phase 05."
        ),
        created_at=preview.created_at,
        expires_at=preview.expires_at,
    )
