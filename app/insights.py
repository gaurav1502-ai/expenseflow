"""Spending insights for ExpenseFlow, generated via the Anthropic API.

Given a list of expense dicts, ``generate_insight`` builds a compact text
summary and asks Claude for a short observation about the spending, returned as
strict JSON: an object with a ``summary`` string and a ``bullets`` array of
exactly three strings. The call is best-effort: any API, network, or parsing
failure is logged and a safe fallback object is returned so callers never have
to handle exceptions.
"""

from __future__ import annotations

import json
import logging
import os

import anthropic
from dotenv import load_dotenv

# Load ANTHROPIC_API_KEY (and anything else) from a local .env if present.
load_dotenv()

logger = logging.getLogger(__name__)

# Explicitly requested model. Small token cap: a summary plus three short
# bullets as JSON is plenty.
_MODEL = "claude-sonnet-5"
_MAX_TOKENS = 256

# Forces JSON-only output so the response can be parsed with ``json.loads``.
_SYSTEM_PROMPT = (
    "Respond with JSON only. No prose, no code fences, no markdown. "
    'Return a single object with exactly two keys: "summary" (a string) and '
    '"bullets" (an array of exactly three strings).'
)

# Returned whenever a valid model response cannot be obtained.
_FALLBACK: dict = {
    "summary": "Insights are unavailable right now. Please try again later.",
    "bullets": [
        "No insights could be generated.",
        "Please try again in a little while.",
        "Contact support if this keeps happening.",
    ],
}


def _summarise(expenses: list[dict]) -> str:
    """Render expenses as a compact one-line-per-expense text summary.

    Only the three fields the model needs are included: ``amount_base_minor``
    (integer minor units of the base currency), ``category``, and ``status``.
    Missing fields fall back to a neutral placeholder rather than raising.
    """
    lines: list[str] = []
    for expense in expenses:
        amount = expense.get("amount_base_minor", "?")
        category = expense.get("category", "uncategorised")
        status = expense.get("status", "unknown")
        lines.append(f"- {amount} minor units | {category} | {status}")
    return "\n".join(lines)


def _is_valid_shape(obj: object) -> bool:
    """Return ``True`` if ``obj`` matches the required insight JSON shape.

    The shape is an object with a ``summary`` string and a ``bullets`` array of
    exactly three strings.
    """
    return (
        isinstance(obj, dict)
        and isinstance(obj.get("summary"), str)
        and isinstance(obj.get("bullets"), list)
        and len(obj["bullets"]) == 3
        and all(isinstance(bullet, str) for bullet in obj["bullets"])
    )


def generate_insight(expenses: list[dict]) -> dict:
    """Return a spending insight object for the given expenses.

    The returned object has a ``summary`` string and a ``bullets`` array of
    exactly three strings. Builds a compact summary of the expenses and asks
    the Anthropic Messages API for strict JSON. The response is parsed with
    ``json.loads`` and its shape validated; on a parse or validation failure
    the call is retried once, then a safe fallback object is returned. Any API
    or network error is logged and degrades to the same fallback.
    """
    if not expenses:
        return {
            "summary": "No expenses to analyse yet.",
            "bullets": [
                "No expenses have been submitted.",
                "Submit an expense to get started.",
                "Insights appear once there is data to analyse.",
            ],
        }

    summary = _summarise(expenses)
    prompt = (
        "Here is a list of expenses, each as "
        "'amount (base-currency minor units) | category | status':\n\n"
        f"{summary}\n\n"
        "Summarise this spending. Return a JSON object with a 'summary' key "
        "(one concise sentence) and a 'bullets' key (an array of exactly three "
        "strings, each a single concise sentence observing the spending)."
    )

    # Strip surrounding whitespace: a stray newline/carriage return in the key
    # (common when the value is pasted or exported into the environment) becomes
    # an illegal HTTP header value and fails every request before it is sent.
    api_key = (os.getenv("ANTHROPIC_API_KEY") or "").strip()
    try:
        client = anthropic.Anthropic(api_key=api_key)
    except Exception:
        logger.exception("Failed to create Anthropic client")
        return dict(_FALLBACK)

    # One initial call plus a single retry on parse/validation failure.
    for attempt in range(2):
        try:
            response = client.messages.create(
                model=_MODEL,
                max_tokens=_MAX_TOKENS,
                system=_SYSTEM_PROMPT,
                messages=[{"role": "user", "content": prompt}],
            )
            # content is a list of blocks; concatenate the text blocks.
            text = "".join(
                block.text for block in response.content if block.type == "text"
            ).strip()
            parsed = json.loads(text)
        except Exception:
            # Any API/network/parsing error: log and retry (if attempts remain).
            logger.warning(
                "Insight attempt %d/2 failed", attempt + 1, exc_info=True
            )
            continue

        if _is_valid_shape(parsed):
            return {
                "summary": parsed["summary"],
                "bullets": list(parsed["bullets"]),
            }
        logger.warning(
            "Insight attempt %d/2 returned an unexpected shape", attempt + 1
        )

    # Both attempts exhausted: degrade gracefully.
    return dict(_FALLBACK)
