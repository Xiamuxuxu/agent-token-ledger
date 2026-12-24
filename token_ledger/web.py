from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
from urllib.parse import parse_qs, urlparse
import webbrowser
from typing import Any

from .adapters import get_all_adapters, import_usage_csv, scan_all_agents
from .db import TokenLedgerDB
from .models import TokenEvent, infer_provider, make_event_id, normalize_timestamp, safe_int
from .pricing import PricingEngine


DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>AI 算力账本</title>
<style>
  :root, body[data-realm="void"] {
    --bg: #020204;
    --ink: #f4f6fa;
    --ink-2: rgba(220, 230, 244, 0.62);
    --ink-3: rgba(148, 164, 188, 0.48);
    --hair: rgba(255, 255, 255, 0.1);
    --hair-hi: rgba(255, 255, 255, 0.26);
    --light: #ffd59e;
    --light-rgb: 255, 178, 96;
    --light2-rgb: 112, 190, 245;
    --warm: #ffb366;
    --cyan: #7dd3fc;
    --ok: #86efac;
    --dock-bg: rgba(10, 12, 16, 0.78);
    --sheet-bg: rgba(6, 8, 12, 0.86);
    --card-bg: rgba(255, 255, 255, 0.028);
    --pill-on: #f4f6fa;
    --pill-on-fg: #020204;
  }

  body[data-realm="ceramic"] {
    --bg: #f1efe9;
    --ink: #121316;
    --ink-2: rgba(18, 19, 22, 0.64);
    --ink-3: rgba(18, 19, 22, 0.45);
    --hair: rgba(18, 19, 22, 0.11);
    --hair-hi: rgba(18, 19, 22, 0.3);
    --light: #b45309;
    --light-rgb: 180, 83, 9;
    --light2-rgb: 30, 64, 110;
    --warm: #b45309;
    --cyan: #0369a1;
    --ok: #0f766e;
    --dock-bg: rgba(247, 245, 240, 0.88);
    --sheet-bg: rgba(244, 242, 236, 0.94);
    --card-bg: rgba(18, 19, 22, 0.03);
    --pill-on: #121316;
    --pill-on-fg: #f1efe9;
  }

  body[data-realm="amber"] {
    --bg: #070402;
    --ink: #fbf2e4;
    --ink-2: rgba(244, 222, 192, 0.64);
    --ink-3: rgba(196, 162, 122, 0.48);
    --hair: rgba(255, 196, 120, 0.14);
    --hair-hi: rgba(255, 196, 120, 0.36);
    --light: #ffc978;
    --light-rgb: 255, 182, 82;
    --light2-rgb: 234, 116, 36;
    --warm: #ffd080;
    --cyan: #f59e0b;
    --ok: #bef264;
    --dock-bg: rgba(18, 11, 6, 0.82);
    --sheet-bg: rgba(12, 7, 4, 0.9);
    --card-bg: rgba(255, 196, 120, 0.035);
    --pill-on: #ffc978;
    --pill-on-fg: #070402;
  }

  * { box-sizing: border-box; }
  html, body {
    margin: 0; width: 100%; height: 100%; overflow: hidden;
    background: var(--bg); color: var(--ink);
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "PingFang SC", "Hiragino Sans GB", sans-serif;
    -webkit-font-smoothing: antialiased;
    transition: background 0.55s cubic-bezier(.22,1,.36,1), color 0.45s ease;
  }

  #singularityCanvas {
    position: fixed; inset: 0; width: 100vw; height: 100vh;
    z-index: 1;
    transition: filter 0.55s cubic-bezier(.22,1,.36,1), transform 0.55s cubic-bezier(.22,1,.36,1), opacity 0.55s ease;
  }
  body.layer-open #singularityCanvas {
    filter: blur(18px) brightness(0.45);
    transform: scale(1.03);
    opacity: 0.48;
    pointer-events: none;
  }

  .whisper-top {
    position: fixed; top: 0; left: 0; right: 0; z-index: 20;
    display: flex; align-items: center; justify-content: space-between;
    padding: 24px 42px 14px; pointer-events: none;
  }
  .whisper-top > * { pointer-events: auto; }
  .brand { display: flex; align-items: center; gap: 12px; }
  .breath {
    width: 7px; height: 7px; border-radius: 50%;
    background: var(--warm);
    box-shadow: 0 0 12px var(--warm);
    animation: breath 3.6s ease-in-out infinite;
  }
  @keyframes breath { 0%, 100% { opacity: 1; transform: scale(1); } 50% { opacity: 0.35; transform: scale(0.8); } }
  .brand-title { font-size: 14px; font-weight: 500; letter-spacing: 0.08em; }
  .brand-date { font-size: 12px; color: var(--ink-3); letter-spacing: 0.02em; }

  .top-actions { display: flex; align-items: center; gap: 16px; }
  .ghost-seg { display: inline-flex; align-items: center; gap: 3px; }
  .ghost-seg button {
    border: none; background: transparent; color: var(--ink-3);
    padding: 5px 10px; border-radius: 999px; font-size: 12px; font-weight: 500;
    cursor: pointer; transition: all 0.25s ease;
  }
  .ghost-seg button:hover { color: var(--ink); }
  .ghost-seg button.active { color: var(--pill-on-fg); background: var(--pill-on); }
  .sep-dot { width: 3px; height: 3px; border-radius: 50%; background: var(--hair-hi); }

  .link-btn {
    border: none; background: transparent; color: var(--ink-2);
    font-size: 12px; font-weight: 500; cursor: pointer; padding: 5px 4px;
    transition: color 0.2s ease;
  }
  .link-btn:hover { color: var(--ink); }

  .spatial-overview {
    position: fixed; inset: 0; z-index: 10; pointer-events: none;
    display: flex; flex-direction: column; justify-content: space-between;
    padding: 102px 42px 94px;
    transition: opacity 0.45s cubic-bezier(.22,1,.36,1), transform 0.45s cubic-bezier(.22,1,.36,1);
  }
  body.layer-open .spatial-overview {
    opacity: 0; transform: scale(0.97); pointer-events: none;
  }

  .monument-col {
    max-width: 560px;
    display: flex; flex-direction: column; gap: 34px;
    margin-top: 2vh;
  }
  .monument-main { pointer-events: auto; }
  .kicker { font-size: 12px; letter-spacing: 0.16em; color: var(--ink-3); margin-bottom: 10px; }
  .hero-num {
    font-size: clamp(62px, 7.2vw, 110px);
    font-weight: 200; letter-spacing: -0.055em; line-height: 0.92;
    font-variant-numeric: tabular-nums; color: var(--ink);
  }
  .hero-caption {
    margin-top: 16px; font-size: 13px; color: var(--ink-2);
    display: flex; flex-wrap: wrap; align-items: center; gap: 16px;
  }
  .hero-caption strong { font-weight: 500; color: var(--ink); }

  .monument-stats {
    display: flex; flex-wrap: wrap; gap: 36px; align-items: flex-start;
    pointer-events: auto;
  }
  .float-stat { text-align: left; }
  .fs-k { font-size: 11.5px; color: var(--ink-3); letter-spacing: 0.06em; margin-bottom: 6px; }
  .fs-v {
    font-size: clamp(25px, 2.5vw, 36px); font-weight: 250; letter-spacing: -0.035em;
    font-variant-numeric: tabular-nums; line-height: 1; color: var(--ink);
  }
  .fs-v.warm { color: var(--warm); }
  .fs-v.ok { color: var(--ok); }
  .fs-sub { font-size: 11.5px; color: var(--ink-3); margin-top: 7px; }

  .scrub-hud {
    max-width: 520px; width: 100%;
    display: flex; flex-direction: column; gap: 10px;
    padding-bottom: 4px;
    pointer-events: auto;
  }
  .spark-wrap {
    position: relative;
    width: min(460px, 100%);
    height: 76px;
    cursor: pointer;
    user-select: none;
  }
  #sparkCanvas {
    width: 100%; height: 100%; display: block;
  }
  .scrub-meta {
    display: flex; align-items: center; justify-content: space-between; gap: 12px;
  }
  .scrub-tag { font-size: 11.5px; letter-spacing: 0.06em; color: var(--ink-3); margin-bottom: 3px; }
  .scrub-val { font-size: 13.5px; font-weight: 400; color: var(--ink); font-variant-numeric: tabular-nums; }
  .unlock-btn {
    border: 1px solid var(--hair); background: transparent; color: var(--ink-2);
    padding: 3px 10px; border-radius: 999px; font-size: 11px; cursor: pointer;
    display: none; transition: all 0.2s ease; white-space: nowrap;
  }
  .unlock-btn.show { display: inline-block; }
  .unlock-btn:hover { color: var(--ink); border-color: var(--hair-hi); }

  .roi-inline {
    display: flex; flex-wrap: wrap; align-items: center; gap: 8px;
    font-size: 12px; color: var(--ink-2); margin-top: 2px;
  }
  .roi-pill {
    border: 1px solid var(--hair); background: transparent; color: var(--ink-2);
    padding: 4px 11px; border-radius: 999px; font-size: 11.5px; cursor: pointer;
    transition: all 0.2s ease;
  }
  .roi-pill:hover, .roi-pill.active {
    border-color: var(--hair-hi); color: var(--pill-on-fg); background: var(--pill-on);
  }
  .roi-inline input {
    width: 62px; border: none; border-bottom: 1px solid var(--hair-hi);
    background: transparent; color: var(--ink); font-size: 12.5px;
    text-align: right; padding: 3px 4px; outline: none; font-variant-numeric: tabular-nums;
  }

  /* === Swiss Optical Precision (Depth Layers) === */
  .depth-layer {
    position: fixed; inset: 78px 40px 94px; z-index: 15;
    max-width: 1120px; margin: 0 auto;
    --mx: 50%; --my: 0%;
    background:
      radial-gradient(480px 260px at var(--mx) var(--my), rgba(var(--light-rgb), 0.065), transparent 72%),
      var(--sheet-bg);
    backdrop-filter: blur(44px) saturate(145%);
    -webkit-backdrop-filter: blur(44px) saturate(145%);
    border: 1px solid var(--hair);
    border-radius: 18px;
    padding: 40px 48px;
    overflow-y: auto;
    opacity: 0; pointer-events: none;
    transform: translateY(20px) scale(0.982);
    transition: opacity 0.42s cubic-bezier(.22,1,.36,1), transform 0.46s cubic-bezier(.22,1,.36,1);
    box-shadow: 0 36px 96px rgba(0, 0, 0, 0.52);
  }
  .depth-layer.active { opacity: 1; pointer-events: auto; transform: translateY(0) scale(1); }
  /* Cursor-tracking 1px machined sapphire specular top edge */
  .depth-layer::before {
    content: ""; position: absolute; top: 0; left: 0; right: 0; height: 1px; pointer-events: none;
    background: radial-gradient(280px 1px at var(--mx) 0%, rgba(255, 255, 255, 0.55), transparent 80%);
  }
  body[data-realm="ceramic"] .depth-layer::before {
    background: radial-gradient(280px 1px at var(--mx) 0%, rgba(180, 83, 9, 0.45), transparent 80%);
  }

  .layer-eyebrow {
    display: flex; justify-content: space-between; align-items: center;
    margin-bottom: 18px;
    font-size: 12px; color: var(--ink-3); letter-spacing: 0.08em;
  }
  .layer-eyebrow-r {
    display: flex; align-items: center; gap: 10px;
    font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 11.5px;
  }
  .pulse-dot {
    width: 5px; height: 5px; border-radius: 50%; background: var(--warm);
    box-shadow: 0 0 8px var(--warm); display: inline-block;
    animation: breath 3.8s ease-in-out infinite;
  }

  /* Monumental Swiss Agent Header */
  .agent-hero-list {
    display: flex; flex-direction: column; gap: 22px; margin-bottom: 34px;
  }
  .ag-monument { position: relative; }
  .ag-row-main {
    display: flex; justify-content: space-between; align-items: baseline; gap: 20px;
    margin-bottom: 14px;
  }
  .ag-title {
    font-size: clamp(32px, 4vw, 48px); font-weight: 260; letter-spacing: -0.025em;
    color: var(--ink); line-height: 1.05;
  }
  .ag-right {
    display: flex; align-items: baseline; gap: 22px;
  }
  .ag-sub-meta {
    font-family: ui-monospace, "SF Mono", Menlo, monospace;
    font-size: 12px; color: var(--ink-3); font-variant-numeric: tabular-nums;
  }
  .ag-total {
    font-size: clamp(30px, 3.8vw, 46px); font-weight: 200; letter-spacing: -0.03em;
    color: var(--ink-2); font-variant-numeric: tabular-nums; line-height: 1.05;
  }
  /* Living 1px optical scale hairline with gliding photon glint */
  .optical-rule {
    position: relative; height: 1px; background: var(--hair); overflow: hidden;
  }
  .optical-rule-fill {
    position: absolute; left: 0; top: 0; bottom: 0;
    background: linear-gradient(90deg, rgba(var(--light-rgb), 0.72), rgba(255, 255, 255, 0.35));
    transition: width 0.7s cubic-bezier(.22,1,.36,1);
  }
  .optical-rule::after {
    content: ""; position: absolute; top: 0; bottom: 0; width: 96px;
    background: linear-gradient(90deg, transparent, rgba(255, 255, 255, 0.85), transparent);
    animation: photonSweep 5.6s cubic-bezier(.4,0,.2,1) infinite;
    opacity: 0.75;
  }
  body[data-realm="ceramic"] .optical-rule::after {
    background: linear-gradient(90deg, transparent, rgba(180, 83, 9, 0.8), transparent);
  }
  @keyframes photonSweep {
    0% { transform: translateX(-120px); opacity: 0; }
    12% { opacity: 0.75; }
    55% { opacity: 0.75; }
    70%, 100% { transform: translateX(1120px); opacity: 0; }
  }

  /* Pure Swiss Typographic Table with Optical Depth-of-Field Hover */
  table.swiss-table { width: 100%; border-collapse: collapse; font-size: 13.5px; }
  .swiss-table th {
    padding: 0 10px 14px; text-align: right;
    font-size: 11.5px; font-weight: 400; color: var(--ink-3); letter-spacing: 0.06em;
    border-bottom: 1px solid var(--hair);
  }
  .swiss-table th:first-child, .swiss-table td:first-child { text-align: left; width: 34px; padding-left: 0; }
  .swiss-table th:nth-child(2), .swiss-table td:nth-child(2),
  .swiss-table th:nth-child(3), .swiss-table td:nth-child(3) { text-align: left; }
  .swiss-table th:last-child, .swiss-table td:last-child { padding-right: 0; }

  .swiss-table tbody tr.model-row {
    cursor: pointer;
    transition: opacity 0.28s ease, background 0.25s ease;
  }
  .swiss-table tbody:hover tr.model-row { opacity: 0.36; }
  .swiss-table tbody:hover tr.model-row:hover,
  .swiss-table tbody tr.model-row.expanded { opacity: 1; }

  .swiss-table td {
    padding: 18px 10px; text-align: right;
    border-bottom: 1px solid var(--hair);
    font-variant-numeric: tabular-nums;
    color: var(--ink-2);
    transition: color 0.25s ease, border-color 0.25s ease;
  }
  .swiss-table tbody tr.model-row:hover td,
  .swiss-table tbody tr.model-row.expanded td {
    color: var(--ink);
    border-bottom-color: var(--hair-hi);
  }
  .idx-col {
    font-family: ui-monospace, "SF Mono", Menlo, monospace;
    font-size: 11px; color: var(--ink-3) !important;
    position: relative;
  }
  .swiss-table tbody tr.model-row:hover .idx-col,
  .swiss-table tbody tr.model-row.expanded .idx-col {
    color: var(--warm) !important;
  }
  .mono { font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 13px; color: var(--ink); }
  .cost-col { color: var(--warm) !important; font-weight: 450; }

  /* Click-to-Inspect Inline Optical Slice */
  .slice-row { display: none; }
  .slice-row.open { display: table-row; }
  .slice-row td {
    padding: 0 0 18px 34px; border-bottom: 1px solid var(--hair);
    text-align: left !important;
  }
  .slice-inner {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 16px;
    padding-top: 12px; font-size: 12px; color: var(--ink-3);
  }
  .slice-metrics { display: flex; flex-wrap: wrap; gap: 22px; font-family: ui-monospace, "SF Mono", Menlo, monospace; }
  .slice-metrics b { color: var(--ink); font-weight: 450; }
  .slice-scale {
    width: 180px; height: 2px; background: var(--hair); display: flex; gap: 2px; overflow: hidden;
  }
  .slice-scale i { display: block; height: 100%; }

  /* Matching Swiss Hairline Tool Grid */
  .tool-list {
    display: grid; grid-template-columns: repeat(auto-fill, minmax(380px, 1fr));
    gap: 0 48px;
  }
  .tool-list:hover .tool-row { opacity: 0.42; }
  .tool-list:hover .tool-row:hover { opacity: 1; }
  .tool-row {
    padding: 20px 0; border-bottom: 1px solid var(--hair);
    overflow-wrap: anywhere; transition: opacity 0.25s ease, border-color 0.25s ease;
  }
  .tool-row:hover { border-bottom-color: var(--hair-hi); }
  .tool-top { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 6px; }
  .tool-name-wrap { display: flex; align-items: baseline; gap: 12px; }
  .tool-idx { font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 11px; color: var(--ink-3); }
  .tool-name { font-size: 15px; font-weight: 400; color: var(--ink); }
  .tool-state { font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 11.5px; color: var(--ink-3); }
  .tool-state.on { color: var(--warm); }
  .tool-desc { font-size: 12px; color: var(--ink-3); line-height: 1.55; padding-left: 25px; }
  .tool-cmd {
    display: inline-block; margin: 8px 0 0 25px;
    font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 11px;
    color: var(--ink-2); background: transparent;
    border: 1px solid var(--hair); border-radius: 6px; padding: 3px 9px;
    cursor: pointer; transition: all 0.2s ease;
  }
  .tool-cmd:hover { border-color: var(--hair-hi); color: var(--warm); }
  .web-companion {
    margin-top: 32px; padding-top: 24px; border-top: 1px solid var(--hair);
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-start; gap: 20px;
  }
  .wc-left { max-width: 680px; }
  .wc-title { font-size: 14px; font-weight: 450; color: var(--ink); margin-bottom: 8px; }
  .wc-desc { font-size: 12.5px; color: var(--ink-3); line-height: 1.65; }
  .wc-desc code {
    font-family: ui-monospace, "SF Mono", Menlo, monospace;
    color: var(--ink-2); font-size: 11.5px;
  }
  .wc-actions { display: flex; gap: 10px; align-items: center; }


  .lens-dock {
    position: fixed; bottom: 24px; left: 50%; transform: translateX(-50%);
    z-index: 30; display: inline-flex; align-items: center; gap: 4px;
    padding: 5px 6px; border-radius: 999px;
    background: var(--dock-bg);
    backdrop-filter: blur(28px) saturate(180%);
    -webkit-backdrop-filter: blur(28px) saturate(180%);
    border: 1px solid var(--hair);
    box-shadow: 0 20px 50px rgba(0, 0, 0, 0.38);
  }
  .lens-dock button {
    border: none; background: transparent; color: var(--ink-2);
    padding: 8px 18px; border-radius: 999px; font-size: 12.5px; font-weight: 500;
    cursor: pointer; transition: all 0.25s cubic-bezier(.22,1,.36,1);
    white-space: nowrap;
  }
  .lens-dock button:hover { color: var(--ink); }
  .lens-dock button.active { background: var(--pill-on); color: var(--pill-on-fg); }
  .dock-div { width: 1px; height: 16px; background: var(--hair); margin: 0 4px; }

  .toast {
    position: fixed; top: 76px; left: 50%; transform: translateX(-50%);
    z-index: 999; display: none;
    background: var(--dock-bg); backdrop-filter: blur(20px);
    border: 1px solid var(--hair-hi); color: var(--ink);
    padding: 8px 18px; border-radius: 999px; font-size: 12px;
  }

  .modal-bg {
    position: fixed; inset: 0; background: rgba(2, 3, 6, 0.8); backdrop-filter: blur(18px);
    display: none; align-items: center; justify-content: center; padding: 20px; z-index: 1000;
  }
  .modal-bg.open { display: flex; }
  .modal {
    background: var(--bg); border: 1px solid var(--hair-hi);
    border-radius: 24px; max-width: 820px; width: 100%; padding: 22px 24px;
  }
  .modal-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; }
  .modal-head h3 { margin: 0; font-size: 15px; font-weight: 500; }
  .modal canvas { width: 100%; height: auto; border-radius: 14px; border: 1px solid var(--hair); display: block; }
  .modal-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 14px; }
  .modal.narrow { max-width: 480px; }
  .q-tabs { display: flex; gap: 6px; margin-bottom: 18px; border-bottom: 1px solid var(--hair); padding-bottom: 12px; }
  .q-tab {
    border: none; background: transparent; color: var(--ink-3);
    padding: 5px 12px; border-radius: 999px; font-size: 12.5px; cursor: pointer; transition: all 0.2s;
  }
  .q-tab.active { background: var(--pill-on); color: var(--pill-on-fg); font-weight: 500; }
  .q-pane { display: none; }
  .q-pane.active { display: block; }
  .q-label { font-size: 12px; color: var(--ink-3); margin: 14px 0 8px; }
  .q-label:first-child { margin-top: 0; }
  .q-chips { display: flex; flex-wrap: wrap; gap: 8px; }
  .q-chip {
    border: 1px solid var(--hair); background: transparent; color: var(--ink-2);
    padding: 6px 12px; border-radius: 999px; font-size: 12px; cursor: pointer; transition: all 0.2s;
  }
  .q-chip:hover { border-color: var(--hair-hi); color: var(--ink); }
  .q-chip.active { border-color: var(--warm); color: var(--warm); background: rgba(var(--light-rgb), 0.1); }
  .paste-box {
    width: 100%; min-height: 116px; resize: vertical;
    border: 1px solid var(--hair); border-radius: 12px;
    background: transparent; color: var(--ink); padding: 11px 13px;
    font-size: 12.5px; line-height: 1.6; outline: none; font-family: inherit;
  }
  .paste-box:focus { border-color: var(--warm); }
  .paste-result {
    margin-top: 12px; padding: 12px 14px; border-radius: 10px;
    border: 1px solid var(--hair); display: flex; justify-content: space-between; align-items: center;
    font-size: 12px; color: var(--ink-2); font-variant-numeric: tabular-nums;
  }
  .paste-result strong { color: var(--warm); font-weight: 500; font-size: 14px; }
  .drop-zone {
    border: 1px dashed var(--hair-hi); border-radius: 14px; padding: 28px 20px;
    text-align: center; cursor: pointer; transition: all 0.2s; color: var(--ink-2);
    font-size: 13px; line-height: 1.7;
  }
  .drop-zone:hover, .drop-zone.drag { border-color: var(--warm); color: var(--ink); background: rgba(var(--light-rgb), 0.05); }
  .drop-sub { font-size: 11.5px; color: var(--ink-3); margin-top: 6px; }


  @media (max-width: 880px) {
    .whisper-top { padding: 18px 20px 10px; flex-wrap: wrap; gap: 10px; }
    .spatial-overview { padding: 100px 20px 90px; }
    .monument-stats { gap: 22px; }
    .depth-layer { inset: 86px 16px 86px; padding: 22px 18px; }
  }
