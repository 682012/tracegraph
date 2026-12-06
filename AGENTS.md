# AGENTS.md — TraceGraph + Relate Workflow

This repository ships a persistent single-file **Relate by Neo4j** graph (`data/sample_tracegraph.rl`) modeling code symbols, call chains, git history, hidden temporal co-change coupling, production incidents, and agent decisions.

## Before Editing Any File

1. Inspect blast radius using TraceGraph CLI or MCP:
   ```bash
   python3 -m tracegraph blast-radius <symbol_or_file> --db data/sample_tracegraph.rl
   ```
2. Check causal history (`Decision -> Incident -> Commit -> Symbol`) so you never reintroduce a previously fixed bug:
   ```bash
   python3 -m tracegraph why <symbol_or_file> --db data/sample_tracegraph.rl
   ```
3. Or query the `.rl` store directly with the `relate` CLI in read-only mode:
   ```bash
   relate --database data/sample_tracegraph.rl --read-only --mode envelope \
     "MATCH (a:File)-[r:CO_CHANGED]->(b:File) RETURN a.path, b.path, r.count, r.coupling ORDER BY r.coupling DESC"
   ```
4. Attach TraceGraph as an MCP server:
   ```bash
   python3 -m tracegraph mcp --db data/sample_tracegraph.rl
   ```
   Or expose raw Cypher over MCP directly via Relate:
   ```bash
   relate serve --mcp stdio --database data/sample_tracegraph.rl --read-only
   ```
