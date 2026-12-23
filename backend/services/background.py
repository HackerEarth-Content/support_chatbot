"""Slow work (model calls, HubSpot, page fetches) outlives the request that asked for it: a route
answers within its time budget, with the result if it is ready, else 202 {"job_id"} to poll.

A job that answers 202 gets a row in `jobs`, which its result is written to, so any replica can
serve the poll. Work that finishes in time costs no database write.

shortcut: the work itself runs in this process, so a crash loses it (the poll says to try again
once it is stale) and `key` only joins requests on the same replica; use a worker queue if work
must survive a restart.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Hashable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import structlog
from fastapi import HTTPException, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert

from core.database import db_manager
from core.orm import Job

logger = structlog.get_logger(__name__)

_WAIT_SECONDS = 0.15  # inside the 250 ms budget, with room for the checks before it
_STALE = timedelta(minutes=15)  # as long as a client keeps polling

_jobs: dict[str, tuple[str, Hashable, asyncio.Task]] = {}  # job id -> owner, key, task
_saving: dict[str, asyncio.Task] = {}  # job id -> the task writing its result


async def run(owner: str, work: Callable[[], Awaitable[Any]], key: Hashable = None) -> Any:
    """Starts `work`, or joins the unfinished job with the same key, and waits briefly."""
    job_id = next(
        (
            job_id
            for job_id, (job_owner, job_key, task) in _jobs.items()
            if key is not None and job_owner == owner and job_key == key and not task.done()
        ),
        None,
    )
    if job_id is None:
        job_id = uuid4().hex
        task = asyncio.create_task(work(), name=f"job-{job_id}")
        task.add_done_callback(lambda done: _finished(job_id, done))
        _jobs[job_id] = (owner, key, task)
    task = _jobs[job_id][2]
    done, _ = await asyncio.wait({task}, timeout=_WAIT_SECONDS)
    if done:
        return task.result()
    async with db_manager.session_factory() as session, session.begin():
        await session.execute(insert(Job).values(id=job_id, owner=owner).on_conflict_do_nothing())
    if job_id not in _saving:
        _saving[job_id] = asyncio.create_task(_save(job_id, task), name=f"save-{job_id}")
        _saving[job_id].add_done_callback(lambda _: _saving.pop(job_id, None))
    return _pending(job_id)


async def poll(owner: str, job_id: str) -> Any:
    """The job's result (or the error it raised); 202 while it still runs."""
    async with db_manager.session_factory() as session:
        job = await session.get(Job, job_id)
    if job is None or job.owner != owner:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found, please try again")
    if job.status_code is not None:
        return JSONResponse(job.body, job.status_code, headers=job.headers)
    if job.created_at < datetime.now(UTC) - _STALE:  # its process died
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found, please try again")
    return _pending(job_id)


def _pending(job_id: str) -> JSONResponse:
    return JSONResponse({"job_id": job_id}, status.HTTP_202_ACCEPTED)


async def _save(job_id: str, task: asyncio.Task) -> None:
    await asyncio.wait({task})
    headers = None
    if task.cancelled():
        code = status.HTTP_503_SERVICE_UNAVAILABLE
        body: Any = {"detail": "Interrupted, please try again"}
    elif isinstance(error := task.exception(), HTTPException):
        code, body, headers = error.status_code, {"detail": error.detail}, error.headers
    elif error is not None:
        logger.error("job_failed", job_id=job_id, exc_info=error)
        code, body = status.HTTP_500_INTERNAL_SERVER_ERROR, {"detail": "Something went wrong"}
    elif isinstance(result := task.result(), JSONResponse):
        code, body = result.status_code, json.loads(result.body)
    else:
        code, body = status.HTTP_200_OK, jsonable_encoder(result)
    async with db_manager.session_factory() as session, session.begin():
        await session.execute(
            update(Job).where(Job.id == job_id).values(status_code=code, body=body, headers=headers)
        )


def _finished(job_id: str, task: asyncio.Task) -> None:
    if not task.cancelled():
        task.exception()  # read, so an uncollected failure isn't reported as never retrieved
    _jobs.pop(job_id, None)


def spawn(work: Callable[[], Awaitable[Any]]) -> None:
    """Starts `work` that nothing waits for; shutdown still lets it finish."""
    job_id = uuid4().hex
    task = asyncio.create_task(work(), name=f"job-{job_id}")
    task.add_done_callback(lambda done: _finished(job_id, done))
    _jobs[job_id] = ("", None, task)


async def shutdown(drain_seconds: float) -> None:
    tasks = [task for _, _, task in _jobs.values() if not task.done()]
    if tasks:
        _, pending = await asyncio.wait(tasks, timeout=drain_seconds)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
    await asyncio.gather(*_saving.values(), return_exceptions=True)
