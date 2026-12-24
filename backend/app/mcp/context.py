from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy.orm import Session

from app.database.session import SessionLocal


@contextmanager
def mcp_db_session() -> Iterator[Session]:
    """Yield a short-lived SQLAlchemy session per MCP tool invocation."""
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
