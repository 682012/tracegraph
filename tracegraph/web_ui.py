"""Zero-build interactive Causal Graph Explorer web UI backed by Relate (.rl)."""

from __future__ import annotations

import json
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
    --bg: #080d16;
    --panel: #0f172a;
    --panel2: #162033;
    --border: #1e293b;
    --text: #e2e8f0;
    --muted: #94a3b8;
    --cyan: #38bdf8;
    --emerald: #10b981;
    --amber: #f59e0b;
    --rose: #f43f5e;
    --violet: #a78bfa;
    --teal: #14b8a6;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
    background: var(--bg);
    color: var(--text);
    height: 100vh;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }
  header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 10px 20px;
    background: var(--panel);
    border-bottom: 1px solid var(--border);
  }
  .brand {
    display: flex;
    align-items: center;
    gap: 10px;
    font-weight: 700;
    font-size: 16px;
    letter-spacing: -0.02em;
  }
  .badge {
    font-size: 11px;
    font-weight: 600;
    padding: 3px 8px;
    border-radius: 999px;
    background: rgba(56, 189, 248, 0.14);
    color: var(--cyan);
    border: 1px solid rgba(56, 189, 248, 0.3);
  }
  .stats-bar {
    display: flex;
    gap: 14px;
    font-size: 12px;
    color: var(--muted);
  }
  .stats-bar strong { color: var(--text); }
  main {
    flex: 1;
    display: grid;
    grid-template-columns: 1fr 440px;
    overflow: hidden;
  }
  .graph-stage {
    position: relative;
    background: radial-gradient(circle at 30% 25%, #111c33 0%, #080d16 70%);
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
    gap: 8px;
    background: rgba(15, 23, 42, 0.85);
    backdrop-filter: blur(8px);
    padding: 8px 12px;
    border-radius: 10px;
    border: 1px solid var(--border);
    font-size: 11px;
  }
  .legend-item { display: flex; align-items: center; gap: 5px; }
  .dot { width: 9px; height: 9px; border-radius: 50%; display: inline-block; }
  .node-card {
    position: absolute;
    left: 14px;
    bottom: 14px;
    max-width: 420px;
    background: rgba(15, 23, 42, 0.94);
    backdrop-filter: blur(10px);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 12px 14px;
    font-size: 12px;
    display: none;
  }
  .node-card h4 { font-size: 13px; margin-bottom: 6px; color: var(--cyan); }
  .node-card pre {
    background: #0b1120;
    padding: 8px;
    border-radius: 8px;
    font-size: 11px;
    color: #cbd5e1;
    overflow-x: auto;
    margin: 6px 0;
  }
  .sidebar {
    background: var(--panel);
    border-left: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }
  .tabs {
    display: flex;
    border-bottom: 1px solid var(--border);
    background: #0b1220;
  }
  .tab {
    flex: 1;
    padding: 10px 6px;
    text-align: center;
    font-size: 12px;
    font-weight: 600;
    color: var(--muted);
    cursor: pointer;
    border-bottom: 2px solid transparent;
  }
  .tab.active { color: var(--cyan); border-bottom-color: var(--cyan); background: var(--panel); }
  .panel-body {
    flex: 1;
    overflow-y: auto;
    padding: 14px;
    display: none;
  }
  .panel-body.active { display: block; }
  .input-row { display: flex; gap: 8px; margin-bottom: 12px; }
  input, textarea, select {
    width: 100%;
    background: #0b1120;
    border: 1px solid var(--border);
    color: var(--text);
    border-radius: 8px;
    padding: 8px 10px;
    font-size: 12px;
    font-family: inherit;
  }
  textarea { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
  button {
    background: var(--cyan);
    color: #082f49;
    border: none;
    border-radius: 8px;
    padding: 8px 12px;
    font-size: 12px;
    font-weight: 700;
    cursor: pointer;
    white-space: nowrap;
  }
  button.secondary {
    background: var(--panel2);
    color: var(--text);
    border: 1px solid var(--border);
    font-weight: 600;
  }
  .chips { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 12px; }
  .chip {
    font-size: 11px;
    padding: 4px 8px;
    border-radius: 6px;
    background: var(--panel2);
    border: 1px solid var(--border);
    color: #cbd5e1;
    cursor: pointer;
  }
  .chip:hover { border-color: var(--cyan); color: var(--cyan); }
  .risk-box {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 12px;
    border-radius: 10px;
    background: var(--panel2);
    border: 1px solid var(--border);
    margin-bottom: 12px;
  }
  .risk-score { font-size: 26px; font-weight: 800; }
  .risk-CRITICAL { color: var(--rose); }
  .risk-HIGH { color: var(--amber); }
  .risk-MEDIUM { color: var(--cyan); }
  .risk-LOW { color: var(--emerald); }
  .section-title {
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--muted);
    margin: 12px 0 6px;
  }
  .card {
    background: #0b1120;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 9px 11px;
    margin-bottom: 7px;
    font-size: 12px;
  }
  .card .title { font-weight: 600; color: var(--text); margin-bottom: 3px; }
  .card .sub { font-size: 11px; color: var(--muted); line-height: 1.4; }
  .pill {
    display: inline-block;
    font-size: 10px;
    font-weight: 700;
    padding: 2px 6px;
    border-radius: 4px;
    margin-right: 4px;
  }
  .pill-rose { background: rgba(244, 63, 94, 0.16); color: var(--rose); }
  .pill-amber { background: rgba(245, 158, 11, 0.16); color: var(--amber); }
  .pill-emerald { background: rgba(16, 185, 129, 0.16); color: var(--emerald); }
  .pill-cyan { background: rgba(56, 189, 248, 0.16); color: var(--cyan); }
  .pill-violet { background: rgba(167, 139, 250, 0.16); color: var(--violet); }
  .table-wrap { overflow-x: auto; max-height: 360px; }
  table { width: 100%; border-collapse: collapse; font-size: 11px; }
  th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid var(--border); }
  th { color: var(--cyan); background: #0b1120; position: sticky; top: 0; }
</style>
</head>
<body>
<header>
  <div class="brand">
    <span>⚡ TraceGraph</span>
    <span class="badge">Relate by Neo4j · Single-File .rl</span>
  </div>
  <div class="stats-bar" id="statsBar">Loading Relate store...</div>
</header>
<main>
  <div class="graph-stage">
    <canvas id="graphCanvas"></canvas>
    <div class="legend">
      <div class="legend-item"><span class="dot" style="background:#38bdf8"></span>File</div>
      <div class="legend-item"><span class="dot" style="background:#10b981"></span>Symbol</div>
      <div class="legend-item"><span class="dot" style="background:#a78bfa"></span>Commit</div>
      <div class="legend-item"><span class="dot" style="background:#f43f5e"></span>Incident</div>
      <div class="legend-item"><span class="dot" style="background:#f59e0b"></span>Decision</div>
      <div class="legend-item"><span class="dot" style="background:#14b8a6"></span>Test</div>
    </div>
    <div class="node-card" id="nodeCard"></div>
  </div>
  <aside class="sidebar">
    <div class="tabs">
      <div class="tab active" onclick="switchTab('blast')">Blast Radius</div>
      <div class="tab" onclick="switchTab('why')">Why / History</div>
      <div class="tab" onclick="switchTab('cypher')">Cypher Console</div>
      <div class="tab" onclick="switchTab('record')">+ Decision</div>
    </div>

    <div id="tab-blast" class="panel-body active">
      <div class="input-row">
        <input id="blastInput" value="check_safe_alloc" placeholder="Symbol or file path...">
        <button onclick="runBlast()">Analyze</button>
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
      <div class="input-row">
        <input id="whyInput" value="memory_banker" placeholder="File, symbol, or keyword...">
        <button onclick="runWhy()">Trace</button>
      </div>
      <div class="chips">
        <span class="chip" onclick="quickWhy('memory_banker')">memory_banker</span>
        <span class="chip" onclick="quickWhy('billing')">billing</span>
        <span class="chip" onclick="quickWhy('preemption')">preemption</span>
      </div>
      <div id="whyOut"></div>
    </div>

    <div id="tab-cypher" class="panel-body">
      <div class="chips">
        <span class="chip" onclick="presetCypher(0)">Hidden Co-Change</span>
        <span class="chip" onclick="presetCypher(1)">Incident Chains</span>
        <span class="chip" onclick="presetCypher(2)">Call Hotspots</span>
        <span class="chip" onclick="presetCypher(3)">All Decisions</span>
      </div>
      <textarea id="cypherInput" rows="5">MATCH (a:File)-[r:CO_CHANGED]->(b:File)
OPTIONAL MATCH (a)-[imp:IMPORTS]-(b)
RETURN a.path AS file_a, b.path AS file_b, r.count AS commits, r.coupling AS coupling, (imp IS NULL) AS hidden_coupling
ORDER BY r.coupling DESC</textarea>
      <div class="input-row" style="margin-top:8px">
        <button onclick="runCypher()">Run Cypher in Relate</button>
        <span id="cypherMeta" style="font-size:11px;color:var(--muted);align-self:center"></span>
      </div>
      <div id="cypherOut" class="table-wrap"></div>
    </div>

    <div id="tab-record" class="panel-body">
      <div class="section-title" style="margin-top:0">Persist Agent Decision (Live Relate Transaction)</div>
      <div style="display:flex;flex-direction:column;gap:8px">
        <input id="decTitle" placeholder="Decision title (e.g., Add circuit breaker on webhook retries)">
        <textarea id="decRationale" rows="3" placeholder="Rationale: why this design was chosen..."></textarea>
        <input id="decTradeoffs" placeholder="Trade-offs (optional)">
        <input id="decSymbol" value="src/billing/ledger.py::commit_charge" placeholder="Linked Symbol ID (optional)">
        <input id="decAgent" value="tracegraph-ui-agent" placeholder="Agent name">
        <button onclick="submitDecision()">Commit to .rl Store</button>
        <div id="decStatus" style="font-size:12px;color:var(--emerald)"></div>
      </div>
    </div>
  </aside>
</main>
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

let graphData = { nodes: [], edges: [] };
let simNodes = [];
let simEdges = [];
let highlighted = new Set();
let cam = { x: 0, y: 0, zoom: 1 };
let dragNode = null, panStart = null;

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
    `<span>Nodes: <strong>${ov.total_nodes}</strong></span>` +
    `<span>Edges: <strong>${ov.total_edges}</strong></span>` +
    `<span>Incidents: <strong>${ov.node_counts.Incident}</strong></span>` +
    `<span>Decisions: <strong>${ov.node_counts.Decision}</strong></span>` +
    `<span>Store: <strong>${ov.db_path.split('/').pop()}</strong></span>`;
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
    const rad = n.label === 'File' ? 140 : n.label === 'Symbol' ? 220 : 290;
    const obj = { ...n, x: cx + Math.cos(angle) * rad, y: cy + Math.sin(angle) * rad, vx: 0, vy: 0 };
    byId[n.id] = obj;
    return obj;
  });
  simEdges = g.edges.map(e => ({ ...e, s: byId[e.source], t: byId[e.target] })).filter(e => e.s && e.t);
  for (let k = 0; k < 90; k++) stepPhysics();
}

