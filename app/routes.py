"""HTTP routes for ExpenseFlow.

The ``APIRouter`` with the expense endpoints (ARCHITECTURE.md §2). Each handler
orchestrates validate → convert → persist → return, and the approve/reject
handlers hold the state-transition guard (§4, edge case 2).
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db import get_db
from app.insights import generate_insight
from app.models import Expense, ExpenseStatus
from app.sanitize import mask_pii
from app.schemas import ExpenseCreate, ExpenseOut

router = APIRouter()


def _utcnow() -> datetime:
    """Return the current time as a timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def _masked_out(expense: Expense) -> ExpenseOut:
    """Serialise an expense for display with PII redacted from its description.

    The stored row is left untouched; only the outgoing representation has its
    free-text ``description`` passed through :func:`app.sanitize.mask_pii` so
    emails, phone numbers, and card/account numbers are not exposed to clients.
    """
    out = ExpenseOut.model_validate(expense)
    return out.model_copy(update={"description": mask_pii(out.description)})


def _get_or_404(db: Session, expense_id: int) -> Expense:
    """Fetch an expense by id or raise ``404 Not Found``."""
    expense = db.get(Expense, expense_id)
    if expense is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Expense {expense_id} not found",
        )
    return expense


@router.post(
    "/expenses",
    response_model=ExpenseOut,
    status_code=status.HTTP_201_CREATED,
)
def create_expense(payload: ExpenseCreate, db: Session = Depends(get_db)) -> Expense:
    """Submit a new expense.

    The amount is normalised to base currency (INR) minor units on write and the
    expense starts in the ``pending`` state.
    """
    # TODO(fx): normalise amount_minor → amount_base_minor via the external FX
    # rate (see app/fx.py, ARCHITECTURE.md §4 edge case 3). Until FX is wired,
    # base equals the submitted amount 1:1.
    amount_base_minor = payload.amount_minor

    expense = Expense(
        description=payload.description,
        amount_minor=payload.amount_minor,
        currency=payload.currency,
        category=payload.category,
        submitted_by=payload.submitted_by,
        amount_base_minor=amount_base_minor,
        status=ExpenseStatus.pending.value,
    )
    db.add(expense)
    db.commit()
    db.refresh(expense)
    return expense


@router.get("/expenses", response_model=list[ExpenseOut])
def list_expenses(
    db: Session = Depends(get_db),
    status_filter: ExpenseStatus | None = Query(default=None, alias="status"),
    category: str | None = Query(default=None),
) -> list[ExpenseOut]:
    """List expenses, optionally filtered by ``status`` and/or ``category``.

    Descriptions are returned with PII redacted; stored rows are unchanged.
    """
    stmt = select(Expense)
    if status_filter is not None:
        stmt = stmt.where(Expense.status == status_filter.value)
    if category is not None:
        stmt = stmt.where(Expense.category == category)
    return [_masked_out(expense) for expense in db.scalars(stmt).all()]


@router.get("/expenses/{expense_id}", response_model=ExpenseOut)
def get_expense(expense_id: int, db: Session = Depends(get_db)) -> ExpenseOut:
    """Fetch a single expense by id, or ``404`` if it does not exist.

    The returned description has PII (emails, phone numbers, card/account
    numbers) redacted; the stored row is unchanged.
    """
    return _masked_out(_get_or_404(db, expense_id))


@router.get("/reports/insights")
def report_insights(db: Session = Depends(get_db)) -> dict[str, dict]:
    """Return AI-generated spending insights across all expenses."""
    expenses = list(db.scalars(select(Expense)).all())
    expense_dicts = [
        {
            "amount_base_minor": expense.amount_base_minor,
            "category": expense.category,
            "status": expense.status,
        }
        for expense in expenses
    ]
    return {"insight": generate_insight(expense_dicts)}

@router.get('/expenses/recent/{n}')
def recent_expenses(n: int, db: Session = Depends(get_db)):
    """Return the n most recent expenses. (Contains bugs on purpose.)"""
    rows = db.query(Expense).order_by(Expense.created_at.desc()).limit(n).all()
    latest = rows[0].description.upper() if rows else None
    return { 'latest': latest, 'items': rows }



def _decide(db: Session, expense_id: int, new_status: ExpenseStatus) -> Expense:
    """Atomically transition a ``pending`` expense to a terminal state.

    Uses a conditional UPDATE (``WHERE id=? AND status='pending'``) so two
    concurrent decisions cannot both win (ARCHITECTURE.md §4, edge case 2).
    Returns ``404`` if the expense is missing, ``409`` if it is not pending.
    """
    # Ensure it exists first so we can distinguish 404 from 409.
    _get_or_404(db, expense_id)

    result = db.execute(
        update(Expense)
        .where(
            Expense.id == expense_id,
            Expense.status == ExpenseStatus.pending.value,
        )
        .values(status=new_status.value, decided_at=_utcnow())
    )
    if result.rowcount == 0:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Expense {expense_id} is not pending and cannot be {new_status.value}",
        )
    db.commit()
    expense = db.get(Expense, expense_id)
    assert expense is not None  # just updated it
    return expense


@router.post("/expenses/{expense_id}/approve", response_model=ExpenseOut)
def approve_expense(expense_id: int, db: Session = Depends(get_db)) -> Expense:
    """Approve a pending expense. ``404`` if missing, ``409`` if not pending."""
    return _decide(db, expense_id, ExpenseStatus.approved)


@router.post("/expenses/{expense_id}/reject", response_model=ExpenseOut)
def reject_expense(expense_id: int, db: Session = Depends(get_db)) -> Expense:
    """Reject a pending expense. ``404`` if missing, ``409`` if not pending."""
    return _decide(db, expense_id, ExpenseStatus.rejected)
