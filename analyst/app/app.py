"""A chat app for the analyst.

    uv run streamlit run app/app.py

Each browser session is one Logfire trace (`streamlit_session`); every question,
its pipeline steps, LLM calls, tool calls and 👍/👎 feedback hang under it.
Unlike the course app, answers are not streamed: the verifier must approve a
draft before the user sees it, so there is nothing safe to show early.
"""

import os
from pathlib import Path

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")

import dotenv
import logfire
import streamlit as st

from analyst import trace
from analyst.answer import ask
from analyst.executor import Executor

ROOT = Path(__file__).resolve().parents[1]
ROLES = ["ceo", "eu_manager", "finance_analyst", "product_manager"]
EXAMPLES = ["Why did revenue drop in March 2026?",
            "How many active users did we have in July 2026?",
            "What was the churn rate in July 2026?"]


@st.cache_resource(show_spinner=False)
def load():
    """Once per server process: keys, Logfire, and the read-only database."""
    dotenv.load_dotenv(ROOT / ".env")
    trace.setup()
    return Executor()


def new_session(role):
    st.session_state.messages = []
    st.session_state.role = role
    st.session_state.feedback = {}
    with logfire.span("streamlit_session", role=role):
        st.session_state.ctx = logfire.get_context()


def send_feedback(answer_id, value):
    if st.session_state.feedback.get(answer_id) == value:
        return
    st.session_state.feedback[answer_id] = value
    with logfire.attach_context(st.session_state.ctx):
        logfire.info("user_feedback", feedback=value, answer_id=answer_id,
                     role=st.session_state.role)
    st.toast("Thanks for the feedback!")


def cost_text(t):
    cost = "unknown price" if t["cost_usd"] is None else f"${t['cost_usd']:.4f}"
    return f"{t['input_tokens']:,} in / {t['output_tokens']:,} out tokens · {cost}"


def show_answer(m):
    with st.expander(f"⚙️ Agent activity · {m['behavior']}"):
        tools = m["tool_calls"] or ["(no tool calls)"]
        st.markdown("**Tools called:** " + " → ".join(f"`{t}`" for t in tools))
        for rid, sql in m["sql"].items():
            st.markdown(f"**{rid} SQL** (compiled by code, not the model)")
            st.code(sql, language="sql")
        if m["writer_attempts"] > 1:
            st.markdown(f"**Writer attempts:** {m['writer_attempts']} (first draft was rejected)")
        st.caption(f"answer {m['answer_id']} · {cost_text(m['usage'])}")
    st.markdown(m["content"])
    if m["behavior"] == "answer":
        up, down, _ = st.columns([1, 1, 10])
        up.button("👍", key=f"up_{m['answer_id']}", on_click=send_feedback,
                  args=(m["answer_id"], 1))
        down.button("👎", key=f"down_{m['answer_id']}", on_click=send_feedback,
                    args=(m["answer_id"], -1))


st.set_page_config(page_title="Rule-aware analyst", page_icon="📊")
executor = load()

with st.sidebar:
    st.title("📊 Rule-aware analyst")
    # Demo only: in a real app the role comes from the login, never from the user.
    role = st.selectbox("Role (demo)", ROLES)
    if "ctx" not in st.session_state or st.session_state.role != role:
        new_session(role)  # a new role is a new conversation, so a new trace
    if st.button("🗑️ New conversation", use_container_width=True):
        new_session(role)
        st.rerun()
    st.caption("Try: " + " · ".join(EXAMPLES))
    total = trace.totals([u for m in st.session_state.messages if m["role"] == "assistant"
                          for u in m["usage_rows"]])
    st.caption("This session: " + cost_text(total))

for m in st.session_state.messages:
    with st.chat_message(m["role"]):
        if m["role"] == "assistant":
            show_answer(m)
        else:
            st.markdown(m["content"])

if prompt := st.chat_input("Ask a business question…"):
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)
    with st.chat_message("assistant"), st.spinner("Planning, querying, checking…"):
        with logfire.attach_context(st.session_state.ctx):
            a = ask(prompt, role, executor)
    st.session_state.messages.append({
        "role": "assistant", "content": a.text, "behavior": a.behavior,
        "answer_id": a.answer_id, "tool_calls": a.plan.tool_calls,
        "sql": {rid: r.sql for rid, r in a.results.items()},
        "writer_attempts": len(a.attempts), "usage_rows": a.usage,
        "usage": trace.totals(a.usage)})
    st.rerun()
