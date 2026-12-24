from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import hashlib
from typing import Any


@dataclass
class TokenEvent:
    """Normalized token usage event across any AI agent or API provider."""

    event_id: str
    timestamp: str  # ISO-8601 UTC or local ISO string
    date: str  # YYYY-MM-DD in local time
    agent: str  # e.g., "Claude Code", "Codex CLI", "Gemini CLI", "API Proxy"
    provider: str  # e.g., "anthropic", "openai", "google", "alibaba", "unknown"
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0
    cost_usd: float = 0.0
    session_id: str = ""
    project: str = ""
    source_path: str = ""

    @property
    def total_tokens(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_tokens
            + self.cache_write_tokens
            + self.reasoning_tokens
        )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["total_tokens"] = self.total_tokens
        return data


def make_event_id(*parts: Any) -> str:
    """Create a deterministic SHA-256 event ID for deduplication."""
    raw = "|".join(str(p or "") for p in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def normalize_timestamp(ts: Any) -> tuple[str, str]:
    """Return (iso_timestamp, local_YYYY-MM-DD) from ISO string, epoch seconds/ms, or fallback now."""
    dt: datetime | None = None
    if isinstance(ts, (int, float)):
        val = float(ts)
        if val > 1e12:  # epoch milliseconds
            val /= 1000.0
        try:
            dt = datetime.fromtimestamp(val, tz=timezone.utc).astimezone()
        except (OSError, OverflowError, ValueError):
            dt = None
    elif isinstance(ts, str) and ts.strip():
        s = ts.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(s)
            if dt.tzinfo is None:
                dt = dt.astimezone()
            else:
                dt = dt.astimezone()
        except ValueError:
            # Try numeric string
            try:
                return normalize_timestamp(float(s))
            except ValueError:
                dt = None

    if dt is None:
        dt = datetime.now().astimezone()

    return dt.isoformat(timespec="seconds"), dt.strftime("%Y-%m-%d")


def infer_provider(model: str, default: str = "unknown") -> str:
    m = (model or "").lower()
    if any(k in m for k in ("claude", "sonnet", "opus", "haiku")):
        return "anthropic"
    if any(k in m for k in ("gpt", "o1", "o3", "o4", "codex", "chatgpt")):
        return "openai"
    if "gemini" in m:
        return "google"
    if any(k in m for k in ("qwen", "qwq", "wanx", "bailian")):
        return "alibaba"
    if "deepseek" in m:
        return "deepseek"
    if any(k in m for k in ("kimi", "moonshot")):
        return "moonshot"
    if any(k in m for k in ("glm", "zhipu")):
        return "zhipu"
    if "grok" in m:
        return "xai"
    if "llama" in m:
        return "meta"
    return default


def safe_int(val: Any) -> int:
    try:
        if val is None or isinstance(val, bool):
            return 0
        return max(0, int(float(val)))
    except (TypeError, ValueError):
        return 0
