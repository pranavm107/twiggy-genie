# MCP Authentication & Security Model

## Per-Request Bearer JWT Verification

- Because the MCP server runs in **stateless HTTP** mode, authentication is evaluated on every request in `backend/app/mcp/auth.py`.
- Clients pass `Authorization: Bearer <access_token>` obtained from `POST /api/v1/auth/login` or `POST /api/v1/auth/register`.
- `authenticate_mcp_user()` delegates to `app.core.security.decode_access_token()` and verifies:
  1. Valid HS256 signature and unexpired `exp` claim.
  2. Active user record (`users.status == 'active'`).
  3. Matching `token_version` (password changes revoke older tokens immediately).
- Missing tokens fail with `AUTHENTICATION_REQUIRED`; malformed, expired, invalid, or revoked tokens fail with `INVALID_CREDENTIALS`.
- Tool inputs reject unexpected fields (`extra="forbid"`), preventing `user_id`, `price_paise`, or `confirmed=true` spoofing.

## TrustLedger Confirmation & Human-Approval Boundary

- `preview_order` creates a `TransactionAuthorization` marked `initiated_via="mcp"` and **redacts** `confirmation_token` and `secondary_confirmation_token` from the MCP response. It returns only a non-executable approval reference (`approval_endpoint = "/api/v1/transactions/{authorization_id}/approve"`).
- **Out-of-Band Human Approval**: The authenticated human user must explicitly approve the exact transaction via `POST /api/v1/transactions/{authorization_id}/approve` (a REST endpoint outside the MCP tool surface). That endpoint locks the authorization, revalidates cart, profile, price, safety, and expiry, records `human_approved_at` (or `human_secondary_approved_at` for orders > ₹2,000), rotates the single-use confirmation token, and logs `"human_approval_recorded"` in `trustledger_audit_events`.
- `confirm_primary_authorization()` and `confirm_secondary_authorization()` reject any `initiated_via="mcp"` authorization that lacks `human_approved_at` / `human_secondary_approved_at` (`HUMAN_APPROVAL_REQUIRED`).
- **Fail-Closed External Client Limitation**: External MCP clients that cannot present an out-of-band authenticated REST approval flow (e.g., standalone headless LLM clients with no user UI) cannot execute `place_order` and will fail closed with `CONFIRMATION_REQUIRED`.

