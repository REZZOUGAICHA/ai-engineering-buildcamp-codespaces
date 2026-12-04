"""Charts are built by code from one result set, and match it exactly."""

from datetime import date

import pytest

from analyst import answer as pipeline
from analyst import charts
from analyst.executor import Executor, ResultStore
from analyst.plan import Filter, QueryPlan
from analyst.policy import OTHER
from test_answer import scripted


@pytest.fixture(scope="module")
def ex(layer, policy, con):
    return Executor(layer, policy)


def result(ex, role="ceo", **plan):
    return ResultStore(ex, role).query(QueryPlan(**plan))


TREND_2025 = dict(metric="revenue", start=date(2025, 1, 1), end=date(2026, 1, 1), grain="month")
BY_REGION_AUG = dict(metric="revenue", start=date(2026, 8, 1), end=date(2026, 9, 1),
                     dimensions=["region"])


def test_trend_is_a_line_with_exactly_the_result_values(ex):
    r = result(ex, **TREND_2025)
    spec = charts.chart_for(r, ex.layer)
    assert spec.kind == "line" and spec.x == "period" and spec.result_id == r.result_id
    assert [d["value"] for d in spec.data] == [row["value"] for row in r.rows]
    assert len(spec.data) == 12 and spec.title == "Revenue, Jan 2025 to Dec 2025"


def test_breakdown_is_a_bar_and_other_is_gray(ex):
    r = result(ex, **BY_REGION_AUG)
    spec = charts.chart_for(r, ex.layer)
    assert spec.kind == "bar" and spec.x == "region"
    assert {d["region"]: d["value"] for d in spec.data} == {row["region"]: row["value"] for row in r.rows}
    assert spec.colors[OTHER] == charts.OTHER_COLOR  # LATAM (3 customers) is merged into Other


def test_chart_total_equals_the_answer_total(ex):
    # The bars of a breakdown add up to the same month's company total.
    bars = charts.chart_for(result(ex, **BY_REGION_AUG), ex.layer)
    total = result(ex, metric="revenue", start=date(2026, 8, 1), end=date(2026, 9, 1))
    assert sum(d["value"] for d in bars.data) == pytest.approx(total.rows[0]["value"])


def test_color_follows_the_group_not_its_rank(ex):
    ceo = charts.chart_for(result(ex, **BY_REGION_AUG), ex.layer)
    eu = charts.chart_for(result(ex, role="eu_manager", **BY_REGION_AUG), ex.layer)
    assert set(eu.colors) == {"EU"}  # the row filter: only EU reaches the chart
    assert eu.colors["EU"] == ceo.colors["EU"] == charts.PALETTE[0]


@pytest.mark.parametrize("plan", [
    dict(metric="revenue", start=date(2026, 7, 1), end=date(2026, 8, 1)),            # one number
    dict(metric="revenue", start=date(2026, 7, 1), end=date(2026, 8, 1),
         dimensions=["region", "segment"]),                                           # two breakdowns
    dict(metric="revenue", start=date(2026, 7, 1), end=date(2026, 8, 1), grain="month"),  # one month
])
def test_no_chart_when_it_would_not_help(ex, plan):
    assert charts.chart_for(result(ex, **plan), ex.layer) is None


def test_hidden_values_never_reach_the_chart(ex):
    # LATAM alone has 3 customers: every monthly value is hidden, so there is nothing to draw.
    r = result(ex, metric="revenue", start=date(2025, 1, 1), end=date(2025, 7, 1), grain="month",
               filters=[Filter(dimension="region", values=["LATAM"])])
    assert all(row["value"] is None for row in r.rows)
    assert charts.chart_for(r, ex.layer) is None


def test_altair_draws_the_spec_and_the_table_matches(ex):
    spec = charts.chart_for(result(ex, **BY_REGION_AUG), ex.layer)
    vega = charts.to_altair(spec).to_dict()
    assert vega["mark"]["type"] == "bar"
    assert [r["value"] for r in charts.table_rows(spec)][0].startswith("$")


def test_answer_carries_its_chart(ex):
    a = pipeline.ask("revenue trend 2025", "ceo", ex,
                     planner_model=scripted({"behavior": "answer", "plans": [
                         {"metric": "revenue", "start": "2025-01-01", "end": "2026-01-01",
                          "grain": "month"}]}),
                     writer_model=scripted({"answer": "Revenue moved from {{r1.first}} to {{r1.last}}.",
                                            "used_results": ["r1"]}))
    assert len(a.charts) == 1 and a.charts[0].result_id == "r1"
    assert [d["value"] for d in a.charts[0].data] == [row["value"] for row in a.results["r1"].rows]
