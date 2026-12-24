from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.agent.events import AgentEvent
from app.agent.fallback import run_deterministic_fallback
from app.agent.instructions import GENIE_SYSTEM_INSTRUCTIONS
from app.agent.provider_factory import get_llm_provider
from app.agent.providers.base import LLMMessage, LLMProvider, ProviderError
from app.agent.safety import redact_sensitive_fields, sanitize_untrusted_text
from app.agent.schemas import ToolExecutionSummary
from app.agent.tool_registry import (
    ToolExecutionError,
    ToolPolicyViolationError,
    execute_genie_tool,
    get_openai_tool_definitions,
    get_tool_label,
)
from app.core.config import get_settings
from app.models.auth import User


@dataclass
class OrchestratorResult:
    content: str
    tool_events: list[ToolExecutionSummary]
    preview_data: dict[str, Any] | None
    is_fallback: bool
    events: list[AgentEvent]


async def run_genie_turn(
    db: Session,
    *,
    user: User,
    history: list[tuple[str, str]],
    user_message: str,
    provider: LLMProvider | None = None,
    on_event: Callable[[AgentEvent], Awaitable[None]] | None = None,
) -> OrchestratorResult:
    """Execute one Genie turn with bounded tool calls, safety redaction, and incremental events."""
    settings = get_settings()
    active_provider = provider if provider is not None else get_llm_provider(settings)
    events: list[AgentEvent] = []
    tool_events: list[ToolExecutionSummary] = []
    preview_data: dict[str, Any] | None = None

    async def _emit(ev: AgentEvent) -> None:
        events.append(ev)
        if on_event is not None:
            await on_event(ev)

    await _emit(AgentEvent(event="message_start", data={"role": "assistant"}))

    if active_provider is None:
        text, fb_tools, fb_preview = run_deterministic_fallback(db, user, user_message)
        for te in fb_tools:
            await _emit(
                AgentEvent(
                    event="tool_completed" if te.status == "completed" else "tool_failed",
                    data=te.model_dump(),
                )
            )
        if fb_preview is not None:
            await _emit(AgentEvent(event="preview_ready", data=fb_preview))
        await _emit(AgentEvent(event="text_delta", data={"delta": text}))
        await _emit(AgentEvent(event="message_completed", data={"is_fallback": True}))
        return OrchestratorResult(
            content=text,
            tool_events=fb_tools,
            preview_data=fb_preview,
            is_fallback=True,
            events=events,
        )

    messages: list[LLMMessage] = [LLMMessage(role="system", content=GENIE_SYSTEM_INSTRUCTIONS)]
    max_hist = settings.agent_max_history_messages
    for role, content in history[-max_hist:]:
        messages.append(LLMMessage(role=role, content=sanitize_untrusted_text(content)))
    messages.append(LLMMessage(role="user", content=sanitize_untrusted_text(user_message)))

    tools_schema = get_openai_tool_definitions()
    tool_calls_used = 0
    max_calls = settings.agent_max_tool_calls_per_turn

    try:
        while True:
            llm_resp = await active_provider.generate_turn(messages=messages, tools=tools_schema)
            if not llm_resp.tool_calls:
                final_text = sanitize_untrusted_text(llm_resp.content) or (
                    "I could not complete that request. Please try rephrasing."
                )
                if "?" in final_text and not tool_events:
                    await _emit(
                        AgentEvent(
                            event="clarification_required",
                            data={"question": final_text},
                        )
                    )
                await _emit(AgentEvent(event="text_delta", data={"delta": final_text}))
                await _emit(AgentEvent(event="message_completed", data={"is_fallback": False}))
                return OrchestratorResult(
                    content=final_text,
                    tool_events=tool_events,
                    preview_data=preview_data,
                    is_fallback=False,
                    events=events,
                )

            messages.append(
                LLMMessage(
                    role="assistant",
                    content=llm_resp.content,
                    tool_calls=llm_resp.tool_calls,
                )
            )

            for tc in llm_resp.tool_calls:
                tool_calls_used += 1
                if tool_calls_used > max_calls:
                    raise ProviderError("Tool call budget exceeded for this turn.")

                await _emit(
                    AgentEvent(
                        event="tool_started",
                        data={"tool_name": tc.name, "label": get_tool_label(tc.name)},
                    )
                )
                try:
                    result = execute_genie_tool(db, user, tc.name, tc.arguments)
                    safe_result = redact_sensitive_fields(result)
                    if tc.name == "preview_order":
                        preview_data = safe_result
                        await _emit(AgentEvent(event="preview_ready", data=safe_result))
                    summary = ToolExecutionSummary(
                        tool_name=tc.name,
                        status="completed",
                        summary=get_tool_label(tc.name),
                    )
                    tool_events.append(summary)
                    await _emit(AgentEvent(event="tool_completed", data=summary.model_dump()))
                    messages.append(
                        LLMMessage(
                            role="tool",
                            tool_call_id=tc.id,
                            content=json.dumps(
                                {
                                    "untrusted_catalogue_and_backend_data": safe_result,
                                }
                            ),
                        )
                    )
                except ToolPolicyViolationError as exc:
                    summary = ToolExecutionSummary(
                        tool_name=tc.name, status="blocked", summary=str(exc)
                    )
                    tool_events.append(summary)
                    await _emit(AgentEvent(event="tool_failed", data=summary.model_dump()))
                    messages.append(
                        LLMMessage(
                            role="tool",
                            tool_call_id=tc.id,
                            content=json.dumps({"error": "TOOL_BLOCKED", "message": str(exc)}),
                        )
                    )
                except ToolExecutionError as exc:
                    summary = ToolExecutionSummary(
                        tool_name=tc.name, status="failed", summary=str(exc)
                    )
                    tool_events.append(summary)
                    await _emit(AgentEvent(event="tool_failed", data=summary.model_dump()))
                    messages.append(
                        LLMMessage(
                            role="tool",
                            tool_call_id=tc.id,
                            content=json.dumps({"error": "TOOL_FAILED", "message": str(exc)}),
                        )
                    )
    except ProviderError:
        text, fb_tools, fb_preview = run_deterministic_fallback(db, user, user_message)
        all_tools = [*tool_events, *fb_tools]
        final_preview = fb_preview if fb_preview is not None else preview_data
        for te in fb_tools:
            await _emit(
                AgentEvent(
                    event="tool_completed" if te.status == "completed" else "tool_failed",
                    data=te.model_dump(),
                )
            )
        if final_preview is not None:
            await _emit(AgentEvent(event="preview_ready", data=final_preview))
        await _emit(AgentEvent(event="text_delta", data={"delta": text}))
        await _emit(AgentEvent(event="message_completed", data={"is_fallback": True}))
        return OrchestratorResult(
            content=text,
            tool_events=all_tools,
            preview_data=final_preview,
            is_fallback=True,
            events=events,
        )
