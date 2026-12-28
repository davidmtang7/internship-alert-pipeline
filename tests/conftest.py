import json
import os
from pathlib import Path

import pytest

from internalert.config import load_profile
from internalert.db import Database
from internalert.models import Listing
from internalert.normalize import fingerprint

ROOT = Path(__file__).parents[1]


@pytest.fixture(autouse=True)
def no_credentials(monkeypatch):
    """Tests must never reach a paid API or a mail server by accident."""
    if os.environ.get("INTERNALERT_LIVE_TESTS") != "1":
        for name in (
            "ANTHROPIC_API_KEY",
            "GMAIL_USER",
            "GMAIL_APP_PASSWORD",
            "DIGEST_TO",
            "TRACKER_SHEET_URL",
        ):
            monkeypatch.delenv(name, raising=False)


@pytest.fixture
def profile():
    return load_profile(ROOT / "config/profile.yaml")


@pytest.fixture
def feed():
    """A slice of the real Simplify feed, one row per interesting case."""
    return json.loads((ROOT / "tests/fixtures/simplify_sample.json").read_text(encoding="utf-8"))


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "seen.db")
    database.initialize()
    return database


@pytest.fixture
def make_listing():
    def make(source_id="1", **changes):
        data = {
            "id": f"simplify:{source_id}",
            "source": "simplify",
            "source_id": source_id,
            "company": "Example Co",
            "title": "Software Engineer Intern",
            "locations": ["Phoenix, AZ"],
            "region": "AZ",
            "terms": ["Summer 2027"],
            "url": f"https://example.com/jobs/{source_id}",
        }
        data.update(changes)
        data.setdefault("fingerprint", fingerprint(data["company"], data["title"]))
        return Listing.model_validate(data)

    return make


@pytest.fixture
def project(tmp_path):
    """A temporary project root with the real config and resume."""
    root = tmp_path / "project"
    for name in ("config/profile.yaml", "config/companies.yaml", "resume/resume.md"):
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text((ROOT / name).read_text(encoding="utf-8"), encoding="utf-8")
    return root


class FakeSource:
    def __init__(self, listings, name="simplify", error=None):
        self.listings, self.name, self.error = listings, name, error

    def fetch(self):
        if self.error:
            raise self.error
        return self.listings

    def normalize(self, raw):
        return raw


@pytest.fixture
def fake_source():
    return FakeSource
