# Notification Outbox

## Transactional Outbox Pattern

- Every order lifecycle transition inserts a `NotificationOutbox` row (`status = 'pending'`, unique `idempotency_key = "order:{order_id}:{target_status}"`) inside the **same PostgreSQL transaction** as the order state change and `OrderLifecycleEvent`.
- `process_pending_notifications()` claims rows via `SELECT ... FOR UPDATE SKIP LOCKED`, increments `attempts`, applies bounded retries (`max_attempts = 3`) with backoff, and transitions to `delivered` or `failed`.
- Because no external email/SMS/push provider is configured in Phase 07, `channel = 'in_app_outbox'` records provider-neutral delivery state (`delivered` means processed by the in-app outbox mechanism, not external provider dispatch).

## Dedicated Worker & Crash Recovery

- **Entrypoint**: `python -m app.workers.notification_worker` (configured as the `worker` service in `docker-compose.yml`).
- **Least privilege**: Runs as the restricted `twiggy_app` role (`DATABASE_URL`); `MIGRATION_DATABASE_URL` is never provided to the worker container.
- **Crash recovery**: Rows claimed for processing record `locked_at`. Any row stuck in `processing` older than `OUTBOX_PROCESSING_TIMEOUT_SECONDS` (default `60`s) is automatically reclaimed by `process_pending_notifications()` on subsequent polls.
- **Graceful shutdown**: Handles `SIGTERM` and `SIGINT` to finish the active batch before exiting.
- **Local / deployment startup**: `docker compose up -d worker` or `cd backend && .venv/bin/python -m app.workers.notification_worker`.

