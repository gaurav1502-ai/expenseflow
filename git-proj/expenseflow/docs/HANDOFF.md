# ExpenseFlow — Handoff

Status: **proof of concept, not production.** This document covers what the
service does, how it works internally, and what a deployment engineer needs to
know to run it safely. It is written against the actual code in `app/`, not the
aspirational design in `ARCHITECTURE.md`.

---

## What it does

A small expense submission and approval API. One journey:

1. **Submit** an expense (`POST /expenses`) — description, amount in integer
   minor units, currency, category, submitter. Created with `status="pending"`.
2. **Review** — list (`GET /expenses`, filter by `status`/`category`), fetch one
   (`GET /expenses/{id}`), or the *n* most recent (`GET /expenses/recent/{n}`).
3. **Decide** — `POST /expenses/{id}/approve` or `/reject`. Only
   `pending → approved` and `pending → rejected` are legal.
4. **Report** — `GET /reports/insights` returns AI-generated spending insights.

`GET /health` is a liveness probe returning `{"status": "ok"}`.

See `README.md` for the full request/response reference.

---

## How it works

### Shape

Standard small FastAPI app, one process, one SQLite file.

```
app/main.py    → FastAPI app; lifespan calls init_db(); mounts routers; /health
app/db.py      → SQLAlchemy engine (SQLite), SessionLocal, Base, get_db, init_db
app/models.py  → Expense ORM model + DB CHECK constraints
app/schemas.py → pydantic v2 ExpenseCreate / ExpenseOut
app/routes.py  → the endpoints (expenses + reports)
app/insights.py→ Anthropic-backed insight generator (best-effort)
app/sanitize.py→ regex PII masking for descriptions
```

### Data & money

- Money is stored as **integer minor units (paise)** — never float. See
  `docs/adr/0001-money-as-integer-minor-units.md`.
- Invariants are enforced at the **DB layer** via CHECK constraints in
  `app/models.py` (`status IN (...)`, `amount_minor > 0`,
  `amount_base_minor >= 0`, `length(currency) = 3`), independent of app code.
- Base currency is **INR**. `amount_base_minor` is written on create.
  **FX conversion is not implemented** — `create_expense` has a `TODO(FX)` and
  currently sets `amount_base_minor = amount_minor`, so the base amount is only
  correct for INR submissions. There is no outbound FX call in the API today.

### Lifecycle & concurrency

- Status transitions are guarded in `routes.py::_decide`: 404 if the id is
  absent, **409** if the expense exists but is no longer `pending`.
- Note: the transition is a read-modify-commit (`get` → set status → commit),
  **not** an atomic conditional UPDATE. Under true concurrent approvals on the
  same row this is a last-writer race; it is safe for the PoC's single-process,
  low-concurrency use but is not the concurrency-safe design described in
  `ARCHITECTURE.md`.

### Reads redact PII

Read endpoints pass each expense through `app/sanitize.py::mask_expense`, which
masks emails / phone numbers / long digit runs in the **description** only and
leaves numeric fields untouched. The stored row is never modified — masking
happens on the way out.

### Insights (`/reports/insights`)

- Calls the Anthropic Messages API (`app/insights.py`, model
  `claude-sonnet-4-6`) with all expenses reduced to
  `amount_base_minor` / `category` / `status`, descriptions masked first.
- **Best-effort and never raises**: on empty data, malformed JSON (retried
  once), or any API/network/validation error it returns a safe fallback
  `{"summary": ..., "bullets": [three strings]}`. A missing `ANTHROPIC_API_KEY`
  therefore degrades to the fallback rather than erroring the endpoint.

---

## What a deployment engineer needs to know

### Runtime

- **Entry point:** `app.main:app` (ASGI). Dev: `python -m uvicorn app.main:app --reload`.
  `--reload` is for development only.
- **Tables are auto-created on startup** (`init_db` in the lifespan). There is
  **no migration framework** (no Alembic) — schema changes are not versioned and
  `create_all` will not alter existing tables. Any column change needs a manual
  migration / recreate.

### Datastore — the main scaling constraint

- Storage is **SQLite** (`expenseflow.db` by default), opened with
  `check_same_thread=False`.
- **Do not run multiple workers/instances against the SQLite file.** SQLite is a
  single-writer, file-based store; multiple Uvicorn/Gunicorn workers will cause
  write contention and `database is locked` errors. For the PoC, run **one
  worker**.
- To scale or run redundantly, point `DATABASE_URL` at a networked database
  (e.g. PostgreSQL) and add the matching driver. The code uses the SQLAlchemy
  ORM, so the query layer is portable, but the SQLite-specific `connect_args` and
  the absence of migrations must be handled.
- The DB file is state on local disk — ensure it is on a persistent volume and
  backed up; it is **not** ephemeral.

### Configuration & secrets

Read from the environment via `python-dotenv` (`.env` in the working directory,
if present). **Never commit `.env`.**

| Variable | Required | Default | Effect |
|---|---|---|---|
| `ANTHROPIC_API_KEY` | No (needed for real insights) | — | Missing → insights return the fallback object |
| `DATABASE_URL` | No | `sqlite:///expenseflow.db` | SQLAlchemy connection URL |

- The working directory matters: the default DB path and `.env` discovery are
  relative to where the process starts.

### Security posture (read before exposing it)

- **No authentication or authorization.** Every endpoint, including the write
  endpoints, is open. Do not expose this directly to the internet — put it behind
  a gateway / auth proxy, or add auth before any real deployment. (The
  `X-API-Key` support you may have seen belongs to a different checkout, not this
  code.)
- **No CORS middleware** is configured. A browser front-end on a different origin
  (e.g. the Streamlit UI in `ui/`) will be blocked by the browser unless CORS is
  added or it is same-origin / server-to-server.
- **No rate limiting.** `/reports/insights` fans out to a paid external API on
  every call and reads the whole table — it is a cost/DoS amplification point.
- **PII masking is regex-based and best-effort** (`app/sanitize.py`), a PoC
  mitigation, not a guarantee.

### ⚠️ Remove before production

- `app/insights.py:161-163` contains a **TEMPORARY** debug line that logs the
  full prompt (the masked expense payload) at WARNING level on **every** insights
  call. It is explicitly marked for removal. Leaving it in produces noisy logs
  and writes expense data into your log sink. Delete it before deploying.

### Outbound network

- Real insights require outbound HTTPS egress to the Anthropic API. In a locked-
  down network this call will fail — the endpoint degrades to the fallback rather
  than erroring, but you will get no model output.
- The Anthropic call uses SDK-default timeouts; a slow upstream can make the
  insights request take several seconds (clients should use a generous timeout).

### Health & observability

- Liveness/readiness: `GET /health` → `200 {"status":"ok"}`.
- Logging uses the stdlib `logging` module at WARNING for insight failures; there
  is no structured logging or metrics wired up.

---

## Tests

`python -m pytest -q` — `tests/test_api.py` runs against a fresh temporary SQLite
DB per test (overrides `get_db`), covering create/list/fetch/approve and the 409
re-approve conflict. It does not exercise the Anthropic call.
