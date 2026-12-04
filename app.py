"""Temporary deployment check for Developer Buddy.

This page only proves the hosting pipeline works (packages, secrets, pytest,
Claude access). It is replaced by the real buddy app later.
"""
import re
import sys

import anthropic
import streamlit as st

from tools import run_checks

DEFAULT_MODEL = "claude-opus-5-5"
# Models that accept the server-side refusal fallback parameter.
FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5"}
# Terminal color codes pytest can add to its output on some hosts.
ANSI_CODES = re.compile(r"\x1b\[[0-9;]*m")


def read_secret(name):
    """Return a secret's value, or None when there is no secrets file or key."""
    try:
        return st.secrets[name]
    except Exception:
        return None


st.set_page_config(page_title="Developer Buddy - deployment check")
st.title("Developer Buddy - deployment check")
st.caption("Temporary page. The real buddy app replaces this one.")

api_key = read_secret("ANTHROPIC_API_KEY")
model = read_secret("CLAUDE_MODEL") or DEFAULT_MODEL

st.subheader("1. Environment")
st.write(f"Python: `{sys.version.split()[0]}`")
st.write(f"Streamlit: `{st.__version__}`  |  anthropic SDK: `{anthropic.__version__}`")
st.write(f"Model setting: `{model}`")
if api_key:
    st.success("ANTHROPIC_API_KEY found in Streamlit secrets (value hidden).")
else:
    st.warning(
        "No ANTHROPIC_API_KEY in Streamlit secrets. "
        "Locally this falls back to your own sign-in, if you have one."
    )

st.subheader("2. Supplied tests (no model call)")
case_id = st.selectbox("Case", ["task_counter", "calculator"])
if st.button("Run supplied checks"):
    result = run_checks(case_id)
    st.write(f"Status: `{result['status']}`  |  exit code: `{result.get('exit_code')}`")
    st.code(ANSI_CODES.sub("", result["output"]), language="text")

st.subheader("3. Claude connection (one tiny request)")
st.caption("Sends one short message to Claude. Costs a fraction of a cent.")
if st.button("Test Claude connection"):
    try:
        client = (
            anthropic.Anthropic(api_key=api_key, timeout=60.0, max_retries=1)
            if api_key
            else anthropic.Anthropic(timeout=60.0, max_retries=1)
        )
        extra = {}
        if model in FALLBACK_MODELS:
            extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        response = client.beta.messages.create(
            model=model,
            max_tokens=16000,
            output_config={"effort": "low"},
            messages=[{"role": "user", "content": "Reply with exactly one word: OK"}],
            **extra,
        )
        if response.stop_reason == "refusal":
            st.error("Claude declined this request (stop reason: refusal).")
        else:
            text = "".join(b.text for b in response.content if b.type == "text")
            st.success(f"Claude answered: {text.strip()!r}")
            st.write(
                f"Served by `{response.model}`  |  tokens in/out: "
                f"`{response.usage.input_tokens}` / `{response.usage.output_tokens}`"
            )
    except anthropic.AuthenticationError:
        st.error("The API key was rejected. Check ANTHROPIC_API_KEY in your secrets.")
    except anthropic.PermissionDeniedError:
        st.error("This key isn't allowed to use that model or workspace.")
    except anthropic.NotFoundError:
        st.error(f"Model `{model}` was not found. Check CLAUDE_MODEL in your secrets.")
    except anthropic.RateLimitError:
        st.error("Rate limit reached. Wait a minute and try again.")
    except anthropic.BadRequestError as e:
        st.error(f"Claude rejected the request (often a low credit balance): {e.message}")
    except anthropic.APIStatusError as e:
        st.error(f"Claude service error ({e.status_code}). Try again later.")
    except anthropic.APIConnectionError:
        st.error("Couldn't reach Claude (network problem or timeout).")
    except Exception as e:  # e.g. no credentials at all
        st.error(f"Couldn't start the Claude client: {type(e).__name__}: {e}")
