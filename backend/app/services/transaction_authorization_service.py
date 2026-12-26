from __future__ import annotations

import hmac
import json
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

import jwt
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import (
    create_mcp_confirmation_id,
    decode_mcp_confirmation_id,
    generate_refresh_token,
    hash_refresh_token,
)
from app.models.auth import User
from app.models.cart import Cart, OrderPreview
from app.models.transaction import (
    HIGH_VALUE_THRESHOLD_PAISE,
    Order,
    OrderItem,
    TransactionAuthorization,
)
from app.repositories.order_repo import append_order_event
from app.repositories.transaction_repo import (
    append_audit_event,
    get_authorization_for_update,
    get_authorization_with_order,
    revoke_pending_authorizations_for_cart,
)
from app.schemas.transaction import (
    OrderItemResponse,
    OrderResponse,
    TransactionAuthorizationResponse,
    TransactionConfirmRequest,
    TransactionPreviewRequest,
    TransactionSecondaryConfirmRequest,
    TransactionValidationResults,
)
from app.services.auth_service import get_or_create_profile
from app.services.cart_service import _load_cart_for_update, _load_cart_with_details
from app.services.delivery_simulation_service import compute_simulated_delivery_estimate
from app.services.notification_outbox_service import enqueue_order_notification
from app.services.trustledger_service import TrustLedgerRejection, validate_transaction_safety

AUTHORIZATION_TTL_MINUTES = 10


def _raise_rejection(
    db: Session,
    *,
    user_id: UUID | None,
    authorization_id: UUID | None,
    correlation_id: str,
    event_type: str,
    rejection: TrustLedgerRejection,
) -> None:
    append_audit_event(
        db,
        event_type,
        correlation_id=correlation_id,
        user_id=user_id,
        authorization_id=authorization_id,
        rejection_code=rejection.rejection_code,
        decision_metadata={"message": rejection.message},
    )
    db.commit()
    raise HTTPException(
        status_code=rejection.status_code,
        detail={
            "code": rejection.rejection_code,
            "message": rejection.message,
            "correlation_id": correlation_id,
        },
    )


def _to_order_response(order: Order) -> OrderResponse:
    return OrderResponse(
        id=order.id,
        authorization_id=order.authorization_id,
        restaurant_id=order.restaurant_id,
        restaurant_name_snapshot=order.restaurant_name_snapshot,
        delivery_city=order.delivery_city,
        address_snapshot=order.address_snapshot,
        status=order.status,
        subtotal_paise=order.subtotal_paise,
        charges_total_paise=order.charges_total_paise,
        total_paise=order.total_paise,
        currency=order.currency,
        items=[
            OrderItemResponse(
                id=item.id,
                dish_id=item.dish_id,
                dish_name_snapshot=item.dish_name_snapshot,
                quantity=item.quantity,
                unit_price_paise=item.unit_price_paise,
                line_total_paise=item.line_total_paise,
            )
            for item in order.items
        ],
        created_at=order.created_at,
    )


def _build_validation_results(auth: TransactionAuthorization) -> TransactionValidationResults:
    now = datetime.now(UTC)
    if (
        auth.authorization_status in ("pending_primary", "pending_secondary")
        and auth.expires_at > now
    ):
        return TransactionValidationResults(
            is_currently_valid=True,
            ownership_ok=True,
            availability_ok=True,
            dietary_ok=True,
            allergen_safety_ok=True,
            city_ok=True,
            budget_ok=True,
            prices_current=True,
            note="Authorization is currently active and validated.",
        )
    if auth.authorization_status == "consumed":
        return TransactionValidationResults(
            is_currently_valid=False,
            ownership_ok=None,
            availability_ok=None,
            dietary_ok=None,
            allergen_safety_ok=None,
            city_ok=None,
            budget_ok=None,
            prices_current=None,
            note="Authorization was consumed; historical details are in audit events.",
        )
    return TransactionValidationResults(
        is_currently_valid=False,
        ownership_ok=None,
        availability_ok=None,
        dietary_ok=None,
        allergen_safety_ok=None,
        city_ok=None,
        budget_ok=None,
        prices_current=None,
        note=f"Authorization is no longer valid (status={auth.authorization_status}).",
    )


