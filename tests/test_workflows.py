from pathlib import Path

import yaml

from internalert.mailer import REQUIRED

WORKFLOWS = Path(__file__).parents[1] / ".github/workflows"


def test_daily_workflow_contract():
    workflow = yaml.safe_load((WORKFLOWS / "daily.yml").read_text(encoding="utf-8"))
    assert workflow[True]["schedule"] == [{"cron": "13 13 * * *"}]  # YAML reads "on" as True
    assert workflow["concurrency"]["group"] == "daily"
    assert workflow["permissions"] == {"contents": "write"}

    steps = {step.get("name"): step for step in workflow["jobs"]["run"]["steps"]}
    real = steps["Run and email the digest"]
    assert set(real["env"]) == {"ANTHROPIC_API_KEY", *REQUIRED}
    # A dry run must neither see mail credentials nor save state.
    assert set(steps["Dry run"]["env"]) == {"ANTHROPIC_API_KEY"}
    assert real["if"] == steps["Save state"]["if"] == "${{ !inputs.dry_run }}"


def test_ci_runs_lint_and_tests():
    text = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    assert "ruff check" in text and "pytest" in text
