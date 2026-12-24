# Order Lifecycle State Machine

Orders are created **exclusively** by TrustLedger (`_execute_order_atomically`) in state `confirmed`.

## Permitted Transitions

- `confirmed` → `accepted` (`restaurant_staff` assigned to `order.restaurant_id` or `admin`)
- `confirmed` → `rejected` (`restaurant_staff` assigned to `order.restaurant_id` or `admin`, requires `reason`)
- `confirmed` → `cancelled` (owning customer or `admin`, requires `reason`)
- `accepted` → `preparing` (`restaurant_staff` or `admin`)
- `accepted` → `cancelled` (owning customer or `admin`, requires `reason`)
- `preparing` → `ready_for_pickup` (`restaurant_staff` or `admin`)
- `ready_for_pickup` → `out_for_delivery` (assigned `delivery_partner` or explicit `admin` override)
- `out_for_delivery` → `delivered` (assigned `delivery_partner` or explicit `admin` override)

Terminal states (`delivered`, `rejected`, `cancelled`) allow no further transitions (`409 INVALID_STATE_TRANSITION`). Repeating an already-reached non-terminal/terminal target transition is idempotent and creates zero duplicate events.

## Delivery Assignment Lifecycle (`delivery_assignments`)

- **One active assignment per order**: Enforced via partial unique index `uq_delivery_assignments_one_active_per_order` on `order_id WHERE status IN ('assigned', 'accepted')`.
- **Assignment (`POST /api/v1/orders/{order_id}/delivery-assignment`)**: Admin-only (`403` for customers, restaurant staff, or delivery partners). Requires order in `ready_for_pickup` or `out_for_delivery`. Reassigning revokes the prior active assignment atomically (`status = 'revoked'`) before inserting the new `assigned` record.
- **Acceptance (`POST /api/v1/orders/{order_id}/delivery-assignment/accept`)**: Assigned `delivery_partner` (or `admin`) transitions `assigned` → `accepted`.
- **Revocation (`POST /api/v1/orders/{order_id}/delivery-assignment/revoke`)**: Admin-only; requires a non-empty `reason`. Revoked assignments preserve history and cannot authorize `dispatch` or `deliver` (`403 FORBIDDEN_DELIVERY_ACTOR`).
- **Completion**: Marking an order `delivered` transitions the active assignment to `completed`.

## Restaurant Staff Soft-Revocation

- `restaurant_staff_assignments` uses `is_active`, `revoked_at`, `revoked_by_user_id`, and `revocation_reason` instead of hard deletion.
- Admins manage assignments via `POST /api/v1/orders/admin/restaurants/{restaurant_id}/staff` and `POST /api/v1/orders/admin/restaurants/{restaurant_id}/staff/{user_id}/revoke`; inactive assignments fail authorization with `403`.

## Order History & Admin Access

- `GET /api/v1/orders`: Customers, restaurant staff, and delivery partners only see orders where `orders.user_id == current_user.id`. Authenticated `admin` users see all orders with pagination and `status`/`date_from`/`date_to` filters.

