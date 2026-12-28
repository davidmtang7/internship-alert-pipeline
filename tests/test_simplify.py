import httpx
import pytest

from internalert.sources.base import pull
from internalert.sources.simplify import SimplifySource


def source_for(profile, payload, status=200):
    transport = httpx.MockTransport(lambda request: httpx.Response(status, json=payload))
    return SimplifySource(profile, transport=transport)


def test_real_slice_normalizes(profile, feed):
    result = pull(source_for(profile, feed))
    assert result.error is None
    by_company = {listing.company: listing for listing in result.listings}
    assert "Yai" not in by_company  # closed
    assert "Block" not in by_company  # http:// link, skipped as a bad row
    assert by_company["Garmin"].region == "AZ"
    assert by_company["CACI"].region == "REMOTE"
    assert by_company["Crowe"].region == "OTHER"  # Costa Mesa, CA
    assert by_company["DataVisor"].region == "OTHER"  # Remote in Canada
    assert by_company["Pennsylvania State University"].terms == []  # "N/A"
    assert by_company["Garmin"].date_posted.year >= 2026


def test_too_many_bad_rows_skips_the_source(profile, feed):
    broken = [{**row, "active": True, "title": None} for row in feed[:3]] + feed[3:8]
    result = pull(source_for(profile, broken))
    assert result.listings == []
    assert "3 of" in result.error


@pytest.mark.parametrize(
    ("payload", "status"), [({}, 200), ([], 500), ([{"title": "no active field"}], 200)]
)
def test_fetch_problems_are_reported_not_raised(profile, payload, status):
    result = pull(source_for(profile, payload, status))
    assert result.listings == []
    assert result.error.startswith("fetch failed")
