# API Reference (Phases 01–04)

## Health

- `GET /` — Service status.
- `GET /health` — Health check (`{"status": "healthy", "service": "twiggy-genie-api"}`).

## Authentication & Profile (Phase 03)

- `POST /api/v1/auth/register` (public, rate-limited)
- `POST /api/v1/auth/login` (public, rate-limited)
- `POST /api/v1/auth/refresh` (public with refresh cookie/token, rate-limited)
- `POST /api/v1/auth/logout` (public/cookie)
- `GET /api/v1/auth/me` (authenticated)
- `POST /api/v1/auth/change-password` (authenticated, rate-limited)
- `PATCH /api/v1/users/me` (authenticated)
- `GET /api/v1/users/me/profile` (authenticated)
- `PUT /api/v1/users/me/profile` (authenticated)
- `GET /api/v1/users/{user_id}/profile` (authenticated, ownership enforced → `403` on cross-user)

## Discovery & Menu (Phase 04)

- `GET /api/v1/restaurants` (public)
- `GET /api/v1/restaurants/personalized` (authenticated)
- `GET /api/v1/restaurants/{restaurant_id}` (public)
- `GET /api/v1/restaurants/{restaurant_id}/menu` (public)
- `GET /api/v1/dishes` (public)
- `GET /api/v1/dishes/personalized` (authenticated)
- `GET /api/v1/dishes/{dish_id}` (public)

## Cart & Order Preview (Phase 05)

- `POST /api/v1/cart` (authenticated)
- `GET /api/v1/cart` (authenticated)
- `POST /api/v1/cart/items` (authenticated)
- `PATCH /api/v1/cart/items/{item_id}` (authenticated)
- `DELETE /api/v1/cart/items/{item_id}` (authenticated)
- `DELETE /api/v1/cart` (authenticated)
- `POST /api/v1/cart/preview` (authenticated)

## TrustLedger Transactions (Phase 06)

- `POST /api/v1/transactions/preview` (authenticated; supports `idempotency_key` scoped per user; requires a new key after `expired`/`revoked`/`consumed`)
- `POST /api/v1/transactions/{authorization_id}/approve` (authenticated, owner-only; records out-of-band human approval for primary or secondary stage and rotates/returns single-use token)
- `POST /api/v1/transactions/{authorization_id}/confirm` (authenticated)
- `POST /api/v1/transactions/{authorization_id}/confirm-secondary` (authenticated, required when `amount_paise > 200000`)
- `GET /api/v1/transactions/{authorization_id}` (authenticated, owner-only; `validation_results.is_currently_valid` reflects live state)

## Order Lifecycle, Tracking & SSE (Phase 07)

- `GET /api/v1/orders` (authenticated; customers see own orders, `admin` sees all orders; paginated, `status`/`date_from`/`date_to` filters)
- `GET /api/v1/orders/{order_id}` (authenticated customer, owner-only → `404` on cross-user, or `admin`)
- `POST /api/v1/orders/{order_id}/cancel` (authenticated customer, allowed in `confirmed` / `accepted`)
- `GET /api/v1/orders/{order_id}/stream` (authenticated customer SSE with positive-integer `Last-Event-ID` cursor validation)
- `POST /api/v1/orders/{order_id}/accept` (`restaurant_staff` active assignment or `admin`)
- `POST /api/v1/orders/{order_id}/reject` (`restaurant_staff` active assignment or `admin`)
- `POST /api/v1/orders/{order_id}/preparing` (`restaurant_staff` active assignment or `admin`)
- `POST /api/v1/orders/{order_id}/ready` (`restaurant_staff` active assignment or `admin`)
- `POST /api/v1/orders/{order_id}/delivery-assignment` (`admin` only; assigns a `delivery_partner`)
- `POST /api/v1/orders/{order_id}/delivery-assignment/accept` (assigned `delivery_partner` or `admin`)
- `POST /api/v1/orders/{order_id}/delivery-assignment/revoke` (`admin` only; requires `reason`)
- `POST /api/v1/orders/{order_id}/dispatch` (assigned `delivery_partner` or `admin`)
- `POST /api/v1/orders/{order_id}/deliver` (assigned `delivery_partner` or `admin`)
- `POST /api/v1/orders/{order_id}/refund/processing` (`admin` only; `pending`/`failed` → `processing`)
- `POST /api/v1/orders/{order_id}/refund/complete` (`admin` only; `processing` → `completed`)
- `POST /api/v1/orders/{order_id}/refund/fail` (`admin` only; `processing` → `failed`, requires `reason`)
- `POST /api/v1/orders/admin/restaurants/{restaurant_id}/staff` (`admin` only; assign/reactivate staff)
- `POST /api/v1/orders/admin/restaurants/{restaurant_id}/staff/{user_id}/revoke` (`admin` only; soft-revoke staff)

