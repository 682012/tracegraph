"""End-to-end tests for TraceGraph on real single-file Relate (.rl) stores."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tracegraph.indexer import index_repository, seed_realistic_demo
from tracegraph.mcp_server import handle_mcp_request
from tracegraph.store import TraceGraphStore


class TestTraceGraph(unittest.TestCase):
    def test_single_file_persistence_and_reopen(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "persist.rl"
            with TraceGraphStore(db_path) as store:
                ov = seed_realistic_demo(store)
                self.assertGreaterEqual(ov["total_nodes"], 30)
                self.assertGreaterEqual(ov["total_edges"], 35)

            self.assertTrue(db_path.exists())
            self.assertGreater(db_path.stat().st_size, 0)

            # Reopen the same single .rl file and verify multi-hop queries
            with TraceGraphStore(db_path, read_only=True) as store2:
                br = store2.blast_radius("check_safe_alloc", max_hops=3)
                self.assertGreater(br["risk_score"], 40)
                caller_names = {c["name"] for c in br["upstream_callers"]}
                self.assertIn("schedule_batch", caller_names)
                self.assertIn("dispatch_inference", caller_names)
                self.assertTrue(any(i["id"] == "INC-1042" for i in br["historical_incidents"]))
                self.assertTrue(any(t["name"] == "test_banker_no_deadlock_k64" for t in br["recommended_tests"]))

    def test_hidden_co_change_coupling(self) -> None:
        with TraceGraphStore(":memory:") as store:
            seed_realistic_demo(store)
            hotspots = store.co_change_hotspots(min_count=2)
            hidden_pairs = {(h["file_a"], h["file_b"]) for h in hotspots if h["hidden_coupling"]}
            self.assertIn(("src/api/rate_limiter.py", "src/billing/ledger.py"), hidden_pairs)

    def test_causal_archaeology_and_transactional_writes(self) -> None:
        with TraceGraphStore(":memory:") as store:
            seed_realistic_demo(store)
            inc = store.record_incident(
                title="Token cache stampede under burst traffic",
                error_type="CacheStampede",
                root_cause="Missing singleflight lock on expired session refresh.",
                symbol_id="src/auth/token_cache.py::verify_session",
                severity="high",
            )
            dec = store.record_decision(
                title="Add singleflight lock around verify_session refresh",
                rationale="Collapses concurrent refreshes for the same tenant token.",
                incident_id=inc["id"],
                symbol_ids=["src/auth/token_cache.py::verify_session"],
            )
            arch = store.causal_archaeology("verify_session")
            self.assertTrue(any(d["id"] == dec["id"] for d in arch["decisions"]))
            self.assertTrue(any(i["id"] == inc["id"] for i in arch["incidents"]))

    def test_mcp_jsonrpc_protocol(self) -> None:
        with TraceGraphStore(":memory:") as store:
            seed_realistic_demo(store)
            init_resp = handle_mcp_request(store, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            self.assertEqual(init_resp["result"]["serverInfo"]["name"], "tracegraph-relate-mcp")

            list_resp = handle_mcp_request(store, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            tool_names = {t["name"] for t in list_resp["result"]["tools"]}
            self.assertIn("blast_radius", tool_names)
            self.assertIn("causal_archaeology", tool_names)

            call_resp = handle_mcp_request(
                store,
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "blast_radius", "arguments": {"target": "commit_charge"}},
                },
            )
            payload = json.loads(call_resp["result"]["content"][0]["text"])
            self.assertGreater(payload["risk_score"], 20)

    def test_live_repo_indexing(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        with TraceGraphStore(":memory:") as store:
            stats = index_repository(repo_root, store)
            self.assertGreaterEqual(stats["files_indexed"], 5)
            self.assertGreaterEqual(stats["symbols_indexed"], 15)


if __name__ == "__main__":
    unittest.main()
