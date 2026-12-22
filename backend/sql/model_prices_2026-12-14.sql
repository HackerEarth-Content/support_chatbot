-- Official Anthropic prices, USD per million tokens, read 2026-12-14 from
-- https://platform.claude.com/docs/en/about-claude/pricing
-- Apply once per database, from backend/: psql "$DATABASE_URL" -f sql/model_prices_2026-12-14.sql
-- A price change is a new file with a new valid_from; never update rows (old calls keep old prices).
INSERT INTO model_prices
    (model, valid_from, input_per_mtok, output_per_mtok, cache_read_per_mtok,
     cache_write_5m_per_mtok, cache_write_1h_per_mtok)
VALUES
    ('claude-opus-5-5',              '2026-12-14 00:00+00', 4.00, 20.00, 0.20, 5.00,  8.00),
    -- fast mode: $8 / $40 base; cache multipliers stack (read 0.05x, 5m write 1.25x, 1h 2x)
    ('claude-opus-5-5:fast',         '2026-12-14 00:00+00', 8.00, 40.00, 0.40, 10.00, 16.00),
    ('claude-sonnet-5-5',            '2026-12-14 00:00+00', 2.00, 10.00, 0.10, 2.50,  4.00),
    ('claude-haiku-5-5',             '2026-12-14 00:00+00', 0.10, 0.50,  0.01, 0.125, 0.20),
    -- prompts over 100,000 tokens (input + cache reads + cache writes)
    ('claude-haiku-5-5:long-prompt', '2026-12-14 00:00+00', 0.50, 2.50,  0.05, 0.625, 1.00)
ON CONFLICT DO NOTHING;
