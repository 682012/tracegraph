"""Multi-language AST/Symbol + Git history + Temporal Co-Change + Causal Miner into Relate (.rl)."""

from __future__ import annotations

import os
import re
import shlex
import stat
import subprocess
import sys
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
from typing import Any

from .parsers import (
    EXT_LANG,
    parse_source_file,
    register_file_module_keys,
    resolve_import_target,
)
from .store import TraceGraphStore, _utc_now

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
    ".gradle",
    ".dart_tool",
    ".idea",
    "target",
    "out",
}

HOOK_START = "# >>> tracegraph-post-commit >>>"
HOOK_END = "# <<< tracegraph-post-commit <<<"

_FIX_PREFIX_RE = re.compile(r"^(?:fix|hotfix|bugfix|revert)(?:\([^)]*\))?!?:\s*", re.IGNORECASE)
_FIX_KEYWORDS = (
    "fix", "bug", "patch", "hotfix", "revert", "race", "deadlock",
    "crash", "oom", "panic", "regression", "leak", "corrupt",
)
_DECISION_COMMIT_RE = re.compile(r"\b(?:adr|decision|rfc)\b|^(?:arch|architecture)(?:\([^)]*\))?:", re.IGNORECASE)
_RATIONALE_HINT_RE = re.compile(r"\b(?:because|due to|root cause|instead of|prevent|avoid|trade-?off|rationale)\b", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Git helpers
# ---------------------------------------------------------------------------

def _git_head_commit(repo_path: Path) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(repo_path), "rev-parse", "HEAD"],
        capture_output=True,
        text=True, encoding="utf-8", errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        return None
    h = proc.stdout.strip()
    return h or None


def _git_commit_exists(repo_path: Path, commit_hash: str) -> bool:
    if not commit_hash:
        return False
    proc = subprocess.run(
        ["git", "-C", str(repo_path), "cat-file", "-e", f"{commit_hash}^{{commit}}"],
        capture_output=True,
        text=True, encoding="utf-8", errors="replace",
        check=False,
    )
    return proc.returncode == 0


def _git_changed_files(repo_path: Path, base_commit: str) -> tuple[set[str], set[str]]:
    """Return (changed_or_added_files, deleted_files) since base_commit including working tree."""
    changed: set[str] = set()
    deleted: set[str] = set()

    # 1. Committed diff base_commit..HEAD
    proc = subprocess.run(
        ["git", "-C", str(repo_path), "diff", "--name-status", f"{base_commit}..HEAD"],
        capture_output=True,
        text=True, encoding="utf-8", errors="replace",
        check=False,
    )
    if proc.returncode == 0:
        for line in proc.stdout.splitlines():
            parts = line.split("\t")
            if not parts:
                continue
            status = parts[0]
            if status.startswith("R") and len(parts) >= 3:
                deleted.add(parts[1])
                changed.add(parts[2])
            elif status == "D" and len(parts) >= 2:
                deleted.add(parts[1])
            elif len(parts) >= 2:
                changed.add(parts[1])

    # 2. Uncommitted working tree changes (staged, unstaged, untracked)
    proc_st = subprocess.run(
        ["git", "-C", str(repo_path), "status", "--porcelain"],
        capture_output=True,
        text=True, encoding="utf-8", errors="replace",
        check=False,
    )
    if proc_st.returncode == 0:
        for line in proc_st.stdout.splitlines():
            if len(line) < 4:
                continue
            xy = line[:2]
            path_part = line[3:].strip()
            if " -> " in path_part:
                old_p, new_p = path_part.split(" -> ", 1)
                deleted.add(old_p.strip('"'))
                changed.add(new_p.strip('"'))
            elif "D" in xy:
                deleted.add(path_part.strip('"'))
            else:
                changed.add(path_part.strip('"'))

    # A file re-added after delete counts as changed, not deleted
    deleted -= changed
    return changed, deleted


