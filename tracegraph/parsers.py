"""Zero-dependency multi-language symbol, import, call, and test extractors.

Supports:
- Python (.py) via stdlib `ast`
- Kotlin (.kt, .kts)
- Java (.java)
- Go (.go)
- Dart (.dart)
- TypeScript / JavaScript (.ts, .tsx, .js, .jsx, .mjs, .cjs)
"""

from __future__ import annotations

import ast
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

EXT_LANG: dict[str, str] = {
    ".py": "python",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".java": "java",
    ".go": "go",
    ".dart": "dart",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".rs": "rust",
    ".cpp": "cpp",
    ".c": "c",
}

_COMMON_NON_CALLS = {
    "if", "else", "for", "while", "switch", "case", "when", "catch", "try",
    "finally", "return", "throw", "new", "typeof", "sizeof", "instanceof",
    "await", "yield", "delete", "void", "super", "this", "self", "class",
    "struct", "interface", "enum", "fun", "func", "function", "def", "import",
    "package", "export", "default", "const", "let", "var", "val", "final",
    "static", "public", "private", "protected", "internal", "override",
    "suspend", "inline", "operator", "async", "sync", "defer", "go", "select",
    "chan", "map", "make", "len", "cap", "append", "copy", "close", "panic",
    "recover", "print", "println", "printf", "sprintf", "fmt", "assert",
    "require", "check", "error", "range", "in", "is", "as", "not", "and", "or",
    "true", "false", "null", "nil", "none", "undefined", "constructor", "init",
    "get", "set", "with", "synchronized", "do", "repeat", "until",
}

_CALL_RE = re.compile(r"(?:\b[A-Za-z_]\w*\s*\.\s*)?(\b[A-Za-z_]\w*)\s*(?:<[^>\n;{}]{1,40}>)?\s*\(")


