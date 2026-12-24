# Order Cancellation and Refunds

## Cancellation Policy (`POST /api/v1/orders/{order_id}/cancel`)

- **Permitted**: `confirmed` and `accepted` (before preparation starts), requiring a non-empty `reason`.
- **Rejected (`409 INVALID_STATE_TRANSITION`)**: `preparing`, `ready_for_pickup`, `out_for_delivery`, `delivered`, `rejected`, `cancelled`.
- Uses `SELECT ... FOR UPDATE` row locking on `orders` to serialize against concurrent restaurant acceptance/preparation transitions.

## Refund State (`orders.refund_status`)

- Tracked separately from `orders.status`: `not_applicable`, `pending`, `processing`, `completed`, `failed`.
- Customer cancellation or restaurant rejection sets `refund_status = 'pending'`.
- **Phase 07 tracks refund workflow state only**; no real payment gateway transfer or external refund is executed.
- **Admin-only refund endpoints** (`403` for customers, restaurant staff, and delivery partners):
  - `POST /api/v1/orders/{order_id}/refund/processing`: `pending` → `processing` (or retry `failed` → `processing`).
  - `POST /api/v1/orders/{order_id}/refund/complete`: `processing` → `completed`.
  - `POST /api/v1/orders/{order_id}/refund/fail`: `processing` → `failed` (requires non-empty `reason`).
- Every refund transition locks the `orders` row (`SELECT ... FOR UPDATE`), validates eligibility (`status IN ('cancelled', 'rejected')`), and atomically records an `OrderLifecycleEvent` + `NotificationOutbox` entry. Repeated identical transitions are idempotent.

