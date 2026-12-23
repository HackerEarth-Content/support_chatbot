"""Slow work answers 202 with a job to poll; fast work answers at once."""

import asyncio

import pytest
from fastapi import HTTPException

from core.timing import SlowRequestMiddleware
from services import background


async def test_fast_work_answers_at_once_and_errors_come_through():
    async def work():
        return "done"

    async def broken():
        raise HTTPException(409, "busy")

    assert await background.run("admin", work) == "done"
    with pytest.raises(HTTPException):
        await background.run("admin", broken)


async def test_slow_work_is_polled_by_its_owner_and_not_started_twice(monkeypatch):
    monkeypatch.setattr(background, "_WAIT_SECONDS", 0.01)
    started, release = [], asyncio.Event()

    async def work():
        started.append(1)
        await release.wait()
        return "done"

    first = await background.run("admin", work, key="feed")
    again = await background.run("admin", work, key="feed")
    assert (first.status_code, again.body, len(started)) == (202, first.body, 1)

    job_id = next(iter(background._jobs))
    with pytest.raises(HTTPException) as someone_else:
        await background.poll("another-conversation", job_id)
    assert someone_else.value.status_code == 404

    release.set()
    await asyncio.sleep(0)
    assert await background.poll("admin", job_id) == "done"
    with pytest.raises(HTTPException):  # handed over once
        await background.poll("admin", job_id)


async def test_a_response_over_budget_is_logged_by_route_template(capsys):
    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})

    async def send(message):
        pass

    scope = {"type": "http", "method": "GET", "path": "/v1/conversations/secret-id"}
    await SlowRequestMiddleware(app, budget_ms=-1)(scope, None, send)

    out = capsys.readouterr().out
    assert "slow_request" in out and "secret-id" not in out
