"""FastAPI entry point. Production runs only `uvicorn main:app`; no module has a __main__ block.

The lifespan opens the database pool and starts the scheduled jobs (core/scheduler.py), so no
separate script or cron entry is needed.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from anthropic import AsyncAnthropic
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.admin_routes import router as admin_router
from api.challenge_routes import router as challenge_router
from api.chat_routes import router as chat_router
from api.health_routes import router as health_router
from api.session_routes import router as session_router
from core.config import settings
from core.database import db_manager
from core.logging import configure_logging
from core.request_limits import BodySizeLimitMiddleware
from core.scheduler import start_scheduler
from core.timing import SlowRequestMiddleware
from services import background, redaction, turn_stream


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    await db_manager.initialize()
    await asyncio.to_thread(redaction.warm_up)  # loads the NER model before the first message
    # One client (and connection pool) for the process; chat returns 503 without a key.
    app.state.anthropic = (
        AsyncAnthropic(api_key=settings.ANTHROPIC_API_KEY) if settings.ANTHROPIC_API_KEY else None
    )
    scheduler = start_scheduler() if settings.SCHEDULER_ENABLED else None
    try:
        yield
    finally:
        if scheduler is not None:
            scheduler.shutdown(wait=False)
        await turn_stream.shutdown(settings.TURN_DRAIN_SECONDS)
        await background.shutdown(settings.TURN_DRAIN_SECONDS)
        if app.state.anthropic is not None:
            await app.state.anthropic.close()
        await db_manager.close()


# Interactive docs (/docs, /redoc, /openapi.json) only in development: production exposes no schema.
_DOCS_ENABLED = settings.ENVIRONMENT == "development"

app = FastAPI(
    title="HackerEarth Support Assistant API",
    lifespan=lifespan,
    docs_url="/docs" if _DOCS_ENABLED else None,
    redoc_url="/redoc" if _DOCS_ENABLED else None,
    openapi_url="/openapi.json" if _DOCS_ENABLED else None,
)

app.add_middleware(
    BodySizeLimitMiddleware,
    max_bytes=settings.MAX_REQUEST_BODY_BYTES,
    max_message_bytes=settings.MAX_MESSAGE_BODY_BYTES,
)
# Added last so it is outermost: preflights and error responses (413, 429) carry CORS headers.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ALLOWED_ORIGINS,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "Last-Event-ID", "X-Admin-Actor"],
    expose_headers=["Retry-After"],
    max_age=600,
)
app.add_middleware(SlowRequestMiddleware)  # outermost: times everything
app.include_router(health_router)
app.include_router(chat_router)
app.include_router(admin_router)
app.include_router(challenge_router)
app.include_router(session_router)
