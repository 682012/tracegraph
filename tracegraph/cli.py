"""Command-line interface for TraceGraph."""

from __future__ import annotations

import argparse
import json
import sys

from .indexer import index_repository, install_git_hook, seed_realistic_demo
from .mcp_server import serve_stdio
from .store import TraceGraphStore
from .web_ui import serve_ui


def _print_json(data) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tracegraph",
        description="TraceGraph — Embedded Causal Codebase Memory powered by Relate by Neo4j",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_idx = sub.add_parser("index", help="Index a local Git repository into a single-file .rl Relate store")
    p_idx.add_argument("repo", help="Path to local git repository")
    p_idx.add_argument("--db", default="data/tracegraph.rl", help="Path to .rl store file")
    p_idx.add_argument("--max-commits", type=int, default=80)
    p_idx.add_argument("--incremental", action="store_true", help="Only scan git diff changes and new commits since last indexed HEAD")
    p_idx.add_argument("--no-auto-causal", action="store_true", help="Disable automatic Incident/Decision mining from Git commits and ADR docs")

    p_hook = sub.add_parser("install-hook", help="Install (or uninstall) a silent post-commit Git hook for incremental updates")
    p_hook.add_argument("repo", nargs="?", default=".", help="Path to local git repository (default: .)")
    p_hook.add_argument("--db", default="data/tracegraph.rl", help="Path to .rl store file")
    p_hook.add_argument("--uninstall", action="store_true", help="Remove the TraceGraph post-commit hook block")

    p_seed = sub.add_parser("demo-seed", help="Generate the sample causal graph in a .rl file")
    p_seed.add_argument("--db", default="data/sample_tracegraph.rl")

    p_ov = sub.add_parser("overview", help="Show graph topology counts and hotspots")
    p_ov.add_argument("--db", default="data/sample_tracegraph.rl")

    p_br = sub.add_parser("blast-radius", help="Compute multi-hop blast radius before editing code")
    p_br.add_argument("target", help="Symbol name, symbol ID, or file path")
    p_br.add_argument("--db", default="data/sample_tracegraph.rl")
    p_br.add_argument("--hops", type=int, default=3)

    p_why = sub.add_parser("why", help="Causal archaeology: Decision -> Incident -> Commit history")
    p_why.add_argument("target", help="File, symbol, or keyword")
    p_why.add_argument("--db", default="data/sample_tracegraph.rl")

    p_hs = sub.add_parser("hotspots", help="Find hidden temporal co-change coupling")
    p_hs.add_argument("--db", default="data/sample_tracegraph.rl")
    p_hs.add_argument("--min-count", type=int, default=2)

    p_inc = sub.add_parser("record-incident", help="Record an incident into the .rl store")
    p_inc.add_argument("--db", default="data/sample_tracegraph.rl")
    p_inc.add_argument("--title", required=True)
    p_inc.add_argument("--error-type", required=True)
    p_inc.add_argument("--root-cause", required=True)
    p_inc.add_argument("--symbol", default=None)
    p_inc.add_argument("--commit", default=None)
    p_inc.add_argument("--severity", default="high")

    p_dec = sub.add_parser("record-decision", help="Record an agent decision into the .rl store")
    p_dec.add_argument("--db", default="data/sample_tracegraph.rl")
    p_dec.add_argument("--title", required=True)
    p_dec.add_argument("--rationale", required=True)
    p_dec.add_argument("--trade-offs", default="")
    p_dec.add_argument("--agent", default="cli-agent")
    p_dec.add_argument("--incident", default=None)
    p_dec.add_argument("--symbol", action="append", default=[])

    p_q = sub.add_parser("query", help="Run a Cypher query against the .rl store")
    p_q.add_argument("cypher")
    p_q.add_argument("--db", default="data/sample_tracegraph.rl")

    p_ui = sub.add_parser("ui", help="Launch interactive Causal Graph Explorer web UI")
    p_ui.add_argument("--db", default="data/sample_tracegraph.rl")
    p_ui.add_argument("--host", default="127.0.0.1")
    p_ui.add_argument("--port", type=int, default=8765)

    p_mcp = sub.add_parser("mcp", help="Run JSON-RPC 2.0 MCP server over stdio")
    p_mcp.add_argument("--db", default="data/sample_tracegraph.rl")

    args = parser.parse_args(argv)

    if args.cmd == "ui":
        serve_ui(args.db, host=args.host, port=args.port)
        return 0
    if args.cmd == "mcp":
        serve_stdio(args.db)
        return 0
    if args.cmd == "install-hook":
        _print_json(install_git_hook(args.repo, args.db, uninstall=args.uninstall))
        return 0

    with TraceGraphStore(args.db) as store:
        if args.cmd == "index":
            _print_json(
                index_repository(
                    args.repo,
                    store,
                    max_commits=args.max_commits,
                    incremental=args.incremental,
                    auto_causal=not args.no_auto_causal,
                )
            )
        elif args.cmd == "demo-seed":
            _print_json(seed_realistic_demo(store))
        elif args.cmd == "overview":
            _print_json(store.get_overview())
        elif args.cmd == "blast-radius":
            _print_json(store.blast_radius(args.target, max_hops=args.hops))
        elif args.cmd == "why":
            _print_json(store.causal_archaeology(args.target))
        elif args.cmd == "hotspots":
            _print_json(store.co_change_hotspots(min_count=args.min_count))
        elif args.cmd == "record-incident":
            _print_json(
                store.record_incident(
                    title=args.title,
                    error_type=args.error_type,
                    root_cause=args.root_cause,
                    symbol_id=args.symbol,
                    commit_hash=args.commit,
                    severity=args.severity,
                )
            )
        elif args.cmd == "record-decision":
            _print_json(
                store.record_decision(
                    title=args.title,
                    rationale=args.rationale,
                    trade_offs=args.trade_offs,
                    agent=args.agent,
                    incident_id=args.incident,
                    symbol_ids=args.symbol,
                )
            )
        elif args.cmd == "query":
            rows, stats, elapsed_ms = store.execute(args.cypher)
            _print_json({"rows": rows, "stats": stats, "elapsed_ms": elapsed_ms})
    return 0


if __name__ == "__main__":
    sys.exit(main())