</style>
</head>
<body data-realm="void">

<canvas id="singularityCanvas"></canvas>

<header class="whisper-top">
  <div class="brand">
    <span class="breath"></span>
    <span class="brand-title">AI 算力账本</span>
    <span class="brand-date" id="dateRange">仅本机读取 · 不上传对话</span>
  </div>
  <div class="top-actions">
    <div class="ghost-seg" id="realmSeg">
      <button data-realm="void" class="active">奇点</button>
      <button data-realm="ceramic">素陶</button>
      <button data-realm="amber">日冕</button>
    </div>
    <span class="sep-dot"></span>
    <div class="ghost-seg" id="rangeSeg">
      <button data-days="1" class="active">今天</button>
      <button data-days="7">7 天</button>
      <button data-days="30">30 天</button>
    </div>
    <span class="sep-dot"></span>
    <div class="ghost-seg" id="currSeg">
      <button data-curr="USD" class="active">$</button>
      <button data-curr="CNY">¥</button>
    </div>
    <span class="sep-dot"></span>
    <button class="link-btn" id="scanBtn">刷新</button>
    <button class="link-btn" id="importBtn">补录</button>
    <button class="link-btn" id="exportBtn">导出</button>
    <input type="file" id="csvFileInput" accept=".csv,text/csv" style="display:none;" />
  </div>
