"""Relate-backed single-file causal graph store for TraceGraph."""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import relate


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class TraceGraphStore:
    """Embedded single-file (.rl) causal graph store backed by Relate by Neo4j."""

    def __init__(self, db_path: str | Path = ":memory:", read_only: bool = False) -> None:
        self.db_path = str(db_path)
        self.read_only = read_only
        if self.db_path != ":memory:" and not read_only:
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        # Relate single-file store (.rl) or :memory:
        self.conn = relate.connect(self.db_path)

    def close(self) -> None:
        if not self.conn.closed:
            if not self.read_only:
                try:
                    self.conn.flush()
                except Exception:
                    pass
            self.conn.close()

    def __enter__(self) -> "TraceGraphStore":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def execute(self, cypher: str, params: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], dict[str, Any], float]:
        """Run a parameterized Cypher statement and return (rows, stats, elapsed_ms)."""
        t0 = time.perf_counter()
        cur = self.conn.execute(cypher, params or {})
        rows = list(cur)
        stats = dict(cur.stats) if getattr(cur, "stats", None) else {}
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return rows, stats, elapsed_ms

    def flush(self) -> None:
        if not self.read_only:
            self.conn.flush()

    def get_index_meta(self) -> dict[str, Any] | None:
        """Return persisted repository indexing metadata (last HEAD commit, mode, timestamp)."""
        rows, _, _ = self.execute(
            """
            MATCH (m:IndexMeta {id: 'repo_meta'})
            RETURN m.repo_root AS repo_root, m.last_commit AS last_commit,
                   m.indexed_at AS indexed_at, m.mode AS mode
            LIMIT 1
            """
        )
        return rows[0] if rows else None

    def set_index_meta(self, repo_root: str, last_commit: str | None, mode: str = "full") -> dict[str, Any]:
        """Persist repository indexing metadata inside the .rl store."""
        now = _utc_now()
        self.conn.execute(
            """
            MERGE (m:IndexMeta {id: 'repo_meta'})
            SET m.repo_root = $repo_root,
                m.last_commit = $last_commit,
                m.indexed_at = $indexed_at,
                m.mode = $mode
            """,
            {
                "repo_root": str(repo_root),
                "last_commit": last_commit or "",
                "indexed_at": now,
                "mode": mode,
            },
        )
        return {"repo_root": str(repo_root), "last_commit": last_commit or "", "indexed_at": now, "mode": mode}

    def get_overview(self) -> dict[str, Any]:
        """Return graph topology counts, risk hotspots, and recent causal activity."""
        labels = ["File", "Symbol", "Commit", "Incident", "Decision", "Test"]
        node_counts: dict[str, int] = {}
        for label in labels:
            rows, _, _ = self.execute(f"MATCH (n:{label}) RETURN count(n) AS c")
            node_counts[label] = int(rows[0]["c"]) if rows else 0

        rel_types = [
            "DEFINES",
            "CALLS",
            "IMPORTS",
            "MODIFIED",
            "PRECEDES",
            "CO_CHANGED",
            "RAISED_IN",
            "CAUSED_BY",
            "ADDRESSED",
            "MODIFIED_SYMBOL",
            "COVERS",
        ]
        edge_counts: dict[str, int] = {}
        for rt in rel_types:
            rows, _, _ = self.execute(f"MATCH ()-[r:{rt}]->() RETURN count(r) AS c")
            edge_counts[rt] = int(rows[0]["c"]) if rows else 0

        hotspots, _, _ = self.execute(
            """
            MATCH (f:File)
            OPTIONAL MATCH (c:Commit)-[:MODIFIED]->(f)
            OPTIONAL MATCH (f)-[:DEFINES]->(s:Symbol)<-[:RAISED_IN]-(i:Incident)
            WITH f, count(DISTINCT c) AS churn, count(DISTINCT i) AS incidents
            RETURN f.path AS path, f.language AS language, f.loc AS loc,
                   churn, incidents,
                   (churn * 2 + incidents * 15) AS heat
            ORDER BY heat DESC, path ASC
            LIMIT 10
            """
        )

        incidents, _, _ = self.execute(
            """
            MATCH (i:Incident)
            OPTIONAL MATCH (i)-[:RAISED_IN]->(s:Symbol)
            OPTIONAL MATCH (d:Decision)-[:ADDRESSED]->(i)
            RETURN i.id AS id, i.title AS title, i.severity AS severity,
                   i.status AS status, i.error_type AS error_type,
                   i.created_at AS created_at,
                   collect(DISTINCT s.id) AS symbols,
                   count(DISTINCT d) AS decision_count
            ORDER BY i.created_at DESC
            LIMIT 10
            """
        )

        decisions, _, _ = self.execute(
            """
            MATCH (d:Decision)
            OPTIONAL MATCH (d)-[:ADDRESSED]->(i:Incident)
            OPTIONAL MATCH (d)-[:MODIFIED_SYMBOL]->(s:Symbol)
            RETURN d.id AS id, d.title AS title, d.rationale AS rationale,
                   d.agent AS agent, d.confidence AS confidence,
                   d.created_at AS created_at,
                   collect(DISTINCT i.id) AS incidents,
                   collect(DISTINCT s.id) AS symbols
            ORDER BY d.created_at DESC
            LIMIT 10
            """
        )

        return {
            "db_path": self.db_path,
            "total_nodes": sum(node_counts.values()),
            "total_edges": sum(edge_counts.values()),
            "node_counts": node_counts,
            "edge_counts": edge_counts,
            "hotspots": hotspots,
            "recent_incidents": incidents,
            "recent_decisions": decisions,
            "index_meta": self.get_index_meta(),
        }

    def blast_radius(self, target: str, max_hops: int = 3) -> dict[str, Any]:
        """Compute multi-hop blast radius across static calls, hidden co-change, incidents, and tests."""
        hops = max(1, min(int(max_hops), 5))
        t0 = time.perf_counter()

        # Match either exact Symbol id/name or File path
        matched_symbols, _, _ = self.execute(
            """
            MATCH (s:Symbol)
            WHERE s.id = $q OR s.name = $q OR s.file_path = $q OR s.id CONTAINS $q
            RETURN s.id AS id, s.name AS name, s.kind AS kind,
                   s.file_path AS file_path, s.start_line AS start_line, s.signature AS signature
            ORDER BY CASE WHEN s.id = $q THEN 0 WHEN s.name = $q THEN 1 ELSE 2 END, s.id
            LIMIT 8
            """,
            {"q": target},
        )

        matched_files, _, _ = self.execute(
            """
            MATCH (f:File)
            WHERE f.path = $q OR f.path CONTAINS $q
            RETURN f.path AS path, f.language AS language, f.loc AS loc
            ORDER BY CASE WHEN f.path = $q THEN 0 ELSE 1 END, f.path
            LIMIT 5
            """,
            {"q": target},
        )

        symbol_ids = [s["id"] for s in matched_symbols]
        file_paths = list({f["path"] for f in matched_files} | {s["file_path"] for s in matched_symbols if s.get("file_path")})

        # 1. Upstream callers (who breaks if target changes)
        callers: list[dict[str, Any]] = []
        if symbol_ids:
            callers, _, _ = self.execute(
                f"""
                MATCH p = (caller:Symbol)-[:CALLS*1..{hops}]->(t:Symbol)
                WHERE t.id IN $sids AND NOT caller.id IN $sids
                WITH caller, min(length(p)) AS distance, collect(DISTINCT t.name) AS via_targets
                RETURN caller.id AS id, caller.name AS name, caller.file_path AS file_path,
                       distance, via_targets
                ORDER BY distance ASC, caller.id ASC
                LIMIT 30
                """,
                {"sids": symbol_ids},
            )

        # 2. Downstream callees
        callees: list[dict[str, Any]] = []
        if symbol_ids:
            callees, _, _ = self.execute(
                """
                MATCH (t:Symbol)-[:CALLS]->(callee:Symbol)
                WHERE t.id IN $sids AND NOT callee.id IN $sids
                RETURN DISTINCT callee.id AS id, callee.name AS name, callee.file_path AS file_path
                ORDER BY callee.id ASC
                LIMIT 20
                """,
                {"sids": symbol_ids},
            )

        # 3. Hidden temporal co-change coupling (files that co-change in git history)
        co_changed: list[dict[str, Any]] = []
        if file_paths:
            co_changed, _, _ = self.execute(
                """
                MATCH (f:File)-[r:CO_CHANGED]-(partner:File)
                WHERE f.path IN $fpaths AND NOT partner.path IN $fpaths
                OPTIONAL MATCH (f)-[imp:IMPORTS]-(partner)
                RETURN DISTINCT partner.path AS path, r.count AS co_change_count,
                       r.coupling AS coupling,
                       CASE WHEN imp IS NULL THEN true ELSE false END AS hidden_coupling
                ORDER BY r.coupling DESC, r.count DESC
                LIMIT 15
                """,
                {"fpaths": file_paths},
            )

        # 4. Historical incidents touching target or its upstream callers
        impacted_sids = list(set(symbol_ids + [c["id"] for c in callers]))
        incidents: list[dict[str, Any]] = []
        if impacted_sids:
            incidents, _, _ = self.execute(
                """
                MATCH (i:Incident)-[:RAISED_IN]->(s:Symbol)
                WHERE s.id IN $sids
                OPTIONAL MATCH (d:Decision)-[:ADDRESSED]->(i)
                RETURN DISTINCT i.id AS id, i.title AS title, i.severity AS severity,
                       i.error_type AS error_type, i.root_cause AS root_cause,
                       s.id AS symbol_id,
                       collect(DISTINCT d.title) AS decisions
                ORDER BY i.severity DESC, i.id ASC
                LIMIT 15
                """,
                {"sids": impacted_sids},
            )

        # 5. Tests to run before merging
        tests: list[dict[str, Any]] = []
        if impacted_sids:
            tests, _, _ = self.execute(
                """
                MATCH (t:Test)-[:COVERS]->(s:Symbol)
                WHERE s.id IN $sids
                RETURN DISTINCT t.id AS id, t.name AS name, t.file_path AS file_path, t.status AS status
                ORDER BY t.file_path ASC, t.name ASC
                LIMIT 20
                """,
                {"sids": impacted_sids},
            )

        # Compute transparent risk score (0-100)
        hidden_count = sum(1 for c in co_changed if c.get("hidden_coupling"))
        high_sev = sum(1 for i in incidents if str(i.get("severity", "")).lower() in ("critical", "high"))
        raw_score = (
            len(callers) * 7
            + len(co_changed) * 6
            + hidden_count * 8
            + len(incidents) * 12
            + high_sev * 10
            - min(len(tests) * 3, 15)
        )
        risk_score = max(5 if (symbol_ids or file_paths) else 0, min(100, raw_score))
        risk_level = "CRITICAL" if risk_score >= 75 else "HIGH" if risk_score >= 50 else "MEDIUM" if risk_score >= 25 else "LOW"

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return {
            "query": target,
            "max_hops": hops,
            "elapsed_ms": elapsed_ms,
            "risk_score": risk_score,
            "risk_level": risk_level,
            "matched_symbols": matched_symbols,
            "matched_files": matched_files,
            "upstream_callers": callers,
            "downstream_callees": callees,
            "co_changed_files": co_changed,
            "historical_incidents": incidents,
            "recommended_tests": tests,
        }

    def causal_archaeology(self, target: str) -> dict[str, Any]:
        """Trace the causal history (Decisions -> Incidents -> Commits) explaining why code exists."""
        t0 = time.perf_counter()
        decisions, _, _ = self.execute(
            """
            MATCH (d:Decision)
            OPTIONAL MATCH (d)-[:MODIFIED_SYMBOL]->(s:Symbol)
            OPTIONAL MATCH (d)-[:ADDRESSED]->(i:Incident)
            WHERE s.id CONTAINS $q OR s.file_path CONTAINS $q OR d.title CONTAINS $q OR d.rationale CONTAINS $q
            RETURN DISTINCT d.id AS id, d.title AS title, d.rationale AS rationale,
                   d.trade_offs AS trade_offs, d.agent AS agent, d.confidence AS confidence,
                   d.created_at AS created_at,
                   collect(DISTINCT s.id) AS symbols,
                   collect(DISTINCT i.title) AS addressed_incidents
            ORDER BY d.created_at DESC
            LIMIT 15
            """,
            {"q": target},
        )

        commits, _, _ = self.execute(
            """
            MATCH (c:Commit)-[m:MODIFIED]->(f:File)
            WHERE f.path CONTAINS $q OR c.message CONTAINS $q
            OPTIONAL MATCH (i:Incident)-[:CAUSED_BY]->(c)
            RETURN DISTINCT c.short_hash AS hash, c.author AS author, c.timestamp AS timestamp,
                   c.message AS message, c.is_fix AS is_fix,
                   f.path AS file_path, m.additions AS additions, m.deletions AS deletions,
                   collect(DISTINCT i.title) AS linked_incidents
            ORDER BY timestamp DESC
            LIMIT 20
            """,
            {"q": target},
        )

        incidents, _, _ = self.execute(
            """
            MATCH (i:Incident)-[:RAISED_IN]->(s:Symbol)
            WHERE s.id CONTAINS $q OR s.file_path CONTAINS $q OR i.title CONTAINS $q OR i.root_cause CONTAINS $q
            OPTIONAL MATCH (i)-[:CAUSED_BY]->(c:Commit)
            OPTIONAL MATCH (d:Decision)-[:ADDRESSED]->(i)
            RETURN DISTINCT i.id AS id, i.title AS title, i.error_type AS error_type,
                   i.severity AS severity, i.root_cause AS root_cause, i.status AS status,
                   i.created_at AS created_at,
                   s.id AS symbol_id, c.short_hash AS caused_by_commit,
                   collect(DISTINCT d.title) AS resolved_by_decisions
            ORDER BY created_at DESC
            LIMIT 15
            """,
            {"q": target},
        )

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return {
            "query": target,
            "elapsed_ms": elapsed_ms,
            "decisions": decisions,
            "incidents": incidents,
            "commits": commits,
        }

    def co_change_hotspots(self, min_count: int = 2) -> list[dict[str, Any]]:
        """Identify hidden temporal coupling: files co-changing without direct IMPORTS."""
        rows, _, _ = self.execute(
            """
            MATCH (a:File)-[r:CO_CHANGED]->(b:File)
            WHERE r.count >= $min_c
            OPTIONAL MATCH (a)-[imp:IMPORTS]-(b)
            RETURN a.path AS file_a, b.path AS file_b,
                   r.count AS co_change_count, r.coupling AS coupling,
                   CASE WHEN imp IS NULL THEN true ELSE false END AS hidden_coupling
            ORDER BY hidden_coupling DESC, r.coupling DESC, r.count DESC
            LIMIT 25
            """,
            {"min_c": int(min_count)},
        )
        return rows

    def record_incident(
        self,
        title: str,
        error_type: str,
        root_cause: str,
        symbol_id: str | None = None,
        commit_hash: str | None = None,
        severity: str = "high",
        stack_trace: str = "",
        status: str = "open",
        incident_id: str | None = None,
    ) -> dict[str, Any]:
        """Transactionally record a debugging incident and link it to Symbol/Commit."""
        inc_id = incident_id or f"INC-{uuid.uuid4().hex[:8].upper()}"
        now = _utc_now()
        try:
            self.conn.execute(
                """
                MERGE (i:Incident {id: $id})
                SET i.title = $title,
                    i.error_type = $error_type,
                    i.root_cause = $root_cause,
                    i.severity = $severity,
                    i.stack_trace = $stack_trace,
                    i.status = $status,
                    i.created_at = $created_at
                """,
                {
                    "id": inc_id,
                    "title": title,
                    "error_type": error_type,
                    "root_cause": root_cause,
                    "severity": severity,
                    "stack_trace": stack_trace,
                    "status": status,
                    "created_at": now,
                },
            )
            if symbol_id:
                self.conn.execute(
                    """
                    MATCH (i:Incident {id: $id}), (s:Symbol)
                    WHERE s.id = $sym OR s.name = $sym
                    MERGE (i)-[:RAISED_IN]->(s)
                    """,
                    {"id": inc_id, "sym": symbol_id},
                )
            if commit_hash:
                self.conn.execute(
                    """
                    MATCH (i:Incident {id: $id}), (c:Commit)
                    WHERE c.hash = $ch OR c.short_hash = $ch
                    MERGE (i)-[:CAUSED_BY]->(c)
                    """,
                    {"id": inc_id, "ch": commit_hash},
                )
            self.conn.commit()
            self.flush()
        except Exception:
            self.conn.rollback()
            raise
        return {"id": inc_id, "title": title, "severity": severity, "created_at": now}

    def record_decision(
        self,
        title: str,
        rationale: str,
        trade_offs: str = "",
        agent: str = "tracegraph-agent",
        confidence: float = 0.9,
        incident_id: str | None = None,
        symbol_ids: list[str] | None = None,
        decision_id: str | None = None,
    ) -> dict[str, Any]:
        """Transactionally record an architectural or fix decision in Relate."""
        dec_id = decision_id or f"DEC-{uuid.uuid4().hex[:8].upper()}"
        now = _utc_now()
        try:
            self.conn.execute(
                """
                MERGE (d:Decision {id: $id})
                SET d.title = $title,
                    d.rationale = $rationale,
                    d.trade_offs = $trade_offs,
                    d.agent = $agent,
                    d.confidence = $confidence,
                    d.created_at = $created_at
                """,
                {
                    "id": dec_id,
                    "title": title,
                    "rationale": rationale,
                    "trade_offs": trade_offs,
                    "agent": agent,
                    "confidence": float(confidence),
                    "created_at": now,
                },
            )
            if incident_id:
                self.conn.execute(
                    """
                    MATCH (d:Decision {id: $id}), (i:Incident {id: $iid})
                    MERGE (d)-[:ADDRESSED]->(i)
                    SET i.status = 'resolved'
                    """,
                    {"id": dec_id, "iid": incident_id},
                )
            for sym in symbol_ids or []:
                self.conn.execute(
                    """
                    MATCH (d:Decision {id: $id}), (s:Symbol)
                    WHERE s.id = $sym OR s.name = $sym
                    MERGE (d)-[:MODIFIED_SYMBOL]->(s)
                    """,
                    {"id": dec_id, "sym": sym},
                )
            self.conn.commit()
            self.flush()
        except Exception:
            self.conn.rollback()
            raise
        return {"id": dec_id, "title": title, "agent": agent, "created_at": now}

    def export_subgraph(self, limit: int = 160) -> dict[str, Any]:
        """Export nodes and relationships for the interactive web explorer."""
        nodes: dict[str, dict[str, Any]] = {}
        edges: list[dict[str, Any]] = []

        def _add_node(uid: str, label: str, title: str, meta: dict[str, Any]) -> None:
            if uid not in nodes:
                nodes[uid] = {"id": uid, "label": label, "title": title, "meta": meta}

        # Files
        for r in self.execute("MATCH (f:File) RETURN f.path AS p, f.language AS lang, f.loc AS loc LIMIT 40")[0]:
            _add_node(f"File:{r['p']}", "File", r["p"].split("/")[-1], {"path": r["p"], "language": r["lang"], "loc": r["loc"]})

        # Symbols
        for r in self.execute("MATCH (s:Symbol) RETURN s.id AS id, s.name AS name, s.kind AS kind, s.file_path AS fp, s.start_line AS line LIMIT 60")[0]:
            _add_node(f"Symbol:{r['id']}", "Symbol", r["name"], {"symbol_id": r["id"], "kind": r["kind"], "file_path": r["fp"], "line": r["line"]})

        # Incidents
        for r in self.execute("MATCH (i:Incident) RETURN i.id AS id, i.title AS title, i.severity AS sev, i.error_type AS err, i.root_cause AS rc, i.status AS st LIMIT 25")[0]:
            _add_node(f"Incident:{r['id']}", "Incident", r["id"], {"title": r["title"], "severity": r["sev"], "error_type": r["err"], "root_cause": r["rc"], "status": r["st"]})

        # Decisions
        for r in self.execute("MATCH (d:Decision) RETURN d.id AS id, d.title AS title, d.rationale AS rat, d.agent AS agent, d.confidence AS conf LIMIT 25")[0]:
            _add_node(f"Decision:{r['id']}", "Decision", r["id"], {"title": r["title"], "rationale": r["rat"], "agent": r["agent"], "confidence": r["conf"]})

        # Commits (latest 18)
        for r in self.execute("MATCH (c:Commit) RETURN c.short_hash AS h, c.message AS msg, c.author AS author, c.timestamp AS ts, c.is_fix AS fix ORDER BY c.timestamp DESC LIMIT 18")[0]:
            _add_node(f"Commit:{r['h']}", "Commit", r["h"], {"message": r["msg"], "author": r["author"], "timestamp": r["ts"], "is_fix": r["fix"]})

        # Tests
        for r in self.execute("MATCH (t:Test) RETURN t.id AS id, t.name AS name, t.file_path AS fp, t.status AS st LIMIT 20")[0]:
            _add_node(f"Test:{r['id']}", "Test", r["name"], {"file_path": r["fp"], "status": r["st"]})

        edge_queries = [
            ("DEFINES", "MATCH (f:File)-[:DEFINES]->(s:Symbol) RETURN 'File:' + f.path AS src, 'Symbol:' + s.id AS dst, 1 AS w"),
            ("CALLS", "MATCH (a:Symbol)-[r:CALLS]->(b:Symbol) RETURN 'Symbol:' + a.id AS src, 'Symbol:' + b.id AS dst, coalesce(r.weight, 1) AS w"),
            ("IMPORTS", "MATCH (a:File)-[:IMPORTS]->(b:File) RETURN 'File:' + a.path AS src, 'File:' + b.path AS dst, 1 AS w"),
            ("CO_CHANGED", "MATCH (a:File)-[r:CO_CHANGED]->(b:File) RETURN 'File:' + a.path AS src, 'File:' + b.path AS dst, r.count AS w"),
            ("MODIFIED", "MATCH (c:Commit)-[:MODIFIED]->(f:File) RETURN 'Commit:' + c.short_hash AS src, 'File:' + f.path AS dst, 1 AS w"),
            ("RAISED_IN", "MATCH (i:Incident)-[:RAISED_IN]->(s:Symbol) RETURN 'Incident:' + i.id AS src, 'Symbol:' + s.id AS dst, 1 AS w"),
            ("CAUSED_BY", "MATCH (i:Incident)-[:CAUSED_BY]->(c:Commit) RETURN 'Incident:' + i.id AS src, 'Commit:' + c.short_hash AS dst, 1 AS w"),
            ("ADDRESSED", "MATCH (d:Decision)-[:ADDRESSED]->(i:Incident) RETURN 'Decision:' + d.id AS src, 'Incident:' + i.id AS dst, 1 AS w"),
            ("MODIFIED_SYMBOL", "MATCH (d:Decision)-[:MODIFIED_SYMBOL]->(s:Symbol) RETURN 'Decision:' + d.id AS src, 'Symbol:' + s.id AS dst, 1 AS w"),
            ("COVERS", "MATCH (t:Test)-[:COVERS]->(s:Symbol) RETURN 'Test:' + t.id AS src, 'Symbol:' + s.id AS dst, 1 AS w"),
        ]

        seen_edges: set[tuple[str, str, str]] = set()
        for etype, q in edge_queries:
            for r in self.execute(q)[0]:
                src, dst = r["src"], r["dst"]
                if src in nodes and dst in nodes:
                    key = (src, dst, etype)
                    if key not in seen_edges:
                        seen_edges.add(key)
                        edges.append({"source": src, "target": dst, "type": etype, "weight": r.get("w", 1)})

        return {"nodes": list(nodes.values())[:limit], "edges": edges}
