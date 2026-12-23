"""Tests for section enrichment: content hashing, Claude output handling, incremental runs."""

import json
from types import SimpleNamespace

from sqlalchemy import select

from core.orm import (
    KnowledgeBaseArticle,
    KnowledgeBaseSection,
    KnowledgeBaseSectionEnrichment,
    KnowledgeBaseSnapshot,
)
from kb_pipeline.enrichment import (
    enrich_pending_sections,
    enrich_section,
    section_content_hash,
)


class _FakeClient:
    def __init__(self, payload: dict | None = None, fail_on: str | None = None) -> None:
        self.calls: list[str] = []
        self._payload = payload or {"summary": " Cancel invites. ", "example_questions": ["q"]}
        self._fail_on = fail_on
        self.messages = self

    async def create(self, **request):
        content = request["messages"][0]["content"]
        self.calls.append(content)
        if self._fail_on and self._fail_on in content:
            raise RuntimeError("API down")
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=json.dumps(self._payload))],
            model="claude-test",
            usage=SimpleNamespace(model_dump=lambda: {"input_tokens": 1, "output_tokens": 1}),
        )


def test_section_content_hash_changes_only_with_content():
    assert section_content_hash("T", "H", "body") == section_content_hash("T", "H", "body")
    assert section_content_hash("T", "H", "body") != section_content_hash("T", "H", "body!")


async def test_enrich_section_trims_and_caps_questions():
    client = _FakeClient({"summary": "  S.  ", "example_questions": [" a ", "", *"bcdefghij"]})

    enrichment = await enrich_section(
        client, {"category_path": None, "title": "T", "heading": "H", "body_markdown": "B"}
    )

    assert enrichment == {"summary": "S.", "example_questions": ["a", *"bcdefgh"]}
    assert client.calls[0].startswith("Category: Uncategorised\nArticle: T\nSection: H")


async def _store_snapshot_with_sections(session_factory, bodies: list[str]) -> None:
    async with session_factory() as session, session.begin():
        snapshot = KnowledgeBaseSnapshot(
            content_hash="x", category_count=0, article_count=1, is_active=True
        )
        session.add(snapshot)
        await session.flush()
        session.add(
            KnowledgeBaseArticle(
                snapshot_id=snapshot.id,
                article_id="1",
                category_path="Assessments: Recruiters",
                title="Invites",
                url="u",
                body_html="b",
                source_updated_at="2026-12-10T00:00:00Z",
            )
        )
        await session.flush()
        session.add_all(
            KnowledgeBaseSection(
                snapshot_id=snapshot.id,
                article_id="1",
                section_index=index,
                heading=f"H{index}",
                body_markdown=body,
            )
            for index, body in enumerate(bodies)
        )


async def test_enrich_pending_sections_skips_enriched_and_survives_failures(session_factory):
    await _store_snapshot_with_sections(session_factory, ["cancel", "resend", "broken"])

    first = await enrich_pending_sections(session_factory, _FakeClient(fail_on="broken"))
    second_client = _FakeClient()
    second = await enrich_pending_sections(session_factory, second_client)

    assert first == {"pending": 3, "enriched": 2, "declined": 0, "failed": 1}
    assert second == {"pending": 1, "enriched": 1, "declined": 0, "failed": 0}
    assert second_client.calls[0].endswith("broken")
    async with session_factory() as session:
        test_hashes = [
            section_content_hash("Invites", f"H{index}", body)
            for index, body in enumerate(["cancel", "resend", "broken"])
        ]
        stored = (
            await session.scalars(
                select(KnowledgeBaseSectionEnrichment).where(
                    KnowledgeBaseSectionEnrichment.content_hash.in_(test_hashes)
                )
            )
        ).all()
    assert [enrichment.summary for enrichment in stored] == ["Cancel invites."] * 3