def _parse_git_log(
    repo_path: Path,
    max_commits: int = 80,
    since_commit: str | None = None,
) -> list[dict[str, Any]]:
    """Extract commits (including body) and file-level numstat from git log."""
    cmd = [
        "git",
        "-C",
        str(repo_path),
        "log",
        f"-n{max_commits}",
        "--numstat",
        "--format=@@COMMIT@@%H|%h|%an|%aI|%s%n@@BODY_START@@%n%b%n@@BODY_END@@",
    ]
    if since_commit:
        cmd.append(f"{since_commit}..HEAD")

    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if proc.returncode != 0:
        return []

    commits: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    in_body = False
    body_lines: list[str] = []

    for line in proc.stdout.splitlines():
        if line.startswith("@@COMMIT@@"):
            if cur is not None:
                cur["body"] = "\n".join(body_lines).strip()
                commits.append(cur)
            body_lines = []
            in_body = False
            parts = line[len("@@COMMIT@@") :].split("|", 4)
            if len(parts) == 5:
                h, sh, author, ts, msg = parts
                low = msg.lower()
                is_fix = bool(_FIX_PREFIX_RE.match(msg)) or any(k in low for k in _FIX_KEYWORDS)
                cur = {
                    "hash": h,
                    "short_hash": sh,
                    "author": author,
                    "timestamp": ts,
                    "message": msg,
                    "body": "",
                    "is_fix": is_fix,
                    "files": [],
                }
        elif line == "@@BODY_START@@":
            in_body = True
        elif line == "@@BODY_END@@":
            in_body = False
        elif in_body:
            body_lines.append(line)
        elif cur is not None and "\t" in line:
            parts = line.split("\t")
            if len(parts) == 3:
                add_s, del_s, fpath = parts
                adds = int(add_s) if add_s.isdigit() else 0
                dels = int(del_s) if del_s.isdigit() else 0
                cur["files"].append({"path": fpath, "additions": adds, "deletions": dels})

    if cur is not None:
        cur["body"] = "\n".join(body_lines).strip()
        commits.append(cur)
    return commits


# ---------------------------------------------------------------------------
# Causal history miner (Git fix/revert/hotfix/ADR commits + ADR Markdown docs)
# ---------------------------------------------------------------------------

def _classify_incident(message: str, body: str) -> tuple[str, str]:
    """Return (error_type, severity) inferred from commit message/body."""
    text = f"{message}\n{body}".lower()
    if text.startswith("revert") or "revert:" in text or "regression" in text:
        return "RevertRegression", "high"
    if any(k in text for k in ("deadlock", "race", "livelock", "concurrency")):
        return "ConcurrencyRace", "critical"
    if any(k in text for k in ("oom", "out of memory", "memory leak", "leak")):
        return "MemoryError", "critical"
    if any(k in text for k in ("crash", "panic", "segfault", "nullpointer", "npe", "anr")):
        return "CrashError", "high"
    if any(k in text for k in ("security", "cve", "vuln", "auth bypass")):
        return "SecurityIncident", "critical"
    if "hotfix" in text:
        return "HotfixIncident", "critical"
    return "BugFix", "medium"


def _match_symbols_for_text(
    text: str,
    touched_files: list[str],
    symbols_by_file: dict[str, list[dict[str, Any]]],
    all_symbol_by_short: dict[str, list[str]],
) -> list[str]:
    """Find best matching symbol IDs for a commit or ADR document."""
    matched: list[str] = []
    # 1. Prefer symbols from touched_files explicitly mentioned in text
    for fp in touched_files:
        for sym in symbols_by_file.get(fp, []):
            short = sym["name"].split(".")[-1]
            if len(short) >= 4 and re.search(rf"\b{re.escape(short)}\b", text):
                if sym["id"] not in matched:
                    matched.append(sym["id"])
    # 2. Fallback: first function/method (or any symbol) in each touched file
    if not matched:
        for fp in touched_files:
            file_syms = symbols_by_file.get(fp, [])
            preferred = [s for s in file_syms if s["kind"] in ("function", "method")]
            pick = preferred[0] if preferred else (file_syms[0] if file_syms else None)
            if pick and pick["id"] not in matched:
                matched.append(pick["id"])
            if len(matched) >= 3:
                break
    # 3. For docs without touched_files, match unique short symbol names mentioned in text
    if not matched and not touched_files:
        for short, sids in all_symbol_by_short.items():
            if len(short) >= 5 and len(sids) == 1 and re.search(rf"\b{re.escape(short)}\b", text):
                if sids[0] not in matched:
                    matched.append(sids[0])
                if len(matched) >= 5:
                    break
    return matched[:5]


