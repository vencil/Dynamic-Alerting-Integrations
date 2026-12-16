#!/usr/bin/env python3
"""check_lint_exemptions.py — every entry of lint-exemptions.toml still means something (#4887).

``lint-exemptions.toml`` (read by ``_lint_exemptions.py``) is where a lint
finding is excused. This hook keeps the file from drifting: an entry is a
violation when

* its ``lint`` is not a name any lint consumes — found by reading every
  ``LintExemptions("<name>")`` call under ``scripts/tools/lint/``, so there is
  no hand-kept list of lint names to fall out of step;
* its ``path`` is not a tracked file (deleted, renamed, or never added);
* its ``match`` no longer occurs in that file's text.

The last two are what make an entry for a diff-only lint go away: such a lint
never sees a merged line again, so "the entry matched no finding" cannot be
measured there. Lints that read a file whole additionally fail on an entry
that covered no finding (``LintExemptions.unmatched``).

A file that does not parse or breaks the schema is rc 2, not rc 1: nothing
about the entries can be judged.

Lint class: (a) — the exemption file's own integrity, no bypass.

Usage:
    python3 scripts/tools/lint/check_lint_exemptions.py [--ci]

Exit:
  0 = every entry is live (or violations found without --ci)
  1 = violations found (--ci)
  2 = the exemption file or the tree could not be read
"""
from __future__ import annotations

import ast
import os
import subprocess  # nosec B404  # fixed argv, no shell
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402
from _lib_i18n import i18n_text  # noqa: E402
from _lint_exemptions import (  # noqa: E402
    EXEMPTIONS_FILE,
    REPO_ROOT,
    Exemption,
    ExemptionFileError,
    load_exemptions,
)

LINT_DIR = Path("scripts") / "tools" / "lint"
CONSUMER_CLASS = "LintExemptions"


def consumer_names(sources: dict[str, str]) -> dict[str, list[str]]:
    """{lint name: [file, ...]} for every ``LintExemptions("<name>")`` call.

    A call whose first argument is not a string literal is reported by
    :func:`non_literal_consumers`; it would hide a name from this scan.
    """
    names: dict[str, list[str]] = {}
    for rel, text in sorted(sources.items()):
        for node in ast.walk(ast.parse(text, filename=rel)):
            if _is_consumer_call(node) and node.args and isinstance(node.args[0], ast.Constant) \
                    and isinstance(node.args[0].value, str):
                names.setdefault(node.args[0].value, []).append(rel)
    return names


def non_literal_consumers(sources: dict[str, str]) -> list[str]:
    out = []
    for rel, text in sorted(sources.items()):
        for node in ast.walk(ast.parse(text, filename=rel)):
            if _is_consumer_call(node) and not (
                    node.args and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)):
                out.append(f"{rel}:{node.lineno}")
    return out


def _is_consumer_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    f = node.func
    return (isinstance(f, ast.Name) and f.id == CONSUMER_CLASS) or (
        isinstance(f, ast.Attribute) and f.attr == CONSUMER_CLASS)


def lint_sources(root: Path) -> dict[str, str]:
    """Python sources under scripts/tools/lint/, excluding the reader itself."""
    out = {}
    for p in sorted((root / LINT_DIR).glob("*.py")):
        if p.name in ("_lint_exemptions.py", Path(__file__).name):
            continue
        out[p.relative_to(root).as_posix()] = p.read_text(encoding="utf-8")
    return out


def tracked_files(root: Path) -> set[str]:
    res = subprocess.run(  # nosec B603 B607  # fixed argv
        ["git", "ls-files", "-z"], cwd=root, capture_output=True, timeout=60, check=False)
    if res.returncode != 0:
        raise OSError(f"git ls-files failed (rc {res.returncode}): "
                      f"{res.stderr.decode('utf-8', 'replace').strip()}")
    return {p for p in res.stdout.decode("utf-8", "surrogateescape").split("\0") if p}


def problems(entries: tuple[Exemption, ...], consumers: dict[str, list[str]],
             tracked: set[str], read) -> list[str]:
    """Violations, one line each. *read(path)* returns the file's text."""
    out = []
    for e in entries:
        if e.lint not in consumers:
            known = ", ".join(sorted(consumers)) or "none yet"
            out.append(f"{e.describe()}: no lint reads exemptions under this name "
                       f"(consumers: {known})")
            continue
        if e.path not in tracked:
            out.append(f"{e.describe()}: path is not a tracked file — delete the entry "
                       "or point it at the file's new path")
            continue
        if e.match is not None:
            try:
                text = read(e.path)
            except (OSError, UnicodeDecodeError) as exc:
                out.append(f"{e.describe()}: cannot read the file as UTF-8 text ({exc})")
                continue
            if e.match not in text:
                out.append(f"{e.describe()}: match no longer occurs in the file — "
                           "delete the entry")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = ToolArgumentParser(description=i18n_text(
        f"檢查 {EXEMPTIONS_FILE} 的每筆條目：lint 名稱有 lint 在讀、路徑是 tracked 檔、"
        "match 還在檔案裡。",
        f"Check that every entry of {EXEMPTIONS_FILE} names a consuming lint, "
        "a tracked file and text still in it."))
    ap.add_argument("--ci", action="store_true",
                    help=i18n_text("有違規時 exit 1", "exit 1 when violations are found"))
    ap.add_argument("--root", default=None,
                    help=i18n_text("要檢查的 repo 根目錄（預設：本 checkout）",
                                   "repository root to check (default: this checkout)"))
    args = ap.parse_args(argv)
    root = Path(args.root).resolve() if args.root else REPO_ROOT

    try:
        entries = load_exemptions(root)
        sources = lint_sources(root)
        hidden = non_literal_consumers(sources)
        consumers = consumer_names(sources)
        tracked = tracked_files(root)
    except (ExemptionFileError, OSError, SyntaxError, UnicodeDecodeError,
            subprocess.TimeoutExpired) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    if hidden:
        print(f"ERROR: {CONSUMER_CLASS}(...) must be called with a string literal lint "
              f"name so its consumers can be found: {', '.join(hidden)}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    found = problems(entries, consumers, tracked,
                     lambda rel: (root / rel).read_text(encoding="utf-8"))
    if not found:
        print(f"OK: {len(entries)} exemption(s) in {EXEMPTIONS_FILE}, each naming a "
              "consuming lint, a tracked file and text still in it.")
        return EXIT_OK
    print(f"FAIL: {len(found)} stale or unknown exemption(s) in {EXEMPTIONS_FILE}:")
    for line in found:
        print(f"  - {line}")
    return EXIT_VIOLATION if args.ci else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
