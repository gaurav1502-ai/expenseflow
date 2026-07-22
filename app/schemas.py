"""Pydantic v2 request/response models for ExpenseFlow.

Wire-level contracts for the expense endpoints. Money is expressed as integer
minor units (paise / cents), never float, matching the ORM (see models.py).
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

# 3-letter ISO 4217 currency code, upper-case (e.g. INR, USD, EUR).
_CURRENCY_PATTERN = r"^[A-Z]{3}$"


class ExpenseCreate(BaseModel):
    """Payload for submitting a new expense."""

    description: str = Field(..., min_length=1)
    amount_minor: int = Field(..., gt=0, description="Amount in integer minor units (positive).")
    currency: str = Field(..., pattern=_CURRENCY_PATTERN, description="3-letter ISO 4217 code.")
    category: str = Field(..., min_length=1)
    submitted_by: str = Field(..., min_length=1)


class ExpenseOut(BaseModel):
    """Representation of a stored expense returned to clients."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    description: str
    amount_minor: int
    currency: str = Field(..., pattern=_CURRENCY_PATTERN)
    category: str
    submitted_by: str
    amount_base_minor: int = Field(..., description="Amount normalised to base currency (INR) minor units.")
    status: str
    created_at: datetime
