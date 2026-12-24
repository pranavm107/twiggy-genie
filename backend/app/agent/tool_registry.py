from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.agent.safety import redact_sensitive_fields
from app.mcp.errors import map_http_exception_to_tool_error
from app.mcp.schemas import (
    AddToCartInput,
    CancelOrderInput,
    GetMenuInput,
    MCPTransactionAuthorizationSummary,
    PreviewOrderInput,
    PreviewOrderOutput,
    SearchRestaurantsInput,
    TrackOrderInput,
)
from app.models.auth import User
from app.schemas.cart import AddCartItemRequest
from app.schemas.transaction import TransactionPreviewRequest
from app.services.cart_service import (
    add_item_to_cart,
    generate_order_preview,
    get_active_cart,
)
from app.services.discovery_service import (
    discover_personalized_restaurants,
    discover_restaurants,
    get_restaurant_menu,
)
from app.services.order_lifecycle_service import (
    cancel_customer_order,
    get_customer_order_detail,
)
from app.services.transaction_authorization_service import create_transaction_authorization

ALLOWED_GENIE_TOOLS = frozenset(
    {
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "track_order",
        "cancel_order",
    }
)

BLOCKED_GENIE_TOOLS = frozenset(
    {
        "place_order",
        "approve_transaction",
        "confirm_primary_authorization",
        "confirm_secondary_authorization",
    }
)

_TOOL_LABELS: dict[str, str] = {
    "search_restaurants": "Searching restaurants",
    "get_menu": "Retrieving restaurant menu",
    "add_to_cart": "Updating your cart",
    "view_cart": "Reviewing your cart",
    "preview_order": "Preparing TrustLedger order preview",
    "track_order": "Retrieving order status",
    "cancel_order": "Requesting order cancellation",
}


class ToolPolicyViolationError(Exception):
    """Raised when the model attempts to invoke an unapproved or blocked tool."""


class ToolExecutionError(Exception):
    """Raised when tool argument validation or domain execution fails."""


def get_tool_label(tool_name: str) -> str:
    return _TOOL_LABELS.get(tool_name, f"Running {tool_name}")


def get_openai_tool_definitions() -> list[dict[str, Any]]:
    """Return OpenAI-format schemas strictly for the 7 allowlisted Genie tools."""
    specs = [
        (
            "search_restaurants",
            "Search restaurants by query, city, cuisine, price range, or saved user profile.",
            SearchRestaurantsInput.model_json_schema(),
        ),
        (
            "get_menu",
            "Retrieve a restaurant's menu with dietary, price, availability, and allergen info.",
            GetMenuInput.model_json_schema(),
        ),
        (
            "add_to_cart",
            "Add a dish to the authenticated user's cart using server-side pricing.",
            AddToCartInput.model_json_schema(),
        ),
        (
            "view_cart",
            "Retrieve the authenticated user's active cart and server-side totals.",
            {"type": "object", "properties": {}, "additionalProperties": False},
        ),
        (
            "preview_order",
            "Generate a TrustLedger order preview and non-executable human-approval reference.",
            PreviewOrderInput.model_json_schema(),
        ),
        (
            "track_order",
            "Retrieve persisted lifecycle status, items, and simulated ETA for an order.",
            TrackOrderInput.model_json_schema(),
        ),
        (
            "cancel_order",
            "Cancel an eligible order (confirmed or accepted) with a mandatory reason.",
            CancelOrderInput.model_json_schema(),
        ),
    ]
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": desc,
                "parameters": schema,
            },
        }
        for name, desc, schema in specs
    ]


