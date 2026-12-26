from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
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
from app.schemas.cart import MAX_ITEM_QUANTITY, AddCartItemRequest, UpdateCartItemRequest
from app.schemas.discovery import VegType
from app.schemas.transaction import TransactionPreviewRequest
from app.services.auth_service import get_or_create_profile
from app.services.cart_service import (
    add_item_to_cart,
    generate_order_preview,
    get_active_cart,
    remove_cart_item,
    update_cart_item,
)
from app.services.discovery_service import (
    discover_dishes,
    discover_personalized_dishes,
    discover_personalized_restaurants,
    discover_restaurants,
    get_restaurant_menu,
)
from app.services.order_lifecycle_service import (
    cancel_customer_order,
    get_customer_order_detail,
)
from app.services.transaction_authorization_service import (
    create_transaction_authorization,
    issue_mcp_confirmation_id_for_auth,
)

ALLOWED_GENIE_TOOLS = frozenset(
    {
        "search_restaurants",
        "search_dishes",
        "get_menu",
        "add_to_cart",
        "update_cart_item",
        "remove_from_cart",
        "view_cart",
        "preview_order",
        "track_order",
        "cancel_order",
    }
)


class GenieSearchDishesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    q: str | None = Field(default=None, min_length=1, max_length=100)
    city: str | None = Field(default=None, min_length=1, max_length=80)
    cuisine: str | None = Field(default=None, min_length=1, max_length=64)
    veg_type: VegType | None = None
    jain_friendly: bool | None = None
    min_rating: float | None = Field(default=None, ge=0.0, le=5.0)
    min_spice_level: int | None = Field(default=None, ge=0, le=5)
    max_spice_level: int | None = Field(default=None, ge=0, le=5)
    min_price_paise: int | None = Field(default=None, ge=1)
    max_price_paise: int | None = Field(default=None, ge=1)
    max_eta_minutes: int | None = Field(default=None, ge=1)
    exclude_allergens: list[str] = Field(default_factory=list, max_length=20)
    use_profile: bool = True
    sort_by: Literal["relevance", "price_paise", "rating", "prep_minutes", "name"] = "relevance"
    sort_order: Literal["asc", "desc"] = "desc"
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=10, ge=1, le=20)


class GenieUpdateCartItemInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: UUID | None = None
    dish_id: str | None = Field(default=None, min_length=1, max_length=16)
    quantity: int = Field(ge=1, le=MAX_ITEM_QUANTITY)
    expected_version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _require_target(self) -> GenieUpdateCartItemInput:
        if self.item_id is None and not self.dish_id:
            raise ValueError("Either item_id or dish_id must be provided.")
        return self


class GenieRemoveFromCartInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: UUID | None = None
    dish_id: str | None = Field(default=None, min_length=1, max_length=16)

    @model_validator(mode="after")
    def _require_target(self) -> GenieRemoveFromCartInput:
        if self.item_id is None and not self.dish_id:
            raise ValueError("Either item_id or dish_id must be provided.")
        return self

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
    "search_dishes": "Searching dishes across open restaurants",
    "get_menu": "Retrieving restaurant menu",
    "add_to_cart": "Updating your cart",
    "update_cart_item": "Updating item quantity in cart",
    "remove_from_cart": "Removing item from cart",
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
            "search_dishes",
            "Search dishes across open restaurants with city, cuisine, price, spice, ETA, "
            "dietary, Jain, and fail-closed allergen filters.",
            GenieSearchDishesInput.model_json_schema(),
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
            "update_cart_item",
            "Update the quantity of an existing item in the authenticated user's cart.",
            GenieUpdateCartItemInput.model_json_schema(),
        ),
        (
            "remove_from_cart",
            "Remove an item from the authenticated user's cart by item_id or dish_id.",
            GenieRemoveFromCartInput.model_json_schema(),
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
            if params.use_profile and db.get(User, user.id) is not None:
                res = discover_personalized_restaurants(
                    db,
                    user,
                    q=params.q,
                    city=params.city,
                    cuisine=params.cuisine,
                    operating_status=params.operating_status,
                    min_rating=params.min_rating,
                    veg_type=params.veg_type,
                    jain_friendly=params.jain_friendly,
                    max_price_paise=params.max_price_paise,
                    max_eta_minutes=params.max_eta_minutes,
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
                    min_rating=params.min_rating,
                    veg_type=params.veg_type,
                    jain_friendly=params.jain_friendly,
                    min_price_paise=params.min_price_paise,
                    max_price_paise=params.max_price_paise,
                    max_eta_minutes=params.max_eta_minutes,
                    sort_by=params.sort_by,
                    sort_order=params.sort_order,
                    page=params.page,
                    page_size=params.page_size,
                )
            return redact_sensitive_fields(res.model_dump(mode="json"))

        if tool_name == "search_dishes":
            params = GenieSearchDishesInput.model_validate(arguments)
            user_in_db = db.get(User, user.id) is not None
            profile = getattr(user, "profile", None)
            if profile is None and user_in_db:
                profile = get_or_create_profile(db, user.id)
            diet_pref = profile.diet_preference if profile is not None else "nonveg"
            jain_pref = bool(profile.jain_friendly) if profile is not None else False
            allergen_prefs = (profile.allergen_preferences or []) if profile is not None else []
            diet_strictness = {"veg": 3, "egg": 2, "nonveg": 1, "unknown": 0}
            if params.veg_type is not None and diet_strictness.get(
                params.veg_type, 0
            ) < diet_strictness.get(diet_pref, 0):
                raise HTTPException(
                    status_code=422,
                    detail="Request veg_type cannot weaken your saved dietary preference.",
                )
            if jain_pref and params.jain_friendly is False:
                raise HTTPException(
                    status_code=422,
                    detail="Request jain_friendly=false cannot weaken your saved Jain preference.",
                )
            merged_allergens = tuple(
                sorted(
                    {a.strip().lower() for a in allergen_prefs if a.strip()}
                    | {a.strip().lower() for a in params.exclude_allergens if a.strip()}
                )
            )
            if params.use_profile and params.min_price_paise is None and user_in_db:
                res = discover_personalized_dishes(
                    db,
                    user,
                    q=params.q,
                    city=params.city,
                    cuisine=params.cuisine,
                    veg_type=params.veg_type,
                    jain_friendly=params.jain_friendly,
                    min_rating=params.min_rating,
                    min_spice_level=params.min_spice_level,
                    max_spice_level=params.max_spice_level,
                    max_price_paise=params.max_price_paise,
                    max_eta_minutes=params.max_eta_minutes,
                    excluded_allergens=merged_allergens,
                    sort_by=params.sort_by,
                    sort_order=params.sort_order,
                    page=params.page,
                    page_size=params.page_size,
                )
            else:
                effective_veg = params.veg_type or (
                    diet_pref if diet_pref in ("veg", "egg") else None
                )
                effective_jain = True if jain_pref else params.jain_friendly
                res = discover_dishes(
                    db,
                    q=params.q,
                    city=params.city,
                    cuisine=params.cuisine,
                    veg_type=effective_veg,  # type: ignore[arg-type]
                    jain_friendly=effective_jain,
                    min_rating=params.min_rating,
                    min_spice_level=params.min_spice_level,
                    max_spice_level=params.max_spice_level,
                    min_price_paise=params.min_price_paise,
                    max_price_paise=params.max_price_paise,
                    max_eta_minutes=params.max_eta_minutes,
                    excluded_allergens=merged_allergens,
                    sort_by=params.sort_by,
                    sort_order=params.sort_order,
                    page=params.page,
                    page_size=params.page_size,
                )
            return redact_sensitive_fields(res.model_dump(mode="json"))

        if tool_name == "get_menu":
            params = GetMenuInput.model_validate(arguments)
            profile = get_or_create_profile(db, user.id)
            diet_strictness = {"veg": 3, "egg": 2, "nonveg": 1, "unknown": 0}
            effective_veg = params.veg_type
            if effective_veg is not None:
                if diet_strictness.get(effective_veg, 0) < diet_strictness.get(
                    profile.diet_preference, 0
                ):
                    raise HTTPException(
                        status_code=422,
                        detail="Request veg_type cannot weaken your saved dietary preference.",
                    )
            elif profile.diet_preference in ("veg", "egg"):
                effective_veg = profile.diet_preference  # type: ignore[assignment]

            if profile.jain_friendly and params.jain_friendly is False:
                raise HTTPException(
                    status_code=422,
                    detail="Request jain_friendly=false cannot weaken your saved Jain preference.",
                )
            effective_jain = (
                True if profile.jain_friendly else params.jain_friendly
            )
            merged_allergens = tuple(
                sorted(
                    {a.strip().lower() for a in profile.allergen_preferences if a.strip()}
                    | {a.strip().lower() for a in params.exclude_allergens if a.strip()}
                )
            )
            res = get_restaurant_menu(
                db,
                params.restaurant_id,
                q=params.q,
                veg_type=effective_veg,
                jain_friendly=effective_jain,
                min_rating=params.min_rating,
                min_spice_level=params.min_spice_level,
                max_spice_level=params.max_spice_level,
                min_price_paise=params.min_price_paise,
                max_price_paise=params.max_price_paise,
                max_eta_minutes=params.max_eta_minutes,
                excluded_allergens=merged_allergens,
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

        if tool_name == "update_cart_item":
            params = GenieUpdateCartItemInput.model_validate(arguments)
            target_item_id = params.item_id
            if target_item_id is None:
                cart = get_active_cart(db, user)
                match = next((it for it in cart.items if it.dish_id == params.dish_id), None)
                if match is None:
                    raise HTTPException(
                        status_code=404,
                        detail=f"Dish '{params.dish_id}' is not in your active cart.",
                    )
                target_item_id = match.id
            res = update_cart_item(
                db,
                user,
                target_item_id,
                UpdateCartItemRequest(
                    quantity=params.quantity,
                    expected_version=params.expected_version,
                ),
            )
            return redact_sensitive_fields(res.model_dump(mode="json"))

        if tool_name == "remove_from_cart":
            params = GenieRemoveFromCartInput.model_validate(arguments)
            target_item_id = params.item_id
            if target_item_id is None:
                cart = get_active_cart(db, user)
                match = next((it for it in cart.items if it.dish_id == params.dish_id), None)
                if match is None:
                    raise HTTPException(
                        status_code=404,
                        detail=f"Dish '{params.dish_id}' is not in your active cart.",
                    )
                target_item_id = match.id
            res = remove_cart_item(db, user, target_item_id)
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
            confirmation_id = issue_mcp_confirmation_id_for_auth(tx_auth, user.id)
            out = PreviewOrderOutput(
                confirmation_id=confirmation_id,
                order_preview=order_preview,
                transaction_authorization=summary,
            )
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
