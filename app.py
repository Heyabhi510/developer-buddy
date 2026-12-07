"""Coach Tessa: a Test Coach for small classroom Python programs.

Streamlit interface around agent.run_buddy. Claude chooses each action; this
app runs the supplied tools and shows the real results. Code typed into the
page is never run.
"""
import hashlib
import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import streamlit as st

import agent
from agent import (
    BUDDY_NAME,
    DEFAULT_EFFORT,
    DEFAULT_MODEL,
    DEFAULT_TASK,
    MAX_MODEL_CALLS,
    MAX_TASK_CHARS,
    MAX_TOOL_RUNS,
    ModelUnavailable,
    make_claude_caller,
    run_buddy,
)

ROOT = Path(__file__).resolve().parent
REPLAY_DIR = ROOT / "replays"
REPO_URL = "https://github.com/Heyabhi510/developer-buddy"
CASES = json.loads((ROOT / "case_requirements.json").read_text(encoding="utf-8"))
CASE_ORDER = ["calculator", "task_counter", "average"]
CASE_LABELS = {
    "calculator": "calculator: a small Calculator class",
    "task_counter": "task_counter: counts finished tasks",
    "average": "average: averages a list of numbers (optional extra)",
}
LIVE_MODE = "Ask Coach Tessa (live)"
REPLAY_MODE = "Replay a saved run"
SESSION_RUN_LIMIT = 10
CACHE_MINUTES = 10

STATUS_BADGES = {
    "all_passed": "✅ All supplied checks passed",
    "some_failed": "❌ Some supplied checks failed",
    "did_not_run": "⚠️ The checks did not run",
}
CHANGE_LABELS = {
    "new_test": "🧪 **New test:** adds a check; the program itself doesn't change.",
    "behavior_change": (
        "🔧 **Behavior change:** what the program returns or raises would change. "
        "Whether to make it is the developer's decision."
    ),
    "refactoring": "🧹 **Refactoring:** reorganizes the code; every result stays exactly the same.",
    "none": "No change suggested.",
}
STEP_ICONS = {"tool": "🔧", "rejected": "⛔", "nudge": "💬", "report": "📋", "error": "⚠️"}
ERROR_HINTS = {
    "quota": "This is a usage or credit limit, reported honestly. Try again later.",
    "config": "The app's model settings need attention from the app's developers.",
    "unavailable": "The model service is temporarily unavailable. Try again in a few minutes.",
}


# ---------------------------------------------------------------------------
# Settings and shared state
# ---------------------------------------------------------------------------

def read_secret(name, default=None):
    """Return a secret's value, or default when there's no secrets file or key."""
    try:
        return st.secrets[name]
    except Exception:
        return default


@st.cache_resource
def shared_store():
    """State shared by every visitor: recent identical runs and today's run count."""
    return {"lock": threading.Lock(), "runs": {}, "day": "", "count": 0}


