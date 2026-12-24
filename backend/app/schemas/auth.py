from __future__ import annotations

import re
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _validate_password_strength(value: str) -> str:
    if len(value) < 8 or len(value) > 128:
        raise ValueError("Password must be between 8 and 128 characters.")
    if not any(ch.isupper() for ch in value):
        raise ValueError("Password must include at least one uppercase letter.")
    if not any(ch.islower() for ch in value):
        raise ValueError("Password must include at least one lowercase letter.")
    if not any(ch.isdigit() for ch in value):
        raise ValueError("Password must include at least one digit.")
    return value


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=5, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field(min_length=1, max_length=120)

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not _EMAIL_RE.match(cleaned):
            raise ValueError("Invalid email address.")
        return cleaned

    @field_validator("display_name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Display name cannot be blank.")
        return cleaned

    @field_validator("password")
    @classmethod
    def _check_password(cls, value: str) -> str:
        return _validate_password_strength(value)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=5, max_length=255)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: str) -> str:
        return value.strip().lower()


class RefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    refresh_token: str | None = Field(default=None, min_length=16, max_length=256)


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def _check_new_password(cls, value: str) -> str:
        return _validate_password_strength(value)


class UserPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    display_name: str
    status: str
    created_at: datetime
    last_login_at: datetime | None = None


class AuthResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    refresh_token: str
    user: UserPublic


class UserUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str = Field(min_length=1, max_length=120)

    @field_validator("display_name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Display name cannot be blank.")
        return cleaned


class UserProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: UUID
    city: str | None = None
    delivery_address: str | None = None
    diet_preference: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    preferred_cuisines: list[str]
    allergen_preferences: list[str]
    budget_paise: int | None = None
    profile_version: int
    updated_at: datetime


class UserProfileUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    city: str | None = Field(default=None, max_length=80)
    delivery_address: str | None = Field(default=None, max_length=500)
    diet_preference: Literal["veg", "egg", "nonveg"] = "veg"
    jain_friendly: bool = False
    preferred_cuisines: list[str] = Field(default_factory=list, max_length=20)
    allergen_preferences: list[str] = Field(default_factory=list, max_length=20)
    budget_paise: int | None = Field(default=None, gt=0, le=50_000_000)

    @field_validator("city", "delivery_address")
    @classmethod
    def _strip_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("preferred_cuisines")
    @classmethod
    def _normalize_cuisines(cls, items: list[str]) -> list[str]:
        cleaned = [item.strip() for item in items if item.strip()]
        return list(dict.fromkeys(cleaned))

    @field_validator("allergen_preferences")
    @classmethod
    def _normalize_allergens(cls, items: list[str]) -> list[str]:
        cleaned = [item.strip().lower() for item in items if item.strip()]
        return list(dict.fromkeys(cleaned))

