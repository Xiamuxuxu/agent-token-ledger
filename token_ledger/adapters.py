from __future__ import annotations

import base64
import csv
import json
import os
from pathlib import Path
import sqlite3
from typing import Any

from .db import TokenLedgerDB
from .models import TokenEvent, infer_provider, make_event_id, normalize_timestamp, safe_int
from .pricing import PricingEngine


class BaseAdapter:
    """Base interface for all local agent token collectors."""

    name: str = "Unknown"
    category: str = "Local Agent"
    description: str = ""

    def __init__(self, home_dir: Path | None = None) -> None:
        self.home = Path(home_dir) if home_dir else Path.home()

    def candidate_roots(self) -> list[Path]:
        return []

    def detect(self) -> bool:
        return any(p.exists() for p in self.candidate_roots())

    def scan(self, db: TokenLedgerDB, pricing: PricingEngine, full: bool = False) -> dict[str, Any]:
        raise NotImplementedError

    def _read_jsonl_incremental(
        self, file_path: Path, db: TokenLedgerDB, full: bool = False
    ) -> list[tuple[int, dict[str, Any]]]:
        """Read only newly appended JSONL lines using stored (mtime, byte_offset)."""
        key = str(file_path.resolve())
        try:
            st = file_path.stat()
        except OSError:
            return []

        cursor = None if full else db.get_cursor(key)
        offset = 0
        if cursor is not None:
            saved_mtime, saved_offset = cursor
            if abs(saved_mtime - st.st_mtime) < 1e-6 and saved_offset >= st.st_size:
                return []
            if st.st_size >= saved_offset:
                offset = saved_offset

        records: list[tuple[int, dict[str, Any]]] = []
        try:
            with file_path.open("rb") as f:
                f.seek(offset)
                while True:
                    line_pos = f.tell()
                    raw = f.readline()
                    if not raw:
                        break
                    text = raw.decode("utf-8", errors="ignore").strip()
                    if not text:
                        continue
                    try:
                        obj = json.loads(text)
                        if isinstance(obj, dict):
                            records.append((line_pos, obj))
                    except json.JSONDecodeError:
                        continue
                end_offset = f.tell()
            db.set_cursor(key, st.st_mtime, end_offset)
        except OSError:
            return []
        return records


class ClaudeCodeAdapter(BaseAdapter):
    name = "Claude Code"
    category = "CLI Agent"
    description = "读取 ~/.claude/projects/**/*.jsonl 中的 assistant usage 字段"

    def candidate_roots(self) -> list[Path]:
        roots: list[Path] = []
        env_dir = os.environ.get("CLAUDE_CONFIG_DIR")
        if env_dir:
            roots.append(Path(env_dir).expanduser() / "projects")
        roots.append(self.home / ".claude" / "projects")
        return roots

    def scan(self, db: TokenLedgerDB, pricing: PricingEngine, full: bool = False) -> dict[str, Any]:
        files: list[Path] = []
        for root in self.candidate_roots():
            if root.exists():
                files.extend(root.rglob("*.jsonl"))

        events: list[TokenEvent] = []
        for fp in files:
            project = fp.parent.name
            session_id = fp.stem
            for line_pos, obj in self._read_jsonl_incremental(fp, db, full=full):
                msg = obj.get("message") if isinstance(obj.get("message"), dict) else obj
                usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else None
                if not usage:
                    continue
                model = str(msg.get("model") or obj.get("model") or "claude-sonnet-4")
                inp = safe_int(usage.get("input_tokens"))
                out = safe_int(usage.get("output_tokens"))
                cache_read = safe_int(usage.get("cache_read_input_tokens"))
                cache_write = safe_int(usage.get("cache_creation_input_tokens"))
                if inp + out + cache_read + cache_write == 0:
                    continue

                ts_iso, date_str = normalize_timestamp(
                    obj.get("timestamp") or msg.get("timestamp") or fp.stat().st_mtime
                )
                req_id = obj.get("requestId") or msg.get("id") or obj.get("uuid") or f"{fp.name}:{line_pos}"
                cost = float(obj["costUSD"]) if isinstance(obj.get("costUSD"), (int, float)) else pricing.estimate_cost_usd(
                    model, inp, out, cache_read, cache_write
                )
                events.append(
                    TokenEvent(
                        event_id=make_event_id(self.name, req_id),
                        timestamp=ts_iso,
                        date=date_str,
                        agent=self.name,
                        provider=infer_provider(model, "anthropic"),
                        model=model,
                        input_tokens=inp,
                        output_tokens=out,
                        cache_read_tokens=cache_read,
                        cache_write_tokens=cache_write,
                        cost_usd=round(cost, 6),
                        session_id=str(obj.get("sessionId") or session_id),
                        project=project,
                        source_path=str(fp),
                    )
                )

        inserted = db.upsert_events(events)
        return {"agent": self.name, "detected": self.detect(), "files": len(files), "events": inserted}


