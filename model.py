"""The only place a model is used.

The model reads. It never decides.

Everything it returns is parsed, range-checked and converted by Python before
any rule sees it. A model that returns nonsense produces "no Skonto found",
never a wrong number on an invoice.
"""

import json
import re
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation

OLLAMA_URL = "http://localhost:11434/api/generate"
MODEL = "ministral-3:3b"
TIMEOUT_SECONDS = 60

# A Skonto above 5% or a window longer than 60 days is not a Skonto, it is a
# misreading. Refuse it rather than pass it to the rules.
MAX_PERCENT = Decimal("5")
MAX_DAYS = 60

SKONTO_PROMPT = """Read the payment terms of a German invoice and report any
Skonto: a discount for paying early.

In shorthand like "2/10" the FIRST number is the percentage and the SECOND is
the number of days. "2/10" means 2 percent if paid within 10 days.

A payment deadline on its own is NOT a Skonto. "30 Tage netto", "zahlbar in
14 Tagen" and "Lastschrifteinzug" say when money is due, with no discount.

Answer with JSON only. Examples:

Terms: 3% Skonto bei Zahlung innerhalb 10 Tagen
{{"skonto_percent": 3, "skonto_days": 10}}

Terms: 2/10, netto 30
{{"skonto_percent": 2, "skonto_days": 10}}

Terms: Zahlung innerhalb 30 Tagen ohne Abzug.
{{"skonto_percent": null, "skonto_days": null}}

Terms: Fällig am 15.01.2027.
{{"skonto_percent": null, "skonto_days": null}}

Now do this one. Return ONLY the JSON, with no other text.

Terms: {terms}"""


class ModelUnavailable(Exception):
    """Ollama is not running, or did not answer in time."""


def ask(prompt: str, model: str = MODEL, timeout: int = TIMEOUT_SECONDS) -> str:
    """Send a prompt to the local model and return its raw text."""
    body = json.dumps({
        "model": model,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0},
    }).encode()

    request = urllib.request.Request(
        OLLAMA_URL, data=body, headers={"Content-Type": "application/json"}
    )

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read())["response"]
    except (urllib.error.URLError, TimeoutError, KeyError, OSError) as problem:
        raise ModelUnavailable(str(problem)) from problem


def _json_from(text: str):
    """Pull the first JSON object out of whatever the model said."""
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    bare = re.search(r"\{.*?\}", text, re.S)
    found = fenced.group(1) if fenced else (bare.group(0) if bare else None)

    if found is None:
        return None
    try:
        return json.loads(found)
    except json.JSONDecodeError:
        return None


def read_skonto(terms: str, ask=ask):
    """Read the Skonto out of free-text payment terms.

    Returns (days, percent). (0, Decimal("0")) means none found -- which is
    also what a confused model, a broken answer or a silent Ollama produce.

    `ask` is an argument so tests can pass a fake and never touch the network.
    """
    none = (0, Decimal("0"))

    if not terms or not terms.strip():
        return none

    try:
        answer = ask(SKONTO_PROMPT.format(terms=terms.strip()))
    except ModelUnavailable:
        return none

    data = _json_from(answer)
    if not isinstance(data, dict):
        return none

    percent, days = data.get("skonto_percent"), data.get("skonto_days")
    if percent is None or days is None:
        return none

    try:
        percent = Decimal(str(percent))
        days = int(days)
    except (InvalidOperation, TypeError, ValueError):
        return none

    # Python decides whether the model's answer is usable.
    if not (Decimal("0") < percent <= MAX_PERCENT):
        return none
    if not (0 < days <= MAX_DAYS):
        return none

    return days, percent
