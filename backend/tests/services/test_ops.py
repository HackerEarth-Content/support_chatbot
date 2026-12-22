"""Pinned notices reach the prompt; blocked articles leave the bot's view."""

from datetime import UTC, datetime, timedelta

import pytest

from core.orm import BlockedArticle, Persona, PinnedNotice
from services import kb_view, ops
from services.agent import build_answer_system, build_system
from services.kb_view import build_view
from tests.services.test_agent import _ROWS as AGENT_ROWS

_ROWS = [
    *AGENT_ROWS,
    {**AGENT_ROWS[0], "article_id": "12", "title": "Old pricing", "url": "https://h.co/old"},
]


def test_blocked_articles_are_left_out_of_the_view():
    view = build_view(1, _ROWS, blocked=frozenset({"12"}))
    assert {row["article_id"] for row in view.sections.values()} == {"11"}
    assert "Old pricing" not in view.table_of_contents


async def test_blocking_rebuilds_the_cached_view(session_factory):
    async with session_factory() as session, session.begin():
        view = await kb_view.get_knowledge_base_view(session)
        if view is None:  # no snapshot loaded in this database
            return
        article_id = next(iter(view.sections.values()))["article_id"]
        session.add(BlockedArticle(article_id=article_id, reason="wrong", owner_email="a@b.co"))
        await session.flush()
        blocked_view = await kb_view.get_knowledge_base_view(session)
    assert article_id not in {row["article_id"] for row in blocked_view.sections.values()}


async def test_active_notices_for_the_audience_reach_both_prompts(session_factory):
    now = datetime.now(UTC)
    async with session_factory() as session, session.begin():
        session.add_all(
            [
                PinnedNotice(
                    body="Invites are delayed today.",
                    owner_email="ops@hackerearth.com",
                    expires_at=now + timedelta(hours=2),
                ),
                PinnedNotice(
                    body="Expired notice.",
                    owner_email="ops@hackerearth.com",
                    expires_at=now - timedelta(minutes=1),
                ),
                PinnedNotice(
                    body="Candidates only.",
                    scope_persona=Persona.COMMUNITY,
                    owner_email="ops@hackerearth.com",
                    expires_at=now + timedelta(hours=2),
                ),
            ]
        )
        await session.flush()
        notices = await ops.active_notices(session, Persona.RECRUITER)

    assert notices == ["Invites are delayed today."]
    system = build_system(build_view(1, _ROWS), Persona.RECRUITER, notices=notices)
    assert "Invites are delayed today." in system[-1]["text"]
    assert "cache_control" not in system[-1]  # after the cached table of contents
    assert "Invites are delayed today." in build_answer_system(Persona.RECRUITER, notices=notices)


async def test_banners_are_opt_in_current_and_for_the_audience(session_factory):
    now = datetime.now(UTC)

    def notice(body, *, hours=2, banner=True, persona=None):
        return PinnedNotice(
            body=body,
            show_banner=banner,
            scope_persona=persona,
            owner_email="ops@hackerearth.com",
            expires_at=now + timedelta(hours=hours),
        )

    async with session_factory() as session, session.begin():
        session.add_all(
            [
                notice("Everyone"),
                notice("Recruiters", persona=Persona.RECRUITER),
                notice("Candidates", persona=Persona.COMMUNITY),
                notice("Assistant only", banner=False),
                notice("Expired", hours=-1),
            ]
        )
        await session.flush()
        shown = await ops.active_banners(session, Persona.RECRUITER)
    assert {n.body for n in shown} == {"Everyone", "Recruiters"}


def test_a_banner_must_be_short():
    from api.admin_routes import NoticeIn

    common = {"owner_email": "ops@hackerearth.com", "expires_at": datetime.now(UTC) + timedelta(1)}
    assert NoticeIn(body="x" * 201, **common).show_banner is False
    with pytest.raises(ValueError, match="at most 200"):
        NoticeIn(body="x" * 201, show_banner=True, **common)
