# Transaction Authorization

## State Transitions

- `pending_primary` → `consumed` (when `amount_paise <= 200000` and primary confirmation succeeds)
- `pending_primary` → `pending_secondary` (when `amount_paise > 200000` and primary confirmation succeeds)
- `pending_secondary` → `consumed` (when secondary confirmation succeeds)
- `pending_primary | pending_secondary` → `revoked` (on cart mutation, profile mutation, or superseding authorization)
- `pending_primary | pending_secondary` → `expired` (when `expires_at <= now()`, 10-minute UTC TTL)

## Idempotency (`POST /api/v1/transactions/preview`)

- Optional `idempotency_key` is hashed with SHA-256 (`idempotency_key_hash`) and enforced by partial unique index `uq_tx_auth_user_idempotency_key` on `(user_id, idempotency_key_hash) WHERE idempotency_key_hash IS NOT NULL`.
- **Same user + same key + same payload (active)**: returns the existing pending authorization without creating a duplicate (`confirmation_token` is omitted on retry since raw tokens are never stored).
- **Idempotency token recovery**:
  - The original `201` authorization preview response contains the raw `confirmation_token`, while the server stores only its SHA-256 hash (`confirmation_token_hash`).
  - A same-key retry cannot recover the original raw token; clients must retain the original response securely in memory for the duration of the authorization.
  - If the confirmation token is lost, the client must issue a new `POST /api/v1/transactions/preview` request using a **new `idempotency_key`**. The new authorization safely supersedes and revokes the previous pending authorization (`SUPERSEDED_BY_NEW_AUTHORIZATION`), ensuring the previous authorization cannot remain executable while the client receives and retains the new `confirmation_token`.
- **Same user + same key + different payload**: returns `409 Conflict` (`IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_PAYLOAD`).
- **Terminal or expired authorization (`revoked`, `expired`, `consumed`)**: returns `409 Conflict` (`IDEMPOTENCY_KEY_ALREADY_USED` or `TRANSACTION_ALREADY_EXECUTED`). **A new `idempotency_key` is required** after an authorization expires, is revoked, or is consumed.

## Validation Response Semantics

- Active authorizations (`pending_primary` / `pending_secondary`, not expired) report `validation_results.is_currently_valid = true`.
- Terminal or expired authorizations (`revoked`, `expired`, `consumed`) report `is_currently_valid = false` with check booleans set to `null` (unavailable historical outcomes are never fabricated as `true`).

## Foreign-Key Deletion Semantics

- `transaction_authorizations.cart_id`, `transaction_authorizations.order_preview_id`, `trustledger_audit_events.authorization_id`, and `trustledger_audit_events.user_id` all use `ON DELETE RESTRICT` so parent deletion cannot destroy or mutate audit history.
