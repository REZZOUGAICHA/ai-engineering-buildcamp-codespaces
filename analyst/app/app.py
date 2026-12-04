"""A chat app for the analyst.

    uv run streamlit run app/app.py      (from the analyst folder)

Each browser session is one Logfire trace (`streamlit_session`); every question,
its pipeline steps, LLM calls, tool calls and feedback hang under it.
Unlike the course app, answers are not streamed: the verifier must approve a
draft before the user sees it, so there is nothing safe to show early.

The card's headline number and change come from the result sets and the driver
report (code), never from the writer's text.
"""

import html
import os
import re
from pathlib import Path

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")

import dotenv
import logfire
import streamlit as st

from analyst import trace
from analyst.answer import ask
from analyst.charts import ChartSpec, table_rows, to_altair
from analyst.executor import Executor
from analyst.facts import fmt_amount

ROOT = Path(__file__).resolve().parents[1]
ROLES = {"ceo": "CEO", "eu_manager": "EU manager", "finance_analyst": "Finance analyst",
         "product_manager": "Product manager"}
EXAMPLES = ["Why did revenue drop in March 2026?",
            "How many active users did we have in July 2026?",
            "Why did the churn rate rise in July 2026?"]
SECTION = re.compile(r"\*\*(Answer|Assumptions|What drove it|How this was computed):\*\*")

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
html, body, [class*="st-"], button, input, textarea { font-family: 'Inter', sans-serif; }
/* Icons are words drawn by an icon font ("thumb_up" -> 👍): give them their font back */
[data-testid="stIconMaterial"], .material-symbols-rounded, [class*="material-symbols"] {
    font-family: 'Material Symbols Rounded' !important; }
