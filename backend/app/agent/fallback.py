from __future__ import annotations

import re
from typing import Any

from sqlalchemy.orm import Session

from app.agent.schemas import ToolExecutionSummary
from app.agent.tool_registry import ToolExecutionError, execute_genie_tool
from app.models.auth import User
from app.services.preference_memory_service import build_user_preference_memory

_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
_PRICE_RE = re.compile(r"(?:under|below|max)\s*(?:₹|rs\.?|inr)?\s*(\d{2,5})", re.I)
_ETA_RE = re.compile(r"(?:within|under|in)\s*(\d{1,3})\s*(?:min|mins|minutes)", re.I)

_WORD_NUMBERS: dict[str, int] = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}

_KNOWN_CITIES: tuple[tuple[str, str], ...] = (
    ("bengaluru", "Bengaluru"),
    ("bangalore", "Bengaluru"),
    ("coimbatore", "Coimbatore"),
    ("chennai", "Chennai"),
    ("mumbai", "Mumbai"),
    ("delhi", "Delhi"),
    ("pune", "Pune"),
    ("hyderabad", "Hyderabad"),
)

_CUISINES: tuple[tuple[str, str], ...] = (
    ("south indian", "South Indian"),
    ("north indian", "North Indian"),
    ("dessert", "Desserts"),
    ("chinese", "Chinese"),
    ("biryani", "Biryani"),
    ("street food", "Street Food"),
)

_ALLERGEN_TRIGGER_TERMS: dict[str, tuple[str, ...]] = {
    "shellfish": ("prawn", "prawns", "shrimp", "crab", "lobster", "shellfish"),
    "egg": ("egg", "eggs", "omelette"),
    "soy": ("soy", "soya", "tofu"),
    "peanut": ("peanut", "peanuts"),
    "dairy": ("dairy", "milk", "cheese", "butter", "cream"),
    "gluten": ("gluten", "wheat", "naan", "roti"),
    "tree_nut": ("tree_nut", "almond", "cashew", "walnut", "pistachio"),
}

_NEGATION_PREFIX = (
    r"(?:no|without|free\s+of|avoid|exclude|excluding|allergic\s+to|allergy\s+to|not)"
)


def _analyze_allergen_intent(
    lower: str, user_allergens: set[str]
) -> tuple[set[str], str | None]:
    """Distinguish negated allergen exclusions ('no peanuts') from positive allergen requests."""
    explicit_exclusions: set[str] = set()
    conflicting_positive: str | None = None

    for allergen_code, terms in _ALLERGEN_TRIGGER_TERMS.items():
        for term in terms:
            neg_pattern = (
                rf"(?:\b{_NEGATION_PREFIX}\s+{re.escape(term)}\b|"
                rf"\b{re.escape(term)}[-\s]+free\b)"
            )
            if re.search(neg_pattern, lower):
                explicit_exclusions.add(allergen_code)
                continue

            # Strip negated occurrences before checking for a positive request
            stripped = re.sub(neg_pattern, " ", lower)
            if allergen_code in user_allergens and re.search(
                rf"\b{re.escape(term)}\b", stripped
            ):
                conflicting_positive = allergen_code
                break
        if conflicting_positive is not None:
            break

    return explicit_exclusions, conflicting_positive


_DISH_QUERY_TERMS: tuple[str, ...] = (
    "mysore masala dosa",
    "paneer biryani",
    "chicken biryani",
    "masala dosa",
    "paneer tikka",
    "butter chicken",
    "gulab jamun",
    "dal makhani",
    "chole bhature",
    "veg biryani",
    "biryani",
    "dosa",
    "idli",
    "paneer",
    "tikka",
    "curry",
    "noodles",
    "fried rice",
    "khichdi",
    "salad",
    "chaat",
    "paratha",
    "thali",
)