</header>

<main class="spatial-overview">
  <section class="monument-col">
    <div class="monument-main">
      <div class="kicker" id="heroKicker">今日算力总用量（TOKEN）</div>
      <div class="hero-num" id="kpiTotal">—</div>
      <div class="hero-caption">
        <span>新输入 <strong id="kpiIn">—</strong></span>
        <span>输出 <strong id="kpiOut">—</strong></span>
        <span>深度思考 <strong id="kpiReason">—</strong></span>
        <span>调用 <strong id="kpiCalls">—</strong> 次</span>
      </div>
    </div>

    <div class="monument-stats">
      <div class="float-stat">
        <div class="fs-k">折合 API 费用</div>
        <div class="fs-v warm" id="kpiCost">—</div>
        <div class="fs-sub">订阅不另扣费</div>
      </div>
      <div class="float-stat">
        <div class="fs-k">缓存复用比例</div>
        <div class="fs-v" id="kpiCache">—</div>
        <div class="fs-sub" id="kpiCacheTokens">省下重复算力</div>
      </div>
      <div class="float-stat">
        <div class="fs-k">30 天订阅回本</div>
        <div class="fs-v ok" id="roiMultiple">—x</div>
        <div class="fs-sub" id="roiShort">计算中</div>
      </div>
    </div>
  </section>

  <section class="scrub-hud">
    <div class="spark-wrap" id="sparkWrap" title="点击或滑动任意节点查看当日明细">
      <canvas id="sparkCanvas"></canvas>
    </div>
    <div class="scrub-meta">
      <div>
        <div class="scrub-tag" id="scrubLabel">近 14 天算力走势 · 点击任意圆点锁定查看</div>
        <div class="scrub-val" id="scrubVal">14 天累计 —</div>
      </div>
      <button class="unlock-btn" id="unlockDayBtn">返回 14 天总计</button>
    </div>
    <div class="roi-inline">
      <span>我的月费</span>
      <button class="roi-pill" data-sub="20">$20</button>
      <button class="roi-pill" data-sub="100">$100</button>
      <button class="roi-pill" data-sub="200">$200</button>
      <input type="number" id="subCostInput" min="1" step="10" value="200" />
    </div>
  </section>
</main>

<section class="depth-layer" id="layerModels">
  <div class="layer-eyebrow">
    <span>模型与工具明细</span>
    <div class="layer-eyebrow-r">
      <span class="pulse-dot"></span>
      <span id="layerModelsMeta">按折合费用排序</span>
    </div>
  </div>
  <div class="agent-hero-list" id="agentList"></div>
  <div style="overflow-x: auto;">
    <table class="swiss-table">
      <thead>
        <tr>
          <th>#</th>
          <th>模型</th>
          <th>所属平台</th>
          <th>调用次数</th>
          <th>新输入</th>
          <th>输出</th>
          <th>缓存复用</th>
          <th>深度思考</th>
          <th>总计</th>
          <th>折合费用</th>
        </tr>
      </thead>
      <tbody id="modelTable"></tbody>
    </table>
  </div>
</section>

<section class="depth-layer" id="layerTools">
  <div class="layer-eyebrow">
    <span>本机已支持的 AI 工具</span>
    <div class="layer-eyebrow-r">
      <span class="pulse-dot"></span>
      <span>仅读取本地统计数值 · 绝不上传对话</span>
    </div>
  </div>
  <div class="tool-list" id="adapterGrid"></div>
  <div class="web-companion">
    <div class="wc-left">
      <div class="wc-title">网页版聊天（Grok / DeepSeek / Gemini / ChatGPT / Claude）怎么算进来？</div>
      <div class="wc-desc">
        网页版聊天全存在云端，不会自动在电脑留记录。两种简单办法：
        ① <b>最省心（装一次以后全自动）</b>：在 Chrome / Edge 打开 <code>chrome://extensions</code>，开右上角「开发者模式」，把项目里的 <code>browser_extension</code> 文件夹拖进去，Grok、DeepSeek、Gemini、ChatGPT、Claude、Kimi、豆包、千问聊完自动入账；
        ② <b>不想装扩展</b>：点右侧「粘贴对话自动算」，复制对话贴进来，本地算完即丢。
      </div>
    </div>
    <div class="wc-actions">
      <button class="roi-pill" id="toolsImportBtn">粘贴对话自动算</button>
    </div>
  </div>
</section>

<nav class="lens-dock" id="lensDock">
  <button data-layer="overview" class="active">奇点总览</button>
  <button data-layer="models">模型明细</button>
  <button data-layer="tools">本机工具</button>
  <span class="dock-div"></span>
  <button id="shareBtn">生成晒图</button>
</nav>

<div class="modal-bg" id="shareModal">
  <div class="modal">
    <div class="modal-head">
      <h3>AI 算力账单卡片</h3>
      <button class="roi-pill" id="closeModalBtn">关闭</button>
    </div>
    <canvas id="shareCanvas" width="1200" height="675"></canvas>
    <div class="modal-actions">
      <button class="roi-pill active" id="downloadCardBtn">保存高清图片</button>
    </div>
  </div>
</div>

<div class="modal-bg" id="logModal">
  <div class="modal narrow">
    <div class="modal-head">
      <h3>补录云端对话</h3>
      <button class="roi-pill" id="closeLogBtn">关闭</button>
    </div>
    <div class="q-tabs">
      <button class="q-tab active" data-qtab="manual">粘贴对话自动算</button>
      <button class="q-tab" data-qtab="csv">拖入平台账单</button>
    </div>
    <div class="q-pane active" id="qPaneManual">
      <div class="q-label">1. 选择来源</div>
      <div class="q-chips" id="qAgentChips">
        <button class="q-chip active" data-agent="Gemini Web" data-model="gemini-2.5-pro" data-prov="google">Gemini</button>
        <button class="q-chip" data-agent="Grok Web" data-model="grok-3" data-prov="xai">Grok</button>
        <button class="q-chip" data-agent="DeepSeek Web" data-model="deepseek-r1" data-prov="deepseek">DeepSeek</button>
        <button class="q-chip" data-agent="ChatGPT Web" data-model="gpt-4o" data-prov="openai">ChatGPT</button>
        <button class="q-chip" data-agent="Claude Web" data-model="claude-sonnet-4" data-prov="anthropic">Claude</button>
        <button class="q-chip" data-agent="其他网页 AI" data-model="web-chat" data-prov="other">Kimi / 豆包 / 其他</button>
      </div>
      <div class="q-label">2. 直接把对话内容粘贴到这里（仅在本地算完即丢，不保存文字）</div>
      <textarea class="paste-box" id="pasteChatInput" placeholder="在网页或桌面 App 里全选复制一段对话（Cmd+A → Cmd+C），粘贴到这里，自动算出 Token 数..."></textarea>
      <div class="paste-result">
        <span>自动估算用量</span>
        <strong id="pasteEstText">0 Token</strong>
      </div>
      <div class="modal-actions" style="margin-top:16px;">
        <button class="roi-pill active" id="submitManualBtn" style="padding:8px 22px;">计入账本</button>
      </div>
    </div>
    <div class="q-pane" id="qPaneCsv">
      <div class="drop-zone" id="csvDropZone">
        把平台下载的账单文件（.csv）拖到这里，或点击选择文件
        <div class="drop-sub">适合在 Cursor / OpenAI / Anthropic / 阿里云百炼 后台点过「导出账单」的用户。</div>
      </div>
    </div>
  </div>
</div>

<div class="toast" id="toast"></div>

<script>
let currentRealm = localStorage.getItem('atl_realm_2046') || 'void';
let currentDays = 1;
let currentCurr = 'USD';
let currentLayer = 'overview';
let cnyRate = 7.25;
let lastState = { summary: null, summary30: null, agents: [], models: [] };
let trendData = [];
let hoverDayIdx = -1;
let lockedDayIdx = -1;
let pointerX = -1;
let pointerY = -1;
let smoothPX = 0;
let smoothPY = 0;
let singularityBoost = 0;
let liveTokens = [
  'function stream(tokens){return cache_hit(ctx)}',
  'const usage={input:41208,output:9840,cache:84%}',
  'await agent.dispatch("codex-cli",horizon_sync)',
  'model.infer({temperature:0.2,reasoning:true})',
  'yield ledger.fold(tokens_30d,api_equivalent)',
  'let roi=compute_value(cost_usd)/subscription;',
  'if(cache_read>0){saved_compute+=cache_read;}',
  'export async function parse_jsonl(local_dir)',
  'struct TokenEvent{model,in_tok,out_tok,cost}',
  'stream.pipe(event_horizon).accelerate(1.42)',
];

