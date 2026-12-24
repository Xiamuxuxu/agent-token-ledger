from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import urllib.error
import urllib.request
from typing import Any

from .db import TokenLedgerDB
from .models import TokenEvent, infer_provider, make_event_id, normalize_timestamp, safe_int
from .pricing import PricingEngine


def extract_usage_from_response(
    payload: dict[str, Any], fallback_model: str = "unknown"
) -> tuple[str, int, int, int, int, int] | None:
    """Extract (model, input, output, cache_read, cache_write, reasoning) from OpenAI/Anthropic/Gemini/Bailian JSON."""
    model = str(payload.get("model") or payload.get("modelVersion") or fallback_model)

    # 1. OpenAI Chat Completions / Responses API / Bailian DashScope / Anthropic
    usage = payload.get("usage")
    if isinstance(usage, dict):
        inp = safe_int(usage.get("input_tokens") or usage.get("prompt_tokens"))
        out = safe_int(usage.get("output_tokens") or usage.get("completion_tokens"))
        cr = safe_int(
            usage.get("cache_read_input_tokens")
            or (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
            or (usage.get("input_tokens_details") or {}).get("cached_tokens")
        )
        cw = safe_int(usage.get("cache_creation_input_tokens"))
        rs = safe_int(
            (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
            or (usage.get("output_tokens_details") or {}).get("reasoning_tokens")
        )
        # OpenAI prompt_tokens includes cached_tokens; Anthropic input_tokens excludes cache_read_input_tokens
        if cr > 0 and "cache_read_input_tokens" not in usage and inp >= cr:
            inp -= cr
        if inp + out + cr + cw + rs > 0:
            return model, inp, out, cr, cw, rs

    # 2. Gemini API usageMetadata
    meta = payload.get("usageMetadata")
    if isinstance(meta, dict):
        raw_inp = safe_int(meta.get("promptTokenCount"))
        cr = safe_int(meta.get("cachedContentTokenCount"))
        inp = max(0, raw_inp - cr) if (cr > 0 and raw_inp >= cr) else raw_inp
        out = safe_int(meta.get("candidatesTokenCount"))
        rs = safe_int(meta.get("thoughtsTokenCount"))
        if inp + out + cr + rs > 0:
            return model, inp, out, cr, 0, rs

    return None


def start_proxy_server(
    db: TokenLedgerDB,
    pricing: PricingEngine,
    upstream: str = "https://api.openai.com",
    host: str = "127.0.0.1",
    port: int = 8787,
    agent_name: str = "API Proxy",
) -> None:
    """Start a lightweight transparent HTTP proxy that logs LLM usage into SQLite."""
    upstream_base = upstream.rstrip("/")

    class ProxyHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length) if length > 0 else b""

            req_model = "unknown"
            try:
                req_json = json.loads(body.decode("utf-8", errors="ignore"))
                if isinstance(req_json, dict) and req_json.get("model"):
                    req_model = str(req_json["model"])
            except json.JSONDecodeError:
                pass

            target_base = self.headers.get("X-Target-Upstream", upstream_base).rstrip("/")
            target_url = f"{target_base}{self.path}"
            custom_agent = self.headers.get("X-Agent-Name", agent_name)

            fwd_headers = {
                k: v
                for k, v in self.headers.items()
                if k.lower() not in ("host", "content-length", "x-target-upstream", "x-agent-name", "accept-encoding")
            }
            req = urllib.request.Request(target_url, data=body, headers=fwd_headers, method="POST")

            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    resp_body = resp.read()
                    status = resp.status
                    resp_headers = resp.headers
            except urllib.error.HTTPError as e:
                resp_body = e.read()
                status = e.code
                resp_headers = e.headers
            except Exception as exc:
                err = json.dumps({"error": str(exc)}).encode("utf-8")
                self.send_response(502)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)
                return

            # Parse non-streaming JSON response for usage metadata
            try:
                parsed = json.loads(resp_body.decode("utf-8", errors="ignore"))
                if isinstance(parsed, dict):
                    extracted = extract_usage_from_response(parsed, req_model)
                    if extracted:
                        model, inp, out, cr, cw, rs = extracted
                        ts_iso, date_str = normalize_timestamp(None)
                        cost = pricing.estimate_cost_usd(model, inp, out, cr, cw, rs)
                        event = TokenEvent(
                            event_id=make_event_id(
                                custom_agent, parsed.get("id") or ts_iso, model, inp, out
                            ),
                            timestamp=ts_iso,
                            date=date_str,
                            agent=custom_agent,
                            provider=infer_provider(model),
                            model=model,
                            input_tokens=inp,
                            output_tokens=out,
                            cache_read_tokens=cr,
                            cache_write_tokens=cw,
                            reasoning_tokens=rs,
                            cost_usd=cost,
                            session_id=str(parsed.get("id") or ""),
                            source_path=target_url,
                        )
                        db.upsert_events([event])
            except json.JSONDecodeError:
                pass

            self.send_response(status)
            for k, v in resp_headers.items():
                if k.lower() not in ("transfer-encoding", "connection", "content-encoding", "content-length"):
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(resp_body)))
            self.end_headers()
            self.wfile.write(resp_body)

    server = ThreadingHTTPServer((host, port), ProxyHandler)
    print(f"[Token Ledger Proxy] 运行中: http://{host}:{port} -> 默认转发至 {upstream_base}")
    print("提示: 自建 Agent 可将 base_url 设为 http://127.0.0.1:8787/v1，并可选加请求头 X-Agent-Name / X-Target-Upstream")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