def _extract_adr_markdown_docs(root: Path, target_files: set[str] | None = None) -> list[dict[str, Any]]:
    """Scan ADR / DECISION Markdown files and extract structured Decision records."""
    docs: list[dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS and not d.startswith(".")]
        for fname in sorted(filenames):
            if not fname.lower().endswith(".md"):
                continue
            fpath = Path(dirpath) / fname
            rel = fpath.relative_to(root).as_posix()
            if target_files is not None and rel not in target_files:
                continue
            rel_low = rel.lower()
            name_low = fname.lower()
            is_adr = (
                "/adr/" in f"/{rel_low}"
                or name_low.startswith("adr")
                or "decision" in name_low
            )
            if not is_adr:
                continue
            try:
                content = fpath.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if not content.strip():
                continue

            # Parse title from first H1 heading or filename
            title_m = re.search(r"^#\s+(.+)$", content, re.MULTILINE)
            title = title_m.group(1).strip() if title_m else f"ADR: {fpath.stem}"

            # Extract Rationale / Context / Decision sections
            rationale = ""
            trade_offs = ""
            sec_m = re.search(
                r"^##+\s*(?:Decision|Rationale|Context)\b[^\n]*\n([\s\S]*?)(?=^##+\s|\Z)",
                content,
                re.MULTILINE | re.IGNORECASE,
            )
            if sec_m:
                rationale = " ".join(line.strip() for line in sec_m.group(1).splitlines() if line.strip())[:320]
            if not rationale:
                non_headings = [ln.strip() for ln in content.splitlines() if ln.strip() and not ln.strip().startswith("#")]
                rationale = " ".join(non_headings)[:320]

            trade_m = re.search(
                r"^##+\s*(?:Consequences|Trade-?offs|Risks)\b[^\n]*\n([\s\S]*?)(?=^##+\s|\Z)",
                content,
                re.MULTILINE | re.IGNORECASE,
            )
            if trade_m:
                trade_offs = " ".join(line.strip() for line in trade_m.group(1).splitlines() if line.strip())[:240]

            slug = re.sub(r"[^A-Za-z0-9]+", "-", fpath.stem).strip("-").upper()[:24] or "ADR"
            docs.append(
                {
                    "id": f"DEC-DOC-{slug}",
                    "title": title[:140],
                    "rationale": rationale or f"Architectural decision documented in {rel}.",
                    "trade_offs": trade_offs,
                    "rel_path": rel,
                    "raw_text": content,
                }
            )
    return docs


