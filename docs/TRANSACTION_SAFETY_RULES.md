# Transaction Safety Rules

TrustLedger enforces six deterministic check categories before issuing an authorization and again before consuming it:

1. **Ownership**: Active user, active cart owned by user, valid `OrderPreview` owned by user.
2. **Dietary**: `veg`, `egg`, and `jain_friendly` preferences from `UserProfile`.
3. **Allergens (Fail-Closed)**: If `allergen_preferences` is non-empty, every item must have `allergen_metadata_status = 'verified_complete'` and an explicit `absent_verified` link for every restricted allergen.
4. **City & Address**: Non-empty `delivery_city` and `address_snapshot`; `delivery_city` must match `restaurant.city`, and `address_snapshot` must not conflict with another known city.
5. **Availability**: `restaurant.operating_status == 'open'` and `dish.availability_status == 'available'` (`unknown` fails closed).
6. **Budget & Pricing**: Server-recalculated integer-paise total must match `OrderPreview.total_paise` and must not exceed `profile.budget_paise` or explicit `budget_paise`.
