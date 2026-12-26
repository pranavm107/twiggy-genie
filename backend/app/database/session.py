from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings, is_neon_pooled_url, normalize_postgres_url


def _register_transaction_guards(engine: Engine, statement_timeout_ms: int) -> None:
    """Enforce UTC timezone and statement_timeout per transaction via SET LOCAL.

    Using SET LOCAL on transaction begin works identically on direct PostgreSQL
    connections and Neon PgBouncer transaction-pooled endpoints.
    """
    timeout_ms = max(0, int(statement_timeout_ms))

    @event.listens_for(engine, "begin")
    def _set_local_session_guards(conn) -> None:
        conn.exec_driver_sql("SET LOCAL TIME ZONE 'UTC'")
        conn.exec_driver_sql(f"SET LOCAL statement_timeout = {timeout_ms}")


def create_db_engine(database_url: str | None = None) -> Engine:
    """Create a configured PostgreSQL SQLAlchemy engine."""
    settings = get_settings()
    url = normalize_postgres_url(database_url or settings.database_url)
    pooled = is_neon_pooled_url(url)

    connect_args: dict[str, str] = {}
    if not pooled:
        # Direct connections support startup options even outside explicit transactions.
        connect_args["options"] = (
            f"-c timezone=UTC -c statement_timeout={int(settings.db_statement_timeout_ms)}"
        )

    db_engine = create_engine(
        url,
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout,
        pool_recycle=settings.db_pool_recycle,
        connect_args=connect_args,
    )
    _register_transaction_guards(db_engine, settings.db_statement_timeout_ms)
    return db_engine


engine: Engine = create_db_engine()

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a request-scoped database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope() -> Generator[Session, None, None]:
    """Provide a transactional scope around a series of operations."""
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
