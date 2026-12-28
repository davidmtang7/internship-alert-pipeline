import pytest

from internalert.db import Database
from internalert.enrich import RateLimited
from internalert.mailer import MailError
from internalert.models import Score
from internalert.pipeline import ConfigError, Pipeline
from internalert.scoring import ScoringUnavailable
from internalert.tracker import TrackedJob, Tracker, TrackerError


class FakeEnricher:
    """Every page is readable except the source IDs given."""

    def __init__(self, unreadable=(), limited=()):
        self.unreadable, self.limited = unreadable, limited

    def enrich(self, listing):
        if listing.source_id in self.limited:
            raise RateLimited
        if listing.source_id in self.unreadable:
            return listing
        return listing.model_copy(update={"description": "text"})


class FakeScorer:
    resume_hash = "hash"

    def __init__(self, fits=None, calls=100, error=None):
        self.fits, self.calls_left, self.error, self.seen = fits or {}, calls, error, []

    def score(self, listing):
        if self.error:
            raise self.error
        self.calls_left -= 1
        self.seen.append(listing.source_id)
        fit = self.fits.get(listing.source_id, 9)
        if fit is None:
            return None
        return Score(
            eligible=fit > 0,
            eligibility_note="note",
            fit=max(fit, 1),
            matched_skills=["Python"],
            red_flags=[],
            reason="why",
        )


@pytest.fixture
def run(project, fake_source):
    """Run the pipeline on `listings` and return (digest, pipeline)."""

    def execute(listings, scorer=None, enricher=None, sources=None, **options):
        pipeline = Pipeline(
            project,
            sources=sources or [fake_source(listings)],
            scorer=scorer or FakeScorer(),
            enricher=enricher or FakeEnricher(),
            **{"sender": lambda *message: None, **options},
        )
        return pipeline.run(), pipeline

    return execute


@pytest.fixture
def stages(project):
    def read():
        with Database(project / "state/seen.db").connect() as connection:
            rows = connection.execute("SELECT id, stage FROM listings")
            return {row["id"].split(":")[1]: row["stage"] for row in rows}

    return read


def ids(items):
    return [item.listing.source_id for item in items]


def variety(make_listing):
    other = {"region": "OTHER", "locations": ["New York, NY"]}
    return [
        make_listing("home", company="A"),
        make_listing("strong", company="B", **other),
        make_listing("weak", company="C", **other),
        make_listing("blind", company="D"),
        make_listing("blind-far", company="E", **other),
        make_listing("reject", company="F", title="Barista"),
        make_listing("ineligible", company="G"),
    ]


def test_listings_land_in_the_right_sections_and_stages(run, stages, make_listing):
    digest, pipeline = run(
        variety(make_listing),
        FakeScorer({"home": 3, "strong": 8, "weak": 7, "ineligible": 0}),
        FakeEnricher(unreadable={"blind", "blind-far"}),
    )
    assert ids(digest.home) == ["home"]
    assert ids(digest.elsewhere) == ["strong"]
    assert ids(digest.unverified) == ["blind"]
    assert stages() == {
        "home": "emailed",
        "strong": "emailed",
        "weak": "scored",
        "ineligible": "scored",
        "blind": "emailed",
        "blind-far": "no_description",
        "reject": "filtered_out",
    }
    assert pipeline.report.new_count == 6
    assert pipeline.report.scored_count == 4


def test_scored_listings_are_not_scored_again(run, make_listing):
    run([make_listing("1")])
    scorer = FakeScorer()
    run([make_listing("1")], scorer)
    assert scorer.seen == []


def test_cap_defers_the_rest_and_home_goes_first(run, stages, make_listing):
    listings = [
        make_listing("far", company="A", region="OTHER"),
        make_listing("near", company="B"),
    ]
    scorer = FakeScorer(calls=1)
    run(listings, scorer)
    assert scorer.seen == ["near"]
    assert stages()["far"] == "pending_score"
    digest, _ = run(listings)
    assert ids(digest.elsewhere) == ["far"]


def test_ai_failure_is_unverified_at_home_and_queued_elsewhere(run, stages, make_listing):
    listings = [
        make_listing("near", company="A"),
        make_listing("far", company="B", region="OTHER"),
    ]
    digest, _ = run(listings, FakeScorer({"near": None, "far": None}))
    assert ids(digest.items) == ["near"]
    assert stages()["far"] == "pending_score"


def test_rate_limited_page_is_unverified_at_home_and_queued_elsewhere(run, stages, make_listing):
    listings = [
        make_listing("near", company="A"),
        make_listing("far", company="B", region="OTHER"),
    ]
    digest, _ = run(listings, enricher=FakeEnricher(limited={"near", "far"}))
    assert ids(digest.unverified) == ["near"]
    assert stages()["far"] == "pending_score"


def test_queued_listing_that_closed_is_retired(run, stages, make_listing):
    run([make_listing("1", company="A"), make_listing("2", company="B")], FakeScorer(calls=0))
    digest, _ = run([make_listing("2", company="B")])
    assert ids(digest.items) == ["2"]
    assert stages()["1"] == "filtered_out"


