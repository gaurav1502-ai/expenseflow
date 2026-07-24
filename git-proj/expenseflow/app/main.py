"""FastAPI application entry point for ExpenseFlow.

Creates the app, wires in the expenses router, and ensures the database tables
exist on startup.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI

from app.db import init_db
from app.routes import reports_router, router as expenses_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Create database tables before the app starts serving requests."""
    init_db()
    yield


app = FastAPI(title="ExpenseFlow API", version="0.1.0", lifespan=lifespan)
app.include_router(expenses_router)
app.include_router(reports_router)


@app.get("/health", tags=["meta"])
def health() -> dict[str, str]:
    """Liveness probe."""
    return {"status": "ok"}
