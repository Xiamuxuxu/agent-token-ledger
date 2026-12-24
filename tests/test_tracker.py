from __future__ import annotations

from datetime import datetime
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
import urllib.request

from token_ledger.adapters import import_usage_csv, scan_all_agents
from token_ledger.db import TokenLedgerDB
from token_ledger.pricing import PricingEngine
from token_ledger.proxy import extract_usage_from_response
from token_ledger.web import make_web_handler


class TestAgentTokenTracker(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.db = TokenLedgerDB(self.root / "test.db")
        self.pricing = PricingEngine()
        self.today = datetime.now().astimezone().strftime("%Y-%m-%d")
        self.now_iso = f"{self.today}T10:30:00+00:00"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _create_mock_logs(self) -> None:
        # 1. Claude Code JSONL
        cc_dir = self.home / ".claude" / "projects" / "demo-proj"
        cc_dir.mkdir(parents=True)
        (cc_dir / "sess1.jsonl").write_text(
            json.dumps(
                {
                    "requestId": "req_cc_1",
                    "timestamp": self.now_iso,
                    "sessionId": "sess1",
                    "message": {
                        "model": "claude-sonnet-4-20250514",
                        "usage": {
                            "input_tokens": 1000,
                            "output_tokens": 500,
                            "cache_read_input_tokens": 4000,
                            "cache_creation_input_tokens": 200,
                        },
                    },
                }
            )
            + "\n",
            encoding="utf-8",
        )

        # 2. Codex CLI JSONL (cumulative total_token_usage across 2 turns)
        codex_dir = self.home / ".codex" / "sessions" / "2026"
        codex_dir.mkdir(parents=True)
        lines = [
            json.dumps({"timestamp": self.now_iso, "payload": {"model": "gpt-5-codex"}}),
            json.dumps(
                {
                    "timestamp": self.now_iso,
                    "payload": {
                        "type": "token_count",
                        "info": {
                            "total_token_usage": {
                                "input_tokens": 3000,
                                "cached_input_tokens": 2000,
                                "output_tokens": 400,
                                "reasoning_output_tokens": 100,
                            }
                        },
                    },
                }
            ),
            json.dumps(
                {
                    "timestamp": self.now_iso,
                    "payload": {
                        "type": "token_count",
                        "info": {
                            "total_token_usage": {
                                "input_tokens": 5000,
                                "cached_input_tokens": 3500,
                                "output_tokens": 900,
                                "reasoning_output_tokens": 250,
                            }
                        },
                    },
                }
            ),
        ]
        (codex_dir / "rollout-1.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

        # 3. Gemini CLI JSON (input includes cached -> must split!)
        gem_dir = self.home / ".gemini" / "tmp" / "projhash" / "chats"
        gem_dir.mkdir(parents=True)
        (gem_dir / "chat1.json").write_text(
            json.dumps(
                {
                    "sessionId": "g-sess-1",
                    "messages": [
                        {
                            "id": "m1",
                            "model": "gemini-2.5-pro",
                            "timestamp": self.now_iso,
                            "tokens": {
                                "input": 5000,
                                "cached": 3000,
                                "output": 600,
                                "thoughts": 200,
                                "tool": 50,
                            },
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )

        # 4. OpenCode JSON
        oc_dir = self.home / ".local" / "share" / "opencode" / "storage" / "message" / "s1"
        oc_dir.mkdir(parents=True)
        (oc_dir / "msg_1.json").write_text(
            json.dumps(
                {
                    "id": "oc_1",
                    "sessionID": "s1",
                    "modelID": "deepseek-reasoner",
                    "providerID": "deepseek",
                    "time": {"completed": self.now_iso},
                    "tokens": {
                        "input": 800,
                        "output": 300,
                        "reasoning": 150,
                        "cache": {"read": 200, "write": 0},
                    },
                }
            ),
            encoding="utf-8",
        )

        # 5. Cursor SQLite
        cur_dir = self.home / "Library" / "Application Support" / "Cursor" / "User" / "globalStorage"
        cur_dir.mkdir(parents=True)
        conn = sqlite3.connect(str(cur_dir / "state.vscdb"))
        conn.execute("CREATE TABLE cursorDiskKV (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute(
            "INSERT INTO cursorDiskKV VALUES (?, ?)",
            (
                "bubbleId:abc",
                json.dumps(
                    {
                        "modelName": "claude-3-7-sonnet",
                        "createdAt": self.now_iso,
                        "tokenCount": {"inputTokens": 1200, "outputTokens": 300, "cacheReadTokens": 800},
                    }
                ),
            ),
        )
        conn.commit()
        conn.close()

    def test_scan_dedup_and_gemini_cache_split(self) -> None:
        self._create_mock_logs()
        res1 = scan_all_agents(self.db, self.pricing, home_dir=self.home)
        total_events_1 = sum(r["events"] for r in res1)
        self.assertGreaterEqual(total_events_1, 6)

        summary_1 = self.db.get_summary(days=1, target_date=self.today)
        # Re-scanning should NOT double count!
        scan_all_agents(self.db, self.pricing, home_dir=self.home, full=True)
        summary_2 = self.db.get_summary(days=1, target_date=self.today)
        self.assertEqual(summary_1["total_tokens"], summary_2["total_tokens"])
        self.assertEqual(summary_1["cost_usd"], summary_2["cost_usd"])

        # Verify Gemini CLI split cached (3000) out of raw input (5000) -> input=2000, cache_read=3000
        by_agent = {a["agent"]: a for a in self.db.get_by_agent(days=1, target_date=self.today)}
        self.assertEqual(by_agent["Gemini CLI"]["input_tokens"], 2000)
        self.assertEqual(by_agent["Gemini CLI"]["cache_read_tokens"], 3000)
        self.assertEqual(by_agent["Gemini CLI"]["output_tokens"], 650)
        self.assertEqual(by_agent["Gemini CLI"]["reasoning_tokens"], 200)

        # Verify Codex CLI cumulative delta (total input 5000 - cached 3500 = 1500 non-cached, cached 3500, out 900, reasoning 250)
        self.assertEqual(by_agent["Codex CLI"]["input_tokens"], 1500)
        self.assertEqual(by_agent["Codex CLI"]["cache_read_tokens"], 3500)
        self.assertEqual(by_agent["Codex CLI"]["output_tokens"], 900)
        self.assertEqual(by_agent["Codex CLI"]["reasoning_tokens"], 250)

    def test_proxy_usage_extraction(self) -> None:
        # OpenAI format
        oai = {
            "model": "gpt-4.1",
            "usage": {
                "prompt_tokens": 1000,
                "completion_tokens": 250,
                "prompt_tokens_details": {"cached_tokens": 600},
                "completion_tokens_details": {"reasoning_tokens": 50},
            },
        }
        self.assertEqual(extract_usage_from_response(oai), ("gpt-4.1", 400, 250, 600, 0, 50))

        # Gemini format
        gem = {
            "modelVersion": "gemini-2.5-flash",
            "usageMetadata": {
                "promptTokenCount": 2000,
                "cachedContentTokenCount": 1500,
                "candidatesTokenCount": 300,
                "thoughtsTokenCount": 100,
            },
        }
        self.assertEqual(extract_usage_from_response(gem), ("gemini-2.5-flash", 500, 300, 1500, 0, 100))

    def test_csv_import_export_and_web_api(self) -> None:
        csv_in = self.root / "import.csv"
        csv_in.write_text(
            f"date,agent,model,input_tokens,output_tokens,cache_read_tokens\n{self.today},Bailian Agent,qwen-plus,5000,1200,2000\n",
            encoding="utf-8",
        )
        cnt = import_usage_csv(csv_in, self.db, self.pricing)
        self.assertEqual(cnt, 1)

        csv_out = self.root / "export.csv"
        exported = self.db.export_csv(csv_out, days=7)
        self.assertEqual(exported, 1)
        self.assertTrue(csv_out.exists())

        # Start ephemeral web server and test endpoints
        handler = make_web_handler(self.db, self.pricing, home_dir=self.home)
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/summary?days=7") as r:
                data = json.loads(r.read().decode("utf-8"))
                self.assertEqual(data["total_tokens"], 8200)
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/") as r:
                html = r.read().decode("utf-8")
                self.assertIn("<title>AI 算力账本</title>", html)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
