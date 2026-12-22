"""Tests for turning an extraction into checked UTC phases, on the real ContextCon page."""

import copy
from datetime import UTC, datetime

import pytest

from challenge_pipeline.extraction import build_version, changed_topics, zone_for
from challenge_pipeline.fetching import FeedEvent
from tests.challenge_pipeline.conftest import CONTEXTCON_EXTRACTION, CONTEXTCON_PAGE

FEED_EVENT = FeedEvent(
    title="ContextCon: Remember Everything",
    url="https://www.hackerearth.com/challenges/hackathon/contextcon-remember-everything",
    status="ONGOING",
    starts_at=datetime(2026, 11, 7, 13, 30, tzinfo=UTC),
    ends_at=datetime(2027, 1, 17, 17, 30, tzinfo=UTC),
    timezone="Canada/Pacific",
)


def _extraction():
    return copy.deepcopy(CONTEXTCON_EXTRACTION)


def _codes(built):
    return [issue.code for issue in built.issues]


def test_contextcon_timeline_is_stored_with_each_dates_own_precision():
    built = build_version(_extraction(), CONTEXTCON_PAGE, None)

    phases = {phase.name: phase for phase in built.phases}
    submissions = phases["Submissions due"]
    assert (submissions.date_precision, submissions.source_timezone) == (
        "exact",
        "America/Los_Angeles",
    )
    # 11:59 PM PT on 17 Jan is 07:59 UTC on 18 Jan (PST, UTC-8).
    assert submissions.starts_at == datetime(2027, 1, 18, 7, 59, tzinfo=UTC)
    judging = phases["Judging"]
    assert judging.date_precision == "day"
    assert (judging.starts_at, judging.ends_at) == (
        datetime(2027, 1, 18, 8, tzinfo=UTC),
        datetime(2027, 1, 25, 8, tzinfo=UTC),  # through the end of 24 Jan in PT
    )
    winners = phases["Winners announced"]
    assert winners.date_precision == "month"
    assert winners.starts_at == datetime(2027, 2, 1, 8, tzinfo=UTC)
    demo_day = phases["Final Demo Day"]
    assert (demo_day.date_precision, demo_day.starts_at) == ("tbd", None)
    assert built.issues == []
    assert built.dropped == []


def test_the_feed_deadline_that_disagrees_with_the_page_blocks_the_version():
    built = build_version(_extraction(), CONTEXTCON_PAGE, FEED_EVENT)

    assert _codes(built) == ["feed_end_mismatch"]
    assert built.has_blocking_issues


def test_an_ambiguous_zone_needs_a_person():
    extraction = _extraction()
    extraction["phases"][1]["timezone"] = "CST"  # US Central or China

    built = build_version(extraction, CONTEXTCON_PAGE, None)

    assert "unknown_timezone" in _codes(built)
    assert built.has_blocking_issues


def test_a_time_the_page_never_states_is_caught():
    extraction = _extraction()
    extraction["phases"][1]["start_time"] = "18:00"

    assert "time_not_found" in _codes(build_version(extraction, CONTEXTCON_PAGE, None))


def test_text_not_on_the_page_is_flagged_or_dropped():
    extraction = _extraction()
    extraction["phases"][2]["quote"] = "Jan 19-26, 2027"
    extraction["facts"].append({"topic": "prize", "text": "A car", "quote": "Win a car"})

    built = build_version(extraction, CONTEXTCON_PAGE, None)

    assert "quote_not_found" in _codes(built)
    assert built.dropped == ["prize: A car"]
    assert all(fact["text"] != "A car" for fact in built.details["facts"])


def test_dates_out_of_order_are_flagged():
    extraction = _extraction()
    extraction["phases"][0]["start_date"] = "2027-03-07"

    assert "out_of_order" in _codes(build_version(extraction, CONTEXTCON_PAGE, None))


@pytest.mark.parametrize(
    ("written", "zone"),
    [("PT", "America/Los_Angeles"), ("ist", "Asia/Kolkata"), ("Asia/Kolkata", "Asia/Kolkata")],
)
def test_zone_abbreviations_map_to_real_zones(written, zone):
    assert zone_for(written) == zone


@pytest.mark.parametrize("written", ["CST", "GST", "Mars/Olympus", "", None])
def test_unknown_or_ambiguous_zones_map_to_nothing(written):
    assert zone_for(written) is None


def test_changes_are_judged_by_the_pages_words_not_the_models():
    before = build_version(_extraction(), CONTEXTCON_PAGE, None)
    reworded = _extraction()
    for fact in reworded["facts"]:
        fact["text"] = fact["text"].upper()  # same quotes, different phrasing
    after = build_version(reworded, CONTEXTCON_PAGE, None)

    assert changed_topics(before.details, before.phases, after.details, after.phases) == []


def test_a_moved_deadline_and_a_new_prize_are_both_reported():
    before = build_version(_extraction(), CONTEXTCON_PAGE, None)
    changed_page = CONTEXTCON_PAGE.replace("Jan 17, 2027", "Jan 20, 2027") + "\nBonus prize $500"
    extraction = _extraction()
    extraction["phases"][1].update(quote="Jan 20, 2027", start_date="2027-01-20")
    extraction["facts"].append(
        {"topic": "prize", "text": "Bonus $500", "quote": "Bonus prize $500"}
    )
    after = build_version(extraction, changed_page, None)

    topics = changed_topics(before.details, before.phases, after.details, after.phases)

    assert topics == ["prize", "timeline"]
