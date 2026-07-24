# ExpenseFlow — Production Gap Analysis

An audit of the current codebase against a production bar. Each area states the
**gap** (grounded in the code as it stands today), a **classification**, and a
**rough effort** estimate.

- **Blocking** = must be fixed before this handles real expense data / real users.
- **Deferrable** = should be done, but the service can go live to a limited /
  internal audience without it if risk is accepted.
- Effort sizes: **S** ≈ ≤1 day, **M** ≈ 2–4 days, **L** ≈ 1–2 weeks (one engineer,
  rough order-of-magnitude, excludes review/rollout).

> Scope note: this reflects the running code, which differs from
> [`ARCHITECTURE.md`](./ARCHITECTURE.md) in places (FX unimplemented, no
> `app/fx.py`, etc.). See [`HANDOFF.md`](./HANDOFF.md).

## Summary

| # | Area | Classification | Effort |
|---|------|----------------|--------|
| 1 | Authentication & key rotation | **Blocking** | M |
| 2 | Input validation | Deferrable (parts Blocking) | S–M |
| 3 | Rate limiting | **Blocking** | S |
| 4 | Observability & logging | **Blocking** (payload log) / Deferrable (rest) | S–M |
| 5 | Error handling | Deferrable | S |
| 6 | DB migrations & pooling | **Blocking** | M–L |
| 7 | Secrets management | Deferrable | S |
| 8 | Tests & coverage | Deferrable | M |
| 9 | Deployment & health checks | **Blocking** | M |
| 10 | Data privacy (expense data) | **Blocking** | M |

---

## 1. Authentication & key rotation

**Gap.** There is **no authentication or authorization on any endpoint**.
`app/routes.py` wires only `Depends(get_db)` — no identity, no API key, no
session. Anyone who can reach the port can submit, read, **approve, and reject**
expenses, and trigger the (paid) Anthropic insights call. `submitted_by` is a
free-text string supplied by the client, not an authenticated principal, so there
is no trustworthy actor on any action. No concept of key/credential rotation
exists because there are no credentials.

**Classification: Blocking.** An approval workflow with no authN/authZ is not
shippable for real data.

**Effort: M.** Add an auth layer (e.g. API-key or OAuth/JWT dependency),
protect all mutating routes, distinguish submitter vs. approver roles for
approve/reject, and derive `submitted_by` from the authenticated identity. Add a
rotation story for whatever credential scheme is chosen.

## 2. Input validation

**Gap.** Basic validation exists via Pydantic (`app/schemas.py`): `currency`
matches `^[A-Z]{3}$`, `amount_minor > 0`, and `description`/`category`/
`submitted_by` are non-empty. Missing:

- **No maximum bounds.** `amount_minor` has no upper limit (overflow / absurd
  values), and the string fields have **no `max_length`** — unbounded
  `description`/`category`/`submitted_by` are a storage and abuse vector.
- **Currency is format-checked but not validated against a real ISO 4217 set** —
  `ZZZ` is accepted.
- **`GET /expenses/recent/{n}`** takes an unbounded `int n` (`app/routes.py:126`)
  with no upper cap; a large `n` is an easy resource-exhaustion lever. The
  endpoint also has acknowledged bugs.
- `category` is free text, so filtering by category is fragile (no canonical set).

**Classification: Deferrable overall, but the missing length/size caps and the
unbounded `recent/{n}` are Blocking** (cheap DoS / storage abuse).

**Effort: S–M.** Add `max_length` and numeric upper bounds in schemas (S); cap or
remove `recent/{n}` (S); optional ISO-4217 allow-list and category enum (M).

## 3. Rate limiting

**Gap.** **None.** No rate-limiting middleware or dependency anywhere. Every
endpoint is unthrottled, including `GET /reports/insights`, which makes a **paid,
latency-heavy external Anthropic call** on each request — a direct cost- and
abuse-amplification path (one client can run up the bill / exhaust quota).

