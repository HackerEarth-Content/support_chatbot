"""Tests for LLM cost rules."""

from decimal import Decimal

from core.orm import ModelPrice
from services.pricing import cost_from_price, price_keys

_OPUS = ModelPrice(
    model="claude-opus-5-5",
    input_per_mtok=Decimal(4),
    output_per_mtok=Decimal(20),
    cache_read_per_mtok=Decimal("0.20"),
    cache_write_5m_per_mtok=Decimal(5),
    cache_write_1h_per_mtok=Decimal(8),
)


def test_cost_splits_cache_writes_by_duration():
    usage = {
        "input_tokens": 1_000,
        "output_tokens": 500,
        "cache_read_input_tokens": 80_000,
        "cache_creation_input_tokens": 3_000,
        "cache_creation": {"ephemeral_5m_input_tokens": 1_000, "ephemeral_1h_input_tokens": 2_000},
    }
    # 1k x 4 + 0.5k x 20 + 80k x 0.20 + 1k x 5 + 2k x 8, per million
    assert cost_from_price(_OPUS, usage) == Decimal("0.051000")


def test_fast_mode_and_long_prompts_use_their_own_rows_first():
    assert price_keys("claude-opus-5-5", {"speed": "fast"}) == [
        "claude-opus-5-5:fast",
        "claude-opus-5-5",
    ]
    long_prompt = {"input_tokens": 2_000, "cache_read_input_tokens": 99_000}
    assert price_keys("claude-haiku-5-5", long_prompt)[0] == "claude-haiku-5-5:long-prompt"
    assert price_keys("claude-haiku-5-5", {"input_tokens": 100_000}) == ["claude-haiku-5-5"]
