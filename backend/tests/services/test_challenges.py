"""Tests for what the bot is told about events, at fixed clocks, on the real ContextCon data."""

from datetime import UTC, datetime

from challenge_pipeline.extraction import build_version
from services.challenges import (
    LiveChallenge,
    challenge_for_page,
    event_status,
    render_challenge,
    render_index,
)
from tests.challenge_pipeline.conftest import CONTEXTCON_EXTRACTION, CONTEXTCON_PAGE, LP_URL

OLD_KEY = "https://www.hackerearth.com/challenges/hackathon/contextcon-remember-everything"


def _contextcon(**overrides) -> LiveChallenge:
    built = build_version(CONTEXTCON_EXTRACTION, CONTEXTCON_PAGE, None)
    fields = {
        "id": 7,
        "title": built.details["title"],
        "organiser": built.details["organiser"],
        "url": LP_URL,
        "summary": built.details["summary"],
        "facts": built.details["facts"],
        "faqs": built.details["faqs"],
        "phases": built.phases,
        "last_checked_at": None,
        "urls": {LP_URL, OLD_KEY},
    }
    return LiveChallenge(**(fields | overrides))


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text)


def test_hours_before_the_deadline_it_is_given_in_both_zones_with_a_warning():
    now = _at("2027-01-17T10:00:00-08:00")  # 10 AM PT on the last day

    rendered = render_challenge(_contextcon(last_checked_at=now), now, "Asia/Kolkata")

    assert (
        "Submissions due [upcoming]: Sun 17 Jan 2027, 11:59 PM PST (America/Los_Angeles) = "
        "Mon 18 Jan 2027, 1:29 PM IST for the user, in 13 h 59 min"
    ) in rendered
    assert "Deadline soon: Submissions due is less than 24 hours away" in rendered
    assert 'status="ongoing"' in rendered


def test_after_the_deadline_judging_is_the_current_phase():
    now = _at("2027-01-19T12:00:00+00:00")

    status = event_status(_contextcon().phases, now)
    rendered = render_challenge(_contextcon(last_checked_at=now), now, None)

    assert status.current_phase.name == "Judging"
    assert "Submissions due [past]" in rendered
    assert "Judging [now]: 18 Jan to 24 Jan 2027" in rendered
    assert "Deadline soon" not in rendered


def test_a_month_stays_a_month_and_tbd_stays_unannounced():
    now = _at("2027-01-30T00:00:00+00:00")

    rendered = render_challenge(_contextcon(last_checked_at=now), now, None)

    assert "Final Demo Day [date not announced]: not announced yet" in rendered
    assert "Winners announced [upcoming]: February 2027 (month only: no day announced)" in rendered


def test_after_the_last_date_the_event_is_ended():
    now = _at("2027-03-05T00:00:00+00:00")

    rendered = render_challenge(_contextcon(last_checked_at=now), now, None)

    assert 'status="ended"' in rendered
    assert "This event has ended" in rendered


def test_old_data_is_flagged_so_the_bot_suggests_the_page():
    now = _at("2027-01-10T00:00:00+00:00")
    checked = _at("2027-01-09T00:00:00+00:00")

    rendered = render_challenge(_contextcon(last_checked_at=checked), now, None)

    assert "Last confirmed on the page 1 day 0 h ago" in rendered


def test_the_index_marks_the_page_the_user_is_on_and_asks_when_unclear():
    now = _at("2026-12-17T12:00:00+00:00")
    forge = _contextcon(id=8, title="FORGE 2027", organiser="Great Lakes", urls=set())

    index = render_index([_contextcon(), forge], now, page_challenge_id=7)

    assert "- id 7: ContextCon (Yugabyte) · ongoing · next: Submissions due in 31 days" in index
    assert "THE USER IS ON THIS EVENT'S PAGE" in index.split("- id 8")[0]
    assert "ask which event they mean" in index


def test_an_ended_event_is_listed_apart_from_the_running_ones():
    over = _contextcon(id=8, title="Old Hack", phases=[])
    index = render_index([_contextcon(), over], _at("2027-03-05T00:00:00+00:00"))

    current, ended = index.split("Already ended.")
    assert "ContextCon" in ended
    assert "Old Hack" in current  # no dates: it cannot be called over


def test_with_no_events_the_bot_is_told_never_to_guess():
    assert "never guess" in render_index([], datetime(2026, 12, 17, tzinfo=UTC))


def test_the_page_hint_matches_any_spelling_of_a_tracked_link():
    challenges = [_contextcon()]

    assert (
        challenge_for_page(challenges, "https://hackerearth.com/LP/challenges/contextcon/?x=1") == 7
    )
    assert challenge_for_page(challenges, "https://www.hackerearth.com/practice/") is None
    assert challenge_for_page(challenges, "https://evil.example/lp/challenges/contextcon") is None
    assert challenge_for_page(challenges, None) is None


def test_organiser_updates_are_given_to_the_bot_and_said_to_win_over_the_page():
    now = datetime.now(UTC)
    plain = render_challenge(_contextcon(last_checked_at=now), now, None)
    updated = render_challenge(
        _contextcon(last_checked_at=now, organiser_updates="Round 2 opens 20 January."), now, None
    )
    assert "Updates from HackerEarth support" not in plain
    assert "these are right:\nRound 2 opens 20 January." in updated
