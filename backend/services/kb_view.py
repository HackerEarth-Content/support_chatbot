"""The knowledge base as the chat agent uses it: sections by id, table of contents and BM25 index,
built once per active snapshot and shared by all requests in the process.

A KB sync activates a new snapshot; the next request sees the new id and rebuilds (~0.1 s).
Blocked articles (blocked_articles, set by an admin) are left out of everything the bot can
see; a change to the blocklist rebuilds the view on the next request.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.orm import BlockedArticle
from services.knowledge_base import (
    get_active_snapshot_id,
    load_recruiter_sections,
    render_table_of_contents,
    section_id,
)
from services.retrieval import Bm25Index


@dataclass(frozen=True)
class KnowledgeBaseView:
    snapshot_id: int
    sections: dict[str, dict]  # section id -> row from load_recruiter_sections
    table_of_contents: str
    bm25: Bm25Index
    blocked: frozenset[str] = frozenset()


_lock = asyncio.Lock()
_current: KnowledgeBaseView | None = None


def build_view(
    snapshot_id: int, rows: list[dict], blocked: frozenset[str] = frozenset()
) -> KnowledgeBaseView:
    rows = [row for row in rows if str(row["article_id"]) not in blocked]
    return KnowledgeBaseView(
        snapshot_id=snapshot_id,
        sections={section_id(row["article_id"], row["section_index"]): row for row in rows},
        table_of_contents=render_table_of_contents(rows),
        bm25=Bm25Index(rows),
        blocked=blocked,
    )


async def get_knowledge_base_view(session: AsyncSession) -> KnowledgeBaseView | None:
    """The view of the active snapshot, or None when no snapshot is active yet."""
    global _current
    snapshot_id = await get_active_snapshot_id(session)
    if snapshot_id is None:
        return None
    blocked = frozenset(await session.scalars(select(BlockedArticle.article_id)))
    if _current is not None and (_current.snapshot_id, _current.blocked) == (snapshot_id, blocked):
        return _current
    async with _lock:
        if _current is None or (_current.snapshot_id, _current.blocked) != (snapshot_id, blocked):
            rows = await load_recruiter_sections(session)
            _current = build_view(snapshot_id, rows, blocked)
    return _current
