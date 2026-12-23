"""Tests for the latency summary."""


def test_latency_summary_percentiles():
    from evals.latency_benchmark import percentile, summarise

    turns = [
        {
            "first_text_s": s,
            "total_s": s * 2,
            "model_calls": 2,
            "cited": s < 3,
            "output_tokens": 100,
            "cost_usd": s / 100,
        }
        for s in (1.0, 2.0, 3.0, 4.0, 5.0)
    ]

    summary = summarise([*turns, {"error": "APITimeoutError"}])

    assert percentile([1, 2, 3, 4, 5], 0.9) == 5
    assert summary["first_text_p50_s"] == 3.0 and summary["cited_share"] == 0.4
    assert summary["errors"] == 1
    assert summary["cost_per_turn_usd"] == 0.03
