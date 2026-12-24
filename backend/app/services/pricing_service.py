from __future__ import annotations

from dataclasses import dataclass

from app.schemas.cart import ChargeLineItem


@dataclass(frozen=True)
class PricedCartLine:
    unit_price_paise: int
    quantity: int

    @property
    def line_total_paise(self) -> int:
        return self.unit_price_paise * self.quantity


@dataclass(frozen=True)
class CartPricingResult:
    subtotal_paise: int
    charges: list[ChargeLineItem]
    charges_total_paise: int
    estimated_total_paise: int


def calculate_cart_pricing(lines: list[PricedCartLine]) -> CartPricingResult:
    """Compute deterministic integer-paise totals using only explicitly defined rules."""
    subtotal_paise = sum(line.line_total_paise for line in lines)

    # No delivery fee or tax rules are defined in Phase 05; represent transparently.
    charges = [
        ChargeLineItem(
            code="delivery_fee",
            label="Delivery fee",
            amount_paise=0,
            rule_status="not_defined",
            note="Delivery fee rules are not defined; 0 paise applied.",
        ),
        ChargeLineItem(
            code="taxes",
            label="Taxes",
            amount_paise=0,
            rule_status="not_defined",
            note="Tax rules are not defined; 0 paise applied.",
        ),
    ]
    charges_total_paise = sum(c.amount_paise for c in charges)
    estimated_total_paise = subtotal_paise + charges_total_paise

    return CartPricingResult(
        subtotal_paise=subtotal_paise,
        charges=charges,
        charges_total_paise=charges_total_paise,
        estimated_total_paise=estimated_total_paise,
    )
