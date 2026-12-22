"""Liveness (/health) and readiness (/ready) probes for the load balancer."""

from __future__ import annotations

from typing import Annotated

import structlog
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_session
from services import knowledge_base

logger = structlog.get_logger(__name__)

router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict[str, str]:
    """The process is up. Does not touch dependencies, so restarts aren't triggered by a DB blip."""
    return {"status": "ok"}


@router.get("/ready")
async def ready(session: Annotated[AsyncSession, Depends(get_session)]) -> JSONResponse:
    """Ready to answer only when the database responds and a KB snapshot is active."""
    try:
        active_snapshot_id = await knowledge_base.get_active_snapshot_id(session)
    except SQLAlchemyError:
        logger.exception("readiness_database_error")
        return JSONResponse({"status": "unavailable", "reason": "database"}, status_code=503)

    if active_snapshot_id is None:
        return JSONResponse(
            {"status": "unavailable", "reason": "no_active_kb_snapshot"}, status_code=503
        )
    return JSONResponse({"status": "ready", "kb_snapshot_id": active_snapshot_id})
