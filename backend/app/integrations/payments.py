"""Payment gateway adapters with integer-paise safety and HMAC webhook verification."""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.core.config import get_settings


class PaymentConfigurationError(RuntimeError):
    """Raised when a live payment operation is attempted without configured credentials."""


class PaymentSignatureError(ValueError):
    """Raised when a payment or webhook HMAC signature fails verification."""


@dataclass(frozen=True)
class PaymentOrderResult:
    provider: str
    provider_order_id: str
    amount_paise: int
    currency: str
    status: str


class PaymentGatewayProvider(Protocol):
    def create_order(
        self, *, amount_paise: int, currency: str, receipt: str
    ) -> PaymentOrderResult: ...

    def verify_checkout_signature(
        self, *, provider_order_id: str, provider_payment_id: str, signature: str
    ) -> bool: ...

    def verify_webhook_signature(self, *, raw_body: bytes, signature: str) -> bool: ...


class DisabledPaymentProvider:
    """Fail-closed payment adapter used when no payment gateway credentials are configured."""

    def create_order(
        self, *, amount_paise: int, currency: str, receipt: str
    ) -> PaymentOrderResult:
        raise PaymentConfigurationError("Payment gateway is not configured.")

    def verify_checkout_signature(
        self, *, provider_order_id: str, provider_payment_id: str, signature: str
    ) -> bool:
        return False

    def verify_webhook_signature(self, *, raw_body: bytes, signature: str) -> bool:
        return False


class RazorpayPaymentProvider:
    """Razorpay REST & HMAC-SHA256 verification adapter (integer paise only)."""

    API_BASE = "https://api.razorpay.com/v1"

    def __init__(
        self,
        *,
        key_id: str,
        key_secret: str,
        webhook_secret: str = "",
        timeout_seconds: float = 10.0,
    ) -> None:
        self.key_id = key_id
        self.key_secret = key_secret
        self.webhook_secret = webhook_secret
        self.timeout_seconds = timeout_seconds

    def create_order(
        self, *, amount_paise: int, currency: str = "INR", receipt: str = ""
    ) -> PaymentOrderResult:
        if not isinstance(amount_paise, int) or amount_paise <= 0:
            raise ValueError("amount_paise must be a positive integer.")
        if not self.key_id or not self.key_secret:
            raise PaymentConfigurationError("Razorpay API credentials are not configured.")

        payload: dict[str, Any] = {
            "amount": amount_paise,
            "currency": currency,
            "receipt": receipt[:40],
        }
        with httpx.Client(timeout=self.timeout_seconds) as client:
            resp = client.post(
                f"{self.API_BASE}/orders",
                auth=(self.key_id, self.key_secret),
                json=payload,
            )
        resp.raise_for_status()
        data = resp.json()
        return PaymentOrderResult(
            provider="razorpay",
            provider_order_id=str(data["id"]),
            amount_paise=int(data["amount"]),
            currency=str(data["currency"]),
            status=str(data.get("status", "created")),
        )

    def verify_checkout_signature(
        self, *, provider_order_id: str, provider_payment_id: str, signature: str
    ) -> bool:
        if not self.key_secret or not provider_order_id or not provider_payment_id or not signature:
            return False
        message = f"{provider_order_id}|{provider_payment_id}".encode()
        expected = hmac.new(
            self.key_secret.encode("utf-8"), message, hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(expected, signature)

    def verify_webhook_signature(self, *, raw_body: bytes, signature: str) -> bool:
        if not self.webhook_secret or not signature:
            return False
        expected = hmac.new(
            self.webhook_secret.encode("utf-8"), raw_body, hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(expected, signature)


def get_payment_provider() -> PaymentGatewayProvider:
    """Return configured PaymentGatewayProvider, failing closed when unconfigured."""
    settings = get_settings()
    if settings.payment_provider.lower() == "razorpay" and settings.razorpay_key_id.strip():
        return RazorpayPaymentProvider(
            key_id=settings.razorpay_key_id.strip(),
            key_secret=settings.razorpay_key_secret.strip(),
            webhook_secret=settings.razorpay_webhook_secret.strip(),
        )
    return DisabledPaymentProvider()
