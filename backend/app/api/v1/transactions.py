from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.database.session import get_db
from app.models.auth import User
from app.schemas.transaction import (
    TransactionAuthorizationResponse,
    TransactionConfirmRequest,
    TransactionPreviewRequest,
    TransactionSecondaryConfirmRequest,
)
from app.services.transaction_authorization_service import (
    approve_transaction_by_human,
    confirm_primary_authorization,
    confirm_secondary_authorization,
    create_transaction_authorization,
    get_authorization_status,
)

router = APIRouter(prefix="/api/v1/transactions", tags=["transactions"])


@router.post(
    "/preview",
    response_model=TransactionAuthorizationResponse,
    status_code=status.HTTP_201_CREATED,
)
def preview_transaction_endpoint(
    payload: TransactionPreviewRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> TransactionAuthorizationResponse:
    return create_transaction_authorization(db, current_user, payload)


@router.post(
    "/{authorization_id}/confirm",
    response_model=TransactionAuthorizationResponse,
)
def confirm_transaction_endpoint(
    authorization_id: UUID,
    payload: TransactionConfirmRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> TransactionAuthorizationResponse:
    return confirm_primary_authorization(db, current_user, authorization_id, payload)


@router.post(
    "/{authorization_id}/confirm-secondary",
    response_model=TransactionAuthorizationResponse,
)
def confirm_secondary_transaction_endpoint(
    authorization_id: UUID,
    payload: TransactionSecondaryConfirmRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> TransactionAuthorizationResponse:
    return confirm_secondary_authorization(db, current_user, authorization_id, payload)


@router.post(
    "/{authorization_id}/approve",
    response_model=TransactionAuthorizationResponse,
)
def approve_transaction_endpoint(
    authorization_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> TransactionAuthorizationResponse:
    return approve_transaction_by_human(db, current_user, authorization_id)


@router.get(
    "/{authorization_id}",
    response_model=TransactionAuthorizationResponse,
)
def get_transaction_status_endpoint(
    authorization_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> TransactionAuthorizationResponse:
    return get_authorization_status(db, current_user, authorization_id)
