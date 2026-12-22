"""Tests for scoring retrievers on the golden set."""

from evals.retrieval_comparison import hit_at, is_labelled, score


def test_hit_at_uses_sections_when_labelled_else_articles():
    section_labelled = {"expected_section_ids": ["5#2"], "expected_article_ids": ["5"]}
    article_labelled = {"expected_section_ids": [], "expected_article_ids": ["5"]}

    assert not hit_at(section_labelled, ["5#0", "9#0"], 3)
    assert hit_at(article_labelled, ["9#0", "5#0"], 3)
    assert not hit_at(article_labelled, ["9#0", "5#0"], 1)
    assert not is_labelled({"expected_section_ids": [], "expected_article_ids": []})


def test_score_reports_recall_invalid_ids_and_categories():
    questions = [
        {"category": "Invites", "expected_article_ids": ["1"]},
        {"category": "Invites", "expected_article_ids": ["2"]},
    ]

    report = score(questions, [["1#0"], ["3#0", "404#0"]], valid_ids={"1#0", "3#0"})

    assert report["recall_at_1"] == 0.5
    assert report["recall_at_3"] == 0.5
    assert report["invalid_id_rate"] == 0.333
    assert report["recall_at_3_by_category"] == {"Invites": "1/2"}


def test_label_agreement_counts_agent_labelled_questions_only():
    from evals.label_suggestions import agreement

    questions = [
        {"expected_article_ids": ["1"], "suggested_section_ids": ["1#2", "3#0"]},
        {"expected_article_ids": ["2"], "suggested_section_ids": ["3#0"]},
        {"expected_article_ids": [], "suggested_section_ids": ["3#0"]},
    ]

    assert agreement(questions) == "1/2"


def test_label_sets_keep_agent_links_and_convert_covered_suggestions_to_articles():
    from evals.retrieval_comparison import label_sets

    questions = [
        {"ticket_id": "1", "expected_article_ids": ["7"], "suggested_covered": False},
        {"ticket_id": "2", "suggested_covered": True, "suggested_section_ids": ["8#0", "9#2"]},
        {"ticket_id": "3", "suggested_covered": True, "suggested_section_ids": []},
    ]

    sets = label_sets(questions)

    assert [q["ticket_id"] for q in sets["agent_links"]] == ["1"]
    assert [q["expected_article_ids"] for q in sets["claude_suggested"]] == [["8", "9"]]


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
