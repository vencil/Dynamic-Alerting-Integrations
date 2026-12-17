#!/usr/bin/env python3
"""Ad-hoc Windows shell script guard (L1 pre-commit hook).

Root cause chronicle:
  PR #39 session: agent wrote `_p39_commit.ps1` to work around FUSE git issues.
  PR #40 session: agent wrote `_p40_commit.ps1`, `_p40_pr.bat`, `_p40_checks.bat`,
                  `_p40_failog.bat`, `_p40_diag.bat` — FIVE ad-hoc scripts, all
                  reinventing what `scripts/ops/win_git_escape.bat` already does,
                  all because the agent didn't read the playbook before acting.

This hook makes the failure mode physically impossible:

  * **Whitelist mode** (not blacklist): every Windows shell script in the tree
    (`*.bat`, `*.ps1`, `*.cmd`) must live under an allowlisted path (`scripts/`,
    `tools/`, etc.). A throw-away `_foo.bat` anywhere else is rejected.
  * **Rationale for whitelist**: PR #40 taught us that a blacklist regex
    (`commit|push|git|tag|...`) is whack-a-mole — the agent always finds a
    new verb (check / failog / diag) that slips through.
  * **What to do instead**: if `scripts/ops/win_git_escape.bat` / `win_gh.bat`
    lack a subcommand, **extend them**, don't write a sibling script.

Lint class: (b) per docs/internal/lint-policy.md (negative pattern + path
allowlist as false-positive escape). Default scope: **diff-only** — only
shell scripts changed (anything but deleted) in current diff are checked. Override
with --full-scan for periodic manual audit of the whole tree.

Usage:
    # Diff-only (default; CI sets LINT_DIFF_BASE / GITHUB_BASE_REF)
    python3 scripts/tools/lint/check_ad_hoc_git_scripts.py [--ci]

    # Full repo scan (manual audit)
    python3 scripts/tools/lint/check_ad_hoc_git_scripts.py --full-scan [--ci]

Exemptions (lint-policy.md §5): the finding is the file, so an entry in
lint-exemptions.toml with ``lint = "ad-hoc-git-scripts"`` and the script's
path, without ``match``, excuses it (``whole_file=True``). The entry goes stale
when the script is deleted, moved under an allowlisted directory or renamed
away from a Windows script extension: ``check_lint_exemptions.py`` then fails
it, because the path is no longer one this lint can report
(:func:`in_exemption_scope`).

Exit:
  0 = no offenders (every one excused by an entry)
  1 = at least one script outside the allowlist
  2 = diff base ref missing — fix CI workflow's fetch-depth or base ref —
      or `git diff` against the base failed / timed out (never reported as OK)
      — or lint-exemptions.toml is unreadable or invalid

Configuration:
  * ALLOWLIST_DIRS: path prefixes (repo-relative, POSIX-style) that may hold
    Windows shell scripts. If you truly need a new top-level tool dir, add it
    here + justify in the PR.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Helpers from this lint family
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))  # Repo subdir layout
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lint_exemptions import ExemptionFileError, LintExemptions  # noqa: E402
from _lint_helpers import (  # noqa: E402
    DiffBaseMissingError,
    DiffScanError,
    diff_changed_paths,
    resolve_diff_base_labeled,
)

EXTS = {".bat", ".ps1", ".cmd"}


def is_windows_script(name: str) -> bool:
    """Case-insensitively: Windows runs ``FOO.BAT`` like ``foo.bat`` (#2196)."""
    lowered = name.lower()
    return any(lowered.endswith(ext) for ext in EXTS)

# Repo-relative POSIX paths. Anything whose path starts with one of these
# prefixes is considered a sanctioned location for Windows shell scripts.
ALLOWLIST_DIRS = (
    "scripts/ops/",
    "scripts/tools/",
    "tools/",
    # Playbook / docs sample blocks live in .md files, not .bat — no allowlist
    # needed for them. If you add `docs/examples/` with runnable .bat later,
    # register it here + justify in the PR.
)


def find_repo_root() -> Path:
    # ⛔ The CWD's work tree is the target ON PURPOSE (#2852, class (c)): this
    # lint checks the tree being committed, like pr_preflight. Do not move it to
    # `require_project_root` — run from another work tree, it would then lint
    # this repo instead of the one the caller is in.
    current = Path.cwd()
    for parent in [current, *current.parents]:
        if (parent / ".git").exists():
            return parent
    return Path(__file__).resolve().parent.parent.parent.parent


def is_allowlisted(rel_posix: str) -> bool:
    return any(rel_posix.startswith(prefix) for prefix in ALLOWLIST_DIRS)


SKIP_ANY = {
    ".git", "node_modules", "venv", ".venv", "__pycache__",
    ".pytest_cache", "dist", "build", ".mypy_cache", ".next",
}


def in_exemption_scope(rel: str) -> bool:
    """True when the file at repo-relative POSIX *rel* would be reported:
    a Windows shell script outside the sandbox/vendored directories and the
    allowlist. Both scans select with it, so an exemption entry anywhere else
    can never excuse a finding (``check_lint_exemptions.py`` refuses it)."""
    # git lists paths with "/" only; a backslash is part of a file name here,
    # so splitting on it would let `build\evil.bat` pass as a file under
    # build/ (#2024).
    return (is_windows_script(rel)
            and not any(p in SKIP_ANY for p in rel.split("/"))
            and not is_allowlisted(rel))


def scan_full(repo: Path) -> list[Path]:
    """Full-tree scan: return list of offending files (repo-relative)."""
    # ⛔ Not ``rglob(f"*{ext}")``: on POSIX that glob is case-sensitive, so
    # ``evil.BAT`` was never listed (#2196).
    offending: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(repo):
        dirnames[:] = [d for d in dirnames if d not in SKIP_ANY]
        for name in filenames:
            rel = Path(dirpath, name).relative_to(repo)
            if in_exemption_scope(rel.as_posix()):
                offending.append(rel)
    return sorted(offending)


def scan_diff(repo: Path, base: str) -> list[Path]:
    """Diff-only scan: return offenders newly added/modified in current diff vs base.

    Uses ``diff_changed_paths`` (every changed path except deletions) so
    deleted files don't trigger the lint (deleting an offender is the right
    move) while a file moved into a non-allowlisted place still does.

    Raises ``DiffScanError`` when git fails or times out (#1987).
    """
    offending: list[Path] = []
    for rel in diff_changed_paths(base, repo):
        if not in_exemption_scope(rel):
            continue
        # File should still exist (the diff excludes deletions but be safe)
        full_path = repo / rel
        if not full_path.is_file():
            continue
        offending.append(Path(rel))
    return sorted(offending)


def main() -> int:
    parser = ToolArgumentParser(
        description=(
            "Reject Windows shell scripts (*.bat, *.ps1, *.cmd) outside "
            "allowlisted directories. Prevents ad-hoc `_commit.ps1` "
            "proliferation — use scripts/ops/win_git_escape.bat instead."
        )
    )
    parser.add_argument(
        "--full-scan", action="store_true",
        help="Scan entire repo (default is diff-only — recommended for CI).",
    )
    parser.add_argument(
        "--diff-base", default=None,
        help="Override diff base (default: $LINT_DIFF_BASE / $GITHUB_BASE_REF / origin/main).",
    )
    args = parser.parse_args()

    repo = find_repo_root()
    try:
        exemptions = LintExemptions("ad-hoc-git-scripts", scope="diff", whole_file=True,
                                    root=repo)
    except ExemptionFileError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    # Resolve scan mode
    if args.full_scan:
        scan_mode = "full-scan"
        offenders = scan_full(repo)
    else:
        try:
            base, base_label = resolve_diff_base_labeled(args.diff_base)
        except DiffBaseMissingError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return EXIT_CALLER_ERROR
        scan_mode = f"diff vs {base_label}"
        try:
            offenders = scan_diff(repo, base)
        except DiffScanError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return EXIT_CALLER_ERROR

    remaining: list[Path] = []
    for f in offenders:
        ex = exemptions.exempt(f.as_posix())
        if ex:
            print(f"[check_ad_hoc_git_scripts] EXEMPT {f.as_posix()} — {ex.reason}")
        else:
            remaining.append(f)
    offenders = remaining

    if not offenders:
        print(
            f"[check_ad_hoc_git_scripts] OK no ad-hoc Windows shell scripts "
            f"(mode={scan_mode}).",
        )
        return EXIT_OK

    print(
        f"[check_ad_hoc_git_scripts] FAIL: {len(offenders)} Windows shell "
        f"script(s) outside allowlisted dirs (mode={scan_mode}):",
        file=sys.stderr,
    )
    for f in offenders:
        print(f"    {f}", file=sys.stderr)

    allowlist = "\n".join(f"    {p}" for p in ALLOWLIST_DIRS)
    print(
        "\n  Allowlisted dirs for *.bat / *.ps1 / *.cmd:\n"
        f"{allowlist}\n\n"
        "  What to do instead of writing a throw-away .bat / .ps1:\n"
        "    1. For git operations        -> scripts/ops/win_git_escape.bat\n"
        "    2. For gh (GitHub CLI) ops   -> scripts/ops/win_gh.bat\n"
        "    3. Missing subcommand?       -> extend the existing wrapper, DO\n"
        "                                    NOT write a sibling script.\n\n"
        "  See docs/internal/windows-mcp-playbook.md for the full playbook.\n"
        "  If the script is legitimate where it is, add an entry to\n"
        "  lint-exemptions.toml (lint = \"ad-hoc-git-scripts\", path, reason; no\n"
        "  match). See docs/internal/lint-policy.md §5.",
        file=sys.stderr,
    )
    return EXIT_VIOLATION


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
