"""Checks for the Streamlit page, with a fake model in place of Claude.

The supplied tools still run for real. No API credits are used. Run with:
    python -m pytest -q agent_tests
"""
import itertools
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import agent

APP = str(Path(__file__).resolve().parent.parent / "app.py")
_ids = itertools.count(1)


class ScriptedCoach:
    """Behaves like a well-behaved model: inspect, run checks, then report what it saw."""

    model = "fake-model"
    effort = "low"

    def __call__(self, messages):
        case_id = messages[0]["content"].split("Selected case ID: ")[1].split("\n")[0]
        turn = sum(1 for m in messages if m["role"] == "assistant")
        if turn == 0:
            block = self._tool("inspect_case", case_id=case_id, reason="Read the requirements first.")
        elif turn == 1:
            block = self._tool("run_checks", case_id=case_id, reason="Run the supplied tests.")
        else:
            seen = json.loads(messages[-1]["content"][0]["content"])["result"]
            block = self._tool(
                "submit_report",
                case_and_requirement=f"{case_id}: first requirement",
                test_status=seen["outcome"],
                output_excerpt=agent.summary_line(seen["output"]),
                main_finding="What the supplied tests showed.",
                suggested_next_step="Add one more test.",
                change_type="new_test",
                limitation="Only the supplied tests ran.",
                beginner_terms=[{"term": "test", "meaning": "A check of the code."}],
                coach_note="Nice work!",
            )
        usage = SimpleNamespace(input_tokens=100, output_tokens=20)
        return SimpleNamespace(content=[block], stop_reason="tool_use", usage=usage, model="fake-model")

    @staticmethod
    def _tool(name, **data):
        return SimpleNamespace(type="tool_use", id=f"toolu_{next(_ids)}", name=name, input=data)


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(agent, "make_claude_caller", lambda **kwargs: ScriptedCoach())
    st.cache_resource.clear()
    st.cache_data.clear()
    at = AppTest.from_file(APP, default_timeout=60)
    at.secrets["ANTHROPIC_API_KEY"] = "test-key-not-real"
    return at.run()


def button(at, label):
    return next(b for b in at.button if b.label == label)


def page_text(at):
    parts = [m.value for m in at.markdown] + [c.value for c in at.code]
    parts += [e.value for e in (*at.error, *at.warning, *at.info, *at.caption)]
    return "\n".join(str(p) for p in parts)


def test_home_page_has_the_required_controls(app):
    assert not app.exception
    assert app.title[0].value.endswith("Coach Tessa")
    assert app.selectbox[0].value == "calculator"
    assert app.text_area[0].value == agent.DEFAULT_TASK
    labels = [b.label for b in app.button]
    assert "Run my buddy" in labels and "Reset" in labels


def test_calculator_run_shows_trace_and_real_failure(app):
    button(app, "Run my buddy").click().run()

    text = page_text(app)
    assert not app.exception
    assert "Some supplied checks failed" in text
    assert "1 failed, 6 passed" in text
    assert "Activity trace" in [s.value for s in app.subheader]
    assert app.session_state["live_runs"] == 1


def test_switching_case_never_shows_the_old_evidence(app):
    button(app, "Run my buddy").click().run()
    app.selectbox[0].set_value("task_counter").run()
    assert app.session_state["result"] is None
    assert "1 failed, 6 passed" not in page_text(app)

    button(app, "Run my buddy").click().run()
    text = page_text(app)
    assert "All supplied checks passed" in text
    assert "3 == 3.5" not in text


def test_switching_case_restores_default_request(app):
    app.text_area[0].set_value("Suggest one next test").run()
    app.selectbox[0].set_value("task_counter").run()
    assert app.text_area[0].value == agent.DEFAULT_TASK


def test_reset_restores_defaults(app):
    app.selectbox[0].set_value("task_counter").run()
    app.text_area[0].set_value("Suggest one next test").run()
    button(app, "Run my buddy").click().run()
    button(app, "Reset").click().run()

    assert app.session_state["result"] is None
    assert app.selectbox[0].value == "calculator"
    assert app.text_area[0].value == agent.DEFAULT_TASK


def test_identical_request_is_reused_and_labeled(app):
    button(app, "Run my buddy").click().run()
    button(app, "Run my buddy").click().run()

    assert "Reused result" in page_text(app)
    assert app.session_state["live_runs"] == 1


def test_outage_shows_error_and_offers_replay(monkeypatch):
    monkeypatch.setattr(agent, "make_claude_caller", lambda **kwargs: ScriptedCoach())
    st.cache_resource.clear()
    at = AppTest.from_file(APP, default_timeout=60)
    at.query_params["test"] = "outage"
    at.run()
    button(at, "Run my buddy").click().run()

    text = page_text(at)
    assert "couldn't reach Claude" in text
    assert "No report was made up" in text
    assert any(b.label.startswith("Open a saved replay") for b in at.button)
    assert at.session_state["live_runs"] == 0


def test_replay_is_clearly_labeled(app):
    app.radio[0].set_value("Replay a saved run").run()

    assert not app.exception
    assert any("SAVED REPLAY, not a fresh run" in w.value for w in app.warning)
    # The report heading repeats the label, so it can't be mistaken for a fresh run.
    assert any("saved replay, not a fresh run" in s.value for s in app.subheader)


def test_session_limit_blocks_live_runs(app):
    app.session_state["live_runs"] = 10
    button(app, "Run my buddy").click().run()

    assert any("used its 10 live runs" in w.value for w in app.warning)
