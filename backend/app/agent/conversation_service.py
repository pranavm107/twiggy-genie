from __future__ import annotations

import asyncio
import hashlib
import math
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import desc, func, select, text
from sqlalchemy.orm import Session, selectinload

from app.agent.events import AgentEvent
from app.agent.orchestrator import OrchestratorResult, run_genie_turn
from app.agent.providers.base import LLMProvider
from app.agent.safety import redact_sensitive_fields, sanitize_untrusted_text
from app.agent.schemas import (
    ConversationDetailResponse,
    ConversationListResponse,
    ConversationMessageResponse,
    ConversationSummaryResponse,
    ToolExecutionSummary,
)
from app.database.session import engine
from app.models.auth import User
from app.models.conversation import Conversation, ConversationMessage
from app.schemas.discovery import PaginationMeta
from app.schemas.transaction import TransactionConfirmRequest
from app.services.transaction_authorization_service import (
    approve_transaction_by_human,
    confirm_primary_authorization,
)

_EXACT_AFFIRMATIVES = frozenset({"yes", "yes.", "yes!", "confirm", "confirm order"})


async def _try_deterministic_chat_confirmation(
    db: Session,
    *,
    user: User,
    prior_messages: list[ConversationMessage],
    cleaned_input: str,
    on_event: Callable[[AgentEvent], Awaitable[None]] | None = None,
) -> OrchestratorResult | None:
    """Execute a pending preview deterministically via TrustLedger on exact 'yes'/'confirm'."""
    if cleaned_input.strip().lower() not in _EXACT_AFFIRMATIVES:
        return None

    prev_assistant = next(
        (m for m in reversed(prior_messages) if m.role == "assistant"),
        None,
    )
    if prev_assistant is None or not prev_assistant.preview_data:
        return None

    tx_summary = prev_assistant.preview_data.get("transaction_authorization")
    if not isinstance(tx_summary, dict) or not tx_summary.get("authorization_id"):
        return None

    try:
        auth_id = UUID(str(tx_summary["authorization_id"]))
    except ValueError:
        return None

    events: list[AgentEvent] = []

    async def _emit(ev: AgentEvent) -> None:
        events.append(ev)
        if on_event is not None:
            await on_event(ev)

    await _emit(AgentEvent(event="message_start", data={"role": "assistant"}))

    tool_events: list[ToolExecutionSummary] = []
    try:
        approved = approve_transaction_by_human(db, user, auth_id)
        if not approved.confirmation_token:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Confirmation token was not issued for this authorization.",
            )
        confirmed = confirm_primary_authorization(
            db,
            user,
            auth_id,
            TransactionConfirmRequest(confirmation_token=approved.confirmation_token),
        )
    except HTTPException as exc:
        detail = exc.detail
        err_msg = (
            str(detail.get("message"))
            if isinstance(detail, dict) and detail.get("message")
            else str(detail)
        )
        summary = ToolExecutionSummary(
            tool_name="place_order",
            status="failed",
            summary=err_msg,
        )
        tool_events.append(summary)
        await _emit(AgentEvent(event="tool_failed", data=summary.model_dump()))
        reply = (
            f"I could not place that order because the pending preview could not be confirmed: "
            f"{err_msg} Please request a fresh preview if you still want to order."
        )
        await _emit(AgentEvent(event="text_delta", data={"delta": reply}))
        await _emit(AgentEvent(event="message_completed", data={"is_fallback": False}))
        return OrchestratorResult(
            content=reply,
            tool_events=tool_events,
            preview_data=None,
            is_fallback=False,
            events=events,
        )

    if confirmed.authorization_status == "pending_secondary":
        summary = ToolExecutionSummary(
            tool_name="place_order",
            status="completed",
            summary="Primary confirmation recorded; secondary high-value confirmation required.",
        )
        tool_events.append(summary)
        await _emit(AgentEvent(event="tool_completed", data=summary.model_dump()))
        reply = (
            "Your primary confirmation is recorded, but this order exceeds ₹2,000. "
            "Please click the high-value secondary confirmation button in the preview card "
            "to place the order."
        )
        await _emit(AgentEvent(event="text_delta", data={"delta": reply}))
        await _emit(AgentEvent(event="message_completed", data={"is_fallback": False}))
        return OrchestratorResult(
            content=reply,
            tool_events=tool_events,
            preview_data=None,
            is_fallback=False,
            events=events,
        )

    order = confirmed.order
    assert order is not None
    summary = ToolExecutionSummary(
        tool_name="place_order",
        status="completed",
        summary=f"Order {order.id} confirmed via TrustLedger.",
    )
    tool_events.append(summary)
    await _emit(AgentEvent(event="tool_completed", data=summary.model_dump()))
    total_inr = order.total_paise / 100
    reply = (
        f"Order confirmed! Your order #{order.id} from {order.restaurant_name_snapshot} "
        f"for ₹{total_inr:.2f} is now {order.status}."
    )
    await _emit(AgentEvent(event="text_delta", data={"delta": reply}))
    await _emit(AgentEvent(event="message_completed", data={"is_fallback": False}))
    return OrchestratorResult(
        content=reply,
        tool_events=tool_events,
        preview_data=None,
        is_fallback=False,
        events=events,
    )


