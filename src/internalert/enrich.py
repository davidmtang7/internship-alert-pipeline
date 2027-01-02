"""Find a readable description for a listing: feed text first, else the posting page."""

import json
import re
import threading
import time
from html import unescape
from urllib.parse import urlparse

import httpx
import trafilatura

from internalert.models import Listing

TIMEOUT_SECONDS = 10.0
MAX_PAGE_BYTES = 3_000_000
# Shorter text is a cookie notice or a "please enable JavaScript" stub, not a posting.
MIN_DESCRIPTION_CHARS = 300
# Pause between requests to the same site; different sites are fetched in parallel.
SITE_PAUSE_SECONDS = 0.5
# Workday hosts thousands of companies on one domain, each on its own subdomain. It refuses (429)
# some companies' pages while serving others, so a refusal only counts against that company. Its
# pages also get a pause this many times longer.
SHARED_SITES = {"myworkdayjobs.com": 6, "myworkdaysite.com": 6}
# This many refusals in a row mean the shared site itself wants us to stop.
MAX_REFUSALS_IN_A_ROW = 10
MAX_CONCURRENT_REQUESTS = 8
USER_AGENT = "Mozilla/5.0 (compatible; internalert/0.1)"

JSON_LD = re.compile(
    r"<script[^>]*type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", re.I | re.S
)

MENTIONS_INTERNSHIP = re.compile(r"\b(?:intern(?:ship)?s?|co-?ops?)\b", re.I)


class RateLimited(Exception):
    """The site answered 429. It is left alone for the rest of the run.

    On a shared site, that means the one company, until several in a row refuse.
    """


class Unreachable(Exception):
    """No connection was made, which says nothing about the page: a laptop may just be offline."""


def make_client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    return httpx.Client(
        transport=transport,
        timeout=TIMEOUT_SECONDS,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT, "Accept": "text/html"},
    )


def _plain_text(fragment: str) -> str:
    text = re.sub(r"<(?:br|/p|/li|/div|/h\d)[^>]*>", "\n", unescape(fragment), flags=re.I)
    text = unescape(re.sub(r"<[^>]+>", " ", text))
    lines = (" ".join(line.split()) for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def _job_posting_description(html: str) -> str | None:
    """Description from schema.org JobPosting metadata.

    Many pages that render with JavaScript (Workday, for one) still ship this in the HTML.
    """
    for block in JSON_LD.findall(html):
        try:
            data = json.loads(block, strict=False)
        except ValueError:
            continue
        nodes = data if isinstance(data, list) else [data]
        for node in list(nodes):
            if isinstance(node, dict) and isinstance(node.get("@graph"), list):
                nodes = nodes + node["@graph"]
        for node in nodes:
            if not isinstance(node, dict):
                continue
            kinds = node.get("@type")
            if "JobPosting" in (kinds if isinstance(kinds, list) else [kinds]):
                description = node.get("description")
                if isinstance(description, str):
                    return _plain_text(description)
    return None


def extract_description(html: str) -> str | None:
    text = _job_posting_description(html)
    if text and len(text) >= MIN_DESCRIPTION_CHARS:
        return text
    text = trafilatura.extract(html)
    # Guessed main text can be a privacy policy or survey form instead of the posting.
    if text and len(text) >= MIN_DESCRIPTION_CHARS and MENTIONS_INTERNSHIP.search(text):
        return text
    return None


class Enricher:
    """Fetches posting pages, one request at a time per site. Safe to call from threads."""

    def __init__(self, client: httpx.Client | None = None, pause: float = SITE_PAUSE_SECONDS):
        self.client = client or make_client()
        self.pause = pause
        self.limited_sites: set[str] = set()  # domains, or hosts on a shared site
        self._refusals: dict[str, int] = {}  # in a row, per shared site
        self._site_locks: dict[str, threading.Lock] = {}
        self._lock = threading.Lock()
        self._requests = threading.Semaphore(MAX_CONCURRENT_REQUESTS)

    def enrich(self, listing: Listing) -> Listing:
        """Return the listing with a description, or unchanged if the page can't be read.

        Raises RateLimited if the site is refusing requests for now, and Unreachable if no
        connection could be made. Either way the listing is worth trying again next run.
        """
        if listing.description:
            return listing
        url = str(listing.url)
        host = urlparse(url).hostname or ""
        site = ".".join(host.split(".")[-2:])
        with self._lock:
            site_lock = self._site_locks.setdefault(site, threading.Lock())
        with site_lock:
            if site in self.limited_sites or host in self.limited_sites:
                raise RateLimited(site)
            try:
                with self._requests:
                    html = self._fetch(url)
            except RateLimited:
                self._refusals[site] = self._refusals.get(site, 0) + 1
                shared = site in SHARED_SITES and self._refusals[site] < MAX_REFUSALS_IN_A_ROW
                self.limited_sites.add(host if shared else site)
                time.sleep(self.pause * SHARED_SITES.get(site, 1))
                raise
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                raise Unreachable(site) from exc
            except Exception:  # any other network problem means "no readable description"
                html = None
            self._refusals[site] = 0
            time.sleep(self.pause * SHARED_SITES.get(site, 1))
        try:
            description = extract_description(html) if html else None
        except Exception:  # malformed page
            description = None
        return listing.model_copy(update={"description": description})

    def _fetch(self, url: str) -> str | None:
        with self.client.stream("GET", url) as response:
            if response.status_code == 429:
                raise RateLimited(url)
            if response.status_code != 200:
                return None
            if "html" not in response.headers.get("content-type", ""):
                return None
            body = b""
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) > MAX_PAGE_BYTES:
                    break
            return body.decode(response.encoding or "utf-8", errors="replace")
