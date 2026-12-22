"""Server-sent event transport for chat turns, resumable for customers.

Pattern taken from HERA's streaming service: the reply runs as its own task, decoupled from
the HTTP request, and every event gets a sequence number sent as the SSE `id`.
- The producer publishes each event to an in-memory broadcast (live listeners on this replica)
  and, for customers only, to `turn_events` in small batches.
- A listener sends `Last-Event-ID` (or ?after=) to resume: from memory when the turn runs on
  this replica, otherwise from `turn_events`, woken by a Postgres NOTIFY sent with each batch
  (with a slow poll as a safety net).
- Customers' replies keep running if the connection drops, so the answer is still stored and
  can be resumed. Community replies are cancelled on disconnect: nothing to resume, and an
  abandoned request should not keep spending.
- A comment line every HEARTBEAT_SECONDS keeps proxies from closing a quiet stream.

Events: metadata {conversation_id, turn_id, resumable} first, then status / text / sources /
done from chat.run_turn, or error {message} if the turn fails unexpectedly.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import AsyncIterator, Iterator
from typing import Any
from uuid import UUID

import psycopg
import structlog
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.config import settings
from core.orm import Turn, TurnEvent, TurnOutcome, TurnStatus

logger = structlog.get_logger(__name__)

HEARTBEAT_SECONDS = 15
_FLUSH_EVERY_SECONDS = 0.3
_FLUSH_EVERY_EVENTS = 20
_POLL_SECONDS = 0.5  # only when the NOTIFY listener cannot connect
_FALLBACK_POLL_SECONDS = 2.0  # safety net while listening
_STALLED_SECONDS = 120  # a stored turn with no new events for this long is treated as lost
_KEEP_FINISHED_SECONDS = 60  # live broadcasts stay a little so a quick reconnect is served here
ERROR_MESSAGE = "Something went wrong. Please try again."


def format_event(seq: int, event: str, data: Any) -> str:
    return f"id: {seq}\nevent: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


_HEARTBEAT = ": keep-alive\n\n"


def _channel(turn_id: UUID) -> str:
    return f"turn_{turn_id.hex}"


async def _notify(session: AsyncSession, turn_id: UUID) -> None:
    """Wakes listeners on other replicas when the transaction commits."""
    await session.execute(text("SELECT pg_notify(:channel, '')"), {"channel": _channel(turn_id)})


class _Broadcast:
    def __init__(self) -> None:
        self.events: list[tuple[int, str, Any]] = []
        self.done = False
        self.task: asyncio.Task | None = None
        self._changed = asyncio.Condition()

    async def publish(self, event: str, data: Any) -> int:
        async with self._changed:
            seq = len(self.events) + 1
            self.events.append((seq, event, data))
            self._changed.notify_all()
        return seq

    async def finish(self) -> None:
        async with self._changed:
            self.done = True
            self._changed.notify_all()

    async def follow(self, after: int) -> AsyncIterator[str]:
        while True:
            async with self._changed:
                try:
                    await asyncio.wait_for(
                        self._changed.wait_for(
                            lambda seen=after: len(self.events) > seen or self.done
                        ),
                        HEARTBEAT_SECONDS,
                    )
                except TimeoutError:
                    yield _HEARTBEAT
                    continue
                new = self.events[after:]
                finished = self.done
            for seq, event, data in new:
                yield format_event(seq, event, data)
                after = seq
            if finished and len(self.events) <= after:
                return


_LIVE: dict[UUID, _Broadcast] = {}


def start_turn_stream(
    session_factory: async_sessionmaker[AsyncSession],
    turn_id: UUID,
    conversation_id: UUID,
    events: AsyncIterator[tuple[str, Any]],
    *,
    resumable: bool,
) -> _Broadcast:
    """Runs the turn in its own task and returns the broadcast to follow."""
    broadcast = _Broadcast()
    _LIVE[turn_id] = broadcast

    async def produce() -> None:
        pending: list[dict] = []
        started = last_flush = time.monotonic()
        first_text_ms: int | None = None
        final_status = TurnStatus.FAILED

        async def flush() -> None:
            nonlocal last_flush
            if pending:
                async with session_factory() as session, session.begin():
                    session.add_all(TurnEvent(**row) for row in pending)
                    await _notify(session, turn_id)
                pending.clear()
            last_flush = time.monotonic()

        async def emit(event: str, data: Any) -> None:
            nonlocal first_text_ms
            if event == "text" and first_text_ms is None:
                first_text_ms = round((time.monotonic() - started) * 1000)
            seq = await broadcast.publish(event, data)
            if resumable:
                pending.append({"turn_id": turn_id, "seq": seq, "event": event, "data": data})
                if (
                    event != "text"
                    or len(pending) >= _FLUSH_EVERY_EVENTS
                    or time.monotonic() - last_flush > _FLUSH_EVERY_SECONDS
                ):
                    await flush()

        try:
            await emit(
                "metadata",
                {
                    "conversation_id": str(conversation_id),
                    "turn_id": str(turn_id),
                    "resumable": resumable,
                },
            )
            async for event, data in events:
                await emit(event, data)
            final_status = TurnStatus.COMPLETED
        except asyncio.CancelledError:
            logger.info("turn_cancelled", turn_id=str(turn_id))
            raise
        except Exception:
            logger.exception("turn_failed", turn_id=str(turn_id))
            with contextlib.suppress(Exception):
                await emit("error", {"message": ERROR_MESSAGE})
        finally:
            try:
                await flush()
                async with session_factory() as session, session.begin():
                    await session.execute(
                        update(Turn)
                        .where(Turn.id == turn_id)
                        .values(
                            status=final_status,
                            finished_at=func.now(),
                            first_text_ms=first_text_ms,
                            total_ms=round((time.monotonic() - started) * 1000),
                            # a turn that crashed or was cut off never set its own outcome
                            outcome=func.coalesce(Turn.outcome, TurnOutcome.ERROR.value),
                        )
                    )
                    await _notify(session, turn_id)
            except Exception:
                logger.exception("turn_finish_not_recorded", turn_id=str(turn_id))
            await broadcast.finish()
            asyncio.get_running_loop().call_later(_KEEP_FINISHED_SECONDS, _LIVE.pop, turn_id, None)

    broadcast.task = asyncio.create_task(produce(), name=f"turn-{turn_id}")
    return broadcast


async def follow_turn(
    session_factory: async_sessionmaker[AsyncSession],
    turn_id: UUID,
    after: int = 0,
    *,
    cancel_on_disconnect: bool = False,
) -> AsyncIterator[str]:
    """SSE text for a turn from sequence `after` onwards; ends when the turn has finished."""
    broadcast = _LIVE.get(turn_id)
    if broadcast is None:
        async for chunk in _follow_stored(session_factory, turn_id, after):
            yield chunk
        return
    try:
        async for chunk in broadcast.follow(after):
            yield chunk
    finally:
        if cancel_on_disconnect and not broadcast.done and broadcast.task:
            broadcast.task.cancel()  # the listener left: stop spending on a reply nobody reads


async def _follow_stored(
    session_factory: async_sessionmaker[AsyncSession], turn_id: UUID, after: int
) -> AsyncIterator[str]:
    """Resume on a replica that is not running the turn: read the stored events, waking on
    each NOTIFY from the replica that runs it."""
    try:
        listener = await psycopg.AsyncConnection.connect(settings.DATABASE_URL, autocommit=True)
        await listener.execute(f'LISTEN "{_channel(turn_id)}"')  # hex of a UUID: safe to inline
    except psycopg.Error:
        logger.warning("turn_listener_unavailable", turn_id=str(turn_id))
        listener = None
    try:
        async for chunk in _read_stored(session_factory, turn_id, after, listener):
            yield chunk
    finally:
        if listener is not None:
            await listener.close()


async def _read_stored(
    session_factory: async_sessionmaker[AsyncSession],
    turn_id: UUID,
    after: int,
    listener: psycopg.AsyncConnection | None,
) -> AsyncIterator[str]:
    last_event = last_beat = time.monotonic()
    while True:
        async with session_factory() as session:
            status = await session.scalar(select(Turn.status).where(Turn.id == turn_id))
            rows = (
                await session.execute(
                    select(TurnEvent.seq, TurnEvent.event, TurnEvent.data)
                    .where(TurnEvent.turn_id == turn_id, TurnEvent.seq > after)
                    .order_by(TurnEvent.seq)
                )
            ).all()
        for seq, event, data in rows:
            yield format_event(seq, event, data)
            after = seq
        now = time.monotonic()
        if rows:
            last_event = now
        elif status != TurnStatus.RUNNING:
            return  # read after the status, so nothing published before it finished is missed
        elif now - last_event > _STALLED_SECONDS:
            yield format_event(after + 1, "error", {"message": ERROR_MESSAGE})
            return
        if now - last_beat > HEARTBEAT_SECONDS:
            yield _HEARTBEAT
            last_beat = now
        if listener is None:
            await asyncio.sleep(_POLL_SECONDS)
        else:
            async for _ in listener.notifies(timeout=_FALLBACK_POLL_SECONDS, stop_after=1):
                pass


def _running_tasks() -> list[asyncio.Task]:
    return [b.task for b in _LIVE.values() if b.task and not b.task.done()]


_admitting = 0  # requests between the cap check and their reply's registration


def running_count() -> int:
    """Replies running in this process."""
    return len(_running_tasks())


@contextlib.contextmanager
def admission(limit: int) -> Iterator[bool]:
    """Per-process cap on running replies. Holds a slot while the turn is set up, so requests
    arriving together cannot all pass the check before any of them registers its reply."""
    global _admitting
    if running_count() + _admitting >= limit:
        yield False
        return
    _admitting += 1
    try:
        yield True
    finally:
        _admitting -= 1


async def shutdown(drain_seconds: float) -> None:
    """On app shutdown: let running replies finish for up to `drain_seconds`, then cancel the
    rest so each records itself as failed."""
    tasks = _running_tasks()
    if tasks:
        logger.info("draining_turns", running=len(tasks))
        _, pending = await asyncio.wait(tasks, timeout=drain_seconds)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