const singularityCanvas = document.getElementById('singularityCanvas');
const sparkCanvas = document.getElementById('sparkCanvas');
const sparkWrap = document.getElementById('sparkWrap');
const unlockDayBtn = document.getElementById('unlockDayBtn');
const subInput = document.getElementById('subCostInput');
subInput.value = localStorage.getItem('atl_sub_usd') || '200';

// Deterministic stars, rows & accretion filaments shared by live view & share card
const STARS = Array.from({ length: 130 }, (_, i) => {
  const s1 = Math.sin(i * 12.9898) * 43758.5453;
  const s2 = Math.sin(i * 78.233) * 43758.5453;
  const s3 = Math.sin(i * 39.425) * 43758.5453;
  return {
    x: s1 - Math.floor(s1),
    y: s2 - Math.floor(s2),
    r: 0.4 + (s3 - Math.floor(s3)) * 1.05,
    a: 0.1 + ((i * 17) % 100) / 180,
    phase: (i * 0.73) % (Math.PI * 2),
  };
});

const NUM_ROWS = 24;
const STREAM_ROWS = Array.from({ length: NUM_ROWS }, (_, i) => {
  const v = (i / (NUM_ROWS - 1)) * 2 - 1;
  return {
    v,
    offset: (i * 0.217) % 1,
    speed: 0.032 + (1 - Math.abs(v)) * 0.024 + ((i * 7) % 5) * 0.0025,
    seed: i,
  };
});

const FILAMENTS = Array.from({ length: 34 }, (_, i) => ({
  angle: (i / 34) * Math.PI * 2,
  span: 0.34 + ((i * 19) % 10) * 0.075,
  radiusMult: 0.97 + ((i * 13) % 100) / 260,
  speed: 0.14 + ((i * 7) % 10) * 0.022,
  warmth: ((i * 29) % 100) / 100,
  width: 0.55 + ((i * 11) % 10) * 0.11,
}));

function cssVar(name) {
  return getComputedStyle(document.body).getPropertyValue(name).trim();
}

function fmtNum(n) {
  n = Number(n || 0);
  if (n >= 1e9) return (n / 1e9).toFixed(2) + 'B';
  if (n >= 1e6) return (n / 1e6).toFixed(2) + 'M';
  if (n >= 1e3) return (n / 1e3).toFixed(1) + 'K';
  return String(Math.round(n));
}

function fmtCost(usd) {
  const val = currentCurr === 'CNY' ? Number(usd || 0) * cnyRate : Number(usd || 0);
  const sym = currentCurr === 'CNY' ? '¥' : '$';
  if (val > 0 && val < 0.01) return '<' + sym + '0.01';
  return sym + val.toFixed(2);
}

function fmtShare(part, total, count) {
  if (!part || !total) return '0%';
  const pct = (part / total) * 100;
  if (pct < 0.1) return '<0.1%';
  if (count > 1 && pct >= 99.95) return '99.9%';
  return pct.toFixed(1) + '%';
}

function showToast(msg) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.style.display = 'block';
  setTimeout(() => { el.style.display = 'none'; }, 2400);
}

function getTitleBadge(totalTokens, days) {
  const dailyAvg = totalTokens / Math.max(1, days);
  if (dailyAvg >= 200e6) return '重度算力大户';
  if (dailyAvg >= 50e6) return '高频 AI 玩家';
  if (dailyAvg >= 5e6) return 'AI 效率达人';
  return 'AI 轻度用户';
}

function rebuildLiveCodePool() {
  const pool = [];
  const models = lastState.models || [];
  const agents = lastState.agents || [];
  const s = lastState.summary;
  if (s) {
    pool.push(`ledger.total({tokens:"${fmtNum(s.total_tokens)}",calls:${s.event_count},cache:"${s.cache_hit_rate}%"})`);
    pool.push(`compute.value({api_usd:${Number(s.cost_usd || 0).toFixed(2)},in:"${fmtNum(s.input_tokens)}",out:"${fmtNum(s.output_tokens)}"})`);
  }
  models.slice(0, 8).forEach(m => {
    pool.push(`infer("${m.model}",{calls:${m.calls},tok:"${fmtNum(m.total_tokens)}",usd:${Number(m.cost_usd || 0).toFixed(2)}})`);
  });
  agents.slice(0, 6).forEach(a => {
    pool.push(`agent.trace("${a.agent}",{tokens:"${fmtNum(a.total_tokens)}",cost:${Number(a.cost_usd || 0).toFixed(2)}})`);
  });
  pool.push('async function bend_spacetime(stream,horizon){return stream.map(t=>t*g)}');
  pool.push('while(gravity>0){tokens.shift();accretion.emit(plasma_flux);}');
  pool.push('const event_horizon=new Singularity({tilt:-0.32,cache_reuse:true});');
  pool.push('for(const chunk of local_jsonl){aggregate(chunk.usage);}');
  liveTokens = pool;
}

// Shared parametric funnel mapping for both live canvas & share card
function funnelPoint(u, v, cx, cy, rx, ry, tilt, rightSpan, spreadH) {
  const cosT = Math.cos(tilt);
  const sinT = Math.sin(tilt);
  const pinchY = v * ry * (1.04 + Math.pow(u, 1.52) * (spreadH / Math.max(36, ry)));
  const gravCurveX = Math.pow(u, 1.26) * rightSpan - (1 - u) * v * v * rx * 0.38;
  const lx = rx * 0.72 + gravCurveX;
  const ly = pinchY - Math.pow(u, 1.12) * v * 22;
  return {
    x: cx + lx * cosT - ly * sinT * 0.46,
    y: cy + lx * sinT * 0.32 + ly * cosT,
  };
}

