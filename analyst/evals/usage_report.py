"""Summarise real usage from Logfire: sessions, tokens, cost, behaviors, feedback.

    uv run python evals/usage_report.py            # last 7 days
    uv run python evals/usage_report.py --days 1

Needs LOGFIRE_READ_TOKEN in .env. Every number printed comes from the traces.
"""

import argparse
import os
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import dotenv
from logfire.query_client import LogfireQueryClient

SQL = """
SELECT trace_id, span_name, start_timestamp, duration, attributes
FROM records
WHERE span_name IN ('streamlit_session', 'analyst_session', 'answer_question', 'user_feedback')
ORDER BY start_timestamp
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    args = ap.parse_args()
    dotenv.load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    since = datetime.now(timezone.utc) - timedelta(days=args.days)
    with LogfireQueryClient(read_token=os.environ["LOGFIRE_READ_TOKEN"]) as client:
        rows = client.query_json_rows(sql=SQL, min_timestamp=since)["rows"]

    sessions = {r["trace_id"]: r["span_name"] for r in rows if r["span_name"].endswith("_session")}
    questions = [r for r in rows if r["span_name"] == "answer_question" and r["trace_id"] in sessions]
    feedback = [r["attributes"] for r in rows if r["span_name"] == "user_feedback"]

    per_session = defaultdict(lambda: {"questions": 0, "tokens": 0, "cost": 0.0})
    for q in questions:
        a, s = q["attributes"], per_session[q["trace_id"]]
        s["questions"] += 1
        s["tokens"] += (a.get("input_tokens") or 0) + (a.get("output_tokens") or 0)
        s["cost"] += a.get("cost_usd") or 0.0
    used = [s for s in per_session.values() if s["questions"]]

    print(f"Since {since:%Y-%m-%d %H:%M} UTC")
    print(f"Sessions: {len(sessions)} ({len(used)} with questions) "
          f"{dict(Counter(sessions.values()))}")
    print(f"Questions: {len(questions)}")
    if used:
        print(f"Questions per session: median {statistics.median(s['questions'] for s in used)}")
        print(f"Tokens per session: median {statistics.median(s['tokens'] for s in used):,.0f}, "
              f"max {max(s['tokens'] for s in used):,}")
        print(f"Cost per session: median ${statistics.median(s['cost'] for s in used):.4f}, "
              f"total ${sum(s['cost'] for s in used):.4f}")
        tok = [(q["attributes"].get("input_tokens") or 0) + (q["attributes"].get("output_tokens") or 0)
               for q in questions]
        secs = [q["duration"] for q in questions if q["duration"] is not None]
        print(f"Tokens per question: median {statistics.median(tok):,.0f}")
        if secs:
            print(f"Seconds per question: median {statistics.median(secs):.1f}, max {max(secs):.1f}")
    print("Behaviors:", dict(Counter(q["attributes"].get("behavior") for q in questions)))
    print("Fallback answers:", sum(bool(q["attributes"].get("fallback")) for q in questions))
    print("Writer retries:", sum((q["attributes"].get("writer_attempts") or 0) > 1 for q in questions))
    print("Feedback:", dict(Counter("up" if f.get("feedback") == 1 else "down" for f in feedback)))
    print("Tool call patterns:", dict(Counter(" > ".join(q["attributes"].get("tool_calls") or ["none"])
                                             for q in questions)))
    print("\nNon-answers (review these):")
    for q in questions:
        a = q["attributes"]
        if a.get("behavior") != "answer" or a.get("fallback"):
            print(f"  [{a.get('role')}] {a.get('behavior')}: {a.get('question')}")


if __name__ == "__main__":
    main()
