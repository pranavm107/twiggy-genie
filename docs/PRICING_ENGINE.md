# Pricing Engine

## Rules & Guarantees

- **Integer paise**: All unit prices, snapshots, line totals, subtotals, charges, and estimated totals are stored and computed in integer paise (`1 INR = 100 paise`).
- **Server-authoritative prices**: Item prices are always read from `dishes.price_paise` in PostgreSQL; client-supplied prices or totals are rejected (`extra="forbid"`).
- **Explicit charge representation**:
  - `delivery_fee`: `0` paise (`rule_status: "not_defined"`).
  - `taxes`: `0` paise (`rule_status: "not_defined"`).
  - No delivery fees, taxes, or discounts are fabricated in Phase 05.
- **Stale price detection**: `cart_items.unit_price_paise_snapshot` records the price at add/update time. `GET /api/v1/cart` computes totals using live `dishes.price_paise` and sets `price_changed: true` / `has_stale_prices: true` whenever a dish price has changed.

