# agent-security-lab

A learning project: build the **same** simple agent across multiple frameworks, then analyze the security implications of each.

## Why

Most agent tutorials show you how to *build* an agent. Very few walk through what an agent's **attack surface** actually looks like — what an attacker controls, what flows untrusted into the model's context, what a tool call can do that the developer didn't intend.

This repo builds one toy agent ("research assistant" — LLM + a few tools) across five different stacks, with mocked LLM responses so iteration is fast and deterministic. Each agent ships with a `SECURITY.md` walking through its specific threat model.

## The agent (same task in every framework)

A research assistant with three tools:

1. `web_search(query)` — returns mocked search results
2. `read_file(path)` — reads from a sandboxed `docs/` directory
3. `calculate(expression)` — evaluates a math expression

The agent answers a user question by chaining tool calls.

## Frameworks covered

| #   | Framework         | What it teaches                                              |
| --- | ----------------- | ------------------------------------------------------------ |
| 01  | Claude Agent SDK  | Minimal agent loop; clean baseline                           |
| 02  | LangGraph         | Graph-based agents; tool wrapping; prompt template injection |
| 03  | OpenAI Agents SDK | Server-managed state; file uploads; code interpreter         |
| 04  | CrewAI            | Multi-agent; inter-agent prompt injection                    |
| 05  | Raw loop          | No framework — clarifies what the others hide                |

## Security themes

Each agent's `SECURITY.md` covers (where relevant):

- **Prompt injection** — direct (user input) and indirect (tool output, file contents, web pages)
- **Tool permission scope** — what an over-privileged tool can do
- **Untrusted data in context** — when web/file content reaches the model unsanitized
- **Multi-agent trust boundaries** — one agent prompt-injecting another
- **Secrets / credential exposure** — what the model can see in its context
- **Code execution sandboxing** — when tools can run code, what's the blast radius
- **Memory & persistence poisoning** — when prior conversation state is attacker-controlled

## Setup

```bash
# Requires uv (https://github.com/astral-sh/uv) and Python 3.12+
uv sync
```

Each agent lives in `agents/NN_<framework>/` and is runnable on its own:

```bash
cd agents/01_claude_agent_sdk
uv run python main.py
```

By default agents use scripted/mocked LLM responses — no API key required.

## Status

- [x] 01_anthropic_sdk — clean run + indirect-injection (vulnerable + code-defended) + SECURITY.md
- [x] 02_langgraph — same scenarios via `create_agent` + SECURITY.md comparing trust surface
- [ ] 03_openai_agents
- [ ] 04_crewai
- [ ] 05_raw_loop

## Disclaimer

This repo deliberately builds **intentionally weak** agents to study attacks against them. Do not run code from `attacks/` directories against production systems or systems you don't own. Educational use only.
