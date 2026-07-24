# ExpenseFlow — Production Gap Analysis

Audit of the current code (`app/`, `tests/`, repo root) against a production bar.
This is a **PoC**; the gaps below are expected. Each item states the gap, a
**Blocking** (must fix before any real/internet deployment) or **Deferrable**
(needed for maturity, not for a first guarded rollout) classification, and a
rough effort estimate in engineer-days.

**Verdict: not production-ready.** The blocking items below — no authentication,
a committed `.env`, SQLite with no migrations, and no rate limiting — must be
closed first.

## At a glance

| # | Area | Classification | Rough effort |
|---|---|---|---|
| 1 | Authentication & key rotation | **Blocking** | 2–3 d |
| 2 | Input validation | Deferrable (one blocking sub-item) | 0.5–1 d |
| 3 | Rate limiting | **Blocking** | 0.5–1 d |
| 4 | Observability & logging | Deferrable (one blocking sub-item) | 1–2 d |
| 5 | Error handling | Deferrable | 0.5 d |
| 6 | DB migrations & pooling | **Blocking** | 2–4 d |
| 7 | Secrets management | **Blocking** | 0.5 d (urgent) + 1–2 d |
| 8 | Tests & coverage | Deferrable | 2–3 d |
| 9 | Deployment & health checks | **Blocking** | 2–3 d |
| 10 | Data privacy (expense data) | **Blocking** | 1–3 d + policy |

---

## 1. Authentication & key rotation — **Blocking**

**Gap.** There is no authentication or authorization anywhere. Every endpoint,
including the write endpoints (`POST /expenses`, `/approve`, `/reject`), is open
(`app/routes.py` — dependencies are only `get_db`). There is no notion of a
caller identity, no key/JWT verification, and therefore nothing to rotate.
`submitted_by` is a free-text field, not an authenticated principal, so approvals
are unattributable and unauthenticated.

**Effort: 2–3 d.** Add an auth dependency (API key or, better, OAuth2/JWT via a
provider), enforce it on writes (and likely all endpoints), and separate submit
vs approve roles. For keys, store hashes not plaintext and support overlapping
active keys so rotation is zero-downtime. Add an audit trail tying decisions to
the authenticated caller.

## 2. Input validation — Deferrable (one blocking sub-item)

**Gap.** pydantic v2 covers the basics well (`app/schemas.py`): `amount_minor >
0`, `currency` is 3 alphabetic letters upper-cased, and `description` /
`category` / `submitted_by` are non-empty; DB CHECK constraints back these up.
But:
- **No maximum length** on `description`, `category`, or `submitted_by` — a
  client can submit multi-megabyte strings (storage/DoS risk). *This sub-item is
  Blocking.*
- **No upper bound** on `amount_minor` (overflow / absurd values accepted).
- `currency` is validated as *shape*, not against a real ISO-4217 allowlist, so
  `ZZZ` is accepted.
- `category` is unconstrained free text (no enum/allowlist).

**Effort: 0.5–1 d.** Add `max_length` bounds, a sane amount ceiling, an
ISO-4217/category allowlist, and matching DB constraints.

## 3. Rate limiting — **Blocking**

**Gap.** No rate limiting or throttling of any kind (no middleware in
`app/main.py`). `GET /reports/insights` is the sharpest edge: each call fans out
to a **paid** external LLM API *and* reads the entire `expenses` table, so it is a
cost-amplification and DoS vector. Write endpoints are equally unthrottled.

**Effort: 0.5–1 d.** Add per-client limits (e.g. `slowapi`, or enforce at the API
gateway / reverse proxy), with a tighter budget on `/reports/insights`. Prefer
gateway-level limiting if one is in the deployment path.

## 4. Observability & logging — Deferrable (one blocking sub-item)

**Gap.** Only stdlib `logging` at WARNING for insight failures. No request
logging, no request IDs/correlation, no metrics, no tracing, no structured
(JSON) logs. Failures elsewhere are invisible.
- **Blocking sub-item:** `app/insights.py:161-163` is a **TEMPORARY** line that
  logs the full prompt (masked expense payload) at WARNING on *every* insights
  call. It is marked for removal — it writes expense data into the log sink and
  is noisy. Remove before deploy.

**Effort: 1–2 d.** Remove the temp log; add structured logging with request IDs,
request/latency logging middleware, a metrics endpoint (Prometheus) or exporter,
and optionally OpenTelemetry tracing.

## 5. Error handling — Deferrable

**Gap.** Endpoint-level handling is reasonable: explicit 404/409 in
`routes.py::_decide`, 422 from pydantic, and insights are best-effort and never
raise (`app/insights.py` returns a fallback on any error). But there is **no
global exception handler**, so any unhandled error surfaces as a default 500 and,
with `--reload`/debug, may leak internals. No consistent error envelope, no
distinction of client vs server faults beyond the framework defaults.

