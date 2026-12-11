from typing import Any

import pytest

from orqen_core.models import Verdict
from orqen_workers.grading import UnsupportedRule, grade
from scripts.seed import EVAL_RULE_V1

EXPECTED = {"vendor": "Hooli", "date": "2026-08-19", "total": 64.2, "currency": "AUD"}


def test_a_correct_answer_passes_every_gate() -> None:
    g = grade(EVAL_RULE_V1, dict(EXPECTED), EXPECTED)
    assert g.verdict is Verdict.PASS
    assert g.score == 1.0
    assert all(g.criteria.values())


def test_a_total_within_tolerance_still_passes() -> None:
    assert grade(EVAL_RULE_V1, EXPECTED | {"total": 64.205}, EXPECTED).verdict is Verdict.PASS


@pytest.mark.parametrize(
    ("output", "score"),
    [
        (EXPECTED | {"currency": "USD"}, 0.667),  # fields gate fails
        (EXPECTED | {"total": "64.20"}, 0.667),  # a string is not a number
        ({"vendor": "Hooli"}, 0.0),  # missing keys fail all three
        ("not json", 0.0),
    ],
)
def test_each_failed_gate_costs_its_share(output: Any, score: float) -> None:
    g = grade(EVAL_RULE_V1, output, EXPECTED)
    assert g.verdict is Verdict.FAIL
    assert g.score == score


def test_rules_this_grader_cannot_run_are_refused() -> None:
    with pytest.raises(UnsupportedRule):
        grade({"grading": {"gates": [{"type": "regex"}]}}, {}, {})
    with pytest.raises(UnsupportedRule):
        grade({"grading": {"gates": [], "judge": {"model": "x"}}}, {}, {})


def _rule(*gates: dict[str, Any]) -> dict[str, Any]:
    return {"grading": {"gates": list(gates), "judge": None, "pass_threshold": 1.0}}


@pytest.mark.parametrize(
    ("got", "passes"),
    [
        (["Battery", "screen "], True),
        (["screen", "battery", "battery"], True),
        (["battery"], False),
        (["battery", "screen", "price"], False),
        ("battery", False),
    ],
)
def test_set_equal_ignores_order_case_and_duplicates(got: Any, passes: bool) -> None:
    rule = _rule({"type": "set_equal", "field": "aspects"})
    assert grade(rule, {"aspects": got}, {"aspects": ["battery", "screen"]}).score == float(passes)


def test_set_equal_accepts_an_expected_empty_list() -> None:
    rule = _rule({"type": "set_equal", "field": "types"})
    assert grade(rule, {"types": []}, {"types": []}).verdict is Verdict.PASS


@pytest.mark.parametrize(("got", "passes"), [(42164.8, True), (42300.0, True), (42500.0, False)])
def test_relative_tolerance_scales_with_the_expected_value(got: float, passes: bool) -> None:
    rule = _rule({"type": "numeric_tolerance", "field": "value", "rel_tol": 0.005})
    assert grade(rule, {"value": got}, {"value": 42164.8128}).score == float(passes)


def test_a_tolerance_gate_needs_a_tolerance() -> None:
    with pytest.raises(UnsupportedRule):
        grade(_rule({"type": "numeric_tolerance", "field": "v"}), {"v": 1}, {"v": 1})
