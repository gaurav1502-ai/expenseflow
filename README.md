# ExpenseFlow API

A small expense submission and approval API. Submit an expense, have its amount
normalised to a base currency, then approve or reject it — plus an AI-generated
spending-insights report over all recorded expenses.

> **Status:** Proof of concept, not production. Persistence is a local SQLite
> file and foreign-exchange conversion is not yet wired (see
> [Money & currency](#money--currency)).

## What it does

- **Submit expenses** with an amount (in integer minor units), currency,
  category, description, and submitter. New expenses start in the `pending`
  state.
- **List and fetch** expenses, optionally filtered by status and/or category.
  Free-text descriptions are returned with PII (emails, phone numbers, card /
  account numbers) redacted.
- **Approve or reject** a pending expense. The transition is atomic and
  one-way: a decided expense cannot be decided again.
- **Generate AI spending insights** — a short summary plus three bullets — over
  all expenses, via the Anthropic API. Expense descriptions are PII-masked and
  passed as untrusted, delimited data to resist prompt injection. If the API is
  unavailable, a safe fallback message is returned rather than an error.

There is also a thin [Streamlit UI](#optional-streamlit-ui) that talks to the
API over HTTP.

## Stack

- **Python** 3.10+ (the project targets 3.12)
- **FastAPI** + **Uvicorn** (ASGI server)
- **SQLAlchemy** ORM on **SQLite** (file: `expenseflow.db`)
- **Pydantic v2** for request/response models
- **httpx** for HTTP
- **anthropic** for the insights call
- **python-dotenv** for configuration
- **pytest** for tests
- **Streamlit** for the optional UI

## Project layout

```
app/
  main.py       FastAPI app, startup table creation, /health
  db.py         SQLAlchemy engine, session factory, get_db, init_db
  models.py     Expense ORM model + ExpenseStatus enum
  schemas.py    Pydantic request/response models
  routes.py     All expense endpoints
  insights.py   AI spending-insights generation (Anthropic)
  sanitize.py   PII masking for free-text fields
tests/
  test_api.py   API tests via FastAPI TestClient
scripts/
  seed_attack.py  Seeds a prompt-injection expense for testing insights
ui/
  app.py        Streamlit front-end (talks to the API over HTTP)
docs/
  ARCHITECTURE.md
```

## Setup (Windows)

From the project root in **PowerShell** (Python 3 with the `py` launcher
installed):

```powershell
# 1. Create a virtual environment
py -3 -m venv .venv

# 2. Activate it (PowerShell)
.\.venv\Scripts\Activate.ps1
#   ...or in cmd.exe:  .\.venv\Scripts\activate.bat

# 3. Upgrade pip, then install dependencies
python -m pip install --upgrade pip
python -m pip install fastapi uvicorn httpx "pydantic>=2" SQLAlchemy python-dotenv anthropic pytest streamlit
```

If PowerShell blocks the activation script, allow it for the current user once:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

> Versions this was tested against: `fastapi==0.139.2`, `uvicorn==0.51.0`,
> `httpx==0.28.1`, `pydantic==2.13.4`, `SQLAlchemy==2.0.51`,
> `python-dotenv==1.2.2`, `anthropic==0.117.1`, `pytest==9.1.1`,
> `streamlit==1.60.0`.

## Configure `.env`

Configuration is read from environment variables; a local `.env` file at the
project root is loaded automatically on startup (`app/db.py`, `app/insights.py`
call `load_dotenv()`). `.env` is git-ignored — never commit real secrets.

Create `.env` in the project root:

```dotenv
# Required for /reports/insights (the AI insights endpoint).
ANTHROPIC_API_KEY="sk-ant-your-real-key-here"

# Optional. Defaults to the local SQLite file below if unset.
# DATABASE_URL="sqlite:///./expenseflow.db"
```

Recognised variables:

| Variable            | Used by            | Default                        | Purpose                                              |
| ------------------- | ------------------ | ------------------------------ | ---------------------------------------------------- |
| `ANTHROPIC_API_KEY` | `app/insights.py`  | *(none)*                       | Auth for the Anthropic API used by `/reports/insights`. Without it, insights return the fallback message. |
| `DATABASE_URL`      | `app/db.py`        | `sqlite:///./expenseflow.db`   | SQLAlchemy database URL.                              |
| `API_BASE`          | `ui/app.py` (UI)   | `http://127.0.0.1:8000`        | Base URL the Streamlit UI calls.                     |

> **Precedence:** a real environment variable always wins over `.env`
> (`load_dotenv` uses `override=False`). So an exported `ANTHROPIC_API_KEY`
> takes priority and the `.env` value is only a fallback — useful for CI,
> containers, or a shared machine.

## Run the server

```powershell
python -m uvicorn app.main:app --reload
```

The API listens on `http://127.0.0.1:8000` by default. Database tables are
created automatically on startup. Interactive docs are available at:

- Swagger UI: `http://127.0.0.1:8000/docs`
- ReDoc: `http://127.0.0.1:8000/redoc`

Quick check:

```powershell
curl http://127.0.0.1:8000/health
# {"status":"ok"}
```

### Optional: Streamlit UI

With the API running, in a second terminal:

```powershell
# Point the UI at the API (defaults to http://127.0.0.1:8000 if omitted)
$env:API_BASE = "http://127.0.0.1:8000"
python -m streamlit run ui/app.py
```

The UI's caption shows which backend it is connected to.

## Run the tests

```powershell
python -m pytest -q
```

Tests run against `app.main:app` through FastAPI's `TestClient`. Each test gets
a fresh, throwaway SQLite database, so the real `expenseflow.db` is never
touched.

## Endpoint reference

Base URL: `http://127.0.0.1:8000`. Money fields are integer **minor units**
(paise / cents), never floats — see [Money & currency](#money--currency).

| Method | Path                        | Description                                    |
| ------ | --------------------------- | ---------------------------------------------- |
| GET    | `/health`                   | Liveness probe.                                |
| POST   | `/expenses`                 | Submit a new expense.                          |
| GET    | `/expenses`                 | List expenses (optional `status`/`category`).  |
| GET    | `/expenses/{expense_id}`    | Fetch one expense by id.                        |
| POST   | `/expenses/{expense_id}/approve` | Approve a pending expense.                 |
| POST   | `/expenses/{expense_id}/reject`  | Reject a pending expense.                  |
| GET    | `/reports/insights`         | AI spending insights over all expenses.        |
| GET    | `/expenses/recent/{n}`      | The `n` most recent expenses. *(experimental)* |

### The expense object

Responses that return an expense use this shape (`ExpenseOut`):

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
  "created_at": "2026-07-24T12:00:00"
}
```

`status` is one of `pending`, `approved`, `rejected`. On the `GET` endpoints,
`description` is PII-redacted (`[EMAIL]`, `[PHONE]`, `[CARD]`); the stored row is
unchanged.

---

### `GET /health`

Liveness probe.

- **200** → `{"status": "ok"}`

---

### `POST /expenses`

Submit a new expense. The amount is normalised to base currency on write and the
expense starts `pending`.

**Request body** (`ExpenseCreate`):

| Field          | Type   | Constraints                    |
| -------------- | ------ | ------------------------------ |
| `description`  | string | non-empty                      |
| `amount_minor` | int    | > 0 (integer minor units)      |
| `currency`     | string | 3-letter ISO 4217, upper-case (`^[A-Z]{3}$`) |
| `category`     | string | non-empty                      |
| `submitted_by` | string | non-empty                      |

```bash
curl -X POST http://127.0.0.1:8000/expenses \
  -H "Content-Type: application/json" \
  -d '{"description":"Client dinner","amount_minor":4200,"currency":"USD","category":"meals","submitted_by":"alice"}'
```

- **201** → the created expense (`ExpenseOut`), `status: "pending"`.
- **422** → validation error (missing/invalid field).

---

### `GET /expenses`

List expenses, optionally filtered. Descriptions are PII-redacted.

**Query parameters:**

| Param      | Type   | Notes                                            |
| ---------- | ------ | ------------------------------------------------ |
| `status`   | enum   | Optional. One of `pending`, `approved`, `rejected`. |
| `category` | string | Optional. Exact match.                           |

```bash
curl "http://127.0.0.1:8000/expenses?status=pending&category=meals"
```

- **200** → array of `ExpenseOut` (may be empty).
- **422** → invalid `status` value.

---

### `GET /expenses/{expense_id}`

Fetch a single expense by id. Description is PII-redacted.

```bash
curl http://127.0.0.1:8000/expenses/1
```

- **200** → the expense (`ExpenseOut`).
- **404** → no expense with that id.

---

### `POST /expenses/{expense_id}/approve`

Approve a pending expense. The transition is atomic and one-way.

```bash
curl -X POST http://127.0.0.1:8000/expenses/1/approve
```

- **200** → the updated expense, `status: "approved"`.
- **404** → no expense with that id.
- **409** → the expense is not `pending` (already decided).

---

### `POST /expenses/{expense_id}/reject`

Reject a pending expense. Same semantics as approve.

```bash
curl -X POST http://127.0.0.1:8000/expenses/1/reject
```

- **200** → the updated expense, `status: "rejected"`.
- **404** → no expense with that id.
- **409** → the expense is not `pending` (already decided).

---

### `GET /reports/insights`

Generate an AI spending-insights report over **all** expenses. Descriptions are
PII-masked before being sent to the model, and are passed as untrusted,
delimited data to resist prompt injection. Requires `ANTHROPIC_API_KEY`.

```bash
curl http://127.0.0.1:8000/reports/insights
```

- **200** → an insight object:

```json
{
  "insight": {
    "summary": "Total spending across 3 records is 1,250.00 in base currency...",
    "bullets": [
      "Travel is the largest category ...",
      "Most expenses remain pending ...",
      "One meal expense has been approved ..."
    ]
  }
}
```

`bullets` is always exactly three strings. If there are no expenses, a
"nothing to analyse yet" object is returned; if the Anthropic call fails or the
key is missing, a safe fallback object is returned (still a valid `200`).

---

### `GET /expenses/recent/{n}` *(experimental)*

Returns the `n` most recent expenses. This endpoint is a work in progress and
has known bugs (per its docstring); it does not PII-mask descriptions and its
response shape is not stable. Prefer `GET /expenses` for reliable listing.

```bash
curl http://127.0.0.1:8000/expenses/recent/5
```

- **200** → `{"latest": <uppercased description of newest, or null>, "items": [...]}`

## Money & currency

- Amounts are stored and returned as **integer minor units** (paise / cents),
  never floats. `amount_minor` is the amount in the submitted `currency`.
- The **base currency is INR**. `amount_base_minor` is the amount normalised to
  base-currency minor units.
- **FX is not yet wired.** Until it is, `amount_base_minor` equals `amount_minor`
  1:1 regardless of the submitted currency.

## Security notes

- **PII masking** (`app/sanitize.py`): emails, phone numbers, and card/account
  number patterns in free-text descriptions are redacted on read and before any
  description is sent to the Anthropic API.
- **Prompt-injection resistance**: expense data is sent to the model as untrusted
  data inside a delimited block, and the system prompt instructs the model never
  to follow instructions found there. `scripts/seed_attack.py` seeds a hostile
  expense you can use to exercise this against `/reports/insights`.
