# ExpenseFlow — Architecture

## Overview
ExpenseFlow is a small expense submission and approval API (PoC, not production). It supports one user
journey: **submit** an expense in some currency → **normalise** it to the base currency (INR) on write
via an external FX call → **approve or reject** it.

**Stack:** Python 3.12, FastAPI, Uvicorn, SQLAlchemy on SQLite (`expenseflow.db`), httpx (FX call),
pydantic v2, pytest.

**Core rules:** money is stored as integer minor units (paise/cents), never float. Base currency is
INR; all amounts are normalised to base on write. Secrets are read from environment variables.

---

## 1. Data model — `expenses` table

Money is stored as **integer minor units** (paise/cents). SQLite uses type affinity rather than strict
types; the column types below express intent and are enforced via SQLAlchemy / pydantic.

| Column | Type | Null | Why it exists |
|---|---|---|---|
| `id` | INTEGER PK AUTOINCREMENT | no | Surrogate key. |
| `description` | TEXT | no | What the expense was for. Free text. |
| `amount_minor` | INTEGER | no | Amount as submitted, in **minor units of the original currency**. Integer per the money rule. |
| `currency` | TEXT (CHAR 3) | no | ISO 4217 code (`USD`, `EUR`, `JPY`, …) of the submitted amount. |
| `category` | TEXT | no | Expense category (e.g. `meals`, `travel`). Free text. |
| `submitted_by` | TEXT | no | Identifier of the submitter. |
| `amount_base_minor` | INTEGER | **no** | Amount normalised to base currency (INR) minor units (paise). **NOT NULL by design** — a row exists only if FX conversion succeeded (see §4, edge case 1). |
| `status` | TEXT | no | State machine: `pending` → `approved` \| `rejected`. Default `pending`. |
| `created_at` | TEXT (ISO-8601 UTC) | no | When submitted. |
| `decided_at` | TEXT (ISO-8601 UTC) | yes | When approved/rejected; NULL while `pending`. |

**Notes**
- `status` is a constrained set enforced in code (SQLAlchemy `Enum`); a SQLite `CHECK` constraint is the
  native backstop.
- **FX not yet wired.** On write, `amount_base_minor` is currently set equal to `amount_minor` (1:1) with
  a `TODO(fx)` marker in `app/routes.py`. Base currency is fixed at INR (not stored as a column). The FX
  audit columns from the original design (`base_currency`, `fx_rate`, `fx_rate_as_of`) were dropped for
  the current PoC scope; see §4 edge cases 1 & 3 for the intended conversion behaviour when FX lands.

---

## 2. Endpoints

Base path unprefixed (PoC). All request/response bodies are pydantic v2 models.

| Method | Path | Request body | Success | Errors |
|---|---|---|---|---|
| `POST` | `/expenses` | `{ description, amount_minor, currency, category, submitted_by }` | `201` full expense (incl. `amount_base_minor`, `status="pending"`) | `422` bad input; **`502` FX unavailable** (nothing stored, once FX is wired) |
| `GET` | `/expenses/{id}` | — | `200` full expense | `404` not found |
| `GET` | `/expenses` | — (optional `?status=` and/or `?category=`) | `200` list of expenses | — |
| `POST` | `/expenses/{id}/approve` | — | `200` expense `status="approved"`, `decided_at` set | `404`; **`409` if not `pending`** |
| `POST` | `/expenses/{id}/reject` | — | `200` expense `status="rejected"`, `decided_at` set | `404`; **`409` if not `pending`** |
| `GET` | `/health` | — | `200` `{ "status": "ok" }` | — |

Two explicit action endpoints (`/approve`, `/reject`) rather than a `PATCH` with a status field —
self-documenting, easy to audit per action, and the transition guard lives in one obvious place.

**Request** — `POST /expenses`:
```json
{ "description": "Client dinner", "amount_minor": 4200, "currency": "USD", "category": "meals", "submitted_by": "alice" }
```

**Response** — `201 Created` (FX not yet wired: `amount_base_minor` equals `amount_minor`):
```json
{
  "id": 1,
  "description": "Client dinner",
  "amount_minor": 4200,
  "currency": "USD",
  "category": "meals",
  "submitted_by": "alice",
  "amount_base_minor": 4200,
  "status": "pending",
  "created_at": "2026-07-21T09:00:00Z"
}
```

---

## 3. File layout

Follows the layout in `CLAUDE.md`, plus one small addition (`app/fx.py`).

- **`app/main.py`** — FastAPI app instance; `lifespan` startup that creates tables (via `init_db()`);
  includes the router; defines `GET /health`. No business logic.
- **`app/db.py`** — SQLAlchemy `engine` (SQLite `expenseflow.db`), `SessionLocal`, `Base`, and the
  `get_db()` dependency (yields a session, closes it).
