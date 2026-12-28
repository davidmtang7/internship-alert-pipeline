"""Skip listings that are already in a Google Sheet of tracked applications."""

import csv
import io
import os
import re
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlparse

import httpx

from internalert.models import Listing
from internalert.normalize import SEASON, normalize_text

SHEET_ID = re.compile(r"/spreadsheets/d/([\w-]+)")
SHEET_TAB = re.compile(r"[?&#]gid=(\d+)")
SEASONS = re.compile(rf"\b{SEASON}\b", re.I)
# A tracker is written by hand, so "Jr. SDE" has to equal "Junior Software Engineer".
SAME_WORDS = {
    "swe": "software engineer",
    "sde": "software engineer",
    "sw": "software",
    "ml": "machine learning",
    "jr": "junior",
    "engineering": "engineer",
    "developer": "engineer",
    "development": "engineer",
    "scientist": "science",
}
IGNORED_WORDS = set(
    "a an and at for in of or the to intern interns internship internships co op coop program "
    "spring summer fall autumn winter".split()
)


class TrackerError(Exception):
    """The sheet could not be read. The message never includes the sheet's private link."""


def role_words(role: str) -> frozenset[str]:
    words = (SAME_WORDS.get(word, word) for word in normalize_text(role).split())
    return frozenset(" ".join(words).split()) - IGNORED_WORDS


def _same_company(first: str, second: str) -> bool:
    """True if one name starts with the other: "Initech Foods" and "Initech Foods Company"."""
    a, b = normalize_text(first).split(), normalize_text(second).split()
    shorter = min(len(a), len(b))
    return shorter > 0 and a[:shorter] == b[:shorter]


def _link_key(url: str) -> tuple | None:
    """Host, path and long numeric IDs, ignoring tracking parameters and /apply suffixes."""
    parts = urlparse(url.strip())
    path = re.sub(r"/(?:apply|application)$", "", parts.path.rstrip("/").lower())
    ids = tuple(sorted(value for _, value in parse_qsl(parts.query) if re.fullmatch(r"\d{5,}", value)))
    if not parts.hostname or not (path or ids):
        return None
    return parts.hostname.lower(), path, ids


@dataclass(frozen=True)
class TrackedJob:
    company: str
    role: str
    status: str = ""
    link: str = ""

    def is_same_job(self, listing: Listing) -> bool:
        link = _link_key(self.link)
        if link and link == _link_key(str(listing.url)):
            return True
        if not _same_company(self.company, listing.company):
            return False
        # "Software Development Intern (Spring)" is not the summer version of the role.
        season = SEASONS.search(self.role)
        if season and listing.terms:
            if not any(season.group().lower() in term.lower() for term in listing.terms):
                return False
        wanted = role_words(listing.title)
        # "Data Science / Data Engineer Intern" tracks either role.
        return bool(wanted) and any(role_words(r) == wanted for r in self.role.split(" / "))


class Tracker:
    def __init__(self, jobs: list[TrackedJob]):
        self.jobs = jobs

    def has(self, listing: Listing) -> bool:
        return any(job.is_same_job(listing) for job in self.jobs)

    def note(self, listing: Listing) -> str | None:
        """Mention other roles tracked at the same company."""
        others = [
            f"{job.role} ({job.status})" if job.status else job.role
            for job in self.jobs
            if _same_company(job.company, listing.company)
        ]
        return f"In your tracker at this company: {'; '.join(others)}" if others else None


def parse_tracker(text: str) -> Tracker:
    """Read the rows under the header that has Company and Role columns."""
    rows = [[cell.strip() for cell in row] for row in csv.reader(io.StringIO(text))]
    for index, row in enumerate(rows):
        columns = {name.lower(): position for position, name in enumerate(row) if name}
        if "company" in columns and "role" in columns:
            break
    else:
        raise TrackerError("no header row with Company and Role columns")

    def cell(row: list[str], name: str) -> str:
        position = columns.get(name)
        return row[position] if position is not None and position < len(row) else ""

    return Tracker(
        [
            TrackedJob(*(cell(row, name) for name in ("company", "role", "status", "link")))
            for row in rows[index + 1 :]
            if cell(row, "company")
        ]
    )


def load_tracker(sheet_url: str, transport: httpx.BaseTransport | None = None) -> Tracker:
    """Download a sheet shared as "anyone with the link can view"."""
    sheet = SHEET_ID.search(sheet_url)
    if not sheet:
        raise TrackerError("TRACKER_SHEET_URL is not a Google Sheets link")
    tab = SHEET_TAB.search(sheet_url)
    url = f"https://docs.google.com/spreadsheets/d/{sheet.group(1)}/export"
    params = {"format": "csv"} | ({"gid": tab.group(1)} if tab else {})
    try:
        with httpx.Client(transport=transport, timeout=20.0, follow_redirects=True) as client:
            response = client.get(url, params=params)
    except httpx.HTTPError as exc:
        raise TrackerError(f"could not download the sheet: {type(exc).__name__}") from None
    if response.status_code != 200:
        raise TrackerError(f"could not download the sheet: HTTP {response.status_code}")
    if "csv" not in response.headers.get("content-type", ""):
        raise TrackerError("the sheet is not shared as 'anyone with the link can view'")
    return parse_tracker(response.content.decode("utf-8-sig"))


def load_configured_tracker() -> Tracker | None:
    """The tracker named by TRACKER_SHEET_URL, or None if it isn't set."""
    url = os.environ.get("TRACKER_SHEET_URL")
    return load_tracker(url) if url else None
