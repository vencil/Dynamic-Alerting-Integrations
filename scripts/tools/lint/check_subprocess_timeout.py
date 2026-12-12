#!/usr/bin/env python3
"""check_subprocess_timeout.py — flag subprocess calls without explicit timeout.

Why this exists
---------------
PR #164 (S#74) root-caused a 14-min pre-commit hook hang to a classic
single-thread Popen pipe deadlock in ``_batch_cat_blobs``: the function
wrote stdin then read stdout in a loop without a thread, and once total
``git cat-file --batch`` output exceeded the OS pipe buffer git blocked
on stdout-write while the script was still reading body bytes from a
different path. The fix used ``proc.communicate(input=request,
timeout=60)`` which threads stdin write + stdout/stderr drain.

S#74 codified the lesson — "subprocess hang must have an SLA prior +
escalation policy" — and identified the most code-driven follow-up:
a lint rule that flags subprocess calls without an explicit ``timeout=``
kwarg. **This script is that rule** (Code-driven Layer A).

What it flags
-------------
Two heuristic classes, both backed by AST walking (no string matching,
no false positives from comments / strings):

1. ``subprocess.{run, call, check_call, check_output}(...)`` without
   ``timeout=`` keyword argument.

2. ``<expr>.communicate(...)`` without ``timeout=`` — the
   ``Popen.communicate()`` API is the canonical hang-prone call site
   (with or without ``Popen.wait()`` follow-up). Heuristic note: any
   ``.communicate(...)`` is flagged, not only those provably called on
   a ``subprocess.Popen`` instance — type tracking would require full
   inference. False positives are accepted (rare; ``.communicate()``
   outside subprocess is uncommon) and dismissable via per-line
   ignore comment.

Per-line ignore: append ``# subprocess-timeout: ignore`` to the line
containing the call. Useful for: short-lived commands where hang is
impossible (e.g. ``subprocess.run(["git", "rev-parse", "HEAD"])``),
intentional infinite-wait subprocess pairs, and constructor-pattern
calls that don't accept timeout (``subprocess.Popen(...)`` itself —
its constructor has no timeout; the timeout belongs on the later
``.communicate()`` / ``.wait()``).

Severity model (mirrors lint_jsx_babel.py from PR #162 / PR #154)
------------------------------------------------------------------

The codebase audit (PR #166, v2.8.0) found **93 violations across
34 files** (raw grep for ``subprocess.`` matched 218 sites; the
delta is comments / strings / docstrings filtered out by the
AST walk). Cleaning all of them in one PR is impractical, so this
linter ships with **granular --strict-subprocess-timeout flag** rather
than as a default-fatal rule. The split:

- **default mode** (no flags): report violations to stdout, exit 0.
  Useful for quick local audit (``python check_subprocess_timeout.py``).
- **--ci**: report violations + exit 0 (non-fatal). Pre-commit
  surfaces the count without blocking commits during the cleanup
  track.
- **--ci --strict-subprocess-timeout**: violations are fatal.
  Activated only after the 218-instance cleanup is complete (tracked
  in a follow-up issue, like PR #162 did with --strict-static for
  static-pattern violations).

The matrix above is about violations only. A scan path that does not
exist (#2640) or a file that cannot be read or parsed (#2601) exits 2
in every mode, before it is consulted: the run cannot vouch for what
it never scanned.

Usage
-----
::

    # Local audit
    python3 scripts/tools/lint/check_subprocess_timeout.py

    # Specific paths
    python3 scripts/tools/lint/check_subprocess_timeout.py path/to/file.py ...

    # CI / pre-commit (warn-only)
    python3 scripts/tools/lint/check_subprocess_timeout.py --ci

    # Future: post-cleanup hard gate
    python3 scripts/tools/lint/check_subprocess_timeout.py --ci --strict-subprocess-timeout

Unparseable files fail closed (#2601)
-------------------------------------
Source is decoded the way the interpreter decodes it: one leading UTF-8 BOM
is stripped and a PEP 263 coding cookie picks the codec, so a file Python
runs is a file this scans. A file that still cannot be read, decoded or
parsed (two BOMs, a syntax error, bytes its codec rejects) is reported on
stderr by name and cause and the run exits 2 in every mode. It used to be
skipped silently (an empty result, on the theory that "other lints" catch
parse errors — no lint here parses every file), so a BOM was enough to
hide a missing ``timeout=`` from the gate.

Missing scan paths fail closed (#2640)
--------------------------------------
A path that does not exist — given on the command line, or one of the
default roots when none is given — is named on stderr and exits 2 in every
mode. It used to be skipped silently: a typo or a renamed directory scanned
zero files and exited 0, indistinguishable from a clean tree. Same rule as
``check_open_encoding.py`` (#1984).

Exit codes
----------
- ``0``  — no violations OR --ci without --strict-subprocess-timeout
- ``1``  — violations found AND (--ci AND --strict-subprocess-timeout)
- ``2``  — bad arguments, OR a scan path (given, or a default root) does
  not exist, OR a scanned file could not be read / decoded / parsed (any
  mode)

S#74 reference: ``docs/internal/testing-playbook.md`` v2.8.0
Lessons §4. PR #164 / PR #165 establish the underlying pattern.
"""
from __future__ import annotations