def _to_auth_response(
    auth: TransactionAuthorization,
    *,
    confirmation_token: str | None = None,
    secondary_confirmation_token: str | None = None,
) -> TransactionAuthorizationResponse:
    return TransactionAuthorizationResponse(
        authorization_id=auth.id,
        cart_id=auth.cart_id,
        order_preview_id=auth.order_preview_id,
        cart_version=auth.cart_version,
        profile_version=auth.profile_version,
        delivery_city=auth.delivery_city,
        address_snapshot=auth.address_snapshot,
        amount_paise=auth.amount_paise,
        currency="INR",
        authorization_status=auth.authorization_status,
        requires_secondary_confirmation=auth.requires_secondary_confirmation,
        confirmation_token=confirmation_token,
        secondary_confirmation_token=secondary_confirmation_token,
        validation_results=_build_validation_results(auth),
        created_at=auth.created_at,
        expires_at=auth.expires_at,
        consumed_at=auth.consumed_at,
        revoked_at=auth.revoked_at,
        order=_to_order_response(auth.order) if auth.order else None,
    )


def _hash_request_payload(payload: TransactionPreviewRequest) -> str:
    canonical = json.dumps(
        {
            "order_preview_id": str(payload.order_preview_id),
            "delivery_city": payload.delivery_city.strip() if payload.delivery_city else None,
            "delivery_address": (
                payload.delivery_address.strip() if payload.delivery_address else None
            ),
            "budget_paise": payload.budget_paise,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hash_refresh_token(canonical)


def _handle_existing_idempotent_auth(
    db: Session,
    existing: TransactionAuthorization,
    req_hash: str,
    correlation_id: str,
) -> TransactionAuthorizationResponse:
    if existing.request_payload_hash != req_hash:
        _raise_rejection(
            db,
            user_id=existing.user_id,
            authorization_id=existing.id,
            correlation_id=correlation_id,
            event_type="transaction_validation_rejected",
            rejection=TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_PAYLOAD",
                "Idempotency key was already used with different transaction parameters.",
            ),
        )

    now = datetime.now(UTC)
    if existing.authorization_status == "consumed":
        _raise_rejection(
            db,
            user_id=existing.user_id,
            authorization_id=existing.id,
            correlation_id=correlation_id,
            event_type="transaction_validation_rejected",
            rejection=TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "TRANSACTION_ALREADY_EXECUTED",
                "Idempotency key belongs to a consumed authorization; use a new key.",
            ),
        )

    if (
        existing.authorization_status in ("revoked", "expired")
        or existing.revoked_at is not None
        or existing.expires_at <= now
    ):
        _raise_rejection(
            db,
            user_id=existing.user_id,
            authorization_id=existing.id,
            correlation_id=correlation_id,
            event_type="transaction_validation_rejected",
            rejection=TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "IDEMPOTENCY_KEY_ALREADY_USED",
                "Idempotency key belongs to a terminal or expired authorization; use a new key.",
            ),
        )

    return _to_auth_response(existing)


