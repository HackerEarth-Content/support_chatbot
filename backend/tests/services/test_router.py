"""Tests for the table-of-contents router: id validation, caching and refusals."""

from types import SimpleNamespace

from services.router import TableOfContentsRouter


class _FakeMessages:
    def __init__(self, text: str, stop_reason: str = "end_turn") -> None:
        self.requests: list[dict] = []
        self._response = SimpleNamespace(
            stop_reason=stop_reason,
            content=[SimpleNamespace(type="text", text=text)],
            usage=SimpleNamespace(model_dump=lambda: {"input_tokens": 10, "output_tokens": 5}),
        )

    async def create(self, **request):
        self.requests.append(request)
        return self._response


def _router(
    text: str, stop_reason: str = "end_turn"
) -> tuple[TableOfContentsRouter, _FakeMessages]:
    messages = _FakeMessages(text, stop_reason)
    client = SimpleNamespace(messages=messages)
    return TableOfContentsRouter(
        client,
        "claude-haiku-5-5",
        "## A\n- T: 1#0 Overview",
        {sid: f"Article > {sid}" for sid in ("1#0", "2#0", "3#0", "4#0")},
    ), messages


async def test_route_drops_invented_and_duplicate_ids_and_caps_at_three():
    router, messages = _router('{"section_ids": ["9#9", "1#0", "1#0", "2#0", "3#0", "4#0"]}')

    assert await router.route("How do I invite candidates?") == ["1#0", "2#0", "3#0"]
    assert router.invalid_ids_dropped == 1
    system = messages.requests[0]["system"]
    assert system[-1]["cache_control"] == {"type": "ephemeral"}
    assert "1#0 Overview" in system[-1]["text"]


async def test_route_returns_nothing_on_refusal():
    router, _ = _router("", stop_reason="refusal")

    assert await router.route("anything") == []
    assert router.refusals == 1


async def test_route_appends_known_hints_after_the_question():
    router, messages = _router('{"section_ids": ["2#0"]}')

    await router.route("Cancel an invite", hint_section_ids=["2#0", "99#0"])

    content = messages.requests[0]["messages"][0]["content"]
    assert content.startswith("Cancel an invite\n\n<keyword_search_results>\n2#0 Article > 2#0\n")
    assert "99#0" not in content


async def test_route_without_hints_sends_the_question_unchanged():
    router, messages = _router('{"section_ids": []}')

    await router.route("Cancel an invite")

    assert messages.requests[0]["messages"][0]["content"] == "Cancel an invite"
