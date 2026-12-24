from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    event,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base

HIGH_VALUE_THRESHOLD_PAISE = 200_000  # ₹2,000.00


class TransactionAuthorization(Base):
    """Single-use, version-bound transaction authorization issued by TrustLedger."""

    __tablename__ = "transaction_authorizations"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    cart_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("carts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    order_preview_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("order_previews.id", ondelete="RESTRICT"),
        nullable=False,
    )
    cart_version: Mapped[int] = mapped_column(Integer, nullable=False)
    profile_version: Mapped[int] = mapped_column(Integer, nullable=False)
    delivery_city: Mapped[str] = mapped_column(String(80), nullable=False)
    address_snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    amount_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    requires_secondary_confirmation: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    authorization_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending_primary"
    )
    initiated_via: Mapped[str] = mapped_column(
        String(16), nullable=False, default="rest", server_default="rest"
    )
    human_approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    human_secondary_approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    human_approval_method: Mapped[str | None] = mapped_column(String(32), nullable=True)
    confirmation_token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    secondary_confirmation_token_hash: Mapped[str | None] = mapped_column(
        String(64), nullable=True, unique=True
    )
    idempotency_key_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    request_payload_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    primary_confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    secondary_confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    order: Mapped[Order | None] = relationship(back_populates="authorization", uselist=False)

    __table_args__ = (
        CheckConstraint(
            "authorization_status IN "
            "('pending_primary', 'pending_secondary', 'consumed', 'revoked', 'expired')",
            name="valid_authorization_status",
        ),
        CheckConstraint("amount_paise > 0", name="positive_amount_paise"),
        CheckConstraint("currency = 'INR'", name="valid_currency_inr"),
        CheckConstraint(
            "initiated_via IN ('rest', 'mcp')",
            name="valid_tx_initiated_via",
        ),
        Index("ix_tx_auth_user_status", "user_id", "authorization_status"),
        Index("ix_tx_auth_cart_status", "cart_id", "authorization_status"),
        Index("ix_tx_auth_expires_at", "expires_at"),
        Index(
            "uq_tx_auth_user_idempotency_key",
            "user_id",
            "idempotency_key_hash",
            unique=True,
            postgresql_where=text("idempotency_key_hash IS NOT NULL"),
        ),
    )


class Order(Base):
    """Immutable confirmed order created atomically upon TrustLedger authorization consumption."""

    __tablename__ = "orders"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    authorization_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("transaction_authorizations.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )
    restaurant_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("restaurants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    restaurant_name_snapshot: Mapped[str] = mapped_column(String(160), nullable=False)
    delivery_city: Mapped[str] = mapped_column(String(80), nullable=False)
    address_snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="confirmed")
    refund_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="not_applicable", server_default="not_applicable"
    )
    subtotal_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    charges_total_paise: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    total_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    estimated_prep_minutes: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    estimated_delivery_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    is_delivery_simulated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    rejection_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    cancellation_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    preparing_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ready_for_pickup_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    out_for_delivery_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    authorization: Mapped[TransactionAuthorization] = relationship(back_populates="order")
    items: Mapped[list[OrderItem]] = relationship(
        back_populates="order", cascade="all, delete-orphan"
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('confirmed', 'accepted', 'preparing', 'ready_for_pickup', "
            "'out_for_delivery', 'delivered', 'rejected', 'cancelled')",
            name="valid_order_status",
        ),
        CheckConstraint(
            "refund_status IN ('not_applicable', 'pending', 'processing', 'completed', 'failed')",
            name="valid_refund_status",
        ),
        CheckConstraint("subtotal_paise > 0", name="positive_order_subtotal"),
        CheckConstraint("charges_total_paise >= 0", name="nonneg_order_charges"),
        CheckConstraint("total_paise > 0", name="positive_order_total"),
        CheckConstraint("currency = 'INR'", name="valid_order_currency_inr"),
        Index("ix_orders_user_created", "user_id", "created_at"),
        Index("ix_orders_restaurant_id", "restaurant_id"),
        Index("ix_orders_status", "status"),
    )


class OrderItem(Base):
    """Immutable line-item snapshot belonging to a confirmed Order."""

    __tablename__ = "order_items"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="CASCADE"),
        nullable=False,
    )
    dish_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("dishes.id", ondelete="RESTRICT"),
        nullable=False,
    )
    dish_name_snapshot: Mapped[str] = mapped_column(String(160), nullable=False)
    quantity: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    unit_price_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    line_total_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)

    order: Mapped[Order] = relationship(back_populates="items")

    __table_args__ = (
        CheckConstraint("quantity >= 1 AND quantity <= 20", name="valid_order_item_qty"),
        CheckConstraint("unit_price_paise > 0", name="positive_order_item_unit_price"),
        CheckConstraint("line_total_paise > 0", name="positive_order_item_line_total"),
        Index("ix_order_items_order_id", "order_id"),
    )


class TrustLedgerAuditEvent(Base):
    """Append-only security audit record for TrustLedger decisions and transitions."""

    __tablename__ = "trustledger_audit_events"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    authorization_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("transaction_authorizations.id", ondelete="RESTRICT"),
        nullable=True,
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    rejection_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    decision_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        Index("ix_tl_audit_user_created", "user_id", "created_at"),
        Index("ix_tl_audit_auth_created", "authorization_id", "created_at"),
        Index("ix_tl_audit_type_created", "event_type", "created_at"),
    )


@event.listens_for(TrustLedgerAuditEvent, "before_update")
def _prevent_audit_update(mapper: Any, connection: Any, target: Any) -> None:
    raise ValueError("TrustLedgerAuditEvent records are immutable and cannot be updated.")


@event.listens_for(TrustLedgerAuditEvent, "before_delete")
def _prevent_audit_delete(mapper: Any, connection: Any, target: Any) -> None:
    raise ValueError("TrustLedgerAuditEvent records are append-only and cannot be deleted.")
