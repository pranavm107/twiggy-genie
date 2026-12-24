from __future__ import annotations

from fastapi import HTTPException
from mcp.server.mcpserver import Context, MCPServer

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
    confirm_primary_authorization,
    confirm_secondary_authorization,
    create_transaction_authorization,
)


def _to_mcp_auth_summary(
    tx_auth: TransactionAuthorizationResponse,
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
        order=tx_auth.order,
    )


def register_checkout_tools(mcp: MCPServer) -> None:
    @mcp.tool(
        name="preview_order",
        description=(
            "Generate an authoritative server-side order preview and non-executable "
            "TrustLedger approval reference. Requires out-of-band human approval."
        ),
    )
    def preview_order(
        params: PreviewOrderInput | None = None,
        ctx: Context | None = None,
    ) -> PreviewOrderOutput:
        req_params = params or PreviewOrderInput()
        try:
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
                return PreviewOrderOutput(
                    order_preview=order_preview,
                    transaction_authorization=_to_mcp_auth_summary(tx_auth),
                )
        except MCPDomainError as exc:
            raise exc.to_tool_error() from exc
        except HTTPException as exc:
            raise map_http_exception_to_tool_error(exc) from exc
        except Exception as exc:
            raise raise_mcp_error(MCPErrorCode.INTERNAL_ERROR, "Unexpected error.") from exc

    @mcp.tool(
        name="place_order",
        description=(
            "Execute a human-approved TrustLedger authorization using the token "
            "issued by out-of-band human approval. Never accepts LLM-inferred approval."
        ),
    )
    def place_order(
        params: PlaceOrderInput,
        ctx: Context | None = None,
    ) -> PlaceOrderOutput:
        if not params.confirmation_token and not params.secondary_confirmation_token:
            raise raise_mcp_error(
                MCPErrorCode.CONFIRMATION_REQUIRED,
                "An explicit confirmation_token from out-of-band human approval is required.",
            )

        try:
            with mcp_db_session() as db:
                user = authenticate_mcp_user(db, ctx)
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
