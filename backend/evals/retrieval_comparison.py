"""Phase 0 retrieval comparison: score retrievers on the labelled recruiter golden set.

Offline evaluation tooling. Run from backend/ with `uv run python -m evals.retrieval_comparison`.
Gate A: Recall@3 >= 90%. Recall@k here is the share of questions with at least one expected item
in the top k. Questions labelled with sections are scored on sections; questions labelled only
with articles (agent-reply labels) are scored on the article of each retrieved section.

Systems: BM25; the Claude table-of-contents router on Haiku 5.5 and Sonnet 5.5; and the same
routers given BM25's top hits as hints. (Router first, BM25 filling empty slots added nothing
on 2026-12-14 and was dropped.) Router calls send redacted golden-set questions to the
Anthropic API.
"""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from collections.abc import Awaitable, Callable

from anthropic import AsyncAnthropic

from core.config import settings
from core.database import db_manager
from evals.golden_set import write_jsonl
from services.knowledge_base import load_recruiter_sections, render_table_of_contents, section_id
from services.retrieval import Bm25Index
from services.router import TableOfContentsRouter

_GOLDEN_SET_PATH = settings.DATA_DIR / "golden_set" / "recruiter_questions.jsonl"
_REPORT_PATH = settings.DATA_DIR / "retrieval" / "comparison.json"
_CUTOFFS = (1, 3)
_GATE_A_RECALL_AT_3 = 0.90

_ROUTER_MODELS = ("claude-haiku-5-5", "claude-sonnet-5-5")  # pick by Recall@3
_PARALLEL_ROUTER_CALLS = 4
_BM25_HINTS = 10  # BM25 finds the right article in its top 10 for ~40% of agent-labelled questions

Retriever = Callable[[str], Awaitable[list[str]]]  # question text -> section ids, best first


def is_labelled(question: dict) -> bool:
    return bool(question.get("expected_section_ids") or question.get("expected_article_ids"))


def hit_at(question: dict, retrieved_section_ids: list[str], cutoff: int) -> bool:
    top = retrieved_section_ids[:cutoff]
    if expected_sections := question.get("expected_section_ids"):
        return any(section in expected_sections for section in top)
    return any(section.partition("#")[0] in question["expected_article_ids"] for section in top)


def score(questions: list[dict], retrieved: list[list[str]], valid_ids: set[str]) -> dict:
    """Recall@k overall and Recall@3 per category, plus the share of retrieved ids not in the KB."""
    by_category: dict[str, list[bool]] = defaultdict(list)
    for question, section_ids in zip(questions, retrieved, strict=True):
        by_category[question["category"]].append(hit_at(question, section_ids, 3))
    all_ids = [section for section_ids in retrieved for section in section_ids]
    return {
        **{
            f"recall_at_{cutoff}": round(
                sum(map(hit_at, questions, retrieved, [cutoff] * len(questions))) / len(questions),
                3,
            )
            for cutoff in _CUTOFFS
        },
        "invalid_id_rate": round(
            sum(section not in valid_ids for section in all_ids) / max(len(all_ids), 1), 3
        ),
        "recall_at_3_by_category": {
            category: f"{sum(hits)}/{len(hits)}" for category, hits in sorted(by_category.items())
        },
    }


def usage_totals(usage: list[dict]) -> dict:
    keys = (
        "input_tokens",
        "cache_creation_input_tokens",
        "cache_read_input_tokens",
        "output_tokens",
    )
    return {key: sum(call.get(key) or 0 for call in usage) for key in keys}


def query_text(question: dict) -> str:
    return f"{question['subject']}\n{question['question']}"


