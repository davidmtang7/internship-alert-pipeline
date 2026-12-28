import httpx
import pytest

from internalert.tracker import TrackedJob, TrackerError, load_tracker, parse_tracker

SHEET = """Applied,Waiting,Offers
28,13,0
,,
Company,Role,Status,Location,Link
Northwind,"SWE Intern – Testing, Analytics & Automation",Applied,"Phoenix, AZ",
,,,,
Wonka,Technology Intern,Rejected,,https://wonka.example.com/job/R24-1?utm_source=x
"""
URL = "https://docs.google.com/spreadsheets/d/abc_-123/edit?usp=sharing"


@pytest.mark.parametrize(
    ("company", "role", "listing", "same"),
    [
        # Shorthand and company suffixes
        ("Northwind", "SWE Intern – Testing, Analytics & Automation",
         ("Northwind Corporation", "Software Engineer Intern - Testing Analytics & Automation"), True),
        ("Globex", "Jr. SDE – Jr. Engineer Program",
         ("Globex", "Junior Software Development Engineer Intern"), True),
        ("Initech Foods", "Data Analytics Engineering Intern",
         ("Initech Foods Company", "Data Analytics Engineer Intern"), True),
        ("Umbrella Mining", "Data Science / Data Engineer Intern",
         ("Umbrella Mining", "Data Engineer Intern"), True),
        ("Hooli", "SWE Intern", ("Hooli", "Software Engineer Intern - Summer 2027"), True),
        # Different roles at the same company must still be sent
        ("Globex", "Jr. SDE – Jr. Engineer Program",
         ("Globex", "Software Development Engineer Intern"), False),
        ("Hooli", "SWE Intern", ("Hooli", "Software Engineer Intern - iOS"), False),
        ("Initech Foods", "Data Analytics Engineering Intern",
         ("Initech Foods Company", "Pricing Analytics Intern"), False),
        # Different companies
        ("Vandelay Services", "SWE Intern", ("Vandelay Finance", "Software Engineer Intern"), False),
        ("Acme", "Intern", ("Acme", "Internship Program"), False),  # nothing to compare
    ],
)
def test_same_job(make_listing, company, role, listing, same):
    subject = make_listing(company=listing[0], title=listing[1])
    assert TrackedJob(company, role).is_same_job(subject) is same


def test_season_in_the_role_must_match_the_term(make_listing):
    job = TrackedJob("E-Corp", "Software Development Intern (Spring)")
    assert job.is_same_job(make_listing(company="E-Corp", terms=["Spring 2028"]))
    assert not job.is_same_job(make_listing(company="E-Corp", terms=["Summer 2027"]))


@pytest.mark.parametrize(
    ("tracked", "listed", "same"),
    [
        ("https://jobs.x.com/a/1/?utm=y", "https://jobs.x.com/a/1/apply", True),
        ("https://x.com/jobs?gh_jid=12345", "https://x.com/jobs/?gh_jid=12345&src=z", True),
        ("https://x.com/jobs?gh_jid=12345", "https://x.com/jobs?gh_jid=99999", False),
        ("https://x.com/", "https://x.com/", False),  # a homepage identifies no job
        ("", "https://x.com/a", False),
    ],
)
def test_link_match(make_listing, tracked, listed, same):
    job = TrackedJob("Other Name", "Other Role", link=tracked)
    assert job.is_same_job(make_listing(url=listed)) is same


def test_header_is_found_below_a_summary_and_blank_rows_are_skipped():
    jobs = parse_tracker(SHEET).jobs
    assert [(job.company, job.status) for job in jobs] == [("Northwind", "Applied"), ("Wonka", "Rejected")]
    assert jobs[1].link.startswith("https://wonka")


def test_note_lists_tracked_roles_at_the_company(make_listing):
    tracker = parse_tracker(SHEET)
    assert tracker.note(make_listing(company="Wonka")) == (
        "In your tracker at this company: Technology Intern (Rejected)"
    )
    assert tracker.note(make_listing(company="Nobody")) is None


def test_sheet_link_becomes_a_csv_download():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, text=SHEET, headers={"content-type": "text/csv"})

    assert len(load_tracker(URL + "#gid=42", httpx.MockTransport(handler)).jobs) == 2
    assert seen == ["https://docs.google.com/spreadsheets/d/abc_-123/export?format=csv&gid=42"]


def down(request):
    raise httpx.ConnectError("no route to abc_-123")


@pytest.mark.parametrize(
    ("url", "handler"),
    [
        ("https://example.com/sheet", None),
        (URL, lambda r: httpx.Response(404)),
        (URL, lambda r: httpx.Response(200, html="<p>Sign in</p>")),
        (URL, lambda r: httpx.Response(200, text="a,b", headers={"content-type": "text/csv"})),
        (URL, down),
    ],
)
def test_problems_raise_without_leaking_the_link(url, handler):
    with pytest.raises(TrackerError) as caught:
        load_tracker(url, httpx.MockTransport(handler) if handler else None)
    assert "abc_-123" not in str(caught.value)
