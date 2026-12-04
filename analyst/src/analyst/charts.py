"""Charts built from a result set only. No LLM, no numbers from anywhere else.

chart_for(result) turns one ResultSet into a ChartSpec: a plain description
(kind, title, axes, data rows) that the app draws with Altair. Code picks the
kind from the plan's shape, so the model can't pick a misleading chart either:
- by month           -> line (one line per group if there is a breakdown)
- one period by group -> bar
- a single number    -> no chart (the answer card already shows it)
- two breakdowns     -> no chart (a table reads better)

The data rows are the result rows unchanged, so the chart can never disagree
with the answer: both are drawn from the same result_id (tests check this).
Hidden values (minimum group size) are left out of the chart and listed in `omitted`.
"""

from typing import Literal

from pydantic import BaseModel

from analyst.facts import fmt_amount
from analyst.policy import OTHER

# Categorical colors in a fixed order, checked with the dataviz validator
# (2026-11-11: all checks pass on #fcfcfb; contrast WARN, so every chart also
# gets a tooltip and a data table). Groups get colors in metrics.yaml order,
# so "EU" is always the same color, whatever else is shown.
PALETTE = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4"]
OTHER_COLOR = "#8a8984"  # "Other (small groups)" is a leftover, not an entity: gray


class ChartSpec(BaseModel):
    result_id: str
    kind: Literal["line", "bar"]
    title: str
    x: str                       # "period" or a dimension name
    series: str | None = None    # dimension that splits lines, if any
    unit: str
    data: list[dict]             # {x value, series value?, "value"}: the result rows
    colors: dict[str, str] = {}  # group -> color, for the series or the bars
    omitted: list[str] = []      # groups whose value was hidden


def _label(metric):
    return metric.replace("_", " ").capitalize()


def _period(plan):
    last = plan.end.replace(day=1)
    months = (plan.end.year - plan.start.year) * 12 + plan.end.month - plan.start.month
    if months == 1:
        return plan.start.strftime("%B %Y")
    return f"{plan.start.strftime('%b %Y')} to {_prev(last).strftime('%b %Y')}"


def _prev(d):
    return d.replace(year=d.year - 1, month=12) if d.month == 1 else d.replace(month=d.month - 1)


def _colors(groups, dim, layer):
    order = list(layer.dimensions[dim].values)
    known = [g for g in order if g in groups]
    colors = {g: PALETTE[i % len(PALETTE)] for i, g in enumerate(known)}
    for g in groups:
        if g not in colors:
            colors[g] = OTHER_COLOR if g == OTHER else PALETTE[len(colors) % len(PALETTE)]
    return colors


def chart_for(result, layer):
    """A ChartSpec for one ResultSet, or None when a chart wouldn't help."""
    plan, dims = result.plan, result.plan.dimensions
    if len(dims) > 1 or (plan.grain == "total" and not dims):
        return None
    unit = layer.metrics[plan.metric].unit
    shown = [r for r in result.rows if r["value"] is not None]
    omitted = sorted({str(r[dims[0]]) for r in result.rows if r["value"] is None}) if dims else []
    if not shown or (plan.grain == "month" and len({r["period"] for r in shown}) < 2):
        return None
    title = f"{_label(plan.metric)}{' by ' + dims[0] if dims else ''}, {_period(plan)}"
    if plan.grain == "month":
        x, series = "period", (dims[0] if dims else None)
        kind = "line"
    else:
        x, series, kind = dims[0], None, "bar"
    data = [{k: (str(v) if k == "period" else v) for k, v in r.items()
             if k in ("period", "value", *dims)} for r in shown]
    colors = _colors({str(r[dims[0]]) for r in shown}, dims[0], layer) if dims else {}
    return ChartSpec(result_id=result.result_id, kind=kind, title=title, x=x, series=series,
                     unit=unit, data=data, colors=colors, omitted=omitted)


def charts_for(results, layer):
    return [c for r in results.values() if (c := chart_for(r, layer)) is not None]


def table_rows(spec):
    """The chart's data as display rows (the accessible table under every chart)."""
    present = spec.data[0].keys() if spec.data else ()
    # A bar chart (one period) has no "period" column: only keep columns that exist.
    keys = list(dict.fromkeys(k for k in ("period", spec.series, spec.x) if k in present))
    return [{**{k: r[k] for k in keys}, "value": fmt_amount(r["value"], spec.unit)} for r in spec.data]


def to_altair(spec):
    """Draw a ChartSpec with Altair (ships with Streamlit). Imported lazily: tests don't need it."""
    import altair as alt
    import pandas as pd

    df = pd.DataFrame(spec.data)
    fmt = {"USD": "$,.0f", "percent": ".2%"}.get(spec.unit, ",.0f")
    # Bars must start at 0 (their length is the value). A line doesn't: from 0, a 3% drop
    # looked like a flat line, so the line's axis fits the data instead.
    y = alt.Y("value:Q", title=spec.unit, scale=alt.Scale(zero=spec.kind != "line"),
              axis=alt.Axis(format=fmt, grid=True, gridColor="#ecebe8", domain=False, ticks=False))
    tip = [alt.Tooltip(c, title=c) for c in df.columns if c != "value"] + \
          [alt.Tooltip("value:Q", title=spec.unit, format=fmt)]
    base = alt.Chart(df, title=alt.Title(spec.title, anchor="start", fontSize=13, fontWeight=600))
    if spec.kind == "line":
        x = alt.X("period:T", title=None, axis=alt.Axis(format="%b %Y", grid=False, tickCount="month"))
        enc = dict(x=x, y=y, tooltip=tip)
        if spec.series:
            groups = list(spec.colors)
            enc["color"] = alt.Color(f"{spec.series}:N", title=spec.series,
                                     scale=alt.Scale(domain=groups, range=[spec.colors[g] for g in groups]),
                                     legend=alt.Legend(orient="top"))
        else:
            enc["color"] = alt.value(PALETTE[0])
        chart = base.mark_line(strokeWidth=2, point=alt.OverlayMarkDef(size=64, filled=True)).encode(**enc)
    else:
        groups = [g for g in spec.colors]
        chart = base.mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4, size=28).encode(
            x=alt.X(f"{spec.x}:N", title=None, sort=groups, axis=alt.Axis(labelAngle=0)),
            y=y, tooltip=tip,
            color=alt.Color(f"{spec.x}:N", legend=None,
                            scale=alt.Scale(domain=groups, range=[spec.colors[g] for g in groups])))
    return chart.properties(height=220).configure_view(stroke=None).configure_axis(
        labelColor="#52514e", titleColor="#52514e")
