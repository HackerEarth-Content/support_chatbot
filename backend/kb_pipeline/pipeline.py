"""Sync the HubSpot help centre into Postgres as versioned snapshots the bot answers from.

Only published, public, unarchived articles are stored: drafts and access-group articles must
never reach the bot. A run writes a new snapshot only when the servable content changed, and
activates it in the same transaction, so readers always see exactly one complete snapshot.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import datetime

import structlog
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.orm import (
    KnowledgeBaseArticle,
    KnowledgeBaseCategory,
    KnowledgeBaseSection,
    KnowledgeBaseSnapshot,
    ServiceModeSetting,
    SyncRun,
    SyncRunStatus,
)
from kb_pipeline.audience import keep_candidate_content
from kb_pipeline.client import HubSpotKnowledgeBaseClient
from kb_pipeline.sections import SECTION_FORMAT_VERSION, split_into_sections

logger = structlog.get_logger(__name__)

_JOB_NAME = "kb_sync"
_CATEGORY_SEPARATOR = " > "
# Far below HubSpot's private-app rate limit; 429 responses are retried by the client anyway.
_PARALLEL_CATEGORY_REQUESTS = 8
# A run that would remove more than this share of live articles (e.g. a portal setting
# unpublishing everything) is rejected and the current snapshot stays active.
_MAX_ARTICLE_DROP_RATIO = 0.25
# Inactive snapshots kept for rollback; older ones are deleted.
_INACTIVE_SNAPSHOTS_TO_KEEP = 30
# Any fixed bigint: serialises snapshot writes across processes and replicas.
_SNAPSHOT_WRITE_LOCK_KEY = 7_204_511
_MAX_ERROR_LENGTH = 2000

type SessionFactory = async_sessionmaker[AsyncSession]


def build_category_paths(categories: list[dict]) -> dict[str, str]:
    """{category_id: "Parent > Child"} for every category."""
    categories_by_id = {category["id"]: category for category in categories}

    def path_of(category: dict) -> str:
        parent = categories_by_id.get(category.get("parentCategoryId") or "")
        if parent is None:
            return category["name"]
        return f"{path_of(parent)}{_CATEGORY_SEPARATOR}{category['name']}"

    return {category_id: path_of(category) for category_id, category in categories_by_id.items()}


def is_servable(article: dict) -> bool:
    return (
        article["state"] == "PUBLISHED"
        and not article["archivedInDashboard"]
        and article["accessType"] == "PUBLIC"
    )


async def map_articles_to_categories(
    client: HubSpotKnowledgeBaseClient, categories: list[dict]
) -> dict[str, str]:
    """{article_id: category_id}, built by listing each category's articles in parallel."""
    request_slots = asyncio.Semaphore(_PARALLEL_CATEGORY_REQUESTS)

    async def article_ids_in(category: dict) -> list[str]:
        async with request_slots:
            articles = client.iter_articles(include_body=False, category_id=category["id"])
            return [article["id"] async for article in articles]

    article_ids_per_category = await asyncio.gather(
        *(article_ids_in(category) for category in categories)
    )
    return {
        article_id: category["id"]
        for category, article_ids in zip(categories, article_ids_per_category, strict=True)
        for article_id in article_ids
    }


def build_snapshot_rows(
    categories: list[dict], articles: list[dict], category_by_article: dict[str, str]
) -> tuple[list[dict], list[dict]]:
    """Category rows and servable-article rows, sorted so the content hash is deterministic."""
    category_paths = build_category_paths(categories)
    category_rows = [
        {
            "category_id": category["id"],
            "name": category["name"],
            "description": category.get("description") or None,
            "parent_category_id": category.get("parentCategoryId"),
            "path": category_paths[category["id"]],
            "position": category["position"],
        }
        for category in sorted(categories, key=lambda category: category["id"])
    ]
    article_rows = []
    for article in sorted(articles, key=lambda article: article["id"]):
        if not is_servable(article):
            continue
        category_id = category_by_article.get(article["id"])
        article_rows.append(
            {
                "article_id": article["id"],
                "category_id": category_id,
                "category_path": category_paths.get(category_id),
                "title": article["title"],
                "subtitle": article.get("subtitle") or None,
                "meta_description": article.get("metaDescription") or None,
                "url": article["url"],
                "body_html": article["body"],
                "source_updated_at": datetime.fromisoformat(article["updatedAt"]),
            }
        )
    return category_rows, article_rows