@dataclass
class ParsedFile:
    symbols: list[dict[str, Any]] = field(default_factory=list)
    imports: set[str] = field(default_factory=set)
    calls_by_symbol: dict[str, Counter[str]] = field(default_factory=lambda: defaultdict(Counter))
    tests: list[dict[str, Any]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Python AST extractor
# ---------------------------------------------------------------------------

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
        doc = ast.get_docstring(node)
        self.symbols.append(
            {
                "id": sid,
                "name": node.name,
                "kind": "class",
                "file_path": self.rel_path,
                "start_line": node.lineno,
                "end_line": getattr(node, "end_lineno", node.lineno),
                "signature": f"class {node.name}",
                "summary": doc.splitlines()[0] if doc else "",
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
        doc = ast.get_docstring(node)
        self.symbols.append(
            {
                "id": sid,
                "name": qname,
                "kind": kind,
                "file_path": self.rel_path,
                "start_line": node.lineno,
                "end_line": getattr(node, "end_lineno", node.lineno),
                "signature": sig,
                "summary": doc.splitlines()[0] if doc else "",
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


def _parse_python(rel_path: str, src: str) -> ParsedFile:
    parsed = ParsedFile()
    try:
        tree = ast.parse(src, filename=rel_path)
    except SyntaxError:
        return parsed
    visitor = _PySymbolVisitor(rel_path)
    visitor.visit(tree)
    parsed.symbols = visitor.symbols
    parsed.imports = visitor.imports
    parsed.calls_by_symbol = visitor.calls_by_symbol
    fname = Path(rel_path).name
    if fname.startswith("test_") or fname.endswith("_test.py"):
        for sym in visitor.symbols:
            if sym["name"].split(".")[-1].startswith("test_"):
                parsed.tests.append(
                    {
                        "id": f"TEST::{sym['id']}",
                        "name": sym["name"],
                        "file_path": rel_path,
                        "symbol_id": sym["id"],
                        "status": "pass",
                    }
                )
    return parsed


# ---------------------------------------------------------------------------
# Brace-language lexical sanitizer (preserves line numbers & layout)
# ---------------------------------------------------------------------------

def _strip_comments_and_strings(src: str, *, allow_backtick: bool = True, allow_triple: bool = True) -> str:
    """Replace comments and string literal bodies with spaces while preserving newlines."""
    out: list[str] = []
    n = len(src)
    i = 0
    while i < n:
        ch = src[i]
        nxt = src[i + 1] if i + 1 < n else ""

        # Line comment //
        if ch == "/" and nxt == "/":
            out.append("  ")
            i += 2
            while i < n and src[i] != "\n":
                out.append(" ")
                i += 1
            continue

        # Block comment /* ... */
        if ch == "/" and nxt == "*":
            out.append("  ")
            i += 2
            while i < n:
                if src[i] == "*" and i + 1 < n and src[i + 1] == "/":
                    out.append("  ")
                    i += 2
                    break
                out.append("\n" if src[i] == "\n" else " ")
                i += 1
            continue

        # Triple-quoted strings """...""" or '''...'''
        if allow_triple and ch in ('"', "'") and src[i : i + 3] == ch * 3:
            quote3 = ch * 3
            out.append("   ")
            i += 3
            while i < n:
                if src[i : i + 3] == quote3:
                    out.append("   ")
                    i += 3
                    break
                out.append("\n" if src[i] == "\n" else " ")
                i += 1
            continue

        # Backtick template/raw strings `...`
        if allow_backtick and ch == "`":
            out.append(" ")
            i += 1
            while i < n:
                if src[i] == "\\" and i + 1 < n:
                    out.append("  ")
                    i += 2
                    continue
                if src[i] == "`":
                    out.append(" ")
                    i += 1
                    break
                out.append("\n" if src[i] == "\n" else " ")
                i += 1
            continue

        # Standard single/double quoted strings
        if ch in ('"', "'"):
            quote = ch
            out.append(" ")
            i += 1
            while i < n:
                if src[i] == "\\" and i + 1 < n:
                    out.append("  ")
                    i += 2
                    continue
                if src[i] == quote:
                    out.append(" ")
                    i += 1
                    break
                if src[i] == "\n":
                    out.append("\n")
                    i += 1
                    break
                out.append(" ")
                i += 1
            continue

        out.append(ch)
        i += 1
    return "".join(out)


def _find_matching_brace_line(lines: list[str], start_idx: int) -> int:
    """Given 0-based line index where a block starts (contains '{' or opens on next lines), return 1-based end_line."""
    depth = 0
    seen_open = False
    n = len(lines)
    for idx in range(start_idx, n):
        line = lines[idx]
        for ch in line:
            if ch == "{":
                depth += 1
                seen_open = True
            elif ch == "}":
                depth -= 1
                if seen_open and depth <= 0:
                    return idx + 1
        # If no '{' appeared within 3 lines, treat as single-statement / expression-bodied
        if not seen_open and idx - start_idx >= 3:
            return start_idx + 1
    return start_idx + 1


def _extract_calls_from_slice(clean_lines: list[str], start_line: int, end_line: int, skip_first_name: str | None = None) -> Counter[str]:
    """Extract function/method call names inside [start_line, end_line] (1-based inclusive)."""
    counts: Counter[str] = Counter()
    start_idx = max(0, start_line - 1)
    end_idx = min(len(clean_lines), end_line)
    for idx in range(start_idx, end_idx):
        line = clean_lines[idx]
        for m in _CALL_RE.finditer(line):
            name = m.group(1)
            if not name or name.lower() in _COMMON_NON_CALLS:
                continue
            # Skip the declaration's own signature match on the declaration line
            if idx == start_idx and skip_first_name and name == skip_first_name:
                skip_first_name = None
                continue
            counts[name] += 1
    return counts


def _make_symbol(
    rel_path: str,
    qname: str,
    kind: str,
    start_line: int,
    end_line: int,
    signature: str,
    summary: str = "",
) -> dict[str, Any]:
    return {
        "id": f"{rel_path}::{qname}",
        "name": qname,
        "kind": kind,
        "file_path": rel_path,
        "start_line": start_line,
        "end_line": max(start_line, end_line),
        "signature": signature.strip()[:160],
        "summary": summary.strip()[:200],
    }


def _preceding_doc_comment(raw_lines: list[str], start_idx: int) -> str:
    """Return a short 1-line summary from comments directly above start_idx."""
    idx = start_idx - 1
    while idx >= 0 and raw_lines[idx].strip().startswith("@"):
        idx -= 1
    if idx < 0:
        return ""
    line = raw_lines[idx].strip()
    if line.startswith("///") or line.startswith("//"):
        return line.lstrip("/ ").strip()
    if line.endswith("*/"):
        while idx >= 0:
            cur = raw_lines[idx].strip()
            cleaned = cur.lstrip("/* ").rstrip("*/ ").strip()
            if cleaned and not cleaned.startswith("@"):
                return cleaned
            if "/*" in cur:
                break
            idx -= 1
    return ""


# ---------------------------------------------------------------------------
# Kotlin extractor (.kt, .kts)
# ---------------------------------------------------------------------------

_KT_IMPORT_RE = re.compile(r"^\s*import\s+([A-Za-z_][\w.]*)")
_KT_TYPE_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|open|abstract|final|sealed|data|enum|inner|annotation|value|companion|actual|expect)\s+)*"
    r"(class|interface|object)\s+([A-Za-z_]\w*)"
)
_KT_FUN_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|open|abstract|final|override|suspend|inline|noinline|crossinline|operator|infix|tailrec|external|actual|expect)\s+)*"
    r"fun\s+(?:<[^>]+>\s*)?(?:([A-Za-z_]\w*(?:<[^>]+>)?)\.)?([A-Za-z_]\w*)\s*\(([^)]*)\)"
)


