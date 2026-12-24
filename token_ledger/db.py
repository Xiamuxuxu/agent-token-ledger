from __future__ import annotations

from contextlib import contextmanager
import csv
from datetime import datetime, timedelta
from pathlib import Path
import sqlite3
from typing import Any, Iterable, Iterator

from .models import TokenEvent


DEFAULT_DB_PATH = Path.home() / ".agent_token_tracker" / "ledger.db"


class TokenLedgerDB:
    """Local SQLite ledger with deduplication and incremental file cursors."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS token_events (
                    event_id TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    date TEXT NOT NULL,
                    agent TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
                    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
                    reasoning_tokens INTEGER NOT NULL DEFAULT 0,
                    cost_usd REAL NOT NULL DEFAULT 0.0,
                    session_id TEXT NOT NULL DEFAULT '',
                    project TEXT NOT NULL DEFAULT '',
                    source_path TEXT NOT NULL DEFAULT ''
                );

                CREATE INDEX IF NOT EXISTS idx_events_date ON token_events(date);
                CREATE INDEX IF NOT EXISTS idx_events_agent_date ON token_events(agent, date);
                CREATE INDEX IF NOT EXISTS idx_events_model_date ON token_events(model, date);

                CREATE TABLE IF NOT EXISTS file_cursors (
                    file_path TEXT PRIMARY KEY,
                    mtime REAL NOT NULL,
                    byte_offset INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );
                """
            )

    def get_cursor(self, file_path: str) -> tuple[float, int] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT mtime, byte_offset FROM file_cursors WHERE file_path = ?",
                (file_path,),
            ).fetchone()
            if row:
                return float(row["mtime"]), int(row["byte_offset"])
            return None

    def set_cursor(self, file_path: str, mtime: float, byte_offset: int) -> None:
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO file_cursors (file_path, mtime, byte_offset, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(file_path) DO UPDATE SET
                    mtime = excluded.mtime,
                    byte_offset = excluded.byte_offset,
                    updated_at = excluded.updated_at
                """,
                (file_path, mtime, byte_offset, now),
            )

    def reset_cursors(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM file_cursors")

    def upsert_events(self, events: Iterable[TokenEvent]) -> int:
        rows = [
            (
                e.event_id,
                e.timestamp,
                e.date,
                e.agent,
                e.provider,
                e.model,
                e.input_tokens,
                e.output_tokens,
                e.cache_read_tokens,
                e.cache_write_tokens,
                e.reasoning_tokens,
                e.cost_usd,
                e.session_id,
                e.project,
                e.source_path,
            )
            for e in events
        ]
        if not rows:
            return 0
        with self._connect() as conn:
            before = conn.total_changes
            conn.executemany(
                """
                INSERT INTO token_events (
                    event_id, timestamp, date, agent, provider, model,
                    input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
                    reasoning_tokens, cost_usd, session_id, project, source_path
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_id) DO UPDATE SET
                    input_tokens = MAX(token_events.input_tokens, excluded.input_tokens),
                    output_tokens = MAX(token_events.output_tokens, excluded.output_tokens),
                    cache_read_tokens = MAX(token_events.cache_read_tokens, excluded.cache_read_tokens),
                    cache_write_tokens = MAX(token_events.cache_write_tokens, excluded.cache_write_tokens),
                    reasoning_tokens = MAX(token_events.reasoning_tokens, excluded.reasoning_tokens),
                    cost_usd = MAX(token_events.cost_usd, excluded.cost_usd)
                """,
                rows,
            )
            return conn.total_changes - before

    def clear_all(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM token_events")
            conn.execute("DELETE FROM file_cursors")

    def _date_bounds(self, days: int, target_date: str | None = None) -> tuple[str, str]:
        if target_date:
            return target_date, target_date
        end = datetime.now().astimezone().date()
        start = end - timedelta(days=max(1, days) - 1)
        return start.isoformat(), end.isoformat()

    def get_summary(self, days: int = 1, target_date: str | None = None) -> dict[str, Any]:
        start_d, end_d = self._date_bounds(days, target_date)
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS event_count,
                    COUNT(DISTINCT agent) AS active_agents,
                    COUNT(DISTINCT model) AS active_models,
                    COALESCE(SUM(input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
                    COALESCE(SUM(cache_write_tokens), 0) AS cache_write_tokens,
                    COALESCE(SUM(reasoning_tokens), 0) AS reasoning_tokens,
                    COALESCE(SUM(cost_usd), 0.0) AS cost_usd
                FROM token_events
                WHERE date >= ? AND date <= ?
                """,
                (start_d, end_d),
            ).fetchone()
        res = dict(row) if row else {}
        inp = res.get("input_tokens", 0)
        out = res.get("output_tokens", 0)
        cr = res.get("cache_read_tokens", 0)
        cw = res.get("cache_write_tokens", 0)
        rs = res.get("reasoning_tokens", 0)
        total = inp + out + cr + cw + rs
        denom = inp + cr
        res["total_tokens"] = total
        res["cache_hit_rate"] = round((cr / denom) * 100.0, 1) if denom > 0 else 0.0
        res["cost_usd"] = round(float(res.get("cost_usd", 0.0)), 4)
        res["start_date"] = start_d
        res["end_date"] = end_d
        return res

    def get_by_agent(self, days: int = 1, target_date: str | None = None) -> list[dict[str, Any]]:
        start_d, end_d = self._date_bounds(days, target_date)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    agent,
                    COUNT(*) AS calls,
                    SUM(input_tokens) AS input_tokens,
                    SUM(output_tokens) AS output_tokens,
                    SUM(cache_read_tokens) AS cache_read_tokens,
                    SUM(cache_write_tokens) AS cache_write_tokens,
                    SUM(reasoning_tokens) AS reasoning_tokens,
                    SUM(input_tokens + output_tokens + cache_read_tokens + cache_write_tokens + reasoning_tokens) AS total_tokens,
                    ROUND(SUM(cost_usd), 4) AS cost_usd
                FROM token_events
                WHERE date >= ? AND date <= ?
                GROUP BY agent
                ORDER BY total_tokens DESC
                """,
                (start_d, end_d),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_agent_counts(self) -> dict[str, int]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT agent, COUNT(*) AS cnt FROM token_events GROUP BY agent"
            ).fetchall()
        return {str(r["agent"]): int(r["cnt"]) for r in rows}

    def delete_manual_events(self, agent: str | None = None, model: str | None = None) -> int:
        clauses = ["source_path IN ('browser_extension', 'manual', 'paste-calc')"]
        params: list[Any] = []
        if agent:
            clauses.append("agent = ?")
            params.append(agent)
        if model:
            clauses.append("model = ?")
            params.append(model)
        sql = "DELETE FROM token_events WHERE " + " AND ".join(clauses)
        with self._connect() as conn:
            cur = conn.execute(sql, params)
            return cur.rowcount

    def get_by_model(self, days: int = 1, target_date: str | None = None) -> list[dict[str, Any]]:
        start_d, end_d = self._date_bounds(days, target_date)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    model,
                    provider,
                    COUNT(*) AS calls,
                    SUM(input_tokens) AS input_tokens,
                    SUM(output_tokens) AS output_tokens,
                    SUM(cache_read_tokens) AS cache_read_tokens,
                    SUM(cache_write_tokens) AS cache_write_tokens,
                    SUM(reasoning_tokens) AS reasoning_tokens,
                    SUM(input_tokens + output_tokens + cache_read_tokens + cache_write_tokens + reasoning_tokens) AS total_tokens,
                    ROUND(SUM(cost_usd), 4) AS cost_usd,
                    MAX(CASE WHEN source_path IN ('browser_extension', 'manual', 'paste-calc') THEN 1 ELSE 0 END) AS has_manual
                FROM token_events
                WHERE date >= ? AND date <= ?
                GROUP BY model, provider
                ORDER BY cost_usd DESC, total_tokens DESC
                """,
                (start_d, end_d),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_daily_trend(self, days: int = 14) -> list[dict[str, Any]]:
        end = datetime.now().astimezone().date()
        start = end - timedelta(days=max(1, days) - 1)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    date,
                    SUM(input_tokens) AS input_tokens,
                    SUM(output_tokens) AS output_tokens,
                    SUM(cache_read_tokens) AS cache_read_tokens,
                    SUM(cache_write_tokens) AS cache_write_tokens,
                    SUM(reasoning_tokens) AS reasoning_tokens,
                    SUM(input_tokens + output_tokens + cache_read_tokens + cache_write_tokens + reasoning_tokens) AS total_tokens,
                    ROUND(SUM(cost_usd), 4) AS cost_usd
                FROM token_events
                WHERE date >= ? AND date <= ?
                GROUP BY date
                ORDER BY date ASC
                """,
                (start.isoformat(), end.isoformat()),
            ).fetchall()
        by_date = {r["date"]: dict(r) for r in rows}
        series: list[dict[str, Any]] = []
        cur = start
        while cur <= end:
            d_str = cur.isoformat()
            series.append(
                by_date.get(
                    d_str,
                    {
                        "date": d_str,
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "cache_read_tokens": 0,
                        "cache_write_tokens": 0,
                        "reasoning_tokens": 0,
                        "total_tokens": 0,
                        "cost_usd": 0.0,
                    },
                )
            )
            cur += timedelta(days=1)
        return series

    def export_csv(self, output_path: Path | str, days: int = 30) -> int:
        start_d, end_d = self._date_bounds(days)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT date, timestamp, agent, provider, model,
                       input_tokens, output_tokens, cache_read_tokens,
                       cache_write_tokens, reasoning_tokens, cost_usd,
                       session_id, project
                FROM token_events
                WHERE date >= ? AND date <= ?
                ORDER BY timestamp DESC
                """,
                (start_d, end_d),
            ).fetchall()
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        headers = [
            "date",
            "timestamp",
            "agent",
            "provider",
            "model",
            "input_tokens",
            "output_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
            "reasoning_tokens",
            "total_tokens",
            "cost_usd",
            "session_id",
            "project",
        ]
        with out.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(headers)
            for r in rows:
                total = (
                    r["input_tokens"]
                    + r["output_tokens"]
                    + r["cache_read_tokens"]
                    + r["cache_write_tokens"]
                    + r["reasoning_tokens"]
                )
                writer.writerow(
                    [
                        r["date"],
                        r["timestamp"],
                        r["agent"],
                        r["provider"],
                        r["model"],
                        r["input_tokens"],
                        r["output_tokens"],
                        r["cache_read_tokens"],
                        r["cache_write_tokens"],
                        r["reasoning_tokens"],
                        total,
                        r["cost_usd"],
                        r["session_id"],
                        r["project"],
                    ]
                )
        return len(rows)