def execute_genie_tool(
    db: Session,
    user: User,
    tool_name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Validate tool allowlist & arguments, execute shared domain service, and redact output."""
    if tool_name in BLOCKED_GENIE_TOOLS or tool_name not in ALLOWED_GENIE_TOOLS:
        raise ToolPolicyViolationError(
            f"Tool '{tool_name}' is not permitted for the Genie conversational model."
        )

    try:
        if tool_name == "search_restaurants":
            params = SearchRestaurantsInput.model_validate(arguments)
            if params.use_profile:
                res = discover_personalized_restaurants(
                    db,
                    user,
                    q=params.q,
                    city=params.city,
                    cuisine=params.cuisine,
                    operating_status=params.operating_status,
                    max_price_paise=params.max_price_paise,
                    sort_by=params.sort_by,
                    sort_order=params.sort_order,
                    page=params.page,
                    page_size=params.page_size,
                )
            else:
                res = discover_restaurants(
                    db,
                    q=params.q,
                    city=params.city,
                    cuisine=params.cuisine,
                    operating_status=params.operating_status,
                    min_price_paise=params.min_price_paise,
                    max_price_paise=params.max_price_paise,
                    sort_by=params.sort_by,
                    sort_order=params.sort_order,
                    page=params.page,
                    page_size=params.page_size,
                )
            return redact_sensitive_fields(res.model_dump(mode="json"))

        if tool_name == "get_menu":
            params = GetMenuInput.model_validate(arguments)
            res = get_restaurant_menu(
                db,
                params.restaurant_id,
                q=params.q,
                veg_type=params.veg_type,
                jain_friendly=params.jain_friendly,
                min_price_paise=params.min_price_paise,
                max_price_paise=params.max_price_paise,
                excluded_allergens=tuple(params.exclude_allergens),
                sort_by=params.sort_by,
                sort_order=params.sort_order,
                page=params.page,
                page_size=params.page_size,
            )
            return redact_sensitive_fields(res.model_dump(mode="json"))

        if tool_name == "add_to_cart":
            params = AddToCartInput.model_validate(arguments)
            res = add_item_to_cart(
                db,
                user,
                AddCartItemRequest(
                    dish_id=params.dish_id,
                    quantity=params.quantity,
                    expected_version=params.expected_version,
                ),
            )
            return redact_sensitive_fields(res.model_dump(mode="json"))

        if tool_name == "view_cart":
            if arguments:
                raise ToolExecutionError("view_cart does not accept arguments.")
            res = get_active_cart(db, user)
            return redact_sensitive_fields(res.model_dump(mode="json"))

        if tool_name == "preview_order":
            params = PreviewOrderInput.model_validate(arguments)
            order_preview = generate_order_preview(db, user)
            tx_auth = create_transaction_authorization(
                db,
                user,
                TransactionPreviewRequest(
                    order_preview_id=order_preview.preview_id,
                    delivery_address=params.delivery_address,
                    budget_paise=params.budget_paise,
                    idempotency_key=params.idempotency_key,
                ),
                initiated_via="mcp",
            )
            summary = MCPTransactionAuthorizationSummary(
                authorization_id=tx_auth.authorization_id,
                authorization_status=tx_auth.authorization_status,
                cart_id=tx_auth.cart_id,
                cart_version=tx_auth.cart_version,
                profile_version=tx_auth.profile_version,
                delivery_city=tx_auth.delivery_city,
                address_snapshot=tx_auth.address_snapshot,
                amount_paise=tx_auth.amount_paise,
                currency=tx_auth.currency,
                requires_secondary_confirmation=tx_auth.requires_secondary_confirmation,
                human_approval_required=True,
                approval_endpoint=f"/api/v1/transactions/{tx_auth.authorization_id}/approve",
                expires_at=tx_auth.expires_at,
                order=tx_auth.order,
            )
            out = PreviewOrderOutput(order_preview=order_preview, transaction_authorization=summary)
            return redact_sensitive_fields(out.model_dump(mode="json"))

        if tool_name == "track_order":
            params = TrackOrderInput.model_validate(arguments)
            res = get_customer_order_detail(db, params.order_id, user)
            return redact_sensitive_fields(res.model_dump(mode="json"))

        if tool_name == "cancel_order":
            params = CancelOrderInput.model_validate(arguments)
            res = cancel_customer_order(db, params.order_id, user, params.reason)
            return redact_sensitive_fields(res.model_dump(mode="json"))

    except ValidationError as exc:
        raise ToolExecutionError("Invalid tool arguments.") from exc
    except HTTPException as exc:
        tool_err = map_http_exception_to_tool_error(exc)
        raise ToolExecutionError(str(tool_err)) from exc

    raise ToolPolicyViolationError(f"Unsupported tool '{tool_name}'.")
