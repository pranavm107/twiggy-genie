"""Tests for external integration adapters (Maps, Payments, Email, WhatsApp, Monitoring)."""

from __future__ import annotations

import hashlib
import hmac
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.api.v1.webhooks import reset_webhook_idempotency_cache
from app.core.observability import (
    capture_exception_safe,
    init_error_reporting,
    scrub_sentry_event,
)
from app.integrations.maps import GoogleMapsDistanceProvider, SimulatedMapsProvider
from app.integrations.notifications import (
    NotificationDeliveryError,
    ResendEmailAdapter,
    TwilioWhatsAppAdapter,
    dispatch_outbox_notification,
)
from app.integrations.payments import (
    DisabledPaymentProvider,
    PaymentConfigurationError,
    RazorpayPaymentProvider,
)
from app.main import app


def test_maps_provider_simulated_and_google_with_fallback() -> None:
    sim = SimulatedMapsProvider()
    res = sim.estimate_travel(origin="A", destination="B")
    assert res.travel_minutes == 15
    assert res.source == "simulated"

    # Mocked Google Maps success
    ok_resp = MagicMock()
    ok_resp.json.return_value = {
        "rows": [
            {
                "elements": [
                    {"status": "OK", "duration": {"value": 1320}, "distance": {"value": 5400}}
                ]
            }
        ]
    }
    ok_resp.raise_for_status = MagicMock()
    with patch("app.integrations.maps.httpx.Client") as mock_client:
        mock_client.return_value.__enter__.return_value.get.return_value = ok_resp
        provider = GoogleMapsDistanceProvider(api_key="test-key")
        live = provider.estimate_travel(origin="Indiranagar", destination="Koramangala")
    assert live.travel_minutes == 22
    assert live.distance_meters == 5400
    assert live.source == "google_maps"

    # Fallback on network error
    with patch("app.integrations.maps.httpx.Client", side_effect=RuntimeError("network down")):
        fb = GoogleMapsDistanceProvider(api_key="test-key").estimate_travel(
            origin="A", destination="B"
        )
    assert fb.travel_minutes == 15
    assert fb.source == "simulated"


def test_payment_provider_integer_paise_and_hmac_verification() -> None:
    disabled = DisabledPaymentProvider()
    with pytest.raises(PaymentConfigurationError):
        disabled.create_order(amount_paise=10000, currency="INR", receipt="rcpt_1")
    assert disabled.verify_webhook_signature(raw_body=b"{}", signature="abc") is False

    rz = RazorpayPaymentProvider(
        key_id="rzp_test_123",
        key_secret="secret_key_xyz",
        webhook_secret="whsec_123",
    )
    with pytest.raises(ValueError, match="positive integer"):
        rz.create_order(amount_paise=0)

    # Checkout signature verification
    sig = hmac.new(b"secret_key_xyz", b"order_1|pay_1", hashlib.sha256).hexdigest()
    assert rz.verify_checkout_signature(
        provider_order_id="order_1", provider_payment_id="pay_1", signature=sig
    ) is True
    assert rz.verify_checkout_signature(
        provider_order_id="order_1", provider_payment_id="pay_1", signature="tampered"
    ) is False


def test_razorpay_webhook_authentication_and_idempotency(monkeypatch: pytest.MonkeyPatch) -> None:
    reset_webhook_idempotency_cache()
    client = TestClient(app)

    # 1. Fail-closed when unconfigured
    resp_unconfigured = client.post(
        "/api/v1/webhooks/payments/razorpay", json={"event": "payment.captured"}
    )
    assert resp_unconfigured.status_code == 503

    # 2. Configure test webhook secret via Settings patch
    fake_settings = SimpleNamespace(
        payment_provider="razorpay",
        razorpay_key_id="rzp_test_1",
        razorpay_key_secret="ksec_1",
        razorpay_webhook_secret="whsec_test_secret",
    )
    monkeypatch.setattr("app.api.v1.webhooks.get_settings", lambda: fake_settings)
    monkeypatch.setattr("app.integrations.payments.get_settings", lambda: fake_settings)

    body = json.dumps({"event": "payment.captured", "payload": {"amount": 25000}}).encode("utf-8")
    valid_sig = hmac.new(b"whsec_test_secret", body, hashlib.sha256).hexdigest()

    # Invalid signature -> 401
    resp_bad = client.post(
        "/api/v1/webhooks/payments/razorpay",
        content=body,
        headers={"X-Razorpay-Signature": "wrong", "X-Razorpay-Event-Id": "evt_1"},
    )
    assert resp_bad.status_code == 401

    # Valid signature -> 202 accepted
    resp_ok = client.post(
        "/api/v1/webhooks/payments/razorpay",
        content=body,
        headers={"X-Razorpay-Signature": valid_sig, "X-Razorpay-Event-Id": "evt_1"},
    )
    assert resp_ok.status_code == 202
    assert resp_ok.json()["status"] == "accepted"

    # Duplicate event id -> 202 duplicate_ignored
    resp_dup = client.post(
        "/api/v1/webhooks/payments/razorpay",
        content=body,
        headers={"X-Razorpay-Signature": valid_sig, "X-Razorpay-Event-Id": "evt_1"},
    )
    assert resp_dup.status_code == 202
    assert resp_dup.json()["status"] == "duplicate_ignored"


