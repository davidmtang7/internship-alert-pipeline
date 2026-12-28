from internalert.pipeline import Pipeline


def test_second_run_finds_nothing_new_and_rejects_are_stored(project, fake_source, make_listing):
    listings = [make_listing("1"), make_listing("2", title="Barista")]
    first = Pipeline(project, sources=[fake_source(listings)])
    assert [listing.source_id for listing in first.run()] == ["1"]
    assert Pipeline(project, sources=[fake_source(listings)]).run() == []
    assert Pipeline(project, dry_run=True, sources=[fake_source(listings)]).run() == []


def test_dry_run_writes_no_state(project, fake_source, make_listing):
    pipeline = Pipeline(project, dry_run=True, sources=[fake_source([make_listing("1")])])
    assert len(pipeline.run()) == 1
    assert not (project / "state").exists()


def test_one_failing_source_does_not_stop_the_others(project, fake_source, make_listing):
    broken = fake_source([], name="broken", error=RuntimeError("down"))
    pipeline = Pipeline(project, sources=[broken, fake_source([make_listing("1")])])
    assert len(pipeline.run()) == 1
    assert pipeline.errors[0]["source"] == "broken"
