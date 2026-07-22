"""FastAPI application entrypoint for ExpenseFlow.

Creates the app, initialises the database on startup, and mounts the expense
router. No business logic lives here (ARCHITECTURE.md §3).
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI

from app.db import init_db
from app.routes import router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Create database tables on startup before serving requests."""
    init_db()
    yield


app = FastAPI(title="ExpenseFlow", lifespan=lifespan)
app.include_router(router)


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness probe. Returns ``{"status": "ok"}``."""
    return {"status": "ok"}
