"""Zero-dependency JSON-RPC 2.0 MCP Server over stdio backed by Relate (.rl)."""

from __future__ import annotations

import json
import sys
from typing import Any

from . import __version__
from .store import TraceGraphStore

TOOLS = [
    {
        "name": "blast_radius",
        "description": "Compute multi-hop blast radius (callers, hidden git co-change coupling, past incidents, covering tests, and risk score) before editing a file or symbol.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Symbol name, symbol ID, or file path"},
                "max_hops": {"type": "integer", "default": 3, "minimum": 1, "maximum": 5},
            },
            "required": ["target"],
        },
    },
    {
        "name": "causal_archaeology",
        "description": "Trace why code exists by walking Decision -> Incident -> Commit -> Symbol chains in Relate.",
        "inputSchema": {
            "type": "object",
            "properties": {"target": {"type": "string", "description": "Symbol, file path, or keyword"}},
            "required": ["target"],
        },
    },
    {
        "name": "co_change_hotspots",
        "description": "Find hidden architectural coupling: file pairs that frequently co-change in git commits without direct IMPORTS.",
        "inputSchema": {
            "type": "object",
            "properties": {"min_count": {"type": "integer", "default": 2, "minimum": 1}},
        },
    },
    {
        "name": "record_incident",
        "description": "Persist a debugging incident or test failure into the single-file Relate store.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "error_type": {"type": "string"},
                "root_cause": {"type": "string"},
                "symbol_id": {"type": "string"},
                "commit_hash": {"type": "string"},
                "severity": {"type": "string", "enum": ["low", "medium", "high", "critical"], "default": "high"},
                "stack_trace": {"type": "string", "default": ""},
            },
            "required": ["title", "error_type", "root_cause"],
        },
    },
    {
        "name": "record_decision",
        "description": "Persist an architectural or fix decision into the single-file Relate store and optionally link it to an Incident and Symbols.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "rationale": {"type": "string"},
                "trade_offs": {"type": "string", "default": ""},
                "agent": {"type": "string", "default": "mcp-agent"},
                "confidence": {"type": "number", "default": 0.9},
                "incident_id": {"type": "string"},
                "symbol_ids": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["title", "rationale"],
        },
    },
    {
        "name": "query_cypher",
        "description": "Execute a parameterized Cypher query directly against the embedded Relate (.rl) graph.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "cypher": {"type": "string"},
                "params": {"type": "object", "default": {}},
            },
            "required": ["cypher"],
        },
    },
]


def handle_mcp_request(store: TraceGraphStore, req: dict[str, Any]) -> dict[str, Any] | None:
    """Process a single MCP JSON-RPC 2.0 request and return response dict (or None for notifications)."""
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params") or {}

    if method == "notifications/initialized":
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "tracegraph-relate-mcp", "version": __version__},
            },
        }

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            if name == "blast_radius":
                data = store.blast_radius(args["target"], max_hops=int(args.get("max_hops", 3)))
            elif name == "causal_archaeology":
                data = store.causal_archaeology(args["target"])
            elif name == "co_change_hotspots":
                data = {"hotspots": store.co_change_hotspots(min_count=int(args.get("min_count", 2)))}
            elif name == "record_incident":
                data = store.record_incident(
                    title=args["title"],
                    error_type=args["error_type"],
                    root_cause=args["root_cause"],
                    symbol_id=args.get("symbol_id"),
                    commit_hash=args.get("commit_hash"),
                    severity=args.get("severity", "high"),
                    stack_trace=args.get("stack_trace", ""),
                )
            elif name == "record_decision":
                data = store.record_decision(
                    title=args["title"],
                    rationale=args["rationale"],
                    trade_offs=args.get("trade_offs", ""),
                    agent=args.get("agent", "mcp-agent"),
                    confidence=float(args.get("confidence", 0.9)),
                    incident_id=args.get("incident_id"),
                    symbol_ids=args.get("symbol_ids"),
                )
            elif name == "query_cypher":
                rows, stats, elapsed_ms = store.execute(args["cypher"], args.get("params") or {})
                data = {"rows": rows, "stats": stats, "elapsed_ms": elapsed_ms}
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Unknown tool: {name}"},
                }
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2)}]},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "isError": True,
                    "content": [{"type": "text", "text": f"Error executing {name}: {exc}"}],
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio(db_path: str) -> None:
    """Run MCP server reading newline-delimited JSON-RPC messages from stdin."""
    with TraceGraphStore(db_path) as store:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError as exc:
                err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}
                sys.stdout.write(json.dumps(err) + "\n")
                sys.stdout.flush()
                continue
            resp = handle_mcp_request(store, req)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()
