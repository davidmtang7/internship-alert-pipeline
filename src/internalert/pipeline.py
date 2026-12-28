"""The daily batch job."""

import os
import shutil
import tempfile
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from itertools import batched
from pathlib import Path

from internalert.config import load_companies, load_profile
from internalert.db import Database
from internalert.dedupe import dedupe, unseen
from internalert.enrich import Enricher, RateLimited
from internalert.models import Listing, RunReport, Score
from internalert.normalize import contains_keyword
from internalert.route import route
from internalert.rules import apply_rules
from internalert.scoring import MODEL, PROMPT_VERSION, Scorer
from internalert.sources.base import Source, pull
from internalert.sources.simplify import SimplifySource

SOURCE_NAMES = ["simplify"]
# Listings enriched together. Larger than the request limit in enrich.py because many wait
# their turn for the same site.
BATCH_SIZE = 32
# Page fetches allowed per AI call, so a run of unreadable pages can't go on forever.
FETCHES_PER_LLM_CALL = 3


class ConfigError(Exception):
    """The run can't start because of missing configuration."""


@dataclass
class Item:
    listing: Listing
    score: Score | None = None


@dataclass
class Digest:
    home: list[Item] = field(default_factory=list)
    elsewhere: list[Item] = field(default_factory=list)
    unverified: list[Item] = field(default_factory=list)
    # Readable but not scored; only filled by a dry run without an API key.
    unscored: list[Item] = field(default_factory=list)

    @property
    def items(self) -> list[Item]:
        """What an email would contain."""
        return self.home + self.elsewhere + self.unverified


class Pipeline:
    def __init__(
        self,
        root: Path | None = None,
        dry_run: bool = False,
        sources: list[Source] | None = None,
        scorer: Scorer | None = None,
        enricher: Enricher | None = None,
    ):
        self.root = root or Path.cwd()
        self.dry_run = dry_run
        self.profile = load_profile(self.root / "config/profile.yaml")
        self.companies = load_companies(self.root / "config/companies.yaml")
        self.sources = sources if sources is not None else [SimplifySource(self.profile)]
        self.enricher = enricher or Enricher()
        self.scorer = scorer or self._default_scorer()
        self.report = RunReport(run_id=uuid.uuid4().hex, started_at=datetime.now(timezone.utc))

    def _default_scorer(self) -> Scorer | None:
        resume = (self.root / "resume/resume.md").read_text(encoding="utf-8")
        if os.environ.get("ANTHROPIC_API_KEY"):
            return Scorer(resume, self.profile)
        if self.dry_run:
            return None
        raise ConfigError("ANTHROPIC_API_KEY is not set (only --dry-run works without it)")

    @contextmanager
    def _database(self) -> Iterator[Database]:
        """The real database, or for a dry run a throwaway copy so nothing is saved."""
        path = self.root / "state/seen.db"
        if not self.dry_run:
            db = Database(path)
            db.initialize()
            yield db
            return
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / "seen.db"
            if path.exists():
                shutil.copyfile(path, copy)
            db = Database(copy)
            db.initialize()
            yield db

    def _is_home(self, listing: Listing) -> bool:
        return listing.region in self.profile.regions.home

    def _collect(self, db: Database) -> None:
        """Pull every source, store what is new, and retire queued listings that closed."""
        listings: list[Listing] = []
        for source in self.sources:
            result = pull(source)
            if result.error:
                self.report.errors.append({"source": source.name, "message": result.error})
                continue
            self.report.source_counts[source.name] = len(result.listings)
            listings.extend(result.listings)

        open_ids = {listing.id for listing in listings}
        retired = [
            queued.id
            for queued in db.pending()
            if (queued.source in self.report.source_counts and queued.id not in open_ids)
            or not apply_rules(queued, self.profile)[0]
        ]
        db.set_stage(retired, "filtered_out")

        new = unseen(listings, db)
        passing = dedupe(
            [listing for listing in new if apply_rules(listing, self.profile)[0]],
            db,
            self.profile,
        )
        passing_ids = {listing.id for listing in passing}
        db.insert_listings([item for item in new if item.id not in passing_ids], "filtered_out")
        db.insert_listings(passing, "pending_score")
        self.report.new_count = len(passing)

    def _priority(self, listing: Listing) -> tuple:
        """Home regions first, then best title matches, then newest."""
        matches = sum(
            contains_keyword(listing.title, keyword)
            for keyword in self.profile.titles.other_region_include
        )
        posted = listing.date_posted.timestamp() if listing.date_posted else 0.0
        return (not self._is_home(listing), -matches, -posted)

    def _enrich(self, listing: Listing) -> tuple[Listing, bool]:
        """Return (listing, whether its site is rate-limiting us)."""
        try:
            return self.enricher.enrich(listing), False
        except RateLimited:
            return listing, True

    def _process_queue(self, db: Database) -> Digest:
        """Enrich and score queued listings until the AI call cap is reached."""
        digest = Digest()
        budget = self.profile.scoring.max_llm_calls_per_run
        fetches_left = budget * FETCHES_PER_LLM_CALL
        previews_left = budget  # stands in for the AI cap when there is no scorer
        queue = sorted(db.pending(), key=self._priority)

        with ThreadPoolExecutor(BATCH_SIZE) as pool:
            for batch in batched(queue, BATCH_SIZE):
                calls_left = self.scorer.calls_left if self.scorer else previews_left
                if calls_left <= 0 or fetches_left <= 0:
                    break
                for listing, rate_limited in pool.map(self._enrich, batch):
                    if rate_limited:
                        # Still queued: elsewhere it is retried next run, and at home it is
                        # reported now as unverified.
                        if self._is_home(listing):
                            digest.unverified.append(Item(listing))
                        continue
                    fetches_left -= 1
                    if not listing.description:
                        db.set_stage([listing.id], "no_description")
                    elif self.scorer is None:
                        previews_left -= 1
                        digest.unscored.append(Item(listing))
                    elif self.scorer.calls_left > 0:
                        self._score(listing, db, digest)
        return digest

    def _score(self, listing: Listing, db: Database, digest: Digest) -> None:
        score = self.scorer.score(listing)
        if score:
            db.save_score(
                listing.id,
                score,
                model=MODEL,
                prompt_version=PROMPT_VERSION,
                resume_hash=self.scorer.resume_hash,
            )
            self.report.scored_count += 1
        elif self._is_home(listing):
            digest.unverified.append(Item(listing))

    def _route(self, db: Database, digest: Digest) -> None:
        """Fill the digest from the database, so an unsent digest is picked up again."""
        for listing, score in db.processed_not_emailed():
            outcome = route(listing, score, self.profile)
            if outcome == "unverified":
                digest.unverified.append(Item(listing))
            elif outcome == "include":
                section = digest.home if self._is_home(listing) else digest.elsewhere
                section.append(Item(listing, score))
        for section in (digest.home, digest.elsewhere):
            section.sort(key=lambda item: -item.score.fit)

    def run(self) -> Digest:
        with self._database() as db:
            self._collect(db)
            digest = self._process_queue(db)
            self._route(db, digest)
            self.report.finished_at = datetime.now(timezone.utc)
            db.save_run(self.report)
        return digest
