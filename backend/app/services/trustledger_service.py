from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy.orm import Session

from app.models.auth import User, UserProfile
from app.models.cart import Cart, OrderPreview
from app.services.cart_service import _check_dietary_and_allergens
from app.services.pricing_service import CartPricingResult, PricedCartLine, calculate_cart_pricing

_KNOWN_CITIES = ("bengaluru", "mumbai", "delhi", "hyderabad", "pune", "chennai")


class TrustLedgerRejection(Exception):
    """Deterministic TrustLedger validation failure with machine-readable rejection code."""

    def __init__(self, status_code: int, rejection_code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.rejection_code = rejection_code
        self.message = message


@dataclass(frozen=True)
class ValidatedTransactionContext:
    cart: Cart
    preview: OrderPreview
    profile: UserProfile
    delivery_city: str
    address_snapshot: str
    pricing: CartPricingResult


def validate_transaction_safety(
    db: Session,
    *,
    user: User,
    profile: UserProfile,
    cart: Cart | None,
    preview: OrderPreview | None,
    delivery_city: str | None,
    delivery_address: str | None,
    explicit_budget_paise: int | None = None,
) -> ValidatedTransactionContext:
    """Run all mandatory deterministic TrustLedger safety checks."""
    if user.status != "active":
        raise TrustLedgerRejection(
            status.HTTP_403_FORBIDDEN,
            "USER_NOT_ACTIVE",
            "User account is not active.",
        )

    if cart is None or cart.user_id != user.id or cart.status != "active" or not cart.items:
        raise TrustLedgerRejection(
            status.HTTP_404_NOT_FOUND,
            "CART_NOT_FOUND",
            "Active non-empty cart not found.",
        )

    if preview is None or preview.user_id != user.id or preview.cart_id != cart.id:
        raise TrustLedgerRejection(
            status.HTTP_404_NOT_FOUND,
            "PREVIEW_INVALIDATED",
            "Valid order preview not found for this cart.",
        )

    if preview.status != "valid":
        raise TrustLedgerRejection(
            status.HTTP_409_CONFLICT,
            "PREVIEW_INVALIDATED",
            f"Order preview is no longer valid (status={preview.status}).",
        )

    now = datetime.now(UTC)
    if preview.expires_at <= now:
        raise TrustLedgerRejection(
            status.HTTP_409_CONFLICT,
            "PREVIEW_EXPIRED",
            "Order preview has expired. Generate a new preview.",
        )

    if preview.cart_version != cart.cart_version:
        raise TrustLedgerRejection(
            status.HTTP_409_CONFLICT,
            "CART_VERSION_MISMATCH",
            "Cart changed after preview generation.",
        )

    if preview.profile_version != profile.profile_version:
        raise TrustLedgerRejection(
            status.HTTP_409_CONFLICT,
            "PROFILE_VERSION_MISMATCH",
            "User profile changed after preview generation.",
        )

    restaurant = cart.restaurant
    if restaurant is None or restaurant.operating_status != "open":
        raise TrustLedgerRejection(
            status.HTTP_409_CONFLICT,
            "RESTAURANT_CLOSED",
            "Restaurant is not open for orders.",
        )

    resolved_city = (delivery_city or profile.city or "").strip()
    resolved_address = (delivery_address or profile.delivery_address or "").strip()
    if not resolved_city or not resolved_address:
        raise TrustLedgerRejection(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "ADDRESS_MISMATCH",
            "Delivery city and delivery address are required before authorization.",
        )

    if resolved_city.lower() != restaurant.city.lower():
        raise TrustLedgerRejection(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "CITY_MISMATCH",
            f"Restaurant operates in {restaurant.city}, not {resolved_city}.",
        )

    addr_lower = resolved_address.lower()
    mentioned_other_cities = [
        city_name
        for city_name in _KNOWN_CITIES
        if city_name != restaurant.city.lower() and city_name in addr_lower
    ]
    if mentioned_other_cities and restaurant.city.lower() not in addr_lower:
        raise TrustLedgerRejection(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "ADDRESS_MISMATCH",
            "Delivery address conflicts with the restaurant's delivery city.",
        )

    priced_lines: list[PricedCartLine] = []
    for item in cart.items:
        dish = item.dish
        if dish.restaurant_id != restaurant.id:
            raise TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "CART_VERSION_MISMATCH",
                "Cart item does not belong to the cart's restaurant.",
            )
        if dish.availability_status != "available":
            raise TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "DISH_UNAVAILABLE",
                f"Dish '{dish.id}' is not available (status={dish.availability_status}).",
            )
        if dish.price_paise != item.unit_price_paise_snapshot:
            raise TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "PRICE_CHANGED",
                f"Price changed for dish '{dish.id}'. Please refresh preview.",
            )

        safety_issues = _check_dietary_and_allergens(dish, profile)
        if safety_issues:
            first_msg = safety_issues[0]
            if "allergen_metadata_status" in first_msg:
                raise TrustLedgerRejection(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "ALLERGEN_METADATA_UNVERIFIED",
                    first_msg,
                )
            if "allergen" in first_msg.lower():
                raise TrustLedgerRejection(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "ALLERGEN_RESTRICTION_FAILED",
                    first_msg,
                )
            raise TrustLedgerRejection(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "DIETARY_RESTRICTION_FAILED",
                first_msg,
            )

        priced_lines.append(
            PricedCartLine(unit_price_paise=dish.price_paise, quantity=item.quantity)
        )

    pricing = calculate_cart_pricing(priced_lines)
    if pricing.estimated_total_paise != preview.total_paise:
        raise TrustLedgerRejection(
            status.HTTP_409_CONFLICT,
            "PRICE_CHANGED",
            "Server-calculated total differs from order preview. Please refresh preview.",
        )

    if profile.budget_paise is not None and pricing.estimated_total_paise > profile.budget_paise:
        raise TrustLedgerRejection(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "BUDGET_EXCEEDED",
            "Order total exceeds your saved profile budget.",
        )
    if explicit_budget_paise is not None and pricing.estimated_total_paise > explicit_budget_paise:
        raise TrustLedgerRejection(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "BUDGET_EXCEEDED",
            "Order total exceeds the specified transaction budget.",
        )

    return ValidatedTransactionContext(
        cart=cart,
        preview=preview,
        profile=profile,
        delivery_city=resolved_city,
        address_snapshot=resolved_address,
        pricing=pricing,
    )
