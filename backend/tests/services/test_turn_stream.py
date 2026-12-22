"""Tests for the resumable SSE transport."""

import asyncio
import json

from sqlalchemy import select

from core.orm import Channel, Conversation, Persona, Turn, TurnEvent
from services import turn_stream
from services.turn_stream import follow_turn, start_turn_stream


async def _turn(session_factory) -> Turn:
    async with session_factory() as session, session.begin():
        conversation = Conversation(
            persona=Persona.RECRUITER,
            channel=Channel.PLATFORM,
            tenant_id="acme",
            user_hash="f" * 64,
            prompt_version="test",
        )
        session.add(conversation)
        await session.flush()
        turn = Turn(conversation_id=conversation.id, user_hash="f" * 64)
        session.add(turn)
        await session.flush()
    return turn


def _parse(chunks: list[str]) -> list[tuple[int, str, object]]:
    events = []
    for chunk in chunks:
        if chunk.startswith(":"):
            continue
        lines = dict(line.split(": ", 1) for line in chunk.strip().split("\n"))
        events.append((int(lines["id"]), lines["event"], json.loads(lines["data"])))
    return events


async def _events(*pairs, fail=False):
    for event, data in pairs:
        yield event, data
    if fail:
        raise RuntimeError("boom")


async def _collect(stream):
    return [chunk async for chunk in stream]


async def test_live_stream_and_resume_from_memory_and_from_the_database(session_factory):
    turn = await _turn(session_factory)
    pairs = [("text", {"delta": "Hello "}), ("text", {"delta": "there."}), ("done", {"flags": []})]
    broadcast = start_turn_stream(
        session_factory, turn.id, turn.conversation_id, _events(*pairs), resumable=True
    )

    live = _parse(await _collect(follow_turn(session_factory, turn.id)))
    await broadcast.task
    resumed = _parse(await _collect(follow_turn(session_factory, turn.id, after=2)))
    turn_stream._LIVE.pop(turn.id)  # as if reconnecting to another replica
    from_db = _parse(await _collect(follow_turn(session_factory, turn.id, after=2)))

    assert [e for _, e, _ in live] == ["metadata", "text", "text", "done"]
    assert [s for s, _, _ in live] == [1, 2, 3, 4]
    assert live[0][2]["resumable"] is True
    assert resumed == live[2:] == from_db
    async with session_factory() as session:
        stored = await session.get(Turn, turn.id)
    assert stored.status == "completed" and stored.finished_at is not None


async def test_community_turn_is_not_stored_and_stops_when_the_listener_leaves(session_factory):
    turn = await _turn(session_factory)
    gate = asyncio.Event()

    async def slow_events():
        yield "text", {"delta": "Hi"}
        await gate.wait()  # never released: the reply is still being written
        yield "done", {}

    broadcast = start_turn_stream(
        session_factory, turn.id, turn.conversation_id, slow_events(), resumable=False
    )
    listener = follow_turn(session_factory, turn.id, cancel_on_disconnect=True)
    first = await anext(listener)
    await anext(listener)
    await listener.aclose()  # the client disconnected
    await asyncio.gather(broadcast.task, return_exceptions=True)

    assert '"resumable": false' in first
    assert broadcast.task.cancelled()
    async with session_factory() as session:
        stored = await session.get(Turn, turn.id)
        events = (
            await session.scalars(select(TurnEvent).where(TurnEvent.turn_id == turn.id))
        ).all()
    assert stored.status == "failed" and events == []


async def test_failure_ends_the_stream_with_an_error_event(session_factory):
    turn = await _turn(session_factory)
    start_turn_stream(
        session_factory,
        turn.id,
        turn.conversation_id,
        _events(("text", {"delta": "partial"}), fail=True),
        resumable=True,
    )

    events = _parse(await _collect(follow_turn(session_factory, turn.id)))

    assert events[-1][1:] == ("error", {"message": turn_stream.ERROR_MESSAGE})


async def test_shutdown_lets_a_quick_reply_finish_and_cancels_a_slow_one(session_factory):
    # not resumable: the test session is one shared connection, so no concurrent event writes
    async def slow(seconds):
        await asyncio.sleep(seconds)
        yield "done", {}

    quick_turn, slow_turn = await _turn(session_factory), await _turn(session_factory)
    quick = start_turn_stream(
        session_factory, quick_turn.id, quick_turn.conversation_id, slow(0.05), resumable=False
    )
    stuck = start_turn_stream(
        session_factory, slow_turn.id, slow_turn.conversation_id, slow(60), resumable=False
    )
    assert turn_stream.running_count() == 2

    await turn_stream.shutdown(drain_seconds=0.5)

    assert [e[1] for e in quick.events] == ["metadata", "done"]  # finished, not cut off
    assert stuck.task.cancelled()
    assert turn_stream.running_count() == 0


def test_admission_counts_requests_still_being_set_up():
    with (
        turn_stream.admission(2) as first,
        turn_stream.admission(2) as second,
        turn_stream.admission(2) as third,
    ):
        assert (first, second, third) == (True, True, False)
    with turn_stream.admission(2) as after_release:
        assert after_release


async def test_finished_turn_records_timings_and_a_crash_records_error(session_factory):
    turn = await _turn(session_factory)
    broadcast = start_turn_stream(
        session_factory,
        turn.id,
        turn.conversation_id,
        _events(("text", {"delta": "Hi"}), fail=True),
        resumable=False,
    )
    await broadcast.task

    async with session_factory() as session:
        row = await session.get(Turn, turn.id)
    assert row.outcome == "error" and row.status == "failed"
    assert row.first_text_ms is not None and row.total_ms >= row.first_text_ms
