from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.database.session import get_db
from app.models.auth import User
from app.schemas.cart import (
    AddCartItemRequest,
    CartResponse,
    CreateCartRequest,
    OrderPreviewResponse,
    UpdateCartItemRequest,
)
from app.services.cart_service import (
    add_item_to_cart,
    clear_active_cart,
    generate_order_preview,
    get_active_cart,
    get_or_create_cart,
    remove_cart_item,
    update_cart_item,
)

router = APIRouter(prefix="/api/v1/cart", tags=["cart"])


@router.post("", response_model=CartResponse, status_code=status.HTTP_200_OK)
def create_or_get_cart_endpoint(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    payload: CreateCartRequest | None = None,
) -> CartResponse:
    return get_or_create_cart(
        db,
        current_user,
        restaurant_id=payload.restaurant_id if payload else None,
    )


@router.get("", response_model=CartResponse)
def get_cart_endpoint(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> CartResponse:
    return get_active_cart(db, current_user)


@router.post("/items", response_model=CartResponse)
def add_cart_item_endpoint(
    payload: AddCartItemRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> CartResponse:
    return add_item_to_cart(db, current_user, payload)


@router.patch("/items/{item_id}", response_model=CartResponse)
def update_cart_item_endpoint(
    item_id: UUID,
    payload: UpdateCartItemRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> CartResponse:
    return update_cart_item(db, current_user, item_id, payload)


@router.delete("/items/{item_id}", response_model=CartResponse)
def delete_cart_item_endpoint(
    item_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> CartResponse:
    return remove_cart_item(db, current_user, item_id)


@router.delete("", response_model=CartResponse)
def clear_cart_endpoint(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> CartResponse:
    return clear_active_cart(db, current_user)


@router.post("/preview", response_model=OrderPreviewResponse)
def preview_cart_endpoint(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> OrderPreviewResponse:
    return generate_order_preview(db, current_user)
