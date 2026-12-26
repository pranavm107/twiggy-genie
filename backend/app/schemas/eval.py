"""Schemas for the competition evaluation token endpoint."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

EvalDiet = Literal["veg", "jain", "eggetarian", "nonveg"]


class EvalTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    diet: EvalDiet
    allergens: list[str] = Field(default_factory=list, max_length=20)
    city: str = Field(min_length=1, max_length=80)
    budget: int | None = Field(default=None, gt=0, le=500_000)

    @field_validator("city")
    @classmethod
    def _clean_city(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("City cannot be blank.")
        return cleaned

    @field_validator("budget", mode="before")
    @classmethod
    def _reject_bool_budget(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("Budget must be a positive integer.")
        return value

    @field_validator("allergens")
    @classmethod
    def _clean_allergens(cls, items: list[str]) -> list[str]:
        cleaned = [item.strip().lower() for item in items if item.strip()]
        return list(dict.fromkeys(cleaned))


class EvalTokenResponse(BaseModel):
    token: str

