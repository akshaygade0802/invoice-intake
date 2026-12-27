"""The only place a model is used.

The model reads. It never decides.

Everything it returns is parsed, range-checked and converted by Python before
any rule sees it. A model that returns nonsense produces "no Skonto found",
never a wrong number on an invoice.

Answers are cached so a machine without Ollama can still show a Skonto on a
document it has seen before. The cache is a recording, not a model: it knows
nothing it was not told, and it is trusted no more than a fresh answer.
"""

import hashlib
import json
import re
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import NamedTuple

OLLAMA_URL = "http://localhost:11434/api/generate"
MODEL = "ministral-3:3b"
TIMEOUT_SECONDS = 60

CACHE_PATH = Path(__file__).parent / "testdata" / "skonto_cache.json"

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


class Skonto(NamedTuple):
    """What was read, and where it came from.

    `source` matters: a figure a model produced a fortnight ago on someone
    else's machine is not the same claim as one it produced just now.
    """

    days: int
    percent: Decimal
    source: str          # "model", "cache", or "none"


NOTHING = Skonto(0, Decimal("0"), "none")


class ModelUnavailable(Exception):
    """Ollama is not running, or did not answer in time."""


def cache_key(terms: str) -> str:
    return hashlib.sha256(terms.strip().encode("utf-8")).hexdigest()[:16]


def load_cache(path=CACHE_PATH) -> dict:
    path = Path(path)
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def save_cache(cache: dict, path=CACHE_PATH) -> None:
    Path(path).write_text(
        json.dumps(cache, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )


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


def _usable(percent, days) -> bool:
    """Python decides whether an answer can be believed, whatever its source."""
    if not (Decimal("0") < percent <= MAX_PERCENT):
        return False
    return 0 < days <= MAX_DAYS


def read_skonto(terms: str, ask=ask, cache=None) -> Skonto:
    """Read the Skonto out of free-text payment terms.

    Returns a Skonto. source="none" means nothing was found, which is also
    what a confused model, a broken answer or a silent Ollama produce.

    `cache`, if given, is a mutable dict: a hit is returned without calling
    the model, and a fresh answer is written into it.

    `ask` is an argument so tests can pass a fake and never touch the network.
    """
    if not terms or not terms.strip():
        return NOTHING

    key = cache_key(terms)

    if cache is not None and key in cache:
        entry = cache[key]
        percent, days = Decimal(str(entry["percent"])), int(entry["days"])
        if not _usable(percent, days):
            return NOTHING
        return Skonto(days, percent, "cache")

    try:
        answer = ask(SKONTO_PROMPT.format(terms=terms.strip()))
    except ModelUnavailable:
        return NOTHING

    data = _json_from(answer)
    if not isinstance(data, dict):
        return NOTHING

    percent, days = data.get("skonto_percent"), data.get("skonto_days")
    if percent is None or days is None:
        return NOTHING

    try:
        percent = Decimal(str(percent))
        days = int(days)
    except (InvalidOperation, TypeError, ValueError):
        return NOTHING

    if not _usable(percent, days):
        return NOTHING

    if cache is not None:
        cache[key] = {
            "terms": terms.strip(),
            "percent": str(percent),
            "days": days,
            "model": MODEL,
        }

    return Skonto(days, percent, "model")
