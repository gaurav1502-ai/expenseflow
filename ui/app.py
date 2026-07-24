"""Streamlit front-end for the ExpenseFlow API.

A thin UI over the expense endpoints: submit a new expense, browse existing
ones in a table, and generate AI spending insights. All data comes from the
API over HTTP (httpx); this app holds no business logic and no database. The
API base URL is read from the ``API_BASE`` environment variable and defaults
to ``http://127.0.0.1:8000``. Connection failures are shown as a friendly
message rather than a stack trace.

Run:  python -m streamlit run ui/app.py
"""

from __future__ import annotations

import os

import httpx
import streamlit as st

API_BASE = os.getenv("API_BASE", "http://127.0.0.1:8000").rstrip("/")

# Amounts are stored by the API as integer minor units (paise / cents). The
# form collects a human-friendly major-unit amount and we convert on write.
_MINOR_UNITS_PER_MAJOR = 100

# Human-friendly labels for the API's status values (see app/models.py).
_STATUS_LABELS = {
    "pending": "🕓 Pending",
    "approved": "✅ Approved",
    "rejected": "❌ Rejected",
}

_CONNECTION_HINT = (
    f"Could not reach the ExpenseFlow API at **{API_BASE}**. "
    "Is it running? Start it with "
    "`python -m uvicorn app.main:app --reload`, or set the `API_BASE` "
    "environment variable to point at the right host."
)


def _status_label(status: object) -> str:
    """Render a status value as a clear, human-friendly label.

    Falls back to a title-cased version of any value the API returns that is
    not in the known set, so an unexpected status is still readable.
    """
    if isinstance(status, str):
        return _STATUS_LABELS.get(status, status.title())
    return "—"


def _format_amount(minor: object, currency: str | None = None) -> str:
    """Format integer minor units as major units with two decimals (display only).

    ``minor`` is an integer amount in minor units (paise / cents). The base
    currency is INR, so INR amounts are shown with a ``₹`` symbol; other
    currencies are suffixed with their ISO code (e.g. ``12.34 USD``). This is a
    presentation helper only — amounts sent to the API stay in minor units.
    """
    try:
        major = int(minor) / _MINOR_UNITS_PER_MAJOR
    except (TypeError, ValueError):
        return "—"
    if currency in (None, "INR"):
        return f"₹{major:,.2f}"
    return f"{major:,.2f} {currency}"


def _display_rows(expenses: list[dict]) -> list[dict]:
    """Build display-only rows with formatted amounts and clear status labels.

    The original amounts (in the submitted currency) and the base-currency
    (INR) amounts are both formatted for reading; the underlying integer minor
    units are never mutated.
    """
    return [
        {
            "ID": expense.get("id"),
            "Status": _status_label(expense.get("status")),
            "Amount": _format_amount(
                expense.get("amount_minor"), expense.get("currency")
            ),
            "Amount (INR)": _format_amount(expense.get("amount_base_minor"), "INR"),
            "Category": expense.get("category"),
            "Description": expense.get("description"),
            "Submitted by": expense.get("submitted_by"),
            "Created": expense.get("created_at"),
        }
        for expense in expenses
    ]


def _error_message(exc: Exception) -> str:
    """Build a friendly connection/HTTP error message, never a traceback."""
    if isinstance(exc, httpx.HTTPStatusError):
        detail = exc.response.text
        try:
            detail = exc.response.json().get("detail", detail)
        except Exception:
            pass
        return f"The API returned an error ({exc.response.status_code}): {detail}"
    return _CONNECTION_HINT


def _friendly_error(exc: Exception) -> None:
    """Render a connection/HTTP error as a friendly message, never a traceback."""
    st.error(_error_message(exc))


def submit_expense(payload: dict) -> dict:
    """POST a new expense to the API.

    Returns an outcome dict: ``{"ok": True, "data": <expense>}`` on success or
    ``{"ok": False, "error": <message>}`` on failure. The error is returned
    (not rendered here) so the caller can display it after a rerun.
    """
    try:
        response = httpx.post(f"{API_BASE}/expenses", json=payload, timeout=10.0)
        response.raise_for_status()
        return {"ok": True, "data": response.json()}
    except Exception as exc:  # noqa: BLE001 - surfaced to the user friendlily
        return {"ok": False, "error": _error_message(exc)}


