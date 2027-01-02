import json

import httpx
import pytest

from internalert.enrich import (
    Enricher,
    RateLimited,
    Unreachable,
    extract_description,
    make_client,
)

POSTING = "As a data intern you will build Python and SQL pipelines with our team. " * 8


def enricher(handler):
    return Enricher(make_client(httpx.MockTransport(handler)), pause=0)


def page(body):
    return httpx.Response(200, html=f"<html><body>{body}</body></html>")


def json_ld(data):
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


def test_feed_description_is_used_without_a_request(make_listing):
    def fail(request):
        raise AssertionError("no request expected")

    listing = make_listing(description="From the feed")
    assert enricher(fail).enrich(listing).description == "From the feed"


def test_main_text_is_extracted(make_listing):
    result = enricher(lambda r: page(f"<article><p>{POSTING}</p></article>")).enrich(make_listing())
    assert "Python and SQL pipelines" in result.description


@pytest.mark.parametrize("wrap", [lambda n: n, lambda n: [n], lambda n: {"@graph": [n]}])
def test_job_posting_metadata_is_read_and_cleaned(wrap):
    node = {"@type": "JobPosting", "description": f"&lt;p&gt;Build R&amp;amp;D tools&lt;/p&gt;{POSTING}"}
    text = extract_description(json_ld(wrap(node)))
    assert text.startswith("Build R&D tools\n")


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(404),
        page("<p>Please enable JavaScript</p>"),
        page(f"<article><p>{'We value your privacy and collect data. ' * 20}</p></article>"),
        httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf"}),
    ],
)
def test_unreadable_pages_leave_description_empty(make_listing, response):
    assert enricher(lambda r: response).enrich(make_listing()).description is None


def test_slow_page_leaves_description_empty(make_listing):
    def timeout(request):
        raise httpx.ReadTimeout("slow")

    assert enricher(timeout).enrich(make_listing()).description is None


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ConnectTimeout])
def test_no_connection_is_not_an_unreadable_page(make_listing, error):
    def offline(request):
        raise error("no network")

    with pytest.raises(Unreachable):
        enricher(offline).enrich(make_listing())


def test_workday_gets_a_longer_pause(make_listing, monkeypatch):
    pauses = []
    monkeypatch.setattr("internalert.enrich.time.sleep", pauses.append)
    client = make_client(httpx.MockTransport(lambda request: httpx.Response(404)))
    subject = Enricher(client, pause=0.5)
    for host in ("a.wd1.myworkdayjobs.com", "example.com"):
        subject.enrich(make_listing(url=f"https://{host}/1"))
    assert pauses == [3.0, 0.5]


def test_rate_limited_site_is_left_alone_for_the_run(make_listing):
    calls = []

    def handler(request):
        calls.append(request.url.host)
        if request.url.host.endswith("busy.com"):
            return httpx.Response(429)
        return page(f"<article><p>{POSTING}</p></article>")

    subject = enricher(handler)
    for host in ("a.busy.com", "b.busy.com"):
        with pytest.raises(RateLimited):
            subject.enrich(make_listing(url=f"https://{host}/1"))
    assert subject.enrich(make_listing(url="https://fine.com/1")).description
    assert calls == ["a.busy.com", "fine.com"]


def test_one_refusing_company_does_not_block_the_rest_of_workday(make_listing):
    def handler(request):
        if request.url.host.startswith("busy"):
            return httpx.Response(429)
        return page(f"<article><p>{POSTING}</p></article>")

    subject = enricher(handler)
    with pytest.raises(RateLimited):
        subject.enrich(make_listing(url="https://busy.wd3.myworkdayjobs.com/1"))
    assert subject.enrich(make_listing(url="https://fine.wd3.myworkdayjobs.com/1")).description


def test_workday_is_left_alone_after_ten_refusals_in_a_row(make_listing):
    calls = []

    def handler(request):
        calls.append(request.url.host)
        return httpx.Response(429)

    subject = enricher(handler)
    for number in range(12):
        with pytest.raises(RateLimited):
            subject.enrich(make_listing(url=f"https://c{number}.wd1.myworkdayjobs.com/1"))
    assert len(calls) == 10
