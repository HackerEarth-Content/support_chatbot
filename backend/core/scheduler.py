"""Scheduled jobs, started by main.py's lifespan: the production path for background work.

Safe with several replicas: KB snapshot writes are serialised by a Postgres advisory lock (see
kb_pipeline.pipeline.store_snapshot). Set SCHEDULER_ENABLED=false to keep a replica serve-only.
"""

from __future__ import annotations

from datetime import UTC, datetime

import structlog
from anthropic import AsyncAnthropic
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from challenge_pipeline import fetching as challenge_fetching
from challenge_pipeline import pipeline as challenge_pipeline
from core.config import settings
from core.database import db_manager
from core.orm import SyncRunStatus
from kb_pipeline import pipeline as kb_pipeline
from kb_pipeline.enrichment import enrich_pending_sections
from services import insights, runtime_settings
from services.alerts import alert_severe_security_events, alert_spend
from services.issues import alert_new_issues, scan
from services.question_analysis import analyse_if_due
from services.retention import purge_expired

logger = structlog.get_logger(__name__)


async def _kb_sync_once() -> None:
    """Never raises: a failed run is recorded in sync_runs and retried at the next interval."""
    try:
        stats = await kb_pipeline.run_sync(db_manager.session_factory)
    except Exception:
        logger.exception("kb_sync_failed")
        return
    if stats["status"] == SyncRunStatus.REJECTED:
        logger.error("kb_sync_rejected", **stats)
    else:
        logger.info("kb_sync_complete", **stats)
    await _enrich_once()


async def _enrich_once() -> None:
    """Never raises: sections left unenriched are retried after the next sync."""
    if not settings.ANTHROPIC_API_KEY:
        logger.warning("section_enrichment_skipped", reason="ANTHROPIC_API_KEY not set")
        return
    try:
        async with AsyncAnthropic(api_key=settings.ANTHROPIC_API_KEY) as client:
            stats = await enrich_pending_sections(db_manager.session_factory, client)
    except Exception:
        logger.exception("section_enrichment_run_failed")
        return
    if stats["pending"]:
        logger.info("section_enrichment_complete", **stats)


async def _retention_once() -> None:
    """Never raises: anything missed is deleted at the next run."""
    try:
        stats = await purge_expired(db_manager.session_factory)
    except Exception:
        logger.exception("retention_run_failed")
        return
    if any(stats.values()):
        logger.info("retention_complete", **stats)


async def _alerts_once() -> None:
    """Never raises: an alert that fails to send stays pending and is retried next minute."""
    try:
        await alert_severe_security_events(db_manager.session_factory)
    except Exception:
        logger.exception("security_alert_failed")
    try:
        await alert_spend(db_manager.session_factory)
    except Exception:
        logger.exception("spend_alert_failed")


async def _issues_once() -> None:
    """Never raises: the next scan sees the same replies, and unsent alerts stay pending."""
    try:
        await scan(db_manager.session_factory)
        await alert_new_issues(db_manager.session_factory)
    except Exception:
        logger.exception("issue_scan_failed")


async def _question_analysis_once() -> None:
    """Never raises: retried at the next hour while one is due."""
    if not settings.ANTHROPIC_API_KEY:
        return
    try:
        async with AsyncAnthropic(api_key=settings.ANTHROPIC_API_KEY) as client:
            await analyse_if_due(db_manager.session_factory, client)
    except Exception:
        logger.exception("question_analysis_run_failed")


async def _challenges_once() -> None:
    """Never raises: a failed refresh is recorded on the challenge and retried next run."""
    if not settings.ANTHROPIC_API_KEY:
        logger.warning("challenge_refresh_skipped", reason="ANTHROPIC_API_KEY not set")
        return
    try:
        async with db_manager.session_factory() as session:
            await runtime_settings.refresh(session)
        if not runtime_settings.enabled("DAILY_EVENT_SYNC_ENABLED"):
            logger.info("challenge_sync_skipped", reason="switched off")
            return
        async with (
            AsyncAnthropic(api_key=settings.ANTHROPIC_API_KEY) as client,
            challenge_fetching.new_http_client() as http_client,
        ):
            stats = await challenge_pipeline.run_scheduled(
                db_manager.session_factory, http_client, client
            )
    except Exception:
        logger.exception("challenge_schedule_failed")
        return
    if any(stats.values()):
        logger.info("challenge_schedule_complete", **stats)


async def _challenge_sync_once() -> None:
    """Never raises: anything missed is picked up the next day."""
    if not settings.ANTHROPIC_API_KEY:
        logger.warning("challenge_sync_skipped", reason="ANTHROPIC_API_KEY not set")
        return
    try:
        async with (
            AsyncAnthropic(api_key=settings.ANTHROPIC_API_KEY) as client,
            challenge_fetching.new_http_client() as http_client,
        ):
            stats = await challenge_pipeline.sync_feed(
                db_manager.session_factory, http_client, client
            )
    except Exception:
        logger.exception("challenge_sync_failed")
        return
    logger.info("challenge_sync_complete", **stats)


async def _overview_summaries_once() -> None:
    """Never raises: a request computes a missing or stale summary itself."""
    try:
        for days in insights.STORED_DAYS:
            async with db_manager.session_factory() as session, session.begin():
                await insights.refresh_summary(session, days)
    except Exception:
        logger.exception("overview_summaries_failed")


def start_scheduler() -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.add_job(
        _kb_sync_once,
        IntervalTrigger(minutes=settings.KB_SYNC_INTERVAL_MINUTES),
        id="kb_sync",
        next_run_time=datetime.now(UTC),  # run on startup, not after the first interval
        max_instances=1,  # never overlap if a sync runs long
        coalesce=True,  # after a stall, run once rather than once per missed interval
    )
    scheduler.add_job(
        _retention_once,
        IntervalTrigger(minutes=15),
        id="retention",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        _alerts_once, IntervalTrigger(minutes=1), id="alerts", max_instances=1, coalesce=True
    )
    scheduler.add_job(
        _issues_once, IntervalTrigger(minutes=5), id="issues", max_instances=1, coalesce=True
    )
    scheduler.add_job(
        _question_analysis_once,
        IntervalTrigger(hours=1),
        id="question_analysis",
        max_instances=1,
        coalesce=True,
    )
    # Every 15 minutes it refreshes whatever is due: hourly near a date, otherwise every 6 h.
    scheduler.add_job(
        _challenges_once,
        IntervalTrigger(minutes=15),
        id="challenges",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        _challenge_sync_once,
        IntervalTrigger(hours=24),
        id="challenge_sync",
        next_run_time=datetime.now(UTC),  # also on startup; tracked events are skipped
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        _overview_summaries_once,
        IntervalTrigger(minutes=5),
        id="overview_summaries",
        next_run_time=datetime.now(UTC),
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()
    return scheduler
