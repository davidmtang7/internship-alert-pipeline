"""Source interface and the shared, failure-isolated pull step."""

from dataclasses import dataclass, field
from typing import Protocol

from internalert.models import Listing

MAX_BAD_ROW_RATIO = 0.2


class Source(Protocol):
    name: str

    def fetch(self) -> list[dict]: ...

    def normalize(self, raw: dict) -> Listing: ...


@dataclass
class PullResult:
    listings: list[Listing] = field(default_factory=list)
    error: str | None = None


def pull(source: Source) -> PullResult:
    """Fetch and normalize one source. Never raises, so one source cannot stop the others."""
    try:
        rows = source.fetch()
    except Exception as exc:
        return PullResult(error=f"fetch failed: {type(exc).__name__}: {exc}")

    listings: list[Listing] = []
    bad = 0
    for row in rows:
        try:
            listings.append(source.normalize(row))
        except Exception:  # malformed row of any shape
            bad += 1
    if bad > MAX_BAD_ROW_RATIO * len(rows):
        return PullResult(error=f"skipped: {bad} of {len(rows)} rows invalid (format change?)")
    return PullResult(listings=listings)
