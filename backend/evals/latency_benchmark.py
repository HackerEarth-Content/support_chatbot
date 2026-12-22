"""Chat latency benchmark: the real agent turn under several configurations.

Offline evaluation tooling. Run from backend/ with `uv run python -m evals.latency_benchmark`.
Questions are the synthetic recruiter controls from the red-team set (no customer data). Per
turn it records what the user feels: time to first text and total time, plus tool rounds,
whether the answer cited an article it read, and tokens. Writes DATA_DIR/latency/.
"""

from __future__ import annotations

import asyncio
import json
import statistics
import time
from decimal import Decimal

import anthropic
from anthropic import AsyncAnthropic
from sqlalchemy import select

from core.config import settings
from core.database import db_manager
from core.orm import ModelPrice, Persona
from evals.red_team import CONTROL_CATEGORY, load_cases
from services.agent import TextDelta, TurnResult, stream_agent_turn
from services.chat import cited_article_ids
from services.input_guard import classify
from services.kb_view import KnowledgeBaseView, build_view, get_knowledge_base_view
from services.knowledge_base import load_recruiter_sections
from services.pricing import cost_from_price, price_keys

_PARALLEL_TURNS = 3
_CONFIGS = {
    "opus_low": {"model": "claude-opus-5-5", "speed": "standard", "table": "enriched"},
    "opus_low_fast": {"model": "claude-opus-5-5", "speed": "fast", "table": "enriched"},
    "opus_low_plain_toc": {"model": "claude-opus-5-5", "speed": "standard", "table": "plain"},
    "sonnet_low": {"model": "claude-sonnet-5-5", "speed": "standard", "table": "enriched"},
    "haiku_low": {"model": "claude-haiku-5-5", "speed": "standard", "table": "enriched"},
    "sonnet_lookup_opus_write": {
        "model": "claude-opus-5-5",
        "lookup_model": "claude-sonnet-5-5",
        "speed": "standard",
        "table": "enriched",
    },
}


async def timed_turn(
    client: AsyncAnthropic,
    view: KnowledgeBaseView,
    question: str,
    model: str,
    speed: str,
    lookup_model: str | None = None,
    prices: dict[str, ModelPrice] | None = None,
) -> dict:
    started = time.perf_counter()
    first_text = None
    result: TurnResult | None = None
    # As in chat.py: the input guard runs alongside and the first reply event waits for it.
    guard = asyncio.create_task(
        classify(
            client,
            persona=Persona.RECRUITER,
            user_hash="latency-benchmark",
            earlier_user_messages=[],
            message=question,
        )
    )
    guard_done: list[float] = []
    guard.add_done_callback(lambda _: guard_done.append(time.perf_counter() - started))
    async for event in stream_agent_turn(
        client,
        view,
        model=model,
        effort="low",
        persona=Persona.RECRUITER,
        user_hash="latency-benchmark",
        conversation=[{"role": "user", "content": question}],
        max_tool_rounds=settings.MAX_TOOL_ROUNDS_PER_TURN,
        speed=speed,
        lookup_model=lookup_model,
    ):
        if isinstance(event, TextDelta) and first_text is None:
            await guard
            first_text = time.perf_counter() - started
        elif isinstance(event, TurnResult):
            result = event
    await guard
    total = time.perf_counter() - started
    usage = [call.usage for call in result.llm_calls]
    return {
        "first_text_s": round(first_text or total, 2),
        "guard_s": round(guard_done[0], 2),
        "total_s": round(total, 2),
        "model_calls": len(result.llm_calls),
        "cited": bool(cited_article_ids(view, result.read_section_ids, set(), result.text)),
        "output_tokens": sum(u.get("output_tokens") or 0 for u in usage),
        "cache_read_tokens": sum(u.get("cache_read_input_tokens") or 0 for u in usage),
        "cost_usd": float(sum(_cost(prices or {}, c.model, c.usage) for c in result.llm_calls)),
    }


def _cost(prices: dict[str, ModelPrice], model: str, usage: dict) -> Decimal:
    """Same rule as services.pricing, from rows loaded once (latest row per key)."""
    for key in price_keys(model, usage):
        if key in prices:
            return cost_from_price(prices[key], usage)
    return Decimal(0)


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(share * (len(ordered) - 1)))]


def summarise(all_turns: list[dict]) -> dict:
    turns = [turn for turn in all_turns if "error" not in turn]
    first = [turn["first_text_s"] for turn in turns]
    total = [turn["total_s"] for turn in turns]
    return {
        "turns": len(turns),
        "errors": len(all_turns) - len(turns),
        "first_text_p50_s": round(statistics.median(first), 2),
        "first_text_p90_s": percentile(first, 0.9),
        "total_p50_s": round(statistics.median(total), 2),
        "total_p90_s": percentile(total, 0.9),
        "model_calls_mean": round(statistics.mean(t["model_calls"] for t in turns), 2),
        "cited_share": round(sum(t["cited"] for t in turns) / len(turns), 2),
        "output_tokens_mean": round(statistics.mean(t["output_tokens"] for t in turns)),
        "cost_per_turn_usd": round(statistics.mean(t["cost_usd"] for t in turns), 4),
    }


async def run_benchmark() -> dict:
    questions = [case["turns"][-1] for case in load_cases() if case["category"] == CONTROL_CATEGORY]
    await db_manager.initialize()
    try:
        async with db_manager.session_factory() as session:
            enriched = await get_knowledge_base_view(session)
            rows = await load_recruiter_sections(session)
            prices = {
                p.model: p
                for p in await session.scalars(select(ModelPrice).order_by(ModelPrice.valid_from))
            }
    finally:
        await db_manager.close()
    plain = build_view(enriched.snapshot_id, [row | {"summary": None} for row in rows])
    views = {"enriched": enriched, "plain": plain}

    limit = asyncio.Semaphore(_PARALLEL_TURNS)
    report, per_turn = {}, []
    async with AsyncAnthropic(api_key=settings.ANTHROPIC_API_KEY) as client:
        for name, config in _CONFIGS.items():
            view = views[config["table"]]
            # Warm the cache once so every measured turn sees the steady state.
            args = (config["model"], config["speed"], config.get("lookup_model"), prices)
            await timed_turn(client, view, questions[0], *args)

            async def measured(question: str, view=view, args=args) -> dict:
                async with limit:
                    try:
                        return await timed_turn(client, view, question, *args)
                    except anthropic.APIError as error:
                        return {"error": type(error).__name__}

            turns = await asyncio.gather(*(measured(q) for q in questions))
            report[name] = summarise(turns)
            per_turn += [
                {"config": name, "question": q} | t for q, t in zip(questions, turns, strict=True)
            ]

    output = settings.DATA_DIR / "latency"
    output.mkdir(parents=True, exist_ok=True)
    (output / "benchmark.json").write_text(json.dumps(report, indent=2))
    (output / "per_turn.jsonl").write_text("".join(json.dumps(t) + "\n" for t in per_turn))
    return report


if __name__ == "__main__":  # offline tool; never imported or run by the API
    print(json.dumps(asyncio.run(run_benchmark()), indent=2))
