"""SQLAlchemy ORM models for ExpenseFlow.

The ``Expense`` model maps the ``expenses`` table. Money is stored as integer
minor units (paise/cents), never float. Base currency is INR;
``amount_base_minor`` is computed on write (FX conversion TODO in routes).
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

# Allowed lifecycle states. Enforced in the DB via a CHECK constraint (below)
# and mirrored in the pydantic schemas / route logic.
STATUS_VALUES: tuple[str, ...] = ("pending", "approved", "rejected")


def _utcnow_iso() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


class Expense(Base):
    """A submitted expense, normalised to the base currency (INR) on write."""

    __tablename__ = "expenses"

    # Enforce invariants at the DB layer, independent of application code.
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected')",
            name="ck_expenses_status",
        ),
        CheckConstraint("amount_minor > 0", name="ck_expenses_amount_positive"),
        CheckConstraint(
            "amount_base_minor >= 0", name="ck_expenses_base_amount_nonneg"
        ),
        CheckConstraint("length(currency) = 3", name="ck_expenses_currency_len"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    description: Mapped[str] = mapped_column(String, nullable=False)

    # Amount as submitted, in minor units of ``currency`` (integer paise/cents).
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    # ISO-4217 code of the submitted currency, e.g. "USD".
    currency: Mapped[str] = mapped_column(String(3), nullable=False)

    category: Mapped[str] = mapped_column(String, nullable=False)
    submitted_by: Mapped[str] = mapped_column(String, nullable=False)

    # Normalised amount in INR minor units, computed on write. NOT NULL guarantees
    # no expense is ever stored without a base amount.
    amount_base_minor: Mapped[int] = mapped_column(Integer, nullable=False)

    status: Mapped[str] = mapped_column(String, nullable=False, default="pending")

    created_at: Mapped[str] = mapped_column(
        String, nullable=False, default=_utcnow_iso
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"Expense(id={self.id!r}, status={self.status!r}, "
            f"amount_base_minor={self.amount_base_minor!r})"
        )