def create_transaction_authorization(
    db: Session,
    user: User,
    payload: TransactionPreviewRequest,
    *,
    initiated_via: Literal["rest", "mcp"] = "rest",
) -> TransactionAuthorizationResponse:
    correlation_id = uuid4().hex
    idem_hash = hash_refresh_token(payload.idempotency_key) if payload.idempotency_key else None
    req_hash = _hash_request_payload(payload) if idem_hash else None

    if idem_hash is not None:
        existing = db.scalar(
            select(TransactionAuthorization)
            .where(
                TransactionAuthorization.user_id == user.id,
                TransactionAuthorization.idempotency_key_hash == idem_hash,
            )
            .with_for_update()
        )
        if existing is not None:
            assert req_hash is not None
            return _handle_existing_idempotent_auth(db, existing, req_hash, correlation_id)

    append_audit_event(
        db,
        "transaction_validation_started",
        correlation_id=correlation_id,
        user_id=user.id,
        decision_metadata={"order_preview_id": str(payload.order_preview_id)},
    )

    cart_lock = _load_cart_for_update(db, user.id)
    cart = _load_cart_with_details(db, cart_lock.id) if cart_lock else None
    preview = db.get(OrderPreview, payload.order_preview_id)
    profile = get_or_create_profile(db, user.id)

    try:
        ctx = validate_transaction_safety(
            db,
            user=user,
            profile=profile,
            cart=cart,
            preview=preview,
            delivery_city=payload.delivery_city,
            delivery_address=payload.delivery_address,
            explicit_budget_paise=payload.budget_paise,
        )
    except TrustLedgerRejection as rej:
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=None,
            correlation_id=correlation_id,
            event_type="transaction_validation_rejected",
            rejection=rej,
        )

    assert cart is not None and preview is not None

    raw_primary_token = generate_refresh_token()
    amount_paise = ctx.pricing.estimated_total_paise
    requires_secondary = amount_paise > HIGH_VALUE_THRESHOLD_PAISE
    now = datetime.now(UTC)

    auth = TransactionAuthorization(
        user_id=user.id,
        cart_id=cart.id,
        order_preview_id=preview.id,
        cart_version=cart.cart_version,
        profile_version=profile.profile_version,
        delivery_city=ctx.delivery_city,
        address_snapshot=ctx.address_snapshot,
        amount_paise=amount_paise,
        currency="INR",
        requires_secondary_confirmation=requires_secondary,
        authorization_status="pending_primary",
        initiated_via=initiated_via,
        confirmation_token_hash=hash_refresh_token(raw_primary_token),
        idempotency_key_hash=idem_hash,
        request_payload_hash=req_hash,
        expires_at=now + timedelta(minutes=AUTHORIZATION_TTL_MINUTES),
    )

    try:
        with db.begin_nested():
            db.add(auth)
            db.flush()
    except IntegrityError:
        # Concurrent request won the unique partial index race on (user_id, idempotency_key_hash)
        if idem_hash is None:
            raise
        winner = db.scalar(
            select(TransactionAuthorization).where(
                TransactionAuthorization.user_id == user.id,
                TransactionAuthorization.idempotency_key_hash == idem_hash,
            )
        )
        if winner is None:
            raise
        assert req_hash is not None
        return _handle_existing_idempotent_auth(db, winner, req_hash, correlation_id)

    revoke_pending_authorizations_for_cart(
        db,
        cart.id,
        reason="SUPERSEDED_BY_NEW_AUTHORIZATION",
        exclude_authorization_id=auth.id,
    )

    append_audit_event(
        db,
        "transaction_validation_passed",
        correlation_id=correlation_id,
        user_id=user.id,
        authorization_id=auth.id,
        decision_metadata={"amount_paise": amount_paise},
    )
    append_audit_event(
        db,
        "authorization_issued",
        correlation_id=correlation_id,
        user_id=user.id,
        authorization_id=auth.id,
        decision_metadata={
            "requires_secondary_confirmation": requires_secondary,
            "cart_version": cart.cart_version,
            "profile_version": profile.profile_version,
        },
    )
    db.commit()
    db.refresh(auth)
    return _to_auth_response(auth, confirmation_token=raw_primary_token)


def _execute_order_atomically(
    db: Session,
    *,
    auth: TransactionAuthorization,
    cart: Cart,
    user: User,
    correlation_id: str,
    now: datetime,
) -> Order:
    assert cart.restaurant is not None
    order = Order(
        user_id=user.id,
        authorization_id=auth.id,
        restaurant_id=cart.restaurant.id,
        restaurant_name_snapshot=cart.restaurant.name,
        delivery_city=auth.delivery_city,
        address_snapshot=auth.address_snapshot,
        status="confirmed",
        subtotal_paise=sum(item.dish.price_paise * item.quantity for item in cart.items),
        charges_total_paise=0,
        total_paise=auth.amount_paise,
        currency="INR",
    )
    db.add(order)
    db.flush()

    for item in cart.items:
        db.add(
            OrderItem(
                order_id=order.id,
                dish_id=item.dish.id,
                dish_name_snapshot=item.dish.name,
                quantity=item.quantity,
                unit_price_paise=item.dish.price_paise,
                line_total_paise=item.dish.price_paise * item.quantity,
            )
        )
    db.flush()

    auth.authorization_status = "consumed"
    auth.consumed_at = now
    cart.status = "converted"
    cart.cart_version += 1

    prep_mins, eta = compute_simulated_delivery_estimate(db, order, base_time=now)
    order.estimated_prep_minutes = prep_mins
    order.estimated_delivery_at = eta
    order.is_delivery_simulated = True

    append_order_event(
        db,
        order_id=order.id,
        actor_user_id=user.id,
        event_type="ORDER_CONFIRMED",
        previous_status=None,
        new_status="confirmed",
        correlation_id=correlation_id,
        event_metadata={"total_paise": order.total_paise, "is_delivery_simulated": True},
    )
    enqueue_order_notification(
        db,
        order=order,
        event_type="ORDER_CONFIRMED",
        idempotency_key=f"order:{order.id}:confirmed",
        payload={
            "order_id": str(order.id),
            "new_status": "confirmed",
            "total_paise": order.total_paise,
        },
    )

    append_audit_event(
        db,
        "order_execution_accepted",
        correlation_id=correlation_id,
        user_id=user.id,
        authorization_id=auth.id,
        decision_metadata={"order_id": str(order.id), "total_paise": order.total_paise},
    )
    db.commit()
    return order


