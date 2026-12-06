# TraceGraph

> **Live Interactive Demo:** https://tracegraph.682012ysh.top  ·  **60s Walkthrough Video:** [Watch on Vimeo](https://vimeo.com/1253034887) · [Direct MP4](https://tracegraph.682012ysh.top/demo.mp4) ([`docs/demo.mp4`](docs/demo.mp4))

**Embedded causal codebase memory for AI coding agents — built on a single-file [Relate by Neo4j](https://relatedb.ai) (`.rl`) graph.**

AI coding agents can read your current files, yet they start every session with amnesia: they cannot see **which 3-hop callers break when a helper changes**, **which files secretly co-change in Git history without importing each other**, or **which past production incident motivated a strange guard clause**.

**TraceGraph** turns any Git repository's static AST call graph, Git commit timeline, hidden temporal co-change coupling, production incidents, and agent debugging decisions into a **portable, zero-server `.rl` graph file** that agents query in milliseconds via **Python, CLI, MCP, or an interactive browser Causal Explorer**.

---

## Use case

Before an AI agent (or engineer) edits a function or file, vector search only returns textually similar snippets—it cannot traverse multi-hop structural and temporal causality. TraceGraph answers three high-stakes questions in milliseconds:

1. **Multi-Hop Blast Radius (`blast-radius`)**: Combines `(:Symbol)-[:CALLS*1..3]->(:Symbol)`, hidden Git `[:CO_CHANGED]` coupling (files that repeatedly change together *without* a direct `[:IMPORTS]` edge), past `(:Incident)-[:RAISED_IN]->(:Symbol)`, and `(:Test)-[:COVERS]->(:Symbol)` into an explainable 0–100 Risk Score and exact test checklist.
2. **Causal Archaeology (`why`)**: Walks `(:Decision)-[:ADDRESSED]->(:Incident)-[:CAUSED_BY]->(:Commit)-[:MODIFIED]->(:File)` so coding agents immediately understand *why* a workaround exists before accidentally deleting it.
3. **Persistent Agent Memory (`record-incident` / `record-decision`)**: Coding agents commit new root-cause findings and architectural trade-offs transactionally straight into the `.rl` file—carrying institutional memory across sessions and across different agents (Claude Code, Codex, Gemini CLI, Cursor).

---

## How it uses Relate

- **Mode**: `single file` (`.rl`, e.g. `data/sample_tracegraph.rl`)
- **Why this mode**: A coding agent's causal memory belongs *next to the codebase*—versionable, portable, zero-server, and inspectable with a single `relate --database data/sample_tracegraph.rl --read-only` command. Because Relate runs in-process inside Python (`relate-db` via PyO3) with transactional `commit()`/`rollback()`/`flush()`, indexing, MCP tool calls, and the interactive Web Explorer all share the exact same `.rl` engine with sub-millisecond Cypher queries and zero external infrastructure.
- **What the graph models**:
  - **Nodes**: `File`, `Symbol` (class/function/method), `Commit`, `Incident`, `Decision`, `Test`
  - **Relationships**:
    - `(:File)-[:DEFINES]->(:Symbol)`
    - `(:File)-[:IMPORTS]->(:File)`
    - `(:Symbol)-[:CALLS {weight}]->(:Symbol)`
    - `(:Commit)-[:MODIFIED {additions, deletions}]->(:File)`
    - `(:Commit)-[:PRECEDES]->(:Commit)`
    - `(:File)-[:CO_CHANGED {count, coupling}]->(:File)` *(mined from Git commit history to expose hidden coupling)*
    - `(:Incident)-[:RAISED_IN]->(:Symbol)` and `(:Incident)-[:CAUSED_BY]->(:Commit)`
    - `(:Decision)-[:ADDRESSED]->(:Incident)` and `(:Decision)-[:MODIFIED_SYMBOL]->(:Symbol)`
    - `(:Test)-[:COVERS]->(:Symbol)`

---

## Visual Tour & Demo

Watch the 60-second walkthrough video: [Vimeo](https://vimeo.com/1253034887) · [Direct MP4](https://tracegraph.682012ysh.top/demo.mp4) · [`docs/demo.mp4`](docs/demo.mp4)

| Blast Radius Analysis (`check_safe_alloc`) | Causal Archaeology (`DEC -> INC -> Symbol`) |
| :---: | :---: |
| [docs/screenshots/01_blast_radius.png] | [docs/screenshots/02_causal_why.png] |

| Live Cypher 25 Console (1.2 ms) | Hidden Temporal Co-Change Coupling |
| :---: | :---: |
| [docs/screenshots/03_cypher_console.png] | [docs/screenshots/04_hidden_coupling.png] |

### Interactive Web Explorer Highlights
- **3-Step Guided Demo (`▶ 3-Step Demo`)**: One-click walkthrough stepping judges through Blast Radius (`check_safe_alloc`), Causal Archaeology (`DEC-201 -> INC-1042`), and live Cypher 25 hidden co-change detection.
- **Built-In Architecture Modal (`? How It Works`)**: Summarizes the 6-node / 11-edge causal schema and provides copy-paste `relate` CLI verification commands.
- **Filterable Force Graph & Mobile Responsive UI**: Click legend pills to isolate node types, zoom/pan/fit with toggleable relationship labels, inspect any node to jump straight into Blast Radius or Why, and stream the 57s demo video directly at `/demo.mp4`.

## Setup and run

**Prerequisites**: Python 3.10+ (zero external dependencies beyond `relate-db`).

```bash
git clone https://github.com/682012/tracegraph.git
cd tracegraph
pip install relate-db
```

### 1. Instant Blast Radius & Causal Archaeology on the pre-built `.rl` store

```bash
# Multi-hop blast radius + hidden coupling + incidents + tests (runs in <5ms)
python3 -m tracegraph blast-radius check_safe_alloc --db data/sample_tracegraph.rl

# Trace why memory_banker has its current safety guards
python3 -m tracegraph why memory_banker --db data/sample_tracegraph.rl

# Surface hidden temporal coupling (files co-changing without IMPORTS)
python3 -m tracegraph hotspots --db data/sample_tracegraph.rl
```

### 2. Launch the Interactive Causal Graph Explorer (Web UI)

```bash
python3 -m tracegraph ui --db data/sample_tracegraph.rl --port 8765
# Open http://127.0.0.1:8765
```

Features: interactive force-directed graph canvas, click-to-inspect nodes, one-click Blast Radius highlighting, Causal History timeline, Live Cypher Console with presets, and live transactional Decision commits into `.rl`.

### 3. Inspect the exact same `.rl` file with the `relate` CLI

```bash
relate --database data/sample_tracegraph.rl --read-only --mode envelope \
  "MATCH (d:Decision)-[:ADDRESSED]->(i:Incident)-[:RAISED_IN]->(s:Symbol) RETURN d.id, i.id, i.severity, s.name, d.agent"
```

### 4. Index any local Git repository (multi-language, incremental & Git hook)

Supports **Python, Kotlin, Java, Go, Dart, TypeScript, and JavaScript** with zero external parser dependencies, plus automatic Git history causal mining (`fix:` / `revert:` / `hotfix:` / `ADR` / `DECISION`).

```bash
# Full index + automatic Git causal mining (Incident & Decision chains)
python3 -m tracegraph index . --db data/self_tracegraph.rl

# Fast incremental index (only scans git diff + new commits since last HEAD)
python3 -m tracegraph index . --db data/self_tracegraph.rl --incremental

# One-command post-commit Git hook for silent background updates
python3 -m tracegraph install-hook . --db data/self_tracegraph.rl

python3 -m tracegraph overview --db data/self_tracegraph.rl
```

### 5. Connect to any AI Coding Agent via MCP (stdio)

```bash
# High-level causal tools (blast_radius, causal_archaeology, co_change_hotspots, record_decision, record_incident, query_cypher)
python3 -m tracegraph mcp --db data/sample_tracegraph.rl

# Or expose raw read-only Cypher via Relate's native MCP server
relate serve --mcp stdio --database data/sample_tracegraph.rl --read-only
```

### 6. Run the automated test suite

```bash
python3 -m unittest discover -s tests -v
```

---

## Where the data lives

- **`data/sample_tracegraph.rl`**: Pre-built single-file Relate store committed directly in this repository (containing files, symbols, call chains, git commits, hidden co-change edges, production incidents, agent decisions, and covering tests) so judges can inspect and query it immediately without running any setup or API keys.
- You can regenerate it anytime via `python3 -m tracegraph demo-seed --db data/sample_tracegraph.rl`.

---

## AI-Assisted Development Disclosure

This project was built with AI coding assistance (Gemini) for architecture design, Python AST/Git indexing code, Cypher query formulation, interactive HTML5 Canvas explorer UI, and automated verification tests. All code and `.rl` persistence were executed and verified end-to-end against `relate-db` and `relate v1.5.0`.
