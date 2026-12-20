#!/usr/bin/env python3
"""Detect sed -i damage on staged files.

Pre-commit hook that checks if staged files show signs of sed -i damage:
1. NUL bytes appeared in a file that didn't have them before
2. File was truncated (>50% size reduction compared to HEAD)

This is a DETECTION layer — the prevention layer is the harness hook
scripts/session-guards/preflight_bash.py. The REPAIR layer is fix_file_hygiene.py.

Allowing one legitimate shrink (#5021)
--------------------------------------
The truncation heuristic (>50% shrink) also fires on legitimate refactors
that shrink a file (an extraction, a module turned into a thin re-export).
Allow it for the commit that does it, and only that one, by naming the
path in the environment of that commit:

    SED_DAMAGE_ALLOW_SHRINK=path/to/file.jsx git commit ...
    SED_DAMAGE_ALLOW_SHRINK="a.py,b.md" git commit ...   # comma or space

  - ONLY suppresses the truncation check, NOT the NUL-byte check
    (NUL bytes are always damage, never legitimate)
  - Repo-relative paths, matched verbatim against the checked path; no globs
  - Unset / empty → no exemption (default behaviour)

There is deliberately no file-based allowlist any more: a path listed once
stayed listed after its refactor landed, so a later sed truncation of the
same file passed unseen (the old `.sed-damage-allowlist` held 78 such paths).

Usage:
    python3 detect_sed_damage.py [files...]
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
import os

# Pull `try_utf8_stdout` from the shared compat lib at scripts/tools/.
# Migrated in #489 Phase B (was missing encoding setup → would crash on
# legacy Windows cp950/cp936 consoles when printing emoji to stdout).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)

# Repo root: this file is at <repo>/scripts/tools/lint/detect_sed_damage.py
_REPO_ROOT = Path(__file__).resolve().parents[3]
ALLOW_ENV = "SED_DAMAGE_ALLOW_SHRINK"


def get_head_content(path: str) -> bytes | None:
    """Get file content from HEAD (returns None if file is new)."""
    try:
        result = subprocess.run(
            ["git", "show", f"HEAD:{path}"],
            capture_output=True,
            timeout=10,
        )
        if result.returncode == 0:
            return result.stdout
    except (subprocess.TimeoutExpired, FileNotFoundError):
        pass
    return None


def _normalize(path: str) -> str:
    path = path.replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path


def allowed_shrinks(environ=None) -> set[str]:
    """Paths whose >50% shrink this run allows, from ``SED_DAMAGE_ALLOW_SHRINK``.

    Comma- and/or whitespace-separated repo-relative paths; unset or empty
    means none. Meant to be set on the one commit that does the refactor.
    """
    raw = (os.environ if environ is None else environ).get(ALLOW_ENV, "")
    return {_normalize(p) for p in raw.replace(",", " ").split()}


def check_file(path: str, allowlist: set[str] | None = None) -> list[str]:
    """Check a single file for sed -i damage. Returns list of issues.

    *allowlist*: paths whose shrink is allowed (default: :func:`allowed_shrinks`).
    """
    if allowlist is None:
        allowlist = allowed_shrinks()

    issues = []

    try:
        current = open(path, "rb").read()
    except (OSError, IsADirectoryError):
        return issues

    head_content = get_head_content(path)

    # Check 1: NUL bytes appeared (didn't exist in HEAD).
    # NEVER suppressed by allowlist — NUL bytes are always damage.
    if b"\x00" in current:
        if head_content is None or b"\x00" not in head_content:
            issues.append(
                f"NUL bytes detected (not present in HEAD) — likely sed -i damage"
            )

    # Check 2: Significant truncation (file shrank >50%).
    # Suppressed for paths named in SED_DAMAGE_ALLOW_SHRINK for this run.
    if head_content is not None and len(head_content) > 100:
        if _normalize(path) not in allowlist:
            ratio = len(current) / len(head_content)
            if ratio < 0.5:
                issues.append(
                    f"File truncated to {ratio:.0%} of HEAD size "
                    f"({len(head_content)}→{len(current)} bytes) — "
                    f"possible sed -i on file without EOF newline. "
                    f"If this commit shrinks it on purpose: "
                    f"{ALLOW_ENV}={_normalize(path)} git commit ..."
                )

    return issues


def main() -> int:
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description="Detect sed -i damage on staged files",
    )
    parser.add_argument("files", nargs="*", help="Files to check")
    args = parser.parse_args()

    files = args.files
    if not files:
        return EXIT_OK

    allowlist = allowed_shrinks()

    all_issues: dict[str, list[str]] = {}
    for f in files:
        issues = check_file(f, allowlist=allowlist)
        if issues:
            all_issues[f] = issues

    if not all_issues:
        return EXIT_OK

    print("")
    print("⛔ sed-damage-guard: 偵測到可能的 sed -i 損壞：")
    print("")
    for path, issues in all_issues.items():
        for issue in issues:
            print(f"  {path}: {issue}")
    print("")
    print("修復方式：")
    print("  git checkout HEAD -- <file>    # 還原後用 Read+Edit 重做修改")
    print("  或: fix_file_hygiene.py <file>  # 移除 NUL bytes + 補 EOF newline")
    print(f"  或（本次 commit 的重構縮減合法）: {ALLOW_ENV}=<path>[,<path>] git commit ...")
    print("     只放行這一次、這幾個檔的截斷檢查；NUL bytes 檢查照跑。")
    print("")
    return EXIT_VIOLATION


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