def confirm_primary_authorization(
    db: Session,
    user: User,
    authorization_id: UUID,
    payload: TransactionConfirmRequest,
) -> TransactionAuthorizationResponse:
    correlation_id = uuid4().hex
    now = datetime.now(UTC)

    auth = get_authorization_for_update(db, authorization_id)
    if auth is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "AUTHORIZATION_NOT_FOUND",
                "message": "Transaction authorization not found.",
            },
        )

    if auth.user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "FORBIDDEN",
                "message": "You do not have permission to confirm this authorization.",
            },
        )

    if auth.authorization_status == "consumed":
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="replay_detected",
            rejection=TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "REPLAY_DETECTED",
                "Authorization has already been consumed.",
            ),
        )

    if auth.authorization_status == "pending_secondary":
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="replay_detected",
            rejection=TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "SECOND_CONFIRMATION_REQUIRED",
                "Primary confirmation already used; secondary confirmation is required.",
            ),
        )

    if auth.authorization_status == "revoked" or auth.revoked_at is not None:
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="order_execution_rejected",
            rejection=TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "AUTHORIZATION_REVOKED",
                "Authorization has been revoked.",
            ),
        )

    if auth.expires_at <= now or auth.authorization_status == "expired":
        auth.authorization_status = "expired"
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="authorization_expired",
            rejection=TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "AUTHORIZATION_EXPIRED",
                "Authorization has expired.",
            ),
        )

    if auth.initiated_via == "mcp" and auth.human_approved_at is None:
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="order_execution_rejected",
            rejection=TrustLedgerRejection(
                status.HTTP_403_FORBIDDEN,
                "HUMAN_APPROVAL_REQUIRED",
                "Out-of-band human approval is required before executing an MCP authorization.",
            ),
        )

    submitted_hash = hash_refresh_token(payload.confirmation_token)
    if not hmac.compare_digest(submitted_hash, auth.confirmation_token_hash):
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="order_execution_rejected",
            rejection=TrustLedgerRejection(
                status.HTTP_401_UNAUTHORIZED,
                "CONFIRMATION_INVALID",
                "Invalid confirmation token.",
            ),
        )

    # Lock cart and revalidate all safety invariants
    cart_lock = db.scalar(select(Cart).where(Cart.id == auth.cart_id).with_for_update())
    cart = _load_cart_with_details(db, cart_lock.id) if cart_lock else None
    preview = db.get(OrderPreview, auth.order_preview_id)
    profile = get_or_create_profile(db, user.id)

    try:
        ctx = validate_transaction_safety(
            db,
            user=user,
            profile=profile,
            cart=cart,
            preview=preview,
            delivery_city=auth.delivery_city,
            delivery_address=auth.address_snapshot,
        )
        if cart is not None and cart.cart_version != auth.cart_version:
            raise TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "CART_VERSION_MISMATCH",
                "Cart changed since authorization was issued.",
            )
        if profile.profile_version != auth.profile_version:
            raise TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "PROFILE_VERSION_MISMATCH",
                "Profile changed since authorization was issued.",
            )
        if ctx.pricing.estimated_total_paise != auth.amount_paise:
            raise TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "PRICE_CHANGED",
                "Amount changed since authorization was issued.",
            )
    except TrustLedgerRejection as rej:
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="order_execution_rejected",
            rejection=rej,
        )

    assert cart is not None
    auth.primary_confirmed_at = now
    append_audit_event(
        db,
        "primary_confirmation_accepted",
        correlation_id=correlation_id,
        user_id=user.id,
        authorization_id=auth.id,
    )

    if auth.requires_secondary_confirmation:
        raw_secondary = generate_refresh_token()
        auth.authorization_status = "pending_secondary"
        auth.secondary_confirmation_token_hash = hash_refresh_token(raw_secondary)
        append_audit_event(
            db,
            "secondary_confirmation_required",
            correlation_id=correlation_id,
            user_id=user.id,
            authorization_id=auth.id,
            decision_metadata={"amount_paise": auth.amount_paise},
        )
        db.commit()
        db.refresh(auth)
        return _to_auth_response(auth, secondary_confirmation_token=raw_secondary)

    _execute_order_atomically(
        db, auth=auth, cart=cart, user=user, correlation_id=correlation_id, now=now
    )
    loaded = get_authorization_with_order(db, auth.id)
    assert loaded is not None
    return _to_auth_response(loaded)


