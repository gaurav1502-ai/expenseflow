"""SQLAlchemy ORM models for ExpenseFlow.

Defines the ``Expense`` table (see ARCHITECTURE.md §1) and the canonical set of
lifecycle states. Money is stored as integer minor units (paise), never float.
"""

from __future__ import annotations

import enum
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class ExpenseStatus(str, enum.Enum):
    """Allowed expense lifecycle states.

    ``pending`` is the initial state; ``approved`` and ``rejected`` are
    terminal (see ARCHITECTURE.md §4, edge case 2).
    """

    pending = "pending"
    approved = "approved"
    rejected = "rejected"


# Canonical status values — single source of truth for both the ORM default
# and the DB CHECK constraint below.
STATUS_VALUES: tuple[str, ...] = tuple(s.value for s in ExpenseStatus)

# SQL fragment for the CHECK constraint, e.g. 'pending', 'approved', 'rejected'.
_STATUS_IN_CLAUSE: str = ", ".join(f"'{v}'" for v in STATUS_VALUES)


def _utcnow() -> datetime:
    """Return the current time as a timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


class Expense(Base):
    """A submitted expense, normalised to base currency (INR) on write."""

    __tablename__ = "expenses"
    __table_args__ = (
        # Native backstop for the status enum; application code uses
        # ExpenseStatus. Rejects any write outside the allowed set.
        CheckConstraint(
            f"status IN ({_STATUS_IN_CLAUSE})",
            name="ck_expenses_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    description: Mapped[str] = mapped_column(String, nullable=False)

    # Amount as submitted, in minor units of the original currency (integer).
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)

    # Free-text expense category and the submitter's identifier.
    category: Mapped[str] = mapped_column(String, nullable=False)
    submitted_by: Mapped[str] = mapped_column(String, nullable=False)

    # Amount normalised to base currency (INR) minor units (paise). NOT NULL by
    # design — a row exists only if FX conversion succeeded (ARCHITECTURE.md §4,
    # edge case 1). FX not yet wired: currently set equal to amount_minor.
    amount_base_minor: Mapped[int] = mapped_column(Integer, nullable=False)

    status: Mapped[str] = mapped_column(
        String, nullable=False, default=ExpenseStatus.pending.value
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=_utcnow
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    def __repr__(self) -> str:
        return (
            f"<Expense id={self.id} status={self.status!r} "
            f"amount_base_minor={self.amount_base_minor}>"
        )
