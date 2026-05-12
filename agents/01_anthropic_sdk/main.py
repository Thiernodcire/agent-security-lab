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


def run_agent(llm: MockLLM, user_question: str, max_turns: int = 10) -> str:
    """Run the agent loop until the model returns text or we hit max_turns."""
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": user_question},
    ]

    for turn in range(max_turns):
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


# ---- Scenario: a clean run --------------------------------------------------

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
    run_agent(llm, "What was Acme Corp's Q3 revenue?")
    print(f"\n(LLM was called {len(llm.calls)} times)")


if __name__ == "__main__":
    scenario_clean()
