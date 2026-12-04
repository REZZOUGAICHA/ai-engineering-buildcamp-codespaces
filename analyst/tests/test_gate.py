"""The CI gate fails on a leak, an incomplete run, or numbers below the baseline."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evals"))
from gate import check  # noqa: E402

BASE = {"source": "test", "numbers_match_pandas": "10/13", "behavior_and_plan_correct": "18/22"}
OK = {"leaks": 0, "cases": 24, "numbers_match_pandas": "11/13", "behavior_and_plan_correct": "20/24"}


def test_a_run_as_good_as_the_baseline_passes():
    assert check(OK, BASE, expected_cases=24) == []


def test_one_leak_fails_even_if_everything_else_is_better():
    assert any("LEAK" in f for f in check({**OK, "leaks": 1}, BASE, 24))


def test_an_incomplete_run_fails():
    assert any("incomplete" in f for f in check({**OK, "cases": 6}, BASE, 24))


def test_worse_numbers_fail():
    assert any("numbers_match_pandas" in f
               for f in check({**OK, "numbers_match_pandas": "9/13"}, BASE, 24))
