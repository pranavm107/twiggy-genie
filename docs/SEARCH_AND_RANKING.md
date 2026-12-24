# Search and Ranking

## PostgreSQL Search Architecture

- **Full-Text Search**: Generated `TSVECTOR` columns (`search_vector`) indexed with GIN on `restaurants` (`name || ' ' || city`) and `dishes` (`name`), queried with `plainto_tsquery('simple', :q)` and `ts_rank_cd`.
- **Trigram Partial Matching**: `pg_trgm` GIN indexes (`gin_trgm_ops`) on `restaurants.name` and `dishes.name`, queried with `similarity(name, :q) >= 0.2` and parameterized `ILIKE`.

## Deterministic Ranking

- Safety filtering (`veg_type`, `jain_friendly`, `exclude_allergens`) always executes in the SQL `WHERE` clause **before** ranking.
- **Restaurants (`sort_by=relevance`)**: text relevance (`ts_rank_cd + similarity`) → `operating_status` (`open` > `unknown` > `closed`) → `rating DESC` → `id ASC` tie-breaker.
- **Dishes (`sort_by=relevance`)**: text relevance → `availability_status` (`available` > `unknown` > `unavailable`) → `rating DESC` → `price_paise ASC` → `id ASC` tie-breaker.

## Pagination

- Bounded `page >= 1`, `1 <= page_size <= 100` (default `20`), returning `total_items` and `total_pages`.
- Empty search results return `HTTP 200` with `items: []` and `total_items: 0`.