**Effort: 0.5 d.** Add an app-level exception handler returning a consistent,
non-leaky error shape; ensure debug tracebacks are off in production.

## 6. Database migrations & pooling — **Blocking**

**Gap.** Storage is **SQLite** (`expenseflow.db`), and schema is created via
`Base.metadata.create_all` in the startup lifespan (`app/db.py::init_db`). There
is **no migration framework** (no Alembic) — schema changes are unversioned and
`create_all` won't alter existing tables. SQLite is single-writer and file-based,
so **multiple workers/instances will hit `database is locked`**; there is no real
connection pool to tune (`check_same_thread=False` only).

**Effort: 2–4 d.** Move to a networked DB (PostgreSQL) via `DATABASE_URL` + driver,
configure SQLAlchemy pool sizing, and introduce Alembic with an initial migration
and a deploy-time `upgrade` step. The ORM layer is portable; the SQLite-specific
`connect_args` and the missing migrations are the work.

## 7. Secrets management — **Blocking (urgent)**

**Gap.** **`.env` is committed to git** (tracked; there is **no `.gitignore`** in
the repo at all), and it contains `ANTHROPIC_API_KEY=sk-ant-your-real-key-here`.
The value today is a placeholder, so no live secret has leaked *yet* — but the
pattern guarantees the next real key will be committed. Secrets are loaded only
from `.env`/env with no secrets manager, no rotation, and no separation by
environment. (`expenseflow.db` and `.pyc` files are also tracked — see §10 and
hygiene note below.)

**Effort: 0.5 d urgent + 1–2 d.** *Urgent:* add a `.gitignore` (`.env`, `.venv/`,
`*.db`, `__pycache__/`), `git rm --cached .env expenseflow.db`, and rotate the key
if a real one was ever committed in history. *Follow-up:* move secrets to a
manager (cloud secret store / Vault), inject via environment at runtime, and
document rotation.

## 8. Tests & coverage — Deferrable

**Gap.** `tests/test_api.py` has 5 endpoint tests (create/list/fetch/approve +
409 re-approve) against a temp SQLite DB. No coverage measurement, no CI, and key
paths are untested: the Anthropic insights path (and its fallback), PII masking
(`app/sanitize.py`) — the security-critical regex logic — input-validation edge
cases, and reject/recent endpoints.

**Effort: 2–3 d.** Add `pytest-cov` with a threshold, unit tests for
`sanitize.py`, tests for insights fallback (mock the SDK), validation-boundary
tests, and a CI workflow running tests + lint on every push.

## 9. Deployment & health checks — **Blocking**

**Gap.** `GET /health` exists (liveness), but: no readiness probe (doesn't check
the DB), the documented run command uses `--reload` (dev only), there is no
container image (`Dockerfile`), no process/worker configuration, no
`requirements.txt`/lockfile (dependencies are installed ad hoc), and no CI/CD.
Combined with §6, the service cannot be safely horizontally scaled as-is.

**Effort: 2–3 d.** Add a pinned dependency manifest/lockfile, a `Dockerfile`, a
production run configuration (Uvicorn workers behind a proxy — **one** worker
while on SQLite), a readiness probe that checks the DB, and a deployment pipeline.

## 10. Data privacy (expense data) — **Blocking**

**Gap.** Several concerns for what is effectively financial/personal data:
- **`expenseflow.db` is committed to git** — a database file (potentially with
  real expense rows) is in the repo. Blocking.
- **Descriptions are stored unmasked at rest.** Masking (`app/sanitize.py`) is
  applied only on the way *out* (reads) and before the LLM call; the raw text,
  including any PII, persists in the DB and would be in any backup/replica.
- **Data is sent to a third party.** `/reports/insights` sends expense data
  (amounts/category/status, descriptions masked) to the Anthropic API — needs a
  documented data-processing basis and disclosure.
- **No encryption at rest, no retention/deletion policy, no access controls**
  (compounded by §1), and masking is regex-based and best-effort, not a
  guarantee.

**Effort: 1–3 d + policy.** Remove the DB from git and ignore it (§7), decide and
implement encryption at rest (DB/volume level), define retention/deletion, gate
access via §1, and document the third-party processing. Policy/DPA work is
additional and org-dependent.

---

## Cross-cutting hygiene (quick wins, folded into §7)

The repo tracks files that should be ignored: `.env`, `expenseflow.db`, and
`app/__pycache__/*.pyc`. A single `.gitignore` plus `git rm --cached` for these
closes it and is a prerequisite for §7 and §10. **< 0.5 d.**

## Suggested order

1. **Secrets hygiene** (§7 urgent, §10 DB removal) — minutes to hours, stops the bleeding.
2. **Auth** (§1) and **rate limiting** (§3) — before any exposure.
3. **DB migrations + Postgres** (§6) and **deployment/health** (§9) — before scaling.
4. Validation hardening (§2), observability (§4), error handling (§5).
5. Tests/coverage/CI (§8) — in parallel throughout.
