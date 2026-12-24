# Data Ingestion Pipeline

## Overview

`backend/app/services/ingestion.py` validates and loads `restaurants.{json,csv}` and `dishes.{json,csv}` into PostgreSQL in bounded batches (`batch_size=250` by default) while recording an `import_batches` audit row.

## Validation & Normalization Rules

- **Restaurants**: Trims text fields, validates coordinate bounds (`lat` `[-90, 90]`, `lng` `[-180, 180]`), `rating` (`0.0–5.0`), `price_band` (`1–4`), and `is_open` boolean.
- **Dishes**: Trims text fields, validates `veg_type` (`veg | egg | nonveg`), `spice_level` (`0–5`), `price > 0` (converted to integer `price_paise = price * 100`), `prep_minutes > 0`, and `rating` (`0.0–5.0`).
- **Allergens**: Parses JSON lists or `;`-delimited CSV strings, normalizes to lowercase, and deduplicates. Empty lists set `allergen_metadata_status = 'unverified'`; non-empty lists set `'declared'` and create `dish_allergens` rows with `status = 'present_declared'`.
- **Referential integrity**: Dishes referencing an unknown `restaurant_id` are recorded as validation errors rather than aborting the batch.

## Duplicate & Update Policy

- **Within a source file**: The first valid record for an `id` is kept; duplicate `id`s are recorded in `import_batches.error_summary` and skipped.
- **Across repeated runs**:
  - Identical existing records are skipped as unchanged (`0` writes).
  - By default (`allow_updates=False`), existing records whose fields differ from the source are **not** silently overwritten; they are logged as conflicts in `error_summary`.
  - Pass `--allow-updates` only when intentional source updates should overwrite existing rows.

## Commands

```bash
cd backend

# Dry-run validation (rolls back catalog writes, logs dry_run batch)
.venv/bin/python -m app.services.ingestion --data-dir ../data --format json --dry-run

# Full JSON ingestion
.venv/bin/python -m app.services.ingestion --data-dir ../data --format json

# Repeat using CSV to verify parity / idempotency
.venv/bin/python -m app.services.ingestion --data-dir ../data --format csv
```

