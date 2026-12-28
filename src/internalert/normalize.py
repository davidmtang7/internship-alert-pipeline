"""Text normalization, fingerprints and region tagging."""

import hashlib
import re

SEASON = r"(?:spring|summer|fall|autumn|winter)"
TERM_PATTERN = re.compile(rf"\b(?:{SEASON}\s+20\d{{2}}|20\d{{2}}\s+{SEASON})\b", re.I)
INTERN_PREFIX = re.compile(r"^\s*intern(?:ship)?\s*[-–—:]\s*", re.I)
PUNCTUATION = re.compile(r"[\W_]+")
REMOTE_IN = re.compile(r"\bremote\s+in\s+(.+)", re.I)
US_NAMES = {"us", "usa", "u.s.", "u.s.a.", "united states", "united states of america"}


def normalize_text(value: str) -> str:
    value = TERM_PATTERN.sub(" ", value)
    value = INTERN_PREFIX.sub(" ", value)
    return " ".join(PUNCTUATION.sub(" ", value.lower()).split())


def fingerprint(company: str, title: str) -> str:
    base = f"{normalize_text(company)}|{normalize_text(title)}"
    return hashlib.sha1(base.encode("utf-8")).hexdigest()


def contains_keyword(text: str, keyword: str) -> bool:
    """Match at a word start; keywords of 3 letters or fewer must be whole words.

    So "data" matches "Database" but "ai" does not match "Maintenance".
    """
    keyword = keyword.strip()
    pattern = rf"(?<!\w){re.escape(keyword)}"
    if len(keyword) <= 3:
        pattern += r"s?(?!\w)"
    return re.search(pattern, text, re.I) is not None


def _is_arizona(location: str, keywords: list[str]) -> bool:
    for keyword in keywords:
        match = re.search(rf"(?<!\w){re.escape(keyword.strip())}(?!\w)", location, re.I)
        if keyword.startswith(","):
            match = re.search(rf"{re.escape(keyword)}(?!\w)", location, re.I)
        if not match:
            continue
        if keyword.startswith(",") or keyword.lower() == "arizona":
            return True
        # A bare city name only counts if no other state or country follows it
        # ("Phoenix" and "Phoenix, USA" do; "Glendale, CA" does not).
        qualifiers = [part.strip().lower() for part in location[match.end() :].split(",")]
        if all(part in US_NAMES or not part for part in qualifiers):
            return True
    return False


def _is_us_remote(location: str, keywords: list[str]) -> bool:
    if not any(contains_keyword(location, keyword) for keyword in keywords):
        return False
    place = REMOTE_IN.search(location)
    return place is None or place.group(1).strip().lower() in US_NAMES


def tag_region(locations: list[str], profile) -> str:
    """Return REMOTE, AZ or OTHER. Remote roles tied to another country are OTHER."""
    if any(_is_us_remote(loc, profile.regions.remote_keywords) for loc in locations):
        return "REMOTE"
    if any(_is_arizona(loc, profile.regions.az_keywords) for loc in locations):
        return "AZ"
    return "OTHER"
