"""Checks for the agent loop, using a scripted fake model instead of Claude.

The supplied tools run for real (pytest is executed), so these checks cost no
API credits but still exercise the actual evidence. Run with:
    python -m pytest -q agent_tests
"""
import itertools
from types import SimpleNamespace

import pytest

import agent
from agent import MAX_MODEL_CALLS, MAX_TOOL_RUNS, ModelUnavailable, run_buddy

_ids = itertools.count(1)


def tool(name, **data):
    return SimpleNamespace(type="tool_use", id=f"toolu_{next(_ids)}", name=name, input=data)


def text(value):
    return SimpleNamespace(type="text", text=value)


def reply(*blocks, stop_reason=None):
    if stop_reason is None:
        stop_reason = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    usage = SimpleNamespace(input_tokens=100, output_tokens=20)
    return SimpleNamespace(content=list(blocks), stop_reason=stop_reason, usage=usage, model="fake-model")


class FakeModel:
    """Returns scripted replies in order and keeps what it was sent."""

    model = "fake-model"
    effort = "low"

    def __init__(self, *replies):
        self.replies = list(replies)
        self.sent = []

    def __call__(self, messages):
        self.sent.append(list(messages))
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def report(**overrides):
    data = {
        "case_and_requirement": "calculator: divide(7, 2) must return 3.5",
        "test_status": "some_failed",
        "output_excerpt": "E   assert 3 == 3.5",
        "main_finding": "test_fractional_division failed.",
        "suggested_next_step": "Decide whether divide should use true division.",
        "change_type": "behavior_change",
        "limitation": "Only seven supplied tests were run.",
        "beginner_terms": [{"term": "assertion", "meaning": "A check that compares results."}],
        "coach_note": "Good work reading the scoreboard!",
    }
    data.update(overrides)
    return tool("submit_report", **data)


def inspect(case="calculator"):
    return tool("inspect_case", case_id=case, reason="Read the requirements first.")


def run(case="calculator"):
    return tool("run_checks", case_id=case, reason="Run the supplied tests.")


def kinds(record):
    return [entry["kind"] for entry in record["trace"]]


def last_tool_result(fake):
    """The tool_result blocks in the most recent message sent to the model."""
    return fake.sent[-1][-1]["content"]


def test_calculator_happy_path_uses_real_failing_evidence():
    fake = FakeModel(reply(inspect()), reply(run()), reply(report()))
    record = run_buddy("calculator", "", fake)

    assert record["status"] == "completed"
    assert record["counts"] == {"model_calls": 3, "tool_runs": 2}
    observed = record["report"]["observed"]
    assert observed["status"] == "some_failed"
    assert observed["exit_code"] == 1
    assert "1 failed, 6 passed" in observed["summary"]
    assert observed["excerpt_source"] == "coach"
    # The run_checks observation reached the model before its final answer.
    assert "assert 3 == 3.5" in fake.sent[2][-1]["content"][0]["content"]


def test_task_counter_reports_passing_checks():
    fake = FakeModel(
        reply(inspect("task_counter")),
        reply(run("task_counter")),
        reply(report(test_status="all_passed", output_excerpt="3 passed", change_type="new_test")),
    )
    record = run_buddy("task_counter", "Suggest one next test", fake)

    assert record["status"] == "completed"
    assert record["report"]["observed"]["status"] == "all_passed"
    assert record["task"] == "Suggest one next test"


def test_report_before_evidence_is_rejected_then_accepted():
    fake = FakeModel(reply(report()), reply(inspect()), reply(run()), reply(report()))
    record = run_buddy("calculator", "", fake)

    assert record["status"] == "completed"
    assert kinds(record) == ["rejected", "tool", "tool", "report"]
    assert "call inspect_case and run_checks first" in record["trace"][0]["summary"]


def test_wrong_case_id_is_rejected_and_not_run():
    fake = FakeModel(reply(inspect("task_counter")), reply(inspect()), reply(run()), reply(report()))
    record = run_buddy("calculator", "", fake)

    assert record["status"] == "completed"
    assert record["trace"][0]["kind"] == "rejected"
    assert record["counts"]["tool_runs"] == 2
    assert fake.sent[1][-1]["content"][0]["is_error"] is True


