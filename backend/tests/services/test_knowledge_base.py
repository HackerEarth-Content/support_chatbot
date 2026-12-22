"""Tests for the knowledge-base read model: recruiter scope and table of contents."""

from core.orm import (
    KnowledgeBaseArticle,
    KnowledgeBaseSection,
    KnowledgeBaseSectionEnrichment,
    KnowledgeBaseSnapshot,
)
from kb_pipeline.enrichment import section_content_hash
from services.knowledge_base import (
    build_recruiter_table_of_contents,
    is_for_recruiters,
    render_table_of_contents,
)


def test_is_for_recruiters_keeps_candidate_articles_and_excludes_community():
    assert is_for_recruiters("Assessments: Recruiters > Invites")
    assert is_for_recruiters("Frequently Asked Questions (FAQs) > General")
    assert is_for_recruiters("Frequently Asked Questions (FAQs) > Assessments: Candidates")
    assert not is_for_recruiters("Hackathons and Hiring Challenges")


def test_render_table_of_contents_groups_by_category_then_article():
    rows = [
        {
            "category_path": "A > B",
            "article_id": "1",
            "title": "Invite",
            "section_index": 0,
            "heading": "Overview",
            "summary": "Send invites by email.",
        },
        {
            "category_path": "A > B",
            "article_id": "1",
            "title": "Invite",
            "section_index": 1,
            "heading": "Resend",
        },
        {
            "category_path": None,
            "article_id": "2",
            "title": "Misc",
            "section_index": 0,
            "heading": "Overview",
        },
    ]

    assert render_table_of_contents(rows) == (
        "## A > B\n- Invite\n  - 1#0 Overview: Send invites by email.\n  - 1#1 Resend\n"
        "## Uncategorised\n- Misc\n  - 2#0 Overview"
    )


async def test_build_recruiter_table_of_contents_reads_active_snapshot_only(session_factory):
    async with session_factory() as session, session.begin():
        active = KnowledgeBaseSnapshot(
            content_hash="a", category_count=0, article_count=2, is_active=True
        )
        old = KnowledgeBaseSnapshot(content_hash="b", category_count=0, article_count=1)
        session.add_all([active, old])
        await session.flush()
        for snapshot, article_id, path in [
            (active, "1", "Assessments: Recruiters"),
            (active, "2", "Hackathons and Hiring Challenges"),
            (old, "3", "Assessments: Recruiters"),
        ]:
            session.add(
                KnowledgeBaseArticle(
                    snapshot_id=snapshot.id,
                    article_id=article_id,
                    category_path=path,
                    title=f"Article {article_id}",
                    url="u",
                    body_html="b",
                    source_updated_at="2026-12-10T00:00:00Z",
                )
            )
            await session.flush()
            session.add(
                KnowledgeBaseSection(
                    snapshot_id=snapshot.id,
                    article_id=article_id,
                    section_index=0,
                    heading="Overview",
                    body_markdown="b",
                )
            )

        session.add(
            KnowledgeBaseSectionEnrichment(
                content_hash=section_content_hash("Article 1", "Overview", "b"),
                summary="Explains article one.",
                example_questions=["what is one?"],
                model="m",
            )
        )

    async with session_factory() as session:
        table_of_contents = await build_recruiter_table_of_contents(session)

    assert table_of_contents == (
        "## Assessments: Recruiters\n- Article 1\n  - 1#0 Overview: Explains article one."
    )