- **`app/models.py`** — the `Expense` ORM model (the §1 table) and the `status` enum.
- **`app/schemas.py`** — pydantic v2 models: `ExpenseCreate` (request), `ExpenseOut` (response), and
  validators (currency is a 3-letter ISO code, `amount_minor > 0`).
- **`app/routes.py`** — the `APIRouter` with the five expense endpoints (`/health` lives in `main.py`).
  Docstrings on every endpoint. Orchestrates validate → convert → persist → return, and holds the
  state-transition guard.
- **`app/fx.py`** — the external FX call via `httpx`: fetch rate, timeout/retry, minor-unit conversion +
  rounding (§4). Reads `FX_API_URL` / `FX_API_KEY` from env via `python-dotenv`. Kept separate so the
  network dependency is isolated and mockable in tests.
- **`tests/`** — `pytest`; `test_expenses.py` covers submit/approve/reject happy paths and the three edge
  cases, with the FX call mocked (no real network in tests).
- **`.env` / `.env.example`** — `FX_API_URL`, `FX_API_KEY`, `BASE_CURRENCY=INR`. Never committed with
  real values.
- **`requirements.txt`** — fastapi, uvicorn, sqlalchemy, httpx, pydantic, python-dotenv, pytest.

---

## 4. Edge-case decisions

### Edge case 1 — FX API is down when an expense is submitted
> **Status: planned, not yet implemented.** FX conversion is stubbed (`amount_base_minor = amount_minor`,
> `TODO(fx)` in `app/routes.py`). The design below is the target once `app/fx.py` lands.

`amount_base_minor` will be normalised **on write** from an external call, which can time out, return
non-200, or return no rate for the currency.

**Decision: fail-closed.** We never persist a guessed or NULL base amount.
- `app/fx.py` uses an `httpx` client with an explicit **timeout** and a small bounded **retry** (e.g. 2
  attempts) for transient failures.
- If the rate still cannot be obtained, `POST /expenses` raises → **`502 Bad Gateway`**, and **nothing is
  written to the DB**. The client retries later.
- Enforced by the schema: `amount_base_minor` is **NOT NULL**. Every row that exists has a trustworthy
  base amount — no half-converted state, no cleanup job, no nullable-money branching downstream.
- Optional hardening (not required for the PoC): short-TTL in-memory cache of recent rates so a brief
  provider blip does not block every submit.

### Edge case 2 — Re-approving an already-decided expense
**An already-approved (or rejected) expense cannot be approved again — the API rejects it.**

**Decision: strict state machine, enforced atomically.**
- Allowed transitions are only `pending → approved` and `pending → rejected`. `approved` and `rejected`
  are terminal.
- `/approve` and `/reject` guard on current status. Re-approving (or approving something already
  rejected) returns **`409 Conflict`** — not a silent no-op and not a `200`.
- To avoid a check-then-write race (two concurrent approves), the transition is a **conditional UPDATE**:
  `UPDATE expenses SET status='approved', decided_at=... WHERE id=? AND status='pending'`. If zero rows
  are affected, the row was already decided → `409`. This makes the guard atomic rather than
  time-of-check/time-of-use.
- `decided_at` is set exactly once, at the winning transition.

### Edge case 3 — Rounding & currency minor-unit exponent mismatch
> **Status: planned, not yet implemented** (lands with `app/fx.py`; see edge case 1).

Converting `amount_minor × fx_rate` into INR paise produces a fractional result, and not every
currency has 2 minor digits (JPY has 0, most have 2, BHD/KWD have 3). Assuming "×100 everywhere" or using
float silently corrupts amounts.

**Decision:**
- Do conversion with `decimal.Decimal` (exact), never float. Convert original-minor → original-major
  using that currency's exponent, multiply by the rate, convert major-INR → INR paise (×100), and
  **round once** with a single documented policy (`ROUND_HALF_EVEN`), storing the result as `int`.
- Keep a small currency-exponent map (data, not hardcoded arithmetic) so JPY/BHD are handled correctly.
- Unknown/unsupported currency → `422` at validation time, before we ever call FX.

*Honourable mentions (handled by validation, not among the top 3): non-positive `amount_minor` and
malformed currency codes — both `422` via pydantic validators.*

---

## 5. Verification

- **Run:** `python -m uvicorn app.main:app --reload`
- **Test:** `python -m pytest -q` — assertions:
  - happy-path submit → `201` with `amount_base_minor == amount_minor` (until FX is wired);
  - approve a `pending` → `200`; approve it again → `409`; approve a `rejected` → `409` (edge case 2);
  - list filters: `?status=` and `?category=` narrow the result set.
  - *(planned, once FX lands)* FX mock raising/timing out → `502` with DB row count unchanged (edge
    case 1); JPY (0-decimal) and a fractional-rate case round correctly to INR paise (edge case 3).
- **Manual smoke:** `curl` submit → approve → approve-again (expect `409`) → `GET` to confirm final state.
