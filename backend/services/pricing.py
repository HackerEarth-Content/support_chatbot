"""Cost of an LLM call from the versioned model_prices table (prices are never in code).

Rows are keyed by model id, plus variants priced differently by Anthropic:
`<model>:fast` (fast mode) and `<model>:long-prompt` (a model that bills prompts over 100k
tokens at higher prices, such as Claude Haiku 5.5). A missing variant falls back to the base row.
"""

from __future__ import annotations

import time
from decimal import Decimal

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.orm import LlmCall, ModelPrice

logger = structlog.get_logger(__name__)
_PER_MILLION = Decimal(1_000_000)
_LONG_PROMPT_TOKENS = 100_000  # Anthropic's threshold for long-prompt prices


def price_keys(model: str, usage: dict) -> list[str]:
    """Rows to try, most specific first."""
    if usage.get("speed") == "fast":
        return [f"{model}:fast", model]
    prompt = sum(
        usage.get(field) or 0
        for field in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    )
    return [f"{model}:long-prompt", model] if prompt > _LONG_PROMPT_TOKENS else [model]


def cost_from_price(price: ModelPrice, usage: dict) -> Decimal:
    """usage: Anthropic response.usage as a dict. Cache writes split into 5-minute and 1-hour."""
    written = usage.get("cache_creation_input_tokens") or 0
    written_1h = (usage.get("cache_creation") or {}).get("ephemeral_1h_input_tokens") or 0
    cost = (
        (usage.get("input_tokens") or 0) * price.input_per_mtok
        + (usage.get("output_tokens") or 0) * price.output_per_mtok
        + (usage.get("cache_read_input_tokens") or 0) * price.cache_read_per_mtok
        + (written - written_1h) * price.cache_write_5m_per_mtok
        + written_1h * price.cache_write_1h_per_mtok
    )
    return (cost / _PER_MILLION).quantize(Decimal("0.000001"))


async def cost_usd(session: AsyncSession, model: str, usage: dict) -> Decimal:
    """Uses the newest valid row for the call; 0 with a warning when none exists yet."""
    for key in price_keys(model, usage):
        price = await session.scalar(
            select(ModelPrice)
            .where(ModelPrice.model == key, ModelPrice.valid_from <= func.now())
            .order_by(ModelPrice.valid_from.desc())
            .limit(1)
        )
        if price is not None:
            return cost_from_price(price, usage)
    logger.warning("model_price_missing", model=model)
    return Decimal(0)


async def record_call(
    session_factory, response, purpose: str, prompt_version: str, started: float
) -> None:
    """Stores the cost of one model call made outside a reply. started: time.monotonic()."""
    usage = response.usage.model_dump()
    async with session_factory() as session, session.begin():
        session.add(
            LlmCall(
                purpose=purpose,
                model=response.model,
                prompt_version=prompt_version,
                input_tokens=usage.get("input_tokens") or 0,
                output_tokens=usage.get("output_tokens") or 0,
                cache_read_tokens=usage.get("cache_read_input_tokens") or 0,
                cache_write_tokens=usage.get("cache_creation_input_tokens") or 0,
                cost_usd=await cost_usd(session, response.model, usage),
                latency_ms=round((time.monotonic() - started) * 1000),
                stop_reason=response.stop_reason,
            )
        )
