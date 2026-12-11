"""Turn LLM usage into micro-dollars for `usage_costs` (BUILD_SPEC 8.5, 16)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

from app.agent.llm.types import Usage

PRICES_FILE = Path(__file__).resolve().parents[3] / "config" / "llm_prices.yaml"


@lru_cache
def prices() -> dict[str, dict[str, float]]:
    data: dict[str, dict[str, float]] = yaml.safe_load(PRICES_FILE.read_text())
    return data


def cost_micros(usage: Usage) -> tuple[int, bool]:
    """(cost in millionths of a dollar, whether the model had a price)."""
    p = prices().get(usage.model)
    if p is None:
        return 0, False
    uncached = max(usage.input_tokens - usage.cache_read_tokens - usage.cache_write_tokens, 0)
    dollars_per_mtok = (
        uncached * p["input"]
        + usage.cache_read_tokens * p.get("cache_read", p["input"])
        + usage.cache_write_tokens * p.get("cache_write", p["input"])
        + usage.output_tokens * p["output"]
    )
    # tokens * $/MTok = micro-dollars
    return round(dollars_per_mtok), True
