"""Database wiring for ExpenseFlow.

Provides the SQLAlchemy engine (SQLite), a session factory, the declarative
``Base``, a FastAPI ``get_db`` dependency, and ``init_db`` to create all tables.
Configuration and secrets are read from the environment via python-dotenv.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

# Load variables from a local .env file (if present) into the environment.
load_dotenv()

# SQLite file for the PoC (per docs/ARCHITECTURE.md); overridable via env.
DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///expenseflow.db")

# ``check_same_thread=False`` is required so a connection can be used across the
# threads that FastAPI/Starlette may serve requests on. Only meaningful for SQLite.
_connect_args: dict[str, object] = (
    {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
)

engine: Engine = create_engine(DATABASE_URL, connect_args=_connect_args)

# Session factory. ``expire_on_commit=False`` lets response serialisation read
# attributes after commit without triggering a fresh query.
SessionLocal: sessionmaker[Session] = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    """Declarative base class for all ORM models."""


def get_db() -> Iterator[Session]:
    """Yield a database session for the lifetime of a request, then close it.

    Used as a FastAPI dependency: ``db: Session = Depends(get_db)``.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Create all tables registered on ``Base.metadata``.

    Import the models module first so its tables are registered before
    ``create_all`` runs.
    """
    from app import models  # noqa: F401  (ensures models are registered)

    Base.metadata.create_all(bind=engine)
