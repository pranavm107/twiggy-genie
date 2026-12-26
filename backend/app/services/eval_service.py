"""Evaluation user & token provisioning service reusing core JWT infrastructure."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy.orm import Session

from app.core.security import create_access_token, hash_password
from app.models.auth import SecurityAuditEvent, User, UserProfile
from app.schemas.eval import EvalDiet, EvalTokenRequest, EvalTokenResponse

_DIET_MAPPING: dict[EvalDiet, tuple[str, bool]] = {
    "veg": ("veg", False),
    "jain": ("veg", True),
    "eggetarian": ("egg", False),
    "nonveg": ("nonveg", False),
}

_ALLERGEN_ALIASES: dict[str, str] = {
    "peanuts": "peanut",
    "peanut": "peanut",
    "tree_nuts": "tree_nut",
    "tree nuts": "tree_nut",
    "tree-nut": "tree_nut",
    "tree_nut": "tree_nut",
    "nuts": "tree_nut",
    "eggs": "egg",
    "egg": "egg",
    "milk": "dairy",
    "dairy": "dairy",
    "wheat": "gluten",
    "gluten": "gluten",
    "soya": "soy",
    "soy": "soy",
    "shellfish": "shellfish",
}


def map_eval_diet(diet: EvalDiet) -> tuple[str, bool]:
    """Map official evaluation diet into internal (diet_preference, jain_friendly)."""
    return _DIET_MAPPING[diet]


def normalize_eval_allergen(raw: str) -> str:
    """Map common evaluation allergen names (e.g. 'peanuts') to canonical DB codes."""
    cleaned = raw.strip().lower()
    return _ALLERGEN_ALIASES.get(cleaned, cleaned)


def issue_evaluation_token(
    db: Session,
    payload: EvalTokenRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> EvalTokenResponse:
    """Create a fresh isolated evaluation user + profile and return a Bearer access token."""
    diet_preference, jain_friendly = map_eval_diet(payload.diet)
    allergens = list(dict.fromkeys(normalize_eval_allergen(a) for a in payload.allergens))
    budget_paise = payload.budget * 100 if payload.budget is not None else None

    user = User(
        email=f"eval.{uuid4().hex}@eval.twiggygenie.invalid",
        password_hash=hash_password(secrets.token_urlsafe(32)),
        display_name="Evaluation User",
        status="active",
        role="customer",
        last_login_at=datetime.now(UTC),
    )
    db.add(user)
    db.flush()

    profile = UserProfile(
        user_id=user.id,
        city=payload.city,
        delivery_address=f"{payload.city} City Center (Evaluation)",
        diet_preference=diet_preference,
        jain_friendly=jain_friendly,
        allergen_preferences=allergens,
        budget_paise=budget_paise,
    )
    db.add(profile)
    db.add(
        SecurityAuditEvent(
            user_id=user.id,
            event_type="eval_token_issued",
            ip_address=ip_address,
            user_agent=user_agent[:255] if user_agent else None,
            event_metadata={"diet": payload.diet, "city": payload.city},
        )
    )
    db.commit()

    access_token, _ = create_access_token(user.id, user.token_version)
    return EvalTokenResponse(token=access_token)

