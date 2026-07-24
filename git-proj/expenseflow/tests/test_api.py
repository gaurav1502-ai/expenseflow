"""End-to-end API tests for ExpenseFlow.

Each test runs against ``app.main:app`` via FastAPI's ``TestClient``, backed by a
fresh temporary SQLite database. The production ``get_db`` dependency is
overridden with one bound to a per-test engine, so tests never touch the real
``expenseflow.db`` and never leak state into one another.

Scope note: only the behaviours implemented in the current codebase are covered
here. API-key (401) auth on writes and the FX ``conversion_status:
"fx_unavailable"`` fallback are not implemented in ``app/routes.py`` yet, so they
are intentionally not tested.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.db import Base, get_db
from app.main import app
from app import models  # noqa: F401  (registers the Expense table on Base.metadata)


@pytest.fixture()
def client(tmp_path) -> Iterator[TestClient]:
    """Yield a ``TestClient`` wired to a fresh temporary SQLite database.

    A new SQLite file is created under pytest's per-test ``tmp_path``, all tables
    are created on it, and ``get_db`` is overridden to hand out sessions bound to
    that engine. The override is removed afterwards so tests stay isolated.
    """
    db_path = tmp_path / "test.db"
    engine = create_engine(
        f"sqlite:///{db_path}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(
        bind=engine, autocommit=False, autoflush=False, expire_on_commit=False
    )

    def override_get_db() -> Iterator[Session]:
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _new_expense(client: TestClient, **overrides: object) -> dict:
    """Create an expense via the API and return its JSON body."""
    payload = {
        "description": "Team lunch",
        "amount_minor": 12345,
        "currency": "INR",
        "category": "meals",
        "submitted_by": "alice",
    }
    payload.update(overrides)
    response = client.post("/expenses", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_create_expense_returns_pending_with_id(client: TestClient) -> None:
    """POST /expenses creates a pending expense and assigns it an id."""
    body = _new_expense(client)

    assert isinstance(body["id"], int)
    assert body["status"] == "pending"
    assert body["amount_minor"] == 12345
    assert body["currency"] == "INR"


def test_list_filters_by_status(client: TestClient) -> None:
    """GET /expenses?status=... returns only expenses in that status."""
    pending = _new_expense(client, description="Still pending")
    to_approve = _new_expense(client, description="Will be approved")

    approve = client.post(f"/expenses/{to_approve['id']}/approve")
    assert approve.status_code == 200, approve.text

    approved = client.get("/expenses", params={"status": "approved"})
    assert approved.status_code == 200
    approved_ids = [e["id"] for e in approved.json()]
    assert approved_ids == [to_approve["id"]]

    still_pending = client.get("/expenses", params={"status": "pending"})
    assert still_pending.status_code == 200
    pending_ids = [e["id"] for e in still_pending.json()]
    assert pending_ids == [pending["id"]]


def test_get_missing_expense_is_404(client: TestClient) -> None:
    """GET /expenses/{id} for an unknown id returns 404."""
    response = client.get("/expenses/999999")

    assert response.status_code == 404
    assert response.json()["detail"] == "Expense not found"


def test_approve_flips_status(client: TestClient) -> None:
    """POST /expenses/{id}/approve transitions a pending expense to approved."""
    body = _new_expense(client)
    assert body["status"] == "pending"

    approve = client.post(f"/expenses/{body['id']}/approve")
    assert approve.status_code == 200, approve.text
    assert approve.json()["status"] == "approved"

    # The change is persisted, not just reflected in the response.
    fetched = client.get(f"/expenses/{body['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["status"] == "approved"


def test_approving_already_approved_is_rejected(client: TestClient) -> None:
    """Re-approving a decided expense is a 409 conflict (ARCHITECTURE.md §B)."""
    body = _new_expense(client)

    first = client.post(f"/expenses/{body['id']}/approve")
    assert first.status_code == 200, first.text

    second = client.post(f"/expenses/{body['id']}/approve")
    assert second.status_code == 409
    assert second.json()["detail"] == "Expense is already approved"
