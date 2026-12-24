# Order Tracking and Server-Sent Events (SSE)

## Delivery Simulation

- Delivery estimates are **simulated** (`is_delivery_simulated = true`): `estimated_prep_minutes` (derived from `dishes.prep_minutes`, default `15`) + `15` minutes simulated travel time.
- No GPS tracking, live driver coordinates, or real delivery-partner integrations are claimed.
- Orders never auto-transition to `delivered` merely because `estimated_delivery_at` has elapsed.

## SSE Endpoint (`GET /api/v1/orders/{order_id}/stream`)

- Verifies authenticated customer (or `admin`) ownership before opening the stream (`404` on missing/unauthorized order).
- Uses short-lived per-poll database sessions (`SessionLocal()`) over `order_lifecycle_events` (`ORDER BY id ASC`) so no transaction is held open across the stream lifetime.
- **Cursor validation**: `Last-Event-ID` must be a positive integer (`>= 1`); non-integer, `0`, or negative values return `HTTP 422`.
- **Connection policy**: Controlled by `SSE_MAX_DURATION_SECONDS` (default `300`s) and `SSE_POLL_INTERVAL_SECONDS` (default `1.0`s), checking `request.is_disconnected()` each poll and emitting `: heartbeat` comments between polls. Behind a reverse proxy (e.g. Nginx/Cloudflare), configure proxy read timeout `>= SSE_MAX_DURATION_SECONDS` and disable buffering (`X-Accel-Buffering: no`); clients reconnect seamlessly with `Last-Event-ID`.

