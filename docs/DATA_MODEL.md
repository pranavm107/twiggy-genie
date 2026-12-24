# Data Model & PostgreSQL Schema

## Design Principles

- **PostgreSQL 16** with timezone-aware UTC timestamps (`TIMESTAMPTZ`) and `timezone=UTC` session configuration.
- **Integer paise** (`price_paise INTEGER`) for all monetary amounts—no floating-point currency storage.
- **Source ID preservation**: `restaurants.id` (`R001`–`R120`) and `dishes.id` (`D0001`–`D3000`) are preserved as primary keys.
- **Explicit allergen uncertainty**: `dishes.allergen_metadata_status` distinguishes `'declared'`, `'unverified'`, and `'verified_free'`. Missing allergen lists are stored as `'unverified'`, never `'verified_free'`.

## Tables & Relationships

1. **`import_batches`**: Audit log for each ingestion run (`source_format`, `source_dir`, `status`, `dry_run`, row counters, `error_summary` JSONB, `started_at`, `completed_at`).
2. **`cuisines`**: Normalized cuisine lookup (`id` PK, `name` UNIQUE, `slug` UNIQUE, `created_at`).
3. **`restaurants`**:
   - PK: `id` (`VARCHAR(16)`)
   - FK: `cuisine_id` → `cuisines.id` (`ON DELETE RESTRICT`), `import_batch_id` → `import_batches.id` (`ON DELETE SET NULL`)
   - Checks: `lat` in `[-90, 90]`, `lng` in `[-180, 180]`, `rating` in `[0.0, 5.0]`, `price_band` in `[1, 4]`
4. **`dishes`**:
   - PK: `id` (`VARCHAR(16)`)
   - FK: `restaurant_id` → `restaurants.id` (`ON DELETE CASCADE`), `import_batch_id` → `import_batches.id` (`ON DELETE SET NULL`)
   - Checks: `veg_type IN ('veg', 'egg', 'nonveg')`, `spice_level` in `[0, 5]`, `price_paise > 0`, `prep_minutes > 0`, `rating` in `[0.0, 5.0]`, `allergen_metadata_status IN ('declared', 'unverified', 'verified_free')`
5. **`allergens`**: Normalized allergen master (`id` PK, `code` UNIQUE, `display_name`, `created_at`).
6. **`dish_allergens`**:
   - Composite PK: (`dish_id`, `allergen_id`)
   - FKs: `dish_id` → `dishes.id` (`ON DELETE CASCADE`), `allergen_id` → `allergens.id` (`ON DELETE RESTRICT`)
   - Check: `status IN ('present_declared', 'present_verified', 'absent_verified', 'unknown')`

## Indexes

- `restaurants`: `city`, `cuisine_id`, `(city, cuisine_id, is_open)`, `rating DESC`, and `GIN (name gin_trgm_ops)` (via `pg_trgm`) for fuzzy restaurant name search.
- `dishes`: `restaurant_id`, `veg_type`, `jain_friendly`, `price_paise`, `allergen_metadata_status`, `(restaurant_id, veg_type, price_paise)`, and `GIN (name gin_trgm_ops)` for fuzzy dish name search.
- `dish_allergens`: `(allergen_id, dish_id)` for reverse allergen exclusion queries.

## Migrations

Alembic is configured in `backend/alembic.ini` and `backend/migrations/`.

```bash
cd backend
.venv/bin/alembic upgrade head
.venv/bin/alembic current
```

Initial revision: `30621cb2c492` (`initial catalog schema`).

