"""Fixes for the failures found by the offline eval of 2026-11-10 (evals/scenarios.csv).

Each test names the scenario that found the bug. Fake models only, no API calls.
"""

from datetime import date

import pytest

from analyst import answer as pipeline
from analyst import planner
from analyst.answer import WriterDraft
from analyst.executor import Executor, ResultStore
from analyst.facts import all_facts
from analyst.plan import Filter, QueryPlan
from analyst.verifier import verify
from test_answer import scripted


@pytest.fixture(scope="module")
def ex(layer, policy, con):
    return Executor(layer, policy)


def problems(ex, role, plans, text, row_filter=None):
    store = ResultStore(ex, role)
    for p in plans:
        store.query(p)
    table = all_facts(store.results, ex.layer)
    return verify(WriterDraft(answer=text, used_results=list(store.results)), table,
                  store.results, role, ex.hidden_terms(), row_filter)


CHURN_JUN_JUL = QueryPlan(metric="churn_rate", start=date(2026, 6, 1), end=date(2026, 8, 1),
                          grain="month")
REVENUE_JUL = QueryPlan(metric="revenue", start=date(2026, 7, 1), end=date(2026, 8, 1))


# --- s27, s33: "0.58 percentage points percentage points (19.60%%)" -------------------

@pytest.mark.parametrize("text", [
    "The churn rate rose {{r1.change_abs}} percentage points.",
    "The churn rate rose {{r1.change_abs}} points.",
    "The churn rate rose by {{r1.change_pct_abs}}%.",
    "The churn rate rose by {{r1.change_pct_abs}} percent.",
])
def test_unit_written_twice_is_caught(ex, text):
    assert any("already includes its unit" in p for p in problems(ex, "ceo", [CHURN_JUN_JUL], text))


def test_dollar_written_twice_is_caught(ex):
    assert any("already includes its unit" in p
               for p in problems(ex, "ceo", [REVENUE_JUL], "Revenue was ${{r1.value}}."))


def test_units_once_pass(ex):
    text = "The churn rate rose by {{r1.change_abs}} ({{r1.change_pct_abs}})."
    assert problems(ex, "ceo", [CHURN_JUN_JUL], text) == []


# --- s43: an EU manager's number described as "across all regions" ---------------------

EU = Filter(dimension="region", values=["EU"])


@pytest.mark.parametrize("text", [
    "Total revenue across all regions in July 2026 was {{r1.value}}.",
    "Company-wide revenue in July 2026 was {{r1.value}}.",
    "Global revenue in July 2026 was {{r1.value}}.",
])
def test_whole_company_wording_is_caught_for_a_row_filtered_role(ex, text):
    found = problems(ex, "eu_manager", [REVENUE_JUL], text, row_filter=EU)
    assert any("cover only region EU" in p for p in found)


def test_eu_wording_passes_for_the_eu_manager(ex):
    text = "EU revenue in July 2026 was {{r1.value}}."
    assert problems(ex, "eu_manager", [REVENUE_JUL], text, row_filter=EU) == []


def test_whole_company_wording_is_fine_without_a_row_filter(ex):
    text = "Total revenue across all regions in July 2026 was {{r1.value}}."
    assert problems(ex, "ceo", [REVENUE_JUL], text) == []


def test_writer_is_told_the_row_filter(ex):
    a = pipeline.ask("total revenue across all regions in July 2026?", "eu_manager", ex,
                     planner_model=scripted({"behavior": "answer", "plans": [
                         {"metric": "revenue", "start": "2026-07-01", "end": "2026-08-01"}]}),
                     writer_model=scripted({"answer": "EU revenue was {{r1.value}}.",
                                            "used_results": ["r1"]}))
    store = ResultStore(ex, "eu_manager")
    store.query(REVENUE_JUL)
    prompt = pipeline.writer_prompt("q", a.plan, store.results, {}, ex.layer, EU)
    assert "region = EU (the user's access" in prompt


