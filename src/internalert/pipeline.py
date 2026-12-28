"""The daily batch job."""

import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from internalert.config import load_companies, load_profile
from internalert.db import Database
from internalert.dedupe import dedupe, unseen
from internalert.models import Listing
from internalert.rules import apply_rules
from internalert.sources.base import Source, pull
from internalert.sources.simplify import SimplifySource

SOURCE_NAMES = ["simplify"]


class Pipeline:
    def __init__(
        self,
        root: Path | None = None,
        dry_run: bool = False,
        sources: list[Source] | None = None,
    ):
        self.root = root or Path.cwd()
        self.dry_run = dry_run
        self.profile = load_profile(self.root / "config/profile.yaml")
        self.companies = load_companies(self.root / "config/companies.yaml")
        self.sources = sources if sources is not None else [SimplifySource(self.profile)]
        self.source_counts: dict[str, int] = {}
        self.errors: list[dict] = []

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

    def _collect(self, db: Database) -> list[Listing]:
        """Pull every source and store what is new. Returns new listings that pass the rules."""
        listings: list[Listing] = []
        for source in self.sources:
            result = pull(source)
            if result.error:
                self.errors.append({"source": source.name, "message": result.error})
                continue
            self.source_counts[source.name] = len(result.listings)
            listings.extend(result.listings)

        new = unseen(listings, db)
        passing = dedupe(
            [listing for listing in new if apply_rules(listing, self.profile)[0]],
            db,
            self.profile,
        )
        passing_ids = {listing.id for listing in passing}
        db.insert_listings([item for item in new if item.id not in passing_ids], "filtered_out")
        db.insert_listings(passing, "pending_score")
        return passing

    def run(self) -> list[Listing]:
        with self._database() as db:
            return self._collect(db)
