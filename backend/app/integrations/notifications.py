"""External notification channel adapters (Email via Resend, WhatsApp via Twilio)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.core.config import get_settings


class NotificationDeliveryError(RuntimeError):
    """Raised when an external notification channel fails or is unconfigured."""


@dataclass(frozen=True)
class DeliveryReceipt:
    channel: str
    provider: str
    external_id: str | None


class NotificationChannelAdapter(Protocol):
    def send(self, *, event_type: str, payload: dict[str, Any]) -> DeliveryReceipt: ...


class InAppOutboxAdapter:
    """In-app outbox persistence adapter (no external network call)."""

    def send(self, *, event_type: str, payload: dict[str, Any]) -> DeliveryReceipt:
        return DeliveryReceipt(channel="in_app_outbox", provider="internal", external_id=None)


class ResendEmailAdapter:
    """Resend transactional email REST adapter."""

    ENDPOINT = "https://api.resend.com/emails"

    def __init__(
        self, *, api_key: str, from_address: str, timeout_seconds: float = 10.0
    ) -> None:
        self.api_key = api_key
        self.from_address = from_address
        self.timeout_seconds = timeout_seconds

    def send(self, *, event_type: str, payload: dict[str, Any]) -> DeliveryReceipt:
        to_email = str(payload.get("to_email", "")).strip()
        if not self.api_key or not self.from_address:
            raise NotificationDeliveryError("Resend email credentials are not configured.")
        if not to_email:
            raise NotificationDeliveryError("Email notification payload missing 'to_email'.")

        subject = str(payload.get("subject") or f"Twiggy Genie: {event_type}")
        text_body = str(payload.get("body") or f"Order update: {event_type}")

        with httpx.Client(timeout=self.timeout_seconds) as client:
            resp = client.post(
                self.ENDPOINT,
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "from": self.from_address,
                    "to": [to_email],
                    "subject": subject,
                    "text": text_body,
                },
            )
        if resp.status_code >= 400:
            raise NotificationDeliveryError(f"Resend returned HTTP {resp.status_code}.")
        data = resp.json()
        return DeliveryReceipt(
            channel="email",
            provider="resend",
            external_id=str(data.get("id")) if data.get("id") else None,
        )


class TwilioWhatsAppAdapter:
    """Twilio Programmable Messaging WhatsApp adapter."""

    API_BASE = "https://api.twilio.com/2010-04-01"

    def __init__(
        self,
        *,
        account_sid: str,
        auth_token: str,
        from_number: str,
        timeout_seconds: float = 10.0,
    ) -> None:
        self.account_sid = account_sid
        self.auth_token = auth_token
        self.from_number = from_number
        self.timeout_seconds = timeout_seconds

    def send(self, *, event_type: str, payload: dict[str, Any]) -> DeliveryReceipt:
        to_number = str(payload.get("to_whatsapp", "")).strip()
        if not self.account_sid or not self.auth_token or not self.from_number:
            raise NotificationDeliveryError("Twilio WhatsApp credentials are not configured.")
        if not to_number:
            raise NotificationDeliveryError(
                "WhatsApp notification payload missing 'to_whatsapp'."
            )

        from_addr = (
            self.from_number
            if self.from_number.startswith("whatsapp:")
            else f"whatsapp:{self.from_number}"
        )
        to_addr = to_number if to_number.startswith("whatsapp:") else f"whatsapp:{to_number}"
        body = str(payload.get("body") or f"Twiggy Genie update: {event_type}")

        with httpx.Client(timeout=self.timeout_seconds) as client:
            resp = client.post(
                f"{self.API_BASE}/Accounts/{self.account_sid}/Messages.json",
                auth=(self.account_sid, self.auth_token),
                data={"From": from_addr, "To": to_addr, "Body": body},
            )
        if resp.status_code >= 400:
            raise NotificationDeliveryError(f"Twilio returned HTTP {resp.status_code}.")
        data = resp.json()
        return DeliveryReceipt(
            channel="whatsapp",
            provider="twilio",
            external_id=str(data.get("sid")) if data.get("sid") else None,
        )


def dispatch_outbox_notification(
    *, channel: str, event_type: str, payload: dict[str, Any]
) -> DeliveryReceipt:
    """Route an outbox notification to the configured channel adapter (fail-closed if unset)."""
    settings = get_settings()
    norm = channel.strip().lower()
    if norm == "in_app_outbox":
        return InAppOutboxAdapter().send(event_type=event_type, payload=payload)
    if norm == "email":
        if settings.email_provider.lower() != "resend":
            raise NotificationDeliveryError("Email provider is not enabled.")
        return ResendEmailAdapter(
            api_key=settings.resend_api_key.strip(),
            from_address=settings.email_from_address.strip(),
        ).send(event_type=event_type, payload=payload)
    if norm == "whatsapp":
        if settings.whatsapp_provider.lower() != "twilio":
            raise NotificationDeliveryError("WhatsApp provider is not enabled.")
        return TwilioWhatsAppAdapter(
            account_sid=settings.twilio_account_sid.strip(),
            auth_token=settings.twilio_auth_token.strip(),
            from_number=settings.twilio_whatsapp_from.strip(),
        ).send(event_type=event_type, payload=payload)
    raise NotificationDeliveryError(f"Unsupported notification channel: {channel}")