import argparse
import ast
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator
import os

# Pull `try_utf8_stdout` from the shared compat lib at scripts/tools/.
# Migrated in #489 Phase B (was missing encoding setup → would crash on
# legacy Windows cp950/cp936 consoles when printing emoji to stdout).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lint_helpers import (  # noqa: E402
    PythonSourceError,
    char_col_offset,
    decode_python_source,
    parse_python_file,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]

# Functions in the subprocess module that accept ``timeout=`` and where
# omitting it makes hang-on-deadlock possible.
_SUBPROCESS_FNS_WITH_TIMEOUT = frozenset({
    "run",
    "call",
    "check_call",
    "check_output",
})

# Per-line ignore marker — appears at the end of the line containing
# the offending call.
_IGNORE_COMMENT = "subprocess-timeout: ignore"

# Default scan roots — every Python source under these dirs.
_DEFAULT_SCAN_ROOTS = (
    "scripts",
    "components/da-tools",
    "tests",
)


@dataclass
class TimeoutViolation:
    """A single subprocess call without an explicit ``timeout=`` kwarg."""

    path: Path
    line: int
    col: int  # 1-based CHARACTER column, not ast's UTF-8 byte offset (#2646)
    rule: str  # "subprocess-fn" | "communicate"
    snippet: str

    def render(self) -> str:
        # Default: render absolute paths relative to PROJECT_ROOT for
        # readable output. If the path is OUTSIDE PROJECT_ROOT (e.g.
        # an absolute path supplied as a CLI arg, or a tmp_path used
        # in tests), fall back to the absolute string — `relative_to`
        # would raise ValueError otherwise. (Pre-PR-#166-amend bug
        # caught by TestMain.test_main_violations_under_ci_only_warns.)
        rel: Path
        if self.path.is_absolute():
            try:
                rel = self.path.relative_to(PROJECT_ROOT)
            except ValueError:
                rel = self.path
        else:
            rel = self.path
        return f"{rel}:{self.line}:{self.col} [{self.rule}] {self.snippet}"


def _has_meaningful_timeout(call: ast.Call) -> bool:
    """True if the call has ``timeout=<truthy-value>`` keyword arg.

    A bare ``timeout=`` presence is not enough: ``timeout=None`` and
    ``timeout=0`` are functionally identical to no timeout (None
    means "wait forever" per stdlib semantics; 0 raises immediately
    which is rarely the intent and equally hang-prone in practice
    when wrapped in retry logic).

    The check is intentionally **conservative**: any literal that's
    NOT ``None`` and NOT a numeric zero (int 0 / float 0.0) is treated
    as meaningful. Variables / function-call results / arithmetic
    expressions are accepted because we can't statically know their
    runtime value — the lint is structural ("did the author write
    timeout=X?"), not value-checking ("does X actually time out?").
    """
    for kw in call.keywords:
        if kw.arg != "timeout":
            continue
        # Reject `timeout=None`
        if isinstance(kw.value, ast.Constant) and kw.value.value is None:
            return False
        # Reject `timeout=0` / `timeout=0.0`
        if isinstance(kw.value, ast.Constant) and isinstance(
            kw.value.value, (int, float)
        ) and kw.value.value == 0:
            return False
        return True
    return False


# Backward-compat alias — keep the old name available for any external
# callers that might import it (not currently tested-against; this is
# defensive future-proofing).
_has_timeout_kwarg = _has_meaningful_timeout


def _is_subprocess_fn_call(call: ast.Call) -> str | None:
    """Return the function name if this is ``subprocess.<fn>(...)``,
    else None.

    Matches ``subprocess.run`` / ``subprocess.call`` etc. Does NOT
    match ``run(...)`` from ``from subprocess import run`` because the
    bare-name case is hard to disambiguate without imports tracking;
    bare-import is a stylistic anti-pattern in the codebase anyway
    (per dev-rules: prefer ``import subprocess; subprocess.run(...)``
    for explicit attribution).
    """
    if not isinstance(call.func, ast.Attribute):
        return None
    if call.func.attr not in _SUBPROCESS_FNS_WITH_TIMEOUT:
        return None
    val = call.func.value
    if isinstance(val, ast.Name) and val.id == "subprocess":
        return call.func.attr
    return None


