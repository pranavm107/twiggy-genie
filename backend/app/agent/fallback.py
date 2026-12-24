from __future__ import annotations

import re
from typing import Any

from sqlalchemy.orm import Session

from app.agent.schemas import ToolExecutionSummary
from app.agent.tool_registry import ToolExecutionError, execute_genie_tool
from app.models.auth import User

_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
_PRICE_RE = re.compile(r"(?:under|below|max)\s*(?:₹|rs\.?|inr)?\s*(\d{2,5})", re.I)


def run_deterministic_fallback(
    db: Session,
    user: User,
    user_message: str,
) -> tuple[str, list[ToolExecutionSummary], dict[str, Any] | None]:
    """Safe deterministic fallback when the LLM provider is unavailable or errors."""
    lower = user_message.lower()
    tool_events: list[ToolExecutionSummary] = []

    if "cart" in lower and ("show" in lower or "view" in lower or "my" in lower):
        try:
            cart = execute_genie_tool(db, user, "view_cart", {})
            tool_events.append(
                ToolExecutionSummary(
                    tool_name="view_cart",
                    status="completed",
                    summary="Retrieved active cart.",
                )
            )
            items = cart.get("items") or []
            if not items:
                return (
                    "Your cart is currently empty. Ask me to search restaurants or view a menu.",
                    tool_events,
                    None,
                )
            lines = [
                f"- {it['dish_name']} x{it['quantity']} (₹{it['line_total_paise'] / 100:.2f})"
                for it in items
            ]
            total_rs = cart.get("subtotal_paise", 0) / 100
            return (
                "Here is your current cart (fallback mode):\n"
                + "\n".join(lines)
                + f"\nSubtotal: ₹{total_rs:.2f}",
                tool_events,
                None,
            )
        except ToolExecutionError as exc:
            tool_events.append(
                ToolExecutionSummary(tool_name="view_cart", status="failed", summary=str(exc))
            )

    if "preview" in lower or "checkout" in lower:
        try:
            preview = execute_genie_tool(db, user, "preview_order", {})
            tool_events.append(
                ToolExecutionSummary(
                    tool_name="preview_order",
                    status="completed",
                    summary="Generated TrustLedger order preview.",
                )
            )
            tx = preview["transaction_authorization"]
            total_rs = tx["amount_paise"] / 100
            return (
                f"Order preview ready (Total: ₹{total_rs:.2f}). "
                "Please review the details and click Confirm & Approve Order to place your order.",
                tool_events,
                preview,
            )
        except ToolExecutionError as exc:
            tool_events.append(
                ToolExecutionSummary(tool_name="preview_order", status="failed", summary=str(exc))
            )
            return (
                f"Could not generate order preview: {exc}",
                tool_events,
                None,
            )

    if "track" in lower:
        m = _UUID_RE.search(user_message)
        if m:
            try:
                order = execute_genie_tool(db, user, "track_order", {"order_id": m.group(0)})
                tool_events.append(
                    ToolExecutionSummary(
                        tool_name="track_order",
                        status="completed",
                        summary="Retrieved order status.",
                    )
                )
                return (
                    f"Order {order['id']} is currently '{order['status']}' "
                    f"(refund_status: {order['refund_status']}).",
                    tool_events,
                    None,
                )
            except ToolExecutionError as exc:
                tool_events.append(
                    ToolExecutionSummary(tool_name="track_order", status="failed", summary=str(exc))
                )
                return (f"Could not track order: {exc}", tool_events, None)

    if any(
        kw in lower for kw in ("find", "search", "restaurant", "food", "veg", "biryani", "dosa")
    ):
        search_args: dict[str, Any] = {"page_size": 5}
        for city in ("bengaluru", "bangalore", "coimbatore", "chennai", "mumbai", "delhi", "pune"):
            if city in lower:
                search_args["city"] = "Bengaluru" if city == "bangalore" else city.title()
                break
        if "south indian" in lower:
            search_args["cuisine"] = "South Indian"
        elif "north indian" in lower:
            search_args["cuisine"] = "North Indian"
        price_match = _PRICE_RE.search(lower)
        if price_match:
            search_args["max_price_paise"] = int(price_match.group(1)) * 100
        if "veg" in lower or "vegetarian" in lower:
            search_args["use_profile"] = True

        try:
            res = execute_genie_tool(db, user, "search_restaurants", search_args)
            tool_events.append(
                ToolExecutionSummary(
                    tool_name="search_restaurants",
                    status="completed",
                    summary="Searched restaurants via deterministic fallback.",
                )
            )
            items = res.get("items") or []
            if not items:
                return (
                    "No matching restaurants were found for those filters. "
                    "Try broadening your city, cuisine, or budget.",
                    tool_events,
                    None,
                )
            lines = [
                f"- {r['name']} ({r['city']}, {r['cuisine']}, rating {r['rating']})" for r in items
            ]
            return (
                "Here are matching restaurants from the catalogue (fallback mode):\n"
                + "\n".join(lines),
                tool_events,
                None,
            )
        except ToolExecutionError as exc:
            tool_events.append(
                ToolExecutionSummary(
                    tool_name="search_restaurants", status="failed", summary=str(exc)
                )
            )

    return (
        "Genie's conversational AI provider is temporarily unavailable, so I am running in "
        "deterministic fallback mode. You can ask me to search restaurants, view your cart, "
        "generate an order preview, or track an order by ID.",
        tool_events,
        None,
    )