def content_hash(category_rows: list[dict], article_rows: list[dict]) -> str:
    # The section format version is hashed too, so a parser change re-sections every article.
    canonical = json.dumps(
        [SECTION_FORMAT_VERSION, category_rows, article_rows], sort_keys=True, default=str
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


async def store_snapshot(
    session_factory: SessionFactory,
    category_rows: list[dict],
    article_rows: list[dict],
    *,
    allow_large_drop: bool = False,
) -> dict:
    """Activate the rows as a new snapshot unless unchanged or rejected. Returns the outcome."""
    snapshot_hash = content_hash(category_rows, article_rows)
    async with session_factory() as session, session.begin():
        await session.execute(select(func.pg_advisory_xact_lock(_SNAPSHOT_WRITE_LOCK_KEY)))
        active = await session.scalar(
            select(KnowledgeBaseSnapshot).where(KnowledgeBaseSnapshot.is_active)
        )
        if active is not None and active.content_hash == snapshot_hash:
            return {"status": SyncRunStatus.UNCHANGED, "snapshot_id": active.id}
        controls = await session.get(ServiceModeSetting, 1)
        if active is not None and controls is not None and controls.kb_activation_paused:
            # an admin rolled back; new content waits until they resume activation
            return {
                "status": SyncRunStatus.REJECTED,
                "snapshot_id": active.id,
                "reason": "activation_paused",
            }
        minimum_articles = (active.article_count if active else 0) * (1 - _MAX_ARTICLE_DROP_RATIO)
        if not allow_large_drop and len(article_rows) < minimum_articles:
            return {
                "status": SyncRunStatus.REJECTED,
                "snapshot_id": active.id,
                "active_article_count": active.article_count,
            }

        await session.execute(
            update(KnowledgeBaseSnapshot)
            .where(KnowledgeBaseSnapshot.is_active)
            .values(is_active=False)
        )
        snapshot = KnowledgeBaseSnapshot(
            content_hash=snapshot_hash,
            category_count=len(category_rows),
            article_count=len(article_rows),
            is_active=True,
        )
        session.add(snapshot)
        await session.flush()
        snapshot_key = {"snapshot_id": snapshot.id}
        if category_rows:
            await session.execute(
                insert(KnowledgeBaseCategory), [row | snapshot_key for row in category_rows]
            )
        if article_rows:
            await session.execute(
                insert(KnowledgeBaseArticle), [row | snapshot_key for row in article_rows]
            )
            section_rows = [
                section | snapshot_key | {"article_id": row["article_id"]}
                for row in article_rows
                for section in split_into_sections(row["body_html"])
            ]
            if section_rows:
                await session.execute(insert(KnowledgeBaseSection), section_rows)

        newest_inactive_ids = (
            select(KnowledgeBaseSnapshot.id)
            .where(~KnowledgeBaseSnapshot.is_active)
            .order_by(KnowledgeBaseSnapshot.id.desc())
            .limit(_INACTIVE_SNAPSHOTS_TO_KEEP)
        )
        pruned = await session.execute(
            delete(KnowledgeBaseSnapshot).where(
                ~KnowledgeBaseSnapshot.is_active,
                KnowledgeBaseSnapshot.id.not_in(newest_inactive_ids.scalar_subquery()),
            )
        )
        return {
            "status": SyncRunStatus.ACTIVATED,
            "snapshot_id": snapshot.id,
            "snapshots_pruned": pruned.rowcount,
        }


async def run_sync(session_factory: SessionFactory, *, allow_large_drop: bool = False) -> dict:
    """Pull the help centre from HubSpot and store it. Every run is recorded in sync_runs."""
    async with session_factory() as session, session.begin():
        sync_run = SyncRun(job_name=_JOB_NAME, status=SyncRunStatus.RUNNING)
        session.add(sync_run)
    try:
        async with HubSpotKnowledgeBaseClient() as client:
            categories = await client.list_categories()
            category_by_article = await map_articles_to_categories(client, categories)
            articles = [article async for article in client.iter_articles(include_body=True)]
        category_rows, article_rows = build_snapshot_rows(categories, articles, category_by_article)
        servable = len(article_rows)
        # The candidate bot stores only articles written for candidates (kb_pipeline/audience.py).
        category_rows, article_rows, audience = keep_candidate_content(category_rows, article_rows)
        if audience["unreviewed_categories"]:
            logger.warning(
                "kb_sync_unreviewed_categories", categories=audience["unreviewed_categories"]
            )
        outcome = await store_snapshot(
            session_factory, category_rows, article_rows, allow_large_drop=allow_large_drop
        )
    except Exception as error:
        await _finish_run(
            session_factory, sync_run.id, SyncRunStatus.FAILED, {}, repr(error)[:_MAX_ERROR_LENGTH]
        )
        raise

    stats = outcome | {
        "categories": len(category_rows),
        "articles_seen": len(articles),
        "articles_servable": servable,
        **audience,
        "articles_without_category": sum(row["category_id"] is None for row in article_rows),
    }
    await _finish_run(session_factory, sync_run.id, outcome["status"], stats)
    return stats


async def _finish_run(
    session_factory: SessionFactory,
    sync_run_id: int,
    status: SyncRunStatus,
    stats: dict,
    error: str | None = None,
) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(
            update(SyncRun)
            .where(SyncRun.id == sync_run_id)
            .values(status=status, finished_at=func.now(), stats=stats, error=error)
        )