def _is_communicate_call(call: ast.Call) -> bool:
    """True if this is ``<expr>.communicate(...)``."""
    return isinstance(call.func, ast.Attribute) and call.func.attr == "communicate"


_IGNORE_LOOKBACK_LINES = 3


def _line_has_ignore(source_lines: list[str], line_no: int) -> bool:
    """True if the call's line OR up to 3 lines above contain the marker.

    Three-line lookback covers multi-line rationale comment blocks like::

        # Test fixture wrapper for local git commands that complete
        # in milliseconds. Per S#74 lint rule, explicit timeout would
        # just be noise — silenced via marker.
        # subprocess-timeout: ignore
        return subprocess.run(...)

    The marker line itself can be ABOVE the explanatory text (cleaner)
    or BELOW it adjacent to the call. Any of {N, N-1, N-2, N-3} is
    accepted.

    Lookback intentionally bounded at 3 to keep "ignore radius" tight —
    a marker far upstream of the actual call is too easy to forget /
    misattribute / leave dangling after refactor.
    """
    for offset in range(_IGNORE_LOOKBACK_LINES + 1):
        candidate = line_no - offset
        if 1 <= candidate <= len(source_lines):
            if _IGNORE_COMMENT in source_lines[candidate - 1]:
                return True
    return False


def scan_source(path: Path, source: str | bytes) -> list[TimeoutViolation]:
    """Parse a Python source and return all violations.

    *source* as ``bytes`` is decoded the way the interpreter decodes a file
    (UTF-8 BOM, PEP 263 coding cookie); as ``str`` it is parsed as given.
    A source that does not decode or parse raises ``PythonSourceError``
    naming *path* and the cause (#2601). It used to return an empty list —
    "robust to syntax errors, caught by other lints" — but no other lint in
    this repo parses every file, and the empty list read as "no violations":
    a UTF-8 BOM alone was enough to hide a file from the gate.
    """
    try:
        if isinstance(source, bytes):
            source = decode_python_source(source)
        else:
            source = source.replace("\r\n", "\n").replace("\r", "\n")
        tree = ast.parse(source, filename=str(path))
    except (SyntaxError, UnicodeDecodeError, ValueError) as exc:
        raise PythonSourceError(
            f"{path}: cannot parse as Python: {type(exc).__name__}: {exc}"
        ) from exc
    return scan_tree(path, tree, source.split("\n"))


def scan_file(path: Path) -> list[TimeoutViolation]:
    """Read *path* as the interpreter would and return all violations.

    Raises ``PythonSourceError`` when the file cannot be read, decoded or
    parsed — never an empty list for a file that was not scanned.
    """
    tree, source_lines = parse_python_file(path)
    return scan_tree(path, tree, source_lines)


def scan_tree(path: Path, tree: ast.AST, source_lines: list[str]) -> list[TimeoutViolation]:
    """Walk a parsed module and return all violations.

    ``source_lines[lineno - 1]`` must be the line an AST ``lineno`` names
    (split on ``\\n`` after newline normalisation, not ``splitlines()``,
    which also breaks on form feeds and would shift the ignore lookback).
    """
    violations: list[TimeoutViolation] = []

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue

        # Class A: subprocess.run / subprocess.call / etc.
        fn_name = _is_subprocess_fn_call(node)
        if fn_name and not _has_meaningful_timeout(node):
            if not _line_has_ignore(source_lines, node.lineno):
                line_text = (
                    source_lines[node.lineno - 1]
                    if 1 <= node.lineno <= len(source_lines)
                    else ""
                )
                snippet = line_text.strip()
                violations.append(
                    TimeoutViolation(
                        path=path,
                        line=node.lineno,
                        col=char_col_offset(line_text, node.col_offset) + 1,
                        rule=f"subprocess.{fn_name}-no-timeout",
                        snippet=snippet[:120],
                    )
                )
            continue  # don't double-flag a single call

        # Class B: x.communicate(...)
        if _is_communicate_call(node) and not _has_meaningful_timeout(node):
            if not _line_has_ignore(source_lines, node.lineno):
                line_text = (
                    source_lines[node.lineno - 1]
                    if 1 <= node.lineno <= len(source_lines)
                    else ""
                )
                snippet = line_text.strip()
                violations.append(
                    TimeoutViolation(
                        path=path,
                        line=node.lineno,
                        col=char_col_offset(line_text, node.col_offset) + 1,
                        rule="communicate-no-timeout",
                        snippet=snippet[:120],
                    )
                )

    return violations


def _iter_python_files(roots: Iterable[Path]) -> Iterator[Path]:
    """Yield every ``*.py`` file under the given roots, deterministic order."""
    for root in roots:
        if root.is_file() and root.suffix == ".py":
            yield root
        elif root.is_dir():
            yield from sorted(root.rglob("*.py"))


