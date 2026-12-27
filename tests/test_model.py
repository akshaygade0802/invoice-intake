from decimal import Decimal

import pytest

from model import NOTHING, ModelUnavailable, Skonto, read_skonto

TERMS = "2% Skonto innerhalb 10 Tagen, 30 Tage netto."


def answering(text):
    """A fake model that always gives the same answer."""
    return lambda prompt: text


def never(prompt):
    raise AssertionError("the model should not have been asked")


@pytest.mark.parametrize("answer,days,percent", [
    ('{"skonto_percent": 2, "skonto_days": 10}', 10, "2"),
    ('```json\n{"skonto_percent": 3, "skonto_days": 14}\n```', 14, "3"),
    ('Here it is:\n{"skonto_percent": 2.5, "skonto_days": 8}\nHope that helps!', 8, "2.5"),
    ('{"skonto_percent": "2", "skonto_days": "10"}', 10, "2"),
])
def test_an_answer_we_can_use(answer, days, percent):
    assert read_skonto(TERMS, ask=answering(answer)) == Skonto(days, Decimal(percent), "model")


@pytest.mark.parametrize("answer", [
    '{"skonto_percent": null, "skonto_days": null}',
    '{"skonto_percent": null, "skonto_days": 14}',
    '{"skonto_percent": 200, "skonto_days": 10}',
    '{"skonto_percent": 2, "skonto_days": 9999}',
    '{"skonto_percent": 2, "skonto_days": -3}',
    '{"discount": 2, "days": 10}',
    'I think the discount is two percent within ten days.',
    '',
])
def test_anything_unusable_means_no_skonto(answer):
    assert read_skonto(TERMS, ask=answering(answer)) == NOTHING


def test_empty_terms_never_reach_the_model():
    asked = []

    def ask(prompt):
        asked.append(prompt)
        return '{"skonto_percent": 2, "skonto_days": 10}'

    assert read_skonto("", ask=ask) == NOTHING
    assert asked == []


def test_ollama_being_down_is_not_an_error():
    def dead(prompt):
        raise ModelUnavailable("connection refused")

    assert read_skonto(TERMS, ask=dead) == NOTHING


def test_a_cached_answer_does_not_call_the_model():
    cache = {}
    first = read_skonto(TERMS, ask=answering('{"skonto_percent": 2, "skonto_days": 10}'), cache=cache)
    assert first.source == "model"

    assert read_skonto(TERMS, ask=never, cache=cache) == Skonto(10, Decimal("2"), "cache")


def test_the_cache_is_trusted_no_more_than_the_model():
    # Someone edits the file by hand, or an old entry came from a worse
    # prompt. The same range checks apply either way.
    cache = {}
    read_skonto(TERMS, ask=answering('{"skonto_percent": 2, "skonto_days": 10}'), cache=cache)
    cache[next(iter(cache))]["percent"] = "999"

    assert read_skonto(TERMS, ask=never, cache=cache) == NOTHING


def test_a_cache_miss_still_reaches_the_model():
    cache = {"somethingelse": {"percent": "2", "days": 10}}
    reading = read_skonto(TERMS, ask=answering('{"skonto_percent": 3, "skonto_days": 7}'), cache=cache)
    assert reading == Skonto(7, Decimal("3"), "model")
    assert len(cache) == 2      # the new answer was recorded


def test_the_source_says_where_a_figure_came_from():
    # A number a model produced a fortnight ago is not the same claim as one
    # it produced just now. The screen and the export both say which.
    cache = {}
    assert read_skonto(TERMS, ask=answering('{"skonto_percent": 2, "skonto_days": 10}'), cache=cache).source == "model"
    assert read_skonto(TERMS, ask=never, cache=cache).source == "cache"
    assert read_skonto("Zahlbar sofort.", ask=answering('{"skonto_percent": null, "skonto_days": null}')).source == "none"
