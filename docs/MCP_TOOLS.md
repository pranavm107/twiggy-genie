# MCP Official Commerce Tools Reference

The Twiggy Genie MCP server exposes **eight** official tools with strict Pydantic input schemas (`extra="forbid"`).

1. **`search_restaurants`**
   - Searches restaurants by `q`, `city`, `cuisine`, `operating_status`, `min_price_paise`, `max_price_paise`, `sort_by`, `sort_order`, `page`, `page_size`.
   - Set `use_profile=true` (requires Bearer JWT) to apply the user's saved dietary and fail-closed allergen profile.
2. **`get_menu`**
   - Retrieves paginated, category-grouped dishes for `restaurant_id` with `veg_type`, `jain_friendly`, `min_price_paise`, `max_price_paise`, and `exclude_allergens` (fail-closed on `partial`/`unverified` metadata).
3. **`add_to_cart`** *(auth required)*
   - Adds `dish_id` with `quantity` (`1..20`) and optional `expected_version`. Enforces server-side pricing, single-restaurant cart scope, availability, dietary, and allergen checks.
4. **`view_cart`** *(auth required)*
   - Returns the authenticated user's active cart, items, server-side `subtotal_paise`, and `cart_version`.
5. **`preview_order`** *(auth required)*
   - Runs `generate_order_preview` + `create_transaction_authorization(..., initiated_via="mcp")`. Returns `order_preview` and a **non-executable** `MCPTransactionAuthorizationSummary` (`confirmation_token` redacted, `human_approval_required=true`, `approval_endpoint`).
6. **`place_order`** *(auth required)*
   - Executes an authorized transaction via TrustLedger using `authorization_id` and the `confirmation_token` (plus `secondary_confirmation_token` for orders > ₹2,000 / `200000` paise) obtained from out-of-band human approval (`POST /api/v1/transactions/{authorization_id}/approve`).
   - Rejects missing human approval (`CONFIRMATION_REQUIRED`), `confirmed=true`, or AI-inferred confirmation.
7. **`track_order`** *(auth required)*
   - Returns persisted `OrderDetailResponse` (`status`, `refund_status`, items, simulated ETA, `events`). Cross-user access returns `RESOURCE_NOT_FOUND`.
8. **`cancel_order`** *(auth required)*
   - Cancels an order in `confirmed` or `accepted` with a mandatory `reason`, setting `refund_status='pending'` (workflow state only; no payment gateway transfer is claimed).

## Error Codes

`AUTHENTICATION_REQUIRED`, `INVALID_CREDENTIALS`, `RESOURCE_NOT_FOUND`, `RESOURCE_FORBIDDEN`, `INVALID_ARGUMENT`, `CART_VALIDATION_FAILED`, `RESTAURANT_UNAVAILABLE`, `DISH_UNAVAILABLE`, `DIETARY_RESTRICTION_FAILED`, `ALLERGEN_VALIDATION_FAILED`, `PREVIEW_EXPIRED`, `STALE_CART`, `PRICE_CHANGED`, `CONFIRMATION_REQUIRED`, `SECONDARY_CONFIRMATION_REQUIRED`, `CONFIRMATION_REPLAYED`, `INVALID_ORDER_STATE`, `RATE_LIMITED`, `INTERNAL_ERROR`.