class CodexCLIAdapter(BaseAdapter):
    name = "Codex CLI"
    category = "CLI Agent"
    description = "读取 ~/.codex/sessions/**/*.jsonl 中的 token_count 与轮次元数据"

    def candidate_roots(self) -> list[Path]:
        roots: list[Path] = []
        env_dir = os.environ.get("CODEX_HOME")
        if env_dir:
            roots.append(Path(env_dir).expanduser() / "sessions")
        roots.append(self.home / ".codex" / "sessions")
        return roots

    def scan(self, db: TokenLedgerDB, pricing: PricingEngine, full: bool = False) -> dict[str, Any]:
        files: list[Path] = []
        for root in self.candidate_roots():
            if root.exists():
                files.extend(root.rglob("*.jsonl"))

        events: list[TokenEvent] = []
        for fp in files:
            session_id = fp.stem
            current_model = "gpt-5-codex"
            prev_totals: tuple[int, int, int, int] = (0, 0, 0, 0)
            # Codex token_count events can carry cumulative totals; parse full file on mtime change
            key = str(fp.resolve())
            try:
                st = fp.stat()
            except OSError:
                continue
            cursor = None if full else db.get_cursor(key)
            if cursor is not None and abs(cursor[0] - st.st_mtime) < 1e-6 and cursor[1] >= st.st_size:
                continue

            try:
                with fp.open("r", encoding="utf-8", errors="ignore") as f:
                    for idx, line in enumerate(f):
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            obj = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(obj, dict):
                            continue

                        payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else obj
                        if isinstance(payload.get("model"), str):
                            current_model = payload["model"]
                        elif isinstance(obj.get("model"), str):
                            current_model = obj["model"]

                        # Format A: Codex rollout event_msg -> payload.type == "token_count"
                        info = payload.get("info") if isinstance(payload.get("info"), dict) else {}
                        last_usage = info.get("last_token_usage") if isinstance(info.get("last_token_usage"), dict) else None
                        total_usage = info.get("total_token_usage") if isinstance(info.get("total_token_usage"), dict) else None
                        direct_usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else None

                        inp = out = cache_read = reasoning = 0
                        if last_usage:
                            inp = safe_int(last_usage.get("input_tokens"))
                            cache_read = safe_int(last_usage.get("cached_input_tokens"))
                            # Codex input_tokens often includes cached_input_tokens
                            if cache_read > 0 and inp >= cache_read:
                                inp -= cache_read
                            out = safe_int(last_usage.get("output_tokens"))
                            reasoning = safe_int(last_usage.get("reasoning_output_tokens"))
                        elif total_usage:
                            t_in = safe_int(total_usage.get("input_tokens"))
                            t_cr = safe_int(total_usage.get("cached_input_tokens"))
                            if t_cr > 0 and t_in >= t_cr:
                                t_in -= t_cr
                            t_out = safe_int(total_usage.get("output_tokens"))
                            t_rs = safe_int(total_usage.get("reasoning_output_tokens"))
                            inp = max(0, t_in - prev_totals[0])
                            cache_read = max(0, t_cr - prev_totals[1])
                            out = max(0, t_out - prev_totals[2])
                            reasoning = max(0, t_rs - prev_totals[3])
                            prev_totals = (t_in, t_cr, t_out, t_rs)
                        elif direct_usage:
                            inp = safe_int(direct_usage.get("input_tokens") or direct_usage.get("prompt_tokens"))
                            cache_read = safe_int(
                                direct_usage.get("cached_input_tokens")
                                or (direct_usage.get("input_tokens_details") or {}).get("cached_tokens")
                            )
                            if cache_read > 0 and inp >= cache_read:
                                inp -= cache_read
                            out = safe_int(direct_usage.get("output_tokens") or direct_usage.get("completion_tokens"))
                            reasoning = safe_int(
                                direct_usage.get("reasoning_output_tokens")
                                or (direct_usage.get("output_tokens_details") or {}).get("reasoning_tokens")
                            )
                        else:
                            continue

                        if inp + out + cache_read + reasoning == 0:
                            continue

                        ts_iso, date_str = normalize_timestamp(obj.get("timestamp") or st.st_mtime)
                        cost = pricing.estimate_cost_usd(
                            current_model, inp, out, cache_read, 0, reasoning
                        )
                        events.append(
                            TokenEvent(
                                event_id=make_event_id(self.name, session_id, idx, ts_iso),
                                timestamp=ts_iso,
                                date=date_str,
                                agent=self.name,
                                provider=infer_provider(current_model, "openai"),
                                model=current_model,
                                input_tokens=inp,
                                output_tokens=out,
                                cache_read_tokens=cache_read,
                                reasoning_tokens=reasoning,
                                cost_usd=cost,
                                session_id=session_id,
                                project=fp.parent.name,
                                source_path=str(fp),
                            )
                        )
                db.set_cursor(key, st.st_mtime, st.st_size)
            except OSError:
                continue

        inserted = db.upsert_events(events)
        return {"agent": self.name, "detected": self.detect(), "files": len(files), "events": inserted}


