from datetime import datetime, timedelta, timezone

from internalert.dedupe import dedupe, unseen


def ids(listings):
    return [listing.source_id for listing in listings]


def test_unseen_skips_stored_and_repeated_ids(make_listing, db):
    db.insert_listings([make_listing("1")], "filtered_out")
    assert ids(unseen([make_listing("1"), make_listing("2"), make_listing("2")], db)) == ["2"]


def test_repost_with_new_id_is_dropped_for_60_days(make_listing, db, profile):
    db.insert_listings([make_listing("1")], "emailed")
    repost = [make_listing("2", title="Software Engineer Intern - Summer 2027")]
    assert dedupe(repost, db, profile) == []
    later = datetime.now(timezone.utc) + timedelta(days=61)
    assert ids(dedupe(repost, db, profile, now=later)) == ["2"]


def test_same_batch_twins_keep_the_home_region_one(make_listing, db, profile):
    elsewhere = make_listing("1", region="OTHER", locations=["New York, NY"])
    assert ids(dedupe([elsewhere, make_listing("2")], db, profile)) == ["2"]


def test_rejected_or_unalerted_twin_elsewhere_does_not_hide_home_listing(
    make_listing, db, profile
):
    db.insert_listings([make_listing("1")], "filtered_out")
    db.insert_listings([make_listing("2", region="OTHER")], "scored")
    assert ids(dedupe([make_listing("3")], db, profile)) == ["3"]
    db.set_stage(["2"], "emailed")  # wrong id format: must not match anything
    assert ids(dedupe([make_listing("3")], db, profile)) == ["3"]
    db.set_stage(["simplify:2"], "emailed")
    assert dedupe([make_listing("3")], db, profile) == []
