from __future__ import annotations

import argparse
import csv
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.allergens import CANONICAL_ALLERGENS, normalize_allergen_code
from app.database.session import SessionLocal
from app.models.catalog import (
    Allergen,
    Cuisine,
    Dish,
    DishAllergen,
    ImportBatch,
    Restaurant,
)


def _slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")


class RestaurantRecordIn(BaseModel):
    """Validated restaurant record from JSON or CSV."""

    id: str = Field(min_length=1, max_length=16)
    name: str = Field(min_length=1, max_length=160)
    city: str = Field(min_length=1, max_length=80)
    cuisine: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1)
    lat: Decimal = Field(ge=Decimal("-90"), le=Decimal("90"))
    lng: Decimal = Field(ge=Decimal("-180"), le=Decimal("180"))
    rating: Decimal = Field(ge=Decimal("0.0"), le=Decimal("5.0"))
    open_hours: str = Field(min_length=1, max_length=32)
    is_open: bool
    price_band: int = Field(ge=1, le=4)

    @field_validator("id", "name", "city", "cuisine", "description", "open_hours", mode="before")
    @classmethod
    def _strip_text(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("lat", "lng", mode="before")
    @classmethod
    def _quantize_coord(cls, value: Any) -> Decimal:
        return Decimal(str(value)).quantize(Decimal("0.000001"))

    @field_validator("rating", mode="before")
    @classmethod
    def _quantize_rating(cls, value: Any) -> Decimal:
        return Decimal(str(value)).quantize(Decimal("0.1"))


class DishRecordIn(BaseModel):
    """Validated dish record from JSON or CSV."""

    id: str = Field(min_length=1, max_length=16)
    restaurant_id: str = Field(min_length=1, max_length=16)
    name: str = Field(min_length=1, max_length=160)
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int = Field(ge=0, le=5)
    allergens: list[str] = Field(default_factory=list)
    price: int = Field(gt=0)
    prep_minutes: int = Field(gt=0)
    rating: Decimal = Field(ge=Decimal("0.0"), le=Decimal("5.0"))
    is_available: bool | None = None
    availability_status: Literal["available", "unavailable", "unknown"] | None = None

    @field_validator("id", "restaurant_id", "name", "veg_type", mode="before")
    @classmethod
    def _strip_text(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("allergens", mode="before")
    @classmethod
    def _parse_allergens(cls, value: Any) -> list[str]:
        if value is None or value == "":
            return []
        if isinstance(value, str):
            items = [normalize_allergen_code(part) for part in value.split(";") if part.strip()]
        elif isinstance(value, list):
            items = [normalize_allergen_code(str(part)) for part in value if str(part).strip()]
        else:
            raise ValueError("allergens must be a list or semicolon-delimited string")
        # Preserve deterministic order without duplicates
        return list(dict.fromkeys(items))

    @field_validator("rating", mode="before")
    @classmethod
    def _quantize_rating(cls, value: Any) -> Decimal:
        return Decimal(str(value)).quantize(Decimal("0.1"))

    @property
    def price_paise(self) -> int:
        return self.price * 100


@dataclass
class ValidationIssue:
    entity: str
    record_id: str | None
    row_index: int
    reason: str


@dataclass
class IngestionReport:
    batch_id: int | None = None
    source_format: str = "json"
    dry_run: bool = False
    restaurants_processed: int = 0
    restaurants_inserted: int = 0
    restaurants_updated: int = 0
    restaurants_unchanged: int = 0
    restaurants_skipped_conflict: int = 0
    dishes_processed: int = 0
    dishes_inserted: int = 0
    dishes_updated: int = 0
    dishes_unchanged: int = 0
    dishes_skipped_conflict: int = 0
    invalid_records: int = 0
    issues: list[ValidationIssue] = field(default_factory=list)

    def add_issue(self, entity: str, record_id: str | None, row_index: int, reason: str) -> None:
        self.invalid_records += 1
        if len(self.issues) < 200:
            self.issues.append(
                ValidationIssue(
                    entity=entity,
                    record_id=record_id,
                    row_index=row_index,
                    reason=reason,
                )
            )


def _iter_source_records(
    path: Path, source_format: Literal["json", "csv"]
) -> Iterator[dict[str, Any]]:
    if source_format == "json":
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, list):
            raise ValueError(f"Expected JSON array in {path}")
        yield from data
    else:
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            yield from reader


def _restaurant_matches(
    existing: Restaurant, incoming: RestaurantRecordIn, cuisine_id: int
) -> bool:
    return (
        existing.name == incoming.name
        and existing.city == incoming.city
        and existing.cuisine_id == cuisine_id
        and existing.description == incoming.description
        and existing.lat == incoming.lat
        and existing.lng == incoming.lng
        and existing.rating == incoming.rating
        and existing.open_hours == incoming.open_hours
        and existing.is_open == incoming.is_open
        and existing.price_band == incoming.price_band
    )


def _resolve_dish_availability(
    rec: DishRecordIn,
    default_availability_status: Literal["available", "unavailable", "unknown"],
) -> tuple[bool, Literal["available", "unavailable", "unknown"]]:
    """Derive (is_available, availability_status) without fabricating live stock.

    For the official static seed catalogue (`default_availability_status="available"`),
    `"available"` denotes catalogue eligibility for the demonstration menu rather than
    live kitchen inventory. Explicit `"unavailable"` / `"unknown"` or `is_available=False`
    values in source records are always preserved.
    """
    if rec.availability_status is not None:
        return (rec.availability_status == "available", rec.availability_status)
    if rec.is_available is False:
        return (False, "unavailable")
    return (default_availability_status == "available", default_availability_status)


def _expected_allergen_profile(
    allergen_codes: set[str],
    allergen_mode: Literal["strict", "official_declared_complete"],
) -> tuple[str, dict[str, str], str | None]:
    """Return (metadata_status, {code: link_status}, verification_source) for a dish.

    In 'strict' mode (default), positive declarations are marked 'partial' and empty arrays
    are marked 'unverified' (fail-closed).
    In 'official_declared_complete' mode, non-empty positive declarations from the official
    seed dataset establish 'verified_complete' across CANONICAL_ALLERGENS (present_declared vs
    absent_verified), while empty arrays remain 'unverified' because the dataset does not
    explicitly guarantee that [] means allergen-free.
    """
    if not allergen_codes:
        return ("unverified", {}, None)
    if allergen_mode == "official_declared_complete":
        links = {
            code: ("present_declared" if code in allergen_codes else "absent_verified")
            for code in CANONICAL_ALLERGENS
        }
        for code in allergen_codes:
            links.setdefault(code, "present_declared")
        return ("verified_complete", links, "official_dataset_declared_v1")
    return (
        "partial",
        {code: "present_declared" for code in allergen_codes},
        None,
    )


def _dish_matches(
    existing: Dish,
    incoming: DishRecordIn,
    allergen_codes: set[str],
    allergen_mode: Literal["strict", "official_declared_complete"] = "strict",
) -> bool:
    expected_status, expected_links, expected_source = _expected_allergen_profile(
        allergen_codes, allergen_mode
    )
    existing_links = {link.allergen.code: link.status for link in existing.allergen_links}
    return (
        existing.restaurant_id == incoming.restaurant_id
        and existing.name == incoming.name
        and existing.veg_type == incoming.veg_type
        and existing.jain_friendly == incoming.jain_friendly
        and existing.spice_level == incoming.spice_level
        and existing.price_paise == incoming.price_paise
        and existing.prep_minutes == incoming.prep_minutes
        and existing.rating == incoming.rating
        and existing.allergen_metadata_status == expected_status
        and existing.allergen_verification_source == expected_source
        and existing_links == expected_links
    )


def _get_or_create_cuisine(db: Session, cache: dict[str, Cuisine], name: str) -> Cuisine:
    if name in cache:
        return cache[name]
    existing = db.scalar(select(Cuisine).where(Cuisine.name == name))
    if existing is None:
        existing = Cuisine(name=name, slug=_slugify(name))
        db.add(existing)
        db.flush()
    cache[name] = existing
    return existing


def _get_or_create_allergen(db: Session, cache: dict[str, Allergen], code: str) -> Allergen:
    if code in cache:
        return cache[code]
    existing = db.scalar(select(Allergen).where(Allergen.code == code))
    if existing is None:
        display_name = code.replace("_", " ").title()
        existing = Allergen(code=code, display_name=display_name)
        db.add(existing)
        db.flush()
    cache[code] = existing
    return existing


def ingest_dataset(
    db: Session,
    data_dir: Path,
    source_format: Literal["json", "csv"] = "json",
    *,
    batch_size: int = 250,
    dry_run: bool = False,
    allow_updates: bool = False,
    default_availability_status: Literal["available", "unavailable", "unknown"] = "available",
    sync_availability: bool = False,
    allergen_mode: Literal["strict", "official_declared_complete"] = "strict",
) -> IngestionReport:
    """Validate and ingest restaurants and dishes into PostgreSQL idempotently."""
    restaurants_path = data_dir / f"restaurants.{source_format}"
    dishes_path = data_dir / f"dishes.{source_format}"

    if not restaurants_path.exists():
        raise FileNotFoundError(f"Missing restaurants file: {restaurants_path}")
    if not dishes_path.exists():
        raise FileNotFoundError(f"Missing dishes file: {dishes_path}")

    report = IngestionReport(source_format=source_format, dry_run=dry_run)

    batch = ImportBatch(
        source_format=source_format,
        source_dir=str(data_dir),
        status="dry_run" if dry_run else "running",
        dry_run=dry_run,
    )
    db.add(batch)
    db.flush()
    report.batch_id = batch.id

    savepoint = db.begin_nested() if dry_run else None

    try:
        cuisine_cache: dict[str, Cuisine] = {c.name: c for c in db.scalars(select(Cuisine)).all()}
        allergen_cache: dict[str, Allergen] = {
            a.code: a for a in db.scalars(select(Allergen)).all()
        }

        seen_restaurant_ids: set[str] = set()
        valid_restaurant_ids: set[str] = set(db.scalars(select(Restaurant.id)).all())

        # 1. Process restaurants in bounded batches
        pending_rests: list[RestaurantRecordIn] = []
        for idx, raw in enumerate(_iter_source_records(restaurants_path, source_format), start=1):
            report.restaurants_processed += 1
            raw_id = str(raw.get("id", "")).strip() or None
            try:
                rec = RestaurantRecordIn.model_validate(raw)
            except ValidationError as exc:
                report.add_issue("restaurant", raw_id, idx, exc.errors()[0]["msg"])
                continue

            if rec.id in seen_restaurant_ids:
                report.add_issue(
                    "restaurant",
                    rec.id,
                    idx,
                    f"Duplicate restaurant id in source: {rec.id}",
                )
                continue

            seen_restaurant_ids.add(rec.id)
            pending_rests.append(rec)

            if len(pending_rests) >= batch_size:
                _flush_restaurants(
                    db,
                    pending_rests,
                    cuisine_cache,
                    valid_restaurant_ids,
                    batch.id,
                    allow_updates,
                    report,
                )
                pending_rests.clear()

        if pending_rests:
            _flush_restaurants(
                db,
                pending_rests,
                cuisine_cache,
                valid_restaurant_ids,
                batch.id,
                allow_updates,
                report,
            )
            pending_rests.clear()

        # 2. Process dishes in bounded batches
        seen_dish_ids: set[str] = set()
        pending_dishes: list[DishRecordIn] = []
        for idx, raw in enumerate(_iter_source_records(dishes_path, source_format), start=1):
            report.dishes_processed += 1
            raw_id = str(raw.get("id", "")).strip() or None
            try:
                rec = DishRecordIn.model_validate(raw)
            except ValidationError as exc:
                report.add_issue("dish", raw_id, idx, exc.errors()[0]["msg"])
                continue

            if rec.id in seen_dish_ids:
                report.add_issue("dish", rec.id, idx, f"Duplicate dish id in source: {rec.id}")
                continue

            if rec.restaurant_id not in valid_restaurant_ids:
                report.add_issue(
                    "dish",
                    rec.id,
                    idx,
                    f"Referenced restaurant_id does not exist: {rec.restaurant_id}",
                )
                continue

            seen_dish_ids.add(rec.id)
            pending_dishes.append(rec)

            if len(pending_dishes) >= batch_size:
                _flush_dishes(
                    db,
                    pending_dishes,
                    allergen_cache,
                    batch.id,
                    allow_updates,
                    report,
                    default_availability_status=default_availability_status,
                    sync_availability=sync_availability,
                    allergen_mode=allergen_mode,
                )
                pending_dishes.clear()

        if pending_dishes:
            _flush_dishes(
                db,
                pending_dishes,
                allergen_cache,
                batch.id,
                allow_updates,
                report,
                default_availability_status=default_availability_status,
                sync_availability=sync_availability,
                allergen_mode=allergen_mode,
            )
            pending_dishes.clear()

        if savepoint is not None:
            savepoint.rollback()

        batch.status = "dry_run" if dry_run else "completed"
        batch.restaurants_processed = report.restaurants_processed
        batch.restaurants_inserted = report.restaurants_inserted
        batch.restaurants_updated = report.restaurants_updated
        batch.dishes_processed = report.dishes_processed
        batch.dishes_inserted = report.dishes_inserted
        batch.dishes_updated = report.dishes_updated
        batch.invalid_records = report.invalid_records
        batch.error_summary = (
            {
                "issues": [
                    {
                        "entity": i.entity,
                        "record_id": i.record_id,
                        "row_index": i.row_index,
                        "reason": i.reason,
                    }
                    for i in report.issues
                ]
            }
            if report.issues
            else None
        )
        batch.completed_at = datetime.now(UTC)
        db.flush()
        return report

    except Exception as exc:
        if savepoint is not None and savepoint.is_active:
            savepoint.rollback()
        batch.status = "failed"
        batch.error_summary = {"fatal_error": str(exc)}
        batch.completed_at = datetime.now(UTC)
        db.flush()
        raise


def _flush_restaurants(
    db: Session,
    records: list[RestaurantRecordIn],
    cuisine_cache: dict[str, Cuisine],
    valid_restaurant_ids: set[str],
    batch_id: int,
    allow_updates: bool,
    report: IngestionReport,
) -> None:
    ids = [r.id for r in records]
    existing_map = {
        r.id: r for r in db.scalars(select(Restaurant).where(Restaurant.id.in_(ids))).all()
    }

    for rec in records:
        cuisine = _get_or_create_cuisine(db, cuisine_cache, rec.cuisine)
        existing = existing_map.get(rec.id)
        if existing is None:
            db.add(
                Restaurant(
                    id=rec.id,
                    name=rec.name,
                    city=rec.city,
                    cuisine_id=cuisine.id,
                    description=rec.description,
                    lat=rec.lat,
                    lng=rec.lng,
                    rating=rec.rating,
                    open_hours=rec.open_hours,
                    is_open=rec.is_open,
                    operating_status="open" if rec.is_open else "closed",
                    price_band=rec.price_band,
                    import_batch_id=batch_id,
                )
            )
            valid_restaurant_ids.add(rec.id)
            report.restaurants_inserted += 1
        elif _restaurant_matches(existing, rec, cuisine.id):
            report.restaurants_unchanged += 1
        elif allow_updates:
            existing.name = rec.name
            existing.city = rec.city
            existing.cuisine_id = cuisine.id
            existing.description = rec.description
            existing.lat = rec.lat
            existing.lng = rec.lng
            existing.rating = rec.rating
            existing.open_hours = rec.open_hours
            existing.is_open = rec.is_open
            existing.operating_status = "open" if rec.is_open else "closed"
            existing.price_band = rec.price_band
            existing.import_batch_id = batch_id
            report.restaurants_updated += 1
        else:
            report.restaurants_skipped_conflict += 1
            report.add_issue(
                "restaurant",
                rec.id,
                0,
                f"Existing restaurant {rec.id} differs from source; skipped (allow_updates=False)",
            )

    db.flush()


def _flush_dishes(
    db: Session,
    records: list[DishRecordIn],
    allergen_cache: dict[str, Allergen],
    batch_id: int,
    allow_updates: bool,
    report: IngestionReport,
    *,
    default_availability_status: Literal["available", "unavailable", "unknown"] = "available",
    sync_availability: bool = False,
    allergen_mode: Literal["strict", "official_declared_complete"] = "strict",
) -> None:
    ids = [d.id for d in records]
    existing_map = {d.id: d for d in db.scalars(select(Dish).where(Dish.id.in_(ids))).all()}
    verified_at = datetime.now(UTC)

    for rec in records:
        allergen_codes = set(rec.allergens)
        metadata_status, expected_links, verification_source = _expected_allergen_profile(
            allergen_codes, allergen_mode
        )
        is_avail, avail_status = _resolve_dish_availability(rec, default_availability_status)
        existing = existing_map.get(rec.id)

        if existing is None:
            dish = Dish(
                id=rec.id,
                restaurant_id=rec.restaurant_id,
                name=rec.name,
                veg_type=rec.veg_type,
                jain_friendly=rec.jain_friendly,
                spice_level=rec.spice_level,
                price_paise=rec.price_paise,
                prep_minutes=rec.prep_minutes,
                rating=rec.rating,
                is_available=is_avail,
                availability_status=avail_status,
                allergen_metadata_status=metadata_status,
                allergen_verification_source=verification_source,
                allergen_verified_at=verified_at if verification_source else None,
                import_batch_id=batch_id,
            )
            db.add(dish)
            for code, link_status in sorted(expected_links.items()):
                allergen = _get_or_create_allergen(db, allergen_cache, code)
                db.add(
                    DishAllergen(
                        dish_id=rec.id,
                        allergen_id=allergen.id,
                        status=link_status,
                    )
                )
            report.dishes_inserted += 1
        elif _dish_matches(existing, rec, allergen_codes, allergen_mode):
            report.dishes_unchanged += 1
        elif allow_updates:
            existing.restaurant_id = rec.restaurant_id
            existing.name = rec.name
            existing.veg_type = rec.veg_type
            existing.jain_friendly = rec.jain_friendly
            existing.spice_level = rec.spice_level
            existing.price_paise = rec.price_paise
            existing.prep_minutes = rec.prep_minutes
            existing.rating = rec.rating
            existing.allergen_metadata_status = metadata_status
            existing.allergen_verification_source = verification_source
            existing.allergen_verified_at = verified_at if verification_source else None
            if (
                sync_availability
                or rec.availability_status is not None
                or rec.is_available is False
            ):
                existing.is_available = is_avail
                existing.availability_status = avail_status
            existing.import_batch_id = batch_id
            existing.allergen_links.clear()
            db.flush()
            for code, link_status in sorted(expected_links.items()):
                allergen = _get_or_create_allergen(db, allergen_cache, code)
                existing.allergen_links.append(
                    DishAllergen(
                        dish_id=rec.id,
                        allergen_id=allergen.id,
                        status=link_status,
                    )
                )
            report.dishes_updated += 1
        else:
            report.dishes_skipped_conflict += 1
            report.add_issue(
                "dish",
                rec.id,
                0,
                f"Existing dish {rec.id} differs from source; skipped (allow_updates=False)",
            )

    db.flush()


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest Twiggy Genie dataset into PostgreSQL.")
    parser.add_argument("--data-dir", type=Path, default=Path("../data"))
    parser.add_argument("--format", choices=["json", "csv"], default="json")
    parser.add_argument("--batch-size", type=int, default=250)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--allow-updates", action="store_true")
    parser.add_argument(
        "--default-availability",
        choices=["available", "unavailable", "unknown"],
        default="available",
    )
    parser.add_argument("--sync-availability", action="store_true")
    parser.add_argument(
        "--allergen-mode",
        choices=["strict", "official_declared_complete"],
        default="strict",
        help=(
            "strict (default): fail-closed partial/unverified; "
            "official_declared_complete: treat non-empty official dataset allergen lists "
            "as complete across the 7 canonical allergens while keeping [] unverified."
        ),
    )
    args = parser.parse_args()

    with SessionLocal() as db:
        report = ingest_dataset(
            db,
            args.data_dir,
            source_format=args.format,
            batch_size=args.batch_size,
            dry_run=args.dry_run,
            allow_updates=args.allow_updates,
            default_availability_status=args.default_availability,
            sync_availability=args.sync_availability,
            allergen_mode=args.allergen_mode,
        )
        db.commit()

    print(
        json.dumps(
            {
                "batch_id": report.batch_id,
                "source_format": report.source_format,
                "dry_run": report.dry_run,
                "restaurants_processed": report.restaurants_processed,
                "restaurants_inserted": report.restaurants_inserted,
                "restaurants_updated": report.restaurants_updated,
                "restaurants_unchanged": report.restaurants_unchanged,
                "dishes_processed": report.dishes_processed,
                "dishes_inserted": report.dishes_inserted,
                "dishes_updated": report.dishes_updated,
                "dishes_unchanged": report.dishes_unchanged,
                "invalid_records": report.invalid_records,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
