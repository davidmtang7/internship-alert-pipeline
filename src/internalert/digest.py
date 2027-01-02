"""Render the daily digest as an email (HTML and plain text)."""

from dataclasses import dataclass, field
from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo

from internalert.models import Listing, RunReport, Score

PHOENIX = ZoneInfo("America/Phoenix")
MAX_LOCATIONS = 3


@dataclass
class Item:
    listing: Listing
    score: Score | None = None
    note: str | None = None
    retry: bool = False  # unverified for now; try the page again next run


@dataclass
class Digest:
    home: list[Item] = field(default_factory=list)
    elsewhere: list[Item] = field(default_factory=list)
    unverified: list[Item] = field(default_factory=list)
    # Emailed earlier as unverified, and since found to be ineligible.
    ineligible: list[Item] = field(default_factory=list)
    # Readable but not scored; only filled by a dry run without an API key.
    unscored: list[Item] = field(default_factory=list)
    queued: int = 0  # still waiting for a later run
    tracked: int | None = None  # skipped, already in the tracker; None if no tracker was read

    @property
    def items(self) -> list[Item]:
        """What an email would contain."""
        return self.home + self.elsewhere + self.unverified + self.ineligible

    @property
    def subject(self) -> str:
        if not self.items:
            return "Internship matches: none today"
        new = len(self.items) - len(self.ineligible)
        if not new:
            return f"Internship matches: none new, {len(self.ineligible)} earlier ruled out"
        return (
            f"Internship matches: {new} new ({len(self.home)} AZ/remote, "
            f"{len(self.elsewhere)} strong elsewhere, {len(self.unverified)} unverified)"
        )


def _sections(digest: Digest, min_fit: int) -> list[tuple[str, list[Item]]]:
    sections = [
        ("Arizona and remote", digest.home),
        (f"Strong fits elsewhere (fit {min_fit}+)", digest.elsewhere),
        ("Unverified, AZ/remote: page couldn't be read, title match only", digest.unverified),
        ("Sent earlier as unverified, now checked: not eligible", digest.ineligible),
        ("Not scored: no ANTHROPIC_API_KEY, would go to the AI", digest.unscored),
    ]
    return [(title, items) for title, items in sections if items]


def _locations(listing: Listing) -> str:
    def is_far(location: str) -> bool:
        return not ("AZ" in location or "Arizona" in location or "remote" in location.lower())

    names = sorted(listing.locations, key=is_far)
    shown = "; ".join(names[:MAX_LOCATIONS]) or "Location not stated"
    extra = len(names) - MAX_LOCATIONS
    return f"{shown} (+{extra} more)" if extra > 0 else shown


def _posted(listing: Listing, now: datetime) -> str:
    if not listing.date_posted:
        return "Posted date not stated"
    posted = listing.date_posted.astimezone(PHOENIX).date()
    days = (now.astimezone(PHOENIX).date() - posted).days
    age = {0: "today", 1: "yesterday"}.get(days, f"{days} days ago")
    return f"Posted {posted:%b %d, %Y} ({age})"


def _details(item: Item, now: datetime) -> list[str]:
    listing, score = item.listing, item.score
    lines = [
        f"{_locations(listing)} | {', '.join(listing.terms) or 'Term not stated'}",
        _posted(listing, now),
    ]
    if score:
        lines.append(f"Fit {score.fit}/10. Eligibility: {score.eligibility_note}")
        if score.red_flags:
            lines.append(f"Red flags: {'; '.join(score.red_flags)}")
    if item.note:
        lines.append(item.note)
    return lines


def _footer(digest: Digest, report: RunReport) -> list[str]:
    counts = ", ".join(f"{name} {count}" for name, count in report.source_counts.items())
    lines = [
        f"Run {report.started_at.astimezone(PHOENIX):%b %d, %Y %I:%M %p} Phoenix time",
        f"Open listings per source: {counts or 'none'}",
        f"New after rules: {report.new_count}. Scored: {report.scored_count}. "
        f"Queued for later runs: {digest.queued}.",
    ]
    if digest.tracked is not None:
        lines.append(f"Skipped, already in your tracker: {digest.tracked}.")
    return lines + [f"Error in {error['source']}: {error['message']}" for error in report.errors]


def render_text(digest: Digest, report: RunReport, min_fit: int) -> str:
    now = report.started_at
    lines: list[str] = []
    for title, items in _sections(digest, min_fit):
        lines += [f"{title} ({len(items)})", "-" * 40]
        for item in items:
            lines.append(f"{item.listing.company}: {item.listing.title}")
            lines += [f"  {line}" for line in [*_details(item, now), str(item.listing.url)]]
        lines.append("")
    return "\n".join([*lines, *_footer(digest, report)])


def render_html(digest: Digest, report: RunReport, min_fit: int) -> str:
    """Every listing field comes from the web or the AI, so all of them are escaped."""
    now = report.started_at
    parts = ['<div style="font-family:Arial,sans-serif;font-size:14px;line-height:1.45">']
    for title, items in _sections(digest, min_fit):
        parts.append(f'<h2 style="font-size:17px">{escape(title)} ({len(items)})</h2>')
        for item in items:
            details = "<br>".join(escape(line) for line in _details(item, now))
            parts.append(
                f'<p style="margin:0 0 14px"><a href="{escape(str(item.listing.url))}">'
                f"<b>{escape(item.listing.company)}</b>: {escape(item.listing.title)}</a>"
                f"<br>{details}</p>"
            )
    footer = "<br>".join(escape(line) for line in _footer(digest, report))
    parts.append(f'<hr><p style="color:#555;font-size:12px">{footer}</p></div>')
    return "".join(parts)