def confirm_secondary_authorization(
    db: Session,
    user: User,
    authorization_id: UUID,
    payload: TransactionSecondaryConfirmRequest,
) -> TransactionAuthorizationResponse:
    correlation_id = uuid4().hex
    now = datetime.now(UTC)

    auth = get_authorization_for_update(db, authorization_id)
    if auth is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "AUTHORIZATION_NOT_FOUND",
                "message": "Transaction authorization not found.",
            },
        )

    if auth.user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "FORBIDDEN",
                "message": "You do not have permission to confirm this authorization.",
            },
        )

    if auth.authorization_status == "consumed":
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="replay_detected",
            rejection=TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "REPLAY_DETECTED",
                "Authorization has already been consumed.",
            ),
        )

    if auth.authorization_status == "revoked" or auth.revoked_at is not None:
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="order_execution_rejected",
            rejection=TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "AUTHORIZATION_REVOKED",
                "Authorization has been revoked.",
            ),
        )

    if auth.expires_at <= now or auth.authorization_status == "expired":
        auth.authorization_status = "expired"
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="authorization_expired",
            rejection=TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "AUTHORIZATION_EXPIRED",
                "Authorization has expired.",
            ),
        )

    if (
        auth.authorization_status != "pending_secondary"
        or not auth.secondary_confirmation_token_hash
    ):
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="order_execution_rejected",
            rejection=TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "CONFIRMATION_INVALID",
                "Primary confirmation must be completed before secondary confirmation.",
            ),
        )

    if auth.initiated_via == "mcp" and auth.human_secondary_approved_at is None:
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="order_execution_rejected",
            rejection=TrustLedgerRejection(
                status.HTTP_403_FORBIDDEN,
                "HUMAN_APPROVAL_REQUIRED",
                (
                    "Out-of-band human secondary approval is required before executing "
                    "a high-value MCP authorization."
                ),
            ),
        )

    submitted_hash = hash_refresh_token(payload.secondary_confirmation_token)
    if not hmac.compare_digest(submitted_hash, auth.secondary_confirmation_token_hash):
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="order_execution_rejected",
            rejection=TrustLedgerRejection(
                status.HTTP_401_UNAUTHORIZED,
                "CONFIRMATION_INVALID",
                "Invalid secondary confirmation token.",
            ),
        )

    cart_lock = db.scalar(select(Cart).where(Cart.id == auth.cart_id).with_for_update())
    cart = _load_cart_with_details(db, cart_lock.id) if cart_lock else None
    preview = db.get(OrderPreview, auth.order_preview_id)
    profile = get_or_create_profile(db, user.id)

    try:
        ctx = validate_transaction_safety(
            db,
            user=user,
            profile=profile,
            cart=cart,
            preview=preview,
            delivery_city=auth.delivery_city,
            delivery_address=auth.address_snapshot,
        )
        if cart is not None and cart.cart_version != auth.cart_version:
            raise TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "CART_VERSION_MISMATCH",
                "Cart changed between confirmations.",
            )
        if profile.profile_version != auth.profile_version:
            raise TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "PROFILE_VERSION_MISMATCH",
                "Profile changed between confirmations.",
            )
        if ctx.pricing.estimated_total_paise != auth.amount_paise:
            raise TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "PRICE_CHANGED",
                "Amount changed between confirmations.",
            )
    except TrustLedgerRejection as rej:
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="order_execution_rejected",
            rejection=rej,
        )

    assert cart is not None
    auth.secondary_confirmed_at = now
    append_audit_event(
        db,
        "secondary_confirmation_accepted",
        correlation_id=correlation_id,
        user_id=user.id,
        authorization_id=auth.id,
    )
    _execute_order_atomically(
        db, auth=auth, cart=cart, user=user, correlation_id=correlation_id, now=now
    )
    loaded = get_authorization_with_order(db, auth.id)
    assert loaded is not None
    return _to_auth_response(loaded)


