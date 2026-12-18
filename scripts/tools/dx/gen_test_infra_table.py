#!/usr/bin/env python3
"""Generate the test-helper table of docs/internal/test-map.md from the helpers' docstrings.

The Python test helpers — the git-tracked ``_*.py`` files directly in
``tests/`` and ``tests/shared/`` — say what they are for in their module
docstring. The table in test-map.md that tells a test author which helper to
reach for is derived from those docstrings (the first paragraph, cut to its
first sentence when long), so every helper in those two directories is listed
and every listed one is there. Helpers elsewhere (``tests/<dir>/_*.py`` beyond
these two) are not in scope. Untracked files are not read: a scratch
``tests/_x.py`` with no docstring must not turn the check red. The table sits
between two markers; the rest of the page is written by hand.

    python gen_test_infra_table.py            # rewrite the table
    python gen_test_infra_table.py --check    # exit 1 if the committed table drifted

Exit codes: 0 wrote / in-sync · 1 drift (--check) · 2 caller error (a helper
without a docstring or that does not parse, the page or its markers missing,
the tree is not a git work tree of its own or ``git ls-files`` fails).
"""
from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
# cp950-console --help hardening: import a root lib so stdout errors are
# reconfigured at import time, before argparse prints --help.
sys.path.insert(0, os.path.dirname(_THIS_DIR))
import _lib_compat  # noqa: E402,F401  (import-time side effect; see _lib_compat)
from _lib_compat import require_git_project_root  # noqa: E402
from _lib_output import OutputWriteError, write_repo_artifacts  # noqa: E402

DOC_REL = "docs/internal/test-map.md"
#: Where the helpers live, repo-relative. One level each: a helper is a
#: ``_*.py`` file directly in one of these directories.
HELPER_DIRS = ("tests", "tests/shared")

BEGIN = "<!-- BEGIN GENERATED test-helpers (gen_test_infra_table.py; do not edit by hand) -->"
END = "<!-- END GENERATED test-helpers -->"

#: A first paragraph longer than this is cut at its first sentence (or the
#: colon that introduces a list).
_SUMMARY_MAX = 160
_SENTENCE_END = re.compile(r"(?<=\.)\s|(?<=。)|:\s|：")


def _repo_root() -> Path:
    """This tree's root, never an enclosing project's — checked to be the root
    git answers for, since ``helper_files`` asks git (#2852)."""
    return require_git_project_root(_THIS_DIR)


def helper_files(repo: Path) -> "list[Path]":
    """Every git-tracked ``_*.py`` directly under HELPER_DIRS that is on disk,
    in path order. Raises ValueError when git cannot list them."""
    try:
        proc = subprocess.run(["git", "ls-files", "-z", "--", *HELPER_DIRS], cwd=str(repo),
                              capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"git ls-files could not run in {repo}: {exc}") from exc
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise ValueError(f"git ls-files failed in {repo}: {err[-1] if err else proc.returncode}")
    out: list[Path] = []
    for rel in proc.stdout.decode("utf-8").split("\0"):
        parent, _, name = rel.rpartition("/")
        if parent in HELPER_DIRS and name.startswith("_") and name.endswith(".py"):
            path = repo / rel
            if path.is_file():
                out.append(path)
    return sorted(out, key=lambda p: p.relative_to(repo).as_posix())


def summary(source: str, name: str) -> str:
    """The first paragraph of the module docstring, one line, cut to its first
    sentence when longer than _SUMMARY_MAX. Raises ValueError without one."""
    try:
        tree = ast.parse(source, filename=name)
    except SyntaxError as exc:
        raise ValueError(f"{name}: does not parse: {exc}") from exc
    doc = ast.get_docstring(tree)
    if not doc or not doc.strip():
        raise ValueError(f"{name}: has no module docstring; its first paragraph is its row")
    first = " ".join(doc.strip().split("\n\n", 1)[0].split())
    if len(first) > _SUMMARY_MAX:
        parts = _SENTENCE_END.split(first, maxsplit=1)
        first = parts[0].strip()
    return first.replace("|", "\\|")


def render(repo: Path) -> str:
    """The table, markers included."""
    rows = ["| 檔案 | 用途（取自模組 docstring 第一段） |", "|------|------|"]
    for path in helper_files(repo):
        rel = path.relative_to(repo).as_posix()
        rows.append(f"| `{rel}` | {summary(path.read_text(encoding='utf-8-sig'), rel)} |")
    return "\n".join([BEGIN, *rows, END])


def splice(page: str, table: str) -> str:
    """*page* with the text between the markers replaced by *table*."""
    if page.count(BEGIN) != 1 or page.count(END) != 1:
        raise ValueError(f"{DOC_REL}: needs exactly one of each marker:\n  {BEGIN}\n  {END}")
    head, rest = page.split(BEGIN, 1)
    _, tail = rest.split(END, 1)
    return head + table + tail


def main() -> int:
    from _lib_exitcodes import ToolArgumentParser  # noqa: PLC0415
    parser = ToolArgumentParser(
        description="Generate the test-helper table of docs/internal/test-map.md "
                    "from the helpers' module docstrings")
    parser.add_argument("--check", action="store_true",
                        help="verify the committed table matches; exit 1 on drift")
    args = parser.parse_args()

    repo = _repo_root()
    doc = repo / DOC_REL
    try:
        page = doc.read_text(encoding="utf-8")
        new = splice(page, render(repo))
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.check:
        if new != page:
            print(f"DRIFT: the test-helper table in {DOC_REL} is stale vs the helpers' "
                  "docstrings; run `make test-infra-table`", file=sys.stderr)
            return 1
        print(f"OK: the test-helper table in {DOC_REL} matches the helpers' docstrings.")
        return 0

    if new == page:
        print(f"OK: {DOC_REL} already up to date.")
        return 0
    try:
        write_repo_artifacts([(doc, new)])
    except OutputWriteError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"WROTE: {DOC_REL}")
    return 0


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