def label_sets(questions: list[dict]) -> dict[str, list[dict]]:
    """Two article-level label sets, scored separately until a support agent confirms labels.

    agent_links: articles agents linked in replies; human-made but one answer per agent.
    claude_suggested: sections Claude Opus 5.5 proposed for covered questions, as articles;
    broader, but favours Claude routers. A change that helps on both is real.
    """
    return {
        "agent_links": [q for q in questions if q.get("expected_article_ids")],
        "claude_suggested": [
            q
            | {
                "expected_section_ids": [],
                "expected_article_ids": [
                    sid.partition("#")[0] for sid in q["suggested_section_ids"]
                ],
            }
            for q in questions
            if q.get("suggested_covered") and q.get("suggested_section_ids")
        ],
    }


async def compare_retrievers() -> dict:
    all_questions = [json.loads(line) for line in _GOLDEN_SET_PATH.read_text().splitlines()]
    sets = label_sets(all_questions)
    if not any(sets.values()):
        raise RuntimeError(
            "No labelled questions: run evals.agent_reply_labels and evals.label_suggestions first."
        )
    to_run = {q["ticket_id"]: q for questions in sets.values() for q in questions}

    await db_manager.initialize()
    try:
        async with db_manager.session_factory() as session:
            sections = await load_recruiter_sections(session)
    finally:
        await db_manager.close()
    section_labels = {
        section_id(row["article_id"], row["section_index"]): f"{row['title']} > {row['heading']}"
        for row in sections
    }
    bm25 = Bm25Index(sections)
    top_k = max(_CUTOFFS)

    async def bm25_search(text: str) -> list[str]:
        return bm25.search(text, top_k)

    client = AsyncAnthropic(api_key=settings.ANTHROPIC_API_KEY)
    table_of_contents = render_table_of_contents(sections)
    routers: dict[str, TableOfContentsRouter] = {}
    retrievers: dict[str, Retriever] = {"bm25": bm25_search}
    for model in _ROUTER_MODELS:
        plain = routers[f"router_{model}"] = TableOfContentsRouter(
            client, model, table_of_contents, section_labels
        )
        hinted = routers[f"hinted_{model}"] = TableOfContentsRouter(
            client, model, table_of_contents, section_labels
        )
        retrievers[f"router_{model}"] = plain.route
        retrievers[f"hinted_{model}"] = lambda text, router=hinted: router.route(
            text, bm25.search(text, _BM25_HINTS)
        )

    limit = asyncio.Semaphore(_PARALLEL_ROUTER_CALLS)

    async def run(retrieve: Retriever, text: str) -> list[str]:
        async with limit:
            return await retrieve(text)

    retrieved: dict[str, dict[str, list[str]]] = {}
    try:
        for name, retrieve in retrievers.items():
            results = await asyncio.gather(*(run(retrieve, query_text(q)) for q in to_run.values()))
            retrieved[name] = dict(zip(to_run, results, strict=True))
    finally:
        await client.close()

    valid_ids = set(section_labels)
    report = {
        "gate_a_recall_at_3": _GATE_A_RECALL_AT_3,
        "sections_indexed": len(sections),
        "label_sets": {
            set_name: {
                "questions": len(questions),
                "systems": {
                    name: score(questions, [results[q["ticket_id"]] for q in questions], valid_ids)
                    for name, results in retrieved.items()
                },
            }
            for set_name, questions in sets.items()
        },
        "routers": {
            name: {
                "empty_results": sum(not ids for ids in retrieved[name].values()),
                "invalid_ids_dropped": router.invalid_ids_dropped,
                "refusals": router.refusals,
                "usage_totals": usage_totals(router.usage),
            }
            for name, router in routers.items()
        },
    }
    _REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    _REPORT_PATH.write_text(json.dumps(report, indent=2))
    write_jsonl(
        _REPORT_PATH.with_name("per_question.jsonl"),
        [
            {"system": name, "ticket_id": ticket_id, "retrieved": ids}
            for name, results in retrieved.items()
            for ticket_id, ids in results.items()
        ],
    )
    return report


if __name__ == "__main__":  # offline tool; never imported or run by the API
    print(json.dumps(asyncio.run(compare_retrievers()), indent=2))
