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

