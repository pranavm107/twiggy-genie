# Menu Engine

## Endpoints

- `GET /api/v1/restaurants/{restaurant_id}/menu` (public)
- `GET /api/v1/dishes` (public)
- `GET /api/v1/dishes/personalized` (authenticated)
- `GET /api/v1/dishes/{dish_id}` (public)

## Categories & Availability

- **Categories**: The source dataset does not supply menu categories; therefore, menu responses group dishes under `category: "unknown"` rather than inventing categories.
- **Dish availability**: The source dataset does not supply real-time dish availability; therefore, seeded dishes report `availability_status: "unknown"` (`available` and `unavailable` are supported for future operational updates).

## Dietary Classifications

- `veg_type`: `veg`, `egg`, `nonveg`, or `unknown`.
  - `veg` never includes `egg` dishes.
  - `egg` is never treated as `veg`.
  - `jain_friendly` is filtered strictly by the `jain_friendly` boolean, never inferred from `veg_type`.