class GeminiCLIAdapter(BaseAdapter):
    name = "Gemini CLI"
    category = "CLI Agent"
    description = "读取 ~/.gemini/tmp/**/chats/*.json 与 *.jsonl，自动拆分缓存 Token"

    def candidate_roots(self) -> list[Path]:
        roots: list[Path] = []
        cli_home = os.environ.get("GEMINI_CLI_HOME")
        if cli_home:
            roots.append(Path(cli_home).expanduser() / ".gemini" / "tmp")
            roots.append(Path(cli_home).expanduser() / "tmp")
        env_dir = os.environ.get("GEMINI_DATA_DIR")
        if env_dir:
            for part in env_dir.split(","):
                if part.strip():
                    roots.append(Path(part.strip()).expanduser())
        roots.append(self.home / ".gemini" / "tmp")
        roots.append(self.home / ".gemini" / "sessions")
        roots.append(self.home / ".gemini" / "history")
        seen: set[Path] = set()
        unique: list[Path] = []
        for r in roots:
            if r not in seen:
                seen.add(r)
                unique.append(r)
        return unique

    @staticmethod
    def _extract_tokens(msg: dict[str, Any]) -> tuple[int, int, int, int]:
        """Extract (input, output, cached, thoughts) from Gemini CLI message records."""
        meta = msg.get("metadata") if isinstance(msg.get("metadata"), dict) else {}
        tok = (
            msg.get("tokens")
            if isinstance(msg.get("tokens"), dict)
            else (
                msg.get("usageMetadata")
                if isinstance(msg.get("usageMetadata"), dict)
                else (
                    msg.get("usage")
                    if isinstance(msg.get("usage"), dict)
                    else (meta.get("tokens") if isinstance(meta.get("tokens"), dict) else None)
                )
            )
        )
        if not tok:
            return (0, 0, 0, 0)

        raw_input = safe_int(
            tok.get("input")
            or tok.get("promptTokenCount")
            or tok.get("prompt_tokens")
            or tok.get("input_tokens")
        )
        cached = safe_int(
            tok.get("cached")
            or tok.get("cachedContentTokenCount")
            or tok.get("cached_tokens")
            or tok.get("cache_read_input_tokens")
        )
        # Separate cached tokens from input to avoid double counting
        inp = max(0, raw_input - cached) if (cached > 0 and raw_input >= cached) else raw_input
        out = (
            safe_int(
                tok.get("output")
                or tok.get("candidatesTokenCount")
                or tok.get("completion_tokens")
                or tok.get("output_tokens")
            )
            + safe_int(tok.get("tool") or tok.get("toolUsePromptTokenCount"))
        )
        thoughts = safe_int(
            tok.get("thoughts")
            or tok.get("thought")
            or tok.get("thoughtsTokenCount")
            or tok.get("reasoning_tokens")
        )
        if inp + out + cached + thoughts == 0:
            total = safe_int(tok.get("total") or tok.get("totalTokenCount") or tok.get("total_tokens"))
            if total > 0:
                inp = total
        return (inp, out, cached, thoughts)

    @staticmethod
    def _parse_session_file(fp: Path) -> tuple[str, str | None, list[dict[str, Any]]]:
        """Parse legacy single-JSON and 0.39+ JSONL (including $set patches & partial lines)."""
        session_id = fp.stem
        session_model: str | None = None
        messages: list[dict[str, Any]] = []
        try:
            raw_text = fp.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return (session_id, session_model, messages)

        stripped = raw_text.strip()
        if not stripped:
            return (session_id, session_model, messages)

        # 1. Try full-file JSON first (legacy .json or single-object files)
        try:
            data = json.loads(stripped)
            if isinstance(data, dict):
                session_id = str(data.get("sessionId") or data.get("id") or session_id)
                if isinstance(data.get("model"), str):
                    session_model = data["model"]
                msgs = data.get("messages") or data.get("history")
                if isinstance(msgs, list):
                    return (session_id, session_model, [m for m in msgs if isinstance(m, dict)])
                if any(k in data for k in ("tokens", "usageMetadata", "usage")):
                    return (session_id, session_model, [data])
            elif isinstance(data, list):
                return (session_id, session_model, [m for m in data if isinstance(m, dict)])
        except json.JSONDecodeError:
            pass

        # 2. Fall back to line-by-line JSONL (Gemini CLI 0.39+), skipping bad lines individually
        for line in raw_text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            if isinstance(obj.get("$set"), dict):
                patch = obj["$set"]
                if isinstance(patch.get("sessionId"), str):
                    session_id = patch["sessionId"]
                if isinstance(patch.get("model"), str):
                    session_model = patch["model"]
                continue
            if isinstance(obj.get("sessionId"), str) and not obj.get("tokens") and not obj.get("usageMetadata"):
                session_id = obj["sessionId"]
                if isinstance(obj.get("model"), str):
                    session_model = obj["model"]
                if isinstance(obj.get("messages"), list):
                    messages.extend(m for m in obj["messages"] if isinstance(m, dict))
                continue
            messages.append(obj)

        return (session_id, session_model, messages)

    def scan(self, db: TokenLedgerDB, pricing: PricingEngine, full: bool = False) -> dict[str, Any]:
        files_set: set[Path] = set()
        for root in self.candidate_roots():
            if root.exists():
                for pat in ("chats/*.json", "chats/*.jsonl", "session-*.json", "session-*.jsonl"):
                    files_set.update(root.rglob(pat))
        files = sorted(files_set)

        events: list[TokenEvent] = []
        for fp in files:
            key = str(fp.resolve())
            try:
                st = fp.stat()
            except OSError:
                continue
            cursor = None if full else db.get_cursor(key)
            if cursor is not None and abs(cursor[0] - st.st_mtime) < 1e-6 and cursor[1] >= st.st_size:
                continue

            session_id, session_model, messages = self._parse_session_file(fp)
            file_events = 0
            for idx, msg in enumerate(messages):
                inp, out, cached, thoughts = self._extract_tokens(msg)
                if inp + out + cached + thoughts == 0:
                    continue
                model = str(msg.get("model") or session_model or "gemini-2.5-pro")
                ts_iso, date_str = normalize_timestamp(
                    msg.get("timestamp") or msg.get("createdAt") or st.st_mtime
                )
                msg_id = msg.get("id") or msg.get("uuid") or f"{session_id}:{idx}"
                cost = pricing.estimate_cost_usd(model, inp, out, cached, 0, thoughts)
                events.append(
                    TokenEvent(
                        event_id=make_event_id(self.name, session_id, msg_id),
                        timestamp=ts_iso,
                        date=date_str,
                        agent=self.name,
                        provider=infer_provider(model, "google"),
                        model=model,
                        input_tokens=inp,
                        output_tokens=out,
                        cache_read_tokens=cached,
                        reasoning_tokens=thoughts,
                        cost_usd=cost,
                        session_id=session_id,
                        project=fp.parent.parent.name if fp.parent.name == "chats" else fp.parent.name,
                        source_path=str(fp),
                    )
                )
                file_events += 1
            if file_events > 0 or full:
                db.set_cursor(key, st.st_mtime, st.st_size)

        inserted = db.upsert_events(events)
        return {"agent": self.name, "detected": self.detect(), "files": len(files), "events": inserted}


class AntigravityAdapter(BaseAdapter):
    name = "Antigravity"
    category = "IDE / Agent"
    description = "读取 Antigravity 本地 SQLite 对话数据库中的 Token 记录"

    def candidate_roots(self) -> list[Path]:
        return [
            self.home / ".gemini" / "antigravity",
            self.home / ".antigravity",
            self.home / "Library" / "Application Support" / "Antigravity",
        ]

    def scan(self, db: TokenLedgerDB, pricing: PricingEngine, full: bool = False) -> dict[str, Any]:
        db_files: list[Path] = []
        for root in self.candidate_roots():
            if root.exists():
                db_files.extend(root.rglob("*.db"))
                db_files.extend(root.rglob("*.sqlite"))
                db_files.extend(root.rglob("*.sqlite3"))

        events: list[TokenEvent] = []
        for fp in db_files:
            key = str(fp.resolve())
            try:
                st = fp.stat()
            except OSError:
                continue
            cursor = None if full else db.get_cursor(key)
            if cursor is not None and abs(cursor[0] - st.st_mtime) < 1e-6 and cursor[1] >= st.st_size:
                continue
            try:
                conn = sqlite3.connect(f"file:{fp}?mode=ro", uri=True)
                conn.row_factory = sqlite3.Row
                tables = [
                    r[0]
                    for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                ]
                for table in tables:
                    cols = [
                        r[1].lower()
                        for r in conn.execute(f'PRAGMA table_info("{table}")').fetchall()
                    ]
                    if not any("token" in c or "usage" in c for c in cols):
                        continue
                    rows = conn.execute(f'SELECT * FROM "{table}"').fetchall()
                    for idx, row in enumerate(rows):
                        rd = {k.lower(): row[k] for k in row.keys()}
                        inp = safe_int(rd.get("input_tokens") or rd.get("prompt_tokens"))
                        out = safe_int(rd.get("output_tokens") or rd.get("completion_tokens"))
                        cr = safe_int(rd.get("cache_read_tokens") or rd.get("cached_tokens"))
                        rs = safe_int(rd.get("thought_tokens") or rd.get("reasoning_tokens"))
                        if inp + out + cr + rs == 0:
                            continue
                        model = str(rd.get("model") or "gemini-2.5-pro")
                        ts_iso, date_str = normalize_timestamp(
                            rd.get("timestamp") or rd.get("created_at") or st.st_mtime
                        )
                        rid = rd.get("id") or f"{fp.name}:{table}:{idx}"
                        cost = pricing.estimate_cost_usd(model, inp, out, cr, 0, rs)
                        events.append(
                            TokenEvent(
                                event_id=make_event_id(self.name, rid),
                                timestamp=ts_iso,
                                date=date_str,
                                agent=self.name,
                                provider=infer_provider(model, "google"),
                                model=model,
                                input_tokens=inp,
                                output_tokens=out,
                                cache_read_tokens=cr,
                                reasoning_tokens=rs,
                                cost_usd=cost,
                                session_id=str(rd.get("conversation_id") or rd.get("session_id") or fp.stem),
                                source_path=str(fp),
                            )
                        )
                conn.close()
                db.set_cursor(key, st.st_mtime, st.st_size)
            except (sqlite3.Error, OSError):
                continue

        inserted = db.upsert_events(events)
        return {"agent": self.name, "detected": self.detect(), "files": len(db_files), "events": inserted}


