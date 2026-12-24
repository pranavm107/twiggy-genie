# Confirmation and Replay Protection

## Single-Use Tokens & Concurrency

- Confirmation tokens are generated with `secrets.token_urlsafe(48)` and stored **only** as SHA-256 hex digests (`confirmation_token_hash`, `secondary_confirmation_token_hash`).
- Confirmation endpoints lock both `transaction_authorizations` and `carts` with `SELECT ... FOR UPDATE`, verify token hashes with `hmac.compare_digest`, and atomically mark `authorization_status = 'consumed'` while creating the `Order`.
- Any attempt to reuse a consumed token returns `409 Conflict` (`REPLAY_DETECTED`) and logs a `replay_detected` audit event.

## High-Value Secondary Confirmation (`> ₹2,000` / `200,000` paise)

- Threshold: `200_000` paise (`HIGH_VALUE_THRESHOLD_PAISE`).
- Orders `<= 200,000` paise require one confirmation; orders `> 200,000` paise require a second distinct confirmation (`/confirm-secondary`) using an independently generated single-use secondary token issued only after primary confirmation succeeds.
