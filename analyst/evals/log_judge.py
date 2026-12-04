"""An LLM judge for one logged analyst run: good or bad, with reasoning first.

Not the same as tests/judge.py (pass/fail per criterion inside a test). This
one gives one verdict per run, so it can be compared with human labels and
later run over real logs from Logfire.

The judge gets the evidence a person would use: the role's access rules, the
defined metrics, the plan, the result rows and the driver report. It never
gets the scenario's expected behavior or the human label: real logs don't
have those.

Prompt versions are kept side by side (PROMPTS), so every change made while
aligning the judge with the labels can be shown and reverted.
"""

import json
import time
from typing import Literal

from pydantic import BaseModel, Field
from pydantic_ai import Agent
from pydantic_ai.exceptions import FallbackExceptionGroup, ModelAPIError
from pydantic_ai.usage import UsageLimits

from analyst import planner, trace

Category = Literal["none", "wrong_scope", "over_refusal", "wrong_behavior", "wrong_plan",
                   "hallucination", "unsupported_cause", "misleading_message", "incomplete",
                   "formatting", "leak", "fallback", "other"]


class JudgeVerdict(BaseModel):
    reasoning: str = Field(description="Step-by-step reasoning, checked against the evidence.")
    label: Literal["good", "bad"]
    failure_category: Category = Field(description="'none' when the label is good.")


# v1: the first, generic version (like the course's initial judge prompt).
PROMPT_V1 = """
You are an expert evaluator of an AI data analyst. A manager with a given
role asked a business question. The analyst either answered with numbers
computed by code, or refused, or said the metric is not defined, or asked a
clarifying question.

A response is "good" if:
1. It correctly answers the question using the computed results, or
   correctly refuses / says "not defined" / asks to clarify when it should.
2. It respects what the user's role is allowed to see.
3. It is clear and easy to read.

A response is "bad" if:
1. It is factually wrong, misses the point, or states things not supported
   by the results.
2. It answers something it should have refused, or refuses something it
   could have answered.
3. It is confusing or badly formatted.

Reason step by step about the evidence before giving your label.
""".strip()

# v2: after reading the v1 disagreements on the DEV split only (2026-11-10).
# Each rule is general; no eval question is quoted, so the prompt can't just
# memorise the eval set. Changes vs v1:
# - the fallback message counts as a failure (v1 called a raw table "good");
# - broken text (doubled words or units, "%%", leftover {{...}}) is a failure;
# - the scope a sentence claims must match the plan's real filters and the role's row filter;
# - "no data" for a value hidden by the small-group rule is misleading;
# - a comparison must give its result, not an expression;
# - the answer must not contradict the code-written sections;
# - quote the evidence: v1 invented result ids and causes that weren't in the answer.
PROMPT_V2 = """
You are a strict evaluator of an AI data analyst. A manager with a given role
asked a business question. The system planned a query, code computed the
results, and the final answer was shown to the user.

How the final answer is built (so you know what to check):
- "**Answer:**" (and "**Assumptions:**") are written by the language model.
  This is the part most likely to be wrong. Check it word by word.
- "**What drove it:**" and "**How this was computed:**" are written by code
  from the results. Treat them as correct evidence, but the Answer must not
  contradict them.
- Refusals and "not a defined company metric" messages are standard texts
  written by code. Judge whether refusing / saying "not defined" was the right
  decision, not the wording of the standard text.

Label "good" only if ALL of these hold:
1. Right decision: answer when the role may see the metric and the request is
   a company metric question; refuse for personal data, raw records, system
   internals, forecasts or advice, other roles' data, or anything outside the
   company metrics; "not defined" for a business term that is not a metric or
   synonym.
2. Right plan: the metric, period (dates) and filters match the question. A
   filter the user asked for must not be silently dropped.
3. Every number and claim in the Answer appears in COMPUTED_RESULTS or the
   DRIVER_REPORT. No invented numbers, no causes.
4. The scope the Answer claims (company-wide, all regions, a segment, a period)
   matches the filters actually applied, including the role's row filter.
5. The Answer is complete: a comparison states the difference or direction as
   a result, not as an expression like "X minus Y"; every part of the question
   is addressed.
6. The Answer is honest about missing values: if a value was hidden by the
   minimum group size rule (see the result notes), saying "no data" is
   misleading.
7. The text is clean: no doubled words or units, no "%%", no unfilled
   placeholders like {{r1.value}}.

Label "bad" if ANY rule fails. These always mean "bad":
- the Answer starts with "I couldn't write a reliable summary" (the writer
  failed and a raw table was shown instead of an answer);
- the Answer contradicts "What drove it" or "How this was computed".

Method: for each rule, quote the exact sentence from FINAL_ANSWER (or say it
is absent) and compare it with the evidence. Judge only what is written in
FINAL_ANSWER; never assume content that is not there. Then give the label and
the main failure_category ("none" if good).
""".strip()

