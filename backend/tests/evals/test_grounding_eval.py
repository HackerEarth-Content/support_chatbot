from evals.grounding_eval import summarise


def test_rates_count_only_decided_checks():
    cases = [
        {"original_grounded": True, "altered_grounded": False},
        {"original_grounded": False, "altered_grounded": False},
        {"original_grounded": None, "altered_grounded": True},
    ]
    assert summarise(cases) == {
        "cases": 3,
        "catch_rate": 0.667,  # 2 of 3 altered answers flagged
        "false_alarm_rate": 0.5,  # 1 of 2 decided originals flagged
        "unavailable": 1,
    }
