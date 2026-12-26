from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import HTTPException
from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field, ValidationError

from app.mcp.auth import authenticate_mcp_user
from app.mcp.context import mcp_db_session
from app.mcp.errors import (
    MCPDomainError,
    MCPErrorCode,
    map_http_exception_to_tool_error,
    raise_mcp_error,
)
from app.mcp.schemas import (
    MCPTransactionAuthorizationSummary,
    PlaceOrderInput,
    PlaceOrderOutput,
    PreviewOrderInput,
    PreviewOrderOutput,
)
from app.schemas.transaction import (
    TransactionAuthorizationResponse,
    TransactionConfirmRequest,
    TransactionPreviewRequest,
    TransactionSecondaryConfirmRequest,
)
from app.services.cart_service import generate_order_preview
from app.services.transaction_authorization_service import (
    confirm_mcp_authorization,
    confirm_primary_authorization,
    confirm_secondary_authorization,
    create_transaction_authorization,
    issue_mcp_confirmation_id_for_auth,
)


def _to_mcp_auth_summary(
    tx_auth: TransactionAuthorizationResponse,
    *,
    secondary_confirmation_id: str | None = None,
) -> MCPTransactionAuthorizationSummary:
    """Strip raw confirmation tokens before returning authorization state to MCP/LLM."""
    return MCPTransactionAuthorizationSummary(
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
        human_approval_required=tx_auth.authorization_status
        in ("pending_primary", "pending_secondary"),
        approval_endpoint=f"/api/v1/transactions/{tx_auth.authorization_id}/approve",
        expires_at=tx_auth.expires_at,
        secondary_confirmation_id=secondary_confirmation_id,
        order=tx_auth.order,
    )


def register_checkout_tools(mcp: MCPServer) -> None:
    @mcp.tool(
        name="preview_order",
        description=(
            "Generate an authoritative server-side order preview and expiring, "
            "cart-bound confirmation_id for place_order."
        ),
    )
    def preview_order(
        delivery_address: Annotated[str | None, Field(min_length=5, max_length=500)] = None,
        budget_paise: Annotated[int | None, Field(gt=0, le=50_000_000)] = None,
        idempotency_key: Annotated[str | None, Field(min_length=8, max_length=128)] = None,
        ctx: Context | None = None,
    ) -> PreviewOrderOutput:
        try:
            req_params = PreviewOrderInput(
                delivery_address=delivery_address,
                budget_paise=budget_paise,
                idempotency_key=idempotency_key,
            )
            with mcp_db_session() as db:
                user = authenticate_mcp_user(db, ctx)
                order_preview = generate_order_preview(db, user)
                tx_req = TransactionPreviewRequest(
                    order_preview_id=order_preview.preview_id,
                    delivery_address=req_params.delivery_address,
                    budget_paise=req_params.budget_paise,
                    idempotency_key=req_params.idempotency_key,
                )
                tx_auth = create_transaction_authorization(db, user, tx_req, initiated_via="mcp")
                confirmation_id = issue_mcp_confirmation_id_for_auth(tx_auth, user.id)
                return PreviewOrderOutput(
                    confirmation_id=confirmation_id,
                    order_preview=order_preview,
                    transaction_authorization=_to_mcp_auth_summary(tx_auth),
                )
        except ValidationError as exc:
            raise raise_mcp_error(MCPErrorCode.INVALID_ARGUMENT, str(exc)) from exc
        except MCPDomainError as exc:
            raise exc.to_tool_error() from exc
        except HTTPException as exc:
            raise map_http_exception_to_tool_error(exc) from exc
        except Exception as exc:
            raise raise_mcp_error(MCPErrorCode.INTERNAL_ERROR, "Unexpected error.") from exc

    @mcp.tool(
        name="place_order",
        description=(
            "Execute a TrustLedger-authorized order using the unexpired confirmation_id "
            "returned by preview_order (or REST-approved confirmation_token). Orders above "
            "₹2,000 require explicit secondary_confirmation_id and confirm_high_value=true."
        ),
    )
    def place_order(
        confirmation_id: Annotated[str | None, Field(min_length=16, max_length=1024)] = None,
        secondary_confirmation_id: Annotated[
            str | None, Field(min_length=16, max_length=1024)
        ] = None,
        confirm_high_value: bool = False,
        authorization_id: UUID | None = None,
        confirmation_token: Annotated[str | None, Field(min_length=16, max_length=256)] = None,
        secondary_confirmation_token: Annotated[
            str | None, Field(min_length=16, max_length=256)
        ] = None,
        ctx: Context | None = None,
    ) -> PlaceOrderOutput:
        try:
            params = PlaceOrderInput(
                confirmation_id=confirmation_id,
                secondary_confirmation_id=secondary_confirmation_id,
                confirm_high_value=confirm_high_value,
                authorization_id=authorization_id,
                confirmation_token=confirmation_token,
                secondary_confirmation_token=secondary_confirmation_token,
            )
        except ValidationError as exc:
            raise raise_mcp_error(MCPErrorCode.INVALID_ARGUMENT, str(exc)) from exc

        has_mcp_id = bool(params.confirmation_id or params.secondary_confirmation_id)
        has_rest_tok = bool(
            params.authorization_id
            and (params.confirmation_token or params.secondary_confirmation_token)
        )
        if not has_mcp_id and not has_rest_tok:
            raise raise_mcp_error(
                MCPErrorCode.CONFIRMATION_REQUIRED,
                "A valid confirmation_id from preview_order (or REST-approved confirmation_token) "
                "is required.",
            )

        try:
            with mcp_db_session() as db:
                user = authenticate_mcp_user(db, ctx)
                if has_mcp_id:
                    res, sec_id = confirm_mcp_authorization(
                        db,
                        user,
                        confirmation_id=params.confirmation_id,
                        secondary_confirmation_id=params.secondary_confirmation_id,
                        confirm_high_value=params.confirm_high_value,
                    )
                    return _to_mcp_auth_summary(res, secondary_confirmation_id=sec_id)

                assert params.authorization_id is not None
                if params.confirmation_token and not params.secondary_confirmation_token:
                    res = confirm_primary_authorization(
                        db,
                        user,
                        params.authorization_id,
                        TransactionConfirmRequest(confirmation_token=params.confirmation_token),
                    )
                    return _to_mcp_auth_summary(res)
                if params.secondary_confirmation_token and not params.confirmation_token:
                    res = confirm_secondary_authorization(
                        db,
                        user,
                        params.authorization_id,
                        TransactionSecondaryConfirmRequest(
                            secondary_confirmation_token=params.secondary_confirmation_token
                        ),
                    )
                    return _to_mcp_auth_summary(res)

                primary_res = confirm_primary_authorization(
                    db,
                    user,
                    params.authorization_id,
                    TransactionConfirmRequest(confirmation_token=params.confirmation_token or ""),
                )
                if primary_res.authorization_status == "pending_secondary":
                    sec_res = confirm_secondary_authorization(
                        db,
                        user,
                        params.authorization_id,
                        TransactionSecondaryConfirmRequest(
                            secondary_confirmation_token=params.secondary_confirmation_token or ""
                        ),
                    )
                    return _to_mcp_auth_summary(sec_res)
                return _to_mcp_auth_summary(primary_res)
        except MCPDomainError as exc:
            raise exc.to_tool_error() from exc
        except HTTPException as exc:
            raise map_http_exception_to_tool_error(exc) from exc
        except Exception as exc:
            raise raise_mcp_error(MCPErrorCode.INTERNAL_ERROR, "Unexpected error.") from exc