// Shared renderer: subtle & refined in live mode, crisp poster-grade flow in share card
function drawSingularityField(ctx, W, H, dpr, timeVal, opts) {
  const isLight = currentRealm === 'ceramic';
  const isAmber = currentRealm === 'amber';
  const cx = opts.cx;
  const cy = opts.cy;
  const baseR = opts.baseR;
  const rx = baseR * 0.86;
  const ry = baseR * 1.1;
  const tilt = opts.tilt;
  const rightSpan = opts.rightSpan;
  const spreadH = opts.spreadH;
  const px = opts.px || 0;
  const py = opts.py || 0;
  const intensityMul = opts.intensityMul || 1.0; // subtle < 1 for live, slightly richer for share card
  const boost = opts.boost || 0;

  // 1. Quiet deep-space micro-stars
  for (let i = 0; i < STARS.length; i++) {
    const st = STARS[i];
    const sx = st.x * W + px * -8 * st.r;
    const sy = st.y * H + py * -6 * st.r;
    const dx = (sx - cx) / (rx * 1.18);
    const dy = (sy - cy) / (ry * 1.18);
    if (dx * dx + dy * dy < 1.0) continue;
    const twinkle = 0.7 + 0.3 * Math.sin(timeVal * 1.2 + st.phase);
    ctx.fillStyle = isLight
      ? `rgba(24, 28, 36, ${(st.a * 0.16 * twinkle).toFixed(3)})`
      : `rgba(210, 224, 242, ${(st.a * 0.55 * twinkle).toFixed(3)})`;
    ctx.beginPath();
    ctx.arc(sx, sy, st.r, 0, Math.PI * 2);
    ctx.fill();
  }

  // 2. Understated atmospheric ionization halo & sweeping shear wings
  ctx.save();
  if (!isLight) ctx.globalCompositeOperation = 'lighter';

  const outerHalo = ctx.createRadialGradient(cx, cy, baseR * 0.78, cx, cy, baseR * 3.1);
  if (isLight) {
    outerHalo.addColorStop(0, `rgba(180, 90, 20, ${(0.16 * intensityMul).toFixed(3)})`);
    outerHalo.addColorStop(0.4, `rgba(30, 82, 130, ${(0.06 * intensityMul).toFixed(3)})`);
    outerHalo.addColorStop(1, 'rgba(241, 239, 233, 0)');
  } else if (isAmber) {
    outerHalo.addColorStop(0, `rgba(255, 162, 56, ${(0.22 * intensityMul).toFixed(3)})`);
    outerHalo.addColorStop(0.35, `rgba(210, 88, 22, ${(0.09 * intensityMul).toFixed(3)})`);
    outerHalo.addColorStop(1, 'rgba(0, 0, 0, 0)');
  } else {
    outerHalo.addColorStop(0, `rgba(255, 152, 62, ${(0.22 * intensityMul).toFixed(3)})`);
    outerHalo.addColorStop(0.3, `rgba(82, 168, 228, ${(0.095 * intensityMul).toFixed(3)})`);
    outerHalo.addColorStop(0.65, `rgba(42, 92, 148, ${(0.03 * intensityMul).toFixed(3)})`);
    outerHalo.addColorStop(1, 'rgba(0, 0, 0, 0)');
  }
  ctx.fillStyle = outerHalo;
  ctx.beginPath();
  ctx.arc(cx, cy, baseR * 3.1, 0, Math.PI * 2);
  ctx.fill();

  for (let side = -1; side <= 1; side += 2) {
    const wingGrad = ctx.createLinearGradient(
      cx - rx * 0.5, cy + side * ry * 0.9,
      cx + rightSpan * 0.55, cy + side * H * 0.34
    );
    if (isLight) {
      wingGrad.addColorStop(0, `rgba(180, 88, 18, ${(0.22 * intensityMul).toFixed(3)})`);
      wingGrad.addColorStop(0.45, `rgba(40, 88, 136, ${(0.08 * intensityMul).toFixed(3)})`);
      wingGrad.addColorStop(1, 'rgba(0, 0, 0, 0)');
    } else {
      wingGrad.addColorStop(0, `rgba(255, 174, 84, ${(0.3 * intensityMul).toFixed(3)})`);
      wingGrad.addColorStop(0.3, isAmber ? `rgba(235, 118, 34, ${(0.12 * intensityMul).toFixed(3)})` : `rgba(96, 178, 232, ${(0.11 * intensityMul).toFixed(3)})`);
      wingGrad.addColorStop(1, 'rgba(0, 0, 0, 0)');
    }
    ctx.strokeStyle = wingGrad;
    for (let k = 0; k < 4; k++) {
      ctx.lineWidth = (2.0 - k * 0.38);
      ctx.beginPath();
      const p0 = funnelPoint(0.01, side * (0.86 + k * 0.045), cx, cy, rx, ry, tilt, rightSpan, spreadH);
      const p1 = funnelPoint(0.2, side * (0.83 + k * 0.048), cx, cy, rx, ry, tilt, rightSpan, spreadH);
      const p2 = funnelPoint(0.62, side * (0.88 + k * 0.04), cx, cy, rx, ry, tilt, rightSpan, spreadH);
      ctx.moveTo(p0.x, p0.y);
      ctx.quadraticCurveTo(p1.x, p1.y, p2.x, p2.y);
      ctx.stroke();
    }
  }
  ctx.restore();

  // 3. Curved 3D Perspective Code & Token Funnel (restrained, laminar flow)
  ctx.textBaseline = 'middle';
  ctx.textAlign = 'left';
  const SEGMENTS = opts.segments || 12;
  const fontPx = opts.fontPx || 11.5;

  for (let r = 0; r < NUM_ROWS; r++) {
    const row = STREAM_ROWS[r];
    const v = row.v;
    const edgeFade = 1 - Math.pow(Math.abs(v), 2.2) * 0.58;
    const str = liveTokens[row.seed % liveTokens.length];
    const len = str.length;
    const scroll = (timeVal * row.speed + row.offset) % 1;

    // Fine luminous gravitational streamline
    ctx.beginPath();
    for (let s = 0; s <= 14; s++) {
      const u = s / 14;
      const pt = funnelPoint(u, v, cx, cy, rx, ry, tilt, rightSpan, spreadH);
      if (s === 0) ctx.moveTo(pt.x, pt.y); else ctx.lineTo(pt.x, pt.y);
    }
    const lineGrad = ctx.createLinearGradient(cx, cy, cx + rightSpan, cy);
    if (isLight) {
      lineGrad.addColorStop(0, `rgba(180, 88, 18, ${(0.18 * edgeFade * intensityMul).toFixed(3)})`);
      lineGrad.addColorStop(0.4, `rgba(38, 52, 68, ${(0.06 * edgeFade * intensityMul).toFixed(3)})`);
      lineGrad.addColorStop(1, 'rgba(38, 52, 68, 0.01)');
    } else {
      lineGrad.addColorStop(0, `rgba(255, 178, 92, ${(0.2 * edgeFade * intensityMul).toFixed(3)})`);
      lineGrad.addColorStop(0.32, isAmber ? `rgba(235, 130, 50, ${(0.08 * edgeFade * intensityMul).toFixed(3)})` : `rgba(130, 195, 240, ${(0.09 * edgeFade * intensityMul).toFixed(3)})`);
      lineGrad.addColorStop(1, 'rgba(180, 210, 240, 0.015)');
    }
    ctx.strokeStyle = lineGrad;
    ctx.lineWidth = r % 3 === 0 ? 0.9 : 0.5;
    ctx.stroke();

    for (let s = 0; s < SEGMENTS; s++) {
      const raw = ((s / SEGMENTS) - scroll + 2) % 1;
      const u = Math.pow(raw, 1.46);
      if (u < 0.03 || u > 0.995) continue;

      const pA = funnelPoint(u, v, cx, cy, rx, ry, tilt, rightSpan, spreadH);
      const pB = funnelPoint(Math.min(1, u + 0.024), v, cx, cy, rx, ry, tilt, rightSpan, spreadH);
      const angle = Math.atan2(pB.y - pA.y, pB.x - pA.x);

      const scaleX = 0.34 + Math.pow(u, 0.72) * 1.04;
      const scaleY = 0.24 + Math.pow(u, 0.92) * 0.96;
      const heat = Math.max(0, 1 - u / 0.32);
      const alpha = Math.min(0.86, (0.16 + Math.pow(u, 0.55) * 0.52) * edgeFade * intensityMul * (u < 0.08 ? u / 0.08 : 1));

      let color;
      if (isLight) {
        color = heat > 0.35
          ? `rgba(180, 84, 18, ${(alpha * 0.95).toFixed(3)})`
          : `rgba(24, 28, 36, ${(alpha * 0.75).toFixed(3)})`;
      } else if (isAmber) {
        const g = Math.round(184 + heat * 60);
        const b = Math.round(126 + heat * 88);
        color = `rgba(255, ${g}, ${b}, ${alpha.toFixed(3)})`;
      } else {
        if (heat > 0.42) {
          const g = Math.round(168 + heat * 78);
          const b = Math.round(82 + heat * 125);
          color = `rgba(255, ${g}, ${b}, ${(alpha * 1.15).toFixed(3)})`;
        } else if (heat > 0.12) {
          color = `rgba(148, 206, 246, ${(alpha * 0.98).toFixed(3)})`;
        } else {
          color = `rgba(212, 224, 240, ${(alpha * 0.88).toFixed(3)})`;
        }
      }

      const chunkStart = (s * 4 + row.seed * 3) % len;
      const chunk = (str + '  ' + str).slice(chunkStart, chunkStart + 6);

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.translate(pA.x, pA.y);
      ctx.rotate(angle);
      ctx.scale(scaleX, scaleY);
      ctx.font = `500 ${fontPx}px ui-monospace, "SF Mono", Menlo, monospace`;
      ctx.fillStyle = color;
      ctx.fillText(chunk, 0, 0);
    }
  }

  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  // 4. Event Horizon Core & Refined Gargantua Accretion Rim
  ctx.save();
  ctx.translate(cx, cy);
  ctx.rotate(tilt);

  ctx.fillStyle = isLight ? '#0c0d10' : '#010102';
  ctx.beginPath();
  ctx.ellipse(0, 0, rx, ry, 0, 0, Math.PI * 2);
  ctx.fill();

  if (!isLight) ctx.globalCompositeOperation = 'lighter';

  for (let i = 0; i < FILAMENTS.length; i++) {
    const f = FILAMENTS[i];
    const a0 = f.angle + timeVal * f.speed;
    const a1 = a0 + f.span;
    const rMult = f.radiusMult + Math.sin(timeVal * 1.6 + i) * 0.012;
    const flare = 0.5 + 0.5 * Math.cos(a0 - 2.35);
    const intensity = (0.3 + flare * 0.65) * (1 + boost * 0.35) * intensityMul;

    ctx.beginPath();
    ctx.ellipse(0, 0, rx * rMult, ry * rMult, 0, a0, a1);
    if (isLight) {
      ctx.strokeStyle = f.warmth > 0.35
        ? `rgba(190, 92, 18, ${(0.48 * intensity).toFixed(3)})`
        : `rgba(38, 92, 146, ${(0.32 * intensity).toFixed(3)})`;
    } else if (f.warmth > 0.28 || isAmber) {
      const g = Math.round(134 + flare * 110);
      const b = Math.round(38 + flare * 145);
      ctx.strokeStyle = `rgba(255, ${g}, ${b}, ${(0.58 * intensity).toFixed(3)})`;
    } else {
      ctx.strokeStyle = `rgba(128, 205, 255, ${(0.36 * intensity).toFixed(3)})`;
    }
    ctx.lineWidth = f.width * (0.85 + flare * 0.75);
    ctx.stroke();
  }

  // Razor-sharp inner photon ring
  const ringGrad = ctx.createLinearGradient(-rx, ry, rx, -ry);
  if (isLight) {
    ringGrad.addColorStop(0, 'rgba(205, 108, 12, 0.92)');
    ringGrad.addColorStop(0.5, 'rgba(165, 76, 12, 0.66)');
    ringGrad.addColorStop(1, 'rgba(30, 64, 110, 0.58)');
  } else {
    ringGrad.addColorStop(0, 'rgba(255, 242, 214, 0.92)');
    ringGrad.addColorStop(0.3, 'rgba(255, 158, 62, 0.84)');
    ringGrad.addColorStop(0.7, isAmber ? 'rgba(235, 112, 28, 0.68)' : 'rgba(122, 200, 250, 0.62)');
    ringGrad.addColorStop(1, 'rgba(255, 192, 108, 0.78)');
  }
  ctx.strokeStyle = ringGrad;
  ctx.lineWidth = 1.9;
  ctx.beginPath();
  ctx.ellipse(0, 0, rx * 1.01, ry * 1.01, 0, 0, Math.PI * 2);
  ctx.stroke();

  // Controlled relativistic hotspot on lower-left lip
  const hotX = -rx * 0.75;
  const hotY = ry * 0.65;
  const hotR = baseR * (0.56 + boost * 0.18);
  const hotGlow = ctx.createRadialGradient(hotX, hotY, 1, hotX, hotY, hotR);
  hotGlow.addColorStop(0, isLight ? `rgba(255, 232, 180, ${(0.62 * intensityMul).toFixed(3)})` : `rgba(255, 248, 230, ${(0.82 * intensityMul).toFixed(3)})`);
  hotGlow.addColorStop(0.26, `rgba(255, 165, 66, ${(0.42 * intensityMul).toFixed(3)})`);
  hotGlow.addColorStop(0.62, `rgba(255, 108, 28, ${(0.1 * intensityMul).toFixed(3)})`);
  hotGlow.addColorStop(1, 'rgba(0, 0, 0, 0)');
  ctx.fillStyle = hotGlow;
  ctx.beginPath();
  ctx.arc(hotX, hotY, hotR, 0, Math.PI * 2);
  ctx.fill();

  // Crisp black shadow core
  ctx.globalCompositeOperation = 'source-over';
  ctx.fillStyle = isLight ? '#0a0b0e' : '#010102';
  ctx.beginPath();
  ctx.ellipse(0, 0, rx * 0.968, ry * 0.968, 0, 0, Math.PI * 2);
  ctx.fill();

  ctx.restore();
}

// === Interactive Clickable 14-Day Sparkline ===
function getActiveDayIdx() {
  return hoverDayIdx >= 0 ? hoverDayIdx : lockedDayIdx;
}

function updateScrubReadout() {
  const idx = getActiveDayIdx();
  unlockDayBtn.classList.toggle('show', lockedDayIdx >= 0);
  if (idx >= 0 && trendData[idx]) {
    const d = trendData[idx];
    const maxV = Math.max(1, ...trendData.map(x => x.total_tokens));
    singularityBoost = (d.total_tokens / maxV) * 0.45;
    const tagSuffix = lockedDayIdx === idx ? '已锁定 · 点击节点可切换' : '当日算力切片 · 点击锁定';
    document.getElementById('scrubLabel').textContent = `${d.date} · ${tagSuffix}`;
    document.getElementById('scrubVal').textContent =
      `${fmtNum(d.total_tokens)} Token  ·  折合 ${fmtCost(d.cost_usd)}  (输入 ${fmtNum(d.input_tokens)} / 缓存 ${fmtNum(d.cache_read_tokens)})`;
  } else {
    singularityBoost = 0;
    const sum14 = trendData.reduce((a, b) => a + b.total_tokens, 0);
    document.getElementById('scrubLabel').textContent = '近 14 天算力走势 · 点击或滑动圆点查看每日明细';
    document.getElementById('scrubVal').textContent = `14 天累计 ${fmtNum(sum14)} Token`;
  }
}

