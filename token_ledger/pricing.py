from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class PricingEngine:
    """Calculates USD/CNY token cost with fuzzy model prefix matching."""

    def __init__(self, pricing_file: Path | str | None = None) -> None:
        if pricing_file is None:
            pricing_file = Path(__file__).resolve().parent.parent / "pricing.json"
        self.pricing_file = Path(pricing_file)
        self.models: dict[str, dict[str, float]] = {}
        self.default_rate: dict[str, float] = {
            "input": 1.0,
            "output": 4.0,
            "cache_read": 0.2,
            "cache_write": 1.0,
        }
        self.cny_rate: float = 7.25
        self.reload()

    def reload(self) -> None:
        if not self.pricing_file.exists():
            return
        with self.pricing_file.open("r", encoding="utf-8") as f:
            data: dict[str, Any] = json.load(f)
        self.models = {
            k.lower(): v for k, v in data.get("models", {}).items() if isinstance(v, dict)
        }
        if isinstance(data.get("default"), dict):
            self.default_rate = data["default"]
        rates = data.get("currency_rates", {})
        if isinstance(rates, dict) and "CNY" in rates:
            self.cny_rate = float(rates["CNY"])

    def get_rates(self, model: str) -> dict[str, float]:
        if not model:
            return self.default_rate
        key = model.lower().strip()
        # Strip provider prefixes like "anthropic/claude-..." or "openai/gpt-..."
        if "/" in key:
            key = key.split("/")[-1]
        if key in self.models:
            return self.models[key]

        # Match longest prefix / substring
        best_match: str | None = None
        for candidate in self.models:
            if key.startswith(candidate) or candidate in key:
                if best_match is None or len(candidate) > len(best_match):
                    best_match = candidate
        if best_match is not None:
            return self.models[best_match]
        return self.default_rate

    def estimate_cost_usd(
        self,
        model: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cache_read_tokens: int = 0,
        cache_write_tokens: int = 0,
        reasoning_tokens: int = 0,
    ) -> float:
        r = self.get_rates(model)
        # Reasoning tokens are billed at output rate by mainstream providers
        cost = (
            input_tokens * r.get("input", 1.0)
            + (output_tokens + reasoning_tokens) * r.get("output", 4.0)
            + cache_read_tokens * r.get("cache_read", 0.2)
            + cache_write_tokens * r.get("cache_write", 1.0)
        ) / 1_000_000.0
        return round(cost, 6)
