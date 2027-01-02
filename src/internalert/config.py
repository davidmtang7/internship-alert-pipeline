"""Load and validate config/*.yaml and the local .env file."""

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError


class CandidateConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    grad_date: str
    current_credits: int = Field(ge=0)
    current_class_standing: str
    credits_by_summer_2027: int = Field(ge=0)
    class_standing_summer_2027: str
    us_citizen: bool
    sponsorship_needed: bool


class RegionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    home: list[Literal["AZ", "REMOTE"]]
    az_keywords: list[str]
    remote_keywords: list[str]


class TermsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    exclude_started: bool


class TitlesConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    include: list[str]
    exclude: list[str]
    other_region_include: list[str]


class CompaniesRuleConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    blocklist: list[str]


class ScoringConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    other_region_min_fit: int = Field(ge=1, le=10)
    max_llm_calls_per_run: int = Field(ge=1)
    description_max_chars: int = Field(ge=1)


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate: CandidateConfig
    regions: RegionConfig
    terms: TermsConfig
    titles: TitlesConfig
    companies: CompaniesRuleConfig
    scoring: ScoringConfig


class CompanyFeed(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1)
    ats: Literal["greenhouse", "lever", "ashby"]
    board: str = Field(min_length=1)


def load_yaml(path: str | Path) -> dict:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Required config file not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"Expected a YAML mapping in {path}")
    return data


def load_profile(path: str | Path) -> Profile:
    try:
        return Profile.model_validate(load_yaml(path))
    except ValidationError as exc:
        raise ValueError(f"Invalid profile config: {exc}") from exc


def load_companies(path: str | Path) -> list[CompanyFeed]:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Required config file not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    if not isinstance(data, list):
        raise ValueError(f"Expected a YAML list in {path}")
    try:
        return [CompanyFeed.model_validate(item) for item in data]
    except ValidationError as exc:
        raise ValueError(f"Invalid companies config: {exc}") from exc


def load_env(path: str | Path) -> None:
    """Read KEY=value lines from a local .env. Real environment variables win."""
    path = Path(path)
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, separator, value = line.strip().partition("=")
        if separator and value.strip() and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))
