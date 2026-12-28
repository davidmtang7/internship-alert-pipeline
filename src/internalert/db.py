import sqlite3
from pathlib import Path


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

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.execute("PRAGMA foreign_keys = ON")
        connection.row_factory = sqlite3.Row
        return connection

    def initialize(self) -> None:
        with self.connect() as connection:
            connection.executescript(SCHEMA)