function stepPhysics() {
  const N = simNodes.length;
  for (let i = 0; i < N; i++) {
    const a = simNodes[i];
    for (let j = i + 1; j < N; j++) {
      const b = simNodes[j];
      let dx = a.x - b.x, dy = a.y - b.y;
      let d2 = dx * dx + dy * dy + 1;
      let f = 2200 / d2;
      let d = Math.sqrt(d2);
      a.vx += (dx / d) * f; a.vy += (dy / d) * f;
      b.vx -= (dx / d) * f; b.vy -= (dy / d) * f;
    }
  }
  for (const e of simEdges) {
    const dx = e.t.x - e.s.x, dy = e.t.y - e.s.y;
    const d = Math.sqrt(dx * dx + dy * dy) || 1;
    const targetLen = e.type === 'DEFINES' ? 85 : 130;
    const f = (d - targetLen) * 0.018;
    e.s.vx += (dx / d) * f; e.s.vy += (dy / d) * f;
    e.t.vx -= (dx / d) * f; e.t.vy -= (dy / d) * f;
  }
  const canvas = document.getElementById('graphCanvas');
  const cx = (canvas.clientWidth || 800) / 2, cy = (canvas.clientHeight || 600) / 2;
  for (const n of simNodes) {
    if (n === dragNode) continue;
    n.vx += (cx - n.x) * 0.002;
    n.vy += (cy - n.y) * 0.002;
    n.vx *= 0.85; n.vy *= 0.85;
    n.x += n.vx; n.y += n.vy;
  }
}

