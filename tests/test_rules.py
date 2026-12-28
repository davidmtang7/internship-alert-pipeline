from datetime import date

import pytest

from internalert.rules import apply_rules, term_started

TODAY = date(2026, 12, 28)


@pytest.mark.parametrize(
    ("changes", "passes"),
    [
        ({}, True),
        ({"company": "Sample Defense Group"}, False),
        ({"title": "Hardware Engineer Intern, Data"}, False),
        ({"title": "Barista"}, False),
        ({"title": "Data Analyst Intern"}, True),
        ({"title": "Data Analyst Intern", "region": "OTHER"}, False),
        ({"title": "Data Engineer Intern", "region": "OTHER"}, True),
        ({"title": "Data Scientist Intern", "region": "OTHER"}, True),
        ({"terms": ["Spring 2027"]}, False),
        ({"terms": ["Fall 2026"]}, False),
        ({"terms": ["Fall 2026", "Summer 2027"]}, True),
        ({"terms": []}, True),
    ],
)
def test_apply_rules(make_listing, profile, changes, passes):
    ok, reason = apply_rules(make_listing(**changes), profile, TODAY)
    assert ok is passes, reason


@pytest.mark.parametrize(
    ("term", "today", "started"),
    [
        ("Summer 2027", TODAY, False),
        ("Spring 2028", TODAY, False),
        ("Winter 2026", TODAY, True),
        ("Spring 2027", TODAY, True),  # starts within days
        ("Summer 2027", date(2027, 6, 1), True),
        ("Fall 2027", date(2027, 6, 1), False),
        ("Rolling", TODAY, False),
    ],
)
def test_term_started(term, today, started):
    assert term_started(term, today) is started
