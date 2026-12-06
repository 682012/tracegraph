"""Zero-build interactive Causal Graph Explorer web UI backed by Relate (.rl)."""

from __future__ import annotations

import json
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from .store import TraceGraphStore

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>TraceGraph — Causal Codebase Memory powered by Relate by Neo4j</title>
<style>
  :root {
    --bg: #060a12;
    --panel: #0c1322;
    --panel2: #131d31;
    --panel3: #19253d;
    --border: rgba(148, 163, 184, 0.14);
    --border-strong: rgba(56, 189, 248, 0.35);
    --text: #f1f5f9;
    --text-soft: #cbd5e1;
    --muted: #8b9bb4;
    --cyan: #38bdf8;
    --emerald: #10b981;
    --amber: #f59e0b;
    --rose: #f43f5e;
    --violet: #a78bfa;
    --teal: #14b8a6;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, system-ui, sans-serif;
    background: var(--bg);
    color: var(--text);
    height: 100%;
    -webkit-font-smoothing: antialiased;
  }
  body {
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }

  /* Header */
  header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 10px 18px;
    background: rgba(12, 19, 34, 0.92);
    backdrop-filter: blur(12px);
    border-bottom: 1px solid var(--border);
    z-index: 20;
    flex-wrap: wrap;
  }
  .brand-group {
    display: flex;
    align-items: center;
    gap: 10px;
  }
  .logo-mark {
    width: 30px;
    height: 30px;
    border-radius: 9px;
    background: linear-gradient(135deg, #0ea5e9 0%, #6366f1 100%);
    display: grid;
    place-items: center;
    font-size: 15px;
    box-shadow: 0 0 18px rgba(56, 189, 248, 0.35);
    flex-shrink: 0;
  }
  .brand-title {
    font-weight: 800;
    font-size: 16px;
    letter-spacing: -0.025em;
    line-height: 1.1;
  }
  .brand-sub {
    font-size: 11px;
    color: var(--muted);
  }
  .badge {
    font-size: 11px;
    font-weight: 600;
    padding: 3px 9px;
    border-radius: 999px;
    background: rgba(56, 189, 248, 0.12);
    color: var(--cyan);
    border: 1px solid rgba(56, 189, 248, 0.28);
    white-space: nowrap;
  }
  .header-right {
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
  }
  .stats-bar {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 11px;
    color: var(--muted);
  }
  .stat-pill {
    background: var(--panel2);
    border: 1px solid var(--border);
    padding: 4px 8px;
    border-radius: 7px;
    white-space: nowrap;
  }
  .stat-pill strong { color: var(--text); font-weight: 700; }
  .header-actions {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    background: var(--cyan);
    color: #062033;
    border: none;
    border-radius: 8px;
    padding: 7px 12px;
    font-size: 12px;
    font-weight: 700;
    cursor: pointer;
    white-space: nowrap;
    text-decoration: none;
    transition: transform 0.12s ease, opacity 0.12s ease, border-color 0.12s ease;
  }
  .btn:hover { opacity: 0.92; transform: translateY(-1px); }
  .btn-ghost {
    background: var(--panel2);
    color: var(--text-soft);
    border: 1px solid var(--border);
    font-weight: 600;
  }
  .btn-ghost:hover { border-color: var(--cyan); color: var(--cyan); }
  .btn-tour {
    background: linear-gradient(135deg, #38bdf8 0%, #818cf8 100%);
    color: #051626;
    box-shadow: 0 0 16px rgba(56, 189, 248, 0.28);
  }

  /* Main split */
  main {
    flex: 1;
    display: grid;
    grid-template-columns: 1fr 460px;
    min-height: 0;
    overflow: hidden;
  }

  /* Graph canvas stage */
  .graph-stage {
    position: relative;
    background-color: var(--bg);
    background-image:
      radial-gradient(circle at 28% 24%, rgba(30, 58, 138, 0.24) 0%, transparent 55%),
      radial-gradient(rgba(148, 163, 184, 0.12) 1px, transparent 1px);
    background-size: 100% 100%, 24px 24px;
    overflow: hidden;
  }
  #graphCanvas { width: 100%; height: 100%; display: block; cursor: grab; }
  #graphCanvas:active { cursor: grabbing; }

  .legend {
    position: absolute;
    left: 14px;
    top: 14px;
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    background: rgba(12, 19, 34, 0.86);
    backdrop-filter: blur(10px);
    padding: 7px 10px;
    border-radius: 10px;
    border: 1px solid var(--border);
    font-size: 11px;
    max-width: calc(100% - 170px);
  }
  .legend-item {
    display: flex;
    align-items: center;
    gap: 5px;
    padding: 3px 7px;
    border-radius: 6px;
    cursor: pointer;
    color: var(--text-soft);
    border: 1px solid transparent;
    user-select: none;
    transition: all 0.12s ease;
  }
  .legend-item:hover { background: rgba(255,255,255,0.05); }
  .legend-item.active-filter {
    background: rgba(56, 189, 248, 0.14);
    border-color: rgba(56, 189, 248, 0.4);
    color: #fff;
  }
  .legend-item.dimmed { opacity: 0.4; }
  .dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; flex-shrink: 0; }

  .canvas-tools {
    position: absolute;
    right: 14px;
    top: 14px;
    display: flex;
    gap: 5px;
    background: rgba(12, 19, 34, 0.86);
    backdrop-filter: blur(10px);
    padding: 5px;
    border-radius: 10px;
    border: 1px solid var(--border);
  }
  .tool-btn {
    background: transparent;
    color: var(--text-soft);
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 5px 8px;
    font-size: 11px;
    font-weight: 600;
    cursor: pointer;
  }
  .tool-btn:hover, .tool-btn.on {
    background: var(--panel2);
    border-color: var(--border-strong);
    color: var(--cyan);
  }

  /* Guided tour floating banner */
  .tour-banner {
    position: absolute;
    left: 50%;
    bottom: 16px;
    transform: translateX(-50%);
    width: min(560px, calc(100% - 28px));
    background: rgba(12, 19, 34, 0.95);
    backdrop-filter: blur(14px);
    border: 1px solid var(--border-strong);
    border-radius: 12px;
    padding: 12px 14px;
    box-shadow: 0 12px 34px rgba(0, 0, 0, 0.55);
    display: none;
    z-index: 15;
  }
  .tour-banner.show { display: block; }
  .tour-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 5px;
  }
  .tour-step { font-size: 11px; font-weight: 700; color: var(--cyan); text-transform: uppercase; letter-spacing: 0.06em; }
  .tour-text { font-size: 12px; color: var(--text-soft); line-height: 1.5; margin-bottom: 10px; }
  .tour-foot { display: flex; justify-content: space-between; align-items: center; gap: 8px; }

  .canvas-hint {
    position: absolute;
    right: 14px;
    bottom: 14px;
    font-size: 11px;
    color: var(--muted);
    background: rgba(12, 19, 34, 0.78);
    padding: 5px 10px;
    border-radius: 8px;
    border: 1px solid var(--border);
    pointer-events: none;
  }

  /* Node Inspector Card */
  .node-card {
    position: absolute;
    left: 14px;
    bottom: 14px;
    width: min(390px, calc(100% - 28px));
    background: rgba(12, 19, 34, 0.96);
    backdrop-filter: blur(14px);
    border: 1px solid var(--border-strong);
    border-radius: 12px;
    padding: 12px 14px;
    font-size: 12px;
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.5);
    display: none;
    z-index: 12;
  }
  .node-card-head {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 8px;
    margin-bottom: 6px;
  }
  .node-card h4 { font-size: 13px; color: #fff; line-height: 1.3; }
  .node-card pre {
    background: #070c16;
    border: 1px solid var(--border);
    padding: 8px;
    border-radius: 8px;
    font-size: 11px;
    color: #cbd5e1;
    overflow-x: auto;
    max-height: 150px;
    margin: 6px 0 8px;
  }
  .node-card-actions { display: flex; gap: 6px; flex-wrap: wrap; }

  /* Right Sidebar */
  .sidebar {
    background: var(--panel);
    border-left: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    min-height: 0;
    overflow: hidden;
  }
  .tabs {
    display: flex;
    border-bottom: 1px solid var(--border);
    background: #080e1a;
    padding: 0 6px;
    gap: 2px;
  }
  .tab {
    flex: 1;
    padding: 11px 6px;
    text-align: center;
    font-size: 12px;
    font-weight: 600;
    color: var(--muted);
    cursor: pointer;
    border-bottom: 2px solid transparent;
    transition: color 0.12s ease;
    white-space: nowrap;
  }
  .tab:hover { color: var(--text); }
  .tab.active { color: var(--cyan); border-bottom-color: var(--cyan); }
  .panel-body {
    flex: 1;
    overflow-y: auto;
    padding: 14px 16px;
    display: none;
  }
  .panel-body.active { display: block; }

  .explainer {
    background: linear-gradient(135deg, rgba(56, 189, 248, 0.08), rgba(99, 102, 241, 0.06));
    border: 1px solid rgba(56, 189, 248, 0.2);
    border-radius: 10px;
    padding: 9px 11px;
    font-size: 11.5px;
    color: var(--text-soft);
    line-height: 1.48;
    margin-bottom: 12px;
  }
  .explainer strong { color: #fff; }
  .explainer code {
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 10.5px;
    background: rgba(15, 23, 42, 0.75);
    padding: 1px 5px;
    border-radius: 4px;
    color: var(--cyan);
  }

  .input-row { display: flex; gap: 8px; margin-bottom: 10px; }
  input, textarea, select {
    width: 100%;
    background: #070c16;
    border: 1px solid var(--border);
    color: var(--text);
    border-radius: 8px;
    padding: 8px 10px;
    font-size: 12px;
    font-family: inherit;
    outline: none;
    transition: border-color 0.12s ease;
  }
  input:focus, textarea:focus { border-color: var(--cyan); }
  textarea { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; line-height: 1.45; }

  .chips { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 12px; }
  .chip {
    font-size: 11px;
    padding: 4px 9px;
    border-radius: 999px;
    background: var(--panel2);
    border: 1px solid var(--border);
    color: var(--text-soft);
    cursor: pointer;
    transition: all 0.12s ease;
  }
  .chip:hover { border-color: var(--cyan); color: var(--cyan); background: rgba(56, 189, 248, 0.08); }

  .risk-box {
    padding: 12px 14px;
    border-radius: 11px;
    background: var(--panel2);
    border: 1px solid var(--border);
    margin-bottom: 12px;
  }
  .risk-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 8px;
  }
  .risk-score { font-size: 28px; font-weight: 800; line-height: 1; }
  .risk-CRITICAL { color: var(--rose); }
  .risk-HIGH { color: var(--amber); }
  .risk-MEDIUM { color: var(--cyan); }
  .risk-LOW { color: var(--emerald); }
  .risk-bar-bg {
    height: 6px;
    background: #070c16;
    border-radius: 999px;
    overflow: hidden;
  }
  .risk-bar-fill { height: 100%; border-radius: 999px; transition: width 0.35s ease; }

  .section-title {
    font-size: 10.5px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.07em;
    color: var(--muted);
    margin: 14px 0 7px;
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  .card {
    background: #080e1a;
    border: 1px solid var(--border);
    border-radius: 9px;
    padding: 9px 11px;
    margin-bottom: 7px;
    font-size: 12px;
    transition: border-color 0.12s ease;
  }
  .card:hover { border-color: rgba(148, 163, 184, 0.3); }
  .card .title { font-weight: 600; color: var(--text); margin-bottom: 3px; line-height: 1.35; }
  .card .sub { font-size: 11px; color: var(--muted); line-height: 1.45; }

  .pill {
    display: inline-block;
    font-size: 10px;
    font-weight: 700;
    padding: 2px 6px;
    border-radius: 5px;
    margin-right: 5px;
    vertical-align: middle;
  }
  .pill-rose { background: rgba(244, 63, 94, 0.16); color: var(--rose); }
  .pill-amber { background: rgba(245, 158, 11, 0.16); color: var(--amber); }
  .pill-emerald { background: rgba(16, 185, 129, 0.16); color: var(--emerald); }
  .pill-cyan { background: rgba(56, 189, 248, 0.16); color: var(--cyan); }
  .pill-violet { background: rgba(167, 139, 250, 0.16); color: var(--violet); }
  .pill-teal { background: rgba(20, 184, 166, 0.16); color: var(--teal); }

  .table-wrap { overflow-x: auto; max-height: 360px; border: 1px solid var(--border); border-radius: 9px; background: #080e1a; }
  table { width: 100%; border-collapse: collapse; font-size: 11px; }
  th, td { text-align: left; padding: 7px 9px; border-bottom: 1px solid var(--border); }
  th { color: var(--cyan); background: #0b1220; position: sticky; top: 0; font-weight: 700; }
  tr:last-child td { border-bottom: none; }

  /* Modal */
  .modal-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(3, 7, 15, 0.78);
    backdrop-filter: blur(6px);
    display: none;
    place-items: center;
    z-index: 50;
    padding: 18px;
  }
  .modal-backdrop.open { display: grid; }
  .modal {
    width: min(720px, 100%);
    max-height: 88vh;
    overflow-y: auto;
    background: var(--panel);
    border: 1px solid var(--border-strong);
    border-radius: 16px;
    padding: 22px 24px;
    box-shadow: 0 24px 60px rgba(0, 0, 0, 0.65);
  }
  .modal-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 14px;
  }
  .modal h2 { font-size: 18px; font-weight: 800; }
  .modal p { font-size: 13px; color: var(--text-soft); line-height: 1.6; margin-bottom: 12px; }
  .modal-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
    gap: 10px;
    margin: 12px 0 16px;
  }
  .modal-box {
    background: #080e1a;
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 11px 12px;
  }
  .modal-box h4 { font-size: 12px; color: var(--cyan); margin-bottom: 5px; }
  .modal-box p { font-size: 11.5px; margin: 0; color: var(--muted); }
  .code-block {
    background: #060a12;
    border: 1px solid var(--border);
    border-radius: 9px;
    padding: 10px 12px;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 11.5px;
    color: #bae6fd;
    overflow-x: auto;
    margin: 8px 0 14px;
    line-height: 1.55;
  }

  /* Responsive mobile layout */
  @media (max-width: 960px) {
    body { overflow: auto; height: auto; min-height: 100vh; }
    main {
      grid-template-columns: 1fr;
      grid-template-rows: 46vh auto;
      overflow: visible;
    }
    .graph-stage { min-height: 320px; border-bottom: 1px solid var(--border); }
    .sidebar { border-left: none; overflow: visible; }
    .panel-body { overflow: visible; }
    .stats-bar { display: none; }
    .canvas-hint { display: none; }
  }
</style>
</head>
<body>
<header>
  <div class="brand-group">
    <div class="logo-mark">⚡</div>
    <div>
      <div class="brand-title">TraceGraph</div>
      <div class="brand-sub">Causal Codebase Memory Engine for AI Agents</div>
    </div>
    <span class="badge">Relate by Neo4j · Single-File .rl</span>
  </div>
  <div class="header-right">
    <div class="stats-bar" id="statsBar"><span class="stat-pill">Loading Relate store...</span></div>
    <div class="header-actions">
      <button class="btn btn-tour" onclick="startTour()">▶ 3-Step Demo</button>
      <button class="btn btn-ghost" onclick="openGuide()">? How It Works</button>
      <a class="btn btn-ghost" href="https://github.com/682012/tracegraph" target="_blank" rel="noopener">GitHub ↗</a>
    </div>
  </div>
</header>

<main>
  <div class="graph-stage">
    <canvas id="graphCanvas"></canvas>
    <div class="legend" id="legendBar">
      <div class="legend-item" data-label="File" onclick="toggleLabelFilter('File')"><span class="dot" style="background:#38bdf8"></span>File</div>
      <div class="legend-item" data-label="Symbol" onclick="toggleLabelFilter('Symbol')"><span class="dot" style="background:#10b981"></span>Symbol</div>
      <div class="legend-item" data-label="Commit" onclick="toggleLabelFilter('Commit')"><span class="dot" style="background:#a78bfa"></span>Commit</div>
      <div class="legend-item" data-label="Incident" onclick="toggleLabelFilter('Incident')"><span class="dot" style="background:#f43f5e"></span>Incident</div>
      <div class="legend-item" data-label="Decision" onclick="toggleLabelFilter('Decision')"><span class="dot" style="background:#f59e0b"></span>Decision</div>
      <div class="legend-item" data-label="Test" onclick="toggleLabelFilter('Test')"><span class="dot" style="background:#14b8a6"></span>Test</div>
    </div>
    <div class="canvas-tools">
      <button class="tool-btn" title="Zoom in" onclick="zoomBy(1.2)">+</button>
      <button class="tool-btn" title="Zoom out" onclick="zoomBy(0.84)">−</button>
      <button class="tool-btn" title="Fit graph to view" onclick="fitView()">Fit</button>
      <button class="tool-btn on" id="edgeLabelsBtn" title="Toggle relationship labels" onclick="toggleEdgeLabels()">Edges</button>
    </div>
    <div class="node-card" id="nodeCard"></div>
    <div class="tour-banner" id="tourBanner">
      <div class="tour-head">
        <span class="tour-step" id="tourStepLabel">Step 1 of 3</span>
        <button class="tool-btn" onclick="closeTour()">✕ Close</button>
      </div>
      <div class="tour-text" id="tourText"></div>
      <div class="tour-foot">
        <button class="btn btn-ghost" id="tourPrevBtn" onclick="stepTour(-1)">← Back</button>
        <button class="btn" id="tourNextBtn" onclick="stepTour(1)">Next Step →</button>
      </div>
    </div>
    <div class="canvas-hint">Drag nodes · Scroll to zoom · Click a node to inspect · Click legend to filter</div>
  </div>

  <aside class="sidebar">
    <div class="tabs">
      <div class="tab active" onclick="switchTab('blast')">Blast Radius</div>
      <div class="tab" onclick="switchTab('why')">Why / History</div>
      <div class="tab" onclick="switchTab('cypher')">Cypher 25</div>
      <div class="tab" onclick="switchTab('record')">+ Decision</div>
    </div>

    <div id="tab-blast" class="panel-body active">
      <div class="explainer">
        <strong>Pre-Edit Impact Check:</strong> Traverses multi-hop <code>CALLS</code>, hidden temporal <code>CO_CHANGED</code> pairs, past <code>Incident</code> links, and <code>Test</code> coverage directly inside the embedded <code>.rl</code> store before an AI agent edits a symbol.
      </div>
      <div class="input-row">
        <input id="blastInput" value="check_safe_alloc" placeholder="Symbol or file path..." onkeydown="if(event.key==='Enter')runBlast()">
        <button class="btn" onclick="runBlast()">Analyze</button>
      </div>
      <div class="chips">
        <span class="chip" onclick="quickBlast('check_safe_alloc')">check_safe_alloc</span>
        <span class="chip" onclick="quickBlast('commit_charge')">commit_charge</span>
        <span class="chip" onclick="quickBlast('evict_for_tiny')">evict_for_tiny</span>
        <span class="chip" onclick="quickBlast('rate_limiter.py')">rate_limiter.py</span>
      </div>
      <div id="blastOut"></div>
    </div>

    <div id="tab-why" class="panel-body">
      <div class="explainer">
        <strong>Causal Archaeology:</strong> Reconstructs <code>Decision → Incident → Commit → Symbol</code> chains so agents learn <em>why</em> a guard or invariant exists before accidentally refactoring it away.
      </div>
      <div class="input-row">
        <input id="whyInput" value="memory_banker" placeholder="File, symbol, or keyword..." onkeydown="if(event.key==='Enter')runWhy()">
        <button class="btn" onclick="runWhy()">Trace</button>
      </div>
      <div class="chips">
        <span class="chip" onclick="quickWhy('memory_banker')">memory_banker</span>
        <span class="chip" onclick="quickWhy('billing')">billing</span>
        <span class="chip" onclick="quickWhy('preemption')">preemption</span>
      </div>
      <div id="whyOut"></div>
    </div>

    <div id="tab-cypher" class="panel-body">
      <div class="explainer">
        <strong>Live Embedded Cypher 25:</strong> Runs read/write Cypher queries directly against <code>sample_tracegraph.rl</code> via Python <code>relate-db</code> with millisecond latency — no external database server.
      </div>
      <div class="chips">
        <span class="chip" onclick="presetCypher(0)">Hidden Co-Change</span>
        <span class="chip" onclick="presetCypher(1)">Incident Chains</span>
        <span class="chip" onclick="presetCypher(2)">Call Hotspots</span>
        <span class="chip" onclick="presetCypher(3)">All Decisions</span>
      </div>
      <textarea id="cypherInput" rows="5" onkeydown="if((event.metaKey||event.ctrlKey)&&event.key==='Enter')runCypher()">MATCH (a:File)-[r:CO_CHANGED]->(b:File)
OPTIONAL MATCH (a)-[imp:IMPORTS]-(b)
RETURN a.path AS file_a, b.path AS file_b, r.count AS commits, r.coupling AS coupling, (imp IS NULL) AS hidden_coupling
ORDER BY r.coupling DESC</textarea>
      <div class="input-row" style="margin-top:8px;align-items:center">
        <button class="btn" onclick="runCypher()">Run Cypher in Relate</button>
        <span id="cypherMeta" style="font-size:11px;color:var(--muted)">Ctrl/⌘ + Enter</span>
      </div>
      <div id="cypherOut" class="table-wrap"></div>
    </div>

    <div id="tab-record" class="panel-body">
      <div class="explainer">
        <strong>Live ACID Memory Write:</strong> Commits a new <code>Decision</code> node (and optional <code>MODIFIED_SYMBOL</code> edge) directly into the single-file <code>.rl</code> database and refreshes the graph immediately.
      </div>
      <div style="display:flex;flex-direction:column;gap:9px">
        <input id="decTitle" placeholder="Decision title (e.g., Add circuit breaker on webhook retries)">
        <textarea id="decRationale" rows="3" placeholder="Rationale: why this design was chosen..."></textarea>
        <input id="decTradeoffs" placeholder="Trade-offs (optional)">
        <input id="decSymbol" value="src/billing/ledger.py::commit_charge" placeholder="Linked Symbol ID (optional)">
        <input id="decAgent" value="tracegraph-ui-agent" placeholder="Agent name">
        <button class="btn" onclick="submitDecision()">Commit to .rl Store</button>
        <div id="decStatus" style="font-size:12px;color:var(--emerald)"></div>
      </div>
    </div>
  </aside>
</main>

<!-- How It Works Modal -->
<div class="modal-backdrop" id="guideModal" onclick="if(event.target===this)closeGuide()">
  <div class="modal">
    <div class="modal-head">
      <h2>⚡ How TraceGraph Works</h2>
      <button class="tool-btn" onclick="closeGuide()">✕ Close</button>
    </div>
    <p>
      AI coding agents routinely break subtle invariants because <strong>vector search and grep only see flat text</strong> — they miss multi-hop call chains, hidden temporal coupling between files that always change together, and the incident history behind why a guard exists.
    </p>
    <p>
      <strong>TraceGraph</strong> packs your repository's complete causal memory into a <strong>single portable Relate by Neo4j file (<code>.rl</code>)</strong> that lives right inside the repo. Zero Docker, zero database daemon, zero external API keys.
    </p>
    <div class="modal-grid">
      <div class="modal-box">
        <h4>6 Graph Node Types</h4>
        <p><code>File</code>, <code>Symbol</code>, <code>Commit</code>, <code>Incident</code>, <code>Decision</code>, <code>Test</code> — extracted from Python AST, Git history, and agent memory.</p>
      </div>
      <div class="modal-box">
        <h4>11 Causal Relationships</h4>
        <p><code>CALLS</code>, <code>DEFINES</code>, <code>IMPORTS</code>, <code>MODIFIED</code>, <code>CO_CHANGED</code>, <code>RAISED_IN</code>, <code>CAUSED_BY</code>, <code>ADDRESSED</code>, <code>COVERS</code>…</p>
      </div>
      <div class="modal-box">
        <h4>CLI + MCP + Web UI</h4>
        <p>Inspect with official <code>relate</code> CLI, expose to Claude/Cursor via stdio MCP server, or explore interactively right here.</p>
      </div>
    </div>
    <div class="section-title" style="margin-top:4px">Verify This Exact .rl File Locally with Relate CLI</div>
    <div class="code-block">relate info --database data/sample_tracegraph.rl --json
relate --database data/sample_tracegraph.rl --read-only \
  "MATCH (d:Decision)-[:ADDRESSED]->(i:Incident)-[:RAISED_IN]->(s:Symbol) RETURN d.id, i.id, s.name"</div>
    <div style="display:flex;gap:8px;justify-content:flex-end;flex-wrap:wrap">
      <button class="btn btn-tour" onclick="closeGuide(); startTour()">▶ Launch 3-Step Guided Demo</button>
      <a class="btn btn-ghost" href="https://github.com/682012/tracegraph" target="_blank" rel="noopener">View Source on GitHub ↗</a>
    </div>
  </div>
</div>

<script>
const COLORS = {
  File: '#38bdf8',
  Symbol: '#10b981',
  Commit: '#a78bfa',
  Incident: '#f43f5e',
  Decision: '#f59e0b',
  Test: '#14b8a6'
};
const PRESETS = [
  `MATCH (a:File)-[r:CO_CHANGED]->(b:File)\nOPTIONAL MATCH (a)-[imp:IMPORTS]-(b)\nRETURN a.path AS file_a, b.path AS file_b, r.count AS commits, r.coupling AS coupling, (imp IS NULL) AS hidden_coupling\nORDER BY r.coupling DESC`,
  `MATCH (d:Decision)-[:ADDRESSED]->(i:Incident)-[:RAISED_IN]->(s:Symbol)\nRETURN d.id AS decision, i.id AS incident, i.severity AS sev, s.name AS symbol, d.agent AS agent`,
  `MATCH (caller:Symbol)-[:CALLS]->(callee:Symbol)\nRETURN callee.name AS target, count(caller) AS callers, collect(caller.name) AS called_by\nORDER BY callers DESC`,
  `MATCH (d:Decision) RETURN d.id AS id, d.title AS title, d.agent AS agent, d.confidence AS conf ORDER BY d.created_at DESC`
];

const TOUR_STEPS = [
  {
    step: 'Step 1 of 3 · Blast Radius',
    text: 'Before an AI agent edits check_safe_alloc, TraceGraph traverses CALLS + hidden CO_CHANGED edges + linked Incidents in Relate, flagging a HIGH risk score (50) and highlighting every impacted node on the canvas.',
    run: () => { switchTab('blast'); quickBlast('check_safe_alloc'); }
  },
  {
    step: 'Step 2 of 3 · Causal Archaeology ("Why?")',
    text: 'Why does memory_banker contain that specific guard? TraceGraph follows Decision → Incident → Commit edges in ~3 ms so the agent reads DEC-201 and INC-1042 before touching a single line.',
    run: () => { switchTab('why'); quickWhy('memory_banker'); }
  },
  {
    step: 'Step 3 of 3 · Embedded Cypher 25 Console',
    text: 'Everything lives in one portable .rl file. Here we query hidden temporal coupling — files that co-changed across Git commits even though neither imports the other — in ~1.2 ms with zero server.',
    run: () => { switchTab('cypher'); presetCypher(0); runCypher(); }
  }
];

let graphData = { nodes: [], edges: [] };
let simNodes = [];
let simEdges = [];
let highlighted = new Set();
let activeFilter = null;
let showEdgeLabels = true;
let cam = { x: 0, y: 0, zoom: 1 };
let dragNode = null, panStart = null, hoveredNode = null, selectedNode = null;
let tourIdx = -1;

function openGuide() { document.getElementById('guideModal').classList.add('open'); }
function closeGuide() { document.getElementById('guideModal').classList.remove('open'); }

function startTour() {
  tourIdx = 0;
  document.getElementById('nodeCard').style.display = 'none';
  document.getElementById('tourBanner').classList.add('show');
  renderTourStep();
}
function closeTour() {
  tourIdx = -1;
  document.getElementById('tourBanner').classList.remove('show');
}
function stepTour(delta) {
  tourIdx += delta;
  if (tourIdx < 0) tourIdx = 0;
  if (tourIdx >= TOUR_STEPS.length) { closeTour(); return; }
  renderTourStep();
}
function renderTourStep() {
  const s = TOUR_STEPS[tourIdx];
  document.getElementById('tourStepLabel').textContent = s.step;
  document.getElementById('tourText').textContent = s.text;
  document.getElementById('tourPrevBtn').style.visibility = tourIdx === 0 ? 'hidden' : 'visible';
  document.getElementById('tourNextBtn').textContent = tourIdx === TOUR_STEPS.length - 1 ? 'Finish Tour ✓' : 'Next Step →';
  s.run();
}

function toggleLabelFilter(label) {
  activeFilter = (activeFilter === label) ? null : label;
  document.querySelectorAll('.legend-item').forEach(el => {
    const l = el.getAttribute('data-label');
    el.classList.toggle('active-filter', activeFilter === l);
    el.classList.toggle('dimmed', activeFilter !== null && activeFilter !== l);
  });
}

function toggleEdgeLabels() {
  showEdgeLabels = !showEdgeLabels;
  document.getElementById('edgeLabelsBtn').classList.toggle('on', showEdgeLabels);
}

function zoomBy(factor) {
  const canvas = document.getElementById('graphCanvas');
  const cx = canvas.clientWidth / 2, cy = canvas.clientHeight / 2;
  const newZoom = Math.min(2.6, Math.max(0.35, cam.zoom * factor));
  const ratio = newZoom / cam.zoom;
  cam.x = cx - (cx - cam.x) * ratio;
  cam.y = cy - (cy - cam.y) * ratio;
  cam.zoom = newZoom;
}

function fitView() {
  if (!simNodes.length) return;
  const canvas = document.getElementById('graphCanvas');
  const w = canvas.clientWidth || 800, h = canvas.clientHeight || 600;
  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
  for (const n of simNodes) {
    if (n.x < minX) minX = n.x;
    if (n.x > maxX) maxX = n.x;
    if (n.y < minY) minY = n.y;
    if (n.y > maxY) maxY = n.y;
  }
  const pad = 80;
  const spanX = Math.max(100, maxX - minX + pad * 2);
  const spanY = Math.max(100, maxY - minY + pad * 2);
  cam.zoom = Math.min(1.25, Math.min(w / spanX, h / spanY));
  const midX = (minX + maxX) / 2, midY = (minY + maxY) / 2;
  cam.x = w / 2 - midX * cam.zoom;
  cam.y = h / 2 - midY * cam.zoom;
}

function switchTab(name) {
  document.querySelectorAll('.tab').forEach((t, i) => {
    const ids = ['blast', 'why', 'cypher', 'record'];
    t.classList.toggle('active', ids[i] === name);
  });
  document.querySelectorAll('.panel-body').forEach(p => p.classList.remove('active'));
  document.getElementById('tab-' + name).classList.add('active');
}

async function loadAll() {
  const [ov, g] = await Promise.all([
    fetch('/api/overview').then(r => r.json()),
    fetch('/api/graph').then(r => r.json())
  ]);
  document.getElementById('statsBar').innerHTML =
    `<span class="stat-pill">Nodes <strong>${ov.total_nodes}</strong></span>` +
    `<span class="stat-pill">Edges <strong>${ov.total_edges}</strong></span>` +
    `<span class="stat-pill">Incidents <strong>${ov.node_counts.Incident || 0}</strong></span>` +
    `<span class="stat-pill">Decisions <strong>${ov.node_counts.Decision || 0}</strong></span>` +
    `<span class="stat-pill">Store <strong>${ov.db_path.split('/').pop()}</strong></span>`;
  initGraph(g);
}

function initGraph(g) {
  graphData = g;
  const canvas = document.getElementById('graphCanvas');
  const w = canvas.clientWidth || 800, h = canvas.clientHeight || 600;
  const cx = w / 2, cy = h / 2;
  const byId = {};
  simNodes = g.nodes.map((n, idx) => {
    const angle = (idx / Math.max(1, g.nodes.length)) * Math.PI * 2;
    const rad = n.label === 'File' ? 140 : n.label === 'Symbol' ? 230 : 300;
    const obj = { ...n, x: cx + Math.cos(angle) * rad, y: cy + Math.sin(angle) * rad, vx: 0, vy: 0 };
    byId[n.id] = obj;
    return obj;
  });
  simEdges = g.edges.map(e => ({ ...e, s: byId[e.source], t: byId[e.target] })).filter(e => e.s && e.t);
  for (let k = 0; k < 110; k++) stepPhysics();
  fitView();
}

function stepPhysics() {
  const N = simNodes.length;
  for (let i = 0; i < N; i++) {
    const a = simNodes[i];
    for (let j = i + 1; j < N; j++) {
      const b = simNodes[j];
      let dx = a.x - b.x, dy = a.y - b.y;
      let dist = Math.hypot(dx, dy) || 1;
      let rep = 3200 / (dist * dist);
      let fx = (dx / dist) * rep, fy = (dy / dist) * rep;
      a.vx += fx; a.vy += fy; b.vx -= fx; b.vy -= fy;
    }
  }
  for (const e of simEdges) {
    let dx = e.t.x - e.s.x, dy = e.t.y - e.s.y;
    let dist = Math.hypot(dx, dy) || 1;
    let targetLen = e.type === 'DEFINES' ? 92 : 145;
    let force = (dist - targetLen) * 0.018;
    let fx = (dx / dist) * force, fy = (dy / dist) * force;
    e.s.vx += fx; e.s.vy += fy; e.t.vx -= fx; e.t.vy -= fy;
  }
  const canvas = document.getElementById('graphCanvas');
  const cx = (canvas.clientWidth || 800) / 2, cy = (canvas.clientHeight || 600) / 2;
  for (const n of simNodes) {
    if (n === dragNode) continue;
    n.vx += (cx - n.x) * 0.002;
    n.vy += (cy - n.y) * 0.002;
    n.vx *= 0.82; n.vy *= 0.82;
    n.x += n.vx; n.y += n.vy;
  }
}

function isNodeEmphasized(n) {
  if (activeFilter && n.label !== activeFilter) return false;
  if (highlighted.size > 0 && !highlighted.has(n.id)) return false;
  return true;
}

function renderGraph() {
  const canvas = document.getElementById('graphCanvas');
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth, h = canvas.clientHeight;
  if (canvas.width !== Math.floor(w * dpr) || canvas.height !== Math.floor(h * dpr)) {
    canvas.width = Math.floor(w * dpr);
    canvas.height = Math.floor(h * dpr);
  }
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);

  ctx.save();
  ctx.translate(cam.x, cam.y);
  ctx.scale(cam.zoom, cam.zoom);

  // Edges
  for (const e of simEdges) {
    const active = isNodeEmphasized(e.s) && isNodeEmphasized(e.t);
    const isHi = highlighted.size > 0 && highlighted.has(e.s.id) && highlighted.has(e.t.id);
    ctx.beginPath();
    ctx.moveTo(e.s.x, e.s.y);
    ctx.lineTo(e.t.x, e.t.y);
    if (isHi) {
      ctx.strokeStyle = e.type === 'CO_CHANGED' ? 'rgba(245, 158, 11, 0.85)' :
                        e.type === 'RAISED_IN' || e.type === 'CAUSED_BY' ? 'rgba(244, 63, 94, 0.85)' :
                        'rgba(56, 189, 248, 0.85)';
      ctx.lineWidth = 2.1;
    } else if (active) {
      ctx.strokeStyle = 'rgba(148, 163, 184, 0.24)';
      ctx.lineWidth = 1.1;
    } else {
      ctx.strokeStyle = 'rgba(148, 163, 184, 0.06)';
      ctx.lineWidth = 0.8;
    }
    ctx.stroke();

    // Arrowhead
    const ang = Math.atan2(e.t.y - e.s.y, e.t.x - e.s.x);
    const rTarget = (e.t.label === 'File' ? 14 : 11) + 3;
    const ax = e.t.x - Math.cos(ang) * rTarget;
    const ay = e.t.y - Math.sin(ang) * rTarget;
    if (isHi || (active && cam.zoom > 0.72)) {
      ctx.beginPath();
      ctx.moveTo(ax, ay);
      ctx.lineTo(ax - Math.cos(ang - 0.35) * 6, ay - Math.sin(ang - 0.35) * 6);
      ctx.lineTo(ax - Math.cos(ang + 0.35) * 6, ay - Math.sin(ang + 0.35) * 6);
      ctx.closePath();
      ctx.fillStyle = ctx.strokeStyle;
      ctx.fill();
    }

    // Edge label on highlighted edges
    if (showEdgeLabels && isHi && cam.zoom > 0.6) {
      const mx = (e.s.x + e.t.x) / 2, my = (e.s.y + e.t.y) / 2;
      ctx.font = '600 8.5px -apple-system, sans-serif';
      ctx.fillStyle = 'rgba(226, 232, 240, 0.85)';
      ctx.textAlign = 'center';
      ctx.fillText(e.type, mx, my - 3);
    }
  }

  // Nodes
  for (const n of simNodes) {
    const color = COLORS[n.label] || '#94a3b8';
    const emph = isNodeEmphasized(n);
    const isHi = highlighted.has(n.id);
    const isHov = hoveredNode === n || selectedNode === n;
    const r = (n.label === 'File' ? 14 : n.label === 'Incident' || n.label === 'Decision' ? 12 : 10) + (isHi ? 2.5 : 0);

    ctx.save();
    ctx.globalAlpha = emph ? 1 : 0.16;

    if (isHi || isHov) {
      ctx.beginPath();
      ctx.arc(n.x, n.y, r + 7, 0, Math.PI * 2);
      ctx.fillStyle = isHov ? 'rgba(255, 255, 255, 0.14)' : 'rgba(56, 189, 248, 0.2)';
      ctx.fill();
    }

    ctx.beginPath();
    ctx.arc(n.x, n.y, r, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.fill();
    ctx.lineWidth = isHov ? 2.5 : isHi ? 2 : 1.2;
    ctx.strokeStyle = isHov ? '#ffffff' : '#060a12';
    ctx.stroke();

    ctx.font = (isHi || isHov ? '700 ' : '500 ') + '10.5px -apple-system, sans-serif';
    ctx.fillStyle = emph ? '#e2e8f0' : 'rgba(226, 232, 240, 0.35)';
    ctx.textAlign = 'center';
    const shortTitle = (n.title || n.id).slice(0, 24);
    ctx.fillText(shortTitle, n.x, n.y + r + 13);
    ctx.restore();
  }

  ctx.restore();
  requestAnimationFrame(renderGraph);
}

function screenToWorld(mx, my) {
  return { x: (mx - cam.x) / cam.zoom, y: (my - cam.y) / cam.zoom };
}
function hitNode(mx, my) {
  const p = screenToWorld(mx, my);
  for (let i = simNodes.length - 1; i >= 0; i--) {
    const n = simNodes[i];
    if (Math.hypot(n.x - p.x, n.y - p.y) < 18) return n;
  }
  return null;
}

const canvasEl = document.getElementById('graphCanvas');
canvasEl.addEventListener('mousedown', e => {
  const rect = canvasEl.getBoundingClientRect();
  const mx = e.clientX - rect.left, my = e.clientY - rect.top;
  const hit = hitNode(mx, my);
  if (hit) {
    dragNode = hit;
    selectedNode = hit;
    showNodeCard(hit);
  } else {
    panStart = { x: e.clientX - cam.x, y: e.clientY - cam.y };
  }
});
window.addEventListener('mousemove', e => {
  const rect = canvasEl.getBoundingClientRect();
  const mx = e.clientX - rect.left, my = e.clientY - rect.top;
  if (dragNode) {
    const p = screenToWorld(mx, my);
    dragNode.x = p.x; dragNode.y = p.y;
  } else if (panStart) {
    cam.x = e.clientX - panStart.x; cam.y = e.clientY - panStart.y;
  } else if (mx >= 0 && my >= 0 && mx <= rect.width && my <= rect.height) {
    hoveredNode = hitNode(mx, my);
    canvasEl.style.cursor = hoveredNode ? 'pointer' : 'grab';
  }
});
window.addEventListener('mouseup', () => { dragNode = null; panStart = null; });
canvasEl.addEventListener('wheel', e => {
  e.preventDefault();
  const rect = canvasEl.getBoundingClientRect();
  const mx = e.clientX - rect.left, my = e.clientY - rect.top;
  const factor = e.deltaY < 0 ? 1.12 : 0.89;
  const newZoom = Math.min(2.6, Math.max(0.35, cam.zoom * factor));
  const ratio = newZoom / cam.zoom;
  cam.x = mx - (mx - cam.x) * ratio;
  cam.y = my - (my - cam.y) * ratio;
  cam.zoom = newZoom;
}, { passive: false });

function showNodeCard(n) {
  closeTour();
  const card = document.getElementById('nodeCard');
  const pillClass = n.label === 'Incident' ? 'pill-rose' : n.label === 'Decision' ? 'pill-amber' :
                    n.label === 'Symbol' ? 'pill-emerald' : n.label === 'Commit' ? 'pill-violet' :
                    n.label === 'Test' ? 'pill-teal' : 'pill-cyan';
  const qTarget = (n.meta && (n.meta.name || n.meta.path || n.meta.id)) || n.title;
  card.style.display = 'block';
  card.innerHTML =
    `<div class="node-card-head">` +
      `<div><span class="pill ${pillClass}">${n.label}</span><h4>${n.title}</h4></div>` +
      `<button class="tool-btn" onclick="document.getElementById('nodeCard').style.display='none'">✕</button>` +
    `</div>` +
    `<pre>${JSON.stringify(n.meta || {}, null, 2)}</pre>` +
    `<div class="node-card-actions">` +
      `<button class="btn" onclick="switchTab('blast'); quickBlast(${JSON.stringify(qTarget)})">Analyze Blast Radius</button>` +
      `<button class="btn btn-ghost" onclick="switchTab('why'); quickWhy(${JSON.stringify(qTarget)})">Trace Why</button>` +
    `</div>`;
}

function quickBlast(q) { document.getElementById('blastInput').value = q; runBlast(); }
async function runBlast() {
  const q = document.getElementById('blastInput').value.trim();
  if (!q) return;
  const d = await fetch('/api/blast?q=' + encodeURIComponent(q)).then(r => r.json());
  highlighted = new Set();
  (d.matched_symbols || []).forEach(s => { highlighted.add('Symbol:' + s.id); highlighted.add('File:' + s.file_path); });
  (d.upstream_callers || []).forEach(c => { highlighted.add('Symbol:' + c.caller_id); highlighted.add('File:' + c.caller_file); });
  (d.hidden_co_changes || []).forEach(h => { highlighted.add('File:' + h.source_file); highlighted.add('File:' + h.coupled_file); });
  (d.related_incidents || []).forEach(i => highlighted.add('Incident:' + i.id));
  (d.related_decisions || []).forEach(dec => highlighted.add('Decision:' + dec.id));
  (d.covering_tests || []).forEach(t => highlighted.add('Test:' + t.id));

  const barColor = d.risk_level === 'CRITICAL' ? '#f43f5e' : d.risk_level === 'HIGH' ? '#f59e0b' :
                   d.risk_level === 'MEDIUM' ? '#38bdf8' : '#10b981';

  let html = `
    <div class="risk-box">
      <div class="risk-top">
        <div>
          <div style="font-size:11px;color:var(--muted);margin-bottom:3px">Blast Radius Risk · <strong style="color:var(--cyan)">${d.elapsed_ms} ms</strong> in Relate</div>
          <div class="risk-score risk-${d.risk_level}">${d.risk_level} <span style="font-size:15px;opacity:0.8">(${d.risk_score}/100)</span></div>
        </div>
        <span class="pill pill-cyan">${(d.matched_symbols || []).length} target(s)</span>
      </div>
      <div class="risk-bar-bg"><div class="risk-bar-fill" style="width:${Math.min(100, d.risk_score)}%;background:${barColor}"></div></div>
    </div>`;

  html += `<div class="section-title"><span>Upstream Callers</span><span>${(d.upstream_callers || []).length}</span></div>`;
  html += (d.upstream_callers || []).map(c =>
    `<div class="card"><div class="title"><span class="pill pill-emerald">${c.hops} hop</span>${c.caller_name}</div><div class="sub">${c.caller_file}</div></div>`
  ).join('') || `<div class="card sub">No upstream callers matched.</div>`;

  html += `<div class="section-title"><span>Hidden Temporal Co-Change</span><span>${(d.hidden_co_changes || []).length}</span></div>`;
  html += (d.hidden_co_changes || []).map(h =>
    `<div class="card"><div class="title"><span class="pill pill-amber">${h.co_change_count}× (${Math.round(h.coupling * 100)}%)</span>${h.coupled_file}</div><div class="sub">Co-changed with ${h.source_file} without static IMPORTS</div></div>`
  ).join('') || `<div class="card sub">No hidden co-change pairs.</div>`;

  html += `<div class="section-title"><span>Past Incidents &amp; Decisions</span><span>${(d.related_incidents || []).length + (d.related_decisions || []).length}</span></div>`;
  html += (d.related_incidents || []).map(i =>
    `<div class="card"><div class="title"><span class="pill pill-rose">${i.id}</span>${i.title}</div><div class="sub">${i.root_cause}</div></div>`
  ).join('');
  html += (d.related_decisions || []).map(dec =>
    `<div class="card"><div class="title"><span class="pill pill-amber">${dec.id}</span>${dec.title}</div><div class="sub">${dec.rationale}</div></div>`
  ).join('');
  if (!(d.related_incidents || []).length && !(d.related_decisions || []).length) {
    html += `<div class="card sub">No incidents or decisions linked to this target.</div>`;
  }

  html += `<div class="section-title"><span>Covering Tests</span><span>${(d.covering_tests || []).length}</span></div>`;
  html += (d.covering_tests || []).map(t =>
    `<div class="card"><div class="title"><span class="pill pill-teal">${t.status || 'pass'}</span>${t.name}</div><div class="sub">${t.file_path}</div></div>`
  ).join('') || `<div class="card sub">No covering tests recorded.</div>`;

  document.getElementById('blastOut').innerHTML = html;
}

function quickWhy(q) { document.getElementById('whyInput').value = q; runWhy(); }
async function runWhy() {
  const q = document.getElementById('whyInput').value.trim();
  if (!q) return;
  const d = await fetch('/api/why?q=' + encodeURIComponent(q)).then(r => r.json());
  highlighted = new Set();
  (d.decisions || []).forEach(dec => highlighted.add('Decision:' + dec.id));
  (d.incidents || []).forEach(i => {
    highlighted.add('Incident:' + i.id);
    if (i.symbol_id) highlighted.add('Symbol:' + i.symbol_id);
  });
  (d.commits || []).forEach(c => {
    highlighted.add('Commit:' + c.hash);
    if (c.file_path) highlighted.add('File:' + c.file_path);
  });

  let html = `<div style="font-size:11px;color:var(--muted);margin-bottom:8px">Causal trace for <strong style="color:#fff">${d.query}</strong> · <strong style="color:var(--cyan)">${d.elapsed_ms} ms</strong> in Relate</div>`;
  html += `<div class="section-title"><span>Architectural Decisions</span><span>${d.decisions.length}</span></div>`;
  html += d.decisions.map(dec =>
    `<div class="card"><div class="title"><span class="pill pill-amber">${dec.id}</span>${dec.title}</div><div class="sub">${dec.rationale}<br><span style="color:#cbd5e1">Agent: ${dec.agent} · Trade-offs: ${dec.trade_offs || '—'}</span></div></div>`
  ).join('') || `<div class="card sub">No matching decisions.</div>`;

  html += `<div class="section-title"><span>Historical Incidents</span><span>${d.incidents.length}</span></div>`;
  html += d.incidents.map(i =>
    `<div class="card"><div class="title"><span class="pill pill-rose">${i.id}</span>${i.title}</div><div class="sub">${i.root_cause}</div></div>`
  ).join('') || `<div class="card sub">No matching incidents.</div>`;

  html += `<div class="section-title"><span>Git Commits</span><span>${d.commits.length}</span></div>`;
  html += d.commits.map(c =>
    `<div class="card"><div class="title"><span class="pill pill-violet">${c.hash}</span>${c.message}</div><div class="sub">${c.author} · ${c.file_path} (+${c.additions}/-${c.deletions})</div></div>`
  ).join('') || `<div class="card sub">No matching commits.</div>`;

  document.getElementById('whyOut').innerHTML = html;
}

function presetCypher(idx) { document.getElementById('cypherInput').value = PRESETS[idx]; }
async function runCypher() {
  const cypher = document.getElementById('cypherInput').value;
  const res = await fetch('/api/cypher', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ cypher })
  }).then(r => r.json());
  if (res.error) {
    document.getElementById('cypherMeta').textContent = 'Query Error';
    document.getElementById('cypherOut').innerHTML = `<div class="card" style="color:var(--rose);margin:8px">${res.error}</div>`;
    return;
  }
  document.getElementById('cypherMeta').innerHTML = `<strong style="color:var(--cyan)">${res.rows.length} rows</strong> · ${res.elapsed_ms} ms`;
  if (!res.rows.length) {
    document.getElementById('cypherOut').innerHTML = `<div class="card sub" style="margin:8px">0 rows returned.</div>`;
    return;
  }
  const cols = Object.keys(res.rows[0]);
  let tbl = `<table><thead><tr>${cols.map(c => `<th>${c}</th>`).join('')}</tr></thead><tbody>`;
  for (const row of res.rows) {
    tbl += `<tr>${cols.map(c => `<td>${typeof row[c] === 'object' ? JSON.stringify(row[c]) : String(row[c])}</td>`).join('')}</tr>`;
  }
  tbl += `</tbody></table>`;
  document.getElementById('cypherOut').innerHTML = tbl;
}

