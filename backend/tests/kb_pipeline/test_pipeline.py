"""Tests for the KB sync: category paths, servable filter, mapping, rows and snapshot storage."""

from sqlalchemy import func, select

from core.orm import (
    KnowledgeBaseArticle,
    KnowledgeBaseSection,
    KnowledgeBaseSnapshot,
    SyncRunStatus,
)
from kb_pipeline import pipeline
from kb_pipeline.pipeline import (
    build_category_paths,
    build_snapshot_rows,
    is_servable,
    map_articles_to_categories,
    store_snapshot,
)

_LIVE_ARTICLE = {
    "state": "PUBLISHED",
    "archivedInDashboard": False,
    "accessType": "PUBLIC",
    "title": "Title",
    "url": "https://help.example.com/a",
    "body": "<p>Body</p>",
    "updatedAt": "2026-12-10T06:56:32.976Z",
}
_CATEGORIES = [
    {"id": "1", "name": "FAQs", "parentCategoryId": None, "position": 0},
    {"id": "2", "name": "General", "parentCategoryId": "1", "position": 1},
]


def _rows(article_count: int, body: str = "<p>Body</p>") -> tuple[list[dict], list[dict]]:
    articles = [_LIVE_ARTICLE | {"id": str(index), "body": body} for index in range(article_count)]
    return build_snapshot_rows(_CATEGORIES, articles, {})


def test_build_category_paths_nests_parents():
    assert build_category_paths(_CATEGORIES) == {"1": "FAQs", "2": "FAQs > General"}


def test_is_servable_requires_published_public_unarchived():
    assert is_servable(_LIVE_ARTICLE)
    assert not is_servable(_LIVE_ARTICLE | {"state": "DRAFT"})
    assert not is_servable(_LIVE_ARTICLE | {"archivedInDashboard": True})
    assert not is_servable(_LIVE_ARTICLE | {"accessType": "ACCESS_GROUP_MEMBERSHIP"})


async def test_map_articles_to_categories_lists_each_category():
    class FakeClient:
        def iter_articles(self, *, include_body, category_id):
            articles_by_category = {"1": [{"id": "a"}], "2": [{"id": "b"}, {"id": "c"}]}

            async def records():
                for article in articles_by_category[category_id]:
                    yield article

            return records()

    category_by_article = await map_articles_to_categories(FakeClient(), _CATEGORIES)

    assert category_by_article == {"a": "1", "b": "2", "c": "2"}


def test_build_snapshot_rows_keeps_servable_articles_with_category_path():
    articles = [
        _LIVE_ARTICLE | {"id": "c"},
        _LIVE_ARTICLE | {"id": "b", "state": "DRAFT"},
        _LIVE_ARTICLE | {"id": "a"},
    ]

    category_rows, article_rows = build_snapshot_rows(_CATEGORIES, articles, {"a": "2"})

    assert [row["path"] for row in category_rows] == ["FAQs", "FAQs > General"]
    assert [row["article_id"] for row in article_rows] == ["a", "c"]
    assert article_rows[0]["category_path"] == "FAQs > General"
    assert article_rows[1]["category_id"] is None


async def test_store_snapshot_activates_then_skips_unchanged_content(session_factory):
    category_rows, article_rows = _rows(3)

    first = await store_snapshot(session_factory, category_rows, article_rows)
    second = await store_snapshot(session_factory, category_rows, article_rows)

    assert first["status"] == SyncRunStatus.ACTIVATED
    assert second == {"status": SyncRunStatus.UNCHANGED, "snapshot_id": first["snapshot_id"]}
    async with session_factory() as session:
        stored_articles = await session.scalar(
            select(func.count()).where(KnowledgeBaseArticle.snapshot_id == first["snapshot_id"])
        )
        stored_sections = await session.scalar(
            select(func.count()).where(KnowledgeBaseSection.snapshot_id == first["snapshot_id"])
        )
    assert stored_articles == 3
    assert stored_sections == 3  # one Overview section per test article


async def test_store_snapshot_rejects_large_drop_unless_allowed(session_factory):
    original = await store_snapshot(session_factory, *_rows(4))

    rejected = await store_snapshot(session_factory, *_rows(2))
    forced = await store_snapshot(session_factory, *_rows(2), allow_large_drop=True)

    assert rejected["status"] == SyncRunStatus.REJECTED
    assert rejected["snapshot_id"] == original["snapshot_id"]
    assert forced["status"] == SyncRunStatus.ACTIVATED
    async with session_factory() as session:
        active_ids = (
            await session.scalars(
                select(KnowledgeBaseSnapshot.id).where(KnowledgeBaseSnapshot.is_active)
            )
        ).all()
    assert active_ids == [forced["snapshot_id"]]


async def test_store_snapshot_prunes_old_inactive_snapshots(session_factory, monkeypatch):
    monkeypatch.setattr(pipeline, "_INACTIVE_SNAPSHOTS_TO_KEEP", 1)

    for version in range(3):
        await store_snapshot(session_factory, *_rows(2, body=f"<p>v{version}</p>"))

    async with session_factory() as session:
        remaining = await session.scalar(select(func.count(KnowledgeBaseSnapshot.id)))
    assert remaining == 2  # the active one plus one kept for rollback


async def test_rollback_serves_the_old_snapshot_and_holds_until_resumed(session_factory):
    from services import ops

    old = await store_snapshot(session_factory, *_rows(4))
    bad = await store_snapshot(session_factory, *_rows(4, body="<p>Wrong</p>"))
    async with session_factory() as session, session.begin():
        assert await ops.rollback_to(session, old["snapshot_id"])

    held = await store_snapshot(session_factory, *_rows(4, body="<p>Wrong</p>"))
    assert held == {
        "status": "rejected",
        "snapshot_id": old["snapshot_id"],
        "reason": "activation_paused",
    }
    async with session_factory() as session, session.begin():
        await ops.set_kb_activation_paused(session, False)
    resumed = await store_snapshot(session_factory, *_rows(4, body="<p>Fixed</p>"))
    assert resumed["status"] == "activated" and resumed["snapshot_id"] > bad["snapshot_id"]
