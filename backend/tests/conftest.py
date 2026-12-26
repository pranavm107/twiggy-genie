"""Pytest session configuration enforcing dedicated test DB isolation and Neon safety."""

from __future__ import annotations

import os

import pytest

DEFAULT_TEST_DATABASE_URL = (
    "postgresql+psycopg://twiggy_app:local_app_dev_password@localhost:5433/twiggy_genie_test"
)
DEFAULT_TEST_MIGRATION_URL = (
    "postgresql+psycopg://twiggy:local_dev_password@localhost:5433/twiggy_genie_test"
)


def _assert_not_production_target(url: str, var_name: str) -> None:
    lowered = url.lower()
    if "neon.tech" in lowered:
        raise pytest.UsageError(
            f"Refusing to run pytest with production Neon URL in {var_name}."
        )


def pytest_configure(config: pytest.Config) -> None:
    """Force tests onto the dedicated local test database and block production Neon URLs."""
    if os.getenv("APP_ENV", "").lower() == "production":
        raise pytest.UsageError("Refusing to run pytest with APP_ENV=production.")

    explicit_db = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL") or ""
    explicit_mig = (
        os.getenv("TEST_MIGRATION_DATABASE_URL") or os.getenv("MIGRATION_DATABASE_URL") or ""
    )

    if explicit_db:
        _assert_not_production_target(explicit_db, "DATABASE_URL")
    if explicit_mig:
        _assert_not_production_target(explicit_mig, "MIGRATION_DATABASE_URL")

    os.environ["APP_ENV"] = "test"
    os.environ["DATABASE_URL"] = explicit_db or DEFAULT_TEST_DATABASE_URL
    os.environ["MIGRATION_DATABASE_URL"] = explicit_mig or DEFAULT_TEST_MIGRATION_URL

    from app.core.config import get_settings

    get_settings.cache_clear()