def _conversation_lock_key(conversation_id: UUID) -> int:
    digest = hashlib.sha256(f"genie_conv:{conversation_id}".encode()).digest()[:8]
    return int.from_bytes(digest, "big", signed=True)


@asynccontextmanager
async def _acquire_conversation_turn_lock(
    conversation_id: UUID, *, timeout_seconds: float = 30.0
) -> AsyncIterator[None]:
    """Cross-process PostgreSQL session advisory lock per conversation without holding a TX."""
    key = _conversation_lock_key(conversation_id)
    conn = engine.connect()
    acquired = False
    deadline = time.monotonic() + timeout_seconds
    try:
        while True:
            acquired = bool(
                conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": key}).scalar()
            )
            if acquired:
                break
            if time.monotonic() >= deadline:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "code": "CONVERSATION_BUSY",
                        "message": "Another message is currently being processed.",
                    },
                )
            await asyncio.sleep(0.05)
        yield
    finally:
        if acquired:
            try:
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
            except Exception:
                conn.invalidate()
        conn.close()


def _to_message_response(msg: ConversationMessage) -> ConversationMessageResponse:
    return ConversationMessageResponse(
        id=msg.id,
        conversation_id=msg.conversation_id,
        role=msg.role,  # type: ignore[arg-type]
        content=msg.content,
        tool_events=[ToolExecutionSummary(**te) for te in (msg.tool_events or [])]
        if msg.tool_events
        else None,
        preview_data=redact_sensitive_fields(msg.preview_data) if msg.preview_data else None,
        is_fallback=msg.is_fallback,
        created_at=msg.created_at,
    )


def _get_owned_conversation(
    db: Session, conversation_id: UUID, user: User, *, load_messages: bool = False
) -> Conversation:
    stmt = select(Conversation).where(
        Conversation.id == conversation_id,
        Conversation.user_id == user.id,
        Conversation.status == "active",
    )
    if load_messages:
        stmt = stmt.options(selectinload(Conversation.messages))
    conv = db.scalar(stmt)
    if conv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "CONVERSATION_NOT_FOUND", "message": "Conversation not found."},
        )
    return conv