def _parse_kotlin(rel_path: str, src: str) -> ParsedFile:
    parsed = ParsedFile()
    raw_lines = src.splitlines()
    clean = _strip_comments_and_strings(src, allow_backtick=False, allow_triple=True)
    clean_lines = clean.splitlines()

    for line in raw_lines:
        m = _KT_IMPORT_RE.match(line)
        if m:
            parsed.imports.add(m.group(1))

    # Track enclosing classes via (name, end_line)
    class_stack: list[tuple[str, int]] = []
    is_test_file = "test" in rel_path.lower()

    for idx, line in enumerate(clean_lines):
        lineno = idx + 1
        while class_stack and lineno > class_stack[-1][1]:
            class_stack.pop()

        mt = _KT_TYPE_RE.match(line)
        if mt:
            kind_kw, name = mt.group(1), mt.group(2)
            end_line = _find_matching_brace_line(clean_lines, idx) if "{" in line or (idx + 1 < len(clean_lines) and "{" in clean_lines[idx + 1]) else lineno
            qname = f"{class_stack[-1][0]}.{name}" if class_stack else name
            sym = _make_symbol(
                rel_path, qname, "interface" if kind_kw == "interface" else "class",
                lineno, end_line, f"{kind_kw} {qname}", _preceding_doc_comment(raw_lines, idx),
            )
            parsed.symbols.append(sym)
            if end_line > lineno:
                class_stack.append((qname, end_line))
            continue

        mf = _KT_FUN_RE.match(line)
        if mf:
            recv, fname, params = mf.group(1), mf.group(2), mf.group(3)
            if recv:
                recv_clean = recv.split("<", 1)[0]
                qname = f"{recv_clean}.{fname}"
                kind = "method"
            elif class_stack:
                qname = f"{class_stack[-1][0]}.{fname}"
                kind = "method"
            else:
                qname = fname
                kind = "function"
            has_brace = "{" in line or (idx + 1 < len(clean_lines) and "{" in clean_lines[idx + 1] and "=" not in line)
            end_line = _find_matching_brace_line(clean_lines, idx) if has_brace else lineno
            sig = f"fun {qname}({params.strip()})"
            sym = _make_symbol(rel_path, qname, kind, lineno, end_line, sig, _preceding_doc_comment(raw_lines, idx))
            parsed.symbols.append(sym)

            calls = _extract_calls_from_slice(clean_lines, lineno, end_line, skip_first_name=fname)
            if calls:
                parsed.calls_by_symbol[sym["id"]].update(calls)

            has_test_anno = idx > 0 and "@Test" in raw_lines[idx - 1]
            if has_test_anno or (is_test_file and fname.lower().startswith("test")):
                parsed.tests.append(
                    {"id": f"TEST::{sym['id']}", "name": qname, "file_path": rel_path, "symbol_id": sym["id"], "status": "pass"}
                )

    return parsed


