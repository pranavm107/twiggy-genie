"""Unit tests for PostgreSQL URL normalization and Neon pooling compatibility."""

from __future__ import annotations

from unittest.mock import MagicMock

from app.core.config import Settings, is_neon_pooled_url, normalize_postgres_url
from app.database.session import create_db_engine


def test_normalize_postgres_url_converts_standard_schemes() -> None:
    assert (
        normalize_postgres_url(
            "postgresql://user:pass@ep-demo-pooler.ap-southeast-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require"
        )
        == "postgresql+psycopg://user:pass@ep-demo-pooler.ap-southeast-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require"
    )
    assert (
        normalize_postgres_url("postgres://user:pass@localhost:5433/twiggy_genie")
        == "postgresql+psycopg://user:pass@localhost:5433/twiggy_genie"
    )
    already_psycopg = "postgresql+psycopg://twiggy_app:pw@localhost:5433/twiggy_genie"
    assert normalize_postgres_url(already_psycopg) == already_psycopg


def test_settings_normalizes_neon_database_url_and_preserves_ssl() -> None:
    cfg = Settings(
        APP_ENV="production",
        SECRET_KEY="s" * 40,
        DATABASE_URL="postgresql://twiggy_app:strong_pw@ep-demo-pooler.ap-southeast-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require",
        CORS_ORIGINS="https://twiggy-genie.vercel.app",
    )
    assert cfg.database_url.startswith("postgresql+psycopg://")
    assert "sslmode=require" in cfg.database_url
    assert "channel_binding=require" in cfg.database_url
    cfg.validate_production_settings()


def test_is_neon_pooled_url_detection() -> None:
    assert (
        is_neon_pooled_url(
            "postgresql+psycopg://u:p@ep-patient-dream-pooler.c-6.ap-southeast-1.aws.neon.tech/neondb?sslmode=require"
        )
        is True
    )
    assert (
        is_neon_pooled_url(
            "postgresql+psycopg://u:p@ep-patient-dream.c-6.ap-southeast-1.aws.neon.tech/neondb?sslmode=require"
        )
        is False
    )
    assert (
        is_neon_pooled_url("postgresql+psycopg://twiggy_app:pw@localhost:5433/twiggy_genie")
        is False
    )


def test_create_db_engine_pooled_vs_direct_and_begin_guards() -> None:
    pooled_url = (
        "postgresql://twiggy_app:pw@ep-demo-pooler.c-6.ap-southeast-1.aws.neon.tech/neondb"
        "?sslmode=require"
    )
    pooled_engine = create_db_engine(pooled_url)
    try:
        assert pooled_engine.url.drivername == "postgresql+psycopg"
        listeners = list(pooled_engine.dispatch.begin)
        assert len(listeners) >= 1

        mock_conn = MagicMock()
        for listener in listeners:
            listener(mock_conn)

        executed_sql = [call.args[0] for call in mock_conn.exec_driver_sql.call_args_list]
        assert "SET LOCAL TIME ZONE 'UTC'" in executed_sql
        assert any(sql.startswith("SET LOCAL statement_timeout = ") for sql in executed_sql)
    finally:
        pooled_engine.dispose()

    direct_url = "postgresql://twiggy_app:pw@localhost:5433/twiggy_genie"
    direct_engine = create_db_engine(direct_url)
    try:
        assert direct_engine.url.drivername == "postgresql+psycopg"
        assert len(direct_engine.dispatch.begin) >= 1
    finally:
        direct_engine.dispose()
