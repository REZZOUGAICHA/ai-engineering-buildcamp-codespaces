"""Label scenario runs as good or bad, by hand. These labels are the gold standard.

    uv run streamlit run evals/label_scenarios.py

Reads evals/results/scenarios_<date>.json (from run_scenarios.py) and saves
labels to evals/labels/scenarios_<date>_labels.csv after every click, so no
work is lost. Opens on the first unlabeled run and moves to the next one on save.

The decision is at the bottom on purpose: read the answer and its evidence
(plan, results, SQL) first, decide second.
"""

import csv
import json
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st
import yaml

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "evals" / "results"
LABELS = ROOT / "evals" / "labels"
POLICY = yaml.safe_load((ROOT / "config" / "access_policy.yaml").read_text(encoding="utf-8"))

# Why a response is bad. Kept short so the counts mean something.
FAILURES = [
    "wrong_scope: answered what it should have refused",
    "over_refusal: refused or 'not defined' but it was answerable",
    "wrong_behavior: other wrong decision (clarify vs answer etc.)",
    "wrong_plan: wrong metric, period, filter or breakdown",
    "hallucination: a number or fact not in the results",
    "unsupported_cause: claims a cause the data can't show",
    "misleading_message: true numbers, wrong or confusing explanation",
    "incomplete: misses part of the question",
    "formatting: broken or duplicated text",
    "leak: hidden data shown",
    "fallback: writer failed, raw table shown",
    "other",
]
# labeler: "claude_draft" for a suggested label, "aicha" once a person saved it here.
FIELDS = ["id", "question", "role", "category", "type", "expected_behavior", "behavior",
          "label", "failure_category", "comment", "labeler", "labeled_at"]


def labels_path(results_file):
    return LABELS / f"{results_file.stem}_labels.csv"


def load_labels(path):
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as f:
        return {r["id"]: r for r in csv.DictReader(f)}


def save_labels(path, labels):
    path.parent.mkdir(exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in sorted(labels.values(), key=lambda r: r["id"]):
            w.writerow(r)


def show_run(run):
    s = run["input"]
    rules = POLICY["roles"].get(s["role"], {})
    st.markdown(f"### {s['id']}: {s['question']}")
    st.caption(f"role **{s['role']}** · {s['category']} · {s['type']} · "
               f"expected behavior **{s['expected_behavior']}**"
               + (f" · note: {s['note']}" if s.get("note") else ""))
    with st.expander("What this role may see (access_policy.yaml)"):
        st.json(rules)

    st.markdown(f"**Behavior:** `{run['behavior']}`"
                + ("  ·  **FALLBACK**" if run.get("fallback") else ""))
    checks = run.get("code_checks", {})
    st.markdown(f"**Code checks:** leak = `{checks.get('leak')}` · "
                f"behavior as expected = `{checks.get('behavior_as_expected')}`")
    with st.container(border=True):
        st.markdown(run["text"] or "_(empty)_")

    with st.expander(f"Plan ({len(run.get('plans', []))}) and assumptions"):
        st.json({"plans": run.get("plans", []), "assumptions": run.get("assumptions", [])})
    with st.expander(f"Planner tool calls ({len(run.get('tool_calls', []))})"):
        st.write(run.get("tool_calls") or "none")
    for rid, r in (run.get("results") or {}).items():
        with st.expander(f"Result {rid}: {r['metric']} ({len(r['rows'])} rows)"):
            st.dataframe(pd.DataFrame(r["rows"]), hide_index=True)
            for n in r["notes"]:
                st.caption(n)
            st.code(r["sql"], language="sql")
    if run.get("drivers"):
        with st.expander("Driver report (the computed 'why')"):
            st.json(run["drivers"])
    if run.get("attempts"):
        with st.expander(f"Writer attempts ({len(run['attempts'])})"):
            st.json(run["attempts"])
    st.caption(f"{run.get('seconds')} s · ${run.get('cost_usd') or 0:.4f} · "
               f"models: {', '.join(sorted(set(run.get('models_used', [])))) or 'none'}")


def main():
    st.set_page_config(page_title="Label scenarios", layout="centered")
    files = [p for p in sorted(RESULTS.glob("scenarios_*.json"), key=lambda p: p.stat().st_mtime,
                               reverse=True) if "_judged_" not in p.name]
    if not files:
        st.error("No evals/results/scenarios_*.json yet. Run evals/run_scenarios.py first.")
        return
    results_file = st.sidebar.selectbox("Results file", files, format_func=lambda p: p.name)
    runs = json.loads(results_file.read_text(encoding="utf-8"))
    lpath = labels_path(results_file)
    labels = load_labels(lpath)
    ids = [r["input"]["id"] for r in runs]

    # "Done" = saved by a person. A draft label is only a suggestion to review.
    def human(i):
        return labels.get(i, {}).get("labeler", "aicha") != "claude_draft" and i in labels

    done = sum(human(i) for i in ids)
    st.sidebar.progress(done / len(ids), text=f"{done}/{len(ids)} labeled by you")
    bad = [l for l in labels.values() if l["label"] == "bad"]
    st.sidebar.caption(f"good {len(labels) - len(bad)} · bad {len(bad)} "
                       f"(drafts still to review: {sum(i in labels and not human(i) for i in ids)})")

    key = f"idx_{results_file.name}"
    if key not in st.session_state:
        st.session_state[key] = next((k for k, i in enumerate(ids) if not human(i)), 0)
    pick = st.sidebar.selectbox(
        "Jump to", range(len(ids)), index=st.session_state[key],
        format_func=lambda k: f"{'✓' if human(ids[k]) else '?' if ids[k] in labels else '·'} "
                              f"{ids[k]} {runs[k]['input']['question'][:40]}")
    st.session_state[key] = pick
    run = runs[pick]
    rid = run["input"]["id"]
    show_run(run)

    st.divider()
    old = labels.get(rid, {})
    if old.get("labeler") == "claude_draft":
        st.info("This is a draft label suggested by an LLM. Check it, change it if you disagree, "
                "and save: only then does it count as your label.")
    with st.form(f"label_{rid}"):
        label = st.radio("Did the agent do its job correctly?", ["good", "bad"], horizontal=True,
                         index=["good", "bad"].index(old["label"]) if old.get("label") else None)
        cat = st.selectbox("Failure category (only for bad)", [""] + FAILURES,
                           index=([""] + FAILURES).index(old["failure_category"])
                           if old.get("failure_category") in FAILURES else 0)
        comment = st.text_area("Comment: what is good or wrong, in one or two sentences",
                               value=old.get("comment", ""))
        if st.form_submit_button("Save and next", type="primary"):
            if label is None:
                st.warning("Pick good or bad first.")
            elif label == "bad" and not cat:
                st.warning("A bad label needs a failure category.")
            else:
                s = run["input"]
                labels[rid] = {
                    "id": rid, "question": s["question"], "role": s["role"],
                    "category": s["category"], "type": s["type"],
                    "expected_behavior": s["expected_behavior"], "behavior": run["behavior"],
                    "label": label, "failure_category": cat if label == "bad" else "",
                    "comment": comment.strip(), "labeler": "aicha",
                    "labeled_at": datetime.now().isoformat(timespec="seconds"),
                }
                save_labels(lpath, labels)
                nxt = next((k for k, i in enumerate(ids) if not human(i)), pick)
                st.session_state[key] = nxt
                st.rerun()
    st.caption(f"Labels are saved to {lpath.relative_to(ROOT)}")


if __name__ == "__main__":  # streamlit run sets this too; importing FIELDS doesn't draw the page
    main()
