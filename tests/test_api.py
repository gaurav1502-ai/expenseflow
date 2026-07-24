"""API tests for ExpenseFlow.

Exercises the expense endpoints through FastAPI's ``TestClient`` against
``app.main:app``. Each test gets a fresh, throwaway SQLite database via the
``client`` fixture, which overrides the ``get_db`` dependency so nothing touches
the real ``expenseflow.db``.

Covered (behaviours that exist in the code / ARCHITECTURE.md §2, §4):
  - submit → 201 ``pending`` with an ``id``;
  - ``GET /expenses?status=`` narrows the result set;
  - ``GET /expenses/{id}`` on a missing id → 404;
  - approve flips a pending expense to ``approved``;
  - re-approving an already-approved expense → 409 (§4, edge case 2).
"""

from __future__ import annotations

# Point the app's module-level engine at an in-memory DB *before* importing any
# app module, so importing the app (and its startup ``init_db``) never creates
# tables in the real ``expenseflow.db`` file. Per-test isolation is provided by
# the ``client`` fixture, which overrides ``get_db`` with its own file DB.
import os

os.environ["DATABASE_URL"] = "sqlite://"

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

import app.models  # noqa: F401  (registers the Expense table on Base.metadata)
from app.db import Base, get_db
from app.main import app

VALID_EXPENSE: dict[str, object] = {
    "description": "Client dinner",
    "amount_minor": 4200,
    "currency": "USD",
    "category": "meals",
    "submitted_by": "alice",
}


@pytest.fixture
def client(tmp_path) -> Iterator[TestClient]:
    """Yield a ``TestClient`` backed by a fresh temporary SQLite database.

    A new engine on a per-test file is created and its schema built, then
    ``get_db`` is overridden to yield sessions from that engine. The override is
    cleared and the engine disposed afterwards.
    """
    db_path = tmp_path / "test.db"
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )
    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)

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
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()


def _create(client: TestClient, **overrides: object) -> dict:
    """POST a valid expense (with optional field overrides) and return the body."""
    payload = {**VALID_EXPENSE, **overrides}
    response = client.post("/expenses", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_create_expense_returns_pending_with_id(client: TestClient) -> None:
    """A submitted expense comes back 201, ``pending``, with an integer id."""
    response = client.post("/expenses", json=VALID_EXPENSE)

    assert response.status_code == 201, response.text
    body = response.json()
    assert isinstance(body["id"], int)
    assert body["status"] == "pending"
    # FX not yet wired: base amount equals the submitted amount 1:1 (§1, §2).
    assert body["amount_base_minor"] == VALID_EXPENSE["amount_minor"]


def test_list_filters_by_status(client: TestClient) -> None:
    """``?status=`` returns only expenses in that state; no filter returns all."""
    to_approve = _create(client, description="approve me")
    _create(client, description="leave pending")

    approve = client.post(f"/expenses/{to_approve['id']}/approve")
    assert approve.status_code == 200, approve.text

    all_expenses = client.get("/expenses")
    assert all_expenses.status_code == 200
    assert len(all_expenses.json()) == 2

    pending = client.get("/expenses", params={"status": "pending"})
    assert pending.status_code == 200
    pending_body = pending.json()
    assert len(pending_body) == 1
    assert pending_body[0]["status"] == "pending"

    approved = client.get("/expenses", params={"status": "approved"})
    assert approved.status_code == 200
    approved_body = approved.json()
    assert len(approved_body) == 1
    assert approved_body[0]["id"] == to_approve["id"]
    assert approved_body[0]["status"] == "approved"


def test_get_missing_expense_is_404(client: TestClient) -> None:
    """Fetching an id that does not exist returns 404."""
    response = client.get("/expenses/999999")
    assert response.status_code == 404, response.text


def test_approve_flips_status(client: TestClient) -> None:
    """Approving a pending expense flips its status to ``approved``."""
    created = _create(client)

    response = client.post(f"/expenses/{created['id']}/approve")

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "approved"


def test_approve_already_approved_is_409(client: TestClient) -> None:
    """Re-approving an already-approved expense is rejected (§4, edge case 2)."""
    created = _create(client)

    first = client.post(f"/expenses/{created['id']}/approve")
    assert first.status_code == 200, first.text

    second = client.post(f"/expenses/{created['id']}/approve")
    assert second.status_code == 409, second.text
