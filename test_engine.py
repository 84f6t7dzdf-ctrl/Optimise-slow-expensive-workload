"""Golden tests: the engine must reproduce the workbook figures."""

import pytest

import engine
from example import ASSUMPTIONS, DIAGNOSIS, FIXES, PRICES, STEPS


def test_measure_matches_baseline_workbook():
    m = engine.measure(STEPS, PRICES, 30)
    assert m["monthly"] == pytest.approx(116_880)
    assert m["cost_per_request"] == pytest.approx(0.1948)
    assert m["p50_ms"] == 17_600
    assert m["p95_ms"] == 31_800
    assert m["calls"] == 9
    monthly = [r["monthly"] for r in m["rows"]]
    assert monthly == pytest.approx([3360, 28200, 40320, 19800, 25200])


def test_auto_flags_match_diagnosis_workbook():
    expected = {  # Diagnosis!Signals J6:O10
        "Classify ticket": [2, 0, 3, 0, 0, 0],
        "Rerank retrieved docs": [3, 0, 1, 0, 2, 0],
        "Draft reply": [1, 3, 2, 2, 0, 2],
        "Quality check": [3, 1, 3, 0, 0, 0],
        "CRM summary": [3, 2, 3, 0, 0, 3],
    }
    for s in STEPS:
        assert list(engine.auto_scores(s).values()) == expected[s["name"]], s["name"]


def test_priority_dollars_match_diagnosis_summary():
    overrides = {k: v[0] for k, v in DIAGNOSIS.items()}
    rows = engine.diagnose(STEPS, PRICES, overrides)
    per_step = {}
    for r in rows:
        per_step[r["Step"]] = per_step.get(r["Step"], 0) + r["Priority $/month"]
    assert per_step == pytest.approx({"Classify ticket": 4480, "Rerank retrieved docs": 75200,
                                      "Draft reply": 120960, "Quality check": 66000, "CRM summary": 84000})


def test_fixes_match_optimise_workbook():
    ranked = {r["id"]: r for r in engine.rank_fixes(FIXES, STEPS, PRICES, ASSUMPTIONS)}
    assert ranked["F13"]["priority"] == pytest.approx(11_970)
    assert ranked["F13"]["rank"] == 1
    assert ranked["F07"]["saving"] == pytest.approx(27_465)
    assert ranked["F08"]["with_fix"] == pytest.approx(11_622.857, abs=0.01)
    assert ranked["F04"]["lat_saving"] == 9_500
    assert ranked["F12"]["priority"] == pytest.approx(1_941.667, abs=0.01)
    assert sum(r["quick_win"] and r["in_plan"] for r in ranked.values()) == 9


def test_projection_matches_optimise_workbook():
    p = engine.project(STEPS, FIXES, PRICES, ASSUMPTIONS)
    assert p["monthly_before"] == pytest.approx(116_880)
    assert p["monthly_after"] == pytest.approx(19_248.857, abs=0.01)
    assert p["p50_before"] == 17_600
    assert p["p50_after"] == 9_400
    assert p["calls_before"] == 9
    assert p["calls_after"] == 5
