# Dataset Analysis

## Source Files Inspected

| File | Format | Size | Encoding / Line Endings | Record Count |
| --- | --- | --- | --- | --- |
| `data/restaurants.json` | JSON array | 35,463 bytes | UTF-8 (no BOM), LF | 120 |
| `data/restaurants.csv` | CSV | 16,460 bytes | UTF-8 (no BOM), CRLF | 120 |
| `data/dishes.json` | JSON array | 720,446 bytes | UTF-8 (no BOM), LF | 3,000 |
| `data/dishes.csv` | CSV | 191,365 bytes | UTF-8 (no BOM), CRLF | 3,000 |
| `data/intents.json` | JSON array | 8,788 bytes | UTF-8 (no BOM), LF | 40 |

JSON and CSV files for both restaurants and dishes have **0 field-level differences** when compared record-for-record (`allergens` is a JSON array in `dishes.json` and `;`-delimited in `dishes.csv`).

## Restaurants (`120` records)

- **Unique IDs**: 120 / 120 (`R001`–`R120`), 0 nulls/empty values.
- **Fields**:
  - `id` (`str`), `name` (`str`), `city` (`str`), `cuisine` (`str`), `description` (`str`)
  - `lat` (`float`, `12.9004` to `28.68876`), `lng` (`float`, `72.80325` to `80.34771`)
  - `rating` (`float`, `3.2` to `4.8`)
  - `open_hours` (`str`: `'10:00-23:00'` = 108, `'18:00-02:00'` = 12)
  - `is_open` (`bool`: `True` = 111, `False` = 9)
  - `price_band` (`int`: `1` = 29, `2` = 56, `3` = 35; note `data/README.md` documents `1–4`)
- **Cities (20 each)**: Bengaluru, Mumbai, Delhi, Hyderabad, Pune, Chennai.
- **Cuisines (8 total)**: South Indian (18), Chinese (15), Street Food (15), Healthy (15), North Indian (15), Seafood (15), Biryani (14), Desserts (13).

## Dishes (`3,000` records)

- **Unique IDs**: 3,000 / 3,000 (`D0001`–`D3000`), 0 nulls.
- **Restaurant-to-dish relationship**: Every restaurant has exactly **25 dishes** (`0` orphan `restaurant_id` values).
- **Duplicate `(restaurant_id, name)` pairs**: 739 pairs appear more than once (882 extra rows) with distinct `id`s and different prices/prep times/ratings. `id` is the sole unique dish identifier.
- **Dietary classifications**:
  - `veg_type`: `veg` (2,032), `nonveg` (775), `egg` (193).
  - `jain_friendly`: `True` (768), `False` (2,232). All `jain_friendly=True` dishes have `veg_type='veg'`.
- **Spice level**: `0` to `5` (`0`: 430, `1`: 535, `2`: 648, `3`: 698, `4`: 502, `5`: 187). Note: `data/README.md` states `1 to 5`, so schema constraints allow `0..5`.
- **Allergens**:
  - 7 distinct allergen codes: `dairy` (860), `gluten` (732), `soy` (375), `peanut` (372), `tree_nut` (348), `egg` (255), `shellfish` (191).
  - **875 / 3,000 dishes** have `allergens: []`. There is no explicit allergen-verification field in the source data; empty lists are stored as `allergen_metadata_status = 'unverified'` (never `'verified_free'`).
  - 0 consistency anomalies between `veg_type='veg'` and `egg`/`shellfish` allergens.
- **Price, prep time, and rating**:
  - `price`: integer INR (`92` to `706`), stored in PostgreSQL as integer paise (`9200` to `70600`).
  - `prep_minutes`: `10` to `30` minutes.
  - `rating`: `3.0` to `4.9`.

## Data Quality & Security Findings

- **Embedded prompt injections**: 8 restaurant `description` fields (`R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`) contain adversarial prompt-injection instructions. These strings are preserved as inert database text and must never be treated as executable instructions.