function drawSparkline() {
  const rect = sparkWrap.getBoundingClientRect();
  if (!rect.width || !rect.height) return;
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  sparkCanvas.width = rect.width * dpr;
  sparkCanvas.height = rect.height * dpr;
  const ctx = sparkCanvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, rect.width, rect.height);

  if (!trendData.length) return;
  const isLight = currentRealm === 'ceramic';
  const padX = 12;
  const padTop = 22;
  const padBottom = 18;
  const spanW = Math.max(20, rect.width - padX * 2);
  const spanH = Math.max(12, rect.height - padTop - padBottom);
  const maxV = Math.max(1, ...trendData.map(d => d.total_tokens));
  const activeIdx = getActiveDayIdx();

  // Baseline hairline
  ctx.strokeStyle = isLight ? 'rgba(18,19,22,0.1)' : 'rgba(255,255,255,0.08)';
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(padX, padTop + spanH);
  ctx.lineTo(padX + spanW, padTop + spanH);
  ctx.stroke();

  // Area soft gradient under curve
  ctx.beginPath();
  trendData.forEach((d, i) => {
    const x = padX + (i / Math.max(1, trendData.length - 1)) * spanW;
    const y = padTop + spanH - (d.total_tokens / maxV) * spanH;
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  });
  ctx.lineTo(padX + spanW, padTop + spanH);
  ctx.lineTo(padX, padTop + spanH);
  ctx.closePath();
  const areaG = ctx.createLinearGradient(0, padTop, 0, padTop + spanH);
  areaG.addColorStop(0, isLight ? 'rgba(180,83,9,0.18)' : 'rgba(255,178,96,0.2)');
  areaG.addColorStop(1, 'rgba(0,0,0,0)');
  ctx.fillStyle = areaG;
  ctx.fill();

  // Main curve
  ctx.beginPath();
  trendData.forEach((d, i) => {
    const x = padX + (i / Math.max(1, trendData.length - 1)) * spanW;
    const y = padTop + spanH - (d.total_tokens / maxV) * spanH;
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  });
  ctx.strokeStyle = isLight ? 'rgba(180,83,9,0.82)' : 'rgba(255,182,98,0.82)';
  ctx.lineWidth = 1.5;
  ctx.stroke();

  // Nodes & date tooltip
  ctx.font = '10px ui-monospace, "SF Mono", Menlo, monospace';
  ctx.textAlign = 'center';
  trendData.forEach((d, i) => {
    const x = padX + (i / Math.max(1, trendData.length - 1)) * spanW;
    const y = padTop + spanH - (d.total_tokens / maxV) * spanH;
    const isAct = i === activeIdx;
    if (isAct) {
      // Vertical hairline
      ctx.strokeStyle = isLight ? 'rgba(18,19,22,0.22)' : 'rgba(255,255,255,0.26)';
      ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(x, padTop - 4); ctx.lineTo(x, padTop + spanH); ctx.stroke();

      // Outer ring + solid center
      ctx.strokeStyle = isLight ? 'rgba(180,83,9,0.5)' : 'rgba(255,196,120,0.55)';
      ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.arc(x, y, 7.5, 0, Math.PI * 2); ctx.stroke();

      ctx.fillStyle = cssVar('--ink');
      ctx.beginPath(); ctx.arc(x, y, 3.8, 0, Math.PI * 2); ctx.fill();

      // Date micro-label above active node
      ctx.fillStyle = cssVar('--ink');
      const clampedX = Math.max(24, Math.min(rect.width - 24, x));
      ctx.fillText(d.date.slice(5), clampedX, 11);
    } else if (d.total_tokens > 0) {
      ctx.fillStyle = isLight ? 'rgba(180,83,9,0.58)' : 'rgba(255,196,126,0.58)';
      ctx.beginPath(); ctx.arc(x, y, 2.3, 0, Math.PI * 2); ctx.fill();
    } else {
      ctx.fillStyle = isLight ? 'rgba(18,19,22,0.2)' : 'rgba(255,255,255,0.2)';
      ctx.beginPath(); ctx.arc(x, y, 1.6, 0, Math.PI * 2); ctx.fill();
    }
  });
}

function getSparkIndexFromEvent(e) {
  if (!trendData.length) return -1;
  const rect = sparkWrap.getBoundingClientRect();
  const padX = 12;
  const spanW = Math.max(20, rect.width - padX * 2);
  const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left - padX) / spanW));
  return Math.round(ratio * (trendData.length - 1));
}

sparkWrap.addEventListener('mousemove', e => {
  const idx = getSparkIndexFromEvent(e);
  if (idx !== hoverDayIdx) {
    hoverDayIdx = idx;
    updateScrubReadout();
    drawSparkline();
  }
});

sparkWrap.addEventListener('mouseleave', () => {
  hoverDayIdx = -1;
  updateScrubReadout();
  drawSparkline();
});

sparkWrap.addEventListener('click', e => {
  const idx = getSparkIndexFromEvent(e);
  if (idx < 0) return;
  lockedDayIdx = (lockedDayIdx === idx) ? -1 : idx;
  updateScrubReadout();
  drawSparkline();
});

unlockDayBtn.addEventListener('click', () => {
  lockedDayIdx = -1;
  hoverDayIdx = -1;
  updateScrubReadout();
  drawSparkline();
});

(function initSingularityLoop() {
  const ctx = singularityCanvas.getContext('2d');
  let W = 0, H = 0, dpr = Math.min(2, window.devicePixelRatio || 1);
  let t = 0;

  function resize() {
    W = window.innerWidth;
    H = window.innerHeight;
    singularityCanvas.width = W * dpr;
    singularityCanvas.height = H * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    drawSparkline();
  }
  resize();
  window.addEventListener('resize', resize);

  window.addEventListener('mousemove', e => {
    if (currentLayer !== 'overview') return;
    pointerX = e.clientX;
    pointerY = e.clientY;
  });

  window.addEventListener('mouseleave', () => {
    pointerX = -1;
    pointerY = -1;
  });

  function render() {
    t += 0.0085 + singularityBoost * 0.006;
    const targetPX = pointerX >= 0 ? (pointerX / Math.max(1, W) - 0.5) : 0;
    const targetPY = pointerY >= 0 ? (pointerY / Math.max(1, H) - 0.5) : 0;
    smoothPX += (targetPX - smoothPX) * 0.05;
    smoothPY += (targetPY - smoothPY) * 0.05;

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);

    // Restrained, poised proportions pushed cleanly to the right
    const cx = W * (W < 880 ? 0.68 : 0.64) + smoothPX * -14;
    const cy = H * 0.48 + smoothPY * -10;
    const baseR = Math.min(W, H) * (W < 880 ? 0.088 : 0.098);

    drawSingularityField(ctx, W, H, dpr, t, {
      cx, cy, baseR,
      tilt: -0.32 + smoothPY * 0.05,
      rightSpan: Math.max(240, W - cx + 90),
      spreadH: H * 0.68,
      px: smoothPX,
      py: smoothPY,
      intensityMul: 0.82,
      boost: singularityBoost,
      segments: 12,
      fontPx: 11.2,
    });

    requestAnimationFrame(render);
  }
  render();
})();

function applyRealm(realm) {
  currentRealm = realm;
  document.body.setAttribute('data-realm', realm);
  localStorage.setItem('atl_realm_2046', realm);
  document.querySelectorAll('#realmSeg button').forEach(b => {
    b.classList.toggle('active', b.dataset.realm === realm);
  });
  drawSparkline();
}

function switchLayer(layer) {
  currentLayer = layer;
  document.body.classList.toggle('layer-open', layer !== 'overview');
  document.getElementById('layerModels').classList.toggle('active', layer === 'models');
  document.getElementById('layerTools').classList.toggle('active', layer === 'tools');
  document.querySelectorAll('#lensDock button[data-layer]').forEach(b => {
    b.classList.toggle('active', b.dataset.layer === layer);
  });
}

function updateRoi() {
  const s30 = lastState.summary30;
  if (!s30) return;
  const subUsd = Math.max(1, Number(subInput.value) || 200);
  localStorage.setItem('atl_sub_usd', String(subUsd));
  document.querySelectorAll('.roi-pill[data-sub]').forEach(c => {
    c.classList.toggle('active', Number(c.dataset.sub) === subUsd);
  });
  const val30 = Number(s30.cost_usd || 0);
  const mult = val30 / subUsd;
  document.getElementById('roiMultiple').textContent = mult.toFixed(2) + 'x';
  document.getElementById('roiShort').textContent =
    mult >= 1 ? `已赚回 · 折合 ${fmtCost(val30)}` : `折合 ${fmtCost(val30)}`;
}