function renderGraph() {
  const canvas = document.getElementById('graphCanvas');
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth, h = canvas.clientHeight;
  if (canvas.width !== w * dpr || canvas.height !== h * dpr) {
    canvas.width = w * dpr; canvas.height = h * dpr;
  }
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  ctx.save();
  ctx.translate(cam.x, cam.y);
  ctx.scale(cam.zoom, cam.zoom);

  for (const e of simEdges) {
    const hi = highlighted.size === 0 || (highlighted.has(e.source) && highlighted.has(e.target));
    ctx.beginPath();
    ctx.moveTo(e.s.x, e.s.y);
    ctx.lineTo(e.t.x, e.t.y);
    ctx.strokeStyle = e.type === 'CO_CHANGED' ? 'rgba(245,158,11,0.55)' : e.type === 'RAISED_IN' ? 'rgba(244,63,94,0.6)' : hi ? 'rgba(148,163,184,0.38)' : 'rgba(148,163,184,0.08)';
    ctx.lineWidth = e.type === 'CO_CHANGED' ? 2 : 1.1;
    if (e.type === 'CO_CHANGED') ctx.setLineDash([5, 4]); else ctx.setLineDash([]);
    ctx.stroke();
  }
  ctx.setLineDash([]);

  for (const n of simNodes) {
    const hi = highlighted.size === 0 || highlighted.has(n.id);
    const r = n.label === 'Incident' || n.label === 'Decision' ? 11 : n.label === 'File' ? 10 : 8;
    ctx.beginPath();
    ctx.arc(n.x, n.y, r, 0, Math.PI * 2);
    ctx.fillStyle = COLORS[n.label] || '#94a3b8';
    ctx.globalAlpha = hi ? 1 : 0.2;
    ctx.fill();
    ctx.lineWidth = hi && highlighted.has(n.id) ? 2.5 : 1;
    ctx.strokeStyle = '#ffffff';
    ctx.stroke();
    ctx.font = '11px Inter, sans-serif';
    ctx.fillStyle = '#e2e8f0';
    ctx.fillText(n.title, n.x + r + 4, n.y + 4);
  }
  ctx.globalAlpha = 1;
  ctx.restore();
  stepPhysics();
  requestAnimationFrame(renderGraph);
}

