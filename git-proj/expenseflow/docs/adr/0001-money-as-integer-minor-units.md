# 1. Money as integer minor units

- Status: Accepted
- Date: 2026-07-24

## Context

ExpenseFlow stores, converts, and reports monetary amounts. Money needs an exact
representation: amounts must round-trip through the database and JSON without
drift, arithmetic (currency conversion, summing for insights) must be
predictable, and stored values must satisfy hard invariants (non-negative,
positive submitted amount).

The obvious naive choice — a floating-point number of major units (e.g. rupees
as `float`) — cannot represent most decimal fractions exactly (`0.1 + 0.2 !=
0.3`), so it accumulates rounding error and is unfit for money.

## Decision

Represent all monetary amounts as **integer minor units** (paise for INR, cents
elsewhere). A ₹123.45 expense is stored and transported as the integer `12345`.

Applied consistently:

- **Schema/DB** (`app/models.py`, `app/schemas.py`): `amount_minor` and
  `amount_base_minor` are `int` columns/fields. CHECK constraints enforce
  `amount_minor > 0` and `amount_base_minor >= 0` at the DB layer.
- **API contract**: requests and responses carry integer minor units, never
  decimals. Callers do major↔minor conversion at the edge.
- **Display only**: formatting to a 2-decimal amount happens in the presentation
  layer (e.g. `ui/app.py::format_minor`, using integer `divmod` — no float),
  never in stored or transported values.

## Alternatives considered

1. **`float` in major units.** Rejected: binary floating point cannot represent
   decimal currency exactly; error compounds under conversion and summation.
2. **`Decimal` in major units.** Exact and expressive, but adds friction: JSON
   has no native decimal (serialised as string or float, inviting accidental
   float coercion), and SQLite has no true decimal type. More moving parts than
   the PoC needs for its arithmetic.
3. **Database `NUMERIC`/fixed-point column.** Precise, but portability and
   behaviour vary by backend (SQLite stores `NUMERIC` loosely), and it still
   requires care crossing the JSON boundary.

Integers are exact everywhere in the stack (Python, JSON, SQLite), need no
special serialisation, and make the invariants trivially checkable — the best
fit for a PoC that must not lose paise.

## Consequences

**Positive**

- Exact storage and transport; no floating-point drift.
- Invariants are simple integer CHECK constraints in the DB.
- Conversion math (when FX lands) can use `Decimal × integer` then round once to
  whole minor units, keeping the pipeline float-free (see `ARCHITECTURE.md`).

**Negative / trade-offs**

- Every client must know each currency's minor-unit scale. This assumes a
  2-decimal exponent; zero-decimal currencies (e.g. JPY) or 3-decimal ones would
  need per-currency exponent handling, which is **not** implemented.
- Amounts are less human-readable on the wire (`12345`, not `123.45`); the UI
  must format for display.
- Callers can misread the unit and be off by 100×; the contract must state
  clearly that amounts are minor units.

**Neutral**

- Independent of the FX-conversion decision. `amount_base_minor` is also an
  integer; today it equals `amount_minor` because FX conversion is still a
  `TODO` in `app/routes.py`.
