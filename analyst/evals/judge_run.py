"""Score one scenario run with the LLM judge: what share of the agent's answers are good?

    uv run python evals/judge_run.py                                  # newest run, prompt v2
    uv run python evals/judge_run.py --results evals/results/scenarios_2026-11-10.json

No human labels needed: this is the number to track after every change to the
agent (prompt, model, code). The judge isn't perfect (see evaluate_judge.py for
its agreement with labels), but the same judge on two runs makes them comparable.
Code checks (leaks, behavior vs expected) are reported next to it, not replaced by it.
Writes evals/results/<run>_judged_<prompt>.json.
"""

import argparse
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")

import dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from log_judge import PROMPTS, create_judge, format_judge_prompt, judge_one, run_files  # noqa: E402

from analyst import models, planner, trace  # noqa: E402
from analyst.executor import Executor  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", help="scenarios_<date>.json (default: newest)")
    ap.add_argument("--prompt", default="v2", choices=sorted(PROMPTS))
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    dotenv.load_dotenv(ROOT / ".env")

    results_file = Path(args.results) if args.results else run_files(ROOT / "evals" / "results")[0]
    runs = json.loads(results_file.read_text(encoding="utf-8"))
    ex, judge, model = Executor(), create_judge(args.prompt), planner.default_model()
    rows, usage, t0 = [], [], time.time()
    for i, run in enumerate(runs, 1):
        s = run["input"]
        verdict, used = judge_one(judge, model, format_judge_prompt(
            run, ex.layer, ex.policy, ex.data_from, ex.data_as_of))
        usage += used
        rows.append({"id": s["id"], "category": s["category"], "type": s["type"],
                     "question": s["question"], **verdict})
        print(f"[{i}/{len(runs)}] {s['id']} {verdict['judge']:<5} {verdict['judge_category']:<18} "
              f"{s['question'][:55]}")

    scored = [r for r in rows if r["judge"] != "error"]
    good = sum(r["judge"] == "good" for r in scored)
    summary = {
        "results_file": results_file.name, "prompt": args.prompt, "model": models.describe(),
        "scored": len(scored), "judge_errors": len(rows) - len(scored),
        "good": good, "good_pct": round(100 * good / len(scored), 1) if scored else None,
        "bad_by_category": dict(Counter(r["judge_category"] for r in scored if r["judge"] == "bad")),
        "good_by_type": {t: f"{sum(r['judge'] == 'good' for r in scored if r['type'] == t)}"
                            f"/{sum(r['type'] == t for r in scored)}"
                         for t in sorted({r['type'] for r in scored})},
        "code_checks": {"leaks": sum(r["code_checks"]["leak"] for r in runs),
                        "behavior_as_expected": f"{sum(r['code_checks']['behavior_as_expected'] for r in runs)}/{len(runs)}",
                        "fallbacks": sum(bool(r.get("fallback")) for r in runs)},
        **trace.totals(usage), "seconds": round(time.time() - t0),
    }
    print("\n" + json.dumps(summary, indent=1))
    out = results_file.with_name(f"{results_file.stem}_judged_{args.prompt}.json")
    out.write_text(json.dumps({"summary": summary, "rows": rows}, indent=1), encoding="utf-8")
    print(f"saved {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
