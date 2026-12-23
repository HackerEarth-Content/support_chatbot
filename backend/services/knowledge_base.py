"""Read access to the knowledge base the bot answers from: always the active snapshot."""

from __future__ import annotations

from itertools import groupby

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.orm import (
    KnowledgeBaseArticle,
    KnowledgeBaseSection,
    KnowledgeBaseSectionEnrichment,
    KnowledgeBaseSnapshot,
)
from kb_pipeline.enrichment import section_content_hash

_UNCATEGORISED = "Uncategorised"


async def get_active_snapshot_id(session: AsyncSession) -> int | None:
    return await session.scalar(
        select(KnowledgeBaseSnapshot.id).where(KnowledgeBaseSnapshot.is_active)
    )


def section_id(article_id: str, section_index: int) -> str:
    """The id the bot cites and the golden set is labelled with, e.g. "229974693294#1"."""
    return f"{article_id}#{section_index}"


def render_table_of_contents(rows: list[dict]) -> str:
    """Rows sorted by category path, title, section index -> compact text for the prompt.

    ## Assessments: Candidates > Taking a test
    - Test link problems
      - 2299#0 Overview: What to do when a test link does not open.
      - 2299#1 Expired links
    """
    lines = []
    for category_path, category_rows in groupby(rows, key=lambda row: row["category_path"]):
        lines.append(f"## {category_path or _UNCATEGORISED}")
        for (article_id, title), article_rows in groupby(
            category_rows, key=lambda row: (row["article_id"], row["title"])
        ):
            lines.append(f"- {title}")
            for row in article_rows:
                summary = f": {row['summary']}" if row.get("summary") else ""
                lines.append(
                    f"  - {section_id(article_id, row['section_index'])} {row['heading']}{summary}"
                )
    return "\n".join(lines)


async def load_sections(session: AsyncSession) -> list[dict]:
    """Sections of the active snapshot, in table-of-contents order,
    with their enrichment (summary, example_questions) when it exists."""
    result = await session.execute(
        select(
            KnowledgeBaseArticle.category_path,
            KnowledgeBaseArticle.article_id,
            KnowledgeBaseArticle.title,
            KnowledgeBaseArticle.url,
            KnowledgeBaseSection.section_index,
            KnowledgeBaseSection.heading,
            KnowledgeBaseSection.body_markdown,
        )
        .join(
            KnowledgeBaseSection,
            (KnowledgeBaseSection.snapshot_id == KnowledgeBaseArticle.snapshot_id)
            & (KnowledgeBaseSection.article_id == KnowledgeBaseArticle.article_id),
        )
        .join(KnowledgeBaseSnapshot, KnowledgeBaseSnapshot.id == KnowledgeBaseArticle.snapshot_id)
        .where(KnowledgeBaseSnapshot.is_active)
        .order_by(
            KnowledgeBaseArticle.category_path,
            KnowledgeBaseArticle.title,
            KnowledgeBaseArticle.article_id,
            KnowledgeBaseSection.section_index,
        )
    )
    sections = [dict(row) for row in result.mappings()]
    for section in sections:
        section["content_hash"] = section_content_hash(
            section["title"], section["heading"], section["body_markdown"]
        )
    enrichments = {
        enrichment.content_hash: enrichment
        for enrichment in await session.scalars(
            select(KnowledgeBaseSectionEnrichment).where(
                KnowledgeBaseSectionEnrichment.content_hash.in_(
                    [section["content_hash"] for section in sections]
                )
            )
        )
    }
    for section in sections:
        enrichment = enrichments.get(section["content_hash"])
        section["summary"] = enrichment.summary if enrichment else None
        section["example_questions"] = enrichment.example_questions if enrichment else []
    return sections


async def build_table_of_contents(session: AsyncSession) -> str:
    """The table of contents of the active snapshot."""
    return render_table_of_contents(await load_sections(session))