def test_source_outage_keeps_the_queue(run, stages, make_listing, fake_source):
    run([make_listing("1")], FakeScorer(calls=0))
    _, pipeline = run([], sources=[fake_source([], error=RuntimeError("down"))])
    assert pipeline.report.errors[0]["source"] == "simplify"
    assert stages()["1"] == "emailed"


def test_one_failing_source_does_not_stop_the_others(run, make_listing, fake_source):
    broken = fake_source([], name="usajobs", error=RuntimeError("down"))
    digest, pipeline = run([], sources=[broken, fake_source([make_listing("1")])])
    assert ids(digest.home) == ["1"]
    assert pipeline.report.errors[0]["source"] == "usajobs"


def test_account_problem_stops_the_run(run, stages, make_listing):
    with pytest.raises(ScoringUnavailable):
        run([make_listing("1")], FakeScorer(error=ScoringUnavailable("bad key")))
    assert stages()["1"] == "pending_score"


def test_dry_run_writes_no_state_and_works_without_a_key(project, fake_source, make_listing):
    pipeline = Pipeline(
        project,
        dry_run=True,
        sources=[fake_source([make_listing("1")])],
        enricher=FakeEnricher(),
    )
    assert ids(pipeline.run().unscored) == ["1"]
    assert not (project / "state").exists()


def test_dry_run_leaves_an_existing_database_untouched(run, project, make_listing):
    run([make_listing("1")])
    before = (project / "state/seen.db").read_bytes()
    run([make_listing("1"), make_listing("2", company="B")], dry_run=True)
    assert (project / "state/seen.db").read_bytes() == before


def test_email_is_sent_once_and_only_with_news(run, make_listing):
    sent = []
    listings = [make_listing("1"), make_listing("2", title="Barista")]
    _, pipeline = run(listings, sender=lambda *message: sent.append(message))
    assert pipeline.report.emailed_count == 1
    run(listings, sender=lambda *message: sent.append(message))
    assert len(sent) == 1
    assert sent[0][0].startswith("Internship matches: 1 new (1 AZ/remote")


def test_failed_send_is_retried_without_scoring_again(run, stages, make_listing):
    def fail(*message):
        raise MailError("down")

    with pytest.raises(MailError):
        run([make_listing("1")], sender=fail)
    assert stages()["1"] == "scored"
    scorer, sent = FakeScorer(), []
    run([make_listing("1")], scorer, sender=lambda *message: sent.append(message))
    assert len(sent) == 1 and scorer.seen == []


def test_dry_run_never_calls_the_sender(run, make_listing):
    def fail(*message):
        raise AssertionError("a dry run must not send")

    digest, _ = run([make_listing("1")], dry_run=True, sender=fail)
    assert ids(digest.home) == ["1"]


def test_real_run_without_mail_settings_fails_before_any_work(project, fake_source):
    with pytest.raises(ConfigError, match="GMAIL_USER, GMAIL_APP_PASSWORD, DIGEST_TO"):
        Pipeline(project, sources=[fake_source([])], scorer=FakeScorer())


def test_real_run_without_a_key_fails_before_any_work(project, fake_source):
    with pytest.raises(ConfigError, match="ANTHROPIC_API_KEY"):
        Pipeline(project, sources=[fake_source([])])


def test_tracked_job_is_skipped_before_scoring(run, stages, make_listing):
    tracker = Tracker([TrackedJob("Acme", "SWE Intern", "Applied")])
    listings = [
        make_listing("same", company="Acme Inc"),
        make_listing("sibling", company="Acme Inc", title="Data Intern"),
    ]
    scorer = FakeScorer()
    digest, _ = run(listings, scorer, load_tracker=lambda: tracker)
    assert scorer.seen == ["sibling"]
    assert ids(digest.home) == ["sibling"]
    assert digest.home[0].note == "In your tracker at this company: SWE Intern (Applied)"
    assert digest.tracked == 1
    assert stages()["same"] == "filtered_out"


def test_unsent_listing_added_to_the_tracker_later_is_skipped(run, make_listing):
    def fail(*message):
        raise MailError("down")

    with pytest.raises(MailError):
        run([make_listing("1", company="Acme")], sender=fail)
    tracker = Tracker([TrackedJob("Acme", "Software Engineer Intern")])
    digest, _ = run([make_listing("1", company="Acme")], load_tracker=lambda: tracker)
    assert digest.items == [] and digest.tracked == 1


def test_unreadable_tracker_does_not_block_the_digest(run, make_listing):
    def broken():
        raise TrackerError("HTTP 404")

    digest, pipeline = run([make_listing("1")], load_tracker=broken)
    assert ids(digest.home) == ["1"]
    assert pipeline.report.errors == [{"source": "tracker sheet", "message": "HTTP 404"}]
    assert "Error in tracker sheet: HTTP 404" in pipeline.render_text(digest)