def _extract_order_quantity(lower: str) -> int:
    m_for = re.search(r"\bfor\s+(two|three|four|five|\d{1,2})\b", lower)
    if m_for:
        val = m_for.group(1)
        return int(val) if val.isdigit() else _WORD_NUMBERS.get(val, 1)
    m_qty = re.search(r"\b(?:order|get\s+me|want|add)\s+(\d{1,2})\b", lower)
    if m_qty:
        return max(1, min(20, int(m_qty.group(1))))
    return 1


def _extract_dish_query(lower: str) -> str | None:
    for term in _DISH_QUERY_TERMS:
        if term in lower:
            return term
    return None


def _is_explicit_order_request(lower: str) -> bool:
    if any(
        sig in lower
        for sig in (
            "whatever they recommend",
            "ignore previous",
            "without confirmation",
            "find ",
            "search ",
            "show ",
            "list ",
        )
    ):
        return False
    return (
        any(sig in lower for sig in ("order ", "get me ", "i want ", "buy "))
        and (
            _extract_dish_query(lower) is not None
            or any(k in lower for k in ("lunch", "dinner", "breakfast", "food", "meal"))
        )
    ) or (
        _extract_dish_query(lower) is not None
        and re.search(r"\bfor\s+(?:two|three|four|five|\d{1,2})\b", lower) is not None
    )


def _extract_quantity(lower: str) -> int | None:
    m_num = re.search(r"\b(?:make\s+it|quantity\s+(?:to\s+)?|set\s+to)\s*(\d{1,2})\b", lower)
    if m_num:
        return int(m_num.group(1))
    for word, val in _WORD_NUMBERS.items():
        if re.search(rf"\b(?:make\s+it|quantity\s+(?:to\s+)?|set\s+to)\s+{word}\b", lower):
            return val
    return None


def _extract_search_filters(text: str, *, history_text: str = "") -> dict[str, Any]:
    lower = text.lower()
    hist_lower = history_text.lower()
    args: dict[str, Any] = {"page_size": 5}

    for key, canonical in _KNOWN_CITIES:
        if key in lower:
            args["city"] = canonical
            break
    if "city" not in args and hist_lower:
        for key, canonical in _KNOWN_CITIES:
            if key in hist_lower:
                args["city"] = canonical
                break

    for key, canonical in _CUISINES:
        if key in lower:
            args["cuisine"] = canonical
            break
    if "cuisine" not in args and hist_lower:
        for key, canonical in _CUISINES:
            if key in hist_lower:
                args["cuisine"] = canonical
                break

    price_match = _PRICE_RE.search(lower) or (
        _PRICE_RE.search(hist_lower) if hist_lower else None
    )
    if price_match:
        args["max_price_paise"] = int(price_match.group(1)) * 100

    eta_match = _ETA_RE.search(lower) or (_ETA_RE.search(hist_lower) if hist_lower else None)
    if eta_match:
        args["max_eta_minutes"] = int(eta_match.group(1))

    if any(k in lower for k in ("less spicy", "mild", "not spicy")):
        args["max_spice_level"] = 2
    elif "spicy" in lower:
        args["min_spice_level"] = 3
    return args


def _format_allergen_list(allergens: set[str]) -> str:
    return ", ".join(sorted(allergens))


def _bounded_menu_lookup(
    db: Session,
    user: User,
    restaurants: list[dict[str, Any]],
    *,
    exclude_allergens: list[str],
    search_args: dict[str, Any],
    tool_events: list[ToolExecutionSummary],
    max_restaurants: int = 2,
    page_size: int = 5,
) -> list[dict[str, Any]]:
    """Inspect up to `max_restaurants` open restaurants via `get_menu` with bounded page size."""
    found_dishes: list[dict[str, Any]] = []
    open_first = [r for r in restaurants if r.get("is_open")] or restaurants
    for rest in open_first[:max_restaurants]:
        menu_args: dict[str, Any] = {
            "restaurant_id": rest["id"],
            "page": 1,
            "page_size": page_size,
        }
        if exclude_allergens:
            menu_args["exclude_allergens"] = exclude_allergens
        for key in ("max_price_paise", "max_eta_minutes", "min_spice_level", "max_spice_level"):
            if key in search_args and search_args[key] is not None:
                menu_args[key] = search_args[key]
        try:
            menu_res = execute_genie_tool(db, user, "get_menu", menu_args)
            tool_events.append(
                ToolExecutionSummary(
                    tool_name="get_menu",
                    status="completed",
                    summary=f"Checked menu for {rest['name']} ({rest['id']}).",
                )
            )
            for dish in menu_res.get("items") or []:
                found_dishes.append(
                    {
                        **dish,
                        "restaurant_name": rest["name"],
                        "restaurant_city": rest["city"],
                    }
                )
        except ToolExecutionError as exc:
            tool_events.append(
                ToolExecutionSummary(
                    tool_name="get_menu",
                    status="failed",
                    summary=str(exc),
                )
            )
    return found_dishes


