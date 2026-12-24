from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base


class ImportBatch(Base):
    """Audit record for each dataset ingestion run."""

    __tablename__ = "import_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_format: Mapped[str] = mapped_column(String(16), nullable=False)
    source_dir: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="running")
    dry_run: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    restaurants_processed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    restaurants_inserted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    restaurants_updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    dishes_processed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    dishes_inserted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    dishes_updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    invalid_records: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "source_format IN ('json', 'csv')",
            name="valid_source_format",
        ),
        CheckConstraint(
            "status IN ('running', 'completed', 'failed', 'dry_run')",
            name="valid_status",
        ),
        CheckConstraint("restaurants_processed >= 0", name="nonneg_rest_processed"),
        CheckConstraint("dishes_processed >= 0", name="nonneg_dish_processed"),
        CheckConstraint("invalid_records >= 0", name="nonneg_invalid_records"),
    )


class Cuisine(Base):
    """Normalized cuisine lookup table."""

    __tablename__ = "cuisines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    slug: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    restaurants: Mapped[list["Restaurant"]] = relationship(back_populates="cuisine")


class Restaurant(Base):
    """Restaurant entity preserving competition source IDs (e.g., R001)."""

    __tablename__ = "restaurants"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    city: Mapped[str] = mapped_column(String(80), nullable=False)
    cuisine_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cuisines.id", ondelete="RESTRICT"), nullable=False
    )
    description: Mapped[str] = mapped_column(Text, nullable=False)
    lat: Mapped[Decimal] = mapped_column(Numeric(9, 6), nullable=False)
    lng: Mapped[Decimal] = mapped_column(Numeric(9, 6), nullable=False)
    rating: Mapped[Decimal] = mapped_column(Numeric(2, 1), nullable=False)
    open_hours: Mapped[str] = mapped_column(String(32), nullable=False)
    is_open: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    operating_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="unknown", server_default="unknown"
    )
    price_band: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    search_vector: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(
            "to_tsvector('simple', coalesce(name, '') || ' ' || coalesce(city, ''))",
            persisted=True,
        ),
        nullable=False,
    )
    import_batch_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("import_batches.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    cuisine: Mapped["Cuisine"] = relationship(back_populates="restaurants")
    dishes: Mapped[list["Dish"]] = relationship(
        back_populates="restaurant", cascade="all, delete-orphan"
    )

    __table_args__ = (
        CheckConstraint("lat >= -90 AND lat <= 90", name="valid_lat"),
        CheckConstraint("lng >= -180 AND lng <= 180", name="valid_lng"),
        CheckConstraint("rating >= 0.0 AND rating <= 5.0", name="valid_rating"),
        CheckConstraint("price_band >= 1 AND price_band <= 4", name="valid_price_band"),
        CheckConstraint(
            "operating_status IN ('open', 'closed', 'unknown')",
            name="valid_operating_status",
        ),
        Index("ix_restaurants_city", "city"),
        Index("ix_restaurants_cuisine_id", "cuisine_id"),
        Index("ix_restaurants_city_cuisine_open", "city", "cuisine_id", "is_open"),
        Index("ix_restaurants_rating_desc", rating.desc()),
        Index(
            "ix_restaurants_name_trgm",
            "name",
            postgresql_using="gin",
            postgresql_ops={"name": "gin_trgm_ops"},
        ),
        Index("ix_restaurants_search_vector", "search_vector", postgresql_using="gin"),
    )


class Dish(Base):
    """Dish entity preserving competition source IDs (e.g., D0001) and integer paise."""

    __tablename__ = "dishes"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("restaurants.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    veg_type: Mapped[str] = mapped_column(String(16), nullable=False)
    jain_friendly: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    spice_level: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    price_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    prep_minutes: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    rating: Mapped[Decimal] = mapped_column(Numeric(2, 1), nullable=False)
    is_available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    availability_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="unknown", server_default="unknown"
    )
    allergen_metadata_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="unverified"
    )
    allergen_verification_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    allergen_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    search_vector: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed("to_tsvector('simple', coalesce(name, ''))", persisted=True),
        nullable=False,
    )
    import_batch_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("import_batches.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    restaurant: Mapped["Restaurant"] = relationship(back_populates="dishes")
    allergen_links: Mapped[list["DishAllergen"]] = relationship(
        back_populates="dish", cascade="all, delete-orphan"
    )

    __table_args__ = (
        CheckConstraint(
            "veg_type IN ('veg', 'egg', 'nonveg', 'unknown')",
            name="valid_veg_type",
        ),
        CheckConstraint("spice_level >= 0 AND spice_level <= 5", name="valid_spice_level"),
        CheckConstraint("price_paise > 0", name="positive_price_paise"),
        CheckConstraint("prep_minutes > 0", name="positive_prep_minutes"),
        CheckConstraint("rating >= 0.0 AND rating <= 5.0", name="valid_rating"),
        CheckConstraint(
            "availability_status IN ('available', 'unavailable', 'unknown')",
            name="valid_availability_status",
        ),
        CheckConstraint(
            "allergen_metadata_status IN ('verified_complete', 'partial', 'unverified')",
            name="valid_allergen_metadata_status",
        ),
        Index("ix_dishes_restaurant_id", "restaurant_id"),
        Index("ix_dishes_veg_type", "veg_type"),
        Index("ix_dishes_jain_friendly", "jain_friendly"),
        Index("ix_dishes_price_paise", "price_paise"),
        Index("ix_dishes_allergen_status", "allergen_metadata_status"),
        Index("ix_dishes_rest_veg_price", "restaurant_id", "veg_type", "price_paise"),
        Index(
            "ix_dishes_name_trgm",
            "name",
            postgresql_using="gin",
            postgresql_ops={"name": "gin_trgm_ops"},
        ),
        Index("ix_dishes_search_vector", "search_vector", postgresql_using="gin"),
    )


class Allergen(Base):
    """Normalized allergen master table."""

    __tablename__ = "allergens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    dish_links: Mapped[list["DishAllergen"]] = relationship(back_populates="allergen")


class DishAllergen(Base):
    """Association between dishes and allergens with explicit verification/presence status."""

    __tablename__ = "dish_allergens"

    dish_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("dishes.id", ondelete="CASCADE"), primary_key=True
    )
    allergen_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("allergens.id", ondelete="RESTRICT"), primary_key=True
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="present_declared")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    dish: Mapped["Dish"] = relationship(back_populates="allergen_links")
    allergen: Mapped["Allergen"] = relationship(back_populates="dish_links")

    __table_args__ = (
        CheckConstraint(
            "status IN ('present_declared', 'present_verified', 'absent_verified', 'unknown')",
            name="valid_dish_allergen_status",
        ),
        Index("ix_dish_allergens_allergen_dish", "allergen_id", "dish_id"),
    )
