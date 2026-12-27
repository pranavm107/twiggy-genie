"""Canonical allergen definitions and alias normalization helpers."""

from __future__ import annotations

CANONICAL_ALLERGENS: tuple[str, ...] = (
    "dairy",
    "egg",
    "gluten",
    "peanut",
    "shellfish",
    "soy",
    "tree_nut",
)

_ALLERGEN_ALIASES: dict[str, str] = {
    "peanuts": "peanut",
    "peanut": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "tree_nuts": "tree_nut",
    "tree nuts": "tree_nut",
    "tree-nut": "tree_nut",
    "tree-nuts": "tree_nut",
    "tree_nut": "tree_nut",
    "nuts": "tree_nut",
    "eggs": "egg",
    "egg": "egg",
    "milk": "dairy",
    "dairy": "dairy",
    "lactose": "dairy",
    "wheat": "gluten",
    "gluten": "gluten",
    "soya": "soy",
    "soy": "soy",
    "soybean": "soy",
    "soybeans": "soy",
    "shellfish": "shellfish",
    "prawn": "shellfish",
    "prawns": "shellfish",
    "shrimp": "shellfish",
}


def normalize_allergen_code(raw: str) -> str:
    """Normalize an allergen string or alias to its canonical DB code."""
    cleaned = raw.strip().lower()
    return _ALLERGEN_ALIASES.get(cleaned, cleaned)


def normalize_allergen_set(values: list[str] | tuple[str, ...] | set[str]) -> tuple[str, ...]:
    """Normalize and deterministically sort a collection of allergen strings."""
    return tuple(sorted({normalize_allergen_code(v) for v in values if v and v.strip()}))

