from datetime import datetime, timezone

import pytest

from internalert.digest import Digest, Item, render_html, render_text
from internalert.models import RunReport, Score


@pytest.fixture
def report():
    return RunReport(
        run_id="r",
        started_at=datetime(2027, 1, 5, 13, 13, tzinfo=timezone.utc),
        source_counts={"simplify": 5728},
        new_count=4,
        errors=[{"source": "usajobs", "message": "timeout <b>"}],
    )


@pytest.fixture
def digest(make_listing):
    score = Score(
        eligible=True,
        eligibility_note="Junior standing <ok>",
        fit=9,
        matched_skills=[],
        red_flags=["Clearance"],
        reason="",
    )
    hostile = make_listing(
        "2",
        company="<script>alert(1)</script>",
        locations=["Reno, NV", "Austin, TX", "Boise, ID", "Remote in USA"],
        url='https://example.com/?a=1&b="x"',
        terms=[],
    )
    # 03:00 UTC on Jan 4 is still Jan 3 in Phoenix.
    dated = make_listing("1", date_posted=datetime(2027, 1, 4, 3, tzinfo=timezone.utc))
    note = "In your tracker at this company: SWE Intern (Rejected)"
    return Digest(
        home=[Item(dated, score)], unverified=[Item(hostile, note=note)], queued=7, tracked=3
    )


def test_subject_counts_each_section(digest):
    assert digest.subject == (
        "Internship matches: 2 new (1 AZ/remote, 0 strong elsewhere, 1 unverified)"
    )


def test_text_has_every_field(digest, report):
    text = render_text(digest, report, 8)
    for expected in (
        "Arizona and remote (1)",
        "Example Co: Software Engineer Intern",
        "Phoenix, AZ | Summer 2027",
        "Posted Jan 03, 2027 (2 days ago)",
        "Posted date not stated",
        "In your tracker at this company: SWE Intern (Rejected)",
        "Skipped, already in your tracker: 3",
        "Fit 9/10. Eligibility: Junior standing",
        "Red flags: Clearance",
        "https://example.com/jobs/1",
        "Remote in USA; Reno, NV; Austin, TX (+1 more) | Term not stated",
        "Jan 05, 2027 06:13 AM Phoenix time",
        "simplify 5728",
        "Queued for later runs: 7",
        "Error in usajobs: timeout",
    ):
        assert expected in text
    assert "Strong fits elsewhere" not in text  # empty sections are left out


def test_html_escapes_untrusted_text(digest, report):
    html = render_html(digest, report, 8)
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "&lt;ok&gt;" in html and "timeout &lt;b&gt;" in html
    assert 'href="https://example.com/?a=1&amp;b=%22x%22"' in html
