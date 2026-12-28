"""Decide what happens to a listing after scoring (ARCHITECTURE.md, section 4)."""

from typing import Literal

from internalert.config import Profile
from internalert.models import Listing, Score

Route = Literal["include", "unverified", "drop"]


def route(listing: Listing, score: Score | None, profile: Profile) -> Route:
    """`score` is None when the posting couldn't be read or the AI failed twice."""
    home = listing.region in profile.regions.home
    if score is None:
        return "unverified" if home else "drop"
    if score.eligible and (home or score.fit >= profile.scoring.other_region_min_fit):
        return "include"
    return "drop"
