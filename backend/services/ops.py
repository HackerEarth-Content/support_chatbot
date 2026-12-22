"""Operations controls for the support team: pinned notices, the article blocklist and KB
snapshot rollback. Each takes effect on the next message, with no deploy.

- A pinned notice is added to the bot's instructions until it expires (an incident, a known
  bug, a changed policy not yet in the help centre). Scoped to one audience or everyone.
- A blocked article disappears from everything the bot can read or cite (kb_view).
- A rollback re-activates an earlier snapshot and pauses activation of new content, so the
  next sync does not bring the bad version straight back; resume when the help centre is fixed.
"""

from __future__ import annotations

from datetime import UTC, datetime

import structlog
from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.orm import (
    AdminAction,
    BlockedArticle,
    KnowledgeBaseSnapshot,
    Persona,
    PinnedNotice,
    ServiceMode,
    ServiceModeSetting,
)

logger = structlog.get_logger(__name__)


async def active_notices(session: AsyncSession, persona: Persona) -> list[str]:
    rows = await session.execute(
        select(PinnedNotice.body, PinnedNotice.scope_category_path)
        .where(
            PinnedNotice.expires_at > datetime.now(UTC),
            or_(PinnedNotice.scope_persona.is_(None), PinnedNotice.scope_persona == persona),
        )
        .order_by(PinnedNotice.created_at)
    )
    return [f"[{path}] {body}" if path else body for body, path in rows]


async def active_banners(session: AsyncSession, persona: Persona) -> list[PinnedNotice]:
    """Notices to show this audience at the top of the chat, newest first."""
    return list(
        await session.scalars(
            select(PinnedNotice)
            .where(
                PinnedNotice.show_banner,
                PinnedNotice.expires_at > datetime.now(UTC),
                or_(PinnedNotice.scope_persona.is_(None), PinnedNotice.scope_persona == persona),
            )
            .order_by(PinnedNotice.created_at.desc(), PinnedNotice.id.desc())
        )
    )


async def list_notices(session: AsyncSession) -> list[PinnedNotice]:
    return list(
        await session.scalars(
            select(PinnedNotice)
            .where(PinnedNotice.expires_at > datetime.now(UTC))
            .order_by(PinnedNotice.created_at)
        )
    )


async def expire_notice(session: AsyncSession, notice_id: int) -> bool:
    result = await session.execute(
        update(PinnedNotice)
        .where(PinnedNotice.id == notice_id, PinnedNotice.expires_at > datetime.now(UTC))
        .values(expires_at=datetime.now(UTC))
    )
    return result.rowcount > 0


async def block_article(session: AsyncSession, article_id: str, reason: str, owner: str) -> None:
    statement = insert(BlockedArticle).values(
        article_id=article_id, reason=reason, owner_email=owner
    )
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=["article_id"], set_={"reason": reason, "owner_email": owner}
        )
    )
    logger.warning("article_blocked", article_id=article_id)


async def unblock_article(session: AsyncSession, article_id: str) -> bool:
    row = await session.get(BlockedArticle, article_id)
    if row is None:
        return False
    await session.delete(row)
    logger.warning("article_unblocked", article_id=article_id)
    return True


async def _controls(session: AsyncSession) -> ServiceModeSetting:
    """The one controls row, created (normal mode) on first use."""
    await session.execute(
        insert(ServiceModeSetting)
        .values(id=1, mode=ServiceMode.NORMAL)
        .on_conflict_do_nothing(index_elements=["id"])
    )
    return await session.get(ServiceModeSetting, 1, with_for_update=True)


async def rollback_to(session: AsyncSession, snapshot_id: int) -> bool:
    """Activates an earlier snapshot and pauses activation of new content."""
    target = await session.get(KnowledgeBaseSnapshot, snapshot_id)
    if target is None:
        return False
    controls = await _controls(session)
    await session.execute(
        update(KnowledgeBaseSnapshot).where(KnowledgeBaseSnapshot.is_active).values(is_active=False)
    )
    await session.flush()  # one active snapshot at a time (unique index)
    target.is_active = True
    controls.kb_activation_paused = True
    logger.warning("kb_rolled_back", snapshot_id=snapshot_id)
    return True


async def set_kb_activation_paused(session: AsyncSession, paused: bool) -> None:
    controls = await _controls(session)
    controls.kb_activation_paused = paused
    logger.warning("kb_activation_paused" if paused else "kb_activation_resumed")


# --- Audit trail -------------------------------------------------------------------------------


def record_action(
    session: AsyncSession,
    actor_email: str,
    action: str,
    target: str | None = None,
    details: dict | None = None,
) -> None:
    """Adds an audit row to the caller's transaction, so it commits with the change itself."""
    session.add(
        AdminAction(actor_email=actor_email, action=action, target=target, details=details or {})
    )


async def list_actions(
    session: AsyncSession, *, before_id: int | None = None, limit: int = 50
) -> list[AdminAction]:
    query = select(AdminAction).order_by(AdminAction.id.desc()).limit(limit)
    if before_id is not None:
        query = query.where(AdminAction.id < before_id)
    return list(await session.scalars(query))
