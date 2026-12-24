# TrustLedger Architecture

TrustLedger is Twiggy Genie's deterministic transaction authorization and order execution engine (`app/services/trustledger_service.py`, `app/services/transaction_authorization_service.py`, `app/repositories/transaction_repo.py`).

## Core Guarantee

No `Order` row can be created unless:
1. An authenticated user holds a valid `OrderPreview` for their active cart.
2. All deterministic safety rules pass at authorization preview time (`POST /api/v1/transactions/preview`).
3. The user completes explicit single-use confirmation (`POST /api/v1/transactions/{authorization_id}/confirm`, plus `/confirm-secondary` when `amount_paise > 200000`).
4. All safety invariants are re-verified inside the same PostgreSQL transaction (`SELECT ... FOR UPDATE` on `transaction_authorizations` and `carts`) that consumes the authorization and inserts `orders` + `order_items`.
5. Runtime database queries execute as the least-privilege non-superuser role `twiggy_app`, while Alembic migrations run via `MIGRATION_DATABASE_URL`.
6. Once TrustLedger creates the initial `confirmed` `Order`, Phase 07's centralized lifecycle service manages all subsequent state transitions (`accepted` → `preparing` → `ready_for_pickup` → `out_for_delivery` → `delivered`, or `rejected` / `cancelled`) with order-level `delivery_assignments`, admin-only `refund_status` workflow transitions, append-only `order_lifecycle_events`, and `notification_outbox` persistence processed by the dedicated `worker` service.
