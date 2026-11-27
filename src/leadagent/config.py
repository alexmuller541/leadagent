"""Settings, model choice and prices.

Prices are list prices per million tokens and are only used to estimate cost.
Check https://platform.claude.com/docs/en/about-claude/pricing before you quote them.
"""

from dataclasses import dataclass, field

# Haiku is the default because it is cheap. Compare it against Opus with
# `--model claude-opus-5-5` and `leadagent eval` before you trust either.
MODEL = "claude-haiku-5-5"

# Models where the API can re-run a declined request on a fallback model
# inside the same call. Other models simply return stop_reason "refusal".
FALLBACK_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5-1", "claude-fable-5-2"}
FALLBACK_BETAS = ["server-side-fallback-2026-07-01"]
FALLBACKS = "default"

# Models that support the newer web tools with dynamic filtering (results are
# filtered in a sandbox before they reach the context). Others use the basic tools.
DYNAMIC_FILTERING_MODELS = {
    "claude-opus-5-5", "claude-opus-5", "claude-opus-4-8", "claude-opus-4-7", "claude-opus-4-6",
    "claude-sonnet-5-5", "claude-sonnet-5", "claude-sonnet-4-6",
    "claude-fable-5", "claude-fable-5-1", "claude-fable-5-2",
}

# USD per million tokens. `long_*` applies when one request's prompt is over
# `long_threshold` tokens. Haiku cache prices assume the usual 0.1x read and
# 1.25x write of the input price; the pipeline sets no cache breakpoints itself.
PRICES_PER_MTOK: dict[str, dict[str, float]] = {
    "claude-haiku-5-5": {
        "input": 0.10, "output": 0.50, "cache_read": 0.01, "cache_write": 0.125,
        "long_threshold": 100_000, "long_input": 0.50, "long_output": 2.50,
    },
    "claude-opus-5-5": {"input": 4.00, "output": 20.00, "cache_read": 0.20, "cache_write": 5.00},
    "claude-opus-5": {"input": 5.00, "output": 25.00, "cache_read": 0.50, "cache_write": 6.25},
    "claude-opus-4-8": {"input": 5.00, "output": 25.00, "cache_read": 0.50, "cache_write": 6.25},
    "claude-sonnet-5-5": {"input": 2.00, "output": 10.00, "cache_read": 0.10, "cache_write": 2.50},
}
WEB_SEARCH_USD_PER_1K = 10.00

# Below a $5 balance, leaving room for the one request that may be in flight
# when the limit is reached.
DEFAULT_BUDGET_USD = 4.50
DEFAULT_PER_STARTUP_USD = 0.60


@dataclass(frozen=True)
class Settings:
    model: str = MODEL
    # Research steps browse the web and need judgment; extraction only reformats.
    research_effort: str = "medium"
    extract_effort: str = "low"
    # Defaults are tuned for cost: each web search is $0.01 and every result
    # page adds input tokens to the rest of the turn.
    # Measured on Haiku: 12 searches in one discover step cost ~$0.40, mostly
    # because requests went over 100K prompt tokens (the 5x price tier).
    # 4 searches stayed at ~52K tokens and a whole startup cost $0.08.
    profile_max_searches: int = 2
    profile_max_fetches: int = 1
    discover_max_searches: int = 6
    discover_max_fetches: int = 2
    verify_max_fetches: int = 5
    # Caps how much of one fetched page goes into the prompt.
    fetch_max_content_tokens: int = 8_000
    candidates_per_startup: int = 8
    leads_per_startup: int = 3
    verify_top_n: int = 5
    max_continuations: int = 2
    research_max_tokens: int = 12000
    extract_max_tokens: int = 16000
    # Hard limit for the whole run, checked before every request.
    budget_usd: float = DEFAULT_BUDGET_USD
    # Limit for one startup; when hit, that startup is skipped and the batch goes on.
    per_startup_usd: float = DEFAULT_PER_STARTUP_USD
    # Search region for the web search tool.
    country: str = "DE"
    timezone: str = "Europe/Berlin"
    # Score weights, see scoring.py. They must add up to 1.
    weights: dict[str, float] = field(
        default_factory=lambda: {
            "icp_fit": 0.35,
            "signal_strength": 0.25,
            "recency": 0.20,
            "non_obviousness": 0.20,
        }
    )

    @property
    def uses_fallbacks(self) -> bool:
        return self.model in FALLBACK_MODELS

    @property
    def dynamic_filtering(self) -> bool:
        return self.model in DYNAMIC_FILTERING_MODELS