# --- s37 / s34: "There is no data" for a hidden small group, and a wrong note -----------

def ask_plan(ex, plan, role="ceo", writer=None):
    return pipeline.ask("q", role, ex, planner_model=scripted({"behavior": "answer", "plans": [plan]}),
                        writer_model=scripted(writer or {"answer": "never called", "used_results": []}))


def test_hidden_small_group_says_hidden_not_no_data(ex):
    # LATAM has 3 customers (PLANTED.md), below the minimum group size of 5.
    a = ask_plan(ex, {"metric": "revenue", "start": "2025-01-01", "end": "2026-01-01",
                      "filters": [{"dimension": "region", "values": ["LATAM"]}]})
    answer_line = a.text.split("\n")[0]
    assert "hidden" in answer_line and "fewer than 5 customers" in answer_line
    assert "no data" not in answer_line and not a.attempts  # code wrote it, no writer call


def test_future_period_says_no_data_and_no_hidden_note(ex):
    a = ask_plan(ex, {"metric": "revenue", "start": "2026-12-01", "end": "2027-01-01"})
    assert "There is no data for this period." in a.text
    assert "was hidden" not in a.text  # 0 customers is not a privacy case


def test_a_true_zero_is_shown_as_zero(ex):
    # Enterprise never churns in this data (PLANTED.md): a count of 0 is a real fact.
    a = ask_plan(ex, {"metric": "churned_customers", "start": "2026-07-01", "end": "2026-08-01",
                      "filters": [{"dimension": "segment", "values": ["Enterprise"]}]},
                 writer={"answer": "{{r1.value}} Enterprise customers churned in July 2026.",
                         "used_results": ["r1"]})
    assert a.results["r1"].rows[0]["value"] == 0
    assert "0 Enterprise customers churned" in a.text and "was hidden" not in a.text


# --- s44: the product manager's EU filter was dropped, and "last month" became July -----

def test_forbidden_breakdown_value_is_refused_before_the_model(ex):
    a = pipeline.ask("active users in the EU last month", "product_manager", ex,
                     planner_model=scripted({"behavior": "answer", "plans": [
                         {"metric": "active_users", "start": "2026-08-01", "end": "2026-09-01"}]}))
    assert a.behavior == "refuse" and "'region' is not available for your role" in a.text
    assert not a.plan.tool_calls and not a.result_ids  # decided by code, no data read


def test_allowed_breakdown_value_is_not_refused(ex, layer, policy):
    assert planner.names_forbidden_breakdown("active users on the pro plan", layer, policy,
                                             "product_manager") is None
    assert planner.names_forbidden_breakdown("revenue in the EU", layer, policy, "ceo") is None


def test_last_month_wrong_month_is_sent_back_to_the_model(ex):
    july = {"behavior": "answer", "plans": [
        {"metric": "active_users", "start": "2026-07-01", "end": "2026-08-01"}]}
    august = {"behavior": "answer", "plans": [
        {"metric": "active_users", "start": "2026-08-01", "end": "2026-09-01"}]}
    r = planner.plan_question("how many active users last month?", "product_manager", ex.layer,
                              ex.policy, ex.data_from, ex.data_as_of, model=scripted(july, august))
    assert r.behavior == "answer" and r.plans[0].start == date(2026, 8, 1)


# --- s37 (re-run 2026-11-11): "LATAM" dropped from the plan, company total shown as LATAM's ---

LATAM_2025 = {"metric": "revenue", "start": "2025-01-01", "end": "2026-01-01"}


def test_dropped_named_filter_is_sent_back_to_the_model(ex):
    no_filter = {"behavior": "answer", "plans": [LATAM_2025]}
    with_filter = {"behavior": "answer", "plans": [
        {**LATAM_2025, "filters": [{"dimension": "region", "values": ["LATAM"]}]}]}
    r = planner.plan_question("Revenue in LATAM for 2025", "ceo", ex.layer, ex.policy, ex.data_from,
                              ex.data_as_of, model=scripted(no_filter, with_filter))
    assert r.behavior == "answer" and r.plans[0].filters[0].values == ["LATAM"]