# ---------------------------------------------------------------------------
# Java extractor (.java)
# ---------------------------------------------------------------------------

_JAVA_IMPORT_RE = re.compile(r"^\s*import\s+(?:static\s+)?([A-Za-z_][\w.]*)\s*;")
_JAVA_TYPE_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|abstract|final|static|sealed|non-sealed)\s+)*"
    r"(class|interface|enum|record)\s+([A-Za-z_]\w*)"
)
_JAVA_METHOD_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|static|final|abstract|synchronized|native|default|strictfp)\s+)+"
    r"(?:<[^>]+>\s*)?(?:[A-Za-z_][\w.<>,\[\]\s?]*?)\s+([A-Za-z_]\w*)\s*\(([^)]*)\)\s*(?:throws\s+[^{;]+)?\{"
)


def _parse_java(rel_path: str, src: str) -> ParsedFile:
    parsed = ParsedFile()
    raw_lines = src.splitlines()
    clean = _strip_comments_and_strings(src, allow_backtick=False, allow_triple=True)
    clean_lines = clean.splitlines()

    for line in raw_lines:
        m = _JAVA_IMPORT_RE.match(line)
        if m:
            parsed.imports.add(m.group(1))

    class_stack: list[tuple[str, int]] = []
    is_test_file = "test" in rel_path.lower()

    for idx, line in enumerate(clean_lines):
        lineno = idx + 1
        while class_stack and lineno > class_stack[-1][1]:
            class_stack.pop()

        mt = _JAVA_TYPE_RE.match(line)
        if mt:
            kind_kw, name = mt.group(1), mt.group(2)
            end_line = _find_matching_brace_line(clean_lines, idx)
            qname = f"{class_stack[-1][0]}.{name}" if class_stack else name
            sym = _make_symbol(
                rel_path, qname, "interface" if kind_kw == "interface" else "class",
                lineno, end_line, f"{kind_kw} {qname}", _preceding_doc_comment(raw_lines, idx),
            )
            parsed.symbols.append(sym)
            if end_line > lineno:
                class_stack.append((qname, end_line))
            continue

        mm = _JAVA_METHOD_RE.match(line)
        if mm and class_stack:
            mname, params = mm.group(1), mm.group(2)
            if mname.lower() in _COMMON_NON_CALLS:
                continue
            qname = f"{class_stack[-1][0]}.{mname}"
            end_line = _find_matching_brace_line(clean_lines, idx)
            sym = _make_symbol(
                rel_path, qname, "method", lineno, end_line,
                f"{qname}({params.strip()})", _preceding_doc_comment(raw_lines, idx),
            )
            parsed.symbols.append(sym)
            calls = _extract_calls_from_slice(clean_lines, lineno, end_line, skip_first_name=mname)
            if calls:
                parsed.calls_by_symbol[sym["id"]].update(calls)

            has_test_anno = idx > 0 and "@Test" in raw_lines[idx - 1]
            if has_test_anno or (is_test_file and mname.lower().startswith("test")):
                parsed.tests.append(
                    {"id": f"TEST::{sym['id']}", "name": qname, "file_path": rel_path, "symbol_id": sym["id"], "status": "pass"}
                )

    return parsed


# ---------------------------------------------------------------------------
# Go extractor (.go)
# ---------------------------------------------------------------------------