def _mine_causal_from_history(
    store: TraceGraphStore,
    root: Path,
    commits: list[dict[str, Any]],
    symbols_by_file: dict[str, list[dict[str, Any]]],
    symbol_by_short_name: dict[str, list[str]],
    known_files: set[str],
    adr_filter: set[str] | None = None,
) -> tuple[int, int]:
    """Automatically mine Incident & Decision causal chains from Git commits and ADR docs."""
    mined_incidents = 0
    mined_decisions = 0
    now = _utc_now()

    for c in commits:
        msg = c["message"]
        body = c.get("body", "")
        full_text = f"{msg}\n{body}".strip()
        touched = [f["path"] for f in c["files"] if f["path"] in known_files]
        matched_syms = _match_symbols_for_text(full_text, touched, symbols_by_file, symbol_by_short_name)

        # 1. Fix / Hotfix / Revert / Bug commits -> Incident (+ Decision when rationale/revert/hotfix)
        if c["is_fix"]:
            inc_id = f"INC-GIT-{c['short_hash'].upper()}"
            error_type, severity = _classify_incident(msg, body)
            root_cause = (body.splitlines()[0].strip() if body else msg)[:280]
            store.conn.execute(
                """
                MERGE (i:Incident {id: $id})
                SET i.title = $title,
                    i.error_type = $error_type,
                    i.root_cause = $root_cause,
                    i.severity = $severity,
                    i.stack_trace = $stack_trace,
                    i.status = 'resolved',
                    i.created_at = $created_at
                """,
                {
                    "id": inc_id,
                    "title": msg[:140],
                    "error_type": error_type,
                    "root_cause": root_cause,
                    "severity": severity,
                    "stack_trace": f"git:{c['short_hash']} ({c['author']})",
                    "created_at": c["timestamp"] or now,
                },
            )
            store.conn.execute(
                """
                MATCH (i:Incident {id: $iid}), (c:Commit {hash: $hash})
                MERGE (i)-[:CAUSED_BY]->(c)
                """,
                {"iid": inc_id, "hash": c["hash"]},
            )
            for sid in matched_syms:
                store.conn.execute(
                    """
                    MATCH (i:Incident {id: $iid}), (s:Symbol {id: $sid})
                    MERGE (i)-[:RAISED_IN]->(s)
                    """,
                    {"iid": inc_id, "sid": sid},
                )
            mined_incidents += 1

            # Also synthesize a paired Decision if it's a revert/hotfix or explains rationale
            if error_type in ("RevertRegression", "HotfixIncident", "ConcurrencyRace") or _RATIONALE_HINT_RE.search(full_text):
                dec_id = f"DEC-GIT-{c['short_hash'].upper()}"
                rationale = (body if body else msg)[:320]
                store.conn.execute(
                    """
                    MERGE (d:Decision {id: $id})
                    SET d.title = $title,
                        d.rationale = $rationale,
                        d.trade_offs = $trade_offs,
                        d.agent = 'git-history-miner',
                        d.confidence = 0.85,
                        d.created_at = $created_at
                    """,
                    {
                        "id": dec_id,
                        "title": f"Auto-mined fix: {msg[:120]}",
                        "rationale": rationale,
                        "trade_offs": f"Mined from commit {c['short_hash']} touching {len(touched)} file(s).",
                        "created_at": c["timestamp"] or now,
                    },
                )
                store.conn.execute(
                    """
                    MATCH (d:Decision {id: $did}), (i:Incident {id: $iid})
                    MERGE (d)-[:ADDRESSED]->(i)
                    """,
                    {"did": dec_id, "iid": inc_id},
                )
                for sid in matched_syms:
                    store.conn.execute(
                        """
                        MATCH (d:Decision {id: $did}), (s:Symbol {id: $sid})
                        MERGE (d)-[:MODIFIED_SYMBOL]->(s)
                        """,
                        {"did": dec_id, "sid": sid},
                    )
                mined_decisions += 1

        # 2. ADR / DECISION / RFC / arch commits -> Decision
        elif _DECISION_COMMIT_RE.search(msg):
            dec_id = f"DEC-GIT-{c['short_hash'].upper()}"
            store.conn.execute(
                """
                MERGE (d:Decision {id: $id})
                SET d.title = $title,
                    d.rationale = $rationale,
                    d.trade_offs = $trade_offs,
                    d.agent = 'git-history-miner',
                    d.confidence = 0.88,
                    d.created_at = $created_at
                """,
                {
                    "id": dec_id,
                    "title": msg[:140],
                    "rationale": (body if body else msg)[:320],
                    "trade_offs": f"Mined from architectural commit {c['short_hash']}.",
                    "created_at": c["timestamp"] or now,
                },
            )
            for sid in matched_syms:
                store.conn.execute(
                    """
                    MATCH (d:Decision {id: $did}), (s:Symbol {id: $sid})
                    MERGE (d)-[:MODIFIED_SYMBOL]->(s)
                    """,
                    {"did": dec_id, "sid": sid},
                )
            mined_decisions += 1

    # 3. ADR / DECISION Markdown documents -> Decision
    for doc in _extract_adr_markdown_docs(root, target_files=adr_filter):
        store.conn.execute(
            """
            MERGE (d:Decision {id: $id})
            SET d.title = $title,
                d.rationale = $rationale,
                d.trade_offs = $trade_offs,
                d.agent = 'adr-doc-miner',
                d.confidence = 0.92,
                d.created_at = $created_at
            """,
            {
                "id": doc["id"],
                "title": doc["title"],
                "rationale": doc["rationale"],
                "trade_offs": doc["trade_offs"] or f"Documented in {doc['rel_path']}.",
                "created_at": now,
            },
        )
        mentioned_syms = _match_symbols_for_text(doc["raw_text"], [], symbols_by_file, symbol_by_short_name)
        for sid in mentioned_syms:
            store.conn.execute(
                """
                MATCH (d:Decision {id: $did}), (s:Symbol {id: $sid})
                MERGE (d)-[:MODIFIED_SYMBOL]->(s)
                """,
                {"did": doc["id"], "sid": sid},
            )
        mined_decisions += 1

    return mined_incidents, mined_decisions


