"""AI-EVE dashboard (Streamlit). It talks to the API only, so the API's rules apply.

Run (with the API already running):  python -m streamlit run dashboard/app.py
"""

import json
import os
import sys
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pandas as pd
import streamlit as st

from dashboard.client import ApiClient, ApiError

st.set_page_config(page_title="AI-EVE", layout="wide")
st.title("AI-EVE: evidence-based work scores")
st.caption("Decision support for managers, not an automatic judge. "
           "Every score comes with its reasons and the evidence behind it.")

if "flash" in st.session_state:                       # message kept across a rerun
    st.success(st.session_state.pop("flash"))

with st.sidebar:
    st.header("Connection")
    base_url = st.text_input("API address", os.getenv("AIEVE_API_URL", "http://127.0.0.1:8000"))
    api_key = st.text_input("API key", type="password")
    st.caption("Your key decides what you can see and do (employee, lead or admin).")

if not api_key:
    st.info("Enter your API key in the sidebar to begin.")
    st.stop()

client = ApiClient(base_url, api_key)
try:
    me = client.me()
    rows = client.scores()["tasks"]
except ApiError as err:
    st.error(str(err))
    st.stop()

st.sidebar.success(f"Signed in as {me['role']}")
if me["role"] == "employee":
    st.info("You can see your own tasks only.")
if not rows:
    st.warning("No scores yet. Run scripts\\score_all.py first.")
    st.stop()

df = pd.DataFrame(rows)
df["task"] = df["task_id"].str.replace(r"^github:", "", regex=True)
df["owner"] = df["person_id"].str[:11]
df["flag"] = df.apply(lambda r: "OVERRIDDEN" if r["overridden"]
                      else ("LOW EVIDENCE" if r["low_evidence"] else ""), axis=1)

hide_low = st.checkbox("Hide low-evidence tasks", value=True,
                       help="Tasks with thin evidence give unreliable scores.")
view = df[~df["low_evidence"] | df["overridden"]] if hide_low else df

c1, c2, c3 = st.columns(3)
c1.metric("Tasks shown", len(view))
c2.metric("Manager overrides", int(df["overridden"].sum()))
c3.metric("Low-evidence tasks", int(df["low_evidence"].sum()))

if view.empty:
    st.info("Nothing to show with this filter.")
    st.stop()

st.subheader("Task scores")
st.dataframe(view[["task", "owner", "score", "flag", "profile_version"]], hide_index=True)
st.bar_chart(view.set_index("task")["score"])

st.subheader("Why this score?")
choice = st.selectbox("Task", view["task_id"].tolist())
detail = client.score(choice)
st.markdown(f"**Score {detail['score']:.2f}**, profile `{detail['profile_version']}`")
st.text(detail["explanation"])

try:
    due = client.deadline(choice)["due_at"]
    st.caption(f"Manager-set deadline: {due}" if due else
               "No manager-set deadline for this task (a deadline from GitHub may be used).")
except ApiError:
    pass

try:
    evidence = client.evidence(choice)
    st.caption("Evidence behind this score")
    keep = ("state", "merged", "conclusion", "status", "changed_lines", "linked_issue", "name",
            "due_on", "due_source")
    st.dataframe(pd.DataFrame([{
        "type": e["evidence_type"],
        "kind": (e["payload"] or {}).get("kind", ""),
        "when": e["timestamp"],
        "who": e["person_id"][:11],
        "details": ", ".join(f"{k}={v}" for k, v in (e["payload"] or {}).items() if k in keep),
    } for e in evidence]), hide_index=True)
except ApiError as err:
    st.info(f"No evidence rows available: {err}")

