import pytest

from internalert.normalize import contains_keyword, fingerprint, normalize_text, tag_region


@pytest.mark.parametrize(
    "title",
    [
        "Data Engineering, Summer 2027",
        "Intern – Data Engineering",
        "Internship: Data Engineering (2027 Summer)",
        "  data   engineering ",
    ],
)
def test_normalize_strips_terms_prefixes_and_punctuation(title):
    assert normalize_text(title) == "data engineering"


def test_fingerprint_ignores_term_but_not_role_or_company():
    base = fingerprint("Example Co", "Data Intern")
    assert fingerprint("EXAMPLE CO.", "Data Intern – Summer 2027") == base
    assert fingerprint("Example Co", "Software Intern") != base
    assert fingerprint("Other Co", "Data Intern") != base


@pytest.mark.parametrize(
    ("text", "keyword", "expected"),
    [
        ("Maintenance Intern", "ai", False),
        ("AI/ML Intern", "ai", True),
        ("HTML Developer", "ml", False),
        ("Database Intern", "data", True),
        ("Baer Group", "BAE", False),
        ("BAE Systems", "BAE", True),
    ],
)
def test_contains_keyword(text, keyword, expected):
    assert contains_keyword(text, keyword) is expected


@pytest.mark.parametrize(
    ("locations", "region"),
    [
        (["Phoenix, AZ"], "AZ"),
        (["Prescott, AZ"], "AZ"),
        (["Arizona"], "AZ"),
        (["Phoenix, Arizona, United States"], "AZ"),
        (["Tempe"], "AZ"),
        (["New York, NY", "Tucson, AZ"], "AZ"),
        (["Costa Mesa, CA"], "OTHER"),
        (["Glendale, CA"], "OTHER"),
        (["Peoria, IL"], "OTHER"),
        (["Baku, Azerbaijan"], "OTHER"),
        (["Remote in USA"], "REMOTE"),
        (["Remote"], "REMOTE"),
        (["Remote in Canada"], "OTHER"),
        (["Remote in Canada", "Remote in USA"], "REMOTE"),
        ([], "OTHER"),
    ],
)
def test_tag_region(profile, locations, region):
    assert tag_region(locations, profile) == region
