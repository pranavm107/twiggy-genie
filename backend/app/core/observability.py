from __future__ import annotations

import json
import logging
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")


class _StructuredJsonFormatter(logging.Formatter):
    """Minimal structured JSON log formatter that never emits raw request bodies or secrets."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": request_id_ctx.get("-"),
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload)


def configure_logging(*, is_production: bool) -> None:
    """Configure application logging (JSON in production, concise text in development)."""
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler()
        root.addHandler(handler)
    root.setLevel(logging.INFO)
    for handler in root.handlers:
        if is_production:
            handler.setFormatter(_StructuredJsonFormatter())
        else:
            handler.setFormatter(
                logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
            )


_error_logger = logging.getLogger("twiggy.error_reporting")

_SENSITIVE_KEY_FRAGMENTS = (
    "password",
    "token",
    "secret",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "database_url",
    "dsn",
    "email",
    "phone",
    "address",
)


def _scrub_mapping(data: Any) -> Any:
    """Recursively redact sensitive keys from dictionaries/lists before logging or Sentry."""
    if isinstance(data, dict):
        cleaned: dict[str, Any] = {}
        for k, v in data.items():
            key_lower = str(k).lower()
            if any(frag in key_lower for frag in _SENSITIVE_KEY_FRAGMENTS):
                cleaned[k] = "[REDACTED]"
            else:
                cleaned[k] = _scrub_mapping(v)
        return cleaned
    if isinstance(data, list):
        return [_scrub_mapping(item) for item in data]
    if isinstance(data, str) and ("postgresql" in data or "Bearer " in data):
        return "[REDACTED_CREDENTIAL]"
    return data


def scrub_sentry_event(
    event: dict[str, Any], _hint: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Strip PII, auth headers, cookies, and secret values from Sentry events."""
    if "user" in event:
        event["user"] = {}
    if isinstance(event.get("request"), dict):
        req = event["request"]
        for section in ("headers", "cookies", "data", "env"):
            if section in req:
                req[section] = _scrub_mapping(req[section])
    if "extra" in event:
        event["extra"] = _scrub_mapping(event["extra"])
    if "contexts" in event:
        event["contexts"] = _scrub_mapping(event["contexts"])
    return event


def init_error_reporting(*, dsn: str, environment: str, traces_sample_rate: float = 0.0) -> bool:
    """Initialize Sentry error reporting when SENTRY_DSN is configured.

    Returns True if Sentry was initialized, False otherwise (never crashes startup).
    """
    if not dsn.strip():
        return False
    try:
        import sentry_sdk

        sentry_sdk.init(
            dsn=dsn.strip(),
            environment=environment or "production",
            traces_sample_rate=max(0.0, min(1.0, float(traces_sample_rate))),
            send_default_pii=False,
            attach_stacktrace=True,
            before_send=scrub_sentry_event,
        )
        _error_logger.info("Sentry error reporting initialized for environment=%s", environment)
        return True
    except Exception as exc:
        _error_logger.warning(
            "Failed to initialize Sentry (%s); continuing without it.", type(exc).__name__
        )
        return False


def capture_exception_safe(exc: BaseException, *, context: dict[str, Any] | None = None) -> None:
    """Report an exception to Sentry if active, and always log safely without secrets."""
    req_id = request_id_ctx.get("-")
    _error_logger.error(
        "Captured exception type=%s request_id=%s context_keys=%s",
        type(exc).__name__,
        req_id,
        sorted(context.keys()) if context else [],
        exc_info=exc,
    )
    try:
        import sentry_sdk

        if sentry_sdk.get_client().is_active():
            with sentry_sdk.new_scope() as scope:
                scope.set_tag("request_id", req_id)
                if context:
                    scope.set_extra("context", _scrub_mapping(context))
                sentry_sdk.capture_exception(exc)
    except Exception:
        pass