_GO_SINGLE_IMPORT_RE = re.compile(r'^\s*import\s+(?:[A-Za-z_.]\w*\s+)?"([^"]+)"')
_GO_BLOCK_IMPORT_START_RE = re.compile(r"^\s*import\s*\(")
_GO_QUOTED_STR_RE = re.compile(r'"([^"]+)"')
_GO_TYPE_RE = re.compile(r"^\s*type\s+([A-Za-z_]\w*)\s+(struct|interface)\b")
_GO_FUNC_RE = re.compile(
    r"^\s*func\s+(?:\(\s*(?:[A-Za-z_]\w*\s+)?\*?([A-Za-z_]\w*)(?:\[[^\]]+\])?\s*\)\s*)?([A-Za-z_]\w*)(?:\[[^\]]+\])?\s*\(([^)]*)\)"
)


def _parse_go(rel_path: str, src: str) -> ParsedFile:
    parsed = ParsedFile()
    raw_lines = src.splitlines()
    clean = _strip_comments_and_strings(src, allow_backtick=True, allow_triple=False)
    clean_lines = clean.splitlines()

    # Parse imports from raw_lines
    in_import_block = False
    for line in raw_lines:
        if in_import_block:
            if ")" in line:
                in_import_block = False
                continue
            m = _GO_QUOTED_STR_RE.search(line)
            if m:
                parsed.imports.add(m.group(1))
            continue
        if _GO_BLOCK_IMPORT_START_RE.match(line):
            in_import_block = True
            continue
        m = _GO_SINGLE_IMPORT_RE.match(line)
        if m:
            parsed.imports.add(m.group(1))

    is_test_file = rel_path.endswith("_test.go")

    for idx, line in enumerate(clean_lines):
        lineno = idx + 1
        mt = _GO_TYPE_RE.match(line)
        if mt:
            tname, tkind = mt.group(1), mt.group(2)
            end_line = _find_matching_brace_line(clean_lines, idx) if "{" in line else lineno
            sym = _make_symbol(
                rel_path, tname, "interface" if tkind == "interface" else "class",
                lineno, end_line, f"type {tname} {tkind}", _preceding_doc_comment(raw_lines, idx),
            )
            parsed.symbols.append(sym)
            continue

        mf = _GO_FUNC_RE.match(line)
        if mf:
            recv, fname, params = mf.group(1), mf.group(2), mf.group(3)
            qname = f"{recv}.{fname}" if recv else fname
            kind = "method" if recv else "function"
            end_line = _find_matching_brace_line(clean_lines, idx)
            sig = f"func ({recv}) {fname}({params.strip()})" if recv else f"func {fname}({params.strip()})"
            sym = _make_symbol(rel_path, qname, kind, lineno, end_line, sig, _preceding_doc_comment(raw_lines, idx))
            parsed.symbols.append(sym)
            calls = _extract_calls_from_slice(clean_lines, lineno, end_line, skip_first_name=fname)
            if calls:
                parsed.calls_by_symbol[sym["id"]].update(calls)

            if is_test_file and (fname.startswith("Test") or fname.startswith("Benchmark")):
                parsed.tests.append(
                    {"id": f"TEST::{sym['id']}", "name": qname, "file_path": rel_path, "symbol_id": sym["id"], "status": "pass"}
                )

    return parsed


# ---------------------------------------------------------------------------
# Dart extractor (.dart)
# ---------------------------------------------------------------------------

_DART_IMPORT_RE = re.compile(r"""^\s*(?:import|export|part)\s+['"]([^'"]+)['"]""")
_DART_TYPE_RE = re.compile(
    r"^\s*(?:abstract\s+|base\s+|final\s+|interface\s+|sealed\s+|mixin\s+)*"
    r"(class|mixin|extension|enum)\s+([A-Za-z_]\w*)"
)
_DART_FUNC_RE = re.compile(
    r"^\s*(?:static\s+|external\s+|factory\s+|const\s+)*"
    r"(?:(?:[A-Za-z_][\w.<>,?\s]*?)\s+)?"
    r"([A-Za-z_]\w*)\s*(?:<[^>]+>)?\s*\(([^)]*)\)\s*(?:async\*?|sync\*)?\s*(?:\{|=>)"
)


