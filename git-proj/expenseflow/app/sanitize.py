"""PII redaction helpers for ExpenseFlow.

Free-text fields such as an expense ``description`` are user-supplied and may
contain personal data that should never reach logs or a downstream LLM. This
module provides light-weight, regex-based masking that replaces the common
shapes of PII with typed placeholders so the surrounding text stays readable:


    ``[EMAIL]``  email addresses
    ``[PHONE]``  phone numbers
    ``[CARD]``   long digit runs that look like card / account numbers

The masking is deliberately conservative and pattern-based (a PoC, not a
guarantee). It operates only on free text: :func:`mask_expense` masks the
``description`` field and leaves structured numeric fields such as
``amount_base_minor`` untouched, so money is never corrupted.
"""

from __future__ import annotations

import re

# Order matters when these are applied in sequence (see ``mask_pii``):
# emails first (they embed digits that would otherwise look like a phone),
# then long card/account runs, then the shorter phone shapes.

# name@host.tld — the usual local-part / domain / TLD shape.
_EMAIL_RE: re.Pattern[str] = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)

# 13–19 digits, optionally grouped by single spaces or hyphens (e.g. a
# 16-digit card written "4111 1111 1111 1111", or a bare account number).
_CARD_RE: re.Pattern[str] = re.compile(r"\b\d(?:[ -]?\d){12,18}\b")

# Phone numbers, in two shapes joined by the alternation:
#   1. grouped — an optional +country code and/or parenthesised area code,
#      then two or more groups of 3–5 digits separated by spaces or hyphens
#      (e.g. "+91 98765 43210", "(022) 4567-8901", "234-567-8900");
#   2. bare — a contiguous run of 10–12 digits with an optional leading "+".
# Only spaces and hyphens act as separators, so decimal amounts like "250.00"
# are left alone. A bare run is capped at 12 digits, so it never overlaps the
# 13–19 digit card pattern (which is masked first anyway). The lookarounds
# stop the pattern from biting into a longer digit run.
_PHONE_RE: re.Pattern[str] = re.compile(
    r"(?<![\d])"
    r"(?:"
    r"(?:\+\d{1,3}[\s-]?)?"           # optional +country code
    r"(?:\(\d{1,4}\)[\s-]?)?"         # optional (area code)
    r"\d{3,5}(?:[\s-]\d{3,5}){1,4}"   # 2+ groups of 3–5 digits
    r"|"
    r"\+?\d{10,12}"                   # bare 10–12 digit run
    r")"
    r"(?![\d])"
)


def mask_pii(text: str) -> str:
    """Return ``text`` with emails, phone numbers and card-like runs redacted.

    Each match is replaced with a typed placeholder (``[EMAIL]``, ``[PHONE]``
    or ``[CARD]``). Substitutions are applied in a fixed order so that emails
    and long card/account numbers are consumed before the shorter phone
    pattern runs, avoiding partial matches.
    """
    text = _EMAIL_RE.sub("[EMAIL]", text)
    text = _CARD_RE.sub("[CARD]", text)
    text = _PHONE_RE.sub("[PHONE]", text)
    return text


def mask_expense(expense: dict) -> dict:
    """Return a shallow copy of ``expense`` with its ``description`` masked.

    Only the free-text ``description`` field is passed through
    :func:`mask_pii`. Structured fields (e.g. ``amount_base_minor``,
    ``category``, ``status``) are copied verbatim so numeric data is never
    altered. If ``description`` is absent or not a string, the copy is returned
    unchanged.
    """
    masked = dict(expense)
    description = masked.get("description")
    if isinstance(description, str):
        masked["description"] = mask_pii(description)
    return masked
