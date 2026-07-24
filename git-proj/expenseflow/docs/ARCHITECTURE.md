# ExpenseFlow — Architecture

ExpenseFlow is a PoC expense submission/approval API. One journey: **submit** an
expense in some currency → **convert** it to base currency (**INR**) on write →
**approve/reject** it.

Stack (per `CLAUDE.md`): Python 3.12, FastAPI, SQLAlchemy on SQLite
(`expenseflow.db`), pydantic v2, pytest. Money is stored as **integer minor units
(paise/cents) — never float**. Base currency is **INR**; all amounts are normalised
to base on write.

---

## 1) SQLite schema — `expenses` table

| Column | Type | Why it exists |
|---|---|---|
| `id` | INTEGER PK AUTOINCREMENT | Surrogate key. |
| `description` | TEXT NOT NULL | What the expense is for. |
| `original_amount_minor` | INTEGER NOT NULL | Amount as submitted, in **minor units of the original currency** (integer, never float). `CHECK (original_amount_minor >= 0)`. |
| `original_currency` | TEXT NOT NULL | ISO-4217 code (e.g. `USD`). `CHECK (length(original_currency) = 3)`. |
| `base_amount_minor` | INTEGER **NOT NULL** | Normalised amount in **INR paise**, computed on write. NOT NULL is the structural guarantee that no expense is ever stored without a valid base — see edge case A. `CHECK (base_amount_minor >= 0)`. |
| `base_currency` | TEXT NOT NULL DEFAULT 'INR' | Stored explicitly for audit/future-proofing even though always INR now. |
| `fx_rate` | TEXT NOT NULL | The exact rate used, stored as a **decimal string** (not float) so conversion is reproducible/auditable. `'1'` for INR→INR. |
| `rate_fetched_at` | TEXT (ISO-8601) NULL | When the rate was obtained; NULL for same-currency. Audit trail. |
| `status` | TEXT NOT NULL DEFAULT 'submitted' | Lifecycle. `CHECK (status IN ('submitted','approved','rejected'))`. |
| `created_at` | TEXT (ISO-8601) NOT NULL | Submission time. |
| `decided_at` | TEXT (ISO-8601) NULL | Set when approved/rejected; NULL while submitted. |

Notes:
- Both `original_*` and `base_*` are retained — we keep what the user entered *and*
  the normalised value.
- `fx_rate` as TEXT + `Decimal` math keeps the pipeline float-free.
- CHECK constraints enforce invariants at the DB layer, independent of app code.

---

## 2) Endpoints

| Method | Path | Request body | Response |
|---|---|---|---|
| POST | `/expenses` | `{ "description": str, "amount_minor": int>=0, "currency": "USD" }` | **201** full expense (incl. computed `base_amount_minor`, `fx_rate`, `status="submitted"`). **422** validation. **502/503** if FX unavailable — nothing persisted. |
| GET | `/expenses/{id}` | — | **200** expense object. **404** if missing. |
| GET | `/expenses` | — | **200** `{ "expenses": [ ... ] }`. |
| POST | `/expenses/{id}/approve` | *(empty)* | **200** updated expense (`status="approved"`, `decided_at` set). **404** missing. **409** if not currently `submitted`. |
| POST | `/expenses/{id}/reject` | *(empty)* | **200** updated expense (`status="rejected"`). **404** missing. **409** if not currently `submitted`. |

Expense response shape (all endpoints): `id, description, original_amount_minor,
original_currency, base_amount_minor, base_currency, fx_rate, status, created_at,
decided_at`.

---

## 3) File layout

- `app/main.py` — FastAPI app instance; includes the router from `routes.py`; startup hook creates tables. Type hints throughout.
- `app/db.py` — SQLAlchemy `engine` (SQLite `expenseflow.db`), `SessionLocal`, `Base`, `get_db` dependency; loads config/secrets from env via python-dotenv (FX base URL, FX API key, timeout).
- `app/models.py` — `Expense` ORM model mapping the table above, including the CHECK constraints.
- `app/schemas.py` — pydantic v2 models: `ExpenseCreate` (request), `ExpenseOut` (response), `ExpenseList`. Validators: `amount_minor >= 0`, `currency` is a 3-letter uppercase ISO code.
- `app/routes.py` — the 5 endpoints + a `convert_to_base(amount_minor, currency)` helper doing the httpx FX call (with timeout), Decimal math, and rounding. Docstrings on every endpoint.

No extra modules or third-party dependencies are added.

---

## 4) Edge-case decisions

### A. FX API is down / slow / malformed at submit time
- The rate is fetched **before** the insert. `convert_to_base()` uses an httpx timeout;
  any exception, non-2xx, missing field, or **non-positive/NaN rate** raises.
- The endpoint returns **502 Bad Gateway** (503 on timeout) and **persists nothing** —
  the row is only created after conversion succeeds.
- `base_amount_minor` is `NOT NULL`, so a half-written expense is structurally
  impossible, not merely discouraged.
- INR→INR skips the external call (rate `'1'`), so an outage never blocks
  base-currency expenses.

### B. Re-approving / re-rejecting an already-decided expense
- Legal transitions: `submitted → approved` and `submitted → rejected` **only**.
- Enforced atomically:
  `UPDATE ... SET status=?, decided_at=? WHERE id=? AND status='submitted'`.
  If `rowcount == 0`, distinguish **404** (id absent) from **409** (exists but already
  decided) via a follow-up existence check. The conditional UPDATE is also
  **concurrency-safe** — two simultaneous approvals cannot both win.
- `CHECK (status IN (...))` guards against any invalid value reaching the column.

### C. Rounding when converting minor units to INR paise
- `original_amount_minor × fx_rate` rarely lands on a whole paise; float would drift
  and violate the no-float rule.
- Compute with Python **`Decimal`**, quantize to whole paise with an explicit
  **`ROUND_HALF_UP`**, then store as `int`. The exact `fx_rate` string is persisted so
  the result is reproducible and auditable.

---

## Assumptions

- Read endpoints (`GET /expenses/{id}`, `GET /expenses`) are included so results are
  observable; they are read helpers, not new business actions.
- FX rate is fetched from a **provider-agnostic URL + key read from env** (python-dotenv);
  same-currency (INR) submissions skip the FX call (rate = 1).