def get_authorization_status(
    db: Session, user: User, authorization_id: UUID
) -> TransactionAuthorizationResponse:
    auth = get_authorization_with_order(db, authorization_id)
    if auth is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "AUTHORIZATION_NOT_FOUND",
                "message": "Transaction authorization not found.",
            },
        )
    if auth.user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "FORBIDDEN",
                "message": "You do not have permission to view this authorization.",
            },
        )
    return _to_auth_response(auth)


def approve_transaction_by_human(
    db: Session, user: User, authorization_id: UUID
) -> TransactionAuthorizationResponse:
    """Record explicit out-of-band human approval and issue/rotate confirmation token."""
    correlation_id = uuid4().hex
    now = datetime.now(UTC)

    auth = get_authorization_for_update(db, authorization_id)
    if auth is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "AUTHORIZATION_NOT_FOUND",
                "message": "Transaction authorization not found.",
            },
        )

    if auth.user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "FORBIDDEN",
                "message": "You do not have permission to approve this authorization.",
            },
        )

    if auth.authorization_status == "consumed":
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="replay_detected",
            rejection=TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "REPLAY_DETECTED",
                "Authorization has already been consumed.",
            ),
        )

    if auth.authorization_status == "revoked" or auth.revoked_at is not None:
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="order_execution_rejected",
            rejection=TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "AUTHORIZATION_REVOKED",
                "Authorization has been revoked.",
            ),
        )

    if auth.expires_at <= now or auth.authorization_status == "expired":
        auth.authorization_status = "expired"
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="authorization_expired",
            rejection=TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "AUTHORIZATION_EXPIRED",
                "Authorization has expired.",
            ),
        )

    cart_lock = db.scalar(select(Cart).where(Cart.id == auth.cart_id).with_for_update())
    cart = _load_cart_with_details(db, cart_lock.id) if cart_lock else None
    preview = db.get(OrderPreview, auth.order_preview_id)
    profile = get_or_create_profile(db, user.id)

    try:
        ctx = validate_transaction_safety(
            db,
            user=user,
            profile=profile,
            cart=cart,
            preview=preview,
            delivery_city=auth.delivery_city,
            delivery_address=auth.address_snapshot,
        )
        if cart is not None and cart.cart_version != auth.cart_version:
            raise TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "CART_VERSION_MISMATCH",
                "Cart changed since authorization was issued.",
            )
        if profile.profile_version != auth.profile_version:
            raise TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "PROFILE_VERSION_MISMATCH",
                "Profile changed since authorization was issued.",
            )
        if ctx.pricing.estimated_total_paise != auth.amount_paise:
            raise TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "PRICE_CHANGED",
                "Order total changed since authorization was issued.",
            )
    except TrustLedgerRejection as rej:
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="order_execution_rejected",
            rejection=rej,
        )

    if auth.authorization_status == "pending_primary":
        raw_primary = generate_refresh_token()
        auth.confirmation_token_hash = hash_refresh_token(raw_primary)
        auth.human_approved_at = now
        auth.human_approval_method = "trusted_rest_approval"
        append_audit_event(
            db,
            "human_approval_recorded",
            correlation_id=correlation_id,
            user_id=user.id,
            authorization_id=auth.id,
            decision_metadata={"stage": "primary", "amount_paise": auth.amount_paise},
        )
        db.commit()
        db.refresh(auth)
        return _to_auth_response(auth, confirmation_token=raw_primary)

    if auth.authorization_status == "pending_secondary":
        raw_secondary = generate_refresh_token()
        auth.secondary_confirmation_token_hash = hash_refresh_token(raw_secondary)
        auth.human_secondary_approved_at = now
        auth.human_approval_method = "trusted_rest_approval"
        append_audit_event(
            db,
            "human_approval_recorded",
            correlation_id=correlation_id,
            user_id=user.id,
            authorization_id=auth.id,
            decision_metadata={"stage": "secondary", "amount_paise": auth.amount_paise},
        )
        db.commit()
        db.refresh(auth)
        return _to_auth_response(auth, secondary_confirmation_token=raw_secondary)

    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": "INVALID_AUTHORIZATION_STATE",
            "message": f"Cannot approve authorization in state '{auth.authorization_status}'.",
        },
    )