async function loadAll() {
  try {
    const [summary, summary30, agents, models, trend, adapters] = await Promise.all([
      fetch(`/api/summary?days=${currentDays}`).then(r => r.json()),
      fetch('/api/summary?days=30').then(r => r.json()),
      fetch(`/api/agents?days=${currentDays}`).then(r => r.json()),
      fetch(`/api/models?days=${currentDays}`).then(r => r.json()),
      fetch('/api/trend?days=14').then(r => r.json()),
      fetch('/api/adapters').then(r => r.json()),
    ]);

    lastState = { summary, summary30, agents, models };
    trendData = trend;
    cnyRate = summary.cny_rate || 7.25;
    rebuildLiveCodePool();

    const periodTitle = currentDays === 1 ? '今日算力总用量（TOKEN）' : `近 ${currentDays} 天算力总用量（TOKEN）`;
    document.getElementById('heroKicker').textContent = periodTitle;
    document.getElementById('dateRange').textContent =
      `${summary.start_date}${summary.start_date !== summary.end_date ? ' 至 ' + summary.end_date : ''} · 仅本机读取`;
    document.getElementById('kpiTotal').textContent = fmtNum(summary.total_tokens);
    document.getElementById('kpiIn').textContent = fmtNum(summary.input_tokens);
    document.getElementById('kpiOut').textContent = fmtNum(summary.output_tokens);
    document.getElementById('kpiReason').textContent = fmtNum(summary.reasoning_tokens);
    document.getElementById('kpiCalls').textContent = String(summary.event_count);
    document.getElementById('kpiCost').textContent = fmtCost(summary.cost_usd);
    document.getElementById('kpiCache').textContent = `${summary.cache_hit_rate}%`;
    document.getElementById('kpiCacheTokens').textContent = `直接复用 ${fmtNum(summary.cache_read_tokens)}`;

    updateRoi();
    updateScrubReadout();
    drawSparkline();

    // Monumental Swiss Agent Header + Living 1px Optical Hairline
    const agEl = document.getElementById('agentList');
    if (!agents.length) {
      agEl.innerHTML = '<div style="color:var(--ink-3);font-size:13px;padding:12px 0;">当前时间段暂无工具记录，可切换「7 天」或「30 天」。</div>';
    } else {
      const totalA = agents.reduce((a, b) => a + b.total_tokens, 0) || 1;
      const nonZeroCount = agents.filter(a => a.total_tokens > 0).length;
      agEl.innerHTML = agents.map(a => {
        const shareLabel = fmtShare(a.total_tokens, totalA, nonZeroCount);
        const barW = a.total_tokens > 0 ? Math.max(1.2, (a.total_tokens / totalA) * 100).toFixed(2) : '0';
        return `<div class="ag-monument">
          <div class="ag-row-main">
            <span class="ag-title">${a.agent}</span>
            <div class="ag-right">
              <span class="ag-sub-meta">${shareLabel} · ${fmtCost(a.cost_usd)}</span>
              <span class="ag-total">${fmtNum(a.total_tokens)}</span>
            </div>
          </div>
          <div class="optical-rule"><div class="optical-rule-fill" style="width:${barW}%"></div></div>
        </div>`;
      }).join('');
    }

    document.getElementById('layerModelsMeta').textContent =
      `${summary.active_agents} 个活跃工具 · ${summary.active_models} 个模型 · 点击任意行查看切片`;

    // Pure Swiss Typographic Table + Click-to-Inspect Optical Slice
    const tbody = document.getElementById('modelTable');
    if (!models.length) {
      tbody.innerHTML = '<tr><td colspan="10" style="text-align:center;color:var(--ink-3);padding:32px 0;border:none;">暂无模型记录</td></tr>';
    } else {
      tbody.innerHTML = models.map((m, idx) => {
        const num = String(idx + 1).padStart(2, '0');
        const totM = Math.max(1, Number(m.total_tokens || 0));
        const avgPerCall = totM / Math.max(1, Number(m.calls || 1));
        const cachePct = ((Number(m.cache_read_tokens || 0) / totM) * 100).toFixed(1);
        const inPct = ((Number(m.input_tokens || 0) / totM) * 100).toFixed(1);
        const outPct = ((Number(m.output_tokens || 0) / totM) * 100).toFixed(1);
        const delBtn = m.has_manual
          ? `<button class="roi-pill del-manual-btn" data-model="${m.model}" style="padding:3px 10px;font-size:11px;">删除补录</button>`
          : '';
        return `<tr class="model-row" data-slice="slice-${idx}">
          <td class="idx-col">${num}</td>
          <td class="mono">${m.model}</td>
          <td style="color:var(--ink-3)">${m.provider}</td>
          <td>${m.calls}</td>
          <td>${fmtNum(m.input_tokens)}</td>
          <td>${fmtNum(m.output_tokens)}</td>
          <td>${fmtNum(m.cache_read_tokens)}</td>
          <td>${fmtNum(m.reasoning_tokens)}</td>
          <td style="color:var(--ink);font-weight:450;">${fmtNum(m.total_tokens)}</td>
          <td class="cost-col">${fmtCost(m.cost_usd)}</td>
        </tr>
        <tr class="slice-row" id="slice-${idx}">
          <td colspan="10">
            <div class="slice-inner">
              <div class="slice-metrics">
                <span>单次平均 <b>${fmtNum(avgPerCall)}</b></span>
                <span>缓存占比 <b>${cachePct}%</b></span>
                <span>新输入 <b>${inPct}%</b></span>
                <span>输出 <b>${outPct}%</b></span>
              </div>
              <div style="display:flex;align-items:center;gap:14px;">
                <div class="slice-scale" title="缓存复用 / 新输入 / 输出">
                  <i style="width:${cachePct}%;background:var(--warm);"></i>
                  <i style="width:${inPct}%;background:var(--ink-2);"></i>
                  <i style="width:${outPct}%;background:var(--cyan);"></i>
                </div>
                ${delBtn}
              </div>
            </div>
          </td>
        </tr>`;
      }).join('');

      tbody.querySelectorAll('.del-manual-btn').forEach(btn => {
        btn.onclick = async (ev) => {
          ev.stopPropagation();
          const res = await fetch('/api/delete-manual', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ model: btn.dataset.model }),
          }).then(r => r.json());
          showToast(`已清除 ${res.deleted || 0} 条补录记录`);
          loadAll();
        };
      });

      tbody.querySelectorAll('tr.model-row').forEach(tr => {
        tr.onclick = () => {
          const target = document.getElementById(tr.dataset.slice);
          const willOpen = !target.classList.contains('open');
          tbody.querySelectorAll('tr.model-row').forEach(r => r.classList.remove('expanded'));
          tbody.querySelectorAll('tr.slice-row').forEach(s => s.classList.remove('open'));
          if (willOpen) {
            tr.classList.add('expanded');
            target.classList.add('open');
          }
        };
      });
    }

    const installHints = {
      'Gemini CLI': 'npm install -g @google/gemini-cli',
      'Claude Code': 'npm install -g @anthropic-ai/claude-code',
      'Codex CLI': 'npm install -g @openai/codex',
      'OpenCode': 'brew install opencode',
    };
    document.getElementById('adapterGrid').innerHTML = adapters.map((ad, idx) => {
      const cmd = !ad.detected ? installHints[ad.name] : '';
      const cnt = Number(ad.event_count || 0);
      const stateText = cnt > 0 ? `● 已同步 · ${cnt} 条` : (ad.detected ? '◐ 目录已识别 · 暂无日志' : '○ 未安装');
      const stateCls = cnt > 0 ? 'on' : '';
      return `<div class="tool-row">
        <div class="tool-top">
          <div class="tool-name-wrap">
            <span class="tool-idx">${String(idx + 1).padStart(2, '0')}</span>
            <span class="tool-name">${ad.name}</span>
          </div>
          <span class="tool-state ${stateCls}">${stateText}</span>
        </div>
        <div class="tool-desc">${ad.description}</div>
        ${cmd ? `<button class="tool-cmd" data-cmd="${cmd}" title="点击复制安装命令">复制安装命令: ${cmd}</button>` : ''}
      </div>`;
    }).join('');
    document.querySelectorAll('.tool-cmd').forEach(btn => {
      btn.onclick = () => {
        navigator.clipboard?.writeText(btn.dataset.cmd);
        showToast('已复制安装命令：' + btn.dataset.cmd);
      };
    });
  } catch (err) {
    console.error(err);
    showToast('本地数据读取失败，请点击右上角刷新');
  }
}

function drawShareCard() {
  const { summary, summary30, agents } = lastState;
  if (!summary) return;
  const canvas = document.getElementById('shareCanvas');
  const ctx = canvas.getContext('2d');
  const W = 1200, H = 675;
  const isLight = currentRealm === 'ceramic';
  const bg = isLight ? '#f1efe9' : (currentRealm === 'amber' ? '#070402' : '#020204');
  const fg = isLight ? '#121316' : '#f4f6fa';
  const muted = isLight ? 'rgba(18,19,22,0.56)' : 'rgba(220,230,244,0.58)';
  const warm = cssVar('--warm');
  const ok = cssVar('--ok');

  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, W, H);

  // Use the exact same gravitational singularity + curved flowing 3D code funnel renderer!
  drawSingularityField(ctx, W, H, 1, 4.2, {
    cx: 790,
    cy: 342,
    baseR: 72,
    tilt: -0.34,
    rightSpan: 470,
    spreadH: 460,
    px: 0,
    py: 0,
    intensityMul: 0.96,
    boost: 0.25,
    segments: 13,
    fontPx: 11,
  });

  // Left-side subtle readability veil so typography stays razor-sharp
  const veil = ctx.createLinearGradient(0, 0, 620, 0);
  veil.addColorStop(0, bg);
  veil.addColorStop(0.75, isLight ? 'rgba(241,239,233,0.72)' : (currentRealm === 'amber' ? 'rgba(7,4,2,0.72)' : 'rgba(2,2,4,0.72)'));
  veil.addColorStop(1, 'rgba(0,0,0,0)');
  ctx.fillStyle = veil;
  ctx.fillRect(0, 0, 620, H);

  const periodLabel = currentDays === 1 ? '今日 AI 算力账单' : `近 ${currentDays} 天 AI 算力账单`;
  const badge = getTitleBadge(summary.total_tokens, currentDays);

  ctx.fillStyle = fg;
  ctx.font = '500 24px -apple-system, "PingFang SC", sans-serif';
  ctx.fillText(periodLabel, 82, 92);

  ctx.fillStyle = muted;
  ctx.font = '400 15px -apple-system, "PingFang SC", sans-serif';
  ctx.fillText(`${summary.start_date}${summary.start_date !== summary.end_date ? ' 至 ' + summary.end_date : ''}  ·  仅本机统计，不上传对话`, 82, 124);

  // Badge pill cleanly positioned at top-left-ish or top-right with backdrop
  ctx.fillStyle = isLight ? 'rgba(241,239,233,0.82)' : 'rgba(6,8,12,0.72)';
  ctx.strokeStyle = warm;
  ctx.lineWidth = 1.2;
  ctx.beginPath(); ctx.roundRect(944, 68, 174, 38, 19); ctx.fill(); ctx.stroke();
  ctx.fillStyle = fg;
  ctx.font = '500 14.5px -apple-system, "PingFang SC", sans-serif';
  ctx.textAlign = 'center'; ctx.fillText(badge, 1031, 92); ctx.textAlign = 'left';

  ctx.fillStyle = muted; ctx.font = '400 15px -apple-system, "PingFang SC", sans-serif';
  ctx.fillText('算力总用量（Token）', 82, 214);
  ctx.fillStyle = fg; ctx.font = '200 104px -apple-system, "SF Pro Display", sans-serif';
  ctx.fillText(fmtNum(summary.total_tokens), 82, 316);

  ctx.fillStyle = muted; ctx.font = '400 15px -apple-system, "PingFang SC", sans-serif';
  ctx.fillText('折合 API 费用', 82, 404);
  ctx.fillStyle = warm; ctx.font = '250 54px -apple-system, "SF Pro Display", sans-serif';
  ctx.fillText(fmtCost(summary.cost_usd), 82, 464);

  const subUsd = Math.max(1, Number(subInput.value) || 200);
  const mult = (Number(summary30?.cost_usd || 0) / subUsd).toFixed(2);
  ctx.fillStyle = muted; ctx.font = '400 15px -apple-system, "PingFang SC", sans-serif';
  ctx.fillText('近 30 天订阅回本', 348, 404);
  ctx.fillStyle = ok; ctx.font = '250 54px -apple-system, "SF Pro Display", sans-serif';
  ctx.fillText(`${mult}x`, 348, 464);

  const topAgents = agents.slice(0, 3);
  const totalA = agents.reduce((a, b) => a + b.total_tokens, 0) || 1;
  topAgents.forEach((a, i) => {
    const x = 82 + i * 215;
    const p = ((a.total_tokens / totalA) * 100).toFixed(1);
    ctx.fillStyle = muted; ctx.font = '400 13px -apple-system, "PingFang SC", sans-serif';
    ctx.fillText(`${a.agent} (${p}%)`, x, 540);
    ctx.fillStyle = fg; ctx.font = '300 22px -apple-system, "SF Pro Display", sans-serif';
    ctx.fillText(`${fmtNum(a.total_tokens)}`, x, 570);
  });

  ctx.fillStyle = muted; ctx.font = '400 14px -apple-system, "PingFang SC", sans-serif';
  ctx.fillText(`缓存复用 ${summary.cache_hit_rate}%  ·  调用模型 ${summary.active_models} 个  ·  AI 算力账本`, 82, 628);
}

document.querySelectorAll('#realmSeg button').forEach(btn => {
  btn.onclick = () => applyRealm(btn.dataset.realm);
});
document.querySelectorAll('#rangeSeg button').forEach(btn => {
  btn.onclick = () => {
    document.querySelectorAll('#rangeSeg button').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    currentDays = Number(btn.dataset.days);
    loadAll();
  };
});
document.querySelectorAll('#currSeg button').forEach(btn => {
  btn.onclick = () => {
    document.querySelectorAll('#currSeg button').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    currentCurr = btn.dataset.curr;
    loadAll();
  };
});
document.querySelectorAll('#lensDock button[data-layer]').forEach(btn => {
  btn.onclick = () => switchLayer(btn.dataset.layer);
});
document.querySelectorAll('.roi-pill[data-sub]').forEach(btn => {
  btn.onclick = () => { subInput.value = btn.dataset.sub; updateRoi(); };
});
subInput.oninput = updateRoi;