**Classification: Blocking** — specifically for the insights endpoint; strongly
recommended for all write endpoints.

**Effort: S.** Add a limiter (e.g. `slowapi`, or enforce at the gateway/reverse
proxy) with a strict bucket on `/reports/insights` and sensible defaults
elsewhere. (Adding a library requires sign-off per `CLAUDE.md`; a gateway-level
limit avoids a code dependency.)

## 4. Observability & logging

**Gap.**

- **Sensitive-data logging (urgent).** `app/insights.py:171` has a `TEMPORARY`
  `logger.warning("OUTGOING INSIGHT PAYLOAD: %s", ...)` that logs the **entire
  outgoing insight payload on every call**. Descriptions are PII-masked before
  this point, but it still writes expense contents to logs at `WARNING` on the
  hot path.
- **No structured logging, no request/access logs, no correlation IDs**, beyond
  default Uvicorn output and the module logger in `insights.py`.
- **No metrics** (request rate, latency, error rate, Anthropic call
  success/latency/cost) and **no tracing**.
- **No log configuration** (levels, format, destination) is set up.

**Classification: Blocking for the payload log** (remove/lower it). **Deferrable**
for the broader metrics/tracing story.

**Effort: S** to remove the payload log and set a basic logging config; **M** to
add structured logs, request IDs, and metrics/health instrumentation.

## 5. Error handling

**Gap.** Reasonable in places: routes raise typed `HTTPException` (404/409), and
insights are best-effort with a safe fallback. Gaps:

- **No global exception handler**, so any unexpected error surfaces FastAPI's
  default 500 with a stack trace in logs and a generic body — acceptable, but not
  a consistent error envelope.
- **`GET /expenses/recent/{n}` returns raw ORM objects** (no `response_model`),
  which is brittle and can leak columns; its `rows[0].description.upper()` path is
  fragile. Documented as buggy.
- No standardized error schema / error codes across endpoints.

**Classification: Deferrable** (the buggy `recent` endpoint should be
removed/fixed, which overlaps with §2).

**Effort: S.** Add an exception handler + consistent error envelope; remove or
harden `recent/{n}`.

## 6. Database migrations & pooling

**Gap.**

- **No migrations.** Schema is created with `Base.metadata.create_all()` at
  startup (`app/db.py:58`), which only creates missing tables — it **cannot alter
  an existing schema**. Any column change to a populated DB requires manual
  intervention. No Alembic (confirmed: no `alembic.ini`/`migrations/`).
- **SQLite single-file storage** (`sqlite:///./expenseflow.db`) is unsuitable for
  concurrent production writes; it forces **single-instance/single-worker**
  deployment and risks `database is locked` under contention.
- **No connection-pool configuration** — `create_engine` is called with defaults
  (`app/db.py:31`); no `pool_size`/`max_overflow`/`pool_pre_ping`, which matters
  once a networked DB is used.

**Classification: Blocking.** Migrations and a server-grade database are
prerequisites for evolving and scaling real data.

**Effort: M–L.** Introduce Alembic and an initial migration (M); migrate
`DATABASE_URL` to Postgres and tune pool settings (M); data migration from the
existing SQLite file if any real data exists (adds to L).

## 7. Secrets management

**Gap.** `ANTHROPIC_API_KEY` is read from the environment with a `.env` fallback
(`load_dotenv(override=False)`; a real env var wins). `.env` is git-ignored and
**not tracked** (verified) — good. Gaps:

- **No integration with a secret manager** (Vault, AWS/GCP secrets, etc.); relies
  on operators exporting the var or maintaining a `.env` on the host.
- **No rotation mechanism** for the Anthropic key (ties into §1).
- The committed `.env` template historically held a placeholder; ensure no real
  key ever lands in `.env` in an image or repo.

**Classification: Deferrable.** The current env-var approach is acceptable for a
first controlled deployment if injected via the platform's secret store.

