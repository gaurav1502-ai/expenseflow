"""Pydantic v2 request/response models for ExpenseFlow.

Money is expressed as integer minor units (paise/cents), never float. The base
currency is INR; ``amount_base_minor`` is the amount normalised to base on write.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator

# A 3-letter ISO-4217 currency code, e.g. "USD". Validated to be exactly three
# ASCII letters and normalised to upper case.
CurrencyCode = Annotated[str, Field(min_length=3, max_length=3)]


class ExpenseCreate(BaseModel):
    """Payload for submitting a new expense."""

    description: str = Field(..., min_length=1)
    # Amount as submitted, in minor units of ``currency``. Must be positive.
    amount_minor: int = Field(..., gt=0)
    currency: CurrencyCode
    category: str = Field(..., min_length=1)
    submitted_by: str = Field(..., min_length=1)

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, value: str) -> str:
        """Require a 3-letter alphabetic code; normalise to upper case."""
        if not value.isalpha():
            raise ValueError("currency must be a 3-letter alphabetic code")
        return value.upper()


class ExpenseOut(BaseModel):
    """An expense as returned by the API, normalised to the base currency."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    description: str
    amount_minor: int
    currency: CurrencyCode
    category: str
    submitted_by: str
    # Amount normalised to base currency (INR) minor units, computed on write.
    amount_base_minor: int
    status: str
    created_at: str