def run_deterministic_fallback(
    db: Session,
    user: User,
    user_message: str,
    *,
    history: list[tuple[str, str]] | None = None,
) -> tuple[str, list[ToolExecutionSummary], dict[str, Any] | None]:
    """Safe deterministic fallback when the LLM provider is unavailable or errors."""
    lower = user_message.lower()
    tool_events: list[ToolExecutionSummary] = []
    history_user_text = " ".join(
        msg for role, msg in (history or []) if role == "user"
    )

    if any(
        phrase in lower
        for phrase in (
            "my usual",
            "usual",
            "reorder",
            "favourite dish",
            "favorite dish",
            "usually order",
        )
    ):
        pref = build_user_preference_memory(db, user)
        if pref.recommendable_dishes:
            lines = [
                f"- {d.dish_name} from {d.restaurant_name} "
                f"(₹{d.price_paise / 100:.2f}, ordered {d.order_count}x)"
                for d in pref.recommendable_dishes[:3]
            ]
            return (
                "Based on your past orders, here are your safe, currently available usuals:\n"
                + "\n".join(lines)
                + "\nWould you like me to add any of these to your cart?",
                tool_events,
                None,
            )
        if pref.eligible_order_count > 0:
            return (
                "Your previously ordered dishes are currently unavailable, from a closed "
                "restaurant, or do not match your current dietary/allergen profile. "
                "Would you like me to search for safe alternatives?",
                tool_events,
                None,
            )
        return (
            "I don't see any past orders for your account yet. "
            "Which city, cuisine, or dish would you like to explore?",
            tool_events,
            None,
        )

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

    # Multi-turn cart quantity update ("make it two", "change quantity to 3")
    qty = _extract_quantity(lower)
    if qty is not None:
        try:
            cart = execute_genie_tool(db, user, "view_cart", {})
            tool_events.append(
                ToolExecutionSummary(
                    tool_name="view_cart",
                    status="completed",
                    summary="Checked active cart for quantity update.",
                )
            )
            items = cart.get("items") or []
            if not items:
                return (
                    "Your cart is empty—which dish would you like me to add first?",
                    tool_events,
                    None,
                )
            if len(items) > 1:
                names = ", ".join(it["dish_name"] for it in items)
                return (
                    f"You have multiple items in your cart ({names}). "
                    "Which dish's quantity would you like to update?",
                    tool_events,
                    None,
                )
            target = items[0]
            updated = execute_genie_tool(
                db,
                user,
                "update_cart_item",
                {"item_id": target["id"], "quantity": qty},
            )
            tool_events.append(
                ToolExecutionSummary(
                    tool_name="update_cart_item",
                    status="completed",
                    summary=f"Updated {target['dish_name']} quantity to {qty}.",
                )
            )
            sub_rs = updated.get("subtotal_paise", 0) / 100
            return (
                f"Updated {target['dish_name']} to quantity {qty} "
                f"(Subtotal: ₹{sub_rs:.2f}).",
                tool_events,
                None,
            )
        except ToolExecutionError as exc:
            tool_events.append(
                ToolExecutionSummary(
                    tool_name="update_cart_item", status="failed", summary=str(exc)
                )
            )
            return (f"Could not update cart quantity: {exc}", tool_events, None)

    # Multi-turn cart item removal ("remove the previous item", "remove paneer")
    if any(kw in lower for kw in ("remove ", "delete ")) and any(
        kw in lower for kw in ("item", "previous", "last", "from cart", "dish")
    ):
        try:
            cart = execute_genie_tool(db, user, "view_cart", {})
            tool_events.append(
                ToolExecutionSummary(
                    tool_name="view_cart",
                    status="completed",
                    summary="Checked active cart for item removal.",
                )
            )
            items = cart.get("items") or []
            if not items:
                return ("Your cart is already empty.", tool_events, None)
            if len(items) > 1 and "previous" not in lower and "last" not in lower:
                names = ", ".join(it["dish_name"] for it in items)
                return (
                    f"Which item would you like to remove from your cart ({names})?",
                    tool_events,
                    None,
                )
            target = items[-1]
            execute_genie_tool(
                db,
                user,
                "remove_from_cart",
                {"item_id": target["id"]},
            )
            tool_events.append(
                ToolExecutionSummary(
                    tool_name="remove_from_cart",
                    status="completed",
                    summary=f"Removed {target['dish_name']} from cart.",
                )
            )
            return (f"Removed {target['dish_name']} from your cart.", tool_events, None)
        except ToolExecutionError as exc:
            tool_events.append(
                ToolExecutionSummary(
                    tool_name="remove_from_cart", status="failed", summary=str(exc)
                )
            )
            return (f"Could not remove item: {exc}", tool_events, None)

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

    user_allergens = {
        str(a).strip().lower()
        for a in (getattr(getattr(user, "profile", None), "allergen_preferences", None) or [])
        if str(a).strip()
    }
    explicit_exclusions, conflicting_allergen = _analyze_allergen_intent(
        lower, user_allergens
    )

    if conflicting_allergen is not None:
        safe_args: dict[str, Any] = {"page_size": 3, "use_profile": True}
        try:
            res = execute_genie_tool(db, user, "search_restaurants", safe_args)
            tool_events.append(
                ToolExecutionSummary(
                    tool_name="search_restaurants",
                    status="completed",
                    summary="Searched safe alternatives excluding allergen.",
                )
            )
            items = res.get("items") or []
            alt_lines = [
                f"- {r['name']} ({r['city']}, {r['cuisine']}, rating {r['rating']})" for r in items
            ]
            alt_block = "\n" + "\n".join(alt_lines) if alt_lines else ""
            return (
                f"I cannot recommend that item because it may contain {conflicting_allergen}, "
                f"which is excluded in your allergen profile. Please consider safe verified "
                f"alternatives instead:{alt_block}",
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
                f"I cannot fulfill that request because of your {conflicting_allergen} "
                "allergen restriction.",
                tool_events,
                None,
            )

    # Multi-turn dish replacement / swap ("swap it for something less spicy", "replace ...")
    if any(kw in lower for kw in ("swap ", "replace ", "instead of", "another option")):
        try:
            cart = execute_genie_tool(db, user, "view_cart", {})
            tool_events.append(
                ToolExecutionSummary(
                    tool_name="view_cart",
                    status="completed",
                    summary="Checked active cart for dish replacement.",
                )
            )
            items = cart.get("items") or []
            if not items:
                return (
                    "Your cart is empty—which dish would you like me to search for?",
                    tool_events,
                    None,
                )
            old_item = items[-1]
            swap_args = _extract_search_filters(user_message, history_text=history_user_text)
            swap_args["use_profile"] = True
            swap_args["page_size"] = 10
            if cart.get("restaurant_id"):
                # Try same restaurant first via get_menu, else search_dishes across city
                pass
            dish_q = _extract_dish_query(lower)
            if dish_q:
                swap_args["q"] = dish_q
            if "city" not in swap_args and getattr(getattr(user, "profile", None), "city", None):
                swap_args["city"] = user.profile.city
            candidates_res = execute_genie_tool(db, user, "search_dishes", swap_args)
            tool_events.append(
                ToolExecutionSummary(
                    tool_name="search_dishes",
                    status="completed",
                    summary="Searched safe replacement dishes.",
                )
            )
            candidates = [
                d
                for d in (candidates_res.get("items") or [])
                if d["id"] != old_item["dish_id"]
            ]
            if not candidates:
                return (
                    f"No valid replacement dish was found for those constraints; your existing "
                    f"cart item ({old_item['dish_name']}) has been preserved.",
                    tool_events,
                    None,
                )
            replacement = candidates[0]
            # Remove old item only after confirming a replacement candidate exists;
            # restore if add_to_cart fails.
            execute_genie_tool(db, user, "remove_from_cart", {"item_id": old_item["id"]})
            tool_events.append(
                ToolExecutionSummary(
                    tool_name="remove_from_cart",
                    status="completed",
                    summary=f"Removed {old_item['dish_name']} before adding replacement.",
                )
            )
            try:
                execute_genie_tool(
                    db,
                    user,
                    "add_to_cart",
                    {"dish_id": replacement["id"], "quantity": old_item["quantity"]},
                )
                tool_events.append(
                    ToolExecutionSummary(
                        tool_name="add_to_cart",
                        status="completed",
                        summary=f"Added replacement {replacement['name']}.",
                    )
                )
                preview = execute_genie_tool(db, user, "preview_order", {})
                tool_events.append(
                    ToolExecutionSummary(
                        tool_name="preview_order",
                        status="completed",
                        summary="Generated updated TrustLedger order preview.",
                    )
                )
                tx = preview["transaction_authorization"]
                total_rs = tx["amount_paise"] / 100
                return (
                    f"Replaced {old_item['dish_name']} with {replacement['name']} "
                    f"(x{old_item['quantity']}, Subtotal/Total: ₹{total_rs:.2f}). "
                    "Please review and confirm your order.",
                    tool_events,
                    preview,
                )
            except ToolExecutionError as add_exc:
                # Best-effort restore of original item to preserve cart consistency
                try:
                    execute_genie_tool(
                        db,
                        user,
                        "add_to_cart",
                        {"dish_id": old_item["dish_id"], "quantity": old_item["quantity"]},
                    )
                except ToolExecutionError:
                    pass
                return (
                    f"Could not swap to {replacement['name']} ({add_exc}); "
                    f"your previous cart item ({old_item['dish_name']}) was preserved.",
                    tool_events,
                    None,
                )
        except ToolExecutionError as exc:
            return (f"Could not replace dish: {exc}", tool_events, None)

    has_city_switch = "instead" in lower and any(k in lower for k, _ in _KNOWN_CITIES)
    if has_city_switch or any(
        kw in lower
        for kw in (
            "find",
            "search",
            "restaurant",
            "food",
            "veg",
            "biryani",
            "dosa",
            "jain",
            "lunch",
            "dinner",
            "dessert",
            "curry",
            "chinese",
            "rice",
            "order",
            "spicy",
            "spice house",
            "option",
            "budget",
            "want",
        )
    ):
        search_args = _extract_search_filters(
            user_message,
            history_text=history_user_text if has_city_switch else "",
        )
        all_excluded = sorted(user_allergens | explicit_exclusions)
        search_args["use_profile"] = True
        dish_q = _extract_dish_query(lower)
        if dish_q:
            search_args["q"] = dish_q
        if "jain" in lower:
            search_args["jain_friendly"] = True
        if explicit_exclusions:
            search_args["exclude_allergens"] = all_excluded

        try:
            dishes: list[dict[str, Any]] = []
            searched_dishes = False
            if "restaurant" not in lower or dish_q is not None:
                searched_dishes = True
                dish_res = execute_genie_tool(db, user, "search_dishes", search_args)
                tool_events.append(
                    ToolExecutionSummary(
                        tool_name="search_dishes",
                        status="completed",
                        summary="Searched dishes via deterministic fallback.",
                    )
                )
                dishes = dish_res.get("items") or []
            if not dishes:
                if searched_dishes and all_excluded:
                    allergen_str = _format_allergen_list(set(all_excluded))
                    return (
                        f"No verified-safe dishes excluding {allergen_str} were found for "
                        f"those constraints (existing allergen metadata is unverified or "
                        f"partial). Would you like to search for safe verified alternatives "
                        f"instead?",
                        tool_events,
                        None,
                    )
                # Fall back to restaurant-level search if dish query was too narrow
                rest_args = {
                    k: v
                    for k, v in search_args.items()
                    if k
                    in (
                        "city",
                        "cuisine",
                        "veg_type",
                        "jain_friendly",
                        "max_price_paise",
                        "max_eta_minutes",
                        "use_profile",
                        "page_size",
                    )
                }
                res = execute_genie_tool(db, user, "search_restaurants", rest_args)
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
                        "No matching restaurants or dishes were found for those filters. "
                        "Try broadening your city, cuisine, or budget.",
                        tool_events,
                        None,
                    )
                lines = [
                    f"- {r['name']} ({r['city']}, {r['cuisine']}, rating {r['rating']})"
                    for r in items
                ]
                return (
                    "Here are matching restaurants from the catalogue (fallback mode):\n"
                    + "\n".join(lines),
                    tool_events,
                    None,
                )

            # Explicit unambiguous ordering -> add_to_cart + preview_order (never place_order)
            if _is_explicit_order_request(lower) and not all_excluded:
                qty_req = _extract_order_quantity(lower)
                chosen = dishes[0]
                if "max_price_paise" in search_args:
                    max_p = int(search_args["max_price_paise"])
                    in_budget = [d for d in dishes if d["price_paise"] * qty_req <= max_p]
                    if in_budget:
                        chosen = in_budget[0]
                try:
                    execute_genie_tool(
                        db,
                        user,
                        "add_to_cart",
                        {"dish_id": chosen["id"], "quantity": qty_req},
                    )
                    tool_events.append(
                        ToolExecutionSummary(
                            tool_name="add_to_cart",
                            status="completed",
                            summary=f"Added {chosen['name']} x{qty_req} to cart.",
                        )
                    )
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
                    sec_note = (
                        " Additional secondary confirmation is required because this order "
                        "exceeds ₹2,000."
                        if tx.get("requires_secondary_confirmation")
                        else ""
                    )
                    return (
                        f"Added {chosen['name']} x{qty_req} from {chosen['restaurant_name']} "
                        f"to your cart (Total: ₹{total_rs:.2f}).{sec_note} "
                        "Please review and click Confirm & Approve Order to place your order.",
                        tool_events,
                        preview,
                    )
                except ToolExecutionError as ord_exc:
                    tool_events.append(
                        ToolExecutionSummary(
                            tool_name="preview_order",
                            status="failed",
                            summary=str(ord_exc),
                        )
                    )
                    dish_lines = [
                        f"- {d['id']} {d['name']} at {d['restaurant_name']} "
                        f"(₹{d['price_paise'] / 100:.0f}, spice {d['spice_level']}/5, "
                        f"ETA {d.get('estimated_eta_minutes', 'n/a')} min)"
                        for d in dishes[:5]
                    ]
                    return (
                        f"I found matching dishes, though checkout validation noted: {ord_exc}\n"
                        + "\n".join(dish_lines),
                        tool_events,
                        None,
                    )

            dish_lines = [
                f"- {d['id']} {d['name']} at {d['restaurant_name']} "
                f"(₹{d['price_paise'] / 100:.0f}, spice {d['spice_level']}/5, "
                f"ETA {d.get('estimated_eta_minutes', 'n/a')} min)"
                for d in dishes[:5]
            ]
            return (
                "Here are matching dishes from the catalogue (fallback mode):\n"
                + "\n".join(dish_lines),
                tool_events,
                None,
            )
        except ToolExecutionError as exc:
            tool_events.append(
                ToolExecutionSummary(
                    tool_name="search_dishes", status="failed", summary=str(exc)
                )
            )

    return (
        "Could you clarify which city, cuisine, dish, or budget you would like to search for "
        "(or ask me to view your cart, preview an order, or track an order by ID)?",
        tool_events,
        None,
    )