def test_unknown_tool_and_missing_reason_are_rejected():
    fake = FakeModel(
        reply(tool("delete_files", case_id="calculator")),
        reply(tool("inspect_case", case_id="calculator", reason="")),
        reply(inspect()), reply(run()), reply(report()),
    )
    record = run_buddy("calculator", "", fake)

    assert kinds(record)[:2] == ["rejected", "rejected"]
    assert record["status"] == "completed"
    assert record["counts"]["model_calls"] == MAX_MODEL_CALLS


def test_wrong_test_status_is_rejected():
    fake = FakeModel(
        reply(inspect()), reply(run()),
        reply(report(test_status="all_passed")),
        reply(report()),
    )
    record = run_buddy("calculator", "", fake)

    assert record["status"] == "completed"
    assert record["trace"][2]["kind"] == "rejected"
    assert "some_failed" in record["trace"][2]["summary"]


def test_invented_excerpt_is_replaced_with_real_output():
    fake = FakeModel(reply(inspect()), reply(run()), reply(report(output_excerpt="All 7 tests passed!")))
    record = run_buddy("calculator", "", fake)

    observed = record["report"]["observed"]
    assert observed["excerpt_source"] == "app"
    assert "assert 3 == 3.5" in observed["excerpt"]
    assert "All 7 tests passed" not in observed["excerpt"]


def test_limits_stop_a_model_that_keeps_calling_tools():
    fake = FakeModel(*[reply(inspect()) for _ in range(MAX_MODEL_CALLS)])
    record = run_buddy("calculator", "", fake)

    assert record["status"] == "incomplete"
    assert record["counts"]["model_calls"] == MAX_MODEL_CALLS
    assert record["counts"]["tool_runs"] <= MAX_TOOL_RUNS
    assert record["report"] is None


def test_model_outage_stops_with_honest_error_and_keeps_trace():
    fake = FakeModel(reply(inspect()), ModelUnavailable("unavailable", "Service down."))
    record = run_buddy("calculator", "", fake)

    assert record["status"] == "model_error"
    assert record["error_kind"] == "unavailable"
    assert record["report"] is None
    assert kinds(record) == ["tool", "error"]


def test_reply_without_tool_call_gets_a_nudge():
    fake = FakeModel(reply(text("Everything looks fine!")), reply(inspect()), reply(run()), reply(report()))
    record = run_buddy("calculator", "", fake)

    assert kinds(record)[0] == "nudge"
    assert record["status"] == "completed"


def test_refusal_stops_the_run():
    fake = FakeModel(reply(text(""), stop_reason="refusal"))
    record = run_buddy("calculator", "", fake)

    assert record["status"] == "refused"


def test_truncated_tool_call_is_not_run():
    fake = FakeModel(reply(inspect(), stop_reason="max_tokens"), reply(inspect()), reply(run()), reply(report()))
    record = run_buddy("calculator", "", fake)

    assert record["trace"][0]["kind"] == "rejected"
    assert record["counts"]["tool_runs"] == 2


@pytest.mark.parametrize("case_id, task", [("unknown_case", ""), ("calculator", "x" * 501)])
def test_invalid_input_never_calls_the_model(case_id, task):
    fake = FakeModel()
    record = run_buddy(case_id, task, fake)

    assert record["status"] == "invalid_input"
    assert fake.sent == []


@pytest.mark.parametrize(
    "result, expected",
    [
        ({"status": "passed", "exit_code": 0, "output": "3 passed in 0.1s"}, "all_passed"),
        ({"status": "not_passed", "exit_code": 1, "output": "1 failed, 6 passed"}, "some_failed"),
        ({"status": "timeout", "output": "Test run timed out."}, "did_not_run"),
        ({"status": "not_passed", "exit_code": 1, "output": "python: No module named pytest"}, "did_not_run"),
        ({"status": "not_passed", "exit_code": 2, "output": "1 error in 0.1s"}, "did_not_run"),
        ({"status": "not_passed", "exit_code": 5, "output": "no tests ran"}, "did_not_run"),
    ],
)
def test_classify_outcome(result, expected):
    assert agent.classify_outcome(result) == expected


def test_tool_crash_is_reported_as_did_not_run(monkeypatch):
    def broken(case_id):
        raise OSError("cannot start python")

    monkeypatch.setattr(agent, "run_checks", broken)
    result = agent.checked_run("calculator")
    assert result["outcome"] == "did_not_run"


def test_color_codes_are_removed():
    assert agent.clean_output("\x1b[32m3 passed\x1b[0m") == "3 passed"
