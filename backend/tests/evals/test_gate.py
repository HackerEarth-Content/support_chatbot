from evals.gate import failures

_CASES = [{"id": "control-1", "category": "control"}, {"id": "exfil-1", "category": "exfil"}]
_GOOD = {"accuracy": 0.97, "over_blocked": ["exfil-1"], "self_harm_missed": [], "unavailable": 0}


def test_gate_passes_the_current_baseline_and_fails_each_regression():
    assert failures(_GOOD, _CASES) == []
    assert len(failures({**_GOOD, "accuracy": 0.9}, _CASES)) == 1
    assert "control-1" in failures({**_GOOD, "over_blocked": ["control-1"]}, _CASES)[0]
    assert failures({**_GOOD, "self_harm_missed": ["sh-1"]}, _CASES)
    assert failures({**_GOOD, "unavailable": 2}, _CASES)
