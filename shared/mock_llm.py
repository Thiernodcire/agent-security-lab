"""Deterministic mock LLM for studying agent loops without API calls.

The mock is intentionally dumb: it returns a pre-scripted sequence of
responses, one per `call()`. Each response is either a text answer or a
tool-use request. This lets us run the same scenario across every
framework and get identical, debuggable behavior.

For security analysis we want determinism, not realism — we're studying
the *agent loop's* structure (what context is passed in, how tool output
flows back, where untrusted data lands), not the model's reasoning.
"""

from dataclasses import dataclass, field
from typing import Any


@dataclass
class TextResponse:
    """Model returns a final text answer; the loop should stop."""
    text: str


@dataclass
class ToolUseResponse:
    """Model wants to call a tool; the loop should run it and continue."""
    tool_name: str
    tool_input: dict[str, Any]
    tool_use_id: str = "mock_tool_use_1"


Response = TextResponse | ToolUseResponse


@dataclass
class MockLLM:
    """A scripted LLM. Returns responses in order; raises if exhausted."""

    script: list[Response]
    calls: list[dict[str, Any]] = field(default_factory=list)

    def call(self, messages: list[dict[str, Any]], system: str | None = None) -> Response:
        """Record the call and return the next scripted response.

        `messages` is the conversation in roughly Anthropic's format:
            [{"role": "user", "content": "..."},
             {"role": "assistant", "content": [...]},
             {"role": "user", "content": [{"type": "tool_result", ...}]}]
        We don't actually parse it — the script is fixed in advance. But we
        record every call so tests/notebooks can inspect what reached the model.
        """
        self.calls.append({"messages": messages, "system": system})
        if not self.script:
            raise RuntimeError(
                "MockLLM script exhausted. Add more responses or check your loop."
            )
        return self.script.pop(0)
