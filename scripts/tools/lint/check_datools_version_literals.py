#!/usr/bin/env python3
"""check_datools_version_literals.py — no hardcoded ``vX.Y.Z`` in what da-tools ships.

A version written into a shipped tool as a string never moves: the OPA input
sent ``platform_version: "v2.3.0"`` for six releases, and a missing-binary
hint promised assets "when v2.8.0 ships" long after it had. A version a tool
needs is read from where it is kept (the image's ``VERSION`` file,
``_lib_compat.read_shipped_da_tools_version``), not spelled.

Scope: the ``.py`` files of the computed shipped set
(``scripts/tools/lint/_shipped_set.py``, what build.sh copies) and the
dispatcher ``components/da-tools/app/entrypoint.py``. In them, every string
literal that is not a docstring (f-string text included) is matched against
``\\bv<digits>.<digits>.<digits>``. Comments and docstrings are not text a
tool sends anywhere, so they are not read.

ALLOWLIST holds the literals that stay, each with its reason. It only
shrinks: an entry that matches nothing is an error (delete it), a finding it
does not name is an error, and tests/lint/test_check_datools_version_literals.py
pins its size, so a new entry is a visible edit there too. An entry is
``(path, literal)``; ``literal`` ``"*"`` covers the whole file.

Usage:
    python3 scripts/tools/lint/check_datools_version_literals.py [--ci]

Exit: 0 clean (or findings without --ci); 1 findings or stale entries with
--ci; 2 the shipped set or a file could not be read.
"""
from __future__ import annotations

import ast
import os
import re
import sys
from typing import Iterable, NamedTuple

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
for _dir in (_THIS_DIR, os.path.dirname(_THIS_DIR)):
    if _dir not in sys.path:
        sys.path.insert(0, _dir)
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402
from _lint_helpers import REPO_ROOT  # noqa: E402
from _shipped_set import ShippedSetError, compute_tree  # noqa: E402

ENTRYPOINT = "components/da-tools/app/entrypoint.py"
VERSION_RE = re.compile(r"\bv\d+\.\d+\.\d+")

#: ``(repo-relative path, literal or "*")`` → why it stays. Only shrinks.
ALLOWLIST: dict[tuple[str, str], str] = {
    ("scripts/tools/ops/_rule_packs_generated.py", "*"):
        "generated from rule-packs/threshold-registry.yaml: the versions of "
        "third-party exporters a metric name belongs to, data of the registry",
    ("scripts/tools/ops/_grar_render.py", "v2.9.0"):
        "names a released image whose output lacks the GENERATED marker: a "
        "fact about that release, not the current version",
    ("scripts/tools/ops/_init_ci_github.py", "v2.9.0"):
        "comments in the generated workflow on what images up to that "
        "release did: facts about released images",
    ("scripts/tools/ops/_init_ci_gitlab.py", "v2.9.0"):
        "comments in the generated pipeline on what images up to that "
        "release did: facts about released images",
    ("scripts/tools/ops/rule_pack_diff.py", "v1.0.0"):
        "an example rule-pack version in --help, not this project's version",
    ("scripts/tools/ops/rule_pack_diff.py", "v2.0.0"):
        "an example rule-pack version in --help, not this project's version",
}


class Finding(NamedTuple):
    path: str
    line: int
    literal: str


def _docstring_nodes(tree: ast.AST) -> "set[int]":
    """ids of the string constants that are docstrings or bare expression
    statements (text nothing reads)."""
    out: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, str):
            out.add(id(node.value))
    return out


def scan_source(source: str, path: str) -> "list[Finding]":
    """Every ``vX.Y.Z`` in a non-docstring string literal of *source*."""
    tree = ast.parse(source, filename=path)
    skip = _docstring_nodes(tree)
    found: list[Finding] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and id(node) not in skip:
            for m in VERSION_RE.finditer(node.value):
                found.append(Finding(path, node.lineno, m.group(0)))
    return sorted(set(found))


def scope() -> "list[str]":
    """The repo-relative files scanned: the shipped ``.py`` and the entrypoint."""
    return sorted(set(compute_tree().python) | {ENTRYPOINT})


def judge(findings: Iterable[Finding],
          allowlist: "dict[tuple[str, str], str]") -> "tuple[list[Finding], list[str]]":
    """(findings no entry covers, problems with the allowlist itself)."""
    findings = list(findings)
    used: set[tuple[str, str]] = set()
    loose: list[Finding] = []
    for f in findings:
        for key in ((f.path, f.literal), (f.path, "*")):
            if key in allowlist:
                used.add(key)
                break
        else:
            loose.append(f)
    problems = [f"{p}: {lit!r} is allowlisted but no longer found — delete the entry"
                for (p, lit) in sorted(set(allowlist) - used)]
    problems += [f"{p}: {lit!r} has no reason" for (p, lit), why in sorted(allowlist.items())
                 if not why.strip()]
    return loose, problems


def main() -> int:
    parser = ToolArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--ci", action="store_true", help="exit 1 on any finding")
    args = parser.parse_args()
    try:
        files = scope()
    except ShippedSetError as exc:
        print(f"ERROR: the shipped set could not be computed:\n{exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    findings: list[Finding] = []
    for rel in files:
        try:
            source = (REPO_ROOT / rel).read_text(encoding="utf-8")
            findings += scan_source(source, rel)
        except (OSError, UnicodeDecodeError, SyntaxError) as exc:
            print(f"ERROR: {rel}: not read ({exc})", file=sys.stderr)
            return EXIT_CALLER_ERROR
    loose, problems = judge(findings, ALLOWLIST)
    for f in loose:
        print(f"  {f.path}:{f.line}: hardcoded version {f.literal!r} in a string literal")
    for p in problems:
        print(f"  {p}")
    if not loose and not problems:
        print(f"OK no hardcoded vX.Y.Z in {len(files)} shipped file(s) "
              f"({len(ALLOWLIST)} allowlisted).")
        return EXIT_OK
    print(f"\nFAIL {len(loose)} hardcoded version(s), {len(problems)} allowlist problem(s).\n"
          "  Read the version from where it is kept (the image's VERSION file) or drop it;\n"
          "  a literal that must stay goes in ALLOWLIST with its reason (the list only\n"
          "  shrinks: its size is pinned in tests/lint/test_check_datools_version_literals.py).")
    return EXIT_VIOLATION if args.ci else EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
