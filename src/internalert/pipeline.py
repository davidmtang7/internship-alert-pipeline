"""The daily batch job."""

import os
import random
import shutil
import tempfile
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from itertools import batched
from pathlib import Path

from internalert.config import load_companies, load_profile
from internalert.db import Database
from internalert.dedupe import dedupe, unseen
from internalert.digest import PHOENIX, Digest, Item, render_html, render_text
from internalert.enrich import Enricher, RateLimited, Unreachable
from internalert.mailer import Sender, missing_settings, send_digest
from internalert.models import Listing, RunReport
from internalert.normalize import contains_keyword
from internalert.route import route
from internalert.rules import apply_rules
from internalert.scoring import MODEL, PROMPT_VERSION, Scorer
from internalert.sources.base import Source, pull
from internalert.sources.simplify import SimplifySource
from internalert.tracker import Tracker, TrackerError, load_configured_tracker

SOURCE_NAMES = ["simplify"]
# Listings enriched together. Larger than the request limit in enrich.py because many wait
# their turn for the same site.
BATCH_SIZE = 32
# Page fetches allowed per AI call, so a run of unreadable pages can't go on forever.
FETCHES_PER_LLM_CALL = 3


class ConfigError(Exception):
    """The run can't start because of missing configuration."""


class Pipeline:
    def __init__(
        self,
        root: Path | None = None,
        dry_run: bool = False,
        sources: list[Source] | None = None,
        scorer: Scorer | None = None,
        enricher: Enricher | None = None,
        sender: Sender | None = None,
        load_tracker: Callable[[], Tracker | None] = load_configured_tracker,
        max_calls: int | None = None,
    ):
        self.root = root or Path.cwd()
        self.dry_run = dry_run
        self.profile = load_profile(self.root / "config/profile.yaml")
        if max_calls is not None:  # one-off override; the config file is unchanged
            self.profile.scoring.max_llm_calls_per_run = max_calls
        self.companies = load_companies(self.root / "config/companies.yaml")
        self.sources = sources if sources is not None else [SimplifySource(self.profile)]
        self.enricher = enricher or Enricher()
        self.scorer = scorer or self._default_scorer()
        self.load_tracker = load_tracker
        self.sender = sender or self._default_sender()
        self.report = RunReport(run_id=uuid.uuid4().hex, started_at=datetime.now(timezone.utc))

    def _default_scorer(self) -> Scorer | None:
        resume = (self.root / "resume/resume.md").read_text(encoding="utf-8")
        if os.environ.get("ANTHROPIC_API_KEY"):
            return Scorer(resume, self.profile)
        if self.dry_run:
            return None
        raise ConfigError("ANTHROPIC_API_KEY is not set (only --dry-run works without it)")

    def _default_sender(self) -> Sender | None:
        if self.dry_run:
            return None
        if missing := missing_settings():
            raise ConfigError(f"{', '.join(missing)} not set (only --dry-run works without email)")
        return send_digest

    def already_ran_today(self) -> bool:
        """True if a run was saved today, Phoenix time. A failed run is never saved."""
        with self._database() as db:
            last = db.last_run_started()
        today = self.report.started_at.astimezone(PHOENIX).date()
        return last is not None and last.astimezone(PHOENIX).date() == today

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
        # An emailed link whose page we still wanted to read, but the job has closed.
        closed = [
            sent.id
            for sent in db.in_stage("recheck")
            if sent.source in self.report.source_counts and sent.id not in open_ids
        ]
        db.set_stage(closed, "emailed")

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

    def _skip_tracked(self, db: Database) -> tuple[Tracker | None, int | None]:
        """Retire listings already in the tracker, before any AI call is spent on them.

        If the tracker can't be read, the digest still goes out: a repeat beats a miss.
        """
        try:
            tracker = self.load_tracker()
        except TrackerError as exc:
            self.report.errors.append({"source": "tracker sheet", "message": str(exc)})
            return None, None
        if tracker is None:
            return None, None
        unsent = [
            listing
            for listing, score in db.processed_not_emailed()
            if route(listing, score, self.profile) != "drop"
        ]
        tracked = [item.id for item in db.pending() + unsent if tracker.has(item)]
        db.set_stage(tracked, "filtered_out")
        # Already applied to, so its eligibility no longer matters.
        db.set_stage([item.id for item in db.in_stage("recheck") if tracker.has(item)], "emailed")
        return tracker, len(tracked)

    def _priority(self, listing: Listing) -> tuple:
        """Home regions first, then best title matches, then newest."""
        matches = sum(
            contains_keyword(listing.title, keyword)
            for keyword in self.profile.titles.other_region_include
        )
        posted = listing.date_posted.timestamp() if listing.date_posted else 0.0
        return (not self._is_home(listing), -matches, -posted)

    def _queue(self, db: Database, budget: int) -> list[Listing]:
        """Queued listings, best first, with the ones this run can afford in a new order each time.

        Companies that keep refusing us stay queued. In a fixed order they would collect at the
        front, and their refusals would stop every run before it reached the others. For the same
        reason, a home listing being rechecked (its link was already sent) doesn't go first.
        """
        rechecks = db.in_stage("recheck")
        sent = {listing.id for listing in rechecks}
        queue = sorted(db.pending() + rechecks, key=self._priority)
        affordable = queue[:budget]
        random.shuffle(affordable)
        affordable.sort(key=lambda item: not self._is_home(item) or item.id in sent)
        return affordable + queue[budget:]

    def _enrich(self, listing: Listing) -> tuple[Listing, bool]:
        """Return (listing, whether to try it again next run)."""
        try:
            return self.enricher.enrich(listing), False
        except (RateLimited, Unreachable):
            return listing, True

    def _process_queue(self, db: Database) -> Digest:
        """Enrich and score queued listings until the AI call cap is reached."""
        digest = Digest()
        budget = self.profile.scoring.max_llm_calls_per_run
        fetches_left = budget * FETCHES_PER_LLM_CALL
        previews_left = budget  # stands in for the AI cap when there is no scorer
        queue = self._queue(db, budget)
        sent = {listing.id for listing in db.in_stage("recheck")}  # link already emailed

        with ThreadPoolExecutor(BATCH_SIZE) as pool:
            for batch in batched(queue, BATCH_SIZE):
                calls_left = self.scorer.calls_left if self.scorer else previews_left
                if calls_left <= 0 or fetches_left <= 0:
                    break
                for listing, try_later in pool.map(self._enrich, batch):
                    if try_later:
                        # Still queued: elsewhere it is retried next run, and at home it is
                        # reported now as unverified.
                        if self._is_home(listing) and listing.id not in sent:
                            digest.unverified.append(Item(listing, retry=True))
                        continue
                    fetches_left -= 1
                    if not listing.description:
                        unreadable = "emailed" if listing.id in sent else "no_description"
                        db.set_stage([listing.id], unreadable)
                    elif self.scorer is None:
                        previews_left -= 1
                        digest.unscored.append(Item(listing))
                    elif self.scorer.calls_left > 0:
                        self._score(listing, db, digest, recheck=listing.id in sent)
        return digest

    def _score(self, listing: Listing, db: Database, digest: Digest, recheck: bool) -> None:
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
            if recheck:
                db.set_stage([listing.id], "rescored")
        elif self._is_home(listing) and not recheck:
            digest.unverified.append(Item(listing, retry=True))

    def _route(self, db: Database, digest: Digest) -> None:
        """Fill the digest from the database, so an unsent digest is picked up again."""
        rescored = {listing.id for listing in db.in_stage("rescored")}
        for listing, score in db.processed_not_emailed():
            outcome = route(listing, score, self.profile)
            if listing.id in rescored:
                # Its link was sent unverified, so say how the check turned out either way.
                section = digest.home if outcome == "include" else digest.ineligible
                section.append(Item(listing, score, note="Sent earlier as unverified"))
            elif outcome == "unverified":
                digest.unverified.append(Item(listing))
            elif outcome == "include":
                section = digest.home if self._is_home(listing) else digest.elsewhere
                section.append(Item(listing, score))
        for section in (digest.home, digest.elsewhere):
            section.sort(key=lambda item: -item.score.fit)

    def render_text(self, digest: Digest) -> str:
        min_fit = self.profile.scoring.other_region_min_fit
        return render_text(digest, self.report, min_fit)

    def _send(self, db: Database, digest: Digest) -> None:
        """Send first, then mark as emailed: a crash in between repeats an alert, never loses one."""
        min_fit = self.profile.scoring.other_region_min_fit
        html = render_html(digest, self.report, min_fit)
        self.sender(digest.subject, self.render_text(digest), html)
        db.set_stage([item.listing.id for item in digest.items if not item.retry], "emailed")
        db.set_stage([item.listing.id for item in digest.items if item.retry], "recheck")
        self.report.emailed_count = len(digest.items)

    def run(self) -> Digest:
        with self._database() as db:
            self._collect(db)
            tracker, skipped = self._skip_tracked(db)
            digest = self._process_queue(db)
            digest.tracked = skipped
            self._route(db, digest)
            if tracker:
                for item in digest.items + digest.unscored:
                    notes = (item.note, tracker.note(item.listing))
                    item.note = ". ".join(note for note in notes if note) or None
            reported = {item.listing.id for item in digest.items + digest.unscored}
            digest.queued = sum(listing.id not in reported for listing in db.pending())
            sources_read = bool(self.report.source_counts)
            # A day without matches still gets a short email, so silence always means a problem.
            if (digest.items or sources_read) and not self.dry_run:
                self._send(db, digest)
            self.report.finished_at = datetime.now(timezone.utc)
            # With no source read (offline, say) today doesn't count as done, so a later start retries.
            if sources_read:
                db.save_run(self.report)
        return digest
