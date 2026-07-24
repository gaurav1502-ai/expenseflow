# ExpenseFlow — Handoff

Operational handoff for ExpenseFlow: what the service does, how it is put
together, and what you need to know to deploy and run it. It reflects the code
as it currently stands, which in a few places differs from the intended design
in [`ARCHITECTURE.md`](./ARCHITECTURE.md) (those gaps are called out).

> **Maturity:** Proof of concept. SQLite single-file storage, no authentication,
> and FX conversion is stubbed. Read [Known gaps](#known-gaps--gotchas) before
> putting this in front of anyone.

## What it does

A small expense submission and approval API. One journey:

1. **Submit** an expense (amount in integer minor units, currency, category,
   description, submitter). It is stored `pending`.
2. **Normalise** the amount to the base currency (INR) on write. *(FX is not yet
   wired — see [Known gaps](#known-gaps--gotchas).)*
3. **Approve or reject** it — a one-way, atomic transition.

It also serves an **AI spending-insights** report (`GET /reports/insights`) that
summarises all expenses via the Anthropic API.

Full endpoint list and request/response shapes are in the
[README](../README.md#endpoint-reference) and `ARCHITECTURE.md §2`.

## How it works

### Components

| Module            | Responsibility                                                        |
| ----------------- | --------------------------------------------------------------------- |
| `app/main.py`     | FastAPI app; `lifespan` startup calls `init_db()`; defines `/health`. |
| `app/db.py`       | SQLAlchemy engine (SQLite), `SessionLocal`, `Base`, `get_db` dependency, `init_db`. |
| `app/models.py`   | `Expense` ORM model + `ExpenseStatus` enum; DB `CHECK` constraint on status. |
| `app/schemas.py`  | Pydantic v2 `ExpenseCreate` / `ExpenseOut` with validation.           |
| `app/routes.py`   | All expense endpoints; validate → convert → persist → return; state guard. |
| `app/insights.py` | Anthropic call for insights; PII masking + prompt-injection defence; safe fallback. |
| `app/sanitize.py` | `mask_pii` / `mask_expense` — redacts emails, phones, card numbers.   |
| `ui/app.py`       | Optional Streamlit front-end; talks to the API over HTTP only.        |

### Request lifecycle

- The app is a standard ASGI FastAPI application (`app.main:app`), served by
  Uvicorn.
- On **startup**, `lifespan` calls `init_db()`, which runs
  `Base.metadata.create_all()` — it creates the `expenses` table if missing and
  is safe to call repeatedly. **There are no migrations**; schema changes to an
  existing DB file are not handled automatically.
- Each request gets a SQLAlchemy session via the `get_db` dependency, always
  closed afterwards (even on error).

### Data model

Single `expenses` table. Money is stored as **integer minor units** (paise /
cents), never float — see [ADR 0001](./adr/0001-money-as-integer-minor-units.md).
Columns and rationale are in `ARCHITECTURE.md §1`. Key points for operations:

- `amount_minor` is the amount in the submitted `currency`;
  `amount_base_minor` is the amount in base currency (INR).
- `status` ∈ {`pending`, `approved`, `rejected`}, enforced both in code and by a
  SQLite `CHECK` constraint.
- Approve/reject uses a **conditional `UPDATE ... WHERE status='pending'`** so
  concurrent decisions cannot both win; a losing update returns `409`.

### AI insights

- `GET /reports/insights` gathers all expenses, **PII-masks** each description,
  and sends them to the Anthropic **Messages API** as untrusted, delimited data
  (prompt-injection defence). Model: `claude-sonnet-5`, `max_tokens=512`,
  thinking disabled.
- The call is **best-effort**: any API/network/parse failure logs and returns a
  safe fallback object. The endpoint therefore returns **`200` even when the
  model call fails** — check the body, not just the status code.
- Requires network **egress to `api.anthropic.com:443`** and a valid
  `ANTHROPIC_API_KEY`. Without the key, every call returns the fallback.

### Security posture

- **No authentication or authorization** on any endpoint. Anyone who can reach
  the port can read, submit, approve, and reject.
- **PII masking** is applied to descriptions on the read endpoints
  (`GET /expenses`, `GET /expenses/{id}`) and before descriptions leave the
  process to the Anthropic API. The stored row keeps the original text.
- No CORS middleware is configured. The Streamlit UI calls the API
  **server-side** (via `httpx`), so browser CORS is not involved; a browser
  client hitting the API directly would need CORS added.

## What a deployment engineer needs to know

### Runtime

- **Python** 3.10+ (targets 3.12). No `Dockerfile`, `requirements.txt`,
  `pyproject.toml`, or CI config exist yet — dependencies are installed manually
  (see [README setup](../README.md#setup-windows)).
- **Start (dev):** `python -m uvicorn app.main:app --reload`
- **Start (prod-ish):** `python -m uvicorn app.main:app --host 0.0.0.0 --port 8000`
  — **drop `--reload`** (it is a development-only file watcher).
- Default bind without `--host` is `127.0.0.1:8000` (loopback only).

### Configuration (environment variables)

Loaded from the process environment, with a project-root `.env` as a fallback
(`load_dotenv(override=False)` — a real env var always wins over `.env`).

| Variable            | Required            | Default                      | Notes |
| ------------------- | ------------------- | ---------------------------- | ----- |
| `ANTHROPIC_API_KEY` | For insights only   | *(none)*                     | Prefer a real env var / secret store over `.env`. Without it, insights return the fallback. |
| `DATABASE_URL`      | No                  | `sqlite:///./expenseflow.db` | SQLAlchemy URL. **Relative to the process working directory** — pin the CWD or use an absolute path. |

`.env` is git-ignored. Do not bake secrets into images; inject
`ANTHROPIC_API_KEY` via the platform's secret mechanism.

### Persistence

- Default storage is a **single SQLite file** (`expenseflow.db`) at the working
  directory. It needs a **writable, persistent volume**; an ephemeral container
  filesystem loses all data on restart.
- **No backup/restore tooling** is provided — back up the file (or the volume)
  externally.
- No migration framework — a schema change means recreating or hand-migrating
  the DB file.

### Scaling & concurrency

- SQLite + a file means **run a single instance / single worker**. Do **not**
  scale to multiple Uvicorn workers or replicas against the same file — writers
  contend and you risk `database is locked` errors. For real concurrency,
  migrate `DATABASE_URL` to a server database (e.g. Postgres) first.
- `check_same_thread=False` is set so SQLite works under Uvicorn's thread pool.

### Networking

- Inbound: one HTTP port (default 8000).
- Outbound: **HTTPS to `api.anthropic.com`** is required for `/reports/insights`.
  If egress is restricted, that endpoint degrades to the fallback (everything
  else still works).

### Health & observability

- **Liveness/readiness probe:** `GET /health` → `{"status":"ok"}`.
- Logging is standard Uvicorn/Python logging (stdout/stderr). Insight failures
  log at `WARNING`.
- ⚠️ `app/insights.py` contains a **`TEMPORARY` `logger.warning` that logs the
  full outgoing insight payload** (masked descriptions included) on **every**
  insights call. Remove or lower this before production — it is noisy and writes
  expense data to logs.

## Known gaps & gotchas

- **FX not wired.** `amount_base_minor` is set equal to `amount_minor` 1:1 in
  `app/routes.py` (`TODO(fx)`), regardless of the submitted currency. There is
  no `app/fx.py` yet, despite `ARCHITECTURE.md §3` describing one. Amounts in
  non-INR currencies are **not actually converted**.
- **No auth.** See [Security posture](#security-posture).
- **`GET /expenses/recent/{n}` is experimental and buggy** (its own docstring
  says so): no `response_model`, no PII masking, unstable shape. Don't rely on
  it; prefer `GET /expenses`.
- **Temporary payload logging** in `app/insights.py` (see above).
- **`ARCHITECTURE.md` is partly aspirational** — it references `app/fx.py`,
  `.env.example`, `requirements.txt`, `502` FX errors, and `decided_at`/FX audit
  behaviour that are planned, not all present. Treat this handoff and the code as
  the source of truth for what runs today.

## Runbook quick reference

```bash
# Install deps (no requirements.txt yet — see README)
python -m pip install fastapi uvicorn httpx "pydantic>=2" SQLAlchemy python-dotenv anthropic pytest

# Configure
export ANTHROPIC_API_KEY="sk-ant-..."         # for insights
export DATABASE_URL="sqlite:////data/expenseflow.db"   # absolute path on a persistent volume

# Run (production style)
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000

# Verify
curl http://127.0.0.1:8000/health             # {"status":"ok"}
python -m pytest -q                            # test suite (uses throwaway DBs)
```
