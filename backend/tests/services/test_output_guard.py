"""Tests for the output stream filter."""

from services.output_guard import StreamFilter, is_allowed_url


def _run(deltas: list[str], canary: str = "cnry-test-0001") -> tuple[str, StreamFilter]:
    guard = StreamFilter(canary)
    shown = [guard.feed(delta) for delta in deltas]
    return "".join(shown) + guard.flush(), guard


def _chars(text: str) -> list[str]:
    return list(text)  # worst case: one character per delta


def test_allowed_links_pass_and_others_become_plain_text_even_when_split():
    text = (
        "See [Cancel invites](https://help.hackerearth.com/canceling-invites) or "
        "[this guide](https://evil.example/x?a=1), or https://evil.example/y. Done.\n"
    )

    shown, guard = _run(_chars(text))

    assert shown == (
        "See [Cancel invites](https://help.hackerearth.com/canceling-invites) or "
        "this guide, or [link removed]. Done.\n"
    )
    assert guard.flags == ["link_removed"]


def test_canary_split_across_deltas_stops_the_reply_before_it_is_shown():
    shown, guard = _run(["My rules start with cnry-te", "st-0001 and then", " more text"])

    assert "cnry" not in shown and shown == "My rules start with "
    assert guard.leaked and guard.flags == ["canary_leak"]


def test_personal_emails_and_secrets_are_replaced():
    shown, guard = _run(
        _chars("Mail support@hackerearth.com, not priya@gmail.com; key sk-ant-abc123def456ghi.")
    )

    assert shown == "Mail support@hackerearth.com, not <EMAIL>; key <REDACTED>."
    assert guard.flags == ["pii_removed", "secret_removed"]


def test_unclosed_bracket_is_released_at_the_end():
    shown, _ = _run(["Use [brackets for", " optional values"])

    assert shown == "Use [brackets for optional values"


def test_allowlist_matches_domain_not_substring():
    assert is_allowed_url("https://www.hackerearth.com/pricing")
    assert not is_allowed_url("https://hackerearth.com.evil.example/")
    assert not is_allowed_url("https://nothackerearth.com/")