def fetch_expenses() -> list[dict] | None:
    """GET the list of expenses from the API, or ``None`` on failure."""
    try:
        response = httpx.get(f"{API_BASE}/expenses", timeout=10.0)
        response.raise_for_status()
        return response.json()
    except Exception as exc:  # noqa: BLE001 - surfaced to the user friendlily
        _friendly_error(exc)
        return None


def fetch_insights() -> dict | None:
    """GET AI spending insights from the API, or ``None`` on failure."""
    try:
        response = httpx.get(f"{API_BASE}/reports/insights", timeout=60.0)
        response.raise_for_status()
        return response.json().get("insight", {})
    except Exception as exc:  # noqa: BLE001 - surfaced to the user friendlily
        _friendly_error(exc)
        return None


st.set_page_config(page_title="ExpenseFlow", page_icon="💸")
st.title("💸 ExpenseFlow")
st.caption(
    "Submit expenses, track their approval status, and generate AI spending "
    f"insights. Connected to `{API_BASE}`."
)

# --- Submit a new expense --------------------------------------------------
st.header("Submit an expense")

# Streamlit reruns top-to-bottom, so we disable the submit button while a
# request is in flight using session state across two reruns:
#   1. click captures the payload, flips ``submitting`` on, and reruns;
#   2. the rerun renders the button disabled, performs the POST, then reruns
#      again to re-enable it. The outcome is stashed so it survives the reruns.
st.session_state.setdefault("submitting", False)
st.session_state.setdefault("pending_payload", None)
st.session_state.setdefault("last_outcome", None)

with st.form("submit_expense", clear_on_submit=True):
    amount = st.number_input("Amount", min_value=0.01, value=1.00, step=1.0, format="%.2f")
    currency = st.text_input("Currency", value="INR", max_chars=3).upper()
    category = st.text_input("Category", value="")
    description = st.text_input("Description", value="")
    submitted_by = st.text_input("Submitted by", value="")
    submitted = st.form_submit_button(
        "Submitting…" if st.session_state.submitting else "Submit expense",
        disabled=st.session_state.submitting,
    )

# Phase 1: a fresh click — validate, capture the payload, and rerun so the
# button re-renders in its disabled/in-flight state.
if submitted and not st.session_state.submitting:
    if not (currency and category and description and submitted_by):
        st.warning("Please fill in every field before submitting.")
    else:
        st.session_state.pending_payload = {
            "amount_minor": round(amount * _MINOR_UNITS_PER_MAJOR),
            "currency": currency,
            "category": category,
            "description": description,
            "submitted_by": submitted_by,
        }
        st.session_state.submitting = True
        st.rerun()

# Phase 2: a request is in flight — perform it, then re-enable the button.
if st.session_state.submitting and st.session_state.pending_payload is not None:
    with st.spinner("Submitting expense…"):
        outcome = submit_expense(st.session_state.pending_payload)
    st.session_state.pending_payload = None
    st.session_state.submitting = False
    st.session_state.last_outcome = outcome
    st.rerun()

# Show the result of the most recent submission (survives the reruns above).
if st.session_state.last_outcome is not None:
    outcome = st.session_state.last_outcome
    if outcome["ok"]:
        created = outcome["data"]
        st.success(
            f"Submitted expense #{created['id']} — {_status_label(created['status'])}."
        )
    else:
        st.error(outcome["error"])
    st.session_state.last_outcome = None

# --- Existing expenses -----------------------------------------------------
st.header("Existing expenses")
if st.button("Refresh list"):
    pass  # a click just reruns the script, re-fetching below

expenses = fetch_expenses()
if expenses is not None:
    if expenses:
        st.dataframe(_display_rows(expenses), use_container_width=True)
    else:
        st.info("No expenses yet. Submit one above to get started.")

# --- Insights --------------------------------------------------------------
st.header("Insights")
if st.button("Generate insights"):
    insight = fetch_insights()
    if insight is not None:
        summary = insight.get("summary", "")
        bullets = insight.get("bullets", [])
        if summary:
            st.subheader("Summary")
            st.write(summary)
        if bullets:
            st.subheader("Highlights")
            for bullet in bullets:
                st.markdown(f"- {bullet}")
