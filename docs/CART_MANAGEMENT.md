# Cart Management

## Endpoints (All Authenticated)

- `POST /api/v1/cart` — Get or create the caller's single active cart.
- `GET /api/v1/cart` — Retrieve active cart with live prices and stale-price indicators.
- `POST /api/v1/cart/items` — Add a dish (`quantity` `1..20`) after availability, dietary, and fail-closed allergen checks.
- `PATCH /api/v1/cart/items/{item_id}` — Update item quantity (`1..20`) with optional `expected_version`.
- `DELETE /api/v1/cart/items/{item_id}` — Remove an item from the caller's cart.
- `DELETE /api/v1/cart` — Clear all items and reset restaurant scope.

## Invariants & Concurrency

- **One active cart per user**: Enforced by partial unique index `uq_carts_one_active_per_user` on `carts(user_id) WHERE status = 'active'`.
- **Single-restaurant scope**: Adding an item from another restaurant returns `409 Conflict` until the cart is cleared.
- **Row-level locking & versioning**: Every mutation acquires `SELECT ... FOR UPDATE` on `carts`, increments `cart_version`, and invalidates prior `'valid'` `order_previews`. Callers may pass `expected_version` to detect concurrent edits (`409 Conflict`).
- **Availability & safety**: `restaurant.operating_status` must be `'open'` and `dish.availability_status` must be `'available'` (`unknown` is rejected with `409 Conflict`).

