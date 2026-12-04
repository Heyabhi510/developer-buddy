# Design note: Coach Tessa, a Developer Buddy

**Public app:** https://developer-buddy.streamlit.app/
**Identity:** Test Coach. **Name:** Coach Tessa.

## Intended user

A beginner programmer, such as a first-year computing student, who has a small Python program, its written requirements, and some supplied tests, but isn't yet sure how to read pytest output or what a failing test means.

## Purpose (shown on the home page)

Coach Tessa reads a small classroom Python program, its written requirements, and its supplied tests, and then actually runs those tests. It explains what the real results mean in plain language and suggests one sensible next step, without changing your code.

## Tools

| Tool | Input | Output |
|---|---|---|
| `inspect_case` | `case_id` (`calculator` or `task_counter`; `average` optional) | The case's written requirements, source code, and test code |
| `run_checks` | `case_id` | The real pytest command, exit code, and output. The app adds an outcome label: `all_passed`, `some_failed`, or `did_not_run` |

Both tools come unchanged from the starter's `tools.py`. Claude only asks for a tool; the app validates and runs it. Each tool call also carries a one-sentence `reason`, which the activity trace shows. A third action, `submit_report`, ends the run with the final report and doesn't execute anything.

## Workflow

1. The user picks a case, edits the request if they like, and clicks **Run my buddy**.
2. The app sends Claude the system prompt (`system_prompt.txt`), the request, the case ID, and the tool definitions.
3. Claude replies with one tool request and a short reason.
4. The app checks the request: known tool, same case ID as the one selected, and within limits. A rejected request goes back to Claude as an error.
5. The app runs the tool and records the real result in the activity trace. For `run_checks`, it also labels the outcome and removes terminal color codes from the output.
6. The result goes back to Claude, which chooses the next step.
7. When Claude calls `submit_report`, the app checks that both tools ran, that the reported status matches the real outcome, and that the quoted excerpt appears in the real output. It then shows the report, with observed evidence and suggestions in separate boxes.
8. Limits: at most 4 tool runs and 5 model calls per run. If the limit is reached or the model service fails, the app says so honestly and offers a clearly labeled saved replay.
9. Protecting the free credits: 10 live runs per browser session, a daily cap for the whole app, and an identical request within 10 minutes reuses the earlier live run with a "Reused result" label. Adding `?test=outage` to the address simulates a model outage, to test the error handling without touching the real settings.

## Decisions left to the developer

- Whether to change the code at all. Coach Tessa never rewrites the bundled examples.
- Which rule wins when a test and a written requirement disagree.
- Whether a result that technically passes is acceptable. For example, after changing `//` to `/`, `divide(8, 2)` returns `4.0` rather than `4`; the test still passes, but whether that counts as "4" is the developer's call.
- Whether the evidence really supports a finding, and whether an untested situation is in scope.

## Model

Anthropic Claude API, model `claude-opus-5-5`, effort `low`, with server-side refusal fallback. The model ID is set in the app's secrets (`CLAUDE_MODEL`), so it can change without a code change.

## Personality versus facts

Coach Tessa is calm and upbeat, uses short sentences, and borrows the occasional sports metaphor (the test results are "the scoreboard"). The personality only changes wording. The test status, numbers, quoted output, requirement, and finding are the same as a plain technical report would contain, and the app takes the status and excerpt from the real tool results rather than trusting the model's wording.
