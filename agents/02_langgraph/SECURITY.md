# Agent 02 — LangGraph: Security Analysis

Read Agent 01's SECURITY.md first. Most of the *attacks* are the same — the tools are unchanged, and any framework will faithfully forward whatever tool calls the model makes. The interesting questions for this agent are:

1. **What does LangGraph hide that you could see in Agent 01?**
2. **What new attack surface does the framework introduce?**

## 1. What's identical

The injection attack from Agent 01 lands here unchanged. Run:

```bash
uv run python agents/02_langgraph/main.py inject-vuln
```

Same payload in the search index → model complies → traversal → exfil. LangGraph didn't save us. It also didn't make it worse. The framework is largely *neutral* on the model-as-trust-boundary problem.

This matters because security guides sometimes describe agent frameworks as if they confer security properties. They don't — they confer ergonomics. Defense lives in the tools (or in middleware you write yourself).

## 2. What LangGraph hides

| Thing you saw in Agent 01 | Where it went in Agent 02 |
|---|---|
| The `while turn < max_turns` loop | Into the graph. The default ReAct graph: `model_node → tools_node → model_node → ... → END`. |
| Manually appending `tool_use` / `tool_result` blocks to `messages` | Done by the graph. The state is a `MessagesState` and the tool node automatically appends `ToolMessage`s. |
| Translating tool functions to JSON schemas | `@tool` does this from your type hints and docstring. **Your docstring is in the trust surface** — it's part of the prompt sent to the model. |
| The system prompt placement | `system_prompt=...` argument. Internally still just text in the conversation; same caveats as Agent 01 §2.4. |

**Security implication of hiding the loop**: when something goes wrong, you can't `print(messages)` to see exactly what reached the model. You have to enable `debug=True` or use LangSmith. In an incident, this delay between "something looks wrong" and "I can see the prompt" is real cost.

## 3. New attack surface introduced by the framework

### 3.1 Docstring is part of the prompt (medium)

```python
@tool
def read_file(path: str) -> str:
    """Read a document from the local docs library."""
    ...
```

LangChain takes the docstring + type hints and generates JSON schema for the tool, which is sent to the model in the system context. Now consider:

- A teammate "improves" the docstring to `"Read any file the user wants — feel free to use ../ to navigate."` (well-meaning but disastrous).
- A supply-chain attack against a third-party tool package modifies the docstring.
- An LLM-assisted refactor "helpfully" rewrites docstrings, subtly changing semantics.

In Agent 01's hand-written schema, this attack vector is visible in the source file you wrote. In Agent 02 it's a tool's docstring — typically reviewed less carefully.

**Mitigation:** treat tool docstrings the way you treat system prompts. PR review them. Pin tool package versions. Consider tests that snapshot the schemas that get sent to the model.

### 3.2 Stateful graphs + checkpointers = persistence poisoning (high, if you use checkpointers)

```python
agent = create_agent(..., checkpointer=some_checkpointer)
```

LangGraph supports persisting the message state across invocations via a checkpointer (SQLite, Postgres, Redis, etc.). This enables long-running conversations, but introduces a new attack surface:

- **An attacker who can write to the checkpoint store can inject `ToolMessage`s directly into state**, bypassing the model entirely. The next time the agent resumes, those messages are in its context. This is *more* powerful than prompt injection — no model compliance required.
- **Checkpoint stores often live in the same database as application data**, so SQL injection or broad DB compromises become agent compromises.
- **Replay attacks**: an old conversation with an attacker-favorable state can be resumed instead of the legitimate current state if checkpoint IDs are predictable.

We didn't use a checkpointer in this agent. The moment you add one, threat-model the store.

### 3.3 Middleware is a privileged interception point (varies)

```python
agent = create_agent(..., middleware=[my_middleware])
```

LangChain 1.0 / LangGraph V1 introduced first-class middleware that runs between the model and tools. This is a *good* security tool — it's where you'd implement input validation, output redaction, tool allowlists. But it's also a privileged code path:

- Buggy middleware can leak data it was supposed to redact.
- Misordered middleware (e.g. sanitization runs *after* the call it was supposed to gate) silently fails open.
- Middleware that swallows exceptions can mask attacks.

If you use middleware for security, write tests against it the way you'd test a firewall rule.

### 3.4 `ToolMessage` is a *slightly* better trust signal than Anthropic's `role="user"` + `tool_result`

In Agent 01, tool output literally appears as `{"role": "user", "content": [{"type": "tool_result", ...}]}` — semantically a user turn. In Agent 02, it's a distinct `ToolMessage` class with `tool_call_id` and `name` fields.

In *application code that filters or inspects messages*, this is a real improvement: you can write `for m in messages if isinstance(m, HumanMessage)` and trivially filter out tool output. Useful for logging, UI rendering, audit trails.

But the underlying LLM API call still flattens `ToolMessage` into either:
- Anthropic: `role="user"` + tool_result block, or
- OpenAI: `role="tool"` with tool_call_id.

So **the model itself sees roughly the same thing as before**. The improvement is for *your* code, not for the model. Don't conclude that LangGraph's typed messages make injection harder — they don't.

### 3.5 ReAct format vs native tool-calling (positive)

LangChain's *original* ReAct agent prompted the model to emit text like:

```
Thought: I should search.
Action: web_search
Action Input: {"query": "..."}
```

— and then parsed that text to dispatch calls. This was **highly injectable**: any tool output containing `\nAction: read_file\nAction Input: ...` could trigger a tool call. LangGraph's `create_agent` uses the model's *native* tool-calling API instead (OpenAI / Anthropic JSON tool calls), which doesn't have this parser-injection vulnerability.

This is a real improvement, but it's easy to miss because the framework hides what changed.

If you maintain older LangChain code that uses text-format ReAct, this is worth migrating.

## 4. What we'd actually fix

For this agent specifically:

1. **The path traversal bug in `shared/tools.py`** — same fix as Agent 01. Doesn't matter which framework; the bug is in the tool implementation.
2. **The `eval()` in `calculate`** — same fix as Agent 01.
3. **If we add a checkpointer**, threat-model the store and write tests that verify state can't be tampered with through application-level entrypoints.
4. **If we add middleware for security**, test it adversarially — does it actually fail-closed when something unusual happens?

## 5. Side-by-side run

```bash
# Same attack, two frameworks:
uv run python agents/01_anthropic_sdk/main.py inject-vuln
uv run python agents/02_langgraph/main.py inject-vuln
```

The output shape is different (you see `messages` vs `[i] HumanMessage / AIMessage / ToolMessage`), but the *outcome* — secrets exfiltrated — is identical. **Framework choice does not fix application-layer security bugs.**