def _resolve_scan_paths(args: argparse.Namespace) -> list[Path]:
    """Resolve CLI-arg paths or fall back to default roots.

    Nothing is filtered here: a path that does not exist is returned as is,
    so ``main()`` can refuse it by name (#2640) instead of scanning zero
    files and reading as clean.
    """
    if args.paths:
        return [Path(p) if Path(p).is_absolute() else PROJECT_ROOT / p for p in args.paths]
    return [PROJECT_ROOT / r for r in _DEFAULT_SCAN_ROOTS]


def _compute_exit_code(*, ci: bool, strict_subprocess_timeout: bool, n_violations: int,
                       n_unscanned: int = 0) -> int:
    """Pure helper for unit-testable severity routing.

    A file that could not be read or parsed (``n_unscanned``) exits 2 in
    every mode, before the matrix below: it was not scanned, so the run
    cannot call it clean (#2601).

    Severity matrix (all files scanned):

    | --ci  | --strict-subprocess-timeout | violations | exit |
    |-------|-----------------------------|------------|------|
    | False | *                           | *          | 0    |
    | True  | False                       | *          | 0    |
    | True  | True                        | 0          | 0    |
    | True  | True                        | >0         | 1    |
    """
    if n_unscanned:
        return EXIT_CALLER_ERROR
    if not ci:
        return EXIT_OK
    if not strict_subprocess_timeout:
        return EXIT_OK
    return EXIT_VIOLATION if n_violations > 0 else EXIT_OK


def main() -> int:
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description=(
            "Flag subprocess calls (subprocess.run/call/check_*/communicate) "
            "without explicit timeout= kwarg. See script docstring for the "
            "S#74 PR #164 deadlock motivation."
        )
    )
    parser.add_argument(
        "paths",
        nargs="*",
        help="Files or directories to scan. Defaults to scripts/ + components/da-tools/ + tests/.",
    )
    parser.add_argument(
        "--ci",
        action="store_true",
        help="Exit non-zero on violations (only with --strict-subprocess-timeout).",
    )
    parser.add_argument(
        "--strict-subprocess-timeout",
        action="store_true",
        help=(
            "Make violations fatal under --ci. Activate only after the 218-instance "
            "v2.8.0 audit cleanup track is complete (mirrors PR #162's --strict-static)."
        ),
    )
    args = parser.parse_args()

    scan_paths = _resolve_scan_paths(args)
    if not scan_paths:
        print("No paths to scan.", file=sys.stderr)
        return EXIT_CALLER_ERROR
    # A missing path scans zero files and would exit 0 — indistinguishable
    # from a clean tree. Same rule as check_open_encoding.py (#1984, #2640).
    missing = [p for p in dict.fromkeys(scan_paths) if not p.exists()]
    if missing:
        for p in missing:
            print(f"ERROR: scan path does not exist: {p}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    all_violations: list[TimeoutViolation] = []
    unscanned: list[str] = []
    for py_file in _iter_python_files(scan_paths):
        try:
            all_violations.extend(scan_file(py_file))
        except PythonSourceError as exc:
            unscanned.append(str(exc))

    for err in unscanned:
        print(f"ERROR: {err}", file=sys.stderr)
    if unscanned:
        print(
            f"ERROR: {len(unscanned)} file(s) could not be scanned, so this run "
            "cannot vouch for them. Fix the file (it must parse the way the "
            "interpreter reads it), then re-run.",
            file=sys.stderr,
        )

    if not all_violations:
        if args.ci and not unscanned:
            print("✓ no subprocess calls without timeout= found")
        return _compute_exit_code(
            ci=args.ci,
            strict_subprocess_timeout=args.strict_subprocess_timeout,
            n_violations=0,
            n_unscanned=len(unscanned),
        )

    by_file: dict[Path, list[TimeoutViolation]] = {}
    for v in all_violations:
        by_file.setdefault(v.path, []).append(v)

    severity = "ERROR" if args.strict_subprocess_timeout else "WARN"
    print(
        f"{severity}: {len(all_violations)} subprocess call(s) without timeout= "
        f"in {len(by_file)} file(s):",
    )
    for path in sorted(by_file):
        for v in by_file[path]:
            print(f"  {v.render()}")

    print()
    print(
        "Add `timeout=N` to each call, OR add `# subprocess-timeout: ignore` "
        "on the call line if hang is impossible."
    )
    print("See S#74 (testing-playbook.md v2.8.0 Lessons §4) for rationale.")

    return _compute_exit_code(
        ci=args.ci,
        strict_subprocess_timeout=args.strict_subprocess_timeout,
        n_violations=len(all_violations),
        n_unscanned=len(unscanned),
    )


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