def issue_mcp_confirmation_id_for_auth(
    tx_auth: TransactionAuthorizationResponse,
    user_id: UUID,
) -> str:
    """Issue an opaque, expiring, user- and version-bound MCP confirmation ID."""
    return create_mcp_confirmation_id(
        authorization_id=tx_auth.authorization_id,
        user_id=user_id,
        cart_id=tx_auth.cart_id,
        cart_version=tx_auth.cart_version,
        profile_version=tx_auth.profile_version,
        expires_at=tx_auth.expires_at,
        kind="primary",
    )


def _decode_mcp_id_or_raise(
    token: str,
    *,
    user: User,
    expected_kind: Literal["primary", "secondary"],
) -> tuple[UUID, UUID, int, int]:
    try:
        payload = decode_mcp_confirmation_id(token, expected_kind=expected_kind)
        token_user_id = UUID(str(payload["sub"]))
        auth_id = UUID(str(payload["auth_id"]))
        cart_id = UUID(str(payload["cart_id"]))
        cart_version = int(payload["cv"])
        profile_version = int(payload["pv"])
    except (jwt.PyJWTError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "INVALID_CONFIRMATION_ID",
                "message": "Invalid or expired MCP confirmation ID.",
            },
        ) from exc

    if token_user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "FORBIDDEN",
                "message": "You do not have permission to use this confirmation ID.",
            },
        )
    return auth_id, cart_id, cart_version, profile_version