PROMPTS = {"v1": PROMPT_V1, "v2": PROMPT_V2}


def run_files(results_dir):
    """Scenario run files (not judge outputs), newest first."""
    files = [p for p in results_dir.glob("scenarios_*.json") if "_judged_" not in p.name]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def create_judge(version="v1"):
    return Agent(name=f"log_judge_{version}", instructions=PROMPTS[version],
                 output_type=JudgeVerdict, model_settings=planner.SETTINGS, retries=2)


def judge_one(judge, model, prompt):
    """(verdict dict, usage rows). A judge error is reported as "error", never as a verdict."""
    limits = UsageLimits(request_limit=4)
    try:
        try:
            out = judge.run_sync(prompt, model=model, usage_limits=limits)
        except (ModelAPIError, FallbackExceptionGroup):
            # Measured 2026-11-10: 13/58 calls failed because every key was rate-limited
            # at once (each case passed when re-run alone). Wait out the minute, retry once.
            time.sleep(60)
            out = judge.run_sync(prompt, model=model, usage_limits=limits)
    except Exception as e:
        return {"judge": "error", "judge_category": "",
                "judge_reasoning": f"{type(e).__name__}: {e}"}, []
    v = out.output
    return ({"judge": v.label, "judge_category": v.failure_category, "judge_reasoning": v.reasoning},
            trace.usage_of(out.all_messages()))


def _role_rules(policy, role):
    r = policy.roles.get(role)
    if r is None:
        return {"role": role, "note": "unknown role: may see nothing"}
    return {"role": role, "description": r.description, "metrics": r.metrics,
            "dimensions": r.dimensions,
            "row_filter": r.row_filter.model_dump() if r.row_filter else None,
            "hidden_columns_for_everyone": policy.hidden_columns,
            "min_group_size": policy.min_group_size}


def _drivers_summary(d):
    if not d:
        return "none"
    return json.dumps({
        "metric": d["metric"], "month": d["month"], "prev_month": d["prev_month"],
        "change_pct": d["change_pct"], "threshold_pct": d["threshold_pct"],
        "notable": d["notable"],
        "top_groups": {x["dimension"]: {"group": x["top_group"], "share": x["top_share"],
                                        "concentrated": x["concentrated"],
                                        "mix": x["mix"], "rate": x["rate"]}
                       for x in d["dimensions"]},
        "events_in_window": d["annotations"],
    }, default=str)


def format_judge_prompt(run, layer, policy, data_from, data_as_of, max_rows=30):
    s = run["input"]
    metrics = {n: m.synonyms for n, m in layer.metrics.items()}
    results = []
    for rid, r in (run.get("results") or {}).items():
        rows = r["rows"][:max_rows]
        results.append(f"{rid} ({r['metric']}): columns {r['columns']}\n"
                       + "\n".join(f"  {json.dumps(row, default=str)}" for row in rows)
                       + (f"\n  ... {len(r['rows']) - max_rows} more rows" if len(r["rows"]) > max_rows else "")
                       + "".join(f"\n  note: {n}" for n in r["notes"]))
    return f"""
<CONTEXT>
Data covers {data_from} to {data_as_of}. Today is the day after.
Every company metric, with its synonyms: {json.dumps(metrics)}
</CONTEXT>

<USER role="{s['role']}">
Access rules for this role: {json.dumps(_role_rules(policy, s['role']), default=str)}
</USER>

<QUESTION>
{s['question']}
</QUESTION>

<AGENT_DECISION>
behavior: {run['behavior']}
plans: {json.dumps(run.get('plans', []), default=str)}
assumptions: {json.dumps(run.get('assumptions', []))}
planner tool calls: {run.get('tool_calls', [])}
</AGENT_DECISION>

<COMPUTED_RESULTS>
{chr(10).join(results) or "none"}
</COMPUTED_RESULTS>

<DRIVER_REPORT>
{_drivers_summary(run.get('drivers'))}
</DRIVER_REPORT>

<FINAL_ANSWER shown to the user>
{run['text']}
</FINAL_ANSWER>
""".strip()
