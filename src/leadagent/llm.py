"""Thin layer over the Anthropic SDK.

Two kinds of calls:
- research(): Claude browses with the server-side web search and web fetch
  tools and answers in free text with source URLs.
- extract(): Claude turns that text into a validated pydantic object
  (structured outputs), without tools.

Keeping them apart makes each step cheap to debug: the research text is saved
next to the results, and extraction can be re-run on it without new searches.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, TypeVar

import anthropic
from pydantic import BaseModel

from .config import FALLBACK_BETAS, FALLBACKS, PRICES_PER_MTOK, WEB_SEARCH_USD_PER_1K, Settings

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class RefusalError(RuntimeError):
    """The model (and its fallback) declined the request."""


class BudgetExceeded(RuntimeError):
    """The run has spent its budget; no further requests are sent."""


class StartupBudgetExceeded(BudgetExceeded):
    """One startup has spent its share; the next startup may still run."""


@dataclass
class StepUsage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    web_searches: int = 0
    web_fetches: int = 0
    cost_usd: float = 0.0


@dataclass
class UsageTracker:
    """Adds up tokens, tool calls and estimated cost per pipeline step."""

    default_model: str
    steps: dict[str, StepUsage] = field(default_factory=lambda: defaultdict(StepUsage))

    def add(self, step: str, model: str, usage: Any) -> float:
        prices = PRICES_PER_MTOK.get(model) or PRICES_PER_MTOK[self.default_model]
        s = self.steps[step]
        inp = usage.input_tokens or 0
        out = usage.output_tokens or 0
        cache_read = getattr(usage, "cache_read_input_tokens", 0) or 0
        cache_write = getattr(usage, "cache_creation_input_tokens", 0) or 0
        server = getattr(usage, "server_tool_use", None)
        searches = (getattr(server, "web_search_requests", 0) or 0) if server else 0
        fetches = (getattr(server, "web_fetch_requests", 0) or 0) if server else 0

        p_in, p_out, p_read, p_write = prices["input"], prices["output"], prices["cache_read"], prices["cache_write"]
        threshold = prices.get("long_threshold")
        if threshold and inp + cache_read + cache_write > threshold:
            # Long prompts are billed at a higher rate for the whole request.
            factor = prices["long_input"] / p_in
            p_in, p_out = prices["long_input"], prices["long_output"]
            p_read, p_write = p_read * factor, p_write * factor

        cost = (
            inp * p_in + out * p_out + cache_read * p_read + cache_write * p_write
        ) / 1_000_000 + searches * WEB_SEARCH_USD_PER_1K / 1000

        s.calls += 1
        s.input_tokens += inp
        s.output_tokens += out
        s.cache_read_tokens += cache_read
        s.cache_write_tokens += cache_write
        s.web_searches += searches
        s.web_fetches += fetches
        s.cost_usd += cost
        return cost

    @property
    def total_cost(self) -> float:
        return sum(s.cost_usd for s in self.steps.values())

    def summary(self) -> dict[str, dict[str, float | int]]:
        return {name: vars(s).copy() for name, s in self.steps.items()}


def _text_of(content: list[Any]) -> str:
    return "\n".join(block.text for block in content if block.type == "text").strip()


def _check_refusal(message: Any, step: str) -> None:
    if message.stop_reason == "refusal":
        details = getattr(message, "stop_details", None)
        category = getattr(details, "category", None) if details else None
        raise RefusalError(f"{step}: request declined (category: {category})")


class LLM:
    def __init__(
        self,
        settings: Settings,
        tracker: UsageTracker | None = None,
        client: anthropic.Anthropic | None = None,
    ):
        self.settings = settings
        self.tracker = tracker or UsageTracker(default_model=settings.model)
        # Credentials come from ANTHROPIC_API_KEY or an `ant auth login` profile.
        self.client = client or anthropic.Anthropic()
        self._startup_start: float | None = None

    def start_startup(self) -> None:
        """Start counting toward the per-startup limit."""
        self._startup_start = self.tracker.total_cost

    def _check_budget(self, step: str) -> None:
        spent = self.tracker.total_cost
        if spent >= self.settings.budget_usd:
            raise BudgetExceeded(f"{step}: budget of ${self.settings.budget_usd:.2f} used up (${spent:.2f} spent)")
        if self._startup_start is not None:
            this_startup = spent - self._startup_start
            if this_startup >= self.settings.per_startup_usd:
                raise StartupBudgetExceeded(
                    f"{step}: per-startup limit of ${self.settings.per_startup_usd:.2f} reached (${this_startup:.2f})"
                )

    def _model_options(self) -> dict[str, Any]:
        """Server-side fallback only exists on some models; others reject the parameter."""
        if self.settings.uses_fallbacks:
            return {"betas": FALLBACK_BETAS, "fallbacks": FALLBACKS}
        return {}

    def _web_tools(self, max_searches: int, max_fetches: int) -> list[dict[str, Any]]:
        # Newer tool versions filter results in a sandbox before they reach the
        # context; models without that support (e.g. Haiku) use the basic versions.
        dynamic = self.settings.dynamic_filtering
        tools: list[dict[str, Any]] = []
        if max_searches > 0:
            tools.append(
                {
                    "type": "web_search_20260209" if dynamic else "web_search_20250305",
                    "name": "web_search",
                    "max_uses": max_searches,
                    "user_location": {
                        "type": "approximate",
                        "country": self.settings.country,
                        "timezone": self.settings.timezone,
                    },
                }
            )
        if max_fetches > 0:
            tools.append(
                {
                    "type": "web_fetch_20260209" if dynamic else "web_fetch_20250910",
                    "name": "web_fetch",
                    "max_uses": max_fetches,
                    "max_content_tokens": self.settings.fetch_max_content_tokens,
                }
            )
        return tools

    def research(
        self,
        *,
        step: str,
        system: str,
        prompt: str,
        max_searches: int,
        max_fetches: int,
    ) -> str:
        """Let Claude browse and return its written findings."""
        messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
        tools = self._web_tools(max_searches, max_fetches)
        parts: list[str] = []
        searches_used = fetches_used = 0

        for _ in range(self.settings.max_continuations + 1):
            self._check_budget(step)
            # Streaming keeps long browsing turns clear of HTTP timeouts.
            with self.client.beta.messages.stream(
                model=self.settings.model,
                max_tokens=self.settings.research_max_tokens,
                system=system,
                messages=messages,
                tools=tools,
                output_config={"effort": self.settings.research_effort},
                **self._model_options(),
            ) as stream:
                message = stream.get_final_message()

            self.tracker.add(step, message.model, message.usage)
            _check_refusal(message, step)
            parts.append(_text_of(message.content))
            server = getattr(message.usage, "server_tool_use", None)
            searches_used += (getattr(server, "web_search_requests", 0) or 0) if server else 0
            fetches_used += (getattr(server, "web_fetch_requests", 0) or 0) if server else 0

            if message.stop_reason == "pause_turn":
                # The server-side tool loop hit its limit. Send the turn back
                # unchanged and the server continues where it stopped.
                messages = [messages[0], {"role": "assistant", "content": message.content}]
                # max_uses counts per request, so a continuation would get a fresh
                # quota. Give it only what is left (at least one call, so a tool
                # used earlier in the turn stays defined).
                tools = self._web_tools(
                    max(max_searches - searches_used, 1) if max_searches else 0,
                    max(max_fetches - fetches_used, 1) if max_fetches else 0,
                )
                continue
            if message.stop_reason == "max_tokens":
                log.warning("%s: answer cut off at max_tokens", step)
            break
        else:
            log.warning("%s: stopped after %d continuations", step, self.settings.max_continuations)

        text = "\n".join(p for p in parts if p).strip()
        if not text:
            raise RuntimeError(f"{step}: the model returned no text")
        return text

    def extract(self, *, step: str, system: str, prompt: str, schema: type[T]) -> T:
        """Turn free text into a validated pydantic object."""
        self._check_budget(step)
        message = self.client.beta.messages.parse(
            model=self.settings.model,
            max_tokens=self.settings.extract_max_tokens,
            system=system,
            messages=[{"role": "user", "content": prompt}],
            output_format=schema,
            output_config={"effort": self.settings.extract_effort},
            **self._model_options(),
        )
        self.tracker.add(step, message.model, message.usage)
        _check_refusal(message, step)
        if message.parsed_output is None:
            raise RuntimeError(f"{step}: no structured output (stop_reason={message.stop_reason})")
        return message.parsed_output
