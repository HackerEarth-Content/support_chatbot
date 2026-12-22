"""Tests for the chat request models."""

import pytest

from api.chat_routes import MessageIn


@pytest.mark.parametrize("timezone", ["Asia/Kolkata", "America/Los_Angeles", "UTC"])
def test_message_keeps_a_known_timezone(timezone):
    assert MessageIn(text="hi", timezone=timezone).timezone == timezone


@pytest.mark.parametrize("timezone", ["Not/AZone", "America", "../../etc/passwd", "", None])
def test_message_drops_an_unknown_timezone_instead_of_failing(timezone):
    assert MessageIn(text="hi", timezone=timezone).timezone is None
