from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.models.auth import RefreshToken, SecurityAuditEvent, User, UserProfile
from app.models.cart import OrderPreview
from app.repositories.transaction_repo import revoke_pending_authorizations_for_user
from app.schemas.auth import (
    AuthResponse,
    ChangePasswordRequest,
    LoginRequest,
    RegisterRequest,
    UserProfileUpdateRequest,
    UserPublic,
    UserUpdateRequest,
)


def _record_audit(
    db: Session,
    event_type: str,
    *,
    user_id: UUID | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
    metadata: dict | None = None,
) -> None:
    db.add(
        SecurityAuditEvent(
            user_id=user_id,
            event_type=event_type,
            ip_address=ip_address,
            user_agent=user_agent[:255] if user_agent else None,
            event_metadata=metadata,
        )
    )


def _issue_session_tokens(
    db: Session,
    user: User,
    *,
    family_id: UUID | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> tuple[str, int, str, RefreshToken]:
    settings = get_settings()
    access_token, expires_in = create_access_token(user.id, user.token_version)
    raw_refresh = generate_refresh_token()
    now = datetime.now(UTC)
    refresh_row = RefreshToken(
        user_id=user.id,
        family_id=family_id or uuid4(),
        token_hash=hash_refresh_token(raw_refresh),
        expires_at=now + timedelta(days=settings.refresh_token_expire_days),
        ip_address=ip_address,
        user_agent=user_agent[:255] if user_agent else None,
    )
    db.add(refresh_row)
    db.flush()
    return access_token, expires_in, raw_refresh, refresh_row


def register_user(
    db: Session,
    payload: RegisterRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> AuthResponse:
    existing = db.scalar(select(User).where(User.email == payload.email))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    user = User(
        email=payload.email,
        password_hash=hash_password(payload.password),
        display_name=payload.display_name,
        status="active",
        last_login_at=datetime.now(UTC),
    )
    db.add(user)
    db.flush()

    profile = UserProfile(user_id=user.id)
    db.add(profile)
    db.flush()

    access_token, expires_in, raw_refresh, _ = _issue_session_tokens(
        db, user, ip_address=ip_address, user_agent=user_agent
    )
    _record_audit(
        db,
        "register",
        user_id=user.id,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    db.commit()
    db.refresh(user)

    return AuthResponse(
        access_token=access_token,
        expires_in=expires_in,
        refresh_token=raw_refresh,
        user=UserPublic.model_validate(user),
    )


def authenticate_user(
    db: Session,
    payload: LoginRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> AuthResponse:
    user = db.scalar(select(User).where(User.email == payload.email))
    if user is None or not verify_password(payload.password, user.password_hash):
        _record_audit(
            db,
            "login_failed",
            user_id=user.id if user else None,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    if user.status != "active":
        _record_audit(
            db,
            "login_blocked_inactive",
            user_id=user.id,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    user.last_login_at = datetime.now(UTC)
    access_token, expires_in, raw_refresh, _ = _issue_session_tokens(
        db, user, ip_address=ip_address, user_agent=user_agent
    )
    _record_audit(
        db,
        "login_success",
        user_id=user.id,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    db.commit()
    db.refresh(user)

    return AuthResponse(
        access_token=access_token,
        expires_in=expires_in,
        refresh_token=raw_refresh,
        user=UserPublic.model_validate(user),
    )


def rotate_refresh_token(
    db: Session,
    raw_token: str,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> AuthResponse:
    token_hash = hash_refresh_token(raw_token)
    now = datetime.now(UTC)

    # Row-level lock prevents concurrent refresh race conditions
    stored = db.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == token_hash).with_for_update()
    )
    if stored is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token.",
        )

    if stored.revoked_at is not None:
        # Replay detected: revoke entire session family immediately
        db.execute(
            update(RefreshToken)
            .where(
                RefreshToken.family_id == stored.family_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        _record_audit(
            db,
            "refresh_reuse_detected",
            user_id=stored.user_id,
            ip_address=ip_address,
            user_agent=user_agent,
            metadata={"family_id": str(stored.family_id)},
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token.",
        )

    if stored.expires_at <= now:
        stored.revoked_at = now
        _record_audit(
            db,
            "refresh_expired",
            user_id=stored.user_id,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token.",
        )

    user = db.get(User, stored.user_id)
    if user is None or user.status != "active":
        stored.revoked_at = now
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token.",
        )

    access_token, expires_in, new_raw_refresh, new_row = _issue_session_tokens(
        db,
        user,
        family_id=stored.family_id,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    stored.revoked_at = now
    stored.replaced_by_id = new_row.id

    _record_audit(
        db,
        "refresh_rotated",
        user_id=user.id,
        ip_address=ip_address,
        user_agent=user_agent,
        metadata={"family_id": str(stored.family_id)},
    )
    db.commit()

    return AuthResponse(
        access_token=access_token,
        expires_in=expires_in,
        refresh_token=new_raw_refresh,
        user=UserPublic.model_validate(user),
    )


def logout_session(
    db: Session,
    raw_token: str | None,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> None:
    if not raw_token:
        return
    token_hash = hash_refresh_token(raw_token)
    stored = db.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == token_hash).with_for_update()
    )
    if stored is None:
        return
    now = datetime.now(UTC)
    db.execute(
        update(RefreshToken)
        .where(
            RefreshToken.family_id == stored.family_id,
            RefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    _record_audit(
        db,
        "logout",
        user_id=stored.user_id,
        ip_address=ip_address,
        user_agent=user_agent,
        metadata={"family_id": str(stored.family_id)},
    )
    db.commit()


def change_user_password(
    db: Session,
    user: User,
    payload: ChangePasswordRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> None:
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect.",
        )

    now = datetime.now(UTC)
    user.password_hash = hash_password(payload.new_password)
    user.token_version += 1

    db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    _record_audit(
        db,
        "password_changed",
        user_id=user.id,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    db.commit()


def update_user_account(db: Session, user: User, payload: UserUpdateRequest) -> User:
    user.display_name = payload.display_name
    db.commit()
    db.refresh(user)
    return user


def get_or_create_profile(db: Session, user_id: UUID) -> UserProfile:
    profile = db.get(UserProfile, user_id)
    if profile is None:
        profile = UserProfile(user_id=user_id)
        db.add(profile)
        db.commit()
        db.refresh(profile)
    return profile


def update_user_profile(
    db: Session,
    user: User,
    payload: UserProfileUpdateRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> UserProfile:
    profile = get_or_create_profile(db, user.id)
    profile.city = payload.city
    profile.delivery_address = payload.delivery_address
    profile.diet_preference = payload.diet_preference
    profile.jain_friendly = payload.jain_friendly
    profile.preferred_cuisines = payload.preferred_cuisines
    profile.allergen_preferences = payload.allergen_preferences
    profile.budget_paise = payload.budget_paise
    profile.profile_version += 1

    # Invalidate any active order previews bound to the previous profile version
    db.execute(
        update(OrderPreview)
        .where(OrderPreview.user_id == user.id, OrderPreview.status == "valid")
        .values(status="invalidated")
    )
    revoke_pending_authorizations_for_user(db, user.id, reason="PROFILE_UPDATED")

    _record_audit(
        db,
        "profile_updated",
        user_id=user.id,
        ip_address=ip_address,
        user_agent=user_agent,
        metadata={"profile_version": profile.profile_version},
    )
    db.commit()
    db.refresh(profile)
    return profile
