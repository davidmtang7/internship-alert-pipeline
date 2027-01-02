from datetime import datetime, timezone

import pytest

from internalert.__main__ import build_parser
from internalert.db import Database
from internalert.enrich import RateLimited, Unreachable
from internalert.mailer import MailError
from internalert.models import Score
from internalert.pipeline import ConfigError, Pipeline
from internalert.scoring import ScoringUnavailable
from internalert.tracker import TrackedJob, Tracker, TrackerError


class FakeEnricher:
    """Every page is readable except the source IDs given."""

    def __init__(self, unreadable=(), limited=(), offline=()):
        self.unreadable, self.limited, self.offline = unreadable, limited, offline

    def enrich(self, listing):
        if listing.source_id in self.limited:
            raise RateLimited
        if listing.source_id in self.offline:
            raise Unreachable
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


def test_queue_order_changes_between_runs_but_home_stays_first(run, make_listing, monkeypatch):
    monkeypatch.setattr("internalert.pipeline.random.shuffle", lambda items: items.reverse())
    listings = [
        make_listing("near", company="A"),
        make_listing("best", company="B", region="OTHER", title="Data Engineering Intern"),
        make_listing("other", company="C", region="OTHER", title="Machine Learning Intern"),
    ]
    scorer = FakeScorer()
    run(listings, scorer)
    assert scorer.seen == ["near", "other", "best"]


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


def test_unreachable_page_stays_queued(run, stages, make_listing):
    run([make_listing("far", region="OTHER")], enricher=FakeEnricher(offline={"far"}))
    assert stages()["far"] == "pending_score"


def test_offline_run_sends_nothing_and_does_not_count_as_today(run, fake_source):
    sent = []
    _, pipeline = run(
        [],
        sources=[fake_source([], error=RuntimeError("offline"))],
        sender=lambda *message: sent.append(message),
    )
    assert sent == [] and not pipeline.already_ran_today()


def test_refused_home_page_is_sent_once_then_rechecked(run, stages, make_listing):
    listings = [make_listing("good", company="A"), make_listing("bad", company="B")]
    refused = FakeEnricher(limited={"good", "bad"})
    digest, _ = run(listings, enricher=refused)
    assert sorted(ids(digest.unverified)) == ["bad", "good"]
    assert stages() == {"good": "recheck", "bad": "recheck"}
    digest, _ = run(listings, enricher=refused)  # refused again: no repeat email
    assert digest.items == [] and stages()["good"] == "recheck"

    digest, _ = run(listings, FakeScorer({"good": 7, "bad": 0}))
    assert ids(digest.home) == ["good"] and ids(digest.ineligible) == ["bad"]
    assert digest.home[0].note == "Sent earlier as unverified"
    assert digest.subject.startswith("Internship matches: 1 new")
    assert stages() == {"good": "emailed", "bad": "emailed"}
    assert run(listings)[0].items == []


def test_recheck_result_survives_a_failed_send(run, make_listing):
    def fail(*message):
        raise MailError("down")

    listings = [make_listing("1")]
    run(listings, enricher=FakeEnricher(limited={"1"}))
    with pytest.raises(MailError):
        run(listings, FakeScorer({"1": 0}), sender=fail)
    digest, _ = run(listings)
    assert ids(digest.ineligible) == ["1"]
    assert digest.subject == "Internship matches: none new, 1 earlier ruled out"


def test_recheck_ends_when_the_job_closes_or_the_page_is_unreadable(run, stages, make_listing):
    listings = [make_listing("closed", company="A"), make_listing("blind", company="B")]
    run(listings, enricher=FakeEnricher(limited={"closed", "blind"}))
    digest, _ = run(listings[1:], enricher=FakeEnricher(unreadable={"blind"}))
    assert digest.items == []
    assert stages() == {"closed": "emailed", "blind": "emailed"}


def test_rechecks_do_not_go_before_other_listings(run, make_listing, monkeypatch):
    monkeypatch.setattr("internalert.pipeline.random.shuffle", lambda items: items.reverse())
    old = make_listing("old", company="A")
    run([old], enricher=FakeEnricher(limited={"old"}))
    scorer = FakeScorer()
    run([old, make_listing("far", company="B", region="OTHER"), make_listing("new", company="C")], scorer)
    assert scorer.seen == ["new", "far", "old"]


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


def test_each_match_is_emailed_once_and_a_quiet_day_says_so(run, make_listing):
    sent = []
    listings = [make_listing("1"), make_listing("2", title="Barista")]
    _, pipeline = run(listings, sender=lambda *message: sent.append(message))
    assert pipeline.report.emailed_count == 1
    run(listings, sender=lambda *message: sent.append(message))
    assert sent[0][0].startswith("Internship matches: 1 new (1 AZ/remote")
    assert [message[0] for message in sent[1:]] == ["Internship matches: none today"]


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


def test_max_calls_overrides_the_cap_for_one_run(project, fake_source, make_listing, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    options = {"dry_run": True, "sources": [fake_source([])]}
    assert Pipeline(project, max_calls=1000, **options).scorer.calls_left == 1000
    assert Pipeline(project, **options).scorer.calls_left == 80


def test_max_calls_argument_must_be_positive():
    assert build_parser().parse_args(["run", "--max-calls", "5"]).max_calls == 5
    assert build_parser().parse_args(["run"]).max_calls is None
    with pytest.raises(SystemExit):
        build_parser().parse_args(["run", "--max-calls", "0"])


def test_already_ran_today_uses_phoenix_days_and_ignores_failed_runs(run, project, make_listing):
    def fail(*message):
        raise MailError("down")

    def ran_by(when):
        pipeline = Pipeline(project, sources=[], scorer=FakeScorer(), sender=lambda *m: None)
        pipeline.report.started_at = when
        return pipeline.already_ran_today()

    def set_last_run(when):
        with Database(project / "state/seen.db").connect() as connection:
            connection.execute("UPDATE runs SET started_at = ?", (when.isoformat(),))

    with pytest.raises(MailError):
        run([make_listing("1")], sender=fail)
    assert not ran_by(datetime.now(timezone.utc))
    run([make_listing("1")])
    # 11 PM on Jan 4 in Phoenix, which is already Jan 5 in UTC.
    set_last_run(datetime(2027, 1, 5, 6, tzinfo=timezone.utc))
    assert ran_by(datetime(2027, 1, 5, 6, 30, tzinfo=timezone.utc))
    assert not ran_by(datetime(2027, 1, 5, 8, 13, tzinfo=timezone.utc))