def _parse_dart(rel_path: str, src: str) -> ParsedFile:
    parsed = ParsedFile()
    raw_lines = src.splitlines()
    clean = _strip_comments_and_strings(src, allow_backtick=False, allow_triple=True)
    clean_lines = clean.splitlines()

    for line in raw_lines:
        m = _DART_IMPORT_RE.match(line)
        if m:
            parsed.imports.add(m.group(1))

    class_stack: list[tuple[str, int]] = []
    is_test_file = rel_path.endswith("_test.dart")

    for idx, line in enumerate(clean_lines):
        lineno = idx + 1
        while class_stack and lineno > class_stack[-1][1]:
            class_stack.pop()

        mt = _DART_TYPE_RE.match(line)
        if mt:
            tkind, tname = mt.group(1), mt.group(2)
            end_line = _find_matching_brace_line(clean_lines, idx)
            sym = _make_symbol(
                rel_path, tname, "class", lineno, end_line,
                f"{tkind} {tname}", _preceding_doc_comment(raw_lines, idx),
            )
            parsed.symbols.append(sym)
            if end_line > lineno:
                class_stack.append((tname, end_line))
            continue

        mf = _DART_FUNC_RE.match(line)
        if mf:
            fname, params = mf.group(1), mf.group(2)
            if fname.lower() in _COMMON_NON_CALLS:
                continue
            # Avoid matching constructors identical to enclosing class name unless useful; allow methods/functions
            if class_stack and fname == class_stack[-1][0]:
                continue
            qname = f"{class_stack[-1][0]}.{fname}" if class_stack else fname
            kind = "method" if class_stack else "function"
            end_line = _find_matching_brace_line(clean_lines, idx) if "{" in line else lineno
            sym = _make_symbol(
                rel_path, qname, kind, lineno, end_line,
                f"{qname}({params.strip()})", _preceding_doc_comment(raw_lines, idx),
            )
            parsed.symbols.append(sym)
            calls = _extract_calls_from_slice(clean_lines, lineno, end_line, skip_first_name=fname)
            if calls:
                parsed.calls_by_symbol[sym["id"]].update(calls)

            if is_test_file and (fname.lower().startswith("test") or fname == "main"):
                parsed.tests.append(
                    {"id": f"TEST::{sym['id']}", "name": qname, "file_path": rel_path, "symbol_id": sym["id"], "status": "pass"}
                )

    return parsed


# ---------------------------------------------------------------------------
# TypeScript / JavaScript extractor (.ts, .tsx, .js, .jsx, .mjs, .cjs)
# ---------------------------------------------------------------------------

_TS_IMPORT_FROM_RE = re.compile(r"""(?:import|export)\s+[^'"]*?\s+from\s+['"]([^'"]+)['"]""")
_TS_IMPORT_SIDE_RE = re.compile(r"""^\s*import\s+['"]([^'"]+)['"]""")
_TS_REQUIRE_RE = re.compile(r"""require\(\s*['"]([^'"]+)['"]\s*\)""")
_TS_TYPE_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:declare\s+)?(?:abstract\s+)?(class|interface|enum)\s+([A-Za-z_$][\w$]*)"
)
_TS_FUNC_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)\s*(?:<[^>]+>)?\s*\(([^)]*)\)"
)
_TS_ARROW_RE = re.compile(
    r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?:async\s+)?(?:\(([^)]*)\)|([A-Za-z_$][\w$]*))\s*(?::[^=]+)?=>"
)
_TS_METHOD_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|static|readonly|override|async|get|set)\s+)*"
    r"([A-Za-z_$][\w$]*)\s*(?:<[^>]+>)?\s*\(([^)]*)\)\s*(?::[^{;]+)?\{"
)