const canvasEl = document.getElementById('graphCanvas');
function toWorld(ev) {
  const rect = canvasEl.getBoundingClientRect();
  return { x: (ev.clientX - rect.left - cam.x) / cam.zoom, y: (ev.clientY - rect.top - cam.y) / cam.zoom };
}
canvasEl.addEventListener('mousedown', ev => {
  const p = toWorld(ev);
  dragNode = simNodes.find(n => Math.hypot(n.x - p.x, n.y - p.y) < 15) || null;
  if (dragNode) showNodeCard(dragNode);
  else panStart = { x: ev.clientX - cam.x, y: ev.clientY - cam.y };
});
window.addEventListener('mousemove', ev => {
  if (dragNode) { const p = toWorld(ev); dragNode.x = p.x; dragNode.y = p.y; }
  else if (panStart) { cam.x = ev.clientX - panStart.x; cam.y = ev.clientY - panStart.y; }
});
window.addEventListener('mouseup', () => { dragNode = null; panStart = null; });
canvasEl.addEventListener('wheel', ev => {
  ev.preventDefault();
  const f = ev.deltaY < 0 ? 1.1 : 0.9;
  cam.zoom = Math.max(0.35, Math.min(2.5, cam.zoom * f));
}, { passive: false });

function showNodeCard(n) {
  const card = document.getElementById('nodeCard');
  card.style.display = 'block';
  const q = n.meta.symbol_id || n.meta.path || n.title;
  card.innerHTML = `<h4>[${n.label}] ${n.title}</h4><pre>${JSON.stringify(n.meta, null, 2)}</pre>` +
    `<div style="display:flex;gap:8px"><button onclick="quickBlast('${q.replace(/'/g,"")}')">Blast Radius</button>` +
    `<button class="secondary" onclick="document.getElementById('nodeCard').style.display='none'">Close</button></div>`;
}

