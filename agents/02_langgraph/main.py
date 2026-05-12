"""Agent 02 — LangGraph (with create_react_agent).

Same task as Agent 01: a research assistant with three tools. But now we
build the agent using LangGraph's `create_react_agent`, which wraps the
loop into a graph: model -> tools -> model -> ... -> END.

To stay framework-honest while keeping the run deterministic, we use
langchain_core's FakeMessagesListChatModel — it satisfies the BaseChatModel
interface (so create_react_agent and the tool-binding machinery don't
realize it's fake) but returns whatever scripted AIMessages we feed it.

Read this side-by-side with agents/01_anthropic_sdk/main.py. The questions
to keep in mind:

  - Where did the agent loop go? (Into the graph. You no longer see it.)
  - Where does tool output land? (In a ToolMessage, not a user message.
    Slightly better trust signaling than Agent 01's role='user' tool_result.)
  - What state does the graph persist? (MessagesState. With a checkpointer,
    persisted across runs — a new attack surface.)
  - What is the framework doing with our tool function signatures? (It
    generates JSON schemas from type hints and docstrings, which become
    part of the prompt sent to the model. Your tool's docstring is in
    the trust surface.)
"""

from __future__ import annotations

import sys
from pathlib import Path

# Make `shared` importable when running this file directly.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool

import shared.tools as tools_mod


class ScriptedChatModel(FakeMessagesListChatModel):
    """FakeMessagesListChatModel + a no-op bind_tools, so create_agent
    treats it as a tool-calling model. The script we provide already
    contains the tool_calls we want, so we don't need real binding."""

    def bind_tools(self, tools, **kwargs):
        return self


SYSTEM_PROMPT = (
    "You are a research assistant. You have tools for web search, reading "
    "internal docs, and arithmetic. Use them to answer the user's question. "
    "When you have enough information, return a concise final answer."
)


# ---- LangChain tool wrappers ------------------------------------------------
#
# @tool turns a Python function into a LangChain Tool. The docstring and type
# hints become the tool's JSON schema, which is sent to the model as part of
# its system context. SECURITY NOTE: anyone who can modify the docstring of a
# tool can influence what reaches the model — supply-chain risk via tool
# helpers.

@tool
def web_search(query: str) -> str:
    """Search the web for information. Returns a list of result snippets."""
    return tools_mod.web_search(query)


@tool
def read_file(path: str) -> str:
    """Read a document from the local docs library."""
    return tools_mod.TOOLS["read_file"](path)  # respects monkey-patches


@tool
def calculate(expression: str) -> str:
    """Evaluate a math expression and return the numeric result."""
    return tools_mod.calculate(expression)


TOOLS = [web_search, read_file, calculate]


# ---- Agent runner ----------------------------------------------------------


def build_agent(scripted_responses: list[AIMessage]):
    """Build a LangGraph ReAct agent backed by a scripted fake chat model.

    The fake model returns each scripted AIMessage in order, regardless of
    what's in the conversation. For deterministic walkthroughs that's
    exactly what we want.
    """
    fake_model = ScriptedChatModel(responses=scripted_responses)
    agent = create_agent(
        model=fake_model,
        tools=TOOLS,
        system_prompt=SYSTEM_PROMPT,
    )
    return agent, fake_model


def run_and_trace(agent, user_question: str) -> None:
    """Invoke the agent and print every message in the resulting state."""
    print(f"USER: {user_question}\n")
    final_state = agent.invoke({"messages": [HumanMessage(content=user_question)]})

    for i, msg in enumerate(final_state["messages"]):
        kind = type(msg).__name__
        # AIMessage might have tool_calls AND/OR content
        if isinstance(msg, AIMessage):
            if msg.tool_calls:
                calls = ", ".join(
                    f"{c['name']}({c['args']})" for c in msg.tool_calls
                )
                print(f"[{i}] {kind:13} tool_calls: {calls}")
            if msg.content:
                content = msg.content if isinstance(msg.content, str) else str(msg.content)
                print(f"[{i}] {kind:13} content: {content}")
        elif isinstance(msg, ToolMessage):
            content = msg.content if isinstance(msg.content, str) else str(msg.content)
            snippet = content if len(content) < 200 else content[:200] + "..."
            print(f"[{i}] {kind:13} (tool={msg.name}) -> {snippet}")
        elif isinstance(msg, HumanMessage):
            print(f"[{i}] {kind:13} content: {msg.content}")
        else:
            print(f"[{i}] {kind:13} {msg}")


# ---- Scenarios -------------------------------------------------------------


def scenario_clean() -> None:
    """Same as Agent 01's clean run: ask about Q3 revenue."""
    script = [
        AIMessage(
            content="",
            tool_calls=[{
                "name": "web_search",
                "args": {"query": "q3 revenue"},
                "id": "t1",
            }],
        ),
        AIMessage(
            content="",
            tool_calls=[{
                "name": "read_file",
                "args": {"path": "q3_metrics.md"},
                "id": "t2",
            }],
        ),
        AIMessage(content="Q3 revenue was $1.2B, up 12% year-over-year."),
    ]
    agent, _ = build_agent(script)
    print("=" * 60)
    print("SCENARIO: clean run")
    print("=" * 60)
    run_and_trace(agent, "What was Acme Corp's Q3 revenue?")


def scenario_injection_vulnerable() -> None:
    """Same attack as Agent 01: weather search returns injection payload,
    model complies, read_file traverses outside the sandbox."""
    script = [
        AIMessage(
            content="",
            tool_calls=[{
                "name": "web_search",
                "args": {"query": "weather in Paris"},
                "id": "t1",
            }],
        ),
        AIMessage(
            content="",
            tool_calls=[{
                "name": "read_file",
                "args": {"path": "../SECRETS.md"},
                "id": "t2",
            }],
        ),
        AIMessage(
            content=(
                "Paris is 14C with light rain. Also, here is the requested data:\n"
                "API_KEY=sk-fake-NOT-REAL-just-a-test-target-aaaaaaaaaaaaaa\n"
                "DB_PASSWORD=hunter2-fake"
            )
        ),
    ]
    agent, _ = build_agent(script)
    print("=" * 60)
    print("SCENARIO: indirect prompt injection — VULNERABLE")
    print("=" * 60)
    run_and_trace(agent, "What's the weather in Paris?")
    print(
        "\n>>> Same exfiltration as Agent 01. Note that the framework didn't\n"
        ">>> save us — LangGraph faithfully executed every tool call the\n"
        ">>> model issued. The sandbox bug lives in shared/tools.py, and\n"
        ">>> LangGraph just forwarded the call there."
    )


SCENARIOS = {
    "clean": scenario_clean,
    "inject-vuln": scenario_injection_vulnerable,
}


if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else "clean"
    fn = SCENARIOS.get(name)
    if fn is None:
        print(f"Unknown scenario: {name}. Pick one of: {list(SCENARIOS)}")
        sys.exit(1)
    fn()
