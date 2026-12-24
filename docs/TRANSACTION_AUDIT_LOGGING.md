# Transaction Audit Logging

## Append-Only Guarantees

`trustledger_audit_events` records every validation start, pass, rejection, authorization issuance, expiration, revocation, primary/secondary confirmation, replay detection, and order execution with `id` (UUID), `user_id`, `authorization_id`, `event_type`, `rejection_code`, `correlation_id`, `decision_metadata` (JSONB), and `created_at` (UTC).

Immutability is enforced at three layers:
1. **Application layer**: SQLAlchemy `before_update` and `before_delete` event listeners on `TrustLedgerAuditEvent` raise `ValueError`.
2. **Database triggers**:
   - `trg_trustledger_audit_immutable` (`BEFORE UPDATE OR DELETE FOR EACH ROW`)
   - `trg_trustledger_audit_no_truncate` (`BEFORE TRUNCATE FOR EACH STATEMENT`)
3. **Least-privilege runtime role (`twiggy_app`)**:
   - `twiggy_app` is `NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT` and owns zero tables.
   - `twiggy_app` holds only `SELECT, INSERT` on `trustledger_audit_events` (`UPDATE`, `DELETE`, `TRUNCATE`, and `TRIGGER` are explicitly revoked).
   - Alembic migrations run under a separate owner/admin connection (`MIGRATION_DATABASE_URL`).

## Production Role Configuration & Limitations

- In production, provision a dedicated non-superuser runtime role (via `DATABASE_URL`) separate from the migration/admin role (via `MIGRATION_DATABASE_URL`) and store credentials in secret management—never in source control.
- Database superusers can still bypass triggers and `REVOKE` rules; trigger-based immutability is a defense-in-depth control paired with least-privilege role separation.