function quickBlast(q) { document.getElementById('blastInput').value = q; switchTab('blast'); runBlast(); }
function quickWhy(q) { document.getElementById('whyInput').value = q; switchTab('why'); runWhy(); }
function presetCypher(i) { document.getElementById('cypherInput').value = PRESETS[i]; runCypher(); }

async function runBlast() {
  const q = document.getElementById('blastInput').value.trim();
  if (!q) return;
  const d = await fetch('/api/blast?q=' + encodeURIComponent(q)).then(r => r.json());
  highlighted = new Set();
  (d.matched_symbols || []).forEach(s => highlighted.add('Symbol:' + s.id));
  (d.matched_files || []).forEach(f => highlighted.add('File:' + f.path));
  (d.upstream_callers || []).forEach(c => highlighted.add('Symbol:' + c.id));
  (d.co_changed_files || []).forEach(f => highlighted.add('File:' + f.path));
  (d.historical_incidents || []).forEach(i => highlighted.add('Incident:' + i.id));
  (d.recommended_tests || []).forEach(t => highlighted.add('Test:' + t.id));

  let html = `<div class="risk-box"><div><div style="font-size:11px;color:var(--muted)">BLAST RADIUS RISK · ${d.elapsed_ms} ms</div>` +
    `<div class="risk-score risk-${d.risk_level}">${d.risk_score}/100 · ${d.risk_level}</div></div>` +
    `<button class="secondary" onclick="highlighted.clear()">Reset Highlight</button></div>`;

  html += `<div class="section-title">Upstream Callers (${d.upstream_callers.length})</div>`;
  html += d.upstream_callers.map(c => `<div class="card"><div class="title"><span class="pill pill-emerald">${c.distance}-hop</span>${c.name}</div><div class="sub">${c.file_path}</div></div>`).join('') || `<div class="card sub">No upstream callers</div>`;

  html += `<div class="section-title">Temporal Co-Change Coupling (${d.co_changed_files.length})</div>`;
  html += d.co_changed_files.map(c => `<div class="card"><div class="title">${c.hidden_coupling ? '<span class="pill pill-rose">HIDDEN COUPLING</span>' : '<span class="pill pill-cyan">IMPORTED</span>'}${c.path}</div><div class="sub">Co-changed ${c.co_change_count}x · coupling ${(c.coupling*100).toFixed(0)}%</div></div>`).join('') || `<div class="card sub">No co-change partners</div>`;

  html += `<div class="section-title">Past Incidents (${d.historical_incidents.length})</div>`;
  html += d.historical_incidents.map(i => `<div class="card"><div class="title"><span class="pill pill-rose">${i.severity}</span>${i.id}: ${i.title}</div><div class="sub">${i.root_cause}</div></div>`).join('') || `<div class="card sub">No incidents linked</div>`;

  html += `<div class="section-title">Recommended Tests (${d.recommended_tests.length})</div>`;
  html += d.recommended_tests.map(t => `<div class="card"><div class="title"><span class="pill pill-emerald">${t.status}</span>${t.name}</div><div class="sub">${t.file_path}</div></div>`).join('') || `<div class="card sub">No covering tests found</div>`;

  document.getElementById('blastOut').innerHTML = html;
}