# ---------------------------------------------------------------------------
# Call resolution helper (same-file & imported-file aware)
# ---------------------------------------------------------------------------

_LANG_FAMILY = {
    "python": "python",
    "java": "jvm",
    "kotlin": "jvm",
    "javascript": "js",
    "typescript": "js",
    "go": "go",
    "dart": "dart",
    "c": "c",
    "cpp": "c",
    "rust": "rust",
}

# Common stdlib/builtin method names that should NOT match globally across unrelated files
# (still allowed when defined in the same file or an explicitly imported file).
_NOISY_GLOBAL_CALLS = {
    "join", "str", "int", "float", "bool", "list", "dict", "set", "tuple",
    "push", "pop", "shift", "unshift", "add", "remove", "delete", "get", "put",
    "keys", "values", "items", "split", "strip", "trim", "replace", "format",
    "map", "filter", "reduce", "slice", "splice", "concat", "includes", "indexOf",
    "find", "match", "test", "exec", "toString", "valueOf", "length", "size",
    "clear", "close", "read", "write", "open", "send", "next", "prev", "click",
    "run", "start", "stop", "init", "main", "update", "append", "extend",
    "insert", "sort", "reverse", "copy", "clone", "equals", "hashCode",
}


def _resolve_call_target(
    caller_id: str,
    caller_file: str,
    callee_name: str,
    symbol_by_short_name: dict[str, list[str]],
    imported_files_by_file: dict[str, set[str]],
    file_languages: dict[str, str] | None = None,
) -> str | None:
    targets = list(dict.fromkeys(t for t in symbol_by_short_name.get(callee_name, []) if t != caller_id))
    if not targets:
        return None

    # Filter to compatible language family (e.g. Python->Python, Java<->Kotlin, JS<->TS)
    if file_languages:
        caller_fam = _LANG_FAMILY.get(file_languages.get(caller_file, ""), "")
        if caller_fam:
            compat = []
            for t in targets:
                t_file = t.split("::", 1)[0]
                t_fam = _LANG_FAMILY.get(file_languages.get(t_file, ""), "")
                if not t_fam or t_fam == caller_fam:
                    compat.append(t)
            targets = compat
            if not targets:
                return None

    # 1. Prefer same file
    same_file = [t for t in targets if t.startswith(f"{caller_file}::")]
    if len(same_file) == 1:
        return same_file[0]
    # 2. Prefer explicitly imported files
    imp_files = imported_files_by_file.get(caller_file, set())
    if imp_files:
        in_imports = [t for t in targets if t.split("::", 1)[0] in imp_files]
        if len(in_imports) == 1:
            return in_imports[0]
    # 3. Global unique fallback (skip noisy builtin/stdlib method names)
    if len(targets) == 1 and callee_name not in _NOISY_GLOBAL_CALLS:
        return targets[0]
    return None


# ---------------------------------------------------------------------------
# Main Repository Indexer (Full & Incremental)
# ---------------------------------------------------------------------------

def _load_existing_graph_symbols(
    store: TraceGraphStore,
) -> tuple[set[str], dict[str, str], dict[str, str], dict[str, list[dict[str, Any]]], dict[str, list[str]]]:
    """Load existing File and Symbol lookup tables from Relate for incremental resolution."""
    known_files: set[str] = set()
    file_langs: dict[str, str] = {}
    module_to_path: dict[str, str] = {}
    symbols_by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
    symbol_by_short: dict[str, list[str]] = defaultdict(list)

    for r in store.execute("MATCH (f:File) RETURN f.path AS path, f.language AS lang")[0]:
        p = r["path"]
        lang = r.get("lang") or ""
        known_files.add(p)
        file_langs[p] = lang
        register_file_module_keys(p, lang, module_to_path)

    for r in store.execute(
        "MATCH (s:Symbol) RETURN s.id AS id, s.name AS name, s.kind AS kind, s.file_path AS fp"
    )[0]:
        fp = r.get("fp") or ""
        symbols_by_file[fp].append({"id": r["id"], "name": r["name"], "kind": r.get("kind") or "function"})
        short = r["name"].split(".")[-1]
        if r["id"] not in symbol_by_short[short]:
            symbol_by_short[short].append(r["id"])
        if r["id"] not in symbol_by_short[r["name"]]:
            symbol_by_short[r["name"]].append(r["id"])

    return known_files, file_langs, module_to_path, symbols_by_file, symbol_by_short


