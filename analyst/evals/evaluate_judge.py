"""Run the LLM judge on labeled runs and measure how well it agrees with the human labels.

    uv run python evals/evaluate_judge.py --prompt v1
    uv run python evals/evaluate_judge.py --prompt v2 --show test   # final check only

"bad" is the positive class: the judge's job is to catch bad runs.
- accuracy:  share of runs where judge and human agree
- precision: when the judge says bad, how often the human said bad too
- recall:    of the runs the human marked bad, how many the judge caught

Split: every labeled run is in "dev" or "test", fixed by its id (hash), so the
split never changes between runs. Tune the prompt by reading dev disagreements
only. Test disagreements are hidden unless --show test, which is for the final
check: looking at them while tuning would overfit the prompt to the test set.

Writes evals/results/judge_<prompt>_<date>.csv (one row per run) and a summary json.
"""

import argparse
import csv
import hashlib
import json
import os
import sys
import time
from datetime import date
from pathlib import Path

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")

import dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from log_judge import PROMPTS, create_judge, format_judge_prompt, judge_one, run_files  # noqa: E402

from analyst import models, planner, trace  # noqa: E402
from analyst.executor import Executor  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def split_of(case_id):
    """About 1 in 3 runs go to test, chosen by a hash of the id (not by position)."""
    return "test" if int(hashlib.md5(case_id.encode()).hexdigest(), 16) % 3 == 0 else "dev"


def metrics(rows):
    tp = sum(r["human"] == "bad" and r["judge"] == "bad" for r in rows)
    fp = sum(r["human"] == "good" and r["judge"] == "bad" for r in rows)
    fn = sum(r["human"] == "bad" and r["judge"] == "good" for r in rows)
    tn = sum(r["human"] == "good" and r["judge"] == "good" for r in rows)
    n = len(rows)
    return {"n": n, "accuracy": round((tp + tn) / n, 3) if n else None,
            "precision_bad": round(tp / (tp + fp), 3) if tp + fp else None,
            "recall_bad": round(tp / (tp + fn), 3) if tp + fn else None,
            "confusion": {"human_bad_judge_bad": tp, "human_bad_judge_good": fn,
                          "human_good_judge_bad": fp, "human_good_judge_good": tn}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", help="scenarios_<date>.json (default: newest)")
    ap.add_argument("--prompt", default="v1", choices=sorted(PROMPTS))
    ap.add_argument("--show", default="dev", choices=["dev", "test", "all"],
                    help="whose disagreements to print")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    dotenv.load_dotenv(ROOT / ".env")

    def labels_for(p):
        return ROOT / "evals" / "labels" / f"{p.stem}_labels.csv"
    labeled = [p for p in run_files(ROOT / "evals" / "results") if labels_for(p).exists()]
    if not args.results and not labeled:
        sys.exit("No labeled run yet: label one with evals/label_scenarios.py first.")
    results_file = Path(args.results) if args.results else labeled[0]
    labels_file = labels_for(results_file)
    runs = {r["input"]["id"]: r for r in json.loads(results_file.read_text(encoding="utf-8"))}
    with labels_file.open(encoding="utf-8") as f:
        labels = {r["id"]: r for r in csv.DictReader(f)}
    print(f"{len(labels)} labeled runs from {labels_file.relative_to(ROOT)}, judge prompt {args.prompt}")

    ex = Executor()
    judge = create_judge(args.prompt)
    model = planner.default_model()
    rows, usage, t0 = [], [], time.time()
    for cid, lab in labels.items():
        prompt = format_judge_prompt(runs[cid], ex.layer, ex.policy, ex.data_from, ex.data_as_of)
        verdict, used = judge_one(judge, model, prompt)
        usage += used
        row = {"id": cid, "split": split_of(cid), "role": lab["role"], "question": lab["question"],
               "human": lab["label"], "human_category": lab["failure_category"],
               "human_comment": lab["comment"], **verdict}
        rows.append(row)
        mark = "  " if row["judge"] == row["human"] else "XX"
        print(f"{mark} {cid} [{row['split']}] human {row['human']:<4} judge {row['judge']:<5} {lab['question'][:60]}")

    scored = [r for r in rows if r["judge"] != "error"]
    summary = {"date": str(date.today()), "prompt": args.prompt, "model": models.describe(),
               "results_file": results_file.name, "judge_errors": len(rows) - len(scored),
               "dev": metrics([r for r in scored if r["split"] == "dev"]),
               "test": metrics([r for r in scored if r["split"] == "test"]),
               "all": metrics(scored), **trace.totals(usage),
               "seconds": round(time.time() - t0)}

    print("\nDisagreements (" + args.show + "):")
    for r in scored:
        if r["judge"] != r["human"] and (args.show == "all" or r["split"] == args.show):
            print(f"\n- {r['id']} [{r['role']}] {r['question']}\n"
                  f"  human: {r['human']} {r['human_category']} | {r['human_comment']}\n"
                  f"  judge: {r['judge']} {r['judge_category']} | {r['judge_reasoning']}")
    hidden = sum(r["judge"] != r["human"] and r["split"] == "test" for r in scored)
    if args.show == "dev" and hidden:
        print(f"\n({hidden} test-set disagreements hidden on purpose)")
    print("\n" + json.dumps({k: summary[k] for k in ["dev", "test", "all", "judge_errors",
                                                     "cost_usd", "seconds"]}, indent=1))

    out = ROOT / "evals" / "results" / f"judge_{args.prompt}_{date.today()}"
    with out.with_suffix(".csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    out.with_suffix(".json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(f"saved {out.with_suffix('.csv').relative_to(ROOT)} and .json")


if __name__ == "__main__":
    main()