async function submitDecision() {
  const title = document.getElementById('decTitle').value.trim();
  const rationale = document.getElementById('decRationale').value.trim();
  const trade_offs = document.getElementById('decTradeoffs').value.trim();
  const sym = document.getElementById('decSymbol').value.trim();
  const agent = document.getElementById('decAgent').value.trim() || 'tracegraph-ui-agent';
  const statusEl = document.getElementById('decStatus');
  if (!title || !rationale) {
    statusEl.style.color = 'var(--rose)';
    statusEl.textContent = 'Title and rationale are required.';
    return;
  }
  const res = await fetch('/api/decision', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title, rationale, trade_offs, agent, symbol_ids: sym ? [sym] : [] })
  }).then(r => r.json());
  if (res.error) {
    statusEl.style.color = 'var(--rose)';
    statusEl.textContent = res.error;
  } else {
    statusEl.style.color = 'var(--emerald)';
    statusEl.textContent = `✓ Persisted ${res.decision_id} to .rl store (ACID commit). Graph refreshed.`;
    document.getElementById('decTitle').value = '';
    document.getElementById('decRationale').value = '';
    await loadAll();
  }
}

loadAll().then(() => { runBlast(); requestAnimationFrame(renderGraph); });
</script>
</body>
</html>
"""


def serve_ui(db_path: str, host: str = "127.0.0.1", port: int = 8765) -> None:
    """Start single-threaded HTTPServer (Relate connections are thread-affine)."""
    store = TraceGraphStore(db_path)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:
            pass

        def _send_json(self, obj, status: int = 200) -> None:
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            if parsed.path in ("/", "/index.html"):
                body = HTML_PAGE.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif parsed.path == "/demo.mp4":
                mp4_path = Path(__file__).resolve().parent.parent / "docs" / "demo.mp4"
                if mp4_path.exists():
                    data = mp4_path.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Content-Disposition", "inline; filename=tracegraph_demo.mp4")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                else:
                    self._send_json({"error": "demo.mp4 not found"}, 404)
            elif parsed.path == "/api/overview":
                self._send_json(store.get_overview())
            elif parsed.path == "/api/graph":
                self._send_json(store.export_subgraph())
            elif parsed.path == "/api/blast":
                q = (qs.get("q") or [""])[0]
                self._send_json(store.blast_radius(q))
            elif parsed.path == "/api/why":
                q = (qs.get("q") or [""])[0]
                self._send_json(store.causal_archaeology(q))
            elif parsed.path == "/api/hotspots":
                self._send_json({"hotspots": store.co_change_hotspots()})
            else:
                self._send_json({"error": "Not found"}, 404)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8") if length else "{}"
            payload = json.loads(raw)
            if parsed.path == "/api/cypher":
                try:
                    rows, stats, elapsed_ms = store.execute(payload.get("cypher", ""), payload.get("params") or {})
                    self._send_json({"rows": rows, "stats": stats, "elapsed_ms": elapsed_ms})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, 400)
            elif parsed.path == "/api/decision":
                try:
                    res = store.record_decision(
                        title=payload["title"],
                        rationale=payload["rationale"],
                        trade_offs=payload.get("trade_offs", ""),
                        agent=payload.get("agent", "tracegraph-ui"),
                        symbol_ids=payload.get("symbol_ids"),
                    )
                    self._send_json(res)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, 400)
            else:
                self._send_json({"error": "Not found"}, 404)

    server = HTTPServer((host, port), Handler)
    print(f"TraceGraph UI running at http://{host}:{port}  (Relate store: {db_path})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        store.close()
        server.server_close()
