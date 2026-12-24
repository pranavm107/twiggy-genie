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
- `POST /api/v1/transactions/{authorization_id}/confirm` (authenticated)
- `POST /api/v1/transactions/{authorization_id}/confirm-secondary` (authenticated, required when `amount_paise > 200000`)
- `GET /api/v1/transactions/{authorization_id}` (authenticated, owner-only; `validation_results.is_currently_valid` reflects live state)

