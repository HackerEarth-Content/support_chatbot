"""Section enrichment: Claude writes a one-line summary and example user
questions for each section. Summaries go into the router's table of contents; questions go into
the BM25 index, so both match how users phrase problems rather than how articles are titled.

Runs after each KB sync (core/scheduler.py). Enrichment is keyed by a hash of the section's
content, so only new or edited sections are sent to Claude, and a failure leaves the rest usable
(sections without enrichment fall back to title and heading).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time

import structlog
from anthropic import AsyncAnthropic
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from core.orm import (
    KnowledgeBaseArticle,
    KnowledgeBaseSection,
    KnowledgeBaseSectionEnrichment,
    KnowledgeBaseSnapshot,
    LlmCallPurpose,
)
from kb_pipeline.pipeline import SessionFactory
from services.pricing import record_call

logger = structlog.get_logger(__name__)

# Bump when the prompt or output changes: every section is then enriched again.
ENRICHMENT_VERSION = 1
ENRICHMENT_MODEL = "claude-opus-5-5"
_PARALLEL_CALLS = 4
_EXAMPLE_QUESTIONS = 8
_INSTRUCTIONS = f"""\
You prepare HackerEarth help-centre sections for a support search system.

For the section given, write:
- summary: one sentence, at most 25 words, saying what the section lets the reader do or learn.
  Be specific (name the feature, setting or problem); never start with "This section".
- example_questions: {_EXAMPLE_QUESTIONS} different questions real users would type that this
  section answers. The audience follows the category path: recruiters and hiring teams for
  recruiter categories, test takers for candidate categories. Mix how-to questions with problem
  reports ("candidate says the invite link expired"), short and long, formal and casual, using
  the words users use rather than the article's terms. Only questions this section answers."""
_OUTPUT_FORMAT = {
    "type": "json_schema",
    "schema": {
        "type": "object",
        "properties": {
            "summary": {"type": "string"},
            "example_questions": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["summary", "example_questions"],
        "additionalProperties": False,
    },
}


def section_content_hash(title: str, heading: str, body_markdown: str) -> str:
    canonical = json.dumps([ENRICHMENT_VERSION, title, heading, body_markdown])
    return hashlib.sha256(canonical.encode()).hexdigest()


async def enrich_section(
    client: AsyncAnthropic, section: dict, calls: list | None = None
) -> dict | None:
    """{"summary", "example_questions"}, or None if Claude declined."""
    started = time.monotonic()
    response = await client.messages.create(
        model=ENRICHMENT_MODEL,
        max_tokens=4096,
        system=_INSTRUCTIONS,
        messages=[
            {
                "role": "user",
                "content": (
                    f"Category: {section['category_path'] or 'Uncategorised'}\n"
                    f"Article: {section['title']}\n"
                    f"Section: {section['heading']}\n\n{section['body_markdown']}"
                ),
            }
        ],
        output_config={"effort": "low", "format": _OUTPUT_FORMAT},
    )
    if calls is not None:
        calls.append((response, started))  # the caller records the cost
    if response.stop_reason == "refusal":
        return None
    text = next(block.text for block in response.content if block.type == "text")
    enrichment = json.loads(text)
    return {
        "summary": enrichment["summary"].strip(),
        "example_questions": [q.strip() for q in enrichment["example_questions"] if q.strip()][
            :_EXAMPLE_QUESTIONS
        ],
    }


async def _pending_sections(session_factory: SessionFactory) -> list[dict]:
    """Sections of the active snapshot with no enrichment for their current content."""
    async with session_factory() as session:
        result = await session.execute(
            select(
                KnowledgeBaseArticle.category_path,
                KnowledgeBaseArticle.title,
                KnowledgeBaseSection.heading,
                KnowledgeBaseSection.body_markdown,
            )
            .join(
                KnowledgeBaseSection,
                (KnowledgeBaseSection.snapshot_id == KnowledgeBaseArticle.snapshot_id)
                & (KnowledgeBaseSection.article_id == KnowledgeBaseArticle.article_id),
            )
            .join(KnowledgeBaseSnapshot)
            .where(KnowledgeBaseSnapshot.is_active)
        )
        sections = {}
        for row in result.mappings():
            content_hash = section_content_hash(row["title"], row["heading"], row["body_markdown"])
            sections[content_hash] = dict(row) | {"content_hash": content_hash}
        enriched = set(
            await session.scalars(
                select(KnowledgeBaseSectionEnrichment.content_hash).where(
                    KnowledgeBaseSectionEnrichment.content_hash.in_(sections)
                )
            )
        )
    return [section for content_hash, section in sections.items() if content_hash not in enriched]


async def enrich_pending_sections(
    session_factory: SessionFactory,
    client: AsyncAnthropic,
    parallel_calls: int = _PARALLEL_CALLS,
) -> dict:
    """Enrich every section of the active snapshot that lacks it.

    Claude calls run in parallel; results are written one at a time as they arrive, so an
    interrupted run keeps everything finished so far.
    """
    pending = await _pending_sections(session_factory)
    limit = asyncio.Semaphore(parallel_calls)
    outcomes = {"enriched": 0, "declined": 0, "failed": 0}

    calls: list = []

    async def record() -> None:  # here, not in the parallel calls: one write at a time
        while calls:
            response, started = calls.pop()
            await record_call(
                session_factory, response, LlmCallPurpose.ENRICHMENT, "help-article", started
            )

    async def enrich(section: dict) -> tuple[dict, dict | None]:
        async with limit:
            return section, await enrich_section(client, section, calls)

    for finished in asyncio.as_completed([enrich(section) for section in pending]):
        try:
            section, enrichment = await finished
        except Exception:
            logger.exception("section_enrichment_failed")
            outcomes["failed"] += 1
            continue
        finally:
            await record()
        if enrichment is None:
            outcomes["declined"] += 1
            continue
        async with session_factory() as session, session.begin():
            await session.execute(
                insert(KnowledgeBaseSectionEnrichment)
                .values(content_hash=section["content_hash"], model=ENRICHMENT_MODEL, **enrichment)
                .on_conflict_do_nothing()  # another replica enriched it first
            )
        outcomes["enriched"] += 1
    return {"pending": len(pending), **outcomes}