**Effort: S.** Wire the key from the platform secret manager; document rotation.

## 8. Tests & coverage

**Gap.** `tests/test_api.py` covers the core flows well (submit→201/pending,
status filtering, 404, approve, re-approve→409) against throwaway DBs — 5 tests,
all passing. Not covered:

- **`app/insights.py`** — no tests for parsing, the code-fence handling, shape
  validation, or the fallback path (this module has already regressed once).
- **`app/sanitize.py`** — the PII-masking regexes (email/card/phone ordering)
  have **no tests**, despite being a privacy control.
- **`reject`** endpoint, **`GET /reports/insights`**, and **`recent/{n}`** are
  untested.
- **Validation edge cases** (bad currency, non-positive amount, oversized input).
- **No coverage measurement** (`pytest-cov`) and **no CI** to run tests on change.

**Classification: Deferrable** (but raise coverage on the privacy/insight code
before relying on those controls).

**Effort: M.** Add unit tests for `sanitize` and `insights` (incl. fenced-JSON
and fallback), endpoint tests for reject/insights, validation tests, and coverage
reporting + a CI hook.

## 9. Deployment & health checks

**Gap.**

- **No deployment artifacts** — no `Dockerfile`, `docker-compose`, or CI/CD
  config (verified). No pinned dependency manifest (`requirements.txt` /
  `pyproject.toml`) either, so builds aren't reproducible.
- **Health check is liveness-only.** `GET /health` returns a static
  `{"status":"ok"}` (`app/main.py`) — it does **not** check DB connectivity or
  readiness, so a broken DB still reports healthy.
- The documented run command uses `--reload` (dev-only); no production process
  model (workers, restart policy) is defined.

**Classification: Blocking.** Reproducible builds and a real readiness check are
table stakes for a managed deployment.

**Effort: M.** Add a pinned dependency manifest + `Dockerfile`, a `/ready`
endpoint (or extend `/health`) that pings the DB, and a minimal CI pipeline
(lint/test/build).

## 10. Data privacy (expense data)

**Gap.** Some controls exist: `app/sanitize.py` redacts emails/phones/card
numbers from descriptions on read endpoints and before descriptions are sent to
Anthropic. Remaining gaps:

- **Raw PII is stored unmasked** in the DB (`description` column holds the
  original text); masking is applied only on egress. There is **no encryption at
  rest** (plain SQLite file) and **no access control** (see §1) to that data.
- **Third-party data sharing.** Expense data (masked descriptions + amounts +
  categories) is sent to the **Anthropic API** for insights. This needs an
  explicit data-processing decision, a DPA, and disclosure — it may be
  unacceptable for some finance data regardless of masking.
- **Masking is best-effort regex** — it will miss names, addresses, free-form
  account references, and non-standard formats. It should not be treated as a
  guarantee.
- **No data retention/deletion policy**, no audit trail of who viewed/approved
  what, and the payload logging in §4 writes expense contents to logs.

**Classification: Blocking.** Storing and externally transmitting financial PII
without encryption at rest, access control, retention rules, or a data-sharing
decision is not production-ready.

**Effort: M.** Encrypt at rest (or use a managed encrypted DB), gate data behind
auth (§1), formalize the Anthropic data-sharing decision + retention/deletion
policy, remove payload logging (§4), and treat regex masking as defense-in-depth,
not the primary control.

---

## Recommended order (blocking first)

1. **§1 Auth** and **§10 data privacy / access control** — the biggest exposure.
2. **§4 remove the payload log** (fast, high-value) and **§3 rate-limit the
   insights endpoint** (cost/abuse).
3. **§9 deployment artifacts + readiness check** and **§6 migrations + real DB**.
4. **§2 input bounds** (fold in the `recent/{n}` fix from §5).
5. **§8 tests/coverage** and **§7 secret-manager integration** to harden.
