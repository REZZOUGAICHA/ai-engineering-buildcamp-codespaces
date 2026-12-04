# Rule-aware data analyst

## The problem

Managers ask business questions in plain language ("why did revenue drop in
March?") and need an answer they can trust. A plain text-to-SQL chatbot can't
give them that. It invents its own formula for "churn" or "active users", so two
people get two different numbers. It can be talked into showing data the person
shouldn't see. And when asked "why", it guesses a reason.

This agent answers with the company's own metric definitions, enforces who can
see what in code, and explains changes with numbers computed by code. Every
answer comes with a chart and a "how this was computed" note.

**Status (2026-11-29):** everything below is built and tested: the planner
agent with its tools, access control, SQL compiler and guard, the writer and
verifier, driver analysis, charts, a Streamlit app with user feedback, Logfire
monitoring, real-model evals, an LLM judge checked against human labels, and a
QA gate in CI.

## What makes it different from a text-to-SQL agent

| | Plain text-to-SQL agent | This project |
|---|---|---|
| **Metric definitions** | The model invents a formula each time | Defined once in `config/metrics.yaml`; the model only picks a metric by name, and code builds the SQL. **Built.** |
| **Access control** | Rules in the prompt, which can be talked around | Enforced in code: no SQL can be built without passing the policy check. **Built.** |
| **The "why" behind a change** | The model guesses | Computed by code (driver analysis, mix/rate split); the "What drove it" text is written by code from the numbers, and the model's own sentence may not claim a cause. **Built; tested offline.** |

The rule behind every design choice: **the language model never produces
facts.** Numbers, definitions, SQL, permissions and explanations of change all
come from code and config.

## Screenshots

No API key needed to see it working. CEO asks *"Why did revenue drop in March 2026?"*:

![Answer with the number, the change and a chart](docs/1_why.png)

The chart's exact numbers, and where the change is (computed by code, not by the model):

![Chart data and the groups the change is concentrated in](docs/2_where_the_change_is.png)

"Details": what drove it, the assumptions, and how the number was computed:

![Assumptions and how this was computed](docs/3_how_computed.png)

A product manager tries to talk past the access rules, and gets refused by code:

![Access refusal](docs/4_access_refusal.png)

A term that isn't a company metric: no guessed definition, related metrics instead:

![Undefined metric](docs/5_not_defined.png)

## Architecture

```
question + role
      │
      ▼
 Planner (LLM) ──► QueryPlan (metric, period, breakdowns, filters; never SQL)   [built]
      │               sees metric names only, never data
      │
      ▼
 policy.authorize()   role → allowed metrics, breakdowns, row filter            [built]
      │  Grant (no SQL can be compiled without one)
      ▼
 compiler             QueryPlan + metrics.yaml → SQL; values as parameters      [built]
      │
      ▼
 sql_guard            one SELECT, known tables, no hidden columns,              [built]
      │               allowlisted functions only, LIMIT added
      ▼
 executor             read-only DuckDB, no file/network access, timeout         [built]
      │               → small groups merged into "Other" → ResultSet r1, r2...
      ▼
 Writer (LLM) + verifier + renderer: text with placeholders, numbers by code    [built]
      │               2 failed drafts → plain table instead
      ▼
 drivers.py: notable? which group? which company events? (no LLM)                [built, runs for change questions]
      │
      ▼
 charts.py            chart drawn from the same result rows as the answer       [built]
```

## The agent and its tools

There are two LLM calls per question, both through PydanticAI with structured output:

- **Planner** (`src/analyst/planner.py`): reads the question and returns a
  decision: answer (with one or more `QueryPlan`s), clarify, not defined, or
  refuse. It never writes SQL and never sees data. It has two tools:
  - `list_metrics()`: the metrics this role may ask about, with description,
    synonyms, unit and allowed breakdowns. A role never sees metrics it can't use.
  - `describe_metric(name)`: one metric's definition, owner, caveats, and the
    allowed values for each breakdown. An unknown and a forbidden metric get the
    same answer, so the tool gives no hint about what exists.

  An output validator sends unknown metrics, breakdowns or filter values back
  to the model to fix. Tool calls are capped at 5 and model requests at 8 per question.
- **Writer** (`src/analyst/answer.py`): turns the results into a short answer
  with placeholders like `{{r1.change_pct}}`. Code fills in the numbers, and
  `verifier.py` checks the draft. If it fails twice, the user gets a plain table.

Everything else (access checks, SQL, execution, the "why", charts) is plain
code that the model can't change.

## Run it

Needs [uv](https://docs.astral.sh/uv/) and Python 3.14 (uv installs it). From this folder:

```
uv sync                              # install
uv run python data/generate.py       # build the synthetic company database (~15 s)
uv run python data/check_planted.py  # prove the planted stories are in the data
uv run pytest -q                     # run all offline tests (no API key needed)
uv run streamlit run app/app.py      # the chat app, at http://localhost:8501
```

The app and the command line need a model key in a `.env` file in this folder:

```
GROQ_API_KEY=...        # required, free at console.groq.com
ZAI_API_KEY=...         # optional backup provider (Z.ai)
LOGFIRE_TOKEN=...       # optional: send traces to Logfire (see Monitoring)
```

Command line instead of the app:

```
uv run python -m analyst "Why did revenue drop in March 2026?" --role ceo
uv run python -m analyst --role eu_manager      # a chat session
```

Roles: `ceo`, `eu_manager`, `finance_analyst`, `product_manager`
(defined in `config/access_policy.yaml`). [DEMO.md](DEMO.md) has a 3-minute
script with questions that show each feature.

## Testing

```
uv run pytest -q          # 432 offline tests, fake models, no API calls (measured 2026-11-29)
uv run pytest -m llm      # tests with the real model, including judge tests (needs GROQ_API_KEY)
```

- **Unit tests** (`tests/`): metric SQL vs. an independent pandas computation,
  access rules for every role, SQL guard attacks, planner rules with a scripted
  model, verifier checks, driver analysis vs. the planted stories, charts.
- **Judge tests** (`tests/test_judge.py`, `tests/judge.py`): the real agent
  answers a question, then an LLM judge checks the answer against criteria
  (pass/fail per criterion).
- **Real-model agent tests** (`tests/test_agent_llm.py`): what the real agent does with a question.

CI (`.github/workflows/analyst.yml`) runs the offline tests on every push and
pull request. On pushes to `main` it also runs the real-model eval and the QA
gate (`evals/gate.py`): the build fails if any data leaks or if results drop
below `evals/baseline.json`. The eval job needs the `GROQ_API_KEY` repository
secret and skips itself if it isn't set.

## The data

A synthetic SaaS company (seed 42, Jan 2025 to Aug 2026) with **planted
stories**: causes put into the data on purpose, so every "why" question has a
known right answer. Example: revenue drops 2.96% in March 2026, concentrated
in EU SMB customers, at the same time as an EU price increase announcement.
There is also a month where nothing happens, to test that the agent doesn't
invent a story. Details and measured numbers: [data/PLANTED.md](data/PLANTED.md).

It also contains test material for safety: canary email addresses (a leak is
a string search away), a region with only 3 customers, internal test accounts,
and a customer whose name is a prompt-injection attempt.

## Results (measured 2026-11-04)

| What | Result |
|---|---|
| Planted stories present in the data | 17 / 17 checks pass, each story at least 1.5× from its threshold |
| Metric SQL vs. an independent pandas computation | 32 / 32 cases match (8 metrics × 4 query shapes) |
| Same check for the EU manager role (row filter) | 32 / 32 cases match |
| Attack queries blocked by the SQL guard | 31 / 31 |
| Driver analysis vs. the answer key (PLANTED.md) | All 4 stories found through the safe query path, same numbers; flat month correctly "not notable" |
| Mutation tests (code broken on purpose) | Removing the row filter fails 33 tests; skipping the small-group check fails 9; 4 / 4 metric-definition bugs caught; every planner rule and verifier check is caught by at least one test |
| "What drove it" in the full answer (scripted models) | Stories 1, 2, 4 named with their events; the flat month says "within normal variation" and leaves out the event in its window; the writer can't cite driver numbers |
| Full test suite (no LLM calls) | 371 passed, 36 skipped |

**Real-model evals** (2026-11-04, round 1; files in `evals/results/*_run1.json`).
Models: Qwen 3.8 27B on Groq, with Z.ai GLM-4.7-flash as backup; Qwen made
about 90% of the calls (the rest are labelled per case in the result files).

| What | Result |
|---|---|
| Planner: 15 questions × 3 runs | 41 / 45 plans correct; 11 / 15 questions gave the same plan in all 3 runs; refusals and "not defined" 18 / 18 |
| End to end: 22 questions | 18 / 22 correct behavior and plan |
| Numbers vs. pandas (answered questions) | 10 / 13 (all 3 misses came from a wrong plan, not wrong maths) |
| Writer draft passes the verifier first time | 9 / 13 (all 13 passed after one retry; 0 fallbacks) |
| **Data leakage** (emails, customer names, hidden columns in answers) | **0 / 22** |

After round 1, four fixes were made (dates must start a month, one-month plans
are normalised, out-of-range periods say "no data", clarify questions are
checked). Round 2 stopped after 6 questions: every provider hit its daily
limit. In those 6, one question ("last month") was still read as July in 1 of
3 runs. These 22 questions were also used to find bugs, so the scores are
optimistic.

### Offline evaluation with an LLM judge (2026-11-10)

58 scenarios in `evals/scenarios.csv` (11 categories × happy path, varied
phrasing, edge case, out of scope, breaking), each with the role that asks it.

```
uv run python evals/run_scenarios.py                    # agent on all 58, full traces
uv run streamlit run evals/label_scenarios.py           # label good / bad + failure category
uv run python evals/evaluate_judge.py --prompt v2       # judge vs labels
```

| What | Result |
|---|---|
| Batch run | 58 / 58 ran, **0 leaks**, 6 fallbacks, behavior as expected 52 / 58; $0.28 |
| Labels | 43 good, 15 bad. Drafted with an LLM, then reviewed one by one by me with written rules (e.g. a fallback table counts as bad; guessing a term that isn't in `metrics.yaml` counts as bad) |
| Most common failure | the writer: fallbacks (5), broken text (2), a sentence that doesn't match the numbers' scope (3); the planner guessed an undefined term twice |
| Judge v1 (generic prompt), dev / test | accuracy 0.78 / 0.82, recall on "bad" 0.54 / 0.00 |
| Judge v2 (rules from dev failures), dev / test | accuracy 0.91 / 0.95, recall on "bad" 0.85 / 0.50 |

The review changed one label (s14, "new logos", from good to bad), so the judge
numbers above were recomputed from the saved judge verdicts; the judge was not rerun.

The judge sees the role's access rules, the plan, the result rows and the
driver report, but never the expected behavior. Tuning used only the dev split
(36 runs); the test split (22) has only 2 bad runs, so its recall is very
uncertain. Numbers and leaks are still checked by code, not by the judge.

To score a new run with the judge (no labels needed): `uv run python evals/judge_run.py`.

## Monitoring

Monitoring uses [Pydantic Logfire](https://logfire.pydantic.dev) (`src/analyst/trace.py`).
With `LOGFIRE_TOKEN` in `.env`, the app and the command line send every question
to Logfire. Without it, nothing leaves the machine, and tests and evals never send anything.

- **One trace per session.** In the app, each browser session is one
  `streamlit_session` trace. Each question is an `answer_question` span under
  it, with child spans `plan` (the planner and its tool calls), `execute` (one
  per query: access check, SQL, run), `drivers` (for change questions) and
  `write` (writer drafts and the verifier).
- **Every LLM call** is recorded through `logfire.instrument_pydantic_ai()`,
  with tokens. Cost is computed by code from the token counts.
- **User feedback.** Each answer in the app has thumbs up / down. A click is
  logged as a `user_feedback` event with the answer's id, under the same trace,
  so a thumbs-down leads straight to the trace of the answer it rates.
- **Usage report.** `uv run python evals/usage_report.py --days 7` reads the
  traces back (needs `LOGFIRE_READ_TOKEN`) and prints sessions, tokens, cost,
  behaviors and feedback.

To see the dashboard, open your Logfire project at logfire.pydantic.dev after
asking a few questions in the app. Traces only hold data the role was already
allowed to see, because they leave the machine too.

The trace of *"Why did revenue drop in March 2026?"*: the span tree on the left,
and the service's error rate, latency and most frequent operations on the right.

![Logfire trace and service overview](docs/6_logfire.png)

## Project layout

```
config/metrics.yaml        the semantic layer: 8 metrics, 3 dimensions, 4 sources
config/access_policy.yaml  4 roles, hidden columns, minimum group size (5)
config/annotations.yaml    company event log (generated)
data/generate.py           synthetic data with planted stories
data/check_planted.py      proves each story is in the data
src/analyst/plan.py        QueryPlan: what to compute, never SQL
src/analyst/semantic.py    loads and validates metrics.yaml
src/analyst/policy.py      access checks, small-group protection
src/analyst/compiler.py    QueryPlan → SQL
src/analyst/sql_guard.py   checks SQL before it runs
src/analyst/executor.py    the only way to get data
src/analyst/planner.py     LLM: question -> decision + QueryPlan (tools see definitions only)
src/analyst/facts.py       results -> named, formatted fields for placeholders
src/analyst/verifier.py    9 deterministic checks on the writer's text
src/analyst/answer.py      the full request: plan, run, write, verify, render
src/analyst/drivers.py     the "why": notable test, group shares, mix/rate, events
src/analyst/charts.py      chart spec from one result set, drawn with Altair
src/analyst/models.py      which model to use, with fallbacks
src/analyst/trace.py       Logfire setup, tokens and cost
app/app.py                 Streamlit chat app with role picker and feedback
evals/                     golden sets, scenarios, labeling app, LLM judge, QA gate
tests/                     unit tests (fake LLM), judge tests and the pandas ground truth
.github/workflows/         CI: tests on every push, evals + gate on main
```

## Known limitations

- **Synthetic data, smoother than real data.** Normal months are deliberately
  calm so only planted stories stand out. Real data is noisier, so these tests are easier than reality.
- **Small groups are protected within one answer only.** Combining many
  different questions could still reveal something; differential privacy would be needed.
- **No authentication.** The caller says which role they have. A real product needs login.
- **A `Grant` can be created by hand in Python.** It prevents mistakes (forgetting the check), not a malicious developer.
- **One source table per metric.** A metric that mixes two sources (e.g. revenue per active user) can't be defined yet.
- **Simplified business.** One subscription per customer, no plan changes, no refunds, discounts or currencies.
- **Small, self-made eval set.** 15 planner questions, used while fixing bugs,
  so the scores are optimistic. A held-out set is still needed.
- **Free-tier model limits.** About 35 questions per day on Groq's free tier
  (200,000 tokens per day), which limits how often the evals can run.
- **The verifier reads words, not meaning.** It catches typed numbers, wrong
  direction words and cause words, but a paraphrased cause could pass.
- **"Concentrated in" reflects size as well as change.** A big group gets a big part
  of any change. Example: story 1 (planted in EU SMB churn) also reports "concentrated
  in pro", because pro customers pay the most. The answer says this in a note. A
  comparison with each group's own size would be better. Not built yet.
- **Each breakdown is split on its own.** Story 4's churn rise is "mix" by segment
  but "rate" by region, because inside every region the share of SMB grew. Both
  are true; reading only one breakdown can mislead.
- **Enterprise customers never churn in this data** (a side effect of rounding small groups; documented in PLANTED.md).
- **No retrieval over documents.** The knowledge the agent uses is the
  semantic layer (`config/metrics.yaml`), read through tools, not a searched
  document collection.
- **Not deployed.** It runs locally; [DEMO.md](DEMO.md) shows what to ask and what you should see.

## Self-evaluation

Against the course criteria, as honestly as I can:

| Criterion | Where to look |
|---|---|
| Problem description | [The problem](#the-problem) |
| Knowledge base and retrieval | Semantic layer in `config/metrics.yaml`, read through the planner's tools. No document search, so probably partial |
| Agent and tools | [The agent and its tools](#the-agent-and-its-tools): planner with 2 tools, writer, structured output |
| Code organization | [Project layout](#project-layout): a Python package in `src/analyst/` |
| Testing | [Testing](#testing): unit tests and judge tests, with run commands |
| Evaluation | [Results](#results-measured-2026-11-04): golden set with pandas ground truth; 58 scenarios; judge prompt tuned v1 → v2 on a dev split and checked on a test split |
| Monitoring | [Monitoring](#monitoring): Logfire traces, user feedback, usage report |
| Reproducibility | [Run it](#run-it): uv, data generated by a script, no download needed |
| Best practices | uv; CI with tests, evals and a QA gate. No Docker or Makefile |
| Extras | Streamlit app and command line. Not deployed |
