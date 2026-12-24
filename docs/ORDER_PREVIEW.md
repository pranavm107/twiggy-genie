# Order Preview

## Endpoint

- `POST /api/v1/cart/preview` (authenticated)

## Behavior

- Generates an **informational** `OrderPreview` row (`is_informational_only: true`, `expires_at` = +15 minutes UTC) bound to `cart_id`, `user_id`, `cart_version`, and `profile_version`.
- Does **not** create or execute an order (order confirmation/execution belongs to TrustLedger in Phase 06).
- Re-validates before generating:
  - Non-empty cart (`422` if empty).
  - Restaurant `operating_status == 'open'`.
  - Every dish `availability_status == 'available'`.
  - Live `dishes.price_paise == unit_price_paise_snapshot` (`409 STALE_OR_INVALID_CART` if price changed).
  - Saved user dietary and fail-closed allergen restrictions.
- Any subsequent cart mutation automatically marks existing `'valid'` previews as `'invalidated'`.