def _parse_ts_js(rel_path: str, src: str) -> ParsedFile:
    parsed = ParsedFile()
    raw_lines = src.splitlines()
    clean = _strip_comments_and_strings(src, allow_backtick=True, allow_triple=False)
    clean_lines = clean.splitlines()

    for line in raw_lines:
        for m in _TS_IMPORT_FROM_RE.finditer(line):
            parsed.imports.add(m.group(1))
        ms = _TS_IMPORT_SIDE_RE.match(line)
        if ms:
            parsed.imports.add(ms.group(1))
        for mr in _TS_REQUIRE_RE.finditer(line):
            parsed.imports.add(mr.group(1))

    class_stack: list[tuple[str, int]] = []
    low_name = Path(rel_path).name.lower()
    is_test_file = ".test." in low_name or ".spec." in low_name or "test" in rel_path.lower()

    for idx, line in enumerate(clean_lines):
        lineno = idx + 1
        while class_stack and lineno > class_stack[-1][1]:
            class_stack.pop()

        mt = _TS_TYPE_RE.match(line)
        if mt:
            tkind, tname = mt.group(1), mt.group(2)
            end_line = _find_matching_brace_line(clean_lines, idx)
            sym = _make_symbol(
                rel_path, tname, "interface" if tkind == "interface" else "class",
                lineno, end_line, f"{tkind} {tname}", _preceding_doc_comment(raw_lines, idx),
            )
            parsed.symbols.append(sym)
            if tkind == "class" and end_line > lineno:
                class_stack.append((tname, end_line))
            continue

        mf = _TS_FUNC_RE.match(line)
        if mf:
            fname, params = mf.group(1), mf.group(2)
            end_line = _find_matching_brace_line(clean_lines, idx)
            sym = _make_symbol(
                rel_path, fname, "function", lineno, end_line,
                f"function {fname}({params.strip()})", _preceding_doc_comment(raw_lines, idx),
            )
            parsed.symbols.append(sym)
            calls = _extract_calls_from_slice(clean_lines, lineno, end_line, skip_first_name=fname)
            if calls:
                parsed.calls_by_symbol[sym["id"]].update(calls)
            if is_test_file and fname.lower().startswith("test"):
                parsed.tests.append(
                    {"id": f"TEST::{sym['id']}", "name": fname, "file_path": rel_path, "symbol_id": sym["id"], "status": "pass"}
                )
            continue

        ma = _TS_ARROW_RE.match(line)
        if ma and not class_stack:
            fname = ma.group(1)
            params = ma.group(2) if ma.group(2) is not None else (ma.group(3) or "")
            end_line = _find_matching_brace_line(clean_lines, idx) if "{" in line else lineno
            sym = _make_symbol(
                rel_path, fname, "function", lineno, end_line,
                f"const {fname} = ({params.strip()}) =>", _preceding_doc_comment(raw_lines, idx),
            )
            parsed.symbols.append(sym)
            calls = _extract_calls_from_slice(clean_lines, lineno, end_line, skip_first_name=fname)
            if calls:
                parsed.calls_by_symbol[sym["id"]].update(calls)
            if is_test_file and fname.lower().startswith("test"):
                parsed.tests.append(
                    {"id": f"TEST::{sym['id']}", "name": fname, "file_path": rel_path, "symbol_id": sym["id"], "status": "pass"}
                )
            continue

        if class_stack:
            mm = _TS_METHOD_RE.match(line)
            if mm:
                mname, params = mm.group(1), mm.group(2)
                if mname.lower() in _COMMON_NON_CALLS:
                    continue
                qname = f"{class_stack[-1][0]}.{mname}"
                end_line = _find_matching_brace_line(clean_lines, idx)
                sym = _make_symbol(
                    rel_path, qname, "method", lineno, end_line,
                    f"{qname}({params.strip()})", _preceding_doc_comment(raw_lines, idx),
                )
                parsed.symbols.append(sym)
                calls = _extract_calls_from_slice(clean_lines, lineno, end_line, skip_first_name=mname)
                if calls:
                    parsed.calls_by_symbol[sym["id"]].update(calls)

    return parsed


# ---------------------------------------------------------------------------
# Dispatcher & cross-language import resolution
# ---------------------------------------------------------------------------