def _recompute_co_changes_from_store(store: TraceGraphStore) -> int:
    """Recompute CO_CHANGED edges accurately from persisted Commit-[:MODIFIED]->File edges."""
    rows, _, _ = store.execute(
        """
        MATCH (c:Commit)-[:MODIFIED]->(f:File)
        RETURN c.hash AS hash, collect(DISTINCT f.path) AS files
        """
    )
    file_commit_counts: Counter[str] = Counter()
    pair_counts: Counter[tuple[str, str]] = Counter()
    for r in rows:
        touched = sorted(set(r.get("files") or []))
        for fp in touched:
            file_commit_counts[fp] += 1
        if 2 <= len(touched) <= 15:
            for a, b in combinations(touched, 2):
                pair_counts[(a, b)] += 1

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
    return co_change_edges


def index_repository(
    repo_path: str | Path,
    store: TraceGraphStore,
    max_commits: int = 80,
    incremental: bool = False,
    auto_causal: bool = True,
) -> dict[str, Any]:
    """Index a local Git repository into Relate (.rl) with multi-language parsing, incremental diff, and causal mining."""
    root = Path(repo_path).resolve()
    head_commit = _git_head_commit(root)
    meta = store.get_index_meta()
    last_commit = (meta or {}).get("last_commit") or None

    use_incremental = (
        incremental
        and bool(last_commit)
        and bool(head_commit)
        and _git_commit_exists(root, last_commit)
    )

    deleted_files: set[str] = set()
    target_rel_files: set[str] | None = None
    adr_filter: set[str] | None = None

    if use_incremental and last_commit and head_commit:
        changed_all, deleted_all = _git_changed_files(root, last_commit)
        if last_commit == head_commit and not changed_all and not deleted_all:
            return {
                "repo": str(root),
                "mode": "incremental",
                "up_to_date": True,
                "head_commit": head_commit,
                "last_commit": last_commit,
                "files_indexed": 0,
                "files_deleted": 0,
                "symbols_indexed": 0,
                "import_edges": 0,
                "call_edges": 0,
                "test_edges": 0,
                "commits_indexed": 0,
                "co_change_edges": 0,
                "mined_incidents": 0,
                "mined_decisions": 0,
            }
        deleted_files = {p for p in deleted_all if Path(p).suffix.lower() in EXT_LANG}
        target_rel_files = {p for p in changed_all if Path(p).suffix.lower() in EXT_LANG}
        adr_filter = {p for p in changed_all if p.lower().endswith(".md")}

    files: list[dict[str, Any]] = []
    all_symbols: list[dict[str, Any]] = []
    symbols_by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
    symbol_by_short_name: dict[str, list[str]] = defaultdict(list)
    file_imports: dict[str, set[str]] = {}
    file_languages: dict[str, str] = {}
    calls_by_symbol: dict[str, Counter[str]] = {}
    tests_found: list[dict[str, Any]] = []
    module_to_path: dict[str, str] = {}
    known_files: set[str] = set()

    if use_incremental:
        # Seed lookup tables with already-indexed files/symbols (excluding deleted/re-indexed ones)
        ex_files, ex_file_langs, ex_mod_map, ex_syms_by_file, ex_sym_short = _load_existing_graph_symbols(store)
        stale = deleted_files | (target_rel_files or set())
        known_files = ex_files - stale
        file_languages.update({k: v for k, v in ex_file_langs.items() if k not in stale})
        module_to_path.update({k: v for k, v in ex_mod_map.items() if v not in stale})
        for fp, slist in ex_syms_by_file.items():
            if fp not in stale:
                symbols_by_file[fp].extend(slist)
                for s in slist:
                    short = s["name"].split(".")[-1]
                    if s["id"] not in symbol_by_short_name[short]:
                        symbol_by_short_name[short].append(s["id"])
                    if s["id"] not in symbol_by_short_name[s["name"]]:
                        symbol_by_short_name[s["name"]].append(s["id"])

        scan_paths = [root / rel for rel in sorted(target_rel_files or set()) if (root / rel).is_file()]
    else:
        scan_paths = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS and not d.startswith(".")]
            for fname in sorted(filenames):
                if Path(fname).suffix.lower() in EXT_LANG:
                    scan_paths.append(Path(dirpath) / fname)

    for fpath in scan_paths:
        ext = fpath.suffix.lower()
        lang = EXT_LANG.get(ext)
        if not lang:
            continue
        rel = fpath.relative_to(root).as_posix()
        try:
            src = fpath.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        loc = len(src.splitlines())
        files.append({"path": rel, "language": lang, "loc": loc})
        known_files.add(rel)
        file_languages[rel] = lang
        register_file_module_keys(rel, lang, module_to_path)

        parsed = parse_source_file(rel, lang, src)
        for sym in parsed.symbols:
            all_symbols.append(sym)
            symbols_by_file[rel].append(sym)
            short = sym["name"].split(".")[-1]
            if sym["id"] not in symbol_by_short_name[short]:
                symbol_by_short_name[short].append(sym["id"])
            if sym["id"] not in symbol_by_short_name[sym["name"]]:
                symbol_by_short_name[sym["name"]].append(sym["id"])
        file_imports[rel] = parsed.imports
        calls_by_symbol.update(parsed.calls_by_symbol)
        tests_found.extend(parsed.tests)

    # Write static structure + Git history + causal chains inside a Relate transaction
    try:
        # Clean deleted files in incremental mode
        for del_fp in deleted_files:
            store.conn.execute(
                """
                MATCH (f:File {path: $p})
                OPTIONAL MATCH (f)-[:DEFINES]->(s:Symbol)
                DETACH DELETE s, f
                """,
                {"p": del_fp},
            )

        # Clean stale outgoing IMPORTS / CALLS / removed Symbols on re-indexed files
        if use_incremental and files:
            new_sids_by_file: dict[str, set[str]] = defaultdict(set)
            for sym in all_symbols:
                new_sids_by_file[sym["file_path"]].add(sym["id"])
            for f in files:
                fp = f["path"]
                store.conn.execute(
                    "MATCH (f:File {path: $p})-[r:IMPORTS]->() DELETE r",
                    {"p": fp},
                )
                store.conn.execute(
                    "MATCH (f:File {path: $p})-[:DEFINES]->(s:Symbol)-[r:CALLS]->() DELETE r",
                    {"p": fp},
                )
                # Remove symbols that no longer exist in this file
                existing_syms = store.execute(
                    "MATCH (f:File {path: $p})-[:DEFINES]->(s:Symbol) RETURN s.id AS id",
                    {"p": fp},
                )[0]
                keep_ids = new_sids_by_file.get(fp, set())
                for row in existing_syms:
                    if row["id"] not in keep_ids:
                        store.conn.execute(
                            "MATCH (s:Symbol {id: $sid}) DETACH DELETE s",
                            {"sid": row["id"]},
                        )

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
        imported_files_by_file: dict[str, set[str]] = defaultdict(set)
        for rel, imps in file_imports.items():
            lang = file_languages.get(rel, "")
            for imp in imps:
                target = resolve_import_target(rel, imp, lang, known_files, module_to_path)
                if target and target != rel and target in known_files:
                    imported_files_by_file[rel].add(target)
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
            caller_file = caller_id.split("::", 1)[0]
            for callee_name, weight in counter.items():
                target_sid = _resolve_call_target(
                    caller_id,
                    caller_file,
                    callee_name,
                    symbol_by_short_name,
                    imported_files_by_file,
                    file_languages=file_languages,
                )
                if target_sid:
                    store.conn.execute(
                        """
                        MATCH (a:Symbol {id: $src}), (b:Symbol {id: $dst})
                        MERGE (a)-[r:CALLS]->(b)
                        SET r.weight = $w
                        """,
                        {"src": caller_id, "dst": target_sid, "w": int(weight)},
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
        commits = _parse_git_log(
            root,
            max_commits=max_commits,
            since_commit=last_commit if use_incremental else None,
        )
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
            if not use_incremental and 2 <= len(touched) <= 15:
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
            elif use_incremental and last_commit and c["hash"] != last_commit:
                # Stitch oldest new commit onto previous HEAD
                store.conn.execute(
                    """
                    MATCH (prev:Commit {hash: $prev}), (cur:Commit {hash: $cur})
                    MERGE (prev)-[:PRECEDES]->(cur)
                    """,
                    {"prev": last_commit, "cur": c["hash"]},
                )

        if use_incremental:
            co_change_edges = _recompute_co_changes_from_store(store) if commits else 0
        else:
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

        # Automatic causal mining from Git commits & ADR Markdown docs
        mined_incidents = 0
        mined_decisions = 0
        if auto_causal:
            mined_incidents, mined_decisions = _mine_causal_from_history(
                store=store,
                root=root,
                commits=commits,
                symbols_by_file=symbols_by_file,
                symbol_by_short_name=symbol_by_short_name,
                known_files=known_files,
                adr_filter=adr_filter if use_incremental else None,
            )

        mode = "incremental" if use_incremental else "full"
        store.set_index_meta(str(root), head_commit, mode=mode)
        store.conn.commit()
        store.flush()
    except Exception:
        store.conn.rollback()
        raise

    return {
        "repo": str(root),
        "mode": mode,
        "up_to_date": False,
        "head_commit": head_commit,
        "previous_commit": last_commit,
        "files_indexed": len(files),
        "files_deleted": len(deleted_files),
        "symbols_indexed": len(all_symbols),
        "import_edges": import_edges,
        "call_edges": call_edges,
        "test_edges": test_edges,
        "commits_indexed": len(commits),
        "co_change_edges": co_change_edges,
        "mined_incidents": mined_incidents,
        "mined_decisions": mined_decisions,
    }


# ---------------------------------------------------------------------------
# Git post-commit Hook Installer
# ---------------------------------------------------------------------------

def install_git_hook(
    repo_path: str | Path,
    db_path: str | Path = "data/tracegraph.rl",
    uninstall: bool = False,
) -> dict[str, Any]:
    """Install or uninstall a silent background post-commit Git hook for incremental indexing."""
    root = Path(repo_path).resolve()
    git_dir = root / ".git"
    if not git_dir.exists():
        raise ValueError(f"Not a Git repository: {root}")
    hooks_dir = git_dir / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook_file = hooks_dir / "post-commit"

    existing = hook_file.read_text(encoding="utf-8") if hook_file.exists() else ""
    block_re = re.compile(
        rf"\n?{re.escape(HOOK_START)}[\s\S]*?{re.escape(HOOK_END)}\n?",
        re.MULTILINE,
    )
    cleaned = block_re.sub("\n", existing)

    if uninstall:
        if hook_file.exists():
            if cleaned.strip() in ("", "#!/bin/sh", "#!/usr/bin/env bash"):
                hook_file.unlink()
                return {"action": "uninstalled", "hook_path": str(hook_file), "removed_file": True}
            hook_file.write_text(cleaned.rstrip() + "\n", encoding="utf-8")
            return {"action": "uninstalled", "hook_path": str(hook_file), "removed_file": False}
        return {"action": "noop", "hook_path": str(hook_file), "removed_file": False}

    db_abs = Path(db_path)
    if not db_abs.is_absolute():
        db_abs = (root / db_abs).resolve()

    pkg_root = Path(__file__).resolve().parents[1]
    py_exe = sys.executable or "python3"
    snippet = "\n".join(
        [
            HOOK_START,
            f"PYTHONPATH={shlex.quote(str(pkg_root))}${{PYTHONPATH:+:$PYTHONPATH}} \\",
            f"  {shlex.quote(py_exe)} -m tracegraph index {shlex.quote(str(root))} \\",
            f"  --db {shlex.quote(str(db_abs))} --incremental >/dev/null 2>&1 &",
            HOOK_END,
        ]
    )

    if not cleaned.strip():
        new_content = f"#!/bin/sh\n\n{snippet}\n"
    else:
        new_content = cleaned.rstrip() + "\n\n" + snippet + "\n"

    hook_file.write_text(new_content, encoding="utf-8")
    current_mode = hook_file.stat().st_mode
    hook_file.chmod(current_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    return {
        "action": "installed",
        "hook_path": str(hook_file),
        "repo": str(root),
        "db_path": str(db_abs),
        "executable": os.access(hook_file, os.X_OK),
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