def test_notification_adapters_email_and_whatsapp() -> None:
    # Unconfigured channels fail closed
    with pytest.raises(NotificationDeliveryError):
        dispatch_outbox_notification(channel="email", event_type="order_confirmed", payload={})
    with pytest.raises(NotificationDeliveryError):
        dispatch_outbox_notification(channel="whatsapp", event_type="order_confirmed", payload={})

    # In-app outbox succeeds
    receipt = dispatch_outbox_notification(
        channel="in_app_outbox", event_type="order_confirmed", payload={"order_id": "123"}
    )
    assert receipt.channel == "in_app_outbox"

    # Mocked Resend email
    ok_email = MagicMock(status_code=200)
    ok_email.json.return_value = {"id": "email_123"}
    with patch("app.integrations.notifications.httpx.Client") as mock_client:
        mock_client.return_value.__enter__.return_value.post.return_value = ok_email
        em_receipt = ResendEmailAdapter(
            api_key="re_test", from_address="orders@twiggygenie.com"
        ).send(event_type="order_confirmed", payload={"to_email": "user@example.com"})
    assert em_receipt.provider == "resend"
    assert em_receipt.external_id == "email_123"

    # Mocked Twilio WhatsApp
    ok_wa = MagicMock(status_code=201)
    ok_wa.json.return_value = {"sid": "SM123"}
    with patch("app.integrations.notifications.httpx.Client") as mock_client:
        mock_client.return_value.__enter__.return_value.post.return_value = ok_wa
        wa_receipt = TwilioWhatsAppAdapter(
            account_sid="AC123", auth_token="tok", from_number="+14155238886"
        ).send(event_type="order_confirmed", payload={"to_whatsapp": "+919999999999"})
    assert wa_receipt.provider == "twilio"
    assert wa_receipt.external_id == "SM123"


def test_error_reporting_safe_when_unconfigured() -> None:
    assert init_error_reporting(dsn="", environment="development") is False
    capture_exception_safe(ValueError("test safe capture"), context={"order_id": "ord_1"})


def test_sentry_init_scrubbing_and_mocked_capture() -> None:
    # 1. Invalid DSN never crashes startup
    with patch("sentry_sdk.init", side_effect=RuntimeError("bad dsn")):
        assert init_error_reporting(dsn="https://bad@dsn/1", environment="production") is False

    # 2. Valid DSN initializes with send_default_pii=False and before_send scrubber
    with patch("sentry_sdk.init") as mock_init:
        ok = init_error_reporting(
            dsn="https://public@o1.ingest.sentry.io/1",
            environment="production",
            traces_sample_rate=0.0,
        )
    assert ok is True
    assert mock_init.call_args.kwargs["send_default_pii"] is False
    assert mock_init.call_args.kwargs["environment"] == "production"
    assert mock_init.call_args.kwargs["before_send"] is scrub_sentry_event

    # 3. Scrubber strips Authorization, Cookie, passwords, tokens, DB URLs, and user PII
    dirty_event = {
        "user": {"email": "customer@example.com", "ip_address": "1.2.3.4"},
        "request": {
            "headers": {"Authorization": "Bearer secret-jwt", "X-Request-ID": "req-1"},
            "cookies": {"tg_refresh_token": "secret-refresh"},
            "data": {
                "password": "my-password",
                "database_url": "postgresql+psycopg://twiggy_app:pw@host/db",
            },
        },
        "extra": {"api_key": "sk-123", "order_id": "ord_1"},
    }
    cleaned = scrub_sentry_event(dirty_event)
    assert cleaned["user"] == {}
    assert cleaned["request"]["headers"]["Authorization"] == "[REDACTED]"
    assert cleaned["request"]["headers"]["X-Request-ID"] == "req-1"
    assert cleaned["request"]["cookies"]["tg_refresh_token"] == "[REDACTED]"
    assert cleaned["request"]["data"]["password"] == "[REDACTED]"
    assert cleaned["request"]["data"]["database_url"] == "[REDACTED]"
    assert cleaned["extra"]["api_key"] == "[REDACTED]"
    assert cleaned["extra"]["order_id"] == "ord_1"

    # 4. Mocked active Sentry client captures exception safely
    mock_scope = MagicMock()
    mock_client = MagicMock()
    mock_client.is_active.return_value = True
    with (
        patch("sentry_sdk.get_client", return_value=mock_client),
        patch("sentry_sdk.new_scope") as mock_new_scope,
        patch("sentry_sdk.capture_exception") as mock_capture,
    ):
        mock_new_scope.return_value.__enter__.return_value = mock_scope
        capture_exception_safe(
            RuntimeError("boom"),
            context={"order_id": "ord_2", "password": "leak"},
        )
    mock_capture.assert_called_once()
    extra_passed = mock_scope.set_extra.call_args.args[1]
    assert extra_passed["password"] == "[REDACTED]"
    assert extra_passed["order_id"] == "ord_2"
