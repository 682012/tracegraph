"""End-to-end tests for TraceGraph on real single-file Relate (.rl) stores."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from tracegraph.indexer import index_repository, install_git_hook, seed_realistic_demo
from tracegraph.mcp_server import handle_mcp_request
from tracegraph.store import TraceGraphStore


def _git(repo: Path, *args: str) -> str:
    env = os.environ.copy()
    env.setdefault("GIT_AUTHOR_NAME", "TraceGraph Bot")
    env.setdefault("GIT_AUTHOR_EMAIL", "bot@tracegraph.local")
    env.setdefault("GIT_COMMITTER_NAME", "TraceGraph Bot")
    env.setdefault("GIT_COMMITTER_EMAIL", "bot@tracegraph.local")
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    return proc.stdout.strip()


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

    def test_multilang_kotlin_java_go_dart_ts_indexing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            # Kotlin (Android)
            (repo / "app/src/main/kotlin").mkdir(parents=True)
            (repo / "app/src/main/kotlin/SessionGuard.kt").write_text(
                "package com.example.app\n"
                "class SessionGuard {\n"
                "    suspend fun validateToken(raw: String): Boolean {\n"
                "        return raw.isNotEmpty()\n"
                "    }\n"
                "}\n",
                encoding="utf-8",
            )
            (repo / "app/src/main/kotlin/MainViewModel.kt").write_text(
                "package com.example.app\n"
                "import com.example.app.SessionGuard\n"
                "class MainViewModel(private val guard: SessionGuard) {\n"
                "    suspend fun bootApp(tok: String) {\n"
                "        guard.validateToken(tok)\n"
                "    }\n"
                "}\n",
                encoding="utf-8",
            )
            # Java
            (repo / "app/src/main/java").mkdir(parents=True)
            (repo / "app/src/main/java/LegacyBridge.java").write_text(
                "package com.example.legacy;\n"
                "public class LegacyBridge {\n"
                "    public void syncBridge() {\n"
                "        flushPending();\n"
                "    }\n"
                "    private void flushPending() {\n"
                "    }\n"
                "}\n",
                encoding="utf-8",
            )
            # Go (FlClash kernel style)
            (repo / "core/dialer").mkdir(parents=True)
            (repo / "core/dialer/racedial.go").write_text(
                "package dialer\n"
                "type RaceDialer struct{}\n"
                "func (r *RaceDialer) DialContext(addr string) error {\n"
                "    return probeHappyEyeballs(addr)\n"
                "}\n"
                "func probeHappyEyeballs(addr string) error {\n"
                "    return nil\n"
                "}\n",
                encoding="utf-8",
            )
            # Dart (Flutter UI style)
            (repo / "lib/ui").mkdir(parents=True)
            (repo / "lib/ui/clash_panel.dart").write_text(
                "import 'package:flclash/ui/metrics.dart';\n"
                "class ClashPanel {\n"
                "  Future<void> refreshStats() async {\n"
                "    renderLatencyBadge();\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            (repo / "lib/ui/metrics.dart").write_text(
                "void renderLatencyBadge() {\n"
                "  // render badge\n"
                "}\n",
                encoding="utf-8",
            )
            # TypeScript + JavaScript
            (repo / "web/src").mkdir(parents=True)
            (repo / "web/src/client.ts").write_text(
                "import { formatPayload } from './utils';\n"
                "export async function sendTelemetry(data: string) {\n"
                "  return formatPayload(data);\n"
                "}\n",
                encoding="utf-8",
            )
            (repo / "web/src/utils.js").write_text(
                "export const formatPayload = (raw) => {\n"
                "  return raw.trim();\n"
                "};\n",
                encoding="utf-8",
            )

            with TraceGraphStore(":memory:") as store:
                stats = index_repository(repo, store, auto_causal=False)
                self.assertEqual(stats["files_indexed"], 8)
                self.assertGreaterEqual(stats["symbols_indexed"], 14)
                self.assertGreaterEqual(stats["call_edges"], 5)

                # Verify Kotlin cross-file CALLS
                br_kt = store.blast_radius("validateToken", max_hops=2)
                self.assertIn("MainViewModel.bootApp", {c["name"] for c in br_kt["upstream_callers"]})

                # Verify Java intra-class CALLS
                br_java = store.blast_radius("flushPending", max_hops=2)
                self.assertIn("LegacyBridge.syncBridge", {c["name"] for c in br_java["upstream_callers"]})

                # Verify Go receiver method -> helper CALLS
                br_go = store.blast_radius("probeHappyEyeballs", max_hops=2)
                self.assertIn("RaceDialer.DialContext", {c["name"] for c in br_go["upstream_callers"]})

                # Verify Dart cross-file CALLS
                br_dart = store.blast_radius("renderLatencyBadge", max_hops=2)
                self.assertIn("ClashPanel.refreshStats", {c["name"] for c in br_dart["upstream_callers"]})

                # Verify TS -> JS cross-file CALLS
                br_ts = store.blast_radius("formatPayload", max_hops=2)
                self.assertIn("sendTelemetry", {c["name"] for c in br_ts["upstream_callers"]})

    def test_cross_language_and_builtin_call_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "Gateway.java").write_text(
                "public class Gateway {\n"
                "    public String join(String a, String b) { return a + b; }\n"
                "}\n",
                encoding="utf-8",
            )
            (repo / "worker.py").write_text(
                "def build_msg(parts):\n"
                "    return ','.join(parts)\n",
                encoding="utf-8",
            )
            with TraceGraphStore(":memory:") as store:
                index_repository(repo, store, auto_causal=False)
                br = store.blast_radius("Gateway.join", max_hops=2)
                self.assertNotIn("build_msg", {c["name"] for c in br["upstream_callers"]})

    def test_incremental_indexing_and_git_hook(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            db_path = Path(tmp) / "inc.rl"

            _git(repo, "init")
            (repo / "alpha.py").write_text("def core_fn():\n    return 1\n", encoding="utf-8")
            (repo / "obsolete.py").write_text("def old_fn():\n    return 0\n", encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "feat: initial commit")
            c1 = _git(repo, "rev-parse", "HEAD")

            with TraceGraphStore(db_path) as store:
                st1 = index_repository(repo, store, incremental=True)
                self.assertEqual(st1["mode"], "full")
                self.assertEqual(st1["head_commit"], c1)
                self.assertEqual(store.get_index_meta()["last_commit"], c1)

                # Second incremental run with no changes -> up_to_date
                st_noop = index_repository(repo, store, incremental=True)
                self.assertTrue(st_noop["up_to_date"])
                self.assertEqual(st_noop["files_indexed"], 0)

                # Now add beta.py calling core_fn, delete obsolete.py, commit
                (repo / "beta.py").write_text(
                    "from alpha import core_fn\n\ndef caller_fn():\n    return core_fn()\n",
                    encoding="utf-8",
                )
                (repo / "obsolete.py").unlink()
                _git(repo, "add", "-A")
                _git(repo, "commit", "-m", "feat: add beta and drop obsolete")
                c2 = _git(repo, "rev-parse", "HEAD")

                st2 = index_repository(repo, store, incremental=True)
                self.assertEqual(st2["mode"], "incremental")
                self.assertFalse(st2["up_to_date"])
                self.assertEqual(st2["files_indexed"], 1)
                self.assertEqual(st2["files_deleted"], 1)
                self.assertEqual(st2["commits_indexed"], 1)
                self.assertEqual(store.get_index_meta()["last_commit"], c2)

                # Verify obsolete symbol is gone and beta -> alpha CALLS exists
                br = store.blast_radius("core_fn", max_hops=2)
                self.assertIn("caller_fn", {c["name"] for c in br["upstream_callers"]})
                rows, _, _ = store.execute("MATCH (s:Symbol {name: 'old_fn'}) RETURN count(s) AS c")
                self.assertEqual(rows[0]["c"], 0)

            # Verify Git hook install & uninstall
            res_on = install_git_hook(repo, db_path)
            self.assertEqual(res_on["action"], "installed")
            self.assertTrue(res_on["executable"])
            hook_text = Path(res_on["hook_path"]).read_text(encoding="utf-8")
            self.assertIn("--incremental", hook_text)

            res_off = install_git_hook(repo, db_path, uninstall=True)
            self.assertEqual(res_off["action"], "uninstalled")
            self.assertFalse(Path(res_on["hook_path"]).exists())

    def test_auto_causal_mining_from_git_and_adr(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "causal_repo"
            repo.mkdir()
            _git(repo, "init")

            (repo / "cache.py").write_text(
                "def refresh_session_token(uid):\n    return uid\n",
                encoding="utf-8",
            )
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "feat(auth): add refresh_session_token")

            (repo / "cache.py").write_text(
                "def refresh_session_token(uid):\n    return f'locked:{uid}'\n",
                encoding="utf-8",
            )
            _git(repo, "add", ".")
            _git(
                repo,
                "commit",
                "-m",
                "fix(auth): prevent race condition in refresh_session_token",
                "-m",
                "Root cause: concurrent callers refreshed expired tokens simultaneously; added lock to avoid stampede.",
            )

            (repo / "docs/adr").mkdir(parents=True)
            (repo / "docs/adr/001-singleflight-decision.md").write_text(
                "# ADR-001: Singleflight Lock for Session Refresh\n\n"
                "## Decision\n"
                "Use an in-process singleflight guard inside refresh_session_token to collapse burst calls.\n\n"
                "## Consequences\n"
                "Slightly higher tail wait for duplicate callers, zero upstream auth storms.\n",
                encoding="utf-8",
            )
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "ADR: document singleflight guard for refresh_session_token")

            with TraceGraphStore(":memory:") as store:
                stats = index_repository(repo, store, auto_causal=True)
                self.assertGreaterEqual(stats["mined_incidents"], 1)
                self.assertGreaterEqual(stats["mined_decisions"], 2)

                arch = store.causal_archaeology("refresh_session_token")
                self.assertTrue(any(i["id"].startswith("INC-GIT-") for i in arch["incidents"]))
                self.assertTrue(any(d["id"].startswith("DEC-GIT-") for d in arch["decisions"]))
                self.assertTrue(any(d["id"].startswith("DEC-DOC-") for d in arch["decisions"]))


if __name__ == "__main__":
    unittest.main()