if me["role"] in ("lead", "admin"):
    st.subheader("Manager override")
    st.caption("Recorded in the audit log with your name and reason. "
               "The computed score is kept and shown in the explanation.")
    with st.form("override_form"):
        new_score = st.number_input("New score (0 to 1)", min_value=0.0, max_value=1.0,
                                    value=float(detail["score"]), step=0.05)
        reason = st.text_area("Reason (required)")
        submitted = st.form_submit_button("Save override")
    if submitted:
        try:
            client.override(choice, new_score, reason)
            st.session_state["flash"] = f"Override saved for {choice} and logged."
            st.rerun()
        except ApiError as err:
            st.error(str(err))

    st.subheader("Set a deadline")
    st.caption("A deadline set here beats deadlines found in GitHub labels or issue text. "
               "Every change is recorded in the audit log with your reason.")
    try:
        task_rows = client.tasks()["tasks"]
    except ApiError as err:
        task_rows = []
        st.error(str(err))
    if task_rows:
        names = {t["task_id"]: f"{t['task_id']} | {(t['title'] or '')[:45]} | "
                               f"due {t['due_at'] or 'none'}" for t in task_rows}
        with st.form("deadline_form"):
            pick = st.selectbox("Task", list(names), format_func=names.get, key="deadline_task")
            day = st.date_input("Deadline date (end of that day)", key="deadline_day")
            offset = st.number_input("UTC offset in minutes (India = 330)", value=330, step=30,
                                     key="deadline_offset")
            why = st.text_input("Reason (required)", key="deadline_reason")
            save = st.form_submit_button("Save deadline")
        if save:
            due_at = datetime.combine(day, time(23, 59, 59),
                                      tzinfo=timezone(timedelta(minutes=int(offset))))
            try:
                client.set_deadline(pick, due_at.isoformat(), why)
                st.session_state["flash"] = f"Deadline saved for {pick} and logged."
                st.rerun()
            except ApiError as err:
                st.error(str(err))

if me["role"] == "employee":
    st.subheader("My data")
    if st.button("Prepare my data export"):
        data = client.export(me["identity"])
        st.download_button("Download my data (JSON)", json.dumps(data, default=str, indent=2),
                           file_name="my_ai_eve_data.json", mime="application/json")

if me["role"] in ("lead", "admin"):
    st.subheader("People summary")
    st.caption("Two separate numbers per person. Work quality is a range and is withheld when there is too "
               "little evidence. Differences smaller than the range are not meaningful, and people are "
               "ordered by how much evidence there is, not by result.")
    try:
        people = client.people()["people"]
    except ApiError as err:
        people = []
        st.error(str(err))
    if people:
        st.dataframe(pd.DataFrame([{
            "person": p["person_id"][:11],
            "scored tasks": f"{p['tasks_counted']} of {p['tasks_total']}",
            "work quality": (f"{p['work_quality']:.2f} ({p['work_interval'][0]:.2f} to {p['work_interval'][1]:.2f})"
                             if p["work_quality"] is not None else "not enough evidence"),
            "PRs reviewed": p["prs_reviewed"],
            "review points": p["review_points"],
            "team contribution": (f"{p['team_contribution']:.2f}" if p["team_contribution"] is not None
                                  else "not enough evidence"),
        } for p in people]), hide_index=True)

if me["role"] == "employee":
    st.subheader("My summary")
    try:
        mine = client.person_summary(me["identity"])
    except ApiError as err:
        st.info(f"No summary yet: {err}")
    else:
        left, right = st.columns(2)
        if mine["work_quality"] is not None:
            low, high = mine["work_interval"]
            left.metric("Work quality", f"{mine['work_quality']:.2f}", f"range {low:.2f} to {high:.2f}",
                        delta_color="off")
        else:
            left.metric("Work quality", "not enough evidence", mine["work_status"], delta_color="off")
        if mine["team_contribution"] is not None:
            right.metric("Team contribution", f"{mine['team_contribution']:.2f}",
                         f"{mine['prs_reviewed']} PRs reviewed", delta_color="off")
        else:
            right.metric("Team contribution", "not enough evidence", mine["team_status"], delta_color="off")
        if mine["breakdown"]:
            st.caption("Which of your tasks shaped your work quality (harder, better-evidenced tasks weigh more)")
            st.dataframe(pd.DataFrame(mine["breakdown"]), hide_index=True)
        if mine["review_breakdown"]:
            st.caption("Reviews you gave that counted toward team contribution")
            st.dataframe(pd.DataFrame(mine["review_breakdown"]), hide_index=True)