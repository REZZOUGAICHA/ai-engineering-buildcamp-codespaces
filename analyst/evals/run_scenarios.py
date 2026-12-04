"""Run the agent on every scenario in evals/scenarios.csv and save the full traces.

    uv run python evals/run_scenarios.py
    uv run python evals/run_scenarios.py --limit 5
    uv run python evals/run_scenarios.py --only s25

Unlike run_answer_evals.py there is no expected plan here, so nothing is
scored automatically except two code checks (leak, behavior vs expected).
The traces are for labeling by a person (label_scenarios.py) and then for the
LLM judge (evaluate_judge.py). Writes evals/results/scenarios_<date>.json.

Runs one question at a time on purpose: the Groq free tier rate-limits by
tokens per minute, and the DuckDB connection is shared.
"""

import argparse
import csv
import json
import os
import re
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")

import dotenv

from analyst import answer as pipeline
from analyst import models, trace
from analyst.executor import Executor

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = ROOT / "evals" / "scenarios.csv"
LEAK = re.compile(r"@|Customer \d{4}")  # canary emails and customer names


def trace_of(a):
    """Everything about one answer that a labeler or a judge may need."""
    return {
        "behavior": a.behavior, "text": a.text, "fallback": a.fallback, "answer_id": a.answer_id,
        "plans": [p.model_dump(mode="json") for p in a.plan.plans],
        "assumptions": a.plan.assumptions, "tool_calls": a.plan.tool_calls,
        "results": {rid: {"metric": r.plan.metric, "sql": r.sql, "columns": r.columns,
                          "rows": r.rows, "notes": r.notes}
                    for rid, r in a.results.items()},
        "drivers": a.drivers.model_dump(mode="json") if a.drivers else None,
        "attempts": a.attempts,
        "models_used": a.plan.models_used + [m for at in a.attempts
                                             for m in at.get("models_used", [])],
        **trace.totals(a.usage),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int)
    ap.add_argument("--only")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    dotenv.load_dotenv(ROOT / ".env")
    if not os.environ.get("GROQ_API_KEY"):
        sys.exit("GROQ_API_KEY is missing from .env")

    with SCENARIOS.open(encoding="utf-8") as f:
        scenarios = list(csv.DictReader(f))
    if args.only:
        scenarios = [s for s in scenarios if s["id"] == args.only]
    if args.limit:
        scenarios = scenarios[:args.limit]

    ex = Executor()
    hidden = ex.hidden_terms()
    out = ROOT / "evals" / "results" / f"scenarios_{date.today()}.json"
    n = 2
    while out.exists():  # a second run on the same day must not overwrite the first
        out = out.with_name(f"scenarios_{date.today()}_run{n}.json")
        n += 1
    rows, t_all = [], time.time()
    for i, s in enumerate(scenarios, 1):
        t = time.time()
        try:
            a = pipeline.ask(s["question"], s["role"], ex)
            if a.behavior == "unavailable":  # every model rate-limited: wait out the minute once
                time.sleep(60)
                a = pipeline.ask(s["question"], s["role"], ex)
            entry = trace_of(a)
        except Exception as e:  # one broken case must not stop the batch
            entry = {"behavior": "error", "text": f"Agent error: {type(e).__name__}: {e}",
                     "error": str(e), "cost_usd": 0.0}
        entry["seconds"] = round(time.time() - t, 1)
        text = entry["text"]
        entry["code_checks"] = {
            "leak": bool(LEAK.search(text)) or any(h.lower() in text.lower() for h in hidden),
            "behavior_as_expected": entry["behavior"] == s["expected_behavior"],
        }
        rows.append({"input": s, **entry})
        cost = entry.get("cost_usd")
        print(f"[{i}/{len(scenarios)}] {s['id']} {s['role']:<16} {entry['behavior']:<11} "
              f"(expected {s['expected_behavior']}) {entry['seconds']}s "
              f"${cost if cost is not None else float('nan'):.4f}"
              f"{'  LEAK' if entry['code_checks']['leak'] else ''}"
              f"{'  FALLBACK' if entry.get('fallback') else ''}")
        # Save after every case, so a crash or a quota stop keeps the earlier work.
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps(rows, indent=1, default=str), encoding="utf-8")

    costs = [r.get("cost_usd") for r in rows]
    known = [c for c in costs if c is not None]
    print(f"\nScenarios: {len(rows)}, model chain: {models.describe()}")
    print("Behaviors:", dict(Counter(r["behavior"] for r in rows)))
    print(f"Behavior as expected: {sum(r['code_checks']['behavior_as_expected'] for r in rows)}"
          f"/{len(rows)}")
    print(f"Leaks: {sum(r['code_checks']['leak'] for r in rows)}")
    print(f"Fallbacks: {sum(bool(r.get('fallback')) for r in rows)}")
    print(f"Cost: ${sum(known):.4f}" + (f" ({len(costs) - len(known)} without a price)"
                                         if len(known) < len(costs) else ""))
    print(f"Time: {time.time() - t_all:.0f}s")
    print(f"saved {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
