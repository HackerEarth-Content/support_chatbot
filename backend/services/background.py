"""Slow work (model calls, HubSpot, page fetches) outlives the request that asked for it: a route
answers within its time budget, with the result if it is ready, else 202 {"job_id"} to poll.

shortcut: jobs live in this process, so with several replicas a poll can reach one that doesn't
have the job (404) and a restart drops it (tickets are row-locked, so a retry never doubles
one); move to a jobs table when the API runs on more than one replica.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Hashable
from typing import Any
from uuid import uuid4

from fastapi import HTTPException, status
from fastapi.responses import JSONResponse

_WAIT_SECONDS = 0.15  # inside the 250 ms budget, with room for the checks before it
_KEEP_SECONDS = 300

_jobs: dict[str, tuple[str, Hashable, asyncio.Task]] = {}  # job id -> owner, key, task


async def run(owner: str, work: Callable[[], Awaitable[Any]], key: Hashable = None) -> Any:
    """Starts `work`, or joins the unfinished job with the same key, and waits briefly."""
    job_id = next(
        (
            job_id
            for job_id, (job_owner, job_key, _) in _jobs.items()
            if key is not None and job_owner == owner and job_key == key
        ),
        None,
    )
    if job_id is None:
        job_id = uuid4().hex
        task = asyncio.create_task(work(), name=f"job-{job_id}")
        task.add_done_callback(lambda done: _finished(job_id, done))
        _jobs[job_id] = (owner, key, task)
    return await _collect(job_id, _jobs[job_id][2], _WAIT_SECONDS)


async def poll(owner: str, job_id: str) -> Any:
    """The job's result (or the error it raised) once; 202 while it still runs."""
    job = _jobs.get(job_id)
    if job is None or job[0] != owner:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found, please try again")
    return await _collect(job_id, job[2], 0)


async def _collect(job_id: str, task: asyncio.Task, wait: float) -> Any:
    done, _ = await asyncio.wait({task}, timeout=wait)
    if not done:
        return JSONResponse({"job_id": job_id}, status.HTTP_202_ACCEPTED)
    _jobs.pop(job_id, None)
    return task.result()


def _finished(job_id: str, task: asyncio.Task) -> None:
    if not task.cancelled():
        task.exception()  # read, so an uncollected failure isn't reported as never retrieved
    asyncio.get_running_loop().call_later(_KEEP_SECONDS, _jobs.pop, job_id, None)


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
