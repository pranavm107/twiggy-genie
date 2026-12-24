# Allergen Safety (Fail-Closed Enforcement)

## Verification States

- `dishes.allergen_metadata_status`:
  - `verified_complete`: Complete allergen audit performed (`allergen_verification_source` and `allergen_verified_at` recorded).
  - `partial`: Source declared one or more allergens (`DishAllergen.status = 'present_declared'`), but the full allergen profile is not verified complete.
  - `unverified`: Source provided an empty allergen list (`[]`) or no verification data. Empty lists are **never** treated as allergen-free.
- `dish_allergens.status`: `present_declared`, `present_verified`, `absent_verified`, `unknown`.

## Fail-Closed Enforcement Rules

1. When no allergen restrictions are active, ordinary discovery proceeds and `allergen_safety.is_safe_for_restrictions` is `null` with an explicit status note.
2. When an allergen restriction is active (via `exclude_allergens` or an authenticated user's `allergen_preferences`), a dish is eligible **only** if:
   - `dishes.allergen_metadata_status = 'verified_complete'`, AND
   - No `dish_allergens` row for any restricted allergen has a status other than `'absent_verified'`.
3. In personalized endpoints (`/api/v1/dishes/personalized`), the user's saved `allergen_preferences` are always unioned with request parameters and cannot be weakened.

