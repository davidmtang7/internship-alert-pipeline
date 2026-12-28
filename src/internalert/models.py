"""Data models shared by every step: Listing, Score and RunReport."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator


class Listing(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    source: Literal["simplify", "usajobs", "greenhouse", "lever", "ashby"]
    source_id: str = Field(min_length=1)
    company: str = Field(min_length=1)
    title: str = Field(min_length=1)
    locations: list[str]
    region: Literal["AZ", "REMOTE", "OTHER"] | None = None
    terms: list[str] = Field(default_factory=list)
    url: HttpUrl
    date_posted: datetime | None = None
    description: str | None = None
    fingerprint: str = Field(min_length=1)

    @field_validator("url")
    @classmethod
    def https_only(cls, value: HttpUrl) -> HttpUrl:
        if value.scheme != "https":
            raise ValueError("Listing URL must use HTTPS")
        return value


class Score(BaseModel):
    # Strict: this validates AI output, so "8" or 1 must not pass as an int or bool.
    model_config = ConfigDict(extra="forbid", strict=True)

    eligible: bool
    eligibility_note: str
    fit: int = Field(ge=1, le=10)
    matched_skills: list[str]
    red_flags: list[str]
    reason: str


class RunReport(BaseModel):
    run_id: str
    started_at: datetime
    finished_at: datetime | None = None
    source_counts: dict[str, int] = Field(default_factory=dict)
    new_count: int = 0
    scored_count: int = 0
    emailed_count: int = 0
    errors: list[dict] = Field(default_factory=list)