def create_conversation(
    db: Session, user: User, *, title: str | None = None
) -> ConversationSummaryResponse:
    cleaned_title = sanitize_untrusted_text(title) if title else "New Genie Chat"
    conv = Conversation(
        user_id=user.id,
        title=cleaned_title[:160] or "New Genie Chat",
        status="active",
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return ConversationSummaryResponse(
        id=conv.id,
        title=conv.title,
        status=conv.status,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
    )


def list_conversations(
    db: Session, user: User, *, page: int = 1, page_size: int = 20
) -> ConversationListResponse:
    filters = [Conversation.user_id == user.id, Conversation.status == "active"]
    total = int(db.scalar(select(func.count(Conversation.id)).where(*filters)) or 0)
    if total == 0:
        return ConversationListResponse(
            items=[],
            pagination=PaginationMeta(page=page, page_size=page_size, total_items=0, total_pages=0),
        )
    offset = (page - 1) * page_size
    rows = list(
        db.scalars(
            select(Conversation)
            .where(*filters)
            .order_by(desc(Conversation.updated_at), desc(Conversation.id))
            .offset(offset)
            .limit(page_size)
        ).all()
    )
    return ConversationListResponse(
        items=[
            ConversationSummaryResponse(
                id=r.id,
                title=r.title,
                status=r.status,
                created_at=r.created_at,
                updated_at=r.updated_at,
            )
            for r in rows
        ],
        pagination=PaginationMeta(
            page=page,
            page_size=page_size,
            total_items=total,
            total_pages=math.ceil(total / page_size),
        ),
    )


def get_conversation_detail(
    db: Session, conversation_id: UUID, user: User
) -> ConversationDetailResponse:
    conv = _get_owned_conversation(db, conversation_id, user, load_messages=True)
    return ConversationDetailResponse(
        id=conv.id,
        title=conv.title,
        status=conv.status,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        messages=[_to_message_response(m) for m in conv.messages],
    )


def delete_conversation(db: Session, conversation_id: UUID, user: User) -> dict[str, str]:
    conv = _get_owned_conversation(db, conversation_id, user)
    conv.status = "deleted"
    conv.updated_at = datetime.now(UTC)
    db.commit()
    return {"status": "deleted", "conversation_id": str(conv.id)}


def ensure_owned_conversation(db: Session, conversation_id: UUID, user: User) -> Conversation:
    return _get_owned_conversation(db, conversation_id, user, load_messages=False)


async def process_user_message(
    db: Session,
    *,
    conversation_id: UUID,
    user: User,
    content: str,
    provider: LLMProvider | None = None,
    on_event: Callable[[AgentEvent], Awaitable[None]] | None = None,
) -> tuple[ConversationMessageResponse, list[AgentEvent]]:
    _get_owned_conversation(db, conversation_id, user, load_messages=False)
    cleaned_input = sanitize_untrusted_text(content)
    if not cleaned_input:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Message content cannot be blank.",
        )

    async with _acquire_conversation_turn_lock(conversation_id):
        db.expire_all()
        conv = _get_owned_conversation(db, conversation_id, user, load_messages=True)
        prior_messages = list(conv.messages)
        history = [(m.role, m.content) for m in prior_messages]
        user_msg = ConversationMessage(
            conversation_id=conv.id,
            user_id=user.id,
            role="user",
            content=cleaned_input,
        )
        db.add(user_msg)
        if conv.title == "New Genie Chat" and not history:
            conv.title = cleaned_input[:80]
        db.flush()

        result = await _try_deterministic_chat_confirmation(
            db,
            user=user,
            prior_messages=prior_messages,
            cleaned_input=cleaned_input,
            on_event=on_event,
        )
        if result is None:
            result = await run_genie_turn(
                db,
                user=user,
                history=history,
                user_message=cleaned_input,
                provider=provider,
                on_event=on_event,
            )

        safe_tool_events = (
            [te.model_dump() for te in result.tool_events] if result.tool_events else None
        )
        safe_preview = redact_sensitive_fields(result.preview_data) if result.preview_data else None

        assistant_msg = ConversationMessage(
            conversation_id=conv.id,
            user_id=user.id,
            role="assistant",
            content=result.content,
            tool_events=safe_tool_events,
            preview_data=safe_preview,
            is_fallback=result.is_fallback,
        )
        db.add(assistant_msg)
        conv.updated_at = datetime.now(UTC)
        db.commit()
        db.refresh(assistant_msg)

        return _to_message_response(assistant_msg), result.events
