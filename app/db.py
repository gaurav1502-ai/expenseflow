"""Database wiring for ExpenseFlow.

Provides the SQLAlchemy engine (SQLite, file ``expenseflow.db``), a session
factory, the declarative ``Base`` that every ORM model inherits from, a
FastAPI ``get_db`` dependency, and ``init_db`` to create all tables.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

# Load environment variables from a local .env if present (secrets, DB URL).
load_dotenv()

# SQLite file lives at the project root by default; overridable via env so
# tests can point at an in-memory or throwaway database.
DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///./expenseflow.db")

# ``check_same_thread=False`` is required for SQLite under a threaded ASGI
# server (Uvicorn), where a connection may be used across worker threads.
_connect_args: dict[str, object] = (
    {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
)

engine: Engine = create_engine(DATABASE_URL, connect_args=_connect_args)

# Session factory. Autocommit/autoflush off so units of work are explicit.
SessionLocal: sessionmaker[Session] = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
)


class Base(DeclarativeBase):
    """Declarative base class for all ORM models."""


def get_db() -> Iterator[Session]:
    """Yield a database session for the duration of a request.

    FastAPI dependency: the session is opened per request and always closed
    afterwards, even if the handler raises.
    """
    db: Session = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Create all tables registered on ``Base.metadata``.

    Imports the models module for its side effect of registering the ORM
    classes with ``Base.metadata`` before creating tables. Safe to call
    repeatedly — existing tables are left untouched.
    """
    # Deferred import: registers models on Base.metadata and avoids a
    # circular import at module load time.
    from app import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
