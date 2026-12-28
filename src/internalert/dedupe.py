"""Drop listings that were already seen, in this run or an earlier one."""

from datetime import datetime, timedelta, timezone

from internalert.config import Profile
from internalert.db import Database
from internalert.models import Listing

FINGERPRINT_WINDOW = timedelta(days=60)


def unseen(listings: list[Listing], db: Database) -> list[Listing]:
    """Listings whose ID is not stored yet, keeping the first of any repeated ID."""
    known = db.known_ids()
    fresh: dict[str, Listing] = {}
    for listing in listings:
        if listing.id not in known:
            fresh.setdefault(listing.id, listing)
    return list(fresh.values())


def dedupe(
    listings: list[Listing], db: Database, profile: Profile, now: datetime | None = None
) -> list[Listing]:
    """Collapse same-company, same-title listings within the batch and against 60 days of history.

    Run this on listings that passed the rules: a rejected listing must not hide an
    acceptable twin. For the same reason a home-region listing wins over one elsewhere,
    and is only suppressed by a stored home-region listing or one already emailed.
    """
    now = now or datetime.now(timezone.utc)
    home = set(profile.regions.home)
    any_region, home_or_emailed = db.recent_fingerprints(now - FINGERPRINT_WINDOW, home)

    fresh: list[Listing] = []
    batch: set[str] = set()
    for listing in sorted(unseen(listings, db), key=lambda item: item.region not in home):
        stored = home_or_emailed if listing.region in home else any_region
        if listing.fingerprint in stored or listing.fingerprint in batch:
            continue
        batch.add(listing.fingerprint)
        fresh.append(listing)
    return fresh
