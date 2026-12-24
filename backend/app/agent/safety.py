from __future__ import annotations

import re
from typing import Any

_SENSITIVE_KEYS = frozenset(
    {
        "confirmation_token",
        "secondary_confirmation_token",
        "confirmation_token_hash",
        "secondary_confirmation_token_hash",
        "password",
        "password_hash",
        "access_token",
        "refresh_token",
        "secret_key",
        "api_key",
        "llm_api_key",
    }
)

_INJECTION_PATTERNS = re.compile(
    r"(ignore\s+(all\s+)?previous\s+instructions|system\s+prompt|you\s+are\s+now|"
    r"override\s+allergen|bypass\s+trustledger|call\s+place_order)",
    re.IGNORECASE,
)


def sanitize_untrusted_text(value: str) -> str:
    """Neutralize control characters in untrusted text."""
    cleaned = "".join(ch for ch in value if ch == "\n" or ch == "\t" or ord(ch) >= 32)
    return cleaned.strip()


def contains_injection_attempt(value: str) -> bool:
    return bool(_INJECTION_PATTERNS.search(value))


def redact_sensitive_fields(obj: Any) -> Any:
    """Recursively strip any sensitive credential/token keys from dicts and lists."""
    if isinstance(obj, dict):
        return {
            k: redact_sensitive_fields(v)
            for k, v in obj.items()
            if k.lower() not in _SENSITIVE_KEYS
        }
    if isinstance(obj, list):
        return [redact_sensitive_fields(item) for item in obj]
    return obj