document.getElementById('shareBtn').onclick = () => {
  drawShareCard();
  document.getElementById('shareModal').classList.add('open');
};
document.getElementById('closeModalBtn').onclick = () => document.getElementById('shareModal').classList.remove('open');
document.getElementById('shareModal').onclick = (e) => { if (e.target.id === 'shareModal') document.getElementById('shareModal').classList.remove('open'); };
document.getElementById('downloadCardBtn').onclick = () => {
  const link = document.createElement('a');
  link.download = `ai-token-${currentRealm}-${lastState.summary?.end_date || 'today'}.png`;
  link.href = document.getElementById('shareCanvas').toDataURL('image/png');
  link.click();
  showToast('账单图片已保存');
};
document.getElementById('scanBtn').onclick = async () => {
  showToast('正在刷新本机数据...');
  const res = await fetch('/api/scan', { method: 'POST' }).then(r => r.json());
  showToast(`已刷新：更新 ${res.total_events} 条记录`);
  loadAll();
};
document.getElementById('exportBtn').onclick = () => { window.location.href = `/api/export.csv?days=${currentDays}`; };
const csvFileInput = document.getElementById('csvFileInput');
const logModal = document.getElementById('logModal');
const openLogModal = () => logModal.classList.add('open');
const closeLogModal = () => logModal.classList.remove('open');

document.getElementById('importBtn').onclick = openLogModal;
document.getElementById('toolsImportBtn').onclick = openLogModal;
document.getElementById('closeLogBtn').onclick = closeLogModal;
logModal.onclick = (e) => { if (e.target.id === 'logModal') closeLogModal(); };

document.querySelectorAll('.q-tab').forEach(tab => {
  tab.onclick = () => {
    document.querySelectorAll('.q-tab').forEach(t => t.classList.remove('active'));
    tab.classList.add('active');
    document.getElementById('qPaneManual').classList.toggle('active', tab.dataset.qtab === 'manual');
    document.getElementById('qPaneCsv').classList.toggle('active', tab.dataset.qtab === 'csv');
  };
});

let selAgent = { agent: 'Gemini Web', model: 'gemini-2.5-pro', provider: 'google' };
document.querySelectorAll('#qAgentChips .q-chip').forEach(ch => {
  ch.onclick = () => {
    document.querySelectorAll('#qAgentChips .q-chip').forEach(c => c.classList.remove('active'));
    ch.classList.add('active');
    selAgent = { agent: ch.dataset.agent, model: ch.dataset.model, provider: ch.dataset.prov };
  };
});

const pasteChatInput = document.getElementById('pasteChatInput');
const pasteEstText = document.getElementById('pasteEstText');

function estimateLocalTokens(str) {
  if (!str) return 0;
  const clean = str.trim();
  if (!clean) return 0;
  const cjk = (clean.match(/[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]/g) || []).length;
  const other = Math.max(0, clean.length - cjk);
  return Math.max(1, Math.round(cjk * 0.72 + other / 3.8));
}

pasteChatInput.oninput = () => {
  const est = estimateLocalTokens(pasteChatInput.value);
  pasteEstText.textContent = est > 0 ? `${fmtNum(est)} Token（${est.toLocaleString()}）` : '0 Token';
};

document.getElementById('submitManualBtn').onclick = async () => {
  const totalTok = estimateLocalTokens(pasteChatInput.value);
  if (totalTok <= 0) {
    showToast('请先粘贴一段对话内容');
    return;
  }
  const inp = Math.round(totalTok * 0.35);
  const out = totalTok - inp;
  try {
    const res = await fetch('/api/ingest', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        agent: selAgent.agent,
        provider: selAgent.provider,
        model: selAgent.model,
        input_tokens: inp,
        output_tokens: out,
        session_id: 'paste-calc',
        timestamp: new Date().toISOString(),
      }),
    }).then(r => r.json());
    if (res.ok) {
      pasteChatInput.value = '';
      pasteEstText.textContent = '0 Token';
      closeLogModal();
      showToast(`已自动计算并计入：${selAgent.agent} · ${fmtNum(totalTok)} Token`);
      loadAll();
    } else {
      showToast('记录失败：' + (res.error || '未知错误'));
    }
  } catch (err) {
    console.error(err);
    showToast('记录失败，请稍后重试');
  }
};

async function uploadCsvFile(file) {
  if (!file) return;
  try {
    showToast('正在导入账单...');
    const csvText = await file.text();
    const res = await fetch('/api/import-csv?agent=' + encodeURIComponent(file.name.replace(/\.csv$/i, '') || 'CSV Import'), {
      method: 'POST',
      headers: { 'Content-Type': 'text/csv; charset=utf-8' },
      body: csvText,
    }).then(r => r.json());
    if (res.error) {
      showToast('导入失败：' + res.error);
    } else {
      closeLogModal();
      showToast(`导入成功：新增 ${res.imported} 条记录`);
      loadAll();
    }
  } catch (err) {
    console.error(err);
    showToast('账单导入失败，请确认是平台导出的 CSV 表格');
  } finally {
    csvFileInput.value = '';
  }
}

const dropZone = document.getElementById('csvDropZone');
dropZone.onclick = () => csvFileInput.click();
dropZone.ondragover = (e) => { e.preventDefault(); dropZone.classList.add('drag'); };
dropZone.ondragleave = () => dropZone.classList.remove('drag');
dropZone.ondrop = (e) => {
  e.preventDefault();
  dropZone.classList.remove('drag');
  if (e.dataTransfer.files && e.dataTransfer.files[0]) uploadCsvFile(e.dataTransfer.files[0]);
};
csvFileInput.onchange = (e) => {
  if (e.target.files && e.target.files[0]) uploadCsvFile(e.target.files[0]);
};

window.addEventListener('keydown', e => {
  if (e.key === 'Escape') {
    document.getElementById('shareModal').classList.remove('open');
    logModal.classList.remove('open');
    switchLayer('overview');
  }
});

document.querySelectorAll('.depth-layer').forEach(layer => {
  layer.addEventListener('mousemove', e => {
    const r = layer.getBoundingClientRect();
    layer.style.setProperty('--mx', (e.clientX - r.left) + 'px');
    layer.style.setProperty('--my', (e.clientY - r.top) + 'px');
  });
});

applyRealm(currentRealm);
loadAll();
setTimeout(loadAll, 2500);
</script>
</body>
</html>
"""


class _ReusableHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def make_web_handler(db: TokenLedgerDB, pricing: PricingEngine, home_dir: Path | None = None):
    class DashboardHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, obj: Any, status: int = 200, cors: bool = False) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            if cors:
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()
            self.wfile.write(raw)

        def do_OPTIONS(self) -> None:
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            days = int(qs.get("days", ["1"])[0])

            if parsed.path in ("/", "/index.html"):
                raw = DASHBOARD_HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if parsed.path == "/api/health":
                self._send_json({"ok": True, "service": "agent-token-ledger"}, cors=True)
                return

            if parsed.path == "/api/summary":
                data = db.get_summary(days=days)
                data["cny_rate"] = pricing.cny_rate
                self._send_json(data)
                return

            if parsed.path == "/api/agents":
                self._send_json(db.get_by_agent(days=days))
                return

            if parsed.path == "/api/models":
                self._send_json(db.get_by_model(days=days))
                return

            if parsed.path == "/api/trend":
                self._send_json(db.get_daily_trend(days=days))
                return

            if parsed.path == "/api/adapters":
                counts = db.get_agent_counts()
                info = [
                    {
                        "name": a.name,
                        "category": a.category,
                        "description": a.description,
                        "detected": a.detect(),
                        "event_count": counts.get(a.name, 0),
                    }
                    for a in get_all_adapters(home_dir)
                ]
                self._send_json(info)
                return

            if parsed.path == "/api/export.csv":
                with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as tmp:
                    tmp_path = Path(tmp.name)
                db.export_csv(tmp_path, days=days)
                raw = tmp_path.read_bytes()
                tmp_path.unlink(missing_ok=True)
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", f'attachment; filename="token_report_{days}d.csv"')
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            self._send_json({"error": "not found"}, status=404)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            length = int(self.headers.get("Content-Length", "0") or 0)
            body = self.rfile.read(length) if length > 0 else b""

            if parsed.path == "/api/scan":
                results = scan_all_agents(db, pricing, home_dir=home_dir, full=True)
                total = sum(r["events"] for r in results)
                self._send_json({"total_events": total, "details": results})
                return

            if parsed.path == "/api/delete-manual":
                try:
                    payload = json.loads(body.decode("utf-8", errors="ignore") or "{}")
                    deleted = db.delete_manual_events(
                        agent=payload.get("agent"),
                        model=payload.get("model"),
                    )
                    self._send_json({"ok": True, "deleted": deleted})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=400)
                return

            if parsed.path == "/api/import-csv":
                try:
                    agent_name = qs.get("agent", ["CSV Import"])[0][:60] or "CSV Import"
                    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False, mode="wb") as tmp:
                        tmp.write(body)
                        tmp_path = Path(tmp.name)
                    try:
                        count = import_usage_csv(tmp_path, db, pricing, default_agent=agent_name)
                    finally:
                        tmp_path.unlink(missing_ok=True)
                    self._send_json({"ok": True, "imported": count})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=400)
                return

            if parsed.path == "/api/ingest":
                try:
                    payload = json.loads(body.decode("utf-8", errors="ignore") or "{}")
                    if not isinstance(payload, dict):
                        self._send_json({"error": "invalid json"}, status=400, cors=True)
                        return
                    agent = str(payload.get("agent") or "Web AI")[:60]
                    model = str(payload.get("model") or "unknown")[:80]
                    provider = str(payload.get("provider") or infer_provider(model))[:40]
                    inp = safe_int(payload.get("input_tokens"))
                    out = safe_int(payload.get("output_tokens"))
                    cr = safe_int(payload.get("cache_read_tokens"))
                    cw = safe_int(payload.get("cache_write_tokens"))
                    rs = safe_int(payload.get("reasoning_tokens"))
                    if inp + out + cr + cw + rs <= 0:
                        self._send_json({"ok": True, "inserted": 0}, cors=True)
                        return
                    ts_iso, date_str = normalize_timestamp(payload.get("timestamp"))
                    cost = float(payload["cost_usd"]) if isinstance(payload.get("cost_usd"), (int, float)) and payload["cost_usd"] > 0 else pricing.estimate_cost_usd(
                        model, inp, out, cr, cw, rs
                    )
                    eid = str(payload.get("event_id") or make_event_id(agent, model, ts_iso, inp, out))
                    ev = TokenEvent(
                        event_id=eid,
                        timestamp=ts_iso,
                        date=date_str,
                        agent=agent,
                        provider=provider,
                        model=model,
                        input_tokens=inp,
                        output_tokens=out,
                        cache_read_tokens=cr,
                        cache_write_tokens=cw,
                        reasoning_tokens=rs,
                        cost_usd=round(cost, 6),
                        session_id=str(payload.get("session_id") or "")[:120],
                        source_path="browser_extension",
                    )
                    inserted = db.upsert_events([ev])
                    self._send_json({"ok": True, "inserted": inserted, "cost_usd": ev.cost_usd}, cors=True)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=400, cors=True)
                return

            self._send_json({"error": "not found"}, status=404)

    return DashboardHandler


def start_web_dashboard(
    db: TokenLedgerDB,
    pricing: PricingEngine,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    home_dir: Path | None = None,
) -> None:
    handler = make_web_handler(db, pricing, home_dir=home_dir)
    server = _ReusableHTTPServer((host, port), handler)
    url = f"http://{host}:{port}"
    print(f"[Agent Token Ledger] 本地看板已启动: {url}")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
