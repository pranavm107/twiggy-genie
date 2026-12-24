from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, verify_user_ownership
from app.database.session import get_db
from app.models.auth import User
from app.schemas.auth import (
    UserProfileResponse,
    UserProfileUpdateRequest,
    UserPublic,
    UserUpdateRequest,
)
from app.services.auth_service import (
    get_or_create_profile,
    update_user_account,
    update_user_profile,
)

router = APIRouter(prefix="/api/v1/users", tags=["users"])


@router.patch("/me", response_model=UserPublic)
def patch_me(
    payload: UserUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> UserPublic:
    updated = update_user_account(db, current_user, payload)
    return UserPublic.model_validate(updated)


@router.get("/me/profile", response_model=UserProfileResponse)
def get_my_profile(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> UserProfileResponse:
    profile = get_or_create_profile(db, current_user.id)
    return UserProfileResponse.model_validate(profile)


@router.put("/me/profile", response_model=UserProfileResponse)
def put_my_profile(
    payload: UserProfileUpdateRequest,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> UserProfileResponse:
    ip = request.client.host if request.client else None
    ua = request.headers.get("user-agent")
    profile = update_user_profile(db, current_user, payload, ip_address=ip, user_agent=ua)
    return UserProfileResponse.model_validate(profile)


@router.get("/{user_id}/profile", response_model=UserProfileResponse)
def get_user_profile_by_id(
    user_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> UserProfileResponse:
    verify_user_ownership(user_id, current_user)
    profile = get_or_create_profile(db, current_user.id)
    return UserProfileResponse.model_validate(profile)
