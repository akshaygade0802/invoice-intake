from decimal import Decimal

import pytest

from model import ModelUnavailable, read_skonto

TERMS = "2% Skonto innerhalb 10 Tagen, 30 Tage netto."


def answering(text):
    """A fake model that always gives the same answer."""
    return lambda prompt: text


@pytest.mark.parametrize("answer,expected", [
    ('{"skonto_percent": 2, "skonto_days": 10}', (10, Decimal("2"))),
    ('```json\n{"skonto_percent": 3, "skonto_days": 14}\n```', (14, Decimal("3"))),
    ('Here it is:\n{"skonto_percent": 2.5, "skonto_days": 8}\nHope that helps!', (8, Decimal("2.5"))),
    ('{"skonto_percent": "2", "skonto_days": "10"}', (10, Decimal("2"))),
])
def test_an_answer_we_can_use(answer, expected):
    assert read_skonto(TERMS, ask=answering(answer)) == expected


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
    assert read_skonto(TERMS, ask=answering(answer)) == (0, Decimal("0"))


def test_empty_terms_never_reach_the_model():
    asked = []

    def ask(prompt):
        asked.append(prompt)
        return '{"skonto_percent": 2, "skonto_days": 10}'

    assert read_skonto("", ask=ask) == (0, Decimal("0"))
    assert asked == []


def test_ollama_being_down_is_not_an_error():
    def dead(prompt):
        raise ModelUnavailable("connection refused")

    assert read_skonto(TERMS, ask=dead) == (0, Decimal("0"))
