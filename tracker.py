#!/usr/bin/env python3
"""Agent Token Ledger — 跨平台全主流 AI Agent 每日 Token 统计工具（零第三方依赖）."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta
from pathlib import Path
import random
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

from token_ledger.adapters import import_usage_csv, scan_all_agents
from token_ledger.db import TokenLedgerDB
from token_ledger.models import TokenEvent, infer_provider, make_event_id
from token_ledger.pricing import PricingEngine
from token_ledger.proxy import start_proxy_server
from token_ledger.web import start_web_dashboard


def fmt_num(n: int) -> str:
    if n >= 1_000_000_000:
        return f"{n / 1_000_000_000:.2f}B"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K"
    return str(n)


def fmt_cost(usd: float, currency: str, cny_rate: float) -> str:
    if currency.upper() == "CNY":
        val = usd * cny_rate
        return f"¥{val:.4f}" if val < 1 else f"¥{val:.2f}"
    return f"${usd:.4f}" if usd < 1 else f"${usd:.2f}"


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.25):
            return True
    except OSError:
        return False


def print_report(
    db: TokenLedgerDB,
    pricing: PricingEngine,
    days: int = 1,
    target_date: str | None = None,
    currency: str = "USD",
) -> None:
    s = db.get_summary(days=days, target_date=target_date)
    agents = db.get_by_agent(days=days, target_date=target_date)
    models = db.get_by_model(days=days, target_date=target_date)

    print("=" * 68)
    print(f" Agent Token Ledger 日报 ({s['start_date']} ~ {s['end_date']})")
    print("=" * 68)
    print(
        f" 总 Token : {fmt_num(s['total_tokens'])} ({s['total_tokens']:,})"
        f"   | 预估花费: {fmt_cost(s['cost_usd'], currency, pricing.cny_rate)}"
    )
    print(
        f" 输入/输出: {fmt_num(s['input_tokens'])} / {fmt_num(s['output_tokens'])}"
        f"   | 缓存命中率: {s['cache_hit_rate']}% (读 {fmt_num(s['cache_read_tokens'])})"
    )
    print(
        f" 思考推理 : {fmt_num(s['reasoning_tokens'])}"
        f"   | 活跃 Agent: {s['active_agents']} | 模型数: {s['active_models']}"
    )

    if agents:
        print("\n[按 Agent 拆分]")
        print(f" {'Agent':<20} {'调用':>6} {'总 Token':>12} {'预估花费':>12}")
        print(" " + "-" * 54)
        for a in agents:
            print(
                f" {a['agent']:<20} {a['calls']:>6} {fmt_num(a['total_tokens']):>12} "
                f"{fmt_cost(a['cost_usd'], currency, pricing.cny_rate):>12}"
            )
    else:
        print("\n当前统计区间暂无记录。可运行 `python3 tracker.py web` 或 `python3 tracker.py demo` 体验。")

    if models:
        print("\n[按模型拆分 Top 10]")
        print(f" {'模型':<28} {'总 Token':>12} {'预估花费':>12}")
        print(" " + "-" * 56)
        for m in models[:10]:
            print(
                f" {m['model']:<28} {fmt_num(m['total_tokens']):>12} "
                f"{fmt_cost(m['cost_usd'], currency, pricing.cny_rate):>12}"
            )
    print("=" * 68)


def seed_demo_data(db: TokenLedgerDB, pricing: PricingEngine) -> int:
    """Insert 14 days of realistic sample data across mainstream agents for previewing the dashboard."""
    rng = random.Random(42)
    samples = [
        ("Claude Code", "claude-sonnet-4"),
        ("Codex CLI", "gpt-5-codex"),
        ("Gemini CLI", "gemini-2.5-pro"),
        ("Antigravity", "gemini-3-flash"),
        ("Cursor", "claude-3-7-sonnet"),
        ("OpenCode", "deepseek-reasoner"),
        ("API Proxy (百炼)", "qwen-plus"),
    ]
    today = datetime.now().astimezone().date()
    events: list[TokenEvent] = []
    for day_offset in range(14):
        d = today - timedelta(days=day_offset)
        for agent, model in samples:
            calls = rng.randint(2, 8)
            for c in range(calls):
                inp = rng.randint(1500, 18000)
                cr = rng.randint(4000, 45000)
                cw = rng.randint(0, 6000) if "claude" in model else 0
                out = rng.randint(400, 4200)
                rs = rng.randint(200, 2500) if ("gemini" in model or "deepseek" in model or "codex" in model) else 0
                cost = pricing.estimate_cost_usd(model, inp, out, cr, cw, rs)
                ts = f"{d.isoformat()}T{rng.randint(9, 22):02d}:{rng.randint(0, 59):02d}:00"
                events.append(
                    TokenEvent(
                        event_id=make_event_id("demo", d.isoformat(), agent, model, c),
                        timestamp=ts,
                        date=d.isoformat(),
                        agent=agent,
                        provider=infer_provider(model),
                        model=model,
                        input_tokens=inp,
                        output_tokens=out,
                        cache_read_tokens=cr,
                        cache_write_tokens=cw,
                        reasoning_tokens=rs,
                        cost_usd=cost,
                        session_id=f"demo-{d.isoformat()}",
                        project="demo-workspace",
                        source_path="demo",
                    )
                )
    return db.upsert_events(events)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tracker.py",
        description="跨平台全主流 AI Agent 每日 Token 统计工具",
    )
    parser.add_argument("--db", help="自定义 SQLite 数据库路径", default=None)
    parser.add_argument("--pricing", help="自定义 pricing.json 路径", default=None)

    sub = parser.add_subparsers(dest="command")

    p_scan = sub.add_parser("scan", help="增量扫描本机所有主流 Agent 日志")
    p_scan.add_argument("--full", action="store_true", help="忽略游标全量重扫")

    p_rep = sub.add_parser("report", help="在终端输出每日/多日统计报告")
    p_rep.add_argument("--days", type=int, default=1, help="统计最近 N 天（默认 1=今日）")
    p_rep.add_argument("--date", type=str, default=None, help="指定日期 YYYY-MM-DD")
    p_rep.add_argument("--currency", choices=["USD", "CNY"], default="USD", help="显示币种")
    p_rep.add_argument("--no-scan", action="store_true", help="仅读取账本，不重新扫描日志")

    p_web = sub.add_parser("web", help="启动本地 Web 仪表盘")
    p_web.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765）")
    p_web.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    p_web.add_argument("--no-scan", action="store_true", help="启动前不自动扫描")

    p_open = sub.add_parser("open", help="秒开看板（若后台已运行则直接打开并异步刷新）")
    p_open.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765）")
    p_open.add_argument("--restart", action="store_true", help="重启后台看板服务以加载最新代码")

    p_proxy = sub.add_parser("proxy", help="启动本地透明 API 代理，自动记录自建 Agent 用量")
    p_proxy.add_argument("--port", type=int, default=8787, help="监听端口（默认 8787）")
    p_proxy.add_argument("--upstream", default="https://api.openai.com", help="默认上游 API 地址")
    p_proxy.add_argument("--agent", default="API Proxy", help="默认记录的 Agent 名称")

    p_imp = sub.add_parser("import-csv", help="导入 Cursor/OpenAI/Anthropic/百炼等 CSV 账单")
    p_imp.add_argument("csv_path", help="CSV 文件路径")
    p_imp.add_argument("--agent", default="CSV Import", help="归属 Agent 名称")

    p_exp = sub.add_parser("export-csv", help="导出账本明细为 CSV")
    p_exp.add_argument("output_path", help="导出文件路径")
    p_exp.add_argument("--days", type=int, default=30, help="导出最近 N 天（默认 30）")

    p_demo = sub.add_parser("demo", help="写入演示数据并打开 Web 看板体验（使用独立 demo.db）")
    p_demo.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765）")
    p_demo.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")

    args = parser.parse_args(argv)
    pricing = PricingEngine(args.pricing)

    if args.command == "open":
        host = "127.0.0.1"
        port = args.port
        url = f"http://{host}:{port}"
        if args.restart:
            # Only kill the listening server process on this port (never the browser)
            try:
                out = subprocess.check_output(
                    ["lsof", "-ti", f"TCP:{port}", "-sTCP:LISTEN"],
                    stderr=subprocess.DEVNULL,
                    text=True,
                ).strip()
                for pid in out.splitlines():
                    if pid.strip().isdigit():
                        subprocess.run(["kill", "-9", pid.strip()], stderr=subprocess.DEVNULL)
                time.sleep(0.35)
            except Exception:
                pass
        if not _port_open(host, port):
            log_file = open("/tmp/agent_token_ledger.log", "ab")
            subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()), "web", "--port", str(port), "--no-browser"],
                cwd=str(Path(__file__).resolve().parent),
                stdout=log_file,
                stderr=log_file,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
            for _ in range(40):
                if _port_open(host, port):
                    break
                time.sleep(0.1)
        else:
            # Server already running: trigger quick background scan
            def _bg_trigger() -> None:
                try:
                    req = urllib.request.Request(f"{url}/api/scan", method="POST")
                    urllib.request.urlopen(req, timeout=8)
                except Exception:
                    pass
            threading.Thread(target=_bg_trigger, daemon=True).start()
        webbrowser.open(url)
        return 0

    if args.command == "demo":
        demo_db_path = Path(args.db) if args.db else Path.home() / ".agent_token_tracker" / "demo_ledger.db"
        db = TokenLedgerDB(demo_db_path)
        n = seed_demo_data(db, pricing)
        print(f"[Demo] 已在独立演示库 ({demo_db_path}) 中生成 {n} 条模拟记录（不影响你的真实账本）")
        print_report(db, pricing, days=1, currency="USD")
        start_web_dashboard(db, pricing, port=args.port, open_browser=not args.no_browser)
        return 0

    db = TokenLedgerDB(args.db)

    if args.command == "scan":
        results = scan_all_agents(db, pricing, full=args.full)
        for r in results:
            flag = "已检测" if r["detected"] else "未安装"
            print(f"- {r['agent']:<20} [{flag}] 文件 {r['files']:>3} 个 | 新增/更新 {r['events']} 条")
        return 0

    if args.command == "web":
        # Start web server & open browser IMMEDIATELY, scan logs asynchronously in background
        if not args.no_scan:
            threading.Thread(
                target=scan_all_agents, args=(db, pricing), daemon=True
            ).start()
        start_web_dashboard(db, pricing, port=args.port, open_browser=not args.no_browser)
        return 0

    if args.command == "proxy":
        start_proxy_server(db, pricing, upstream=args.upstream, port=args.port, agent_name=args.agent)
        return 0

    if args.command == "import-csv":
        count = import_usage_csv(args.csv_path, db, pricing, default_agent=args.agent)
        print(f"导入完成：共写入 {count} 条记录。")
        return 0

    if args.command == "export-csv":
        count = db.export_csv(args.output_path, days=args.days)
        print(f"导出完成：共 {count} 条记录已保存至 {args.output_path}")
        return 0

    days = getattr(args, "days", 1)
    target_date = getattr(args, "date", None)
    currency = getattr(args, "currency", "USD")
    no_scan = getattr(args, "no_scan", False)
    if not no_scan:
        scan_all_agents(db, pricing)
    print_report(db, pricing, days=days, target_date=target_date, currency=currency)
    return 0


if __name__ == "__main__":
    sys.exit(main())
