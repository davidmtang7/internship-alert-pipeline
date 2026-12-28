"""Free, deterministic filters that run before any AI call."""

import re
from datetime import date, datetime, timedelta, timezone

from internalert.config import Profile
from internalert.models import Listing
from internalert.normalize import contains_keyword

TERM = re.compile(r"\b(spring|summer|fall|autumn|winter)\s+(20\d{2})\b", re.I)
# Feeds use "Winter 2027" for terms starting in January 2027.
SEASON_START_MONTH = {"winter": 1, "spring": 1, "summer": 5, "fall": 8, "autumn": 8}
# A term about to begin is no longer realistic to apply for.
TERM_LEAD = timedelta(days=14)


def term_started(term: str, today: date) -> bool:
    """True if the term is underway (or about to be). Unknown formats return False."""
    match = TERM.search(term)
    if not match:
        return False
    start = date(int(match.group(2)), SEASON_START_MONTH[match.group(1).lower()], 1)
    return start <= today + TERM_LEAD


def apply_rules(
    listing: Listing, profile: Profile, today: date | None = None
) -> tuple[bool, str]:
    today = today or datetime.now(timezone.utc).date()

    def title_matches(keywords: list[str]) -> bool:
        return any(contains_keyword(listing.title, keyword) for keyword in keywords)

    if any(contains_keyword(listing.company, name) for name in profile.companies.blocklist):
        return False, "company blocklist"
    if title_matches(profile.titles.exclude):
        return False, "excluded title term"
    if listing.region in profile.regions.home:
        if not title_matches(profile.titles.include):
            return False, "title does not match include rules"
    elif not title_matches(profile.titles.other_region_include):
        return False, "other region requires a specific title match"
    if (
        profile.terms.exclude_started
        and listing.terms
        and all(term_started(term, today) for term in listing.terms)
    ):
        return False, "all terms already underway"
    return True, "passed rules"
