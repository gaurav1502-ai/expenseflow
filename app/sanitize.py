"""PII masking for free-text expense fields.

Provides :func:`mask_pii`, which redacts personally identifiable data from a
string, and :func:`mask_expense`, which returns a copy of an expense dict with
its ``description`` masked.

Only free text is touched. Emails, phone numbers, and long digit runs that look
like card or account numbers are replaced with typed placeholders
(``[EMAIL]``, ``[PHONE]``, ``[CARD]``). Structured numeric fields such as
``amount_base_minor`` are left untouched so downstream accounting stays correct.

Patterns are compiled once at import time. They are applied in a fixed order —
emails, then card/account numbers, then phone numbers — so that, for example,
the digits inside an email or a 16-digit card are not first partially consumed
by the (shorter) phone pattern.
"""

from __future__ import annotations

import re

# Standard email shape: local-part@domain.tld.
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

# Card / account numbers: 13-19 digits, optionally grouped by single spaces or
# hyphens (e.g. "4111 1111 1111 1111"). Anchored on digit boundaries so it
# starts and ends on a digit.
_CARD_RE = re.compile(r"\b\d(?:[ -]?\d){12,18}\b")

# Phone numbers: an optional leading "+" then 7-14 digits with optional spaces,
# hyphens, dots, or parentheses as separators. Card-like runs are masked first,
# so this only catches the shorter phone-length sequences that remain.
_PHONE_RE = re.compile(r"(?<!\w)\+?\d(?:[\s().-]?\d){6,13}(?!\w)")


def mask_pii(text: str) -> str:
    """Return ``text`` with emails, phone numbers, and card/account numbers redacted.

    Each match is replaced with a typed placeholder: ``[EMAIL]``, ``[CARD]``, or
    ``[PHONE]``. Substitutions run in that order so longer, more specific
    patterns claim their digits before the more permissive phone pattern.
    """
    text = _EMAIL_RE.sub("[EMAIL]", text)
    text = _CARD_RE.sub("[CARD]", text)
    text = _PHONE_RE.sub("[PHONE]", text)
    return text


def mask_expense(expense: dict) -> dict:
    """Return a shallow copy of ``expense`` with its ``description`` masked.

    Structured fields (such as ``amount_base_minor``) are copied unchanged; only
    the free-text ``description`` is passed through :func:`mask_pii`. A missing
    or non-string ``description`` is left as-is.
    """
    masked = dict(expense)
    description = masked.get("description")
    if isinstance(description, str):
        masked["description"] = mask_pii(description)
    return masked
