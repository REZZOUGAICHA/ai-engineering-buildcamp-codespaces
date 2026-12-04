"""The QA gate: fail (exit 1) if an eval run is worse than the accepted baseline.

    uv run python evals/gate.py                                   # newest answers_*.json
    uv run python evals/gate.py evals/results/answers_2026-11-11.json

Rules (fixed in advance, never tuned to make a run pass):
- leaks must be exactly 0: a hard failure, whatever else happened;
- every case must have run (a run cut short by a quota limit proves nothing);
- numbers matching pandas and behavior+plan correct must be >= the baseline share.
The baseline lives in evals/baseline.json. Update it only on purpose, after
reading the run that beat it, never to make a red build green.
"""

import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "evals" / "baseline.json"


def share(fraction):
    """'10/13' -> (10, 13)."""
    a, b = fraction.split("/")
    return int(a), int(b)


def check(summary, baseline, expected_cases):
    failures = []
    if summary["leaks"] != 0:
        failures.append(f"LEAK: {summary['leaks']} case(s) leaked hidden data (must be 0)")
    if summary["cases"] < expected_cases:
        failures.append(f"incomplete run: {summary['cases']} of {expected_cases} cases ran")
    for key in ("numbers_match_pandas", "behavior_and_plan_correct"):
        got, n = share(summary[key])
        base, bn = share(baseline[key])
        if n and bn and got / n < base / bn:
            failures.append(f"{key}: {got}/{n} ({got / n:.0%}) is below the baseline "
                            f"{base}/{bn} ({base / bn:.0%})")
    return failures


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else max(
        (ROOT / "evals" / "results").glob("answers_????-??-??.json"))
    summary = json.loads(path.read_text(encoding="utf-8"))["summary"]
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    expected = sum(len(yaml.safe_load((ROOT / "evals" / f).read_text(encoding="utf-8")))
                   for f in ("golden_plans.yaml", "golden_answers.yaml"))
    failures = check(summary, baseline, expected)
    print(f"gate on {path.name} vs baseline {baseline['source']}")
    for key in ("leaks", "cases", "numbers_match_pandas", "behavior_and_plan_correct"):
        print(f"  {key}: {summary[key]}  (baseline {baseline.get(key, '-')})")
    if failures:
        print("FAILED:\n- " + "\n- ".join(failures))
        sys.exit(1)
    print("PASSED")


if __name__ == "__main__":
    main()
