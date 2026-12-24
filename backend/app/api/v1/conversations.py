from __future__ import annotations

import asyncio
import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.agent.conversation_service import (
    create_conversation,
    delete_conversation,
    ensure_owned_conversation,
    get_conversation_detail,
    list_conversations,
    process_user_message,
)
from app.agent.events import AgentEvent
from app.agent.safety import redact_sensitive_fields
from app.agent.schemas import (
    ConversationDetailResponse,
    ConversationListResponse,
    ConversationMessageResponse,
    ConversationSummaryResponse,
    CreateConversationRequest,
    SendMessageRequest,
)
from app.api.deps import get_current_user
from app.database.session import SessionLocal, get_db
from app.models.auth import User

router = APIRouter(prefix="/api/v1/conversations", tags=["conversations"])


@router.post("", response_model=ConversationSummaryResponse, status_code=status.HTTP_201_CREATED)
def create_conversation_endpoint(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    payload: CreateConversationRequest | None = None,
) -> ConversationSummaryResponse:
    return create_conversation(db, current_user, title=payload.title if payload else None)


@router.get("", response_model=ConversationListResponse)
def list_conversations_endpoint(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> ConversationListResponse:
    return list_conversations(db, current_user, page=page, page_size=page_size)


@router.get("/{conversation_id}", response_model=ConversationDetailResponse)
def get_conversation_endpoint(
    conversation_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> ConversationDetailResponse:
    return get_conversation_detail(db, conversation_id, current_user)


@router.delete("/{conversation_id}")
def delete_conversation_endpoint(
    conversation_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, str]:
    return delete_conversation(db, conversation_id, current_user)


@router.post("/{conversation_id}/messages", response_model=ConversationMessageResponse)
async def send_message_endpoint(
    conversation_id: UUID,
    payload: SendMessageRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> ConversationMessageResponse:
    msg, _ = await process_user_message(
        db,
        conversation_id=conversation_id,
        user=current_user,
        content=payload.content,
    )
    return msg


@router.post("/{conversation_id}/stream")
async def stream_message_endpoint(
    conversation_id: UUID,
    payload: SendMessageRequest,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> StreamingResponse:
    ensure_owned_conversation(db, conversation_id, current_user)
    user_id = current_user.id

    queue: asyncio.Queue[tuple[AgentEvent, ConversationMessageResponse | None] | None] = (
        asyncio.Queue()
    )

    async def _on_event(ev: AgentEvent) -> None:
        await queue.put((ev, None))

    async def _worker() -> None:
        try:
            with SessionLocal() as stream_db:
                stream_user = stream_db.get(User, user_id)
                if stream_user is None:
                    await queue.put(
                        (
                            AgentEvent(
                                event="error",
                                data={"code": "INVALID_CREDENTIALS", "message": "User not found."},
                            ),
                            None,
                        )
                    )
                    return
                msg, _ = await process_user_message(
                    stream_db,
                    conversation_id=conversation_id,
                    user=stream_user,
                    content=payload.content,
                    on_event=_on_event,
                )
                await queue.put(
                    (
                        AgentEvent(
                            event="message_completed",
                            data={"is_fallback": msg.is_fallback},
                        ),
                        msg,
                    )
                )
        except HTTPException as exc:
            await queue.put(
                (
                    AgentEvent(
                        event="error",
                        data={"code": "REQUEST_REJECTED", "message": str(exc.detail)},
                    ),
                    None,
                )
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            await queue.put(
                (
                    AgentEvent(
                        event="error",
                        data={"code": "INTERNAL_ERROR", "message": "Stream processing failed."},
                    ),
                    None,
                )
            )
        finally:
            await queue.put(None)

    task = asyncio.create_task(_worker())

    async def _sse_generator():
        try:
            while True:
                if await request.is_disconnected():
                    task.cancel()
                    break
                item = await queue.get()
                if item is None:
                    break
                ev, final_msg = item
                # Skip duplicate message_completed emitted inside orchestrator before final_msg
                if ev.event == "message_completed" and final_msg is None:
                    continue
                data = redact_sensitive_fields(dict(ev.data))
                if ev.event == "message_completed" and final_msg is not None:
                    data["message"] = final_msg.model_dump(mode="json")
                yield f"event: {ev.event}\ndata: {json.dumps(data)}\n\n"
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        _sse_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
