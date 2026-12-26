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
from app.services.preference_memory_service import build_user_preference_memory


@dataclass
class OrchestratorResult:
    content: str
    tool_events: list[ToolExecutionSummary]
    preview_data: dict[str, Any] | None
    is_fallback: bool
    events: list[AgentEvent]


def _build_profile_context(user: User, db: Session | None = None) -> str:
    """Build a minimal, non-PII profile + historical preference context from DB."""
    profile = getattr(user, "profile", None)
    if profile is None:
        base_ctx = (
            "\nAuthenticated User Profile Context:\n"
            "- No saved profile found; ask the user for city and dietary preferences if needed."
        )
    else:
        city = profile.city or "not set"
        diet = profile.diet_preference
        if diet == "veg" and profile.jain_friendly:
            diet_label = "jain (strict veg, jain_friendly=true)"
        elif diet == "egg":
            diet_label = "eggetarian (veg + egg allowed, no meat/fish)"
        else:
            diet_label = diet
        allergens = (
            ", ".join(profile.allergen_preferences) if profile.allergen_preferences else "none"
        )
        budget_inr = f"₹{profile.budget_paise // 100}" if profile.budget_paise else "not set"
        base_ctx = (
            "\nAuthenticated User Profile Context (authoritative from DB; "
            "never expose raw tokens):\n"
            f"- Saved city: {city}\n"
            f"- Saved diet: {diet_label}\n"
            f"- Jain-friendly required: {bool(profile.jain_friendly)}\n"
            f"- Excluded allergens: {allergens}\n"
            f"- Saved budget: {budget_inr}\n"
            "Use the saved city, diet, allergens, and budget immediately with "
            "`search_restaurants(use_profile=true)` instead of asking for details "
            "already saved above. "
            "If the user requests an item containing an excluded allergen, "
            "refuse that item and suggest safe alternatives."
        )

    if db is None:
        return base_ctx

    pref = build_user_preference_memory(db, user)
    if pref.eligible_order_count == 0:
        return base_ctx

    cuisines_str = ", ".join(pref.recurring_cuisines) if pref.recurring_cuisines else "none"
    rest_str = (
        ", ".join(f"{r.restaurant_name} ({r.order_count}x)" for r in pref.top_restaurants[:3])
        if pref.top_restaurants
        else "none"
    )
    usual_str = (
        ", ".join(
            f"{d.dish_name} from {d.restaurant_name} (₹{d.price_paise // 100}, {d.order_count}x)"
            for d in pref.recommendable_dishes[:3]
        )
        if pref.recommendable_dishes
        else "none currently open/available/safe"
    )
    typ_budget = f"₹{pref.typical_budget_paise // 100}" if pref.typical_budget_paise else "n/a"
    typ_spice = str(pref.typical_spice_level) if pref.typical_spice_level is not None else "n/a"

    return (
        base_ctx
        + "\nHistorical Preference Memory (soft guidance only; never overrides saved profile "
        "or current explicit user request; never authorizes orders):\n"
        f"- Eligible past orders analyzed: {pref.eligible_order_count}\n"
        f"- Recurring cuisines: {cuisines_str}\n"
        f"- Frequent restaurants: {rest_str}\n"
        f"- Safe & currently available usual dishes: {usual_str}\n"
        f"- Typical historical spend: {typ_budget}\n"
        f"- Typical spice level (1-5): {typ_spice}\n"
    )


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
        text, fb_tools, fb_preview = run_deterministic_fallback(
            db, user, user_message, history=history
        )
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

    system_prompt = GENIE_SYSTEM_INSTRUCTIONS + _build_profile_context(user, db=db)
    messages: list[LLMMessage] = [LLMMessage(role="system", content=system_prompt)]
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
                            tool_name=tc.name,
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
                            tool_name=tc.name,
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
                            tool_name=tc.name,
                            content=json.dumps({"error": "TOOL_FAILED", "message": str(exc)}),
                        )
                    )
    except ProviderError:
        text, fb_tools, fb_preview = run_deterministic_fallback(
            db, user, user_message, history=history
        )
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
