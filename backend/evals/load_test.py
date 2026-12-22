"""Load test for the chat API: many users at once, each opening a conversation and streaming one
reply. Reports status codes, time to first text and total time.

Offline tooling. Run from backend/ against a running API whose CHAT_JWT_SECRET you pass in the
environment (tokens are minted here, as the widget's backend would):

    CHAT_JWT_SECRET=... uv run python -m evals.load_test --base-url http://127.0.0.1:8000 \
        --users 40 --community-share 0.88

Each reply is a real Claude turn, so a run costs about $0.03 per user. Rate limits apply per
user, so every simulated user gets its own id. Gate C: run at 2x the expected peak concurrency.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import random
import statistics
import time
import uuid
from collections import Counter

import httpx
import jwt

_QUESTIONS = (
    "How do I cancel a test invite?",
    "My test link says expired, what should I do?",
    "How do I add a teammate to my account?",
    "Where can I see a candidate's test report?",
    "Can I extend the test duration for one candidate?",
    "My webcam is not detected during the test, what can I do?",
    "How does proctoring work?",
    "When will the hackathon results be announced?",
)


def _token(secret: str, community: bool) -> str:
    claims = {
        "sub": f"load-test-{uuid.uuid4()}",
        "persona": "community" if community else "recruiter",
        "channel": "community_page" if community else "platform",
        "exp": int(time.time()) + 3600,
    }
    if not community:
        claims["tenant_id"] = "load-test"
    return jwt.encode(claims, secret, algorithm="HS256")


async def _one_user(client: httpx.AsyncClient, token: str, start: asyncio.Event) -> dict:
    headers = {"Authorization": f"Bearer {token}"}
    await start.wait()
    began = time.perf_counter()
    created = await client.post("/v1/conversations", headers=headers)
    if created.status_code != 201:
        return {"status": created.status_code, "stage": "create"}
    conversation_id = created.json()["id"]
    first_text = None
    events: Counter[str] = Counter()
    async with client.stream(
        "POST",
        f"/v1/conversations/{conversation_id}/messages",
        headers=headers,
        json={"text": random.choice(_QUESTIONS)},
    ) as response:
        if response.status_code != 200:
            return {"status": response.status_code, "stage": "message"}
        async for line in response.aiter_lines():
            if line.startswith("event: "):
                event = line.removeprefix("event: ")
                events[event] += 1
                if event == "text" and first_text is None:
                    first_text = time.perf_counter() - began
    return {
        "status": 200,
        "first_text_s": first_text,
        "total_s": time.perf_counter() - began,
        "error_event": events["error"] > 0,
        "done": events["done"] > 0,
    }


def _percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(share * (len(ordered) - 1)))]


async def run(base_url: str, users: int, community_share: float) -> dict:
    secret = os.environ["CHAT_JWT_SECRET"]
    start = asyncio.Event()
    limits = httpx.Limits(max_connections=users + 10)
    async with httpx.AsyncClient(base_url=base_url, timeout=180, limits=limits) as client:
        tasks = [
            asyncio.create_task(
                _one_user(client, _token(secret, random.random() < community_share), start)
            )
            for _ in range(users)
        ]
        start.set()  # all users begin at the same moment
        results = await asyncio.gather(*tasks, return_exceptions=True)
    finished = [r for r in results if isinstance(r, dict) and r["status"] == 200]
    first = [r["first_text_s"] for r in finished if r["first_text_s"] is not None]
    totals = [r["total_s"] for r in finished]
    return {
        "users": users,
        "status_codes": dict(
            Counter(r["status"] if isinstance(r, dict) else type(r).__name__ for r in results)
        ),
        "completed_with_done": sum(r["done"] for r in finished),
        "error_events": sum(r["error_event"] for r in finished),
        "first_text_p50_s": round(statistics.median(first), 2) if first else None,
        "first_text_p90_s": round(_percentile(first, 0.9), 2) if first else None,
        "total_p50_s": round(statistics.median(totals), 2) if totals else None,
        "total_p90_s": round(_percentile(totals, 0.9), 2) if totals else None,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--users", type=int, default=20)
    parser.add_argument("--community-share", type=float, default=0.88)
    arguments = parser.parse_args()
    print(asyncio.run(run(arguments.base_url, arguments.users, arguments.community_share)))