def parse_source_file(rel_path: str, language: str, src: str) -> ParsedFile:
    """Parse symbols, imports, calls, and tests for any supported language."""
    if language == "python":
        return _parse_python(rel_path, src)
    if language == "kotlin":
        return _parse_kotlin(rel_path, src)
    if language == "java":
        return _parse_java(rel_path, src)
    if language == "go":
        return _parse_go(rel_path, src)
    if language == "dart":
        return _parse_dart(rel_path, src)
    if language in ("typescript", "javascript"):
        return _parse_ts_js(rel_path, src)
    return ParsedFile()


def register_file_module_keys(rel_path: str, language: str, module_to_path: dict[str, str]) -> None:
    """Register lookup keys for resolving cross-file imports across languages."""
    p = Path(rel_path)
    stem = p.stem
    no_ext = rel_path[: -len(p.suffix)] if p.suffix else rel_path
    module_to_path[rel_path] = rel_path
    module_to_path[no_ext] = rel_path
    if stem not in module_to_path:
        module_to_path[stem] = rel_path

    if language == "python":
        mod_name = no_ext.replace("/", ".")
        if mod_name.endswith(".__init__"):
            mod_name = mod_name[:-9]
        module_to_path[mod_name] = rel_path
    elif language in ("kotlin", "java"):
        dotted = no_ext.replace("/", ".")
        module_to_path[dotted] = rel_path
        # Also suffix after src/main/kotlin or src/main/java
        for marker in ("kotlin.", "java.", "src."):
            if marker in dotted:
                module_to_path[dotted.split(marker, 1)[1]] = rel_path
    elif language == "go":
        pkg_dir = p.parent.as_posix()
        if pkg_dir and pkg_dir != ".":
            module_to_path[pkg_dir] = rel_path
            module_to_path[pkg_dir.split("/")[-1]] = rel_path
    elif language == "dart":
        if rel_path.startswith("lib/"):
            module_to_path[rel_path[4:]] = rel_path


def resolve_import_target(
    rel_path: str,
    imp: str,
    language: str,
    known_files: set[str],
    module_to_path: dict[str, str],
) -> str | None:
    """Resolve an import specifier to a known repository file path."""
    # 1. Relative path imports (TS/JS/Dart)
    if imp.startswith("."):
        base_dir = Path(rel_path).parent
        norm = Path(os_path_norm(base_dir / imp)).as_posix()
        for candidate in (
            norm,
            f"{norm}.ts", f"{norm}.tsx", f"{norm}.js", f"{norm}.jsx", f"{norm}.mjs", f"{norm}.dart",
            f"{norm}/index.ts", f"{norm}/index.tsx", f"{norm}/index.js",
        ):
            if candidate in known_files and candidate != rel_path:
                return candidate

    # 2. Dart package:app/foo/bar.dart
    if language == "dart" and imp.startswith("package:"):
        sub = imp.split("/", 1)[1] if "/" in imp else imp
        for cand in (sub, f"lib/{sub}"):
            if cand in known_files and cand != rel_path:
                return cand
            if cand in module_to_path and module_to_path[cand] != rel_path:
                return module_to_path[cand]

    # 3. Direct or suffix lookup (Python, Kotlin, Java, Go)
    for key in (imp, imp.split(".")[-1], imp.split("/")[-1]):
        target = module_to_path.get(key)
        if target and target != rel_path and target in known_files:
            return target

    # 4. Suffix match for Go module paths like github.com/org/repo/pkg/foo
    if language == "go" and "/" in imp:
        parts = imp.split("/")
        for i in range(1, len(parts)):
            suffix = "/".join(parts[i:])
            target = module_to_path.get(suffix)
            if target and target != rel_path and target in known_files:
                return target

    return None


def os_path_norm(p: Path) -> str:
    """Normalize a POSIX-style relative path without resolving against filesystem."""
    parts: list[str] = []
    for part in p.as_posix().split("/"):
        if part in ("", "."):
            continue
        if part == ".." and parts:
            parts.pop()
        elif part != "..":
            parts.append(part)
    return "/".join(parts)
