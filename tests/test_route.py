import pytest

from internalert.models import Score
from internalert.route import route


def make_score(eligible, fit):
    return Score(
        eligible=eligible,
        eligibility_note="",
        fit=fit,
        matched_skills=[],
        red_flags=[],
        reason="",
    )


@pytest.mark.parametrize(
    ("region", "score", "expected"),
    [
        ("AZ", make_score(True, 2), "include"),
        ("REMOTE", make_score(True, 2), "include"),
        ("AZ", make_score(False, 9), "drop"),
        ("AZ", None, "unverified"),
        ("REMOTE", None, "unverified"),
        ("OTHER", make_score(True, 8), "include"),
        ("OTHER", make_score(True, 7), "drop"),
        ("OTHER", make_score(False, 10), "drop"),
        ("OTHER", None, "drop"),
    ],
)
def test_routing_table(make_listing, profile, region, score, expected):
    assert route(make_listing(region=region), score, profile) == expected