@st.cache_data(ttl=60)
def load_replays():
    """Saved runs from replays/*.json, keyed by file name."""
    replays = {}
    for path in sorted(REPLAY_DIR.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and {"case_id", "trace", "status"} <= data.keys():
            replays[path.name] = data
    return replays


def when(iso):
    try:
        return datetime.fromisoformat(iso).strftime("%Y-%m-%d %H:%M UTC")
    except (TypeError, ValueError):
        return "an unknown time"


def init_state():
    # Streamlit forgets a widget's value while the widget is hidden (replay mode).
    # Re-saving these keys keeps the chosen case and request when switching back.
    for key in ("case_id", "task"):
        if key in st.session_state:
            st.session_state[key] = st.session_state[key]
    st.session_state.setdefault("case_id", "calculator")
    st.session_state.setdefault("task", DEFAULT_TASK)
    st.session_state.setdefault("result", None)
    st.session_state.setdefault("live_runs", 0)
    st.session_state.setdefault("mode", LIVE_MODE)


# Button and widget callbacks run before the page is drawn again.
def clear_result():
    st.session_state.result = None


def change_case():
    # A request typed for one example shouldn't carry over to the next (classmate feedback).
    st.session_state.task = DEFAULT_TASK
    clear_result()


def reset():
    st.session_state.case_id = "calculator"
    st.session_state.task = DEFAULT_TASK
    st.session_state.result = None
    st.session_state.pop("pending_run", None)


def request_run(fresh=False):
    st.session_state.pending_run = {"fresh": fresh}


def open_replay(name):
    st.session_state.mode = REPLAY_MODE
    st.session_state.replay_file = name


# ---------------------------------------------------------------------------
# Running the buddy
# ---------------------------------------------------------------------------

def outage_caller():
    """Developer test (?test=outage): pretend the model service is down."""

    def call(messages):
        raise ModelUnavailable(
            "unavailable", "Simulated outage: this developer test pretends the Claude service is down."
        )

    call.model = "outage test"
    call.effort = None
    return call


def cache_key(case_id, task, model, effort):
    parts = [case_id, " ".join(task.split()).lower(), model, effort, agent.SYSTEM_PROMPT]
    return hashlib.sha256(json.dumps(parts).encode("utf-8")).hexdigest()


def do_run(case_id, task, fresh, outage_test, settings):
    store = shared_store()
    key = cache_key(case_id, task, settings["model"], settings["effort"])

    if not fresh and not outage_test:
        with store["lock"]:
            hit = store["runs"].get(key)
        if hit and time.time() - hit["saved"] < CACHE_MINUTES * 60:
            st.session_state.result = {"record": hit["record"], "source": "cached"}
            return

    if not outage_test:
        if st.session_state.live_runs >= SESSION_RUN_LIMIT:
            st.session_state.result = {"blocked": (
                f"This browser session has used its {SESSION_RUN_LIMIT} live runs, a limit that "
                "protects the app's credits. You can still open the saved replays."
            ), "case_id": case_id}
            return
        today = datetime.now(timezone.utc).date().isoformat()
        with store["lock"]:
            if store["day"] != today:
                store["day"], store["count"] = today, 0
            over_limit = store["count"] >= settings["daily_limit"]
            if not over_limit:
                store["count"] += 1
        if over_limit:
            st.session_state.result = {"blocked": (
                "The app has reached its daily limit of live runs, which protects its credits. "
                "Please try again tomorrow, or open a saved replay."
            ), "case_id": case_id}
            return

    caller = outage_caller() if outage_test else make_claude_caller(
        api_key=settings["api_key"], model=settings["model"], effort=settings["effort"]
    )
    with st.status(f"{BUDDY_NAME} is investigating **{case_id}**…", expanded=True) as status:
        def on_step(entry):
            status.write(f"Step {entry['step']} · `{entry['action']}`: {entry['summary']}")

        try:
            record = run_buddy(case_id, task, caller, on_step=on_step)
        except Exception as error:  # a bug in the app, shown honestly instead of crashing
            st.session_state.result = {"blocked": f"Unexpected app error: {type(error).__name__}: {error}",
                                       "case_id": case_id}
            status.update(label="The app hit an unexpected error.", state="error")
            return
        done = record["status"] == "completed"
        status.update(label="Investigation finished." if done else "The run stopped early.",
                      state="complete" if done else "error")

    if not outage_test:
        st.session_state.live_runs += 1
        if done:
            with store["lock"]:
                store["runs"][key] = {"record": record, "saved": time.time()}
    st.session_state.result = {"record": record, "source": "live", "outage_test": outage_test}


# ---------------------------------------------------------------------------
# Drawing runs
# ---------------------------------------------------------------------------

def offer_replay(case_id):
    replays = load_replays()
    matches = [name for name, record in replays.items() if record.get("case_id") == case_id]
    choices = matches or list(replays)
    if choices:
        label = f"Open a saved replay for {case_id}" if matches else "Open a saved replay"
        st.button(label, on_click=open_replay, args=(choices[0],))


def render_tool_detail(action, detail):
    if action == "run_checks":
        st.markdown(
            f"Command: `{detail.get('command')}`  \n"
            f"Exit code: `{detail.get('exit_code')}` · Outcome: `{detail.get('outcome')}`"
        )
        st.code(detail.get("output", ""), language="text")
    elif "requirements" in detail:
        st.markdown("**Written requirements**")
        for rule in detail["requirements"]:
            st.markdown(f"- {rule}")
        st.markdown("**Source code**")
        st.code(detail.get("source_code", ""), language="python")
        st.markdown("**Supplied tests**")
        st.code(detail.get("test_code", ""), language="python")
    else:
        st.json(detail)


def render_step(entry):
    with st.container(border=True):
        icon = STEP_ICONS.get(entry["kind"], "•")
        st.markdown(f"**Step {entry['step']} · {icon} `{entry['action']}`**")
        if entry.get("reason"):
            st.markdown(f"**Why:** {entry['reason']}")
        st.markdown(f"**Result:** {entry['summary']}")
        st.caption(f"Next: {entry['next']}")
        if entry["kind"] == "tool" and isinstance(entry.get("detail"), dict):
            with st.expander("See the real tool result"):
                render_tool_detail(entry["action"], entry["detail"])


def render_report(report, replay=False):
    observed = report["observed"]
    st.subheader(f"{BUDDY_NAME}'s report" + (" · 📼 saved replay, not a fresh run" if replay else ""))

    with st.container(border=True):
        st.markdown("#### 🔎 Observed evidence")
        st.caption("The status and output below come straight from the real test run.")
        st.markdown(f"**1. Case and requirement**  \n{report['case_and_requirement']}")
        st.markdown(f"**2. Test status:** {STATUS_BADGES[observed['status']]}")
        st.caption(
            f"{observed['status_meaning']} Exit code {observed['exit_code']} from "
            f"`{observed['command']}`."
        )
        st.code(observed["excerpt"], language="text")
        if observed.get("excerpt_source") == "app":
            st.caption(
                f"{BUDDY_NAME}'s quote wasn't word for word, so the app took this excerpt "
                "directly from the test output."
            )
        st.markdown(f"**3. Most important finding**  \n{report['main_finding']}")

    with st.container(border=True):
        st.markdown("#### 💡 Coach's suggestion (not yet checked)")
        st.caption("Ideas to consider. Nothing here was run, and no code was changed.")
        st.markdown(f"**4. Suggested next step**  \n{report['suggested_next_step']}")
        st.markdown(CHANGE_LABELS.get(report["change_type"], ""))
        st.markdown(f"**One limitation**  \n{report['limitation']}")

    if report.get("beginner_terms"):
        with st.expander("📖 Words to know", expanded=True):
            for item in report["beginner_terms"]:
                st.markdown(f"**{item['term']}:** {item['meaning']}")
    if report.get("coach_note"):
        st.markdown(f"> 🏅 *{report['coach_note']}*")


def render_raw_evidence(record):
    checks = record.get("evidence", {}).get("run_checks")
    if checks:
        st.markdown("**Test evidence collected before the run stopped (not interpreted):**")
        st.caption(f"Outcome: {checks.get('outcome')} · exit code {checks.get('exit_code')}")
        st.code(checks.get("output", ""), language="text")


def render_record(record, replay=False):
    st.markdown(f"**Request:** {record.get('task', '')}")
    status = record["status"]
    if status == "model_error":
        st.error(f"**{BUDDY_NAME} couldn't reach Claude.** {record['message']}")
        st.markdown(ERROR_HINTS.get(record.get("error_kind"), ""))
        st.markdown("No report was made up, and nothing on this page is a live result.")
        if not replay:
            offer_replay(record["case_id"])
    elif status in ("refused", "invalid_input"):
        st.error(record["message"])
    elif status == "incomplete":
        st.warning(record["message"])

    if record["trace"]:
        st.subheader("Activity trace" + (" · 📼 saved replay" if replay else ""))
        st.caption("Each step shows what the coach chose, why, the real result, and what happened next.")
        for entry in record["trace"]:
            render_step(entry)

    if record.get("report"):
        render_report(record["report"], replay=replay)
    elif status != "completed":
        render_raw_evidence(record)

    counts = record.get("counts", {})
    usage = record.get("usage", {})
    st.caption(
        f"Run details: model `{record.get('model')}` · {counts.get('model_calls', 0)} model calls "
        f"(limit {MAX_MODEL_CALLS}) · {counts.get('tool_runs', 0)} tool runs (limit {MAX_TOOL_RUNS}) · "
        f"tokens in/out {usage.get('input_tokens', 0)}/{usage.get('output_tokens', 0)} · "
        f"started {when(record.get('started_at'))}"
    )


def render_result(result):
    if "blocked" in result:
        st.warning(result["blocked"])
        offer_replay(result.get("case_id"))
        return

    record = result["record"]
    if result["source"] == "cached":
        st.info(
            f"♻️ **Reused result.** This is a live run from {when(record['finished_at'])} with the "
            f"same case and request, less than {CACHE_MINUTES} minutes ago. It was reused to save "
            "credits, so no model or tools were called just now."
        )
        st.button("Ask again (fresh run)", on_click=request_run, kwargs={"fresh": True})
    elif result.get("outage_test"):
        st.caption("🧪 Developer outage test result.")
    else:
        st.caption(f"🟢 Fresh live run · finished {when(record['finished_at'])}")

    render_record(record)

    if result["source"] == "live" and not result.get("outage_test"):
        stamp = (record.get("finished_at") or "run").replace(":", "").replace("+0000", "")
        st.download_button(
            "Download this run as JSON",
            data=json.dumps(record, indent=2, ensure_ascii=False),
            file_name=f"{record['case_id']}_run_{stamp}.json",
            mime="application/json",
            help="Saved runs can be added to the replays folder.",
        )


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------

def live_panel(settings, outage_test):
    if outage_test:
        st.warning(
            "🧪 **Developer test: model outage simulation is on** (`?test=outage` in the address). "
            "Runs will fail on purpose. Remove it from the address to use the live model."
        )

    st.selectbox(
        "Choose a classroom example",
        CASE_ORDER,
        key="case_id",
        format_func=CASE_LABELS.get,
        on_change=change_case,
    )
    with st.expander("📄 Read this example's written requirements"):
        for rule in CASES[st.session_state.case_id]["rules"]:
            st.markdown(f"- {rule}")

    st.text_area(
        "What should the coach focus on?",
        key="task",
        max_chars=MAX_TASK_CHARS,
        height=90,
        on_change=clear_result,
        help="This only guides the explanation. The app never runs code typed here.",
    )
    run_col, reset_col, _ = st.columns([1.3, 1, 3])
    run_col.button("Run my buddy", type="primary", on_click=request_run, width="stretch")
    reset_col.button("Reset", on_click=reset, width="stretch")
    st.caption(
        f"Live runs left in this browser session: {max(0, SESSION_RUN_LIMIT - st.session_state.live_runs)}"
    )

    pending = st.session_state.pop("pending_run", None)
    if pending:
        task = st.session_state.task.strip() or DEFAULT_TASK
        do_run(st.session_state.case_id, task, pending["fresh"], outage_test, settings)
        st.rerun()

    result = st.session_state.result
    if result:
        shown_case = result.get("record", {}).get("case_id", result.get("case_id"))
        if shown_case == st.session_state.case_id:
            st.divider()
            render_result(result)


def replay_panel():
    replays = load_replays()
    if not replays:
        st.info("No saved runs yet.")
        return
    names = list(replays)
    if st.session_state.get("replay_file") not in names:
        st.session_state.replay_file = names[0]
    st.selectbox(
        "Choose a saved run",
        names,
        key="replay_file",
        format_func=lambda name: (
            f"{replays[name]['case_id']}: \"{replays[name].get('task', '')[:60]}\" "
            f"(recorded {when(replays[name].get('finished_at'))})"
        ),
    )
    record = replays[st.session_state.replay_file]
    st.warning(
        f"📼 **SAVED REPLAY, not a fresh run.** Recorded {when(record.get('finished_at'))} with "
        f"`{record.get('model')}`. No model or tools were called just now; this shows an earlier "
        "result exactly as it was saved."
    )
    render_record(record, replay=True)


def main():
    st.set_page_config(page_title="Coach Tessa · Developer Buddy", page_icon="🏅", layout="centered")
    init_state()
    settings = {
        "api_key": read_secret("ANTHROPIC_API_KEY"),
        "model": read_secret("CLAUDE_MODEL", DEFAULT_MODEL),
        "effort": read_secret("CLAUDE_EFFORT", DEFAULT_EFFORT),
        "daily_limit": int(read_secret("DAILY_RUN_LIMIT", 100)),
    }
    outage_test = st.query_params.get("test") == "outage"

    st.title(f"🏅 {BUDDY_NAME}")
    st.markdown("##### Your Test Coach for small Python programs")
    st.markdown(
        f"{BUDDY_NAME} reads a small classroom Python program, its written requirements, and its "
        "supplied tests, and then actually runs those tests. It explains what the real results "
        "mean in plain language and suggests one sensible next step, without changing your code."
    )
    with st.expander("New to testing? Start here"):
        st.markdown(
            "- **Test:** a small program that runs your code with chosen inputs and checks the result. "
            "For example: given 7 and 2, when `divide(7, 2)` runs, the result should be 3.5.\n"
            "- **Passing or failing:** a test passes when the actual result matches the expected one.\n"
            "- **Exit code:** a number the test run returns when it finishes; 0 means every test passed.\n"
            f"- **How this app works:** the coach (powered by Claude) chooses a tool, this app runs it, "
            f"and the real result goes back to the coach. Each run is limited to {MAX_TOOL_RUNS} tool "
            f"runs and {MAX_MODEL_CALLS} model calls."
        )

    st.radio("Mode", [LIVE_MODE, REPLAY_MODE], key="mode", horizontal=True, label_visibility="collapsed")
    if st.session_state.mode == LIVE_MODE:
        live_panel(settings, outage_test)
    else:
        replay_panel()

    st.divider()
    st.caption(
        f"Model: `{settings['model']}` via the Anthropic Claude API (effort: {settings['effort']}) · "
        f"Limits: {MAX_TOOL_RUNS} tool runs and {MAX_MODEL_CALLS} model calls per run · "
        f"[Source code on GitHub]({REPO_URL})"
    )


main()