async function runWhy() {
  const q = document.getElementById('whyInput').value.trim();
  if (!q) return;
  const d = await fetch('/api/why?q=' + encodeURIComponent(q)).then(r => r.json());
  let html = `<div class="section-title">Agent & Architecture Decisions (${d.decisions.length}) · ${d.elapsed_ms} ms</div>`;
  html += d.decisions.map(x => `<div class="card"><div class="title"><span class="pill pill-amber">${x.id}</span>${x.title}</div><div class="sub">${x.rationale}<br><strong>Trade-offs:</strong> ${x.trade_offs || 'n/a'} · <em>${x.agent}</em></div></div>`).join('') || `<div class="card sub">No matching decisions</div>`;
  html += `<div class="section-title">Related Incidents (${d.incidents.length})</div>`;
  html += d.incidents.map(i => `<div class="card"><div class="title"><span class="pill pill-rose">${i.id}</span>${i.title}</div><div class="sub">${i.root_cause}</div></div>`).join('') || `<div class="card sub">No matching incidents</div>`;
  html += `<div class="section-title">Git Commits (${d.commits.length})</div>`;
  html += d.commits.map(c => `<div class="card"><div class="title"><span class="pill pill-violet">${c.hash}</span>${c.message}</div><div class="sub">${c.author} · ${c.file_path} (+${c.additions}/-${c.deletions})</div></div>`).join('') || `<div class="card sub">No matching commits</div>`;
  document.getElementById('whyOut').innerHTML = html;
}

async function runCypher() {
  const cypher = document.getElementById('cypherInput').value;
  const res = await fetch('/api/cypher', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ cypher }) }).then(r => r.json());
  if (res.error) {
    document.getElementById('cypherMeta').textContent = 'Error';
    document.getElementById('cypherOut').innerHTML = `<div class="card" style="color:var(--rose)">${res.error}</div>`;
    return;
  }
  document.getElementById('cypherMeta').textContent = `${res.rows.length} rows · ${res.elapsed_ms} ms`;
  if (!res.rows.length) {
    document.getElementById('cypherOut').innerHTML = `<div class="card sub">0 rows returned.</div>`;
    return;
  }
  const cols = Object.keys(res.rows[0]);
  let html = `<table><thead><tr>${cols.map(c => `<th>${c}</th>`).join('')}</tr></thead><tbody>`;
  html += res.rows.map(r => `<tr>${cols.map(c => `<td>${typeof r[c] === 'object' ? JSON.stringify(r[c]) : r[c]}</td>`).join('')}</tr>`).join('');
  html += `</tbody></table>`;
  document.getElementById('cypherOut').innerHTML = html;
}

async function submitDecision() {
  const payload = {
    title: document.getElementById('decTitle').value.trim(),
    rationale: document.getElementById('decRationale').value.trim(),
    trade_offs: document.getElementById('decTradeoffs').value.trim(),
    agent: document.getElementById('decAgent').value.trim() || 'tracegraph-ui-agent',
    symbol_ids: document.getElementById('decSymbol').value.trim() ? [document.getElementById('decSymbol').value.trim()] : []
  };
  if (!payload.title || !payload.rationale) {
    document.getElementById('decStatus').textContent = 'Title and rationale are required.';
    return;
  }
  const res = await fetch('/api/decision', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload) }).then(r => r.json());
  document.getElementById('decStatus').textContent = `Committed ${res.id} to Relate .rl store!`;
  await loadAll();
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
