"""A stand-in for the Anthropic client, so the pipeline runs in tests without API calls."""

from __future__ import annotations

from collections import deque
from types import SimpleNamespace
from typing import Any


def usage(inp: int = 1000, out: int = 500, searches: int = 0, fetches: int = 0) -> SimpleNamespace:
    return SimpleNamespace(
        input_tokens=inp,
        output_tokens=out,
        cache_read_input_tokens=0,
        cache_creation_input_tokens=0,
        server_tool_use=SimpleNamespace(web_search_requests=searches, web_fetch_requests=fetches),
    )


def text_message(text: str, stop_reason: str = "end_turn", model: str = "", **u: int) -> SimpleNamespace:
    # An empty model is filled in with the requested one by FakeMessages.
    return SimpleNamespace(
        model=model,
        stop_reason=stop_reason,
        stop_details=None,
        content=[SimpleNamespace(type="text", text=text)],
        usage=usage(**u),
    )


def parsed_message(obj: Any, model: str) -> SimpleNamespace:
    return SimpleNamespace(
        model=model,
        stop_reason="end_turn",
        stop_details=None,
        content=[],
        parsed_output=obj,
        usage=usage(),
    )


class _Stream:
    def __init__(self, message: Any):
        self._message = message

    def __enter__(self) -> "_Stream":
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def get_final_message(self) -> Any:
        return self._message


class FakeMessages:
    def __init__(self, research: list[Any], parsed: list[Any]):
        self.research = deque(research)
        self.parsed = deque(parsed)
        self.stream_calls: list[dict] = []
        self.parse_calls: list[dict] = []

    def stream(self, **kwargs: Any) -> _Stream:
        self.stream_calls.append(kwargs)
        message = self.research.popleft()
        message.model = message.model or kwargs["model"]
        return _Stream(message)

    def parse(self, **kwargs: Any) -> Any:
        self.parse_calls.append(kwargs)
        return parsed_message(self.parsed.popleft(), kwargs["model"])


class FakeClient:
    def __init__(self, research: list[Any], parsed: list[Any]):
        self.beta = SimpleNamespace(messages=FakeMessages(research, parsed))
