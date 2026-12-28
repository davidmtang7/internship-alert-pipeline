from pathlib import Path

import pytest
from pydantic import ValidationError

from internalert.config import load_companies, load_profile
from internalert.db import Database
from internalert.models import Listing, Score


def make_listing(**changes):
    data = {
        "id": "simplify:test-1",
        "source": "simplify",
        "source_id": "test-1",
        "company": "Example Co",
        "title": "Software Engineering Intern",
        "locations": ["Phoenix, AZ"],
        "terms": ["Summer 2027"],
        "url": "https://example.com/jobs/test-1",
        "fingerprint": "abc123",
    }
    data.update(changes)
    return Listing.model_validate(data)


def test_listing_validation_rejects_bad_url():
    with pytest.raises(ValidationError):
        make_listing(url="http://example.com/jobs/test-1")


def test_profile_and_companies_validate(tmp_path):
    root = Path(__file__).parents[1]
    profile = load_profile(root / "config/profile.yaml")
    companies = load_companies(root / "config/companies.yaml")
    assert profile.candidate.grad_date == "2029-05"
    assert profile.scoring.other_region_min_fit == 8
    assert companies == []


def test_bad_profile_key_fails_clearly(tmp_path):
    path = tmp_path / "profile.yaml"
    path.write_text("candidate: {}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid profile config"):
        load_profile(path)


def test_database_creates_schema(tmp_path):
    db = Database(tmp_path / "seen.db")
    db.initialize()
    with db.connect() as connection:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    assert {"listings", "scores", "runs"} <= tables


def test_score_bounds():
    with pytest.raises(ValidationError):
        Score(
            eligible=True,
            eligibility_note="Fine",
            fit=11,
            matched_skills=[],
            red_flags=[],
            reason="Fine",
        )
