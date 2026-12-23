"""Tests for the agent turn loop with a scripted fake of the streaming Messages API."""

import re
from datetime import UTC, datetime
from types import SimpleNamespace

from services.agent import (
    NO_ANSWER_REPLY,
    REFUSAL_REPLY,
    TextDelta,
    TurnResult,
    build_answer_system,
    build_system,
    conversation_messages,
    current_time_block,
    stream_agent_turn,
)
from services.chat import WITHHELD_INTRO
from services.kb_view import build_view
from tests.challenge_pipeline.conftest import LP_URL

_ROWS = [
    {
        "category_path": "Assessments: Recruiters > Invites",
        "article_id": "11",
        "title": "Cancel invites",
        "url": "https://help.hackerearth.com/canceling-invites",
        "section_index": 0,
        "heading": "Overview",
        "body_markdown": "1. Open the test. 2. Click Cancel invite.",
        "summary": "Cancel invites you sent.",
        "example_questions": ["how do I cancel an invite"],
    }
]


def _message(content, stop_reason="end_turn"):
    return SimpleNamespace(
        model="claude-opus-5-5",
        usage=SimpleNamespace(model_dump=lambda: {"input_tokens": 100, "output_tokens": 10}),
        stop_reason=stop_reason,
        stop_details=SimpleNamespace(category="cyber") if stop_reason == "refusal" else None,
        content=content,
    )


def _tool_use(name, arguments, block_id="t1"):
    return SimpleNamespace(type="tool_use", name=name, input=arguments, id=block_id)


class _Stream:
    def __init__(self, texts, message):
        self._texts, self._message = texts, message

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __aiter__(self):
        return self._events()

    async def _events(self):
        for text in self._texts:
            yield SimpleNamespace(type="text", text=text)

    async def get_final_message(self):
        return self._message


class _FakeClient:
    """Replays one (texts, message) script per model call and records each request."""

    def __init__(self, script):
        self.requests, self._script = [], list(script)
        self.beta = SimpleNamespace(messages=self)

    def stream(self, **request):
        self.requests.append({**request, "messages": list(request["messages"])})
        return _Stream(*self._script.pop(0))


async def _run(client, max_tool_rounds=4):
    events = [
        event
        async for event in stream_agent_turn(
            client,
            build_view(1, _ROWS),
            model="claude-opus-5-5",
            effort="low",
            user_hash="h",
            conversation=[{"role": "user", "content": "How do I cancel an invite?"}],
            max_tool_rounds=max_tool_rounds,
        )
    ]
    return [e.text for e in events if isinstance(e, TextDelta)], events[-1]


async def test_turn_reads_sections_then_streams_the_answer():
    client = _FakeClient(
        [
            (
                [],
                _message(
                    [_tool_use("read_sections", {"section_ids": ["11#0", "99#9"]})], "tool_use"
                ),
            ),
            (["Open the test ", "and cancel."], _message([])),
        ]
    )

    deltas, result = await _run(client)

    assert deltas == ["Open the test ", "and cancel."]
    assert isinstance(result, TurnResult)
    assert result.read_section_ids == ["11#0"]
    assert [call.tool_calls[0].succeeded for call in result.llm_calls[:1]] == [True]
    tool_result = client.requests[1]["messages"][-1]["content"][0]
    assert "canceling-invites" in tool_result["content"]
    assert "Unknown section ids (not in the help centre): 99#9" in tool_result["content"]
    system = client.requests[0]["system"]
    assert system[1]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
    assert "11#0 Overview: Cancel invites you sent." in system[1]["text"]
    assert client.requests[0]["fallbacks"] == "default"
    assert client.requests[0]["timeout"] == 60.0  # a stalled stream must not hang the chat


async def test_refusal_returns_the_fixed_reply():
    client = _FakeClient([([], _message([], "refusal"))])

    deltas, result = await _run(client)

    assert deltas == [REFUSAL_REPLY]
    assert result.refused and result.llm_calls[0].refusal_category == "cyber"


def test_conversation_messages_merges_same_role_and_starts_with_user():
    stored = [("assistant", "hi"), ("user", "a"), ("user", "b"), ("assistant", "c"), ("user", "d")]

    assert conversation_messages(stored) == [
        {"role": "user", "content": "a\n\nb"},
        {"role": "assistant", "content": "c"},
        {"role": "user", "content": "d"},
    ]


async def test_fallbacks_only_for_supported_models_and_speed_passed_through():
    async def run(model, speed):
        client = _FakeClient([(["ok"], _message([]))])
        async for _ in stream_agent_turn(
            client,
            build_view(1, _ROWS),
            model=model,
            effort="low",
            user_hash="h",
            conversation=[{"role": "user", "content": "hi"}],
            max_tool_rounds=1,
            speed=speed,
        ):
            pass
        return client.requests[0]

    haiku = await run("claude-haiku-5-5", "standard")
    opus_fast = await run("claude-opus-5-5", "fast")

    assert "fallbacks" not in haiku and "speed" not in haiku
    assert opus_fast["fallbacks"] == "default" and opus_fast["speed"] == "fast"


async def test_tool_rounds_are_capped_then_the_reply_is_written_without_tools():
    looping = ([], _message([_tool_use("search_kb", {"query": ""})], "tool_use"))
    client = _FakeClient([looping, (["Sorry, ", "not covered."], _message([]))])

    deltas, result = await _run(client, max_tool_rounds=1)

    assert result.llm_calls[0].tool_calls[0].error == "query must be a non-empty string"
    assert len(client.requests) == 2 and "tools" not in client.requests[1]
    assert deltas == ["Sorry, ", "not covered."]


