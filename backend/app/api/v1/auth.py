from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.core.rate_limit import require_rate_limit
from app.database.session import get_db
from app.models.auth import User
from app.schemas.auth import (
    AuthResponse,
    ChangePasswordRequest,
    LoginRequest,
    RefreshRequest,
    RegisterRequest,
    UserPublic,
)
from app.services.auth_service import (
    authenticate_user,
    change_user_password,
    logout_session,
    register_user,
    rotate_refresh_token,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _client_meta(request: Request) -> tuple[str | None, str | None]:
    ip = request.client.host if request.client else None
    ua = request.headers.get("user-agent")
    return ip, ua


def _set_refresh_cookie(response: Response, raw_token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=settings.refresh_cookie_name,
        value=raw_token,
        httponly=True,
        secure=settings.is_production,
        samesite=settings.refresh_cookie_samesite,
        max_age=settings.refresh_token_expire_days * 86400,
        path="/api/v1/auth",
    )


def _clear_refresh_cookie(response: Response) -> None:
    settings = get_settings()
    response.delete_cookie(
        key=settings.refresh_cookie_name,
        path="/api/v1/auth",
        httponly=True,
        secure=settings.is_production,
        samesite=settings.refresh_cookie_samesite,
    )


def _verify_cookie_origin(request: Request) -> None:
    """Validate Origin header when a browser sends the HttpOnly refresh cookie."""
    origin = request.headers.get("origin")
    if origin is None:
        return
    settings = get_settings()
    if origin not in settings.cors_origin_list:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Origin not allowed.",
        )


@router.post(
    "/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_rate_limit("auth_register"))],
)
def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
) -> AuthResponse:
    ip, ua = _client_meta(request)
    auth = register_user(db, payload, ip_address=ip, user_agent=ua)
    _set_refresh_cookie(response, auth.refresh_token)
    return auth


@router.post(
    "/login",
    response_model=AuthResponse,
    dependencies=[Depends(require_rate_limit("auth_login"))],
)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
) -> AuthResponse:
    ip, ua = _client_meta(request)
    auth = authenticate_user(db, payload, ip_address=ip, user_agent=ua)
    _set_refresh_cookie(response, auth.refresh_token)
    return auth


@router.post(
    "/refresh",
    response_model=AuthResponse,
    dependencies=[Depends(require_rate_limit("auth_refresh"))],
)
def refresh(
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    payload: RefreshRequest | None = None,
) -> AuthResponse:
    settings = get_settings()
    body_token = payload.refresh_token if payload else None
    cookie_token = request.cookies.get(settings.refresh_cookie_name)

    if body_token:
        raw_token = body_token
    elif cookie_token:
        _verify_cookie_origin(request)
        raw_token = cookie_token
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token missing.",
        )

    ip, ua = _client_meta(request)
    auth = rotate_refresh_token(db, raw_token, ip_address=ip, user_agent=ua)
    _set_refresh_cookie(response, auth.refresh_token)
    return auth


@router.post("/logout", status_code=status.HTTP_200_OK)
def logout(
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    payload: RefreshRequest | None = None,
) -> dict[str, str]:
    settings = get_settings()
    body_token = payload.refresh_token if payload else None
    cookie_token = request.cookies.get(settings.refresh_cookie_name)

    if cookie_token and not body_token:
        _verify_cookie_origin(request)

    raw_token = body_token or cookie_token
    ip, ua = _client_meta(request)
    logout_session(db, raw_token, ip_address=ip, user_agent=ua)
    _clear_refresh_cookie(response)
    return {"message": "Logged out successfully."}


@router.get("/me", response_model=UserPublic)
def me(current_user: Annotated[User, Depends(get_current_user)]) -> UserPublic:
    return UserPublic.model_validate(current_user)


@router.post(
    "/change-password",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_rate_limit("auth_change_password"))],
)
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, str]:
    ip, ua = _client_meta(request)
    change_user_password(db, current_user, payload, ip_address=ip, user_agent=ua)
    _clear_refresh_cookie(response)
    return {"message": "Password updated. Please log in again."}