def confirm_mcp_authorization(
    db: Session,
    user: User,
    *,
    confirmation_id: str | None = None,
    secondary_confirmation_id: str | None = None,
    confirm_high_value: bool = False,
) -> tuple[TransactionAuthorizationResponse, str | None]:
    """Validate and consume an MCP confirmation_id via TrustLedger atomically."""
    correlation_id = uuid4().hex
    now = datetime.now(UTC)

    is_secondary = secondary_confirmation_id is not None
    raw_id = secondary_confirmation_id if is_secondary else confirmation_id
    if not raw_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "CONFIRMATION_REQUIRED",
                "message": "A valid confirmation_id from preview_order is required.",
            },
        )

    if is_secondary and not confirm_high_value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "SECONDARY_CONFIRMATION_REQUIRED",
                "message": (
                    "Explicit confirm_high_value=true approval is required for orders above ₹2,000."
                ),
            },
        )

    expected_kind: Literal["primary", "secondary"] = "secondary" if is_secondary else "primary"
    auth_id, token_cart_id, token_cv, token_pv = _decode_mcp_id_or_raise(
        raw_id, user=user, expected_kind=expected_kind
    )

    auth = get_authorization_for_update(db, auth_id)
    if auth is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "AUTHORIZATION_NOT_FOUND",
                "message": "Transaction authorization not found.",
            },
        )

    if auth.user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "FORBIDDEN",
                "message": "You do not have permission to confirm this authorization.",
            },
        )

    if auth.authorization_status == "consumed":
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="replay_detected",
            rejection=TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "REPLAY_DETECTED",
                "Authorization has already been consumed.",
            ),
        )

    if auth.authorization_status == "revoked" or auth.revoked_at is not None:
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="order_execution_rejected",
            rejection=TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "AUTHORIZATION_REVOKED",
                "Authorization has been revoked.",
            ),
        )

    if auth.expires_at <= now or auth.authorization_status == "expired":
        auth.authorization_status = "expired"
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="authorization_expired",
            rejection=TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "AUTHORIZATION_EXPIRED",
                "Authorization has expired.",
            ),
        )

    if not is_secondary and auth.authorization_status == "pending_secondary":
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="replay_detected",
            rejection=TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "SECOND_CONFIRMATION_REQUIRED",
                "Primary confirmation already used; secondary confirmation is required.",
            ),
        )

    if is_secondary and auth.authorization_status != "pending_secondary":
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="order_execution_rejected",
            rejection=TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "INVALID_AUTHORIZATION_STATE",
                f"Secondary confirmation is not valid in state '{auth.authorization_status}'.",
            ),
        )

    if auth.cart_id != token_cart_id or auth.cart_version != token_cv:
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="order_execution_rejected",
            rejection=TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "CART_VERSION_MISMATCH",
                "Cart changed since confirmation ID was issued.",
            ),
        )

    if auth.profile_version != token_pv:
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="order_execution_rejected",
            rejection=TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "PROFILE_VERSION_MISMATCH",
                "User profile changed since confirmation ID was issued.",
            ),
        )

    cart_lock = _load_cart_for_update(db, user.id)
    cart = _load_cart_with_details(db, cart_lock.id) if cart_lock else None
    preview = db.get(OrderPreview, auth.order_preview_id)
    profile = get_or_create_profile(db, user.id)

    try:
        ctx = validate_transaction_safety(
            db,
            user=user,
            profile=profile,
            cart=cart,
            preview=preview,
            delivery_city=auth.delivery_city,
            delivery_address=auth.address_snapshot,
        )
        if cart is not None and cart.cart_version != auth.cart_version:
            raise TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "CART_VERSION_MISMATCH",
                "Cart changed since authorization was issued.",
            )
        if profile.profile_version != auth.profile_version:
            raise TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "PROFILE_VERSION_MISMATCH",
                "Profile changed since authorization was issued.",
            )
        if ctx.pricing.estimated_total_paise != auth.amount_paise:
            raise TrustLedgerRejection(
                status.HTTP_409_CONFLICT,
                "PRICE_CHANGED",
                "Order total changed since authorization was issued.",
            )
    except TrustLedgerRejection as rej:
        _raise_rejection(
            db,
            user_id=user.id,
            authorization_id=auth.id,
            correlation_id=correlation_id,
            event_type="order_execution_rejected",
            rejection=rej,
        )

    assert cart is not None

    if not is_secondary and auth.requires_secondary_confirmation:
        raw_sec = generate_refresh_token()
        auth.authorization_status = "pending_secondary"
        auth.primary_confirmed_at = now
        auth.human_approved_at = now
        auth.human_approval_method = "mcp_confirmation_id"
        auth.secondary_confirmation_token_hash = hash_refresh_token(raw_sec)
        sec_id = create_mcp_confirmation_id(
            authorization_id=auth.id,
            user_id=user.id,
            cart_id=auth.cart_id,
            cart_version=auth.cart_version,
            profile_version=auth.profile_version,
            expires_at=auth.expires_at,
            kind="secondary",
        )
        append_audit_event(
            db,
            "primary_confirmation_accepted",
            correlation_id=correlation_id,
            user_id=user.id,
            authorization_id=auth.id,
            decision_metadata={
                "requires_secondary_confirmation": True,
                "amount_paise": auth.amount_paise,
                "via": "mcp_confirmation_id",
            },
        )
        db.commit()
        db.refresh(auth)
        return _to_auth_response(auth), sec_id

    if is_secondary:
        auth.secondary_confirmed_at = now
        auth.human_secondary_approved_at = now
    else:
        auth.primary_confirmed_at = now
        auth.human_approved_at = now
        auth.human_approval_method = "mcp_confirmation_id"

    _execute_order_atomically(
        db,
        auth=auth,
        cart=cart,
        user=user,
        correlation_id=correlation_id,
        now=now,
    )
    loaded = get_authorization_with_order(db, auth.id)
    assert loaded is not None
    return _to_auth_response(loaded), None
