"""Application settings: environment variables first, then backend/.env."""

from __future__ import annotations

import secrets
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


class Settings(BaseSettings):
    ENVIRONMENT: Literal["development", "staging", "production"] = "development"

    # The assistant's own Postgres (schema: core/orm.py, migrations: migrations/).
    DATABASE_URL: str
    DB_POOL_SIZE: int = Field(default=10, gt=0)
    DB_MAX_OVERFLOW: int = Field(default=10, ge=0)

    # HubSpot private-app token with Knowledge Base read access.
    HUBSPOT_SERVICE_KEY: str
    # Handoff tickets: a separate private-app key with tickets write + contacts read, so the KB
    # sync key stays read-only. "" = handoff not configured (503). Pipeline and stage ids come
    # from HubSpot (the default support pipeline is "0", its "New" stage "1").
    HUBSPOT_TICKETS_KEY: str = ""
    HUBSPOT_TICKET_PIPELINE: str = "0"
    HUBSPOT_TICKET_STAGE: str = "1"
    ANTHROPIC_API_KEY: str = ""

    # Chat (api/chat_routes.py). The widget's backend signs a short-lived HS256 JWT per session
    # with this secret; identity and persona come only from that token.
    CHAT_JWT_SECRET: str = ""
    # HMAC key for user and IP hashes. Never rotate casually: users would lose their history.
    IDENTITY_HASH_KEY: str = ""
    AGENT_MODEL: str = "claude-opus-5-5"  # writes the reply
    # Reads the cached table of contents and picks sections; "" = AGENT_MODEL. Sonnet 5.5: the
    # best router measured, and 29% cheaper per turn than Opus for both steps (benchmark,
    # 2026-12-14).
    AGENT_LOOKUP_MODEL: str = "claude-sonnet-5-5"
    AGENT_EFFORT: Literal["low", "medium", "high", "xhigh", "max"] = "low"  # chat: latency first
    AGENT_SPEED: Literal["standard", "fast"] = "standard"  # "fast": Opus 5.5 fast mode, 2x price
    # Planted in the system prompt; any reply containing it is stopped. Set one value per
    # deployment (all workers share the prompt cache); the default changes on every start.
    PROMPT_CANARY: str = Field(default_factory=lambda: f"cnry-{secrets.token_hex(8)}")
    # When the input guard or a high-risk grounding check cannot give a verdict (outage, timeout,
    # bad output): "closed" shows help-centre links instead of the unchecked answer; "open"
    # shows the answer and flags the turn.
    SAFETY_FAIL_MODE: Literal["closed", "open"] = "closed"
    GROUNDING_SAMPLE_RATE: float = Field(default=0.1, ge=0, le=1)  # low-risk turns checked
    # Abuse and retention controls. Retention values are proposals pending
    # legal sign-off.
    MAX_REQUEST_BODY_BYTES: int = Field(default=16_384, gt=0)
    # Screenshots (services/screenshots.py). The send-message route alone accepts bodies up to
    # MAX_MESSAGE_BODY_BYTES: a base64 image is a third larger than the file.
    MAX_MESSAGE_BODY_BYTES: int = Field(default=7_000_000, gt=0)
    SCREENSHOT_MAX_BYTES: int = Field(default=5_000_000, gt=0)
    SCREENSHOT_RETENTION_DAYS: int = Field(default=30, gt=0)
    SCREENSHOT_BUCKET: str = ""  # "" = local disk (development only)
    SCREENSHOT_KMS_KEY_ID: str = ""  # "" = the bucket's default KMS key
    SCREENSHOT_LOCAL_DIR: str = "data/screenshots"
    MAX_RUNNING_TURNS_PER_USER: int = Field(default=2, gt=0)
    COMMUNITY_CONTEXT_TTL_MINUTES: int = Field(default=30, gt=0)
    # Shared, non-persistent store for community context across replicas; "" = process memory.
    REDIS_URL: str = ""
    # Browser origins allowed to call the API (the platform app and the community page), as JSON:
    # CORS_ALLOWED_ORIGINS=["https://app.example.com"]. Empty = no cross-origin access.
    CORS_ALLOWED_ORIGINS: list[str] = []
    # Replies one process runs at once; beyond this, new messages get 503 + Retry-After.
    MAX_RUNNING_TURNS_PER_PROCESS: int = Field(default=200, gt=0)
    # On shutdown, replies still running (detached customer replies) get this long to finish.
    TURN_DRAIN_SECONDS: float = Field(default=30, ge=0)
    TURN_EVENT_RETENTION_HOURS: int = Field(default=24, gt=0)
    TRANSCRIPT_RETENTION_DAYS: int = Field(default=90, gt=0)
    # Conversation metadata, model and tool call rows, security events (no message text).
    METADATA_RETENTION_DAYS: int = Field(default=365, gt=0)
    SECURITY_EVENT_RETENTION_DAYS: int = Field(default=365, gt=0)

    # Operations. ADMIN_API_TOKEN guards /v1/admin (data erasure); unset = those routes 503.
    ADMIN_API_TOKEN: str = ""
    # Slack-compatible incoming webhook ({"text": ...}). Unset = alerts go to the error log only.
    ALERT_WEBHOOK_URL: str = ""
    # Spend spike: last hour's LLM cost above MULTIPLIER x the 7-day hourly average and above
    # MIN_USD. DAILY_SPEND_ALERT_USD: alert once a UTC day passes it (0 = off).
    SPEND_SPIKE_MULTIPLIER: float = Field(default=3.0, gt=1)
    SPEND_SPIKE_MIN_USD: float = Field(default=5.0, ge=0)
    DAILY_SPEND_ALERT_USD: float = Field(default=0.0, ge=0)
    # Issues (services/issues.py): a problem or topic needs this many users in 24 hours, and this
    # many times the previous week's daily average, before anyone is alerted.
    ISSUE_MIN_USERS: int = Field(default=5, gt=0)
    ISSUE_SPIKE_MULTIPLIER: float = Field(default=3.0, ge=1)
    # Today's (UTC) model spend at which the bot switches to search-only by itself; 0 = no cap.
    DAILY_SPEND_CAP_USD: float = Field(default=0.0, ge=0)
    MAX_USER_TURNS_PER_CONVERSATION: int = Field(default=30, gt=0)
    MAX_TOOL_ROUNDS_PER_TURN: int = Field(default=4, gt=0)

    # Scheduled jobs (core/scheduler.py). Set false on replicas that should only serve traffic.
    SCHEDULER_ENABLED: bool = True
    KB_SYNC_INTERVAL_MINUTES: int = Field(default=15, gt=0)

    # Offline evaluation only (evals/): Ticket Hub's Postgres, read-only role, and where
    # eval datasets are written (git-ignored). The API never reads either.
    DATABASE_URL_READONLY: str = ""
    DATA_DIR: Path = _ENV_FILE.parents[1] / "data"

    model_config = SettingsConfigDict(env_file=_ENV_FILE, env_file_encoding="utf-8", extra="ignore")


settings = Settings()