async def test_answer_tool_hands_off_to_a_streamed_reply_from_the_sections_read():
    reads = [_tool_use("read_sections", {"section_ids": ["11#0"]}, "t1")]
    client = _FakeClient(
        [
            (["Let me check. "], _message(reads, "tool_use")),
            ([], _message([_tool_use("answer", {}, "t2")], "tool_use")),
            (["Open the test ", "and cancel."], _message([])),
        ]
    )

    deltas, result = await _run(client)

    assert deltas == ["Open the test ", "and cancel."]  # working notes are never shown
    writing = client.requests[2]
    assert "tools" not in writing and isinstance(writing["system"], str)
    sections, question = writing["messages"][-1]["content"]
    assert "Cancel invites" in sections["text"] and question["text"] == "How do I cancel an invite?"
    assert result.read_section_ids == ["11#0"] and len(result.llm_calls) == 3


async def test_lookup_and_writing_can_use_different_models_and_fast_mode_only_on_opus():
    client = _FakeClient(
        [
            ([], _message([_tool_use("answer", {}, "t1")], "tool_use")),
            (["Done."], _message([])),
        ]
    )
    async for _ in stream_agent_turn(
        client,
        build_view(1, _ROWS),
        model="claude-opus-5-5",
        lookup_model="claude-sonnet-5-5",
        effort="low",
        user_hash="h",
        conversation=[{"role": "user", "content": "hi"}],
        max_tool_rounds=2,
        speed="fast",
    ):
        pass

    lookup, writing = client.requests
    assert lookup["model"] == "claude-sonnet-5-5" and "speed" not in lookup
    assert writing["model"] == "claude-opus-5-5" and writing["speed"] == "fast"


def test_current_time_is_given_in_the_users_zone_and_utc():
    block = current_time_block(datetime(2027, 1, 17, 16, 45, tzinfo=UTC), "Asia/Kolkata")

    assert "Sun 17 Jan 2027, 22:15 IST (Asia/Kolkata), which is Sun 17 Jan 2027, 16:45 UTC" in block


def test_current_time_follows_daylight_saving():
    before_switch = current_time_block(
        datetime(2026, 3, 8, 9, 0, tzinfo=UTC), "America/Los_Angeles"
    )
    after_switch = current_time_block(
        datetime(2026, 3, 8, 11, 0, tzinfo=UTC), "America/Los_Angeles"
    )

    assert "01:00 PST" in before_switch
    assert "04:00 PDT" in after_switch


def test_current_time_without_a_zone_says_the_zone_is_unknown():
    block = current_time_block(datetime(2027, 1, 17, 16, 45, tzinfo=UTC), None)

    assert "Sun 17 Jan 2027, 16:45 UTC" in block
    assert "time zone is unknown" in block


def test_current_time_reaches_both_prompts_and_keeps_the_cached_prefix_stable():
    view = build_view(1, _ROWS)
    morning = current_time_block(datetime(2027, 1, 17, 6, 0, tzinfo=UTC), "Asia/Kolkata")
    evening = current_time_block(datetime(2027, 1, 17, 18, 0, tzinfo=UTC), "Asia/Kolkata")

    morning_system = build_system(view, current_time=morning)
    evening_system = build_system(view, current_time=evening)

    # Everything up to the cache breakpoint must not change with the clock.
    assert morning_system[:2] == evening_system[:2]
    assert morning in morning_system[-1]["text"]
    assert morning in build_answer_system(current_time=morning)


async def test_an_event_read_in_the_lookup_reaches_the_answer_step():
    from tests.services.test_challenges import _contextcon

    client = _FakeClient(
        [
            ([], _message([_tool_use("read_challenge", {"challenge_id": 99})], "tool_use")),
            ([], _message([_tool_use("read_challenge", {"challenge_id": 7}, "t2")], "tool_use")),
            ([], _message([_tool_use("answer", {"covered": True}, "t3")], "tool_use")),
            (["Submissions close on 17 Jan."], _message([])),
        ]
    )

    events = [
        event
        async for event in stream_agent_turn(
            client,
            build_view(1, _ROWS),
            model="claude-opus-5-5",
            effort="low",
            user_hash="h",
            conversation=[{"role": "user", "content": "When is the deadline?"}],
            max_tool_rounds=4,
            now=datetime(2027, 1, 10, tzinfo=UTC),
            challenges=[_contextcon()],
            page_challenge_id=7,
        )
    ]

    result = events[-1]
    assert result.read_challenge_ids == [7]
    assert "Submissions due [upcoming]" in result.challenge_text
    unknown = client.requests[1]["messages"][-1]["content"][0]
    assert unknown["is_error"] and "No live event with id 99" in unknown["content"]
    assert "THE USER IS ON THIS EVENT'S PAGE" in client.requests[0]["system"][-1]["text"]
    answer_context = client.requests[-1]["messages"][-1]["content"][0]["text"]
    assert "<challenges>" in answer_context and LP_URL in answer_context


def test_support_policies_reach_both_prompts():
    from services.agent import SUPPORT_POLICIES

    lookup = build_system(build_view(1, _ROWS))
    answer = build_answer_system()

    assert "contacts shortlisted candidates" in SUPPORT_POLICIES
    assert SUPPORT_POLICIES in lookup[0]["text"]  # in the cached instructions, not per turn
    assert SUPPORT_POLICIES in answer


def test_fixed_replies_never_tell_candidates_an_article_is_missing():
    for reply in (NO_ANSWER_REPLY, WITHHELD_INTRO):
        assert "support ticket" in reply
        assert not re.search(r"(?i)help[- ]cent|couldn't find|doesn't cover", reply)
