"""HTTP routes for ExpenseFlow.

The five endpoints of the expense lifecycle: create (pending), list (with
optional filters), fetch one, approve, and reject. All handlers use the
``get_db`` dependency for their session.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.insights import generate_insight
from app.models import Expense
from app.sanitize import mask_expense
from app.schemas import ExpenseCreate, ExpenseOut

router = APIRouter(prefix="/expenses", tags=["expenses"])
reports_router = APIRouter(prefix="/reports", tags=["reports"])


def _masked_out(expense: Expense) -> ExpenseOut:
    """Serialise an expense for output with PII redacted from its description.

    The stored row is never modified: the expense is dumped to a plain dict,
    passed through :func:`app.sanitize.mask_expense` (which masks only the
    free-text ``description`` and leaves numeric fields such as
    ``amount_base_minor`` untouched), and re-validated as an ``ExpenseOut``.
    """
    data = ExpenseOut.model_validate(expense).model_dump()
    return ExpenseOut.model_validate(mask_expense(data))


@router.post("", response_model=ExpenseOut, status_code=status.HTTP_201_CREATED)
def create_expense(payload: ExpenseCreate, db: Session = Depends(get_db)) -> Expense:
    """Submit a new expense.

    The expense is created with ``status="pending"``. The submitted amount is
    normalised to the base currency (INR) on write.
    """
    # TODO(FX): replace with convert_to_base(amount_minor, currency) — fetch the
    # FX rate via httpx, do Decimal math, round to whole minor units. For now the
    # base amount equals the submitted amount (correct only for INR submissions).
    amount_base_minor = payload.amount_minor

    expense = Expense(
        description=payload.description,
        amount_minor=payload.amount_minor,
        currency=payload.currency,
        category=payload.category,
        submitted_by=payload.submitted_by,
        amount_base_minor=amount_base_minor,
        status="pending",
    )
    db.add(expense)
    db.commit()
    db.refresh(expense)
    return expense


@router.get("", response_model=list[ExpenseOut])
def list_expenses(
    db: Session = Depends(get_db),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    category: Optional[str] = Query(default=None),
) -> list[ExpenseOut]:
    """List expenses, optionally filtered by ``status`` and/or ``category``.

    PII in each expense's description is redacted before it is returned.
    """
    stmt = select(Expense)
    if status_filter is not None:
        stmt = stmt.where(Expense.status == status_filter)
    if category is not None:
        stmt = stmt.where(Expense.category == category)
    stmt = stmt.order_by(Expense.id)
    return [_masked_out(expense) for expense in db.scalars(stmt).all()]


@router.get("/{expense_id}", response_model=ExpenseOut)
def get_expense(expense_id: int, db: Session = Depends(get_db)) -> ExpenseOut:
    """Fetch a single expense by id, or 404 if it does not exist.

    PII in the description is redacted before it is returned.
    """
    expense = db.get(Expense, expense_id)
    if expense is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Expense not found"
        )
    return _masked_out(expense)


def _decide(expense_id: int, new_status: str, db: Session) -> Expense:
    """Transition a pending expense to ``new_status`` (approved/rejected).

    404 if the expense is absent; 409 if it exists but is no longer pending.
    """
    expense = db.get(Expense, expense_id)
    if expense is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Expense not found"
        )
    if expense.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Expense is already {expense.status}",
        )
    expense.status = new_status
    db.commit()
    db.refresh(expense)
    return expense


@router.post("/{expense_id}/approve", response_model=ExpenseOut)
def approve_expense(expense_id: int, db: Session = Depends(get_db)) -> Expense:
    """Approve a pending expense. 404 if missing, 409 if already decided."""
    return _decide(expense_id, "approved", db)


@router.post("/{expense_id}/reject", response_model=ExpenseOut)
def reject_expense(expense_id: int, db: Session = Depends(get_db)) -> Expense:
    """Reject a pending expense. 404 if missing, 409 if already decided."""
    return _decide(expense_id, "rejected", db)


@reports_router.get("/insights")
def spending_insights(db: Session = Depends(get_db)) -> dict:
    """Return AI-generated bullet insights across all expenses.

    Loads every expense, reduces each to the fields the model reasons over
    (``amount_base_minor``, ``category``, ``status``), and delegates to
    :func:`app.insights.generate_insight`, which is best-effort and returns a
    safe fallback object (``{"summary": str, "bullets": [str, str, str]}``)
    rather than raising on any API or network error.
    """
    expenses = db.scalars(select(Expense).order_by(Expense.id)).all()
    payload = [
        {
            "amount_base_minor": expense.amount_base_minor,
            "category": expense.category,
            "status": expense.status,
        }
        for expense in expenses
    ]
    return {"insight": generate_insight(payload)}



@router.get("/recent/{n}", response_model=list[ExpenseOut])
def recent_expenses(
    n: int = Path(ge=1), db: Session = Depends(get_db)
) -> list[ExpenseOut]:
    """Return the ``n`` most recent expenses, newest first.

    PII in each expense's description is redacted before it is returned.
    """
    stmt = select(Expense).order_by(Expense.created_at.desc()).limit(n)
    return [_masked_out(expense) for expense in db.scalars(stmt).all()]
