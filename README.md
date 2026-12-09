# Coach Tessa: a Developer Buddy

**Live app:** https://developer-buddy.streamlit.app/ — choose "calculator", click **Run my buddy**, and read the activity trace and report. No login, installation or key is needed. ("Replay a saved run" shows a recorded run.)

Coach Tessa reads a small classroom Python program, its written requirements, and its supplied tests, and then actually runs those tests. It explains what the real results mean in plain language and suggests one sensible next step, without changing your code.

SSW 625, Assignment 4 · Abhishek Thakkar and Bhavesh Maurya

## How it works

Coach Tessa is a Test Coach built on the Anthropic Claude API (model `claude-opus-5-5`, effort `low`). Claude chooses each action; the app runs it.

1. The app sends Claude the system prompt, the selected case, the user's request, and three tool definitions.
2. Claude asks for one tool and gives a one-sentence reason: `inspect_case` (requirements, source and tests) or `run_checks` (the real pytest run).
3. The app checks the request (known tool, the selected case, within limits), runs the tool, shows the real result in the activity trace, and sends it back to Claude. Steps 2 and 3 repeat.
4. Claude ends the run with `submit_report`. The app accepts the report only if both tools ran, the reported status matches the real test outcome, and the quoted output appears in the real output.

Each run is limited to 4 tool runs and 5 model calls. If Claude can't be reached, the app says so and offers a clearly labeled saved replay; it never shows a made-up report. Suggestions are labeled as a new test, a behavior change or a refactoring, and the code is never changed.

Cases: `calculator` and `task_counter` (required) and `average` (optional extra).

## What's in this repository

| Path | What it is |
|---|---|
| `app.py` | Streamlit page: case selector, request box, Run my buddy, Reset, activity trace, report, and Replay mode |
| `agent.py` | The bounded agent loop, request validation and Claude API calls, plus a command-line runner |
| `system_prompt.txt` | Coach Tessa's prompt: purpose, tools, evidence rules, report format and personality |
| `tools.py` | The starter's `inspect_case` and `run_checks` tools, unchanged |
| `case_requirements.json`, `sample_code/`, `tests/` | The starter's classroom cases and supplied tests, unchanged; some tests fail on purpose |
| `replays/` | Two saved live runs (calculator and task_counter) shown in Replay mode |
| `agent_tests/` | Checks for the loop and the page, using a fake model, so they cost no API credits |
| `docs/design_note.md` | One-page design note |
| `requirements.txt` | Tested versions: pytest 9.2.0, streamlit 1.68.0, anthropic 2.17.0 |
| `report_template.md` | The starter's report template |

## Run it locally

Tested on Python 3.14, the version the app is deployed on. You need your own Anthropic API key.

```text
python -m venv .venv
# macOS/Linux: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Put the key in `.streamlit/secrets.toml`, which `.gitignore` keeps out of Git:

```toml
ANTHROPIC_API_KEY = "your-key-here"
# Optional: CLAUDE_MODEL = "claude-opus-5-5", CLAUDE_EFFORT = "low", DAILY_RUN_LIMIT = 100
```

Then start the app:

```text
python -m streamlit run app.py
```

Other commands:

```text
python -m pytest -q agent_tests                # loop and page checks with a fake model (no credits)
python -m pytest -q tests/test_calculator.py   # supplied tests: 1 fails on purpose
python agent.py calculator                     # one live run in the terminal
python agent.py task_counter --save my_run.json
```

## Deployment

The app runs on Streamlit Community Cloud from the `main` branch, entry point `app.py`, Python 3.14. The API key is stored in the app's Secrets settings, never in the code.

To protect the API credits, each browser session gets 10 live runs, the whole app has a daily cap (`DAILY_RUN_LIMIT`, default 100), and an identical request within 10 minutes reuses the earlier live run with a "Reused result" label.

To test the error handling without touching the real settings, add `?test=outage` to the address. Runs then fail on purpose with an honest error message and an offer of a saved replay.
