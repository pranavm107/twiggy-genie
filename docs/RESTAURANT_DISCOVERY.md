# Restaurant Discovery

## Endpoints

- `GET /api/v1/restaurants` (public)
- `GET /api/v1/restaurants/personalized` (authenticated)
- `GET /api/v1/restaurants/{restaurant_id}` (public)

## Supported Filters

- `q`: Search restaurant name and city using PostgreSQL full-text search (`tsvector` + `plainto_tsquery`) and `pg_trgm` similarity.
- `city`: Case-insensitive exact city match (e.g., `Bengaluru`, `Mumbai`, `Delhi`, `Hyderabad`, `Pune`, `Chennai`).
- `cuisine`: Case-insensitive exact cuisine match.
- `operating_status`: `open`, `closed`, or `unknown`. Seeded records map `is_open=true` to `open` (111) and `is_open=false` to `closed` (9).
- `min_price_paise` / `max_price_paise`: Matches restaurants that have at least one dish within the given integer paise range.

## Operating Status & Data Limitations

- Operating hours (`open_hours`) are stored as provided (`10:00-23:00` or `18:00-02:00`); `operating_status` explicitly supports `unknown` when operating status cannot be determined.
- Restaurant `description` fields are treated as untrusted data and never interpreted as instructions.

