# 1. Money as integer minor units

- **Status:** Accepted
- **Date:** 2026-07-24
- **Deciders:** ExpenseFlow team

## Context

ExpenseFlow records monetary amounts, normalises them to a base currency (INR),
and later approves or rejects them. Money must be represented **exactly**:
rounding drift or representation error in financial values is a correctness bug,
not a cosmetic one.

Two forces shape the choice:

1. **Binary floating point cannot represent most decimal fractions exactly**
   (e.g. `0.1 + 0.2 != 0.3`). Accumulated error is unacceptable for money.
2. **Currencies have different minor-unit exponents.** Most have 2 minor digits
   (USD cents, INR paise), JPY has 0, and BHD/KWD have 3. Any scheme must not
   silently assume "×100 everywhere".

The storage engine is SQLite, which has no native fixed-precision decimal type
(it uses type affinity), so "just use a DECIMAL column" is not available without
extra machinery.

## Decision

**Store and transport all monetary amounts as integer minor units** (paise /
cents), never floating point.

- `amount_minor` — the amount as submitted, in minor units of the submitted
  `currency`.
- `amount_base_minor` — the amount in minor units of the base currency (INR
  paise).
- Columns are `INTEGER`; the Pydantic wire models type these fields as `int`.
- When FX conversion lands, the conversion arithmetic is done with
  `decimal.Decimal` (exact) and rounded **once** with a documented policy
  (`ROUND_HALF_EVEN`) before being stored back as an `int`. A per-currency
  exponent map handles the 0/2/3-digit differences (see `ARCHITECTURE.md §4`,
  edge case 3).
- Formatting into human-readable major units (dividing by the exponent) is a
  **display-only** concern, done at the presentation edge.

## Alternatives considered

- **Float / double for amounts.** Simplest to write, but introduces
  representation and rounding error that compounds across conversion and
  aggregation. Rejected — unacceptable for money.
- **`Decimal` stored as a numeric/decimal column.** Exact, and the natural
  choice on a database with a real decimal type. Rejected for this PoC because
  SQLite has no native decimal type; it would mean storing as text/serialised
  and reconstructing `Decimal` everywhere, more complexity than integers buy us.
- **Store major units (e.g. rupees) as `Decimal`/string.** Still needs exact
  arithmetic and adds parsing/formatting on every boundary; integers in the
  smallest unit are simpler to compare, sum, and index.
- **A dedicated money library (e.g. a `Money`/currency type).** More expressive
  (amount + currency as one value), but an extra dependency and abstraction the
  PoC does not need; the integer + separate `currency` column captures the same
  information.

## Consequences

**Positive**

- Amounts are exact; arithmetic (sum, compare, filter) uses plain integers with
  no float drift.
- Storage and indexing are trivial and portable across databases.
- A clear invariant — *money is always an integer in the smallest unit* — that
  is easy to enforce in the schema (`amount_minor > 0`) and reason about.

**Negative / costs**

- Every boundary must know the currency's exponent to format for display or to
  accept human input; the exponent cannot be inferred from the integer alone.
- Callers must not treat the integer as a major-unit value — a `4200` is ₹42.00,
  not ₹4200.
- The display/input assumption of "×100" is currently hardcoded in the UI
  (`ui/app.py`, `_MINOR_UNITS_PER_MAJOR = 100`). This is correct for INR/USD but
  wrong for JPY (0) and BHD/KWD (3); a currency-exponent map is needed before
  multi-currency display is trustworthy.
- Correctness now depends on a single, documented rounding step at conversion
  time (planned with FX); doing it in more than one place would reintroduce
  drift.