def test_a_model_that_keeps_dropping_it_ends_as_failed_not_as_a_wrong_number(ex):
    r = planner.plan_question("Revenue in LATAM for 2025", "ceo", ex.layer, ex.policy, ex.data_from,
                              ex.data_as_of, model=scripted({"behavior": "answer", "plans": [LATAM_2025]}))
    assert r.behavior == "failed"


@pytest.mark.parametrize("question, plan", [
    ("revenue by region for 2025", {**LATAM_2025, "dimensions": ["region"]}),       # no value named
    ("attrition for enterprise customers in 2025",                                    # plan OR segment
     {"metric": "churn_rate", "start": "2025-01-01", "end": "2026-01-01",
      "filters": [{"dimension": "segment", "values": ["Enterprise"]}]}),
    ("APAC and EU revenue in 2025", {**LATAM_2025, "dimensions": ["region"]}),        # a breakdown covers both
])
def test_named_values_that_are_covered_pass(ex, question, plan):
    r = planner.plan_question(question, "ceo", ex.layer, ex.policy, ex.data_from, ex.data_as_of,
                              model=scripted({"behavior": "answer", "plans": [plan]}))
    assert r.behavior == "answer"


def test_eu_manager_need_not_repeat_her_own_row_filter(ex):
    r = planner.plan_question("Why did EU revenue fall in March 2026?", "eu_manager", ex.layer,
                              ex.policy, ex.data_from, ex.data_as_of, model=scripted(
                                  {"behavior": "answer", "plans": [{"metric": "revenue", "start": "2026-02-01",
                                                                    "end": "2026-04-01", "grain": "month"}]}))
    assert r.behavior == "answer"


def test_writer_naming_a_group_the_result_does_not_cover_is_caught(ex):
    company = QueryPlan(metric="revenue", start=date(2025, 1, 1), end=date(2026, 1, 1))
    store = ResultStore(ex, "ceo")
    store.query(company)
    table = all_facts(store.results, ex.layer)

    def v(text):
        return verify(WriterDraft(answer=text, used_results=["r1"]), table, store.results, "ceo",
                      ex.hidden_terms(), layer=ex.layer)
    assert any("'latam'" in p for p in v("Revenue in LATAM for 2025 was {{r1.value}}."))
    assert v("Revenue for 2025 was {{r1.value}}.") == []


def test_writer_naming_covered_groups_passes(ex):
    store = ResultStore(ex, "ceo")
    store.query(QueryPlan(metric="revenue", start=date(2026, 8, 1), end=date(2026, 9, 1),
                          dimensions=["region"]))
    table = all_facts(store.results, ex.layer)
    ok = verify(WriterDraft(answer="EU had {{r1.value[EU]}} and NA {{r1.value[NA]}}.",
                            used_results=["r1"]), table, store.results, "ceo", ex.hidden_terms(),
                layer=ex.layer)
    merged = verify(WriterDraft(answer="LATAM had {{r1.value[EU]}}.", used_results=["r1"]), table,
                    store.results, "ceo", ex.hidden_terms(), layer=ex.layer)
    assert ok == [] and merged  # LATAM was merged into "Other": it can't be named


def test_last_month_compared_with_the_month_before_is_accepted(ex):
    both = {"behavior": "answer", "plans": [
        {"metric": "revenue", "start": "2026-07-01", "end": "2026-09-01", "grain": "month"}]}
    r = planner.plan_question("did revenue drop last month?", "ceo", ex.layer, ex.policy,
                              ex.data_from, ex.data_as_of, model=scripted(both))
    assert r.behavior == "answer" and r.plans[0].end == date(2026, 9, 1)
