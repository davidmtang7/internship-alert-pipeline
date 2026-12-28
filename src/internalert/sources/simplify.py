"""Simplify's public internship feed (listings.json on GitHub)."""

from datetime import datetime, timezone

import httpx

from internalert.config import Profile
from internalert.models import Listing
from internalert.normalize import fingerprint, tag_region

DEFAULT_URL = (
    "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships"
    "/dev/.github/scripts/listings.json"
)


class SimplifySource:
    name = "simplify"

    def __init__(
        self,
        profile: Profile,
        url: str = DEFAULT_URL,
        timeout: float = 60.0,
        transport: httpx.BaseTransport | None = None,
    ):
        self.profile = profile
        self.url = url
        self.timeout = timeout
        self.transport = transport or httpx.HTTPTransport(retries=2)

    def fetch(self) -> list[dict]:
        """Return open listings only; the feed keeps years of closed ones."""
        with httpx.Client(
            transport=self.transport, timeout=self.timeout, follow_redirects=True
        ) as client:
            response = client.get(self.url)
        response.raise_for_status()
        rows = response.json()
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError("listings.json must be a list of objects")
        if rows and not any("active" in row for row in rows):
            raise ValueError("listings.json rows no longer have an 'active' field")
        return [row for row in rows if row.get("active") and row.get("is_visible", True)]

    def normalize(self, raw: dict) -> Listing:
        company = raw["company_name"].strip()
        title = raw["title"].strip()
        posted = raw.get("date_posted")
        return Listing(
            id=f"simplify:{raw['id']}",
            source="simplify",
            source_id=raw["id"],
            company=company,
            title=title,
            locations=raw["locations"],
            region=tag_region(raw["locations"], self.profile),
            terms=[term for term in raw.get("terms", []) if term != "N/A"],
            url=raw["url"],
            date_posted=datetime.fromtimestamp(posted, timezone.utc) if posted else None,
            fingerprint=fingerprint(company, title),
        )