#MainMenu, footer, [data-testid="stDecoration"] { display: none; }
.block-container { max-width: 760px; padding-top: 2.2rem; }
[data-testid="stSidebar"] { background: #ffffff; border-right: 1px solid #e3e6eb; }

.brand { font-weight: 700; font-size: 1.05rem; letter-spacing: -0.01em; }
.brand-sub { color: #6b7685; font-size: 0.8rem; margin-top: 2px; }
.label { color: #6b7685; font-size: 0.72rem; font-weight: 600; letter-spacing: 0.06em;
         text-transform: uppercase; margin: 0 0 6px; }

.question { font-size: 1.02rem; font-weight: 600; color: #1c2430; margin: 1.6rem 0 0.6rem; }
[data-testid="stVerticalBlockBorderWrapper"] { background: #ffffff; border-color: #e3e6eb !important;
         border-radius: 10px !important; }

.kpi { display: flex; align-items: baseline; gap: 12px; margin: 2px 0 10px; }
.kpi-value { font-size: 2rem; font-weight: 700; letter-spacing: -0.02em; color: #1c2430; }
.pill { font-size: 0.8rem; font-weight: 600; padding: 2px 8px; border-radius: 6px; }
.pill.bad { background: #fdecec; color: #b42318; }
.pill.good { background: #e8f5ee; color: #17703d; }
.pill.flat { background: #eef0f3; color: #4a5565; }
.kpi-vs { color: #6b7685; font-size: 0.82rem; }

.chips { display: flex; flex-wrap: wrap; gap: 6px; margin: 4px 0 2px; }
.chip { font-size: 0.78rem; border: 1px solid #d5dae1; border-radius: 6px; padding: 2px 8px;
        color: #344054; background: #f9fafb; }
.chip b { font-weight: 600; }
.notice { border-left: 3px solid #d29b20; padding: 2px 0 2px 12px; color: #344054; }
.meta { color: #8a94a3; font-size: 0.76rem; }
</style>
"""


@st.cache_resource(show_spinner=False)
def load():
    """Once per server process: keys, Logfire, and the read-only database."""
    dotenv.load_dotenv(ROOT / ".env")
    trace.setup()
    return Executor()


def new_session(role):
    st.session_state.messages = []
    st.session_state.role = role
    with logfire.span("streamlit_session", role=role):
        st.session_state.ctx = logfire.get_context()


def send_feedback(answer_id):
    value = st.session_state.get(f"fb_{answer_id}")  # st.feedback: 1 = up, 0 = down
    if value is None:
        return
    with logfire.attach_context(st.session_state.ctx):
        logfire.info("user_feedback", feedback=1 if value == 1 else -1, answer_id=answer_id,
                     role=st.session_state.role)


def sections(text):
    """Split the rendered answer into its named parts (Answer, What drove it, ...)."""
    parts = SECTION.split(text)
    return {parts[i]: parts[i + 1].strip() for i in range(1, len(parts) - 1, 2)}


def headline(a, layer):
    """Big number + change for the card, from the driver report or a single total."""
    if a.drivers:
        d, m = a.drivers, layer.metrics[a.drivers.metric]
        bad = (d.change < 0) == (m.direction == "up_is_good")
        return {"metric": d.metric, "period": d.month.strftime("%b %Y"),
                "value": fmt_amount(d.value_b, m.unit),
                "change": f"{'▲' if d.change > 0 else '▼'} {abs(d.change_pct) * 100:.2f}%",
                "tone": "flat" if d.change == 0 else ("bad" if bad else "good"),
                "vs": f"vs {d.prev_month.strftime('%b %Y')}",
                "chips": [(x.dimension, x.top_group) for x in d.dimensions
                          if d.notable and x.concentrated]}
    if len(a.results) == 1:
        r = next(iter(a.results.values()))
        if r.plan.grain == "total" and not r.plan.dimensions and len(r.rows) == 1:
            m = layer.metrics[r.plan.metric]
            return {"metric": r.plan.metric, "period": r.plan.start.strftime("%b %Y"),
                    "value": fmt_amount(r.rows[0]["value"], m.unit), "chips": []}
    return None


def show_answer(m):
    with st.container(border=True):
        s = m["sections"]
        if m["behavior"] != "answer":
            st.markdown(f'<div class="notice">{html.escape(m["content"])}</div>',
                        unsafe_allow_html=True)
        else:
            h = m["headline"]
            if h:
                st.markdown(f'<div class="label">{html.escape(h["metric"].replace("_", " "))}'
                            f' · {h["period"]}</div>', unsafe_allow_html=True)
                change = (f'<span class="pill {h["tone"]}">{h["change"]}</span>'
                          f'<span class="kpi-vs">{h["vs"]}</span>' if h.get("change") else "")
                st.markdown(f'<div class="kpi"><span class="kpi-value">{h["value"]}</span>'
                            f'{change}</div>', unsafe_allow_html=True)
            st.markdown(s.get("Answer", m["content"]))
            for c in m.get("charts", []):
                spec = ChartSpec(**c)
                st.altair_chart(to_altair(spec), width="stretch")
                with st.expander("Chart data"):  # the chart's exact numbers, as text
                    st.dataframe(table_rows(spec), hide_index=True)
                    if spec.omitted:
                        st.caption("Hidden (fewer than 5 customers): " + ", ".join(spec.omitted))
            if h and h["chips"]:
                chips = "".join(f'<span class="chip">{html.escape(dim)} <b>{html.escape(g)}</b></span>'
                                for dim, g in h["chips"])
                st.markdown(f'<div class="label" style="margin-top:10px">Where the change is</div>'
                            f'<div class="chips">{chips}</div>', unsafe_allow_html=True)

        with st.expander("Details"):
            for name in ("What drove it", "Assumptions", "How this was computed"):
                if s.get(name):
                    st.markdown(f"**{name}**\n\n{s[name]}")
            st.markdown("**Agent steps** · " + " → ".join(
                [f"`{t}`" for t in m["tool_calls"]] + ["plan"] +
                (["SQL", "writer", "verifier"] if m["sql"] else [])))
            # Managers don't need SQL; the data team does, to audit a number. Off by default.
            if m["sql"] and st.toggle("Show SQL (for the data team)", key=f"sql_{m['answer_id']}"):
                for rid, sql in m["sql"].items():
                    st.caption(f"{rid} · SQL compiled by code, not by the model")
                    st.code(sql, language="sql")

        left, right = st.columns([3, 1])
        left.markdown(f'<div class="meta">{cost_text(m["usage"])}</div>', unsafe_allow_html=True)
        if m["behavior"] == "answer":
            with right:
                st.feedback("thumbs", key=f"fb_{m['answer_id']}", on_change=send_feedback,
                            args=(m["answer_id"],))


def cost_text(t):
    cost = "price unknown" if t["cost_usd"] is None else f"${t['cost_usd']:.4f}"
    return f"{t['input_tokens'] + t['output_tokens']:,} tokens · {cost}"


st.set_page_config(page_title="Analyst", page_icon="▦", layout="centered")
st.markdown(CSS, unsafe_allow_html=True)
executor = load()

with st.sidebar:
    st.markdown('<div class="brand">Analyst</div><div class="brand-sub">Company metrics, '
                'your access rules</div>', unsafe_allow_html=True)
    st.write("")
    # Demo only: in a real app the role comes from the login, never from the user.
    role = st.selectbox("Viewing as", list(ROLES), format_func=ROLES.get,
                        help="Demo switch. A real deployment takes the role from the login.")
    if "ctx" not in st.session_state or st.session_state.role != role:
        new_session(role)  # a new role is a new conversation, so a new trace
    if st.button("New conversation", width="stretch"):
        new_session(role)
        st.rerun()
    total = trace.totals([u for m in st.session_state.messages if m["role"] == "assistant"
                          for u in m["usage_rows"]])
    st.markdown(f'<div class="meta" style="margin-top:12px">This session · {cost_text(total)}'
                f'</div>', unsafe_allow_html=True)

if not st.session_state.messages:
    st.markdown("### Ask about the business")
    st.caption("Answers use the company's metric definitions and only the data your role can see.")
    for q in EXAMPLES:
        if st.button(q, key=f"ex_{q}"):
            st.session_state.pending = q
            st.rerun()

for m in st.session_state.messages:
    if m["role"] == "user":
        st.markdown(f'<div class="question">{html.escape(m["content"])}</div>',
                    unsafe_allow_html=True)
    else:
        show_answer(m)

prompt = st.chat_input("Ask a question, e.g. why did revenue drop last month?")
prompt = prompt or st.session_state.pop("pending", None)
if prompt:
    st.session_state.messages.append({"role": "user", "content": prompt})
    st.markdown(f'<div class="question">{html.escape(prompt)}</div>', unsafe_allow_html=True)
    with st.spinner("Planning, querying, checking…"):
        with logfire.attach_context(st.session_state.ctx):
            a = ask(prompt, role, executor)
    st.session_state.messages.append({
        "role": "assistant", "content": a.text, "behavior": a.behavior,
        "sections": sections(a.text), "headline": headline(a, executor.layer),
        "answer_id": a.answer_id, "tool_calls": a.plan.tool_calls,
        "charts": [c.model_dump() for c in a.charts],
        "sql": {rid: r.sql for rid, r in a.results.items()},
        "usage_rows": a.usage, "usage": trace.totals(a.usage)})
    st.rerun()
