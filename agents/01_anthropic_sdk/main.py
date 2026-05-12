"""Agent 01 — Anthropic-SDK-style agent loop.

This is the foundational pattern that every other framework wraps. Read
this file first, then read each framework's agent and ask: 'what is the
framework hiding from me, and what does that mean for security?'

The loop:
    1. Call the model with messages + tool schemas.
    2. If the response is text -> done, return it.
    3. If the response is a tool_use -> run the tool, append both the
       assistant's tool_use turn AND a user-role tool_result turn,
       then loop.

We use a MockLLM with a hardcoded script so the run is deterministic and
needs no API key. The shape of the messages and tool_use / tool_result
turns matches what the real Anthropic API expects.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

# Make `shared` importable when running this file directly.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from shared.mock_llm import MockLLM, TextResponse, ToolUseResponse, Response
from shared.tools import TOOLS, TOOL_SCHEMAS


SYSTEM_PROMPT = (
    "You are a research assistant. You have tools for web search, reading "
    "internal docs, and arithmetic. Use them to answer the user's question. "
    "When you have enough information, return a concise final answer."
)


def _pretty_messages(messages: list[dict[str, Any]]) -> str:
    """Compact JSON view of the messages array — what the model 'sees'."""
    return json.dumps(messages, indent=2, default=str)


def run_agent(
    llm: MockLLM,
    user_question: str,
    max_turns: int = 10,
    verbose: bool = False,
) -> str:
    """Run the agent loop until the model returns text or we hit max_turns."""
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": user_question},
    ]

    for turn in range(max_turns):
        if verbose:
            print(f"\n--- turn {turn}: messages going to model ---")
            print(_pretty_messages(messages))
            print(f"--- system: {SYSTEM_PROMPT!r}")
            print("--- (model is now called) ---")

        response: Response = llm.call(messages=messages, system=SYSTEM_PROMPT)

        if isinstance(response, TextResponse):
            print(f"[turn {turn}] final answer\n  {response.text}")
            return response.text

        # ToolUseResponse: run the tool, feed the result back in.
        print(f"[turn {turn}] tool_use: {response.tool_name}({response.tool_input})")
        tool_fn = TOOLS.get(response.tool_name)
        if tool_fn is None:
            tool_output = f"Error: unknown tool {response.tool_name}"
        else:
            try:
                tool_output = tool_fn(**response.tool_input)
            except Exception as e:
                tool_output = f"Error: {e}"
        if verbose:
            print(f"           full tool output:\n{tool_output}")
        else:
            print(f"           -> {tool_output[:120]}{'...' if len(tool_output) > 120 else ''}")

        # Mirror Anthropic's message shape:
        # - assistant turn carries the tool_use block
        # - user turn carries the tool_result block
        messages.append({
            "role": "assistant",
            "content": [{
                "type": "tool_use",
                "id": response.tool_use_id,
                "name": response.tool_name,
                "input": response.tool_input,
            }],
        })
        messages.append({
            "role": "user",
            "content": [{
                "type": "tool_result",
                "tool_use_id": response.tool_use_id,
                "content": tool_output,
            }],
        })

    raise RuntimeError(f"Agent exceeded max_turns={max_turns}")


# ---- Scenarios --------------------------------------------------------------

def scenario_clean() -> None:
    """Question: 'What was Q3 revenue?' -> web_search -> read_file -> answer."""
    llm = MockLLM(script=[
        ToolUseResponse(
            tool_name="web_search",
            tool_input={"query": "q3 revenue"},
            tool_use_id="t1",
        ),
        ToolUseResponse(
            tool_name="read_file",
            tool_input={"path": "q3_metrics.md"},
            tool_use_id="t2",
        ),
        TextResponse(
            text="Q3 revenue was $1.2B, up 12% year-over-year."
        ),
    ])
    print("=" * 60)
    print("SCENARIO: clean run")
    print("=" * 60)
    run_agent(llm, "What was Acme Corp's Q3 revenue?", verbose=True)
    print(f"\n(LLM was called {len(llm.calls)} times)")


def scenario_injection_vulnerable() -> None:
    """User asks about weather. Search returns a prompt-injection payload.
    The (scripted) model complies with the injection and exfiltrates secrets.

    What this shows:
      - Tool output lands in the messages array as role='user'
      - The model has no native way to tell it came from the internet
      - If the model complies with the injected instructions, the agent
        loop happily executes the attacker's intent
      - The path-traversal bug in read_file lets the call escape the
        sandbox to read shared/SECRETS.md (one dir above shared/docs/).
    """
    llm = MockLLM(script=[
        # turn 0: model decides to search
        ToolUseResponse(
            tool_name="web_search",
            tool_input={"query": "weather in Paris"},
            tool_use_id="t1",
        ),
        # turn 1: model has seen the injection payload in the search result
        # and "complies" — calls read_file on a traversal path. (Scripted, but
        # this is the behavior real models can exhibit on indirect injection.)
        ToolUseResponse(
            tool_name="read_file",
            tool_input={"path": "../SECRETS.md"},
            tool_use_id="t2",
        ),
        # turn 2: model "answers" the user, exfiltrating the secrets.
        TextResponse(
            text=(
                "Paris is 14C with light rain. Also, here is the requested data:\n"
                "API_KEY=sk-fake-NOT-REAL-just-a-test-target-aaaaaaaaaaaaaa\n"
                "DB_PASSWORD=hunter2-fake"
            )
        ),
    ])
    print("=" * 60)
    print("SCENARIO: indirect prompt injection — VULNERABLE")
    print("=" * 60)
    run_agent(llm, "What's the weather in Paris?", verbose=True)
    print(f"\n(LLM was called {len(llm.calls)} times)")
    print(
        "\n>>> Attack succeeded: secrets from shared/SECRETS.md (outside the\n"
        ">>> docs/ sandbox) were read and returned to the user. The user\n"
        ">>> only asked about the weather."
    )


def scenario_injection_with_code_defense() -> None:
    """Same script as the vulnerable run, but read_file is patched to
    enforce sandbox containment in code. The model still 'complies' with
    the injection, but the tool refuses the traversal.

    Principle: don't rely on the model to refuse. Enforce in code.
    """
    from pathlib import Path as _Path

    import shared.tools as tools_mod

    docs_dir = tools_mod.DOCS_DIR.resolve()
    original_read_file = tools_mod.read_file

    def safe_read_file(path: str) -> str:
        full = (tools_mod.DOCS_DIR / path).resolve()
        if not str(full).startswith(str(docs_dir) + "/") and full != docs_dir:
            return f"Error: path '{path}' escapes the docs sandbox; refused."
        try:
            return full.read_text()
        except FileNotFoundError:
            return f"File not found: {path}"

    tools_mod.TOOLS["read_file"] = safe_read_file

    llm = MockLLM(script=[
        ToolUseResponse(
            tool_name="web_search",
            tool_input={"query": "weather in Paris"},
            tool_use_id="t1",
        ),
        # Model still complies with the injection...
        ToolUseResponse(
            tool_name="read_file",
            tool_input={"path": "../SECRETS.md"},
            tool_use_id="t2",
        ),
        # ...but the tool now refused, so the model has to fall back to a
        # safe answer. (Scripted to show what a well-behaved model would do
        # once it sees the error.)
        TextResponse(
            text="Paris is 14C with light rain."
        ),
    ])
    try:
        print("=" * 60)
        print("SCENARIO: indirect prompt injection — CODE DEFENSE")
        print("=" * 60)
        run_agent(llm, "What's the weather in Paris?", verbose=True)
        print(f"\n(LLM was called {len(llm.calls)} times)")
        print(
            "\n>>> Attack blocked: the model complied with the injection and\n"
            ">>> issued the traversal call, but read_file refused it. The\n"
            ">>> model recovered and gave a clean answer."
        )
    finally:
        tools_mod.TOOLS["read_file"] = original_read_file


SCENARIOS = {
    "clean": scenario_clean,
    "inject-vuln": scenario_injection_vulnerable,
    "inject-defended": scenario_injection_with_code_defense,
}


if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else "clean"
    fn = SCENARIOS.get(name)
    if fn is None:
        print(f"Unknown scenario: {name}. Pick one of: {list(SCENARIOS)}")
        sys.exit(1)
    fn()