class CursorAdapter(BaseAdapter):
    name = "Cursor"
    category = "AI IDE"
    description = "读取 Cursor globalStorage/state.vscdb 本地记录（精确账单也支持 CSV 导入）"

    def candidate_roots(self) -> list[Path]:
        return [
            self.home / "Library" / "Application Support" / "Cursor" / "User" / "globalStorage" / "state.vscdb",
            self.home / ".config" / "Cursor" / "User" / "globalStorage" / "state.vscdb",
            self.home / "AppData" / "Roaming" / "Cursor" / "User" / "globalStorage" / "state.vscdb",
        ]

    def scan(self, db: TokenLedgerDB, pricing: PricingEngine, full: bool = False) -> dict[str, Any]:
        files = [p for p in self.candidate_roots() if p.exists()]
        events: list[TokenEvent] = []
        for fp in files:
            key = str(fp.resolve())
            try:
                st = fp.stat()
            except OSError:
                continue
            cursor = None if full else db.get_cursor(key)
            if cursor is not None and abs(cursor[0] - st.st_mtime) < 1e-6 and cursor[1] >= st.st_size:
                continue
            try:
                conn = sqlite3.connect(f"file:{fp}?mode=ro", uri=True)
                tables = {
                    r[0]
                    for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                kv_table = "cursorDiskKV" if "cursorDiskKV" in tables else ("ItemTable" if "ItemTable" in tables else None)
                if kv_table:
                    rows = conn.execute(
                        f'SELECT key, value FROM "{kv_table}" WHERE key LIKE ? OR key LIKE ?',
                        ("bubbleId:%", "composerData:%"),
                    ).fetchall()
                    for k, val in rows:
                        if not val:
                            continue
                        try:
                            obj = json.loads(val.decode("utf-8", errors="ignore") if isinstance(val, bytes) else val)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(obj, dict):
                            continue
                        tc = obj.get("tokenCount") or obj.get("usage")
                        if not isinstance(tc, dict):
                            continue
                        inp = safe_int(tc.get("inputTokens") or tc.get("input_tokens"))
                        out = safe_int(tc.get("outputTokens") or tc.get("output_tokens"))
                        cr = safe_int(tc.get("cacheReadTokens") or tc.get("cache_read_input_tokens"))
                        cw = safe_int(tc.get("cacheWriteTokens") or tc.get("cache_creation_input_tokens"))
                        if inp + out + cr + cw == 0:
                            continue
                        model = str(obj.get("modelName") or obj.get("model") or "claude-sonnet-4")
                        ts_iso, date_str = normalize_timestamp(
                            obj.get("createdAt") or obj.get("timestamp") or st.st_mtime
                        )
                        cost = pricing.estimate_cost_usd(model, inp, out, cr, cw)
                        events.append(
                            TokenEvent(
                                event_id=make_event_id(self.name, k),
                                timestamp=ts_iso,
                                date=date_str,
                                agent=self.name,
                                provider=infer_provider(model, "cursor"),
                                model=model,
                                input_tokens=inp,
                                output_tokens=out,
                                cache_read_tokens=cr,
                                cache_write_tokens=cw,
                                cost_usd=cost,
                                session_id=str(k),
                                source_path=str(fp),
                            )
                        )
                conn.close()
                db.set_cursor(key, st.st_mtime, st.st_size)
            except (sqlite3.Error, OSError):
                continue

        inserted = db.upsert_events(events)
        return {"agent": self.name, "detected": self.detect(), "files": len(files), "events": inserted}


class OpenCodeAdapter(BaseAdapter):
    name = "OpenCode"
    category = "CLI Agent"
    description = "读取 ~/.local/share/opencode/storage/message/**/*.json"

    def candidate_roots(self) -> list[Path]:
        return [
            self.home / ".local" / "share" / "opencode" / "storage" / "message",
            self.home / ".opencode" / "storage" / "message",
        ]

    def scan(self, db: TokenLedgerDB, pricing: PricingEngine, full: bool = False) -> dict[str, Any]:
        files: list[Path] = []
        for root in self.candidate_roots():
            if root.exists():
                files.extend(root.rglob("*.json"))

        events: list[TokenEvent] = []
        for fp in files:
            key = str(fp.resolve())
            try:
                st = fp.stat()
            except OSError:
                continue
            cursor = None if full else db.get_cursor(key)
            if cursor is not None and abs(cursor[0] - st.st_mtime) < 1e-6 and cursor[1] >= st.st_size:
                continue
            try:
                obj = json.loads(fp.read_text(encoding="utf-8", errors="ignore"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(obj, dict):
                continue
            tokens = obj.get("tokens")
            if not isinstance(tokens, dict):
                continue
            inp = safe_int(tokens.get("input"))
            out = safe_int(tokens.get("output"))
            reasoning = safe_int(tokens.get("reasoning"))
            cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
            cr = safe_int(cache.get("read"))
            cw = safe_int(cache.get("write"))
            if inp + out + cr + cw + reasoning == 0:
                continue
            model = str(obj.get("modelID") or obj.get("model") or "unknown")
            time_info = obj.get("time") if isinstance(obj.get("time"), dict) else {}
            ts_iso, date_str = normalize_timestamp(time_info.get("completed") or time_info.get("created") or st.st_mtime)
            cost = float(obj["cost"]) if isinstance(obj.get("cost"), (int, float)) and obj["cost"] > 0 else pricing.estimate_cost_usd(
                model, inp, out, cr, cw, reasoning
            )
            events.append(
                TokenEvent(
                    event_id=make_event_id(self.name, obj.get("id") or fp.stem),
                    timestamp=ts_iso,
                    date=date_str,
                    agent=self.name,
                    provider=str(obj.get("providerID") or infer_provider(model)),
                    model=model,
                    input_tokens=inp,
                    output_tokens=out,
                    cache_read_tokens=cr,
                    cache_write_tokens=cw,
                    reasoning_tokens=reasoning,
                    cost_usd=round(cost, 6),
                    session_id=str(obj.get("sessionID") or fp.parent.name),
                    source_path=str(fp),
                )
            )
            db.set_cursor(key, st.st_mtime, st.st_size)

        inserted = db.upsert_events(events)
        return {"agent": self.name, "detected": self.detect(), "files": len(files), "events": inserted}


class ClineRooAdapter(BaseAdapter):
    name = "Cline / Roo Code"
    category = "IDE Extension"
    description = "读取 VS Code / Cursor / Windsurf 中的 Cline 与 Roo Code 任务日志"

    def candidate_roots(self) -> list[Path]:
        ide_bases = [
            self.home / "Library" / "Application Support" / "Code" / "User" / "globalStorage",
            self.home / "Library" / "Application Support" / "Cursor" / "User" / "globalStorage",
            self.home / "Library" / "Application Support" / "Windsurf" / "User" / "globalStorage",
            self.home / ".config" / "Code" / "User" / "globalStorage",
        ]
        ext_ids = ["saoudrizwan.claude-dev", "rooveterinaryinc.roo-cline"]
        return [base / ext / "tasks" for base in ide_bases for ext in ext_ids]

    def scan(self, db: TokenLedgerDB, pricing: PricingEngine, full: bool = False) -> dict[str, Any]:
        files: list[Path] = []
        for root in self.candidate_roots():
            if root.exists():
                files.extend(root.rglob("ui_messages.json"))

        events: list[TokenEvent] = []
        for fp in files:
            key = str(fp.resolve())
            try:
                st = fp.stat()
            except OSError:
                continue
            cursor = None if full else db.get_cursor(key)
            if cursor is not None and abs(cursor[0] - st.st_mtime) < 1e-6 and cursor[1] >= st.st_size:
                continue
            try:
                msgs = json.loads(fp.read_text(encoding="utf-8", errors="ignore"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(msgs, list):
                continue
            agent_label = "Roo Code" if "roo-cline" in str(fp) else "Cline"
            task_id = fp.parent.name
            for idx, m in enumerate(msgs):
                if not isinstance(m, dict) or m.get("say") != "api_req_started":
                    continue
                text = m.get("text")
                if not isinstance(text, str):
                    continue
                try:
                    info = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if not isinstance(info, dict):
                    continue
                inp = safe_int(info.get("tokensIn"))
                out = safe_int(info.get("tokensOut"))
                cr = safe_int(info.get("cacheReads"))
                cw = safe_int(info.get("cacheWrites"))
                if inp + out + cr + cw == 0:
                    continue
                model = str(info.get("model") or "claude-sonnet-4")
                ts_iso, date_str = normalize_timestamp(m.get("ts") or st.st_mtime)
                cost = float(info["cost"]) if isinstance(info.get("cost"), (int, float)) and info["cost"] > 0 else pricing.estimate_cost_usd(
                    model, inp, out, cr, cw
                )
                events.append(
                    TokenEvent(
                        event_id=make_event_id(agent_label, task_id, idx, ts_iso),
                        timestamp=ts_iso,
                        date=date_str,
                        agent=agent_label,
                        provider=infer_provider(model),
                        model=model,
                        input_tokens=inp,
                        output_tokens=out,
                        cache_read_tokens=cr,
                        cache_write_tokens=cw,
                        cost_usd=round(cost, 6),
                        session_id=task_id,
                        source_path=str(fp),
                    )
                )
            db.set_cursor(key, st.st_mtime, st.st_size)

        inserted = db.upsert_events(events)
        return {"agent": self.name, "detected": self.detect(), "files": len(files), "events": inserted}


class CopilotAndOthersAdapter(BaseAdapter):
    name = "Grok / DeepSeek / Copilot / Kiro"
    category = "CLI & IDE"
    description = "扫描 Grok CLI、DeepSeek Harness、Copilot CLI、Amp、Kiro 等本地会话日志"

    def _sources(self) -> list[tuple[str, Path]]:
        return [
            ("Grok CLI", self.home / ".grok"),
            ("DeepSeek Harness", self.home / ".deepseek"),
            ("GitHub Copilot CLI", self.home / ".copilot" / "session-state"),
            ("Amp", self.home / ".local" / "share" / "amp"),
            ("Kiro", self.home / ".kiro" / "sessions"),
        ]

    def candidate_roots(self) -> list[Path]:
        return [p for _, p in self._sources()]

    def scan(self, db: TokenLedgerDB, pricing: PricingEngine, full: bool = False) -> dict[str, Any]:
        total_files = 0
        events: list[TokenEvent] = []
        for agent_name, root in self._sources():
            if not root.exists():
                continue
            for fp in root.rglob("*.jsonl"):
                total_files += 1
                for line_pos, obj in self._read_jsonl_incremental(fp, db, full=full):
                    usage = (
                        obj.get("usage") if isinstance(obj.get("usage"), dict) else
                        (obj.get("tokens") if isinstance(obj.get("tokens"), dict) else
                        (obj.get("usageMetadata") if isinstance(obj.get("usageMetadata"), dict) else None))
                    )
                    if not usage:
                        continue
                    inp = safe_int(usage.get("input_tokens") or usage.get("prompt_tokens") or usage.get("input"))
                    out = safe_int(usage.get("output_tokens") or usage.get("completion_tokens") or usage.get("output"))
                    cr = safe_int(usage.get("cache_read_input_tokens") or usage.get("cached_tokens") or usage.get("cached"))
                    cw = safe_int(usage.get("cache_creation_input_tokens"))
                    if inp + out + cr + cw == 0:
                        continue
                    default_model = "grok-3" if "Grok" in agent_name else ("deepseek-r1" if "DeepSeek" in agent_name else "gpt-4.1")
                    model = str(obj.get("model") or default_model)
                    ts_iso, date_str = normalize_timestamp(obj.get("timestamp") or fp.stat().st_mtime)
                    cost = pricing.estimate_cost_usd(model, inp, out, cr, cw)
                    events.append(
                        TokenEvent(
                            event_id=make_event_id(agent_name, fp.stem, line_pos),
                            timestamp=ts_iso,
                            date=date_str,
                            agent=agent_name,
                            provider=infer_provider(model),
                            model=model,
                            input_tokens=inp,
                            output_tokens=out,
                            cache_read_tokens=cr,
                            cache_write_tokens=cw,
                            cost_usd=cost,
                            session_id=fp.stem,
                            source_path=str(fp),
                        )
                    )
        inserted = db.upsert_events(events)
        return {"agent": self.name, "detected": self.detect(), "files": total_files, "events": inserted}


class OrcaAdapter(BaseAdapter):
    name = "Orca"
    category = "Agent IDE"
    description = "读取 Orca 本地 SQLite（agent-session-domain.db）与会话日志中的 Token 记录"

    def candidate_roots(self) -> list[Path]:
        roots: list[Path] = []
        env_dir = os.environ.get("ORCA_USER_DATA_PATH")
        if env_dir:
            roots.append(Path(env_dir).expanduser())
        roots.extend([
            self.home / "Library" / "Application Support" / "Orca",
            self.home / "Library" / "Application Support" / "orca-server",
            self.home / ".orca",
            self.home / ".config" / "Orca",
        ])
        seen_inodes: set[tuple[int, int]] = set()
        seen_paths: set[str] = set()
        unique: list[Path] = []
        for r in roots:
            norm = str(r).lower()
            if norm in seen_paths:
                continue
            seen_paths.add(norm)
            try:
                if r.exists():
                    st = r.stat()
                    ino = (st.st_dev, st.st_ino)
                    if ino in seen_inodes:
                        continue
                    seen_inodes.add(ino)
            except OSError:
                pass
            unique.append(r)
        return unique

    @staticmethod
    def _extract_usage_from_obj(obj: dict[str, Any]) -> tuple[int, int, int, int, str]:
        """Extract (input, output, cache_read, reasoning, model) from an Orca record or JSON blob."""
        usage = None
        for k in ("usage", "tokens", "tokenUsage", "usageMetadata", "last_token_usage"):
            if isinstance(obj.get(k), dict):
                usage = obj[k]
                break
        if usage is None:
            usage = obj

        inp = safe_int(
            usage.get("input_tokens")
            or usage.get("inputTokens")
            or usage.get("prompt_tokens")
            or usage.get("promptTokenCount")
            or usage.get("input")
        )
        out = safe_int(
            usage.get("output_tokens")
            or usage.get("outputTokens")
            or usage.get("completion_tokens")
            or usage.get("candidatesTokenCount")
            or usage.get("output")
        )
        cr = safe_int(
            usage.get("cache_read_tokens")
            or usage.get("cacheReadTokens")
            or usage.get("cache_read_input_tokens")
            or usage.get("cached_input_tokens")
            or usage.get("cached_tokens")
            or usage.get("cached")
        )
        rs = safe_int(
            usage.get("reasoning_tokens")
            or usage.get("reasoning_output_tokens")
            or usage.get("thought_tokens")
            or usage.get("thoughts")
        )
        if cr > 0 and inp >= cr and ("cached_input_tokens" in usage or "promptTokenCount" in usage):
            inp -= cr
        model = str(obj.get("model") or obj.get("modelId") or obj.get("model_name") or "orca-agent")
        return (inp, out, cr, rs, model)

    def scan(self, db: TokenLedgerDB, pricing: PricingEngine, full: bool = False) -> dict[str, Any]:
        db_files: set[Path] = set()
        jsonl_files: set[Path] = set()
        for root in self.candidate_roots():
            if not root.exists():
                continue
            for pat in ("*.db", "*.sqlite", "*.sqlite3"):
                db_files.update(p.resolve() for p in root.rglob(pat))
            jsonl_files.update(p.resolve() for p in root.rglob("*.jsonl"))

        events: list[TokenEvent] = []
        for fp in sorted(db_files):
            key = str(fp.resolve())
            try:
                st = fp.stat()
            except OSError:
                continue
            cursor = None if full else db.get_cursor(key)
            if cursor is not None and abs(cursor[0] - st.st_mtime) < 1e-6 and cursor[1] >= st.st_size:
                continue
            file_events = 0
            try:
                conn = sqlite3.connect(f"file:{fp}?mode=ro", uri=True)
                conn.row_factory = sqlite3.Row
                tables = [
                    r[0]
                    for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                ]
                for table in tables:
                    cols = [r[1].lower() for r in conn.execute(f'PRAGMA table_info("{table}")').fetchall()]
                    has_tok_col = any("token" in c or "usage" in c for c in cols)
                    json_cols = [c for c in cols if any(w in c for w in ("payload", "data", "meta", "json", "usage", "stats", "content"))]
                    if not has_tok_col and not json_cols:
                        continue
                    try:
                        rows = conn.execute(f'SELECT * FROM "{table}" LIMIT 50000').fetchall()
                    except sqlite3.Error:
                        continue
                    for idx, row in enumerate(rows):
                        rd = {k.lower(): row[k] for k in row.keys()}
                        inp, out, cr, rs, model = self._extract_usage_from_obj(rd)
                        if inp + out + cr + rs == 0:
                            for jc in json_cols:
                                raw_v = rd.get(jc)
                                if isinstance(raw_v, (bytes, bytearray)):
                                    raw_v = raw_v.decode("utf-8", errors="ignore")
                                if not isinstance(raw_v, str) or "token" not in raw_v.lower():
                                    continue
                                try:
                                    parsed = json.loads(raw_v)
                                except json.JSONDecodeError:
                                    continue
                                if isinstance(parsed, dict):
                                    inp, out, cr, rs, m2 = self._extract_usage_from_obj(parsed)
                                    if m2 != "orca-agent":
                                        model = m2
                                    if inp + out + cr + rs > 0:
                                        break
                        if inp + out + cr + rs == 0:
                            continue
                        ts_iso, date_str = normalize_timestamp(
                            rd.get("timestamp") or rd.get("created_at") or rd.get("updated_at") or st.st_mtime
                        )
                        rid = rd.get("id") or f"{fp.name}:{table}:{idx}"
                        cost = pricing.estimate_cost_usd(model, inp, out, cr, 0, rs)
                        events.append(
                            TokenEvent(
                                event_id=make_event_id(self.name, rid),
                                timestamp=ts_iso,
                                date=date_str,
                                agent=self.name,
                                provider=infer_provider(model, "orca"),
                                model=model,
                                input_tokens=inp,
                                output_tokens=out,
                                cache_read_tokens=cr,
                                reasoning_tokens=rs,
                                cost_usd=cost,
                                session_id=str(rd.get("session_id") or rd.get("thread_id") or fp.stem),
                                source_path=str(fp),
                            )
                        )
                        file_events += 1
                conn.close()
                if file_events > 0 or full:
                    db.set_cursor(key, st.st_mtime, st.st_size)
            except (sqlite3.Error, OSError):
                continue

        for fp in sorted(jsonl_files):
            for line_pos, obj in self._read_jsonl_incremental(fp, db, full=full):
                inp, out, cr, rs, model = self._extract_usage_from_obj(obj)
                if inp + out + cr + rs == 0:
                    continue
                ts_iso, date_str = normalize_timestamp(obj.get("timestamp") or fp.stat().st_mtime)
                cost = pricing.estimate_cost_usd(model, inp, out, cr, 0, rs)
                events.append(
                    TokenEvent(
                        event_id=make_event_id(self.name, fp.stem, line_pos),
                        timestamp=ts_iso,
                        date=date_str,
                        agent=self.name,
                        provider=infer_provider(model, "orca"),
                        model=model,
                        input_tokens=inp,
                        output_tokens=out,
                        cache_read_tokens=cr,
                        reasoning_tokens=rs,
                        cost_usd=cost,
                        session_id=fp.stem,
                        source_path=str(fp),
                    )
                )

        inserted = db.upsert_events(events)
        return {
            "agent": self.name,
            "detected": self.detect(),
            "files": len(db_files) + len(jsonl_files),
            "events": inserted,
        }


class GrokBotDesktopAdapter(BaseAdapter):
    name = "Grok Bot"
    category = "Desktop Agent"
    description = "读取 Grok Bot 桌面端本地缓存（sand-client-persistence/*.blob）自动估算 Token"

    def candidate_roots(self) -> list[Path]:
        return [
            self.home / "Library" / "Application Support" / "Grok Bot" / "sand-client-persistence",
            self.home / ".config" / "Grok Bot" / "sand-client-persistence",
            self.home / ".grok-bot",
        ]

    @staticmethod
    def _decode_blob_key(stem: str) -> str:
        s = stem.strip().upper()
        if not s:
            return ""
        pad = (-len(s)) % 8
        try:
            return base64.b32decode(s + ("=" * pad), casefold=True).decode("utf-8", errors="ignore")
        except Exception:
            pass
        try:
            return base64.b32hexdecode(s + ("=" * pad), casefold=True).decode("utf-8", errors="ignore")
        except Exception:
            return stem

    @staticmethod
    def _estimate_tokens(text: str) -> int:
        clean = text.strip()
        if not clean:
            return 0
        cjk = sum(1 for ch in clean if 0x4E00 <= ord(ch) <= 0x9FFF or 0x3040 <= ord(ch) <= 0x30FF or 0xAC00 <= ord(ch) <= 0xD7AF)
        other = max(0, len(clean) - cjk)
        return max(1, round(cjk * 0.72 + other / 3.8))

    @classmethod
    def _extract_text(cls, obj: Any, depth: int = 0) -> str:
        if depth > 4 or obj is None:
            return ""
        if isinstance(obj, str):
            return obj
        if isinstance(obj, list):
            parts = [cls._extract_text(x, depth + 1) for x in obj]
            return "\n".join(p for p in parts if p)
        if isinstance(obj, dict):
            parts: list[str] = []
            for k in ("text", "content", "body", "markdown", "message", "prompt", "output"):
                if k in obj and obj[k] is not None:
                    t = cls._extract_text(obj[k], depth + 1)
                    if t:
                        parts.append(t)
            return "\n".join(parts)
        return ""

    @classmethod
    def _collect_messages(cls, val: Any, depth: int = 0) -> list[dict[str, Any]]:
        if depth > 4 or val is None:
            return []
        if isinstance(val, list):
            out: list[dict[str, Any]] = []
            for item in val:
                if isinstance(item, dict):
                    if any(k in item for k in ("text", "content", "body", "message", "role", "kind", "tokens", "usage")):
                        out.append(item)
                    else:
                        out.extend(cls._collect_messages(item, depth + 1))
            return out
        if isinstance(val, dict):
            for k in ("messages", "entries", "items", "turns", "records", "events", "transcript", "lines", "value"):
                if k in val:
                    found = cls._collect_messages(val[k], depth + 1)
                    if found:
                        return found
            out = []
            for v in val.values():
                if isinstance(v, (list, dict)):
                    out.extend(cls._collect_messages(v, depth + 1))
            return out
        return []

    def scan(self, db: TokenLedgerDB, pricing: PricingEngine, full: bool = False) -> dict[str, Any]:
        blob_files: list[Path] = []
        jsonl_files: list[Path] = []
        for root in self.candidate_roots():
            if not root.exists():
                continue
            if root.name == "sand-client-persistence":
                blob_files.extend(root.glob("*.blob"))
            else:
                jsonl_files.extend(root.rglob("*.jsonl"))

        events: list[TokenEvent] = []

        # 1. Scan Grok Bot desktop local UI replica blobs (base32-named JSON files)
        for fp in blob_files:
            decoded_key = self._decode_blob_key(fp.stem)
            if "transcript.replicas" not in decoded_key and "transcript" not in decoded_key.lower():
                continue
            key = str(fp.resolve())
            try:
                st = fp.stat()
            except OSError:
                continue
            if st.st_size > 32 * 1024 * 1024:
                continue
            cursor = None if full else db.get_cursor(key)
            if cursor is not None and abs(cursor[0] - st.st_mtime) < 1e-6 and cursor[1] >= st.st_size:
                continue
            try:
                data = json.loads(fp.read_text(encoding="utf-8", errors="ignore"))
            except (OSError, json.JSONDecodeError):
                continue

            agent_id = decoded_key.split("transcript.replicas.")[-1] if "transcript.replicas." in decoded_key else fp.stem
            msgs = self._collect_messages(data)
            file_events = 0
            for idx, m in enumerate(msgs):
                kind = str(m.get("kind") or "").lower()
                if kind and kind not in ("message", "chat", "turn", "text", "reply", "user", "assistant"):
                    continue
                usage = m.get("usage") if isinstance(m.get("usage"), dict) else (m.get("tokens") if isinstance(m.get("tokens"), dict) else None)
                inp = out = cr = rs = 0
                if usage:
                    inp = safe_int(usage.get("input_tokens") or usage.get("prompt_tokens") or usage.get("input"))
                    out = safe_int(usage.get("output_tokens") or usage.get("completion_tokens") or usage.get("output"))
                    cr = safe_int(usage.get("cache_read_tokens") or usage.get("cached_tokens") or usage.get("cached"))
                    rs = safe_int(usage.get("reasoning_tokens") or usage.get("thoughts"))
                if inp + out + cr + rs == 0:
                    txt = self._extract_text(m)
                    est = self._estimate_tokens(txt)
                    if est <= 0:
                        continue
                    role = str(m.get("role") or m.get("sender") or m.get("author") or m.get("direction") or "").lower()
                    if any(w in role for w in ("user", "human", "outbound", "me")):
                        inp = est
                    elif any(w in role for w in ("assistant", "bot", "agent", "model", "grok", "inbound")):
                        out = est
                    else:
                        inp = max(1, round(est * 0.35))
                        out = max(1, est - inp)
                model = str(m.get("model") or "grok-3")
                ts_iso, date_str = normalize_timestamp(
                    m.get("timestamp") or m.get("createdAt") or m.get("created_at") or m.get("ts") or st.st_mtime
                )
                mid = m.get("id") or m.get("messageId") or m.get("uuid") or f"{agent_id}:{idx}"
                cost = pricing.estimate_cost_usd(model, inp, out, cr, 0, rs)
                events.append(
                    TokenEvent(
                        event_id=make_event_id(self.name, agent_id, mid),
                        timestamp=ts_iso,
                        date=date_str,
                        agent=self.name,
                        provider=infer_provider(model, "xai"),
                        model=model,
                        input_tokens=inp,
                        output_tokens=out,
                        cache_read_tokens=cr,
                        reasoning_tokens=rs,
                        cost_usd=cost,
                        session_id=agent_id[:80],
                        source_path=str(fp),
                    )
                )
                file_events += 1
            if file_events > 0 or full:
                db.set_cursor(key, st.st_mtime, st.st_size)

        # 2. Scan exported ~/.grok-bot/agent-transcripts/**/*.jsonl if present
        for fp in jsonl_files:
            for line_pos, obj in self._read_jsonl_incremental(fp, db, full=full):
                usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else (obj.get("tokens") if isinstance(obj.get("tokens"), dict) else None)
                inp = out = cr = rs = 0
                if usage:
                    inp = safe_int(usage.get("input_tokens") or usage.get("prompt_tokens") or usage.get("input"))
                    out = safe_int(usage.get("output_tokens") or usage.get("completion_tokens") or usage.get("output"))
                    cr = safe_int(usage.get("cache_read_tokens") or usage.get("cached_tokens") or usage.get("cached"))
                    rs = safe_int(usage.get("reasoning_tokens") or usage.get("thoughts"))
                if inp + out + cr + rs == 0:
                    est = self._estimate_tokens(self._extract_text(obj))
                    if est <= 0:
                        continue
                    role = str(obj.get("role") or "").lower()
                    if role == "user":
                        inp = est
                    else:
                        out = est
                model = str(obj.get("model") or "grok-3")
                ts_iso, date_str = normalize_timestamp(obj.get("timestamp") or fp.stat().st_mtime)
                cost = pricing.estimate_cost_usd(model, inp, out, cr, 0, rs)
                events.append(
                    TokenEvent(
                        event_id=make_event_id(self.name, fp.stem, line_pos),
                        timestamp=ts_iso,
                        date=date_str,
                        agent=self.name,
                        provider=infer_provider(model, "xai"),
                        model=model,
                        input_tokens=inp,
                        output_tokens=out,
                        cache_read_tokens=cr,
                        reasoning_tokens=rs,
                        cost_usd=cost,
                        session_id=fp.stem,
                        source_path=str(fp),
                    )
                )

        inserted = db.upsert_events(events)
        return {
            "agent": self.name,
            "detected": self.detect(),
            "files": len(blob_files) + len(jsonl_files),
            "events": inserted,
        }


def get_all_adapters(home_dir: Path | None = None) -> list[BaseAdapter]:
    return [
        ClaudeCodeAdapter(home_dir),
        CodexCLIAdapter(home_dir),
        GeminiCLIAdapter(home_dir),
        GrokBotDesktopAdapter(home_dir),
        OrcaAdapter(home_dir),
        AntigravityAdapter(home_dir),
        CursorAdapter(home_dir),
        OpenCodeAdapter(home_dir),
        ClineRooAdapter(home_dir),
        CopilotAndOthersAdapter(home_dir),
    ]


def scan_all_agents(
    db: TokenLedgerDB,
    pricing: PricingEngine,
    home_dir: Path | None = None,
    full: bool = False,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for adapter in get_all_adapters(home_dir):
        results.append(adapter.scan(db, pricing, full=full))
    return results


def import_usage_csv(
    csv_path: Path | str,
    db: TokenLedgerDB,
    pricing: PricingEngine,
    default_agent: str = "CSV Import",
) -> int:
    """Import billing/usage CSV exports (Cursor, OpenAI, Anthropic, Bailian, or custom)."""
    path = Path(csv_path)
    events: list[TokenEvent] = []
    with path.open("r", encoding="utf-8-sig", errors="ignore") as f:
        reader = csv.DictReader(f)
        for idx, row in enumerate(reader):
            norm = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
            agent = norm.get("agent") or norm.get("tool") or default_agent
            model = norm.get("model") or norm.get("model_name") or "unknown"
            inp = safe_int(
                norm.get("input_tokens")
                or norm.get("input (w/o cache write)")
                or norm.get("prompt_tokens")
            )
            out = safe_int(
                norm.get("output_tokens")
                or norm.get("output")
                or norm.get("completion_tokens")
            )
            cr = safe_int(norm.get("cache_read_tokens") or norm.get("cache read"))
            cw = safe_int(norm.get("cache_write_tokens") or norm.get("cache write"))
            rs = safe_int(norm.get("reasoning_tokens"))
            if inp + out + cr + cw + rs == 0:
                continue
            ts_raw = norm.get("timestamp") or norm.get("date") or norm.get("time")
            ts_iso, date_str = normalize_timestamp(ts_raw)
            cost_raw = norm.get("cost_usd") or norm.get("cost") or norm.get("total_cost")
            try:
                cost = float(cost_raw.replace("$", "")) if cost_raw else 0.0
            except ValueError:
                cost = 0.0
            if cost <= 0:
                cost = pricing.estimate_cost_usd(model, inp, out, cr, cw, rs)
            events.append(
                TokenEvent(
                    event_id=make_event_id("csv", path.name, idx, ts_iso, agent, model, inp, out),
                    timestamp=ts_iso,
                    date=date_str,
                    agent=agent,
                    provider=infer_provider(model),
                    model=model,
                    input_tokens=inp,
                    output_tokens=out,
                    cache_read_tokens=cr,
                    cache_write_tokens=cw,
                    reasoning_tokens=rs,
                    cost_usd=round(cost, 6),
                    session_id=path.stem,
                    source_path=str(path),
                )
            )
    return db.upsert_events(events)
