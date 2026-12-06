"""Git history + Python AST + Temporal Co-Change indexer into Relate (.rl)."""

from __future__ import annotations

import ast
import os
import subprocess
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
from typing import Any

from .store import TraceGraphStore

IGNORE_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "dist",
    "build",
    ".mypy_cache",
    ".pytest_cache",
    ".tox",
}

EXT_LANG = {
    ".py": "python",
    ".js": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".rs": "rust",
    ".go": "go",
    ".cpp": "cpp",
    ".c": "c",
}


class _PySymbolVisitor(ast.NodeVisitor):
    """Extract classes, functions, methods, imports, and call references from Python AST."""

    def __init__(self, rel_path: str) -> None:
        self.rel_path = rel_path
        self.symbols: list[dict[str, Any]] = []
        self.imports: set[str] = set()
        self.calls_by_symbol: dict[str, Counter[str]] = defaultdict(Counter)
        self._scope: list[str] = []

    def _current_symbol_id(self) -> str | None:
        return self._scope[-1] if self._scope else None

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.imports.add(alias.name)
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.module:
            self.imports.add(node.module)
        self.generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        sid = f"{self.rel_path}::{node.name}"
        self.symbols.append(
            {
                "id": sid,
                "name": node.name,
                "kind": "class",
                "file_path": self.rel_path,
                "start_line": node.lineno,
                "end_line": getattr(node, "end_lineno", node.lineno),
                "signature": f"class {node.name}",
                "summary": (ast.get_docstring(node) or "").splitlines()[0] if ast.get_docstring(node) else "",
            }
        )
        self._scope.append(sid)
        self.generic_visit(node)
        self._scope.pop()

    def _visit_func(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        parent = self._scope[-1] if self._scope else None
        if parent and "::" in parent:
            cls_part = parent.split("::", 1)[1]
            qname = f"{cls_part}.{node.name}"
            kind = "method"
        else:
            qname = node.name
            kind = "function"
        sid = f"{self.rel_path}::{qname}"
        args = [a.arg for a in node.args.args]
        sig = f"{'async ' if isinstance(node, ast.AsyncFunctionDef) else ''}def {qname}({', '.join(args)})"
        self.symbols.append(
            {
                "id": sid,
                "name": qname,
                "kind": kind,
                "file_path": self.rel_path,
                "start_line": node.lineno,
                "end_line": getattr(node, "end_lineno", node.lineno),
                "signature": sig,
                "summary": (ast.get_docstring(node) or "").splitlines()[0] if ast.get_docstring(node) else "",
            }
        )
        self._scope.append(sid)
        self.generic_visit(node)
        self._scope.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_func(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_func(node)

    def visit_Call(self, node: ast.Call) -> None:
        caller = self._current_symbol_id()
        if caller:
            callee_name = None
            if isinstance(node.func, ast.Name):
                callee_name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                callee_name = node.func.attr
            if callee_name:
                self.calls_by_symbol[caller][callee_name] += 1
        self.generic_visit(node)


def _parse_git_log(repo_path: Path, max_commits: int = 80) -> list[dict[str, Any]]:
    """Extract commits and file-level numstat from git log."""
    cmd = [
        "git",
        "-C",
        str(repo_path),
        "log",
        f"-n{max_commits}",
        "--numstat",
        "--format=@@COMMIT@@%H|%h|%an|%aI|%s",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return []

    commits: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for line in proc.stdout.splitlines():
        if line.startswith("@@COMMIT@@"):
            if cur:
                commits.append(cur)
            parts = line[len("@@COMMIT@@") :].split("|", 4)
            if len(parts) == 5:
                h, sh, author, ts, msg = parts
                low = msg.lower()
                is_fix = any(k in low for k in ("fix", "bug", "patch", "hotfix", "revert", "race", "deadlock", "crash"))
                cur = {
                    "hash": h,
                    "short_hash": sh,
                    "author": author,
                    "timestamp": ts,
                    "message": msg,
                    "is_fix": is_fix,
                    "files": [],
                }
        elif cur is not None and "\t" in line:
            parts = line.split("\t")
            if len(parts) == 3:
                add_s, del_s, fpath = parts
                adds = int(add_s) if add_s.isdigit() else 0
                dels = int(del_s) if del_s.isdigit() else 0
                cur["files"].append({"path": fpath, "additions": adds, "deletions": dels})
    if cur:
        commits.append(cur)
    return commits


def index_repository(repo_path: str | Path, store: TraceGraphStore, max_commits: int = 80) -> dict[str, Any]:
    """Index a local repository's files, AST symbols, calls, imports, git commits, and co-change coupling."""
    root = Path(repo_path).resolve()
    files: list[dict[str, Any]] = []
    all_symbols: list[dict[str, Any]] = []
    symbol_by_short_name: dict[str, list[str]] = defaultdict(list)
    file_imports: dict[str, set[str]] = {}
    calls_by_symbol: dict[str, Counter[str]] = {}
    tests_found: list[dict[str, Any]] = []

    module_to_path: dict[str, str] = {}

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS and not d.startswith(".")]
        for fname in sorted(filenames):
            ext = Path(fname).suffix.lower()
            if ext not in EXT_LANG:
                continue
            fpath = Path(dirpath) / fname
            rel = fpath.relative_to(root).as_posix()
            try:
                src = fpath.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            loc = len(src.splitlines())
            files.append({"path": rel, "language": EXT_LANG[ext], "loc": loc})

            if ext == ".py":
                mod_name = rel[:-3].replace("/", ".")
                if mod_name.endswith(".__init__"):
                    mod_name = mod_name[:-9]
                module_to_path[mod_name] = rel
                module_to_path[Path(rel).stem] = rel
                try:
                    tree = ast.parse(src, filename=rel)
                except SyntaxError:
                    continue
                visitor = _PySymbolVisitor(rel)
                visitor.visit(tree)
                for sym in visitor.symbols:
                    all_symbols.append(sym)
                    short = sym["name"].split(".")[-1]
                    symbol_by_short_name[short].append(sym["id"])
                    symbol_by_short_name[sym["name"]].append(sym["id"])
                    if Path(rel).name.startswith("test_") and sym["name"].split(".")[-1].startswith("test_"):
                        tests_found.append(
                            {
                                "id": f"TEST::{sym['id']}",
                                "name": sym["name"],
                                "file_path": rel,
                                "symbol_id": sym["id"],
                                "status": "pass",
                            }
                        )
                file_imports[rel] = visitor.imports
                calls_by_symbol.update(visitor.calls_by_symbol)

    known_files = {f["path"] for f in files}

    # Write static structure inside a Relate transaction
    try:
        for f in files:
            store.conn.execute(
                """
                MERGE (f:File {path: $path})
                SET f.language = $language, f.loc = $loc
                """,
                f,
            )

        for sym in all_symbols:
            store.conn.execute(
                """
                MERGE (s:Symbol {id: $id})
                SET s.name = $name, s.kind = $kind, s.file_path = $file_path,
                    s.start_line = $start_line, s.end_line = $end_line,
                    s.signature = $signature, s.summary = $summary
                WITH s
                MATCH (f:File {path: $file_path})
                MERGE (f)-[:DEFINES]->(s)
                """,
                sym,
            )

        # File -> File IMPORTS
        import_edges = 0
        for rel, mods in file_imports.items():
            for mod in mods:
                target = module_to_path.get(mod) or module_to_path.get(mod.split(".")[-1])
                if target and target != rel and target in known_files:
                    store.conn.execute(
                        """
                        MATCH (a:File {path: $src}), (b:File {path: $dst})
                        MERGE (a)-[:IMPORTS]->(b)
                        """,
                        {"src": rel, "dst": target},
                    )
                    import_edges += 1

        # Symbol -> Symbol CALLS
        call_edges = 0
        for caller_id, counter in calls_by_symbol.items():
            for callee_name, weight in counter.items():
                targets = symbol_by_short_name.get(callee_name, [])
                if len(targets) == 1 and targets[0] != caller_id:
                    store.conn.execute(
                        """
                        MATCH (a:Symbol {id: $src}), (b:Symbol {id: $dst})
                        MERGE (a)-[r:CALLS]->(b)
                        SET r.weight = $w
                        """,
                        {"src": caller_id, "dst": targets[0], "w": int(weight)},
                    )
                    call_edges += 1

        # Tests -> COVERS -> Symbols
        test_edges = 0
        for t in tests_found:
            store.conn.execute(
                """
                MERGE (t:Test {id: $id})
                SET t.name = $name, t.file_path = $file_path, t.status = $status
                """,
                {"id": t["id"], "name": t["name"], "file_path": t["file_path"], "status": t["status"]},
            )
            called = calls_by_symbol.get(t["symbol_id"], {})
            for callee_name in called:
                for target_sid in symbol_by_short_name.get(callee_name, []):
                    if target_sid != t["symbol_id"]:
                        store.conn.execute(
                            """
                            MATCH (t:Test {id: $tid}), (s:Symbol {id: $sid})
                            MERGE (t)-[:COVERS]->(s)
                            """,
                            {"tid": t["id"], "sid": target_sid},
                        )
                        test_edges += 1

        # Git commits + temporal chain + co-change coupling
        commits = _parse_git_log(root, max_commits=max_commits)
        file_commit_counts: Counter[str] = Counter()
        pair_counts: Counter[tuple[str, str]] = Counter()

        for idx, c in enumerate(commits):
            ins = sum(x["additions"] for x in c["files"])
            dels = sum(x["deletions"] for x in c["files"])
            store.conn.execute(
                """
                MERGE (c:Commit {hash: $hash})
                SET c.short_hash = $short_hash, c.author = $author,
                    c.timestamp = $timestamp, c.message = $message,
                    c.files_changed = $fc, c.insertions = $ins,
                    c.deletions = $dels, c.is_fix = $is_fix
                """,
                {
                    "hash": c["hash"],
                    "short_hash": c["short_hash"],
                    "author": c["author"],
                    "timestamp": c["timestamp"],
                    "message": c["message"],
                    "fc": len(c["files"]),
                    "ins": ins,
                    "dels": dels,
                    "is_fix": c["is_fix"],
                },
            )
            touched = []
            for fobj in c["files"]:
                fp = fobj["path"]
                if fp in known_files:
                    touched.append(fp)
                    file_commit_counts[fp] += 1
                    store.conn.execute(
                        """
                        MATCH (c:Commit {hash: $hash}), (f:File {path: $fp})
                        MERGE (c)-[m:MODIFIED]->(f)
                        SET m.additions = $adds, m.deletions = $dels
                        """,
                        {"hash": c["hash"], "fp": fp, "adds": fobj["additions"], "dels": fobj["deletions"]},
                    )
            if 2 <= len(touched) <= 15:
                for a, b in combinations(sorted(set(touched)), 2):
                    pair_counts[(a, b)] += 1

            if idx + 1 < len(commits):
                prev_hash = commits[idx + 1]["hash"]
                store.conn.execute(
                    """
                    MERGE (prev:Commit {hash: $prev})
                    WITH prev
                    MATCH (cur:Commit {hash: $cur})
                    MERGE (prev)-[:PRECEDES]->(cur)
                    """,
                    {"prev": prev_hash, "cur": c["hash"]},
                )

        co_change_edges = 0
        for (a, b), cnt in pair_counts.items():
            if cnt >= 2:
                denom = min(file_commit_counts[a], file_commit_counts[b]) or 1
                coupling = round(cnt / denom, 3)
                store.conn.execute(
                    """
                    MATCH (fa:File {path: $a}), (fb:File {path: $b})
                    MERGE (fa)-[r:CO_CHANGED]->(fb)
                    SET r.count = $cnt, r.coupling = $coupling
                    """,
                    {"a": a, "b": b, "cnt": int(cnt), "coupling": coupling},
                )
                co_change_edges += 1

        store.conn.commit()
        store.flush()
    except Exception:
        store.conn.rollback()
        raise

    return {
        "repo": str(root),
        "files_indexed": len(files),
        "symbols_indexed": len(all_symbols),
        "import_edges": import_edges,
        "call_edges": call_edges,
        "test_edges": test_edges,
        "commits_indexed": len(commits),
        "co_change_edges": co_change_edges,
    }


def seed_realistic_demo(store: TraceGraphStore) -> dict[str, Any]:
    """Populate a rich, realistic production microservices + AI Agent causal graph in Relate (.rl)."""
    demo_files = [
        ("src/scheduler/planner.py", "python", 312),
        ("src/scheduler/memory_banker.py", "python", 248),
        ("src/scheduler/preemption.py", "python", 184),
        ("src/api/gateway.py", "python", 220),
        ("src/api/rate_limiter.py", "python", 145),
        ("src/billing/ledger.py", "python", 276),
        ("src/billing/webhook_worker.py", "python", 198),
        ("src/auth/token_cache.py", "python", 132),
        ("tests/test_scheduler.py", "python", 164),
        ("tests/test_billing.py", "python", 140),
    ]

    demo_symbols = [
        ("src/scheduler/planner.py::schedule_batch", "schedule_batch", "function", "src/scheduler/planner.py", 42, 118, "def schedule_batch(requests, gpus)", "Primary online DAG batch scheduler"),
        ("src/scheduler/planner.py::rank_candidates", "rank_candidates", "function", "src/scheduler/planner.py", 122, 189, "def rank_candidates(ready_ops, mem_pressure)", "Priority scoring for ready kernels"),
        ("src/scheduler/memory_banker.py::check_safe_alloc", "check_safe_alloc", "function", "src/scheduler/memory_banker.py", 28, 96, "def check_safe_alloc(gpu_state, op_mem)", "Banker deadlock-avoidance memory guard"),
        ("src/scheduler/memory_banker.py::release_upstream", "release_upstream", "function", "src/scheduler/memory_banker.py", 102, 165, "def release_upstream(dag, op_id)", "Reclaims parent activation tensors"),
        ("src/scheduler/preemption.py::evict_for_tiny", "evict_for_tiny", "function", "src/scheduler/preemption.py", 19, 88, "def evict_for_tiny(active_ops, tiny_op)", "Preempts heavy tail ops for short tasks"),
        ("src/api/gateway.py::dispatch_inference", "dispatch_inference", "function", "src/api/gateway.py", 35, 112, "async def dispatch_inference(req)", "HTTP ingress into scheduler"),
        ("src/api/rate_limiter.py::acquire_quota", "acquire_quota", "function", "src/api/rate_limiter.py", 18, 74, "def acquire_quota(tenant_id, cost)", "Token bucket admission control"),
        ("src/billing/ledger.py::commit_charge", "commit_charge", "function", "src/billing/ledger.py", 44, 129, "def commit_charge(tx_id, amount_cents)", "Idempotent double-entry charge commit"),
        ("src/billing/webhook_worker.py::handle_stripe_event", "handle_stripe_event", "function", "src/billing/webhook_worker.py", 24, 98, "def handle_stripe_event(payload, sig)", "Processes async payment webhooks"),
        ("src/auth/token_cache.py::verify_session", "verify_session", "function", "src/auth/token_cache.py", 15, 68, "def verify_session(token)", "Validates JWT and checks revocation cache"),
    ]

    demo_imports = [
        ("src/api/gateway.py", "src/scheduler/planner.py"),
        ("src/api/gateway.py", "src/api/rate_limiter.py"),
        ("src/api/gateway.py", "src/auth/token_cache.py"),
        ("src/scheduler/planner.py", "src/scheduler/memory_banker.py"),
        ("src/scheduler/planner.py", "src/scheduler/preemption.py"),
        ("src/billing/webhook_worker.py", "src/billing/ledger.py"),
    ]

    demo_calls = [
        ("src/api/gateway.py::dispatch_inference", "src/auth/token_cache.py::verify_session", 3),
        ("src/api/gateway.py::dispatch_inference", "src/api/rate_limiter.py::acquire_quota", 2),
        ("src/api/gateway.py::dispatch_inference", "src/scheduler/planner.py::schedule_batch", 5),
        ("src/scheduler/planner.py::schedule_batch", "src/scheduler/planner.py::rank_candidates", 4),
        ("src/scheduler/planner.py::schedule_batch", "src/scheduler/memory_banker.py::check_safe_alloc", 6),
        ("src/scheduler/planner.py::schedule_batch", "src/scheduler/preemption.py::evict_for_tiny", 3),
        ("src/scheduler/memory_banker.py::check_safe_alloc", "src/scheduler/memory_banker.py::release_upstream", 2),
        ("src/billing/webhook_worker.py::handle_stripe_event", "src/billing/ledger.py::commit_charge", 4),
    ]

    demo_commits = [
        ("a1f09c11", "maya", "2026-11-18T09:12:00Z", "feat(scheduler): add global cluster banker guard", False, [("src/scheduler/memory_banker.py", 84, 12), ("src/scheduler/planner.py", 41, 9)]),
        ("b7e21d44", "alex", "2026-11-22T14:35:00Z", "fix(preemption): allow tiny_pre to bypass w_take lock under heavy tail", True, [("src/scheduler/preemption.py", 29, 14), ("src/scheduler/planner.py", 18, 6)]),
        ("c3d88e20", "maya", "2026-11-26T18:04:00Z", "perf(gateway): batch quota checks with scheduler admission", False, [("src/api/gateway.py", 33, 11), ("src/api/rate_limiter.py", 24, 5), ("src/billing/ledger.py", 16, 4)]),
        ("d9a40f77", "lin", "2026-11-30T11:20:00Z", "fix(billing): enforce idempotency key on duplicate webhook retries", True, [("src/billing/webhook_worker.py", 42, 8), ("src/billing/ledger.py", 31, 7), ("src/api/rate_limiter.py", 12, 3)]),
        ("e5b12a93", "alex", "2026-12-03T16:48:00Z", "fix(banker): track in-flight activation release to stop K=64 deadlock", True, [("src/scheduler/memory_banker.py", 53, 19), ("src/scheduler/preemption.py", 21, 7), ("src/api/gateway.py", 9, 2)]),
        ("f8c74b02", "maya", "2026-12-05T21:15:00Z", "refactor(auth): tighten token cache TTL and webhook replay window", False, [("src/auth/token_cache.py", 27, 9), ("src/billing/webhook_worker.py", 15, 4)]),
    ]

    # Hidden co-change coupling: rate_limiter <-> ledger & token_cache <-> webhook_worker have NO direct imports!
    demo_co_changes = [
        ("src/scheduler/memory_banker.py", "src/scheduler/planner.py", 7, 0.875),
        ("src/scheduler/preemption.py", "src/scheduler/memory_banker.py", 5, 0.714),
        ("src/api/rate_limiter.py", "src/billing/ledger.py", 4, 0.800),
        ("src/auth/token_cache.py", "src/billing/webhook_worker.py", 3, 0.750),
    ]

    demo_tests = [
        ("TEST::test_banker_no_deadlock_k64", "test_banker_no_deadlock_k64", "tests/test_scheduler.py", "pass", "src/scheduler/memory_banker.py::check_safe_alloc"),
        ("TEST::test_tiny_task_preemption", "test_tiny_task_preemption", "tests/test_scheduler.py", "pass", "src/scheduler/preemption.py::evict_for_tiny"),
        ("TEST::test_batch_scheduler_p99", "test_batch_scheduler_p99", "tests/test_scheduler.py", "pass", "src/scheduler/planner.py::schedule_batch"),
        ("TEST::test_idempotent_webhook_charge", "test_idempotent_webhook_charge", "tests/test_billing.py", "pass", "src/billing/ledger.py::commit_charge"),
    ]

    try:
        for path, lang, loc in demo_files:
            store.conn.execute(
                "MERGE (f:File {path: $p}) SET f.language = $l, f.loc = $loc",
                {"p": path, "l": lang, "loc": loc},
            )
        for sid, name, kind, fp, sl, el, sig, summ in demo_symbols:
            store.conn.execute(
                """
                MERGE (s:Symbol {id: $id})
                SET s.name = $name, s.kind = $kind, s.file_path = $fp,
                    s.start_line = $sl, s.end_line = $el, s.signature = $sig, s.summary = $summ
                WITH s
                MATCH (f:File {path: $fp})
                MERGE (f)-[:DEFINES]->(s)
                """,
                {"id": sid, "name": name, "kind": kind, "fp": fp, "sl": sl, "el": el, "sig": sig, "summ": summ},
            )
        for src, dst in demo_imports:
            store.conn.execute(
                "MATCH (a:File {path: $s}), (b:File {path: $d}) MERGE (a)-[:IMPORTS]->(b)",
                {"s": src, "d": dst},
            )
        for src, dst, w in demo_calls:
            store.conn.execute(
                "MATCH (a:Symbol {id: $s}), (b:Symbol {id: $d}) MERGE (a)-[r:CALLS]->(b) SET r.weight = $w",
                {"s": src, "d": dst, "w": w},
            )
        prev_h = None
        for h, author, ts, msg, is_fix, flist in demo_commits:
            ins = sum(x[1] for x in flist)
            dels = sum(x[2] for x in flist)
            store.conn.execute(
                """
                MERGE (c:Commit {hash: $h})
                SET c.short_hash = $h, c.author = $a, c.timestamp = $ts,
                    c.message = $msg, c.files_changed = $fc,
                    c.insertions = $ins, c.deletions = $dels, c.is_fix = $fix
                """,
                {"h": h, "a": author, "ts": ts, "msg": msg, "fc": len(flist), "ins": ins, "dels": dels, "fix": is_fix},
            )
            for fp, adds, dl in flist:
                store.conn.execute(
                    "MATCH (c:Commit {hash: $h}), (f:File {path: $fp}) MERGE (c)-[m:MODIFIED]->(f) SET m.additions = $a, m.deletions = $d",
                    {"h": h, "fp": fp, "a": adds, "d": dl},
                )
            if prev_h:
                store.conn.execute(
                    "MATCH (p:Commit {hash: $p}), (c:Commit {hash: $c}) MERGE (p)-[:PRECEDES]->(c)",
                    {"p": prev_h, "c": h},
                )
            prev_h = h

        for a, b, cnt, coup in demo_co_changes:
            store.conn.execute(
                "MATCH (fa:File {path: $a}), (fb:File {path: $b}) MERGE (fa)-[r:CO_CHANGED]->(fb) SET r.count = $cnt, r.coupling = $coup",
                {"a": a, "b": b, "cnt": cnt, "coup": coup},
            )
        for tid, name, fp, st, sym_id in demo_tests:
            store.conn.execute(
                """
                MERGE (t:Test {id: $id}) SET t.name = $name, t.file_path = $fp, t.status = $st
                WITH t
                MATCH (s:Symbol {id: $sid})
                MERGE (t)-[:COVERS]->(s)
                """,
                {"id": tid, "name": name, "fp": fp, "st": st, "sid": sym_id},
            )
        store.conn.commit()
    except Exception:
        store.conn.rollback()
        raise

    # Record rich Incidents and Agent Decisions via transactional API
    store.record_incident(
        incident_id="INC-1042",
        title="Memory deadlock on 64-GPU cluster under 98% peak utilization",
        error_type="DeadlockError",
        root_cause="check_safe_alloc ignored in-flight activation releases, starving small completion kernels.",
        symbol_id="src/scheduler/memory_banker.py::check_safe_alloc",
        commit_hash="a1f09c11",
        severity="critical",
        stack_trace="planner.py:88 -> memory_banker.py:64 check_safe_alloc() -> RuntimeError: 0 runnable ops",
        status="resolved",
    )
    store.record_incident(
        incident_id="INC-1089",
        title="P99 tail latency spike +410ms when heavy-tail tasks block tiny ops",
        error_type="LatencyRegression",
        root_cause="w_take admission threshold accidentally blocked tiny_pre preemption path.",
        symbol_id="src/scheduler/preemption.py::evict_for_tiny",
        commit_hash="b7e21d44",
        severity="high",
        stack_trace="gateway.py:72 -> planner.py:101 -> preemption.py:47 evict_for_tiny()",
        status="resolved",
    )
    store.record_incident(
        incident_id="INC-1105",
        title="Duplicate Stripe webhook double-charged tenant quota balance",
        error_type="IdempotencyViolation",
        root_cause="Webhook retry arrived before rate_limiter flushed settled balance to ledger.",
        symbol_id="src/billing/ledger.py::commit_charge",
        commit_hash="c3d88e20",
        severity="critical",
        stack_trace="webhook_worker.py:58 -> ledger.py:81 commit_charge()",
        status="resolved",
    )

    store.record_decision(
        decision_id="DEC-201",
        title="Account for running_in_mem release potential in Banker safety check",
        rationale="Tracking active tensors guaranteed to free on kernel completion prevents false deadlock alarms without risking OOM.",
        trade_offs="Adds O(deg) scan per admission step (+0.12ms); eliminates 100% of K=64 stress deadlocks.",
        agent="claude-code-agent",
        confidence=0.96,
        incident_id="INC-1042",
        symbol_ids=["src/scheduler/memory_banker.py::check_safe_alloc", "src/scheduler/memory_banker.py::release_upstream"],
    )
    store.record_decision(
        decision_id="DEC-202",
        title="Exempt tiny_pre short kernels from w_take concurrency gate",
        rationale="Short kernels free upstream memory faster than they consume it; blocking them amplifies head-of-line delay.",
        trade_offs="Requires strict memory cap check before preemption; reduced heavy-tail latency by 5.33%.",
        agent="gemini-coding-agent",
        confidence=0.94,
        incident_id="INC-1089",
        symbol_ids=["src/scheduler/preemption.py::evict_for_tiny", "src/scheduler/planner.py::schedule_batch"],
    )
    store.record_decision(
        decision_id="DEC-203",
        title="Enforce atomic idempotency key across webhook_worker and ledger",
        rationale="Both webhook retries and gateway quota checks mutate tenant balance; a shared idempotency key eliminates double charges.",
        trade_offs="Extra unique key lookup per write; zero duplicate charges across 50k replay tests.",
        agent="codex-agent",
        confidence=0.98,
        incident_id="INC-1105",
        symbol_ids=["src/billing/ledger.py::commit_charge", "src/billing/webhook_worker.py::handle_stripe_event"],
    )

    return store.get_overview()
