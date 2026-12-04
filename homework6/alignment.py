"""Compare the judge's labels (results_judged.json) with the human labels (labels.csv).

"bad" is the positive class: the judge's job is to catch bad answers.
"""

import csv
import json
import sys

# usage: python alignment.py [results_judged.json | results_judged_v2.json]
path = sys.argv[1] if len(sys.argv) > 1 else "results_judged.json"
judged = json.load(open(path, encoding="utf-8"))
labels = {r["question"]: r for r in csv.DictReader(open("labels.csv", encoding="utf-8-sig"))}

tp = fp = fn = tn = 0
for r in judged:
    human, judge = labels[r["question"]]["label"], r["judge_label"]
    tp += human == "bad" and judge == "bad"
    fp += human == "good" and judge == "bad"
    fn += human == "bad" and judge == "good"
    tn += human == "good" and judge == "good"

total = tp + fp + fn + tn
print(f"TP={tp} FP={fp} FN={fn} TN={tn} total={total}  disagreements={fp + fn}")
print(f"accuracy  = {(tp + tn) / total:.2f}")
print(f"precision = {tp / (tp + fp):.2f}")
print(f"recall    = {tp / (tp + fn):.2f}")

almond = next(r for r in judged if "almond" in r["question"])
print("\nAlmond milk scenario")
print("human:", labels[almond["question"]]["label"], "| judge:", almond["judge_label"])
print("judge reasoning:", almond["judge_reasoning"])
