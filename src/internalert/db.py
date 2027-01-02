"""SQLite storage for listings, scores and runs (state/seen.db).

A listing's `stage` is one of:
  filtered_out    rejected by the rules, a duplicate, already tracked, or closed while queued
  pending_score   passed the rules and is waiting to be read and scored
  no_description  the posting page could not be read
  scored          scored by the AI but not emailed
  emailed         included in a digest that was sent
  recheck         home listing emailed as unverified; its page is tried again each run
  rescored        a recheck that has been scored, with the result not emailed yet
"""

import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from internalert.models import Listing, RunReport, Score


SCHEMA = """
CREATE TABLE IF NOT EXISTS listings (
  id TEXT PRIMARY KEY,
  source TEXT NOT NULL,
  company TEXT NOT NULL,
  title TEXT NOT NULL,
  locations TEXT NOT NULL,
  region TEXT,
  terms TEXT,
  url TEXT NOT NULL,
  date_posted TEXT,
  fingerprint TEXT NOT NULL,
  first_seen TEXT NOT NULL,
  stage TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_listings_fp ON listings(fingerprint);
CREATE INDEX IF NOT EXISTS idx_listings_stage ON listings(stage);

CREATE TABLE IF NOT EXISTS scores (
  listing_id TEXT PRIMARY KEY REFERENCES listings(id),
  eligible INTEGER NOT NULL,
  eligibility_note TEXT NOT NULL,
  fit INTEGER NOT NULL,
  matched_skills TEXT NOT NULL,
  red_flags TEXT NOT NULL,
  reason TEXT NOT NULL,
  model TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  resume_hash TEXT NOT NULL,
  scored_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  source_counts TEXT,
  new_count INTEGER,
  scored_count INTEGER,
  emailed_count INTEGER,
  errors TEXT
);
"""


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Yield a connection; commit on success, roll back on error, always close."""
        connection = sqlite3.connect(self.path)
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.row_factory = sqlite3.Row
            with connection:
                yield connection
        finally:
            connection.close()

    def initialize(self) -> None:
        with self.connect() as connection:
            connection.executescript(SCHEMA)

    def known_ids(self) -> set[str]:
        with self.connect() as connection:
            return {row["id"] for row in connection.execute("SELECT id FROM listings")}

    def recent_fingerprints(self, since: datetime, home: set[str]) -> tuple[set[str], set[str]]:
        """Fingerprints first seen after `since`, ignoring listings the rules rejected.

        Returns (all of them, only those in a home region or already emailed).
        """
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT fingerprint, region, stage FROM listings "
                "WHERE first_seen >= ? AND stage != 'filtered_out'",
                (since.astimezone(timezone.utc).isoformat(),),
            ).fetchall()
        return (
            {row["fingerprint"] for row in rows},
            {
                row["fingerprint"]
                for row in rows
                if row["region"] in home or row["stage"] == "emailed"
            },
        )

    def insert_listings(self, listings: Iterable[Listing], stage: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as connection:
            connection.executemany(
                """
                INSERT INTO listings
                (id, source, company, title, locations, region, terms, url, date_posted,
                 fingerprint, first_seen, stage)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        listing.id,
                        listing.source,
                        listing.company,
                        listing.title,
                        json.dumps(listing.locations),
                        listing.region,
                        json.dumps(listing.terms),
                        str(listing.url),
                        listing.date_posted.isoformat() if listing.date_posted else None,
                        listing.fingerprint,
                        now,
                        stage,
                    )
                    for listing in listings
                ],
            )

    def set_stage(self, listing_ids: Iterable[str], stage: str) -> None:
        with self.connect() as connection:
            connection.executemany(
                "UPDATE listings SET stage = ? WHERE id = ?",
                [(stage, listing_id) for listing_id in listing_ids],
            )

    @staticmethod
    def _to_listing(row: sqlite3.Row) -> Listing:
        return Listing(
            id=row["id"],
            source=row["source"],
            source_id=row["id"].split(":", 1)[1],
            company=row["company"],
            title=row["title"],
            locations=json.loads(row["locations"]),
            region=row["region"],
            terms=json.loads(row["terms"] or "[]"),
            url=row["url"],
            date_posted=row["date_posted"],
            fingerprint=row["fingerprint"],
        )

    def pending(self) -> list[Listing]:
        return self.in_stage("pending_score")

    def in_stage(self, stage: str) -> list[Listing]:
        with self.connect() as connection:
            rows = connection.execute("SELECT * FROM listings WHERE stage = ?", (stage,))
            return [self._to_listing(row) for row in rows]

    def save_score(
        self, listing_id: str, score: Score, *, model: str, prompt_version: str, resume_hash: str
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO scores VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    listing_id,
                    score.eligible,
                    score.eligibility_note,
                    score.fit,
                    json.dumps(score.matched_skills),
                    json.dumps(score.red_flags),
                    score.reason,
                    model,
                    prompt_version,
                    resume_hash,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            connection.execute("UPDATE listings SET stage = 'scored' WHERE id = ?", (listing_id,))

    def processed_not_emailed(self) -> list[tuple[Listing, Score | None]]:
        """Everything scored or found unreadable that has not been emailed.

        Includes listings from an earlier run whose email failed to send.
        """
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM listings LEFT JOIN scores ON scores.listing_id = listings.id "
                "WHERE stage IN ('scored', 'rescored', 'no_description')"
            ).fetchall()
        return [
            (
                self._to_listing(row),
                Score(
                    eligible=bool(row["eligible"]),
                    eligibility_note=row["eligibility_note"],
                    fit=row["fit"],
                    matched_skills=json.loads(row["matched_skills"]),
                    red_flags=json.loads(row["red_flags"]),
                    reason=row["reason"],
                )
                if row["listing_id"]
                else None,
            )
            for row in rows
        ]

    def last_run_started(self) -> datetime | None:
        with self.connect() as connection:
            row = connection.execute("SELECT MAX(started_at) AS latest FROM runs").fetchone()
        return datetime.fromisoformat(row["latest"]) if row["latest"] else None

    def save_run(self, report: RunReport) -> None:
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    report.run_id,
                    report.started_at.isoformat(),
                    report.finished_at.isoformat() if report.finished_at else None,
                    json.dumps(report.source_counts),
                    report.new_count,
                    report.scored_count,
                    report.emailed_count,
                    json.dumps(report.errors),
                ),
            )
