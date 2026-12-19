#!/usr/bin/env python3
"""check_repo_name.py — Prevent wrong repository name in source files.

Scans source files for occurrences of the old/local workspace name
'vibe-k8s-lab' in GitHub URLs, ensuring only the correct public repo
name 'Dynamic-Alerting-Integrations' is used.

Allowed exceptions:
  - Docker/devcontainer paths like /workspaces/vibe-k8s-lab (local dev) and
    the Kind cluster names (ALLOWED_PATTERNS)
  - This script itself (SKIP_FILES)
  - Anything else only through an entry in lint-exemptions.toml (below)

Lint class: (b) per docs/internal/lint-policy.md (negative pattern +
false-positive escape allowlist). Default scan scope: **diff-only** —
only lines ADDED in current diff vs base are checked, so a contributor
touching a file that contains pre-existing legitimate exceptions doesn't
get flagged. Override with --full-scan for periodic manual audit.

Usage:
    # Diff-only (default; CI sets LINT_DIFF_BASE / GITHUB_BASE_REF)
    python3 scripts/tools/lint/check_repo_name.py [--ci]

    # Full repo scan (e.g., after merging large branch; --fix only works here)
    python3 scripts/tools/lint/check_repo_name.py --full-scan [--ci] [--fix]

Exemptions (lint-policy.md §5): a legitimate line is excused by an entry in
lint-exemptions.toml with ``lint = "repo-name"``, the file's path and a
``match`` that is a substring of the reported line, unique in the file.
``--fix`` ignores entries: it rewrites every occurrence it finds.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

# Make stdout tolerate non-ASCII on Windows shells (cp950, cp1252).
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

# Helpers from this lint family
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, os.path.join(str(Path(__file__).parent), ".."))  # Repo subdir layout
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lint_helpers import (  # noqa: E402
    DiffBaseMissingError,
    DiffScanError,
    diff_changed_paths,
    get_diff_added_lines,
    resolve_diff_base_labeled,
)
from _lint_exemptions import ExemptionFileError, LintExemptions  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent

# Pattern: github.com/vencil/vibe-k8s-lab (wrong public repo name)
WRONG_PATTERN = re.compile(r'github\.com/vencil/vibe-k8s-lab')

# Allowed contexts (false positives)
ALLOWED_PATTERNS = [
    re.compile(r'/workspaces/vibe-k8s-lab'),     # Docker dev container path
    re.compile(r'vibe-k8s-lab-cluster'),          # Kind cluster name
    re.compile(r'dynamic-alerting-cluster'),       # Kind cluster name
]

CORRECT_REPO = 'Dynamic-Alerting-Integrations'
WRONG_REPO_URL = 'github.com/vencil/vibe-k8s-lab'
CORRECT_REPO_URL = f'github.com/vencil/{CORRECT_REPO}'

# File extensions to scan. '.go' and the Dockerfiles (SCAN_FILENAMES): the
# old name once survived in tenant-api's error responses and image label
# because neither was scanned (#5000).
SCAN_EXTENSIONS = {
    '.md', '.yaml', '.yml', '.py', '.jsx', '.html', '.json',
    '.toml', '.cfg', '.ini', '.sh', '.bash', '.go',
}

# Whole file names to scan (no extension to go by)
SCAN_FILENAMES = {'Dockerfile'}

# Directories to skip
SKIP_DIRS = {
    '.git', 'node_modules', '__pycache__', 'site', '.venv',
    'vendor', '.mypy_cache', '.pytest_cache', 'tests',
}

# Files to skip (this script itself documents the wrong name)
SKIP_FILES = {
    'check_repo_name.py',
    # It quotes the text it excuses (an entry's match), so scanning it would
    # make every entry for this lint a finding of its own (#4887).
    'lint-exemptions.toml',
}


def _line_violates(line):
    """Return True if line contains WRONG_PATTERN and is NOT in an allowed context."""
    if not WRONG_PATTERN.search(line):
        return False
    return not any(ap.search(line) for ap in ALLOWED_PATTERNS)


# Backward-compat alias for tests/lint/test_check_repo_name.py — the
# test imports scan_file directly. Keep both names so existing tests
# don't break; new code prefers scan_file_full for clarity vs scan_file_diff.
def scan_file_full(filepath, fix=False):
    """Full-file scan: returns list of (line_num, line). If fix=True, rewrites file."""
    violations, fixed_text = _scan_full(filepath, fix)
    if fixed_text is not None:
        write_fixes([(filepath, fixed_text)])
    return violations


def write_fixes(fixes):
    """Rewrite every ``(filepath, text)`` of *fixes* — each one judged
    writable before the first is written (#4250), so a read-only later file
    no longer leaves the earlier ones rewritten."""
    # #3981: atomic, through the artifact entry — a write that fails
    # half-way no longer leaves the file truncated, and the failure is
    # rc 2, named (`main` wraps the `--fix` run). Imported here, not at
    # the top: `_lib_io` imports PyYAML, and the `repo-name-check` hook
    # runs `--ci` in its own environment, which has none.
    from _lib_io import write_repo_artifacts  # noqa: E402, PLC0415
    write_repo_artifacts(fixes)


def _scan_full(filepath, fix):
    """``(violations, the fixed text or None)`` of one full-file scan."""
    violations = []
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            lines = f.readlines()
    except (UnicodeDecodeError, PermissionError):
        return [], None

    fixed_lines = []
    changed = False
    for i, line in enumerate(lines, 1):
        if _line_violates(line):
            violations.append((i, line.rstrip()))
            if fix:
                line = line.replace(WRONG_REPO_URL, CORRECT_REPO_URL)
                changed = True
        fixed_lines.append(line)

    return violations, ("".join(fixed_lines) if fix and changed else None)


def scan_file_diff(filepath, base):
    """Diff-only scan: returns list of (line_num, line) for ADDED lines violating pattern."""
    try:
        added_lines = get_diff_added_lines(Path(filepath), base)
    except subprocess.CalledProcessError:
        # Git error — fall back to full scan
        return scan_file_full(filepath, fix=False)

    violations = []
    for line_no, line in added_lines:
        if _line_violates(line):
            violations.append((line_no, line.rstrip()))
    return violations


def in_exemption_scope(rel):
    """True when the repo-relative POSIX path *rel* is a file this lint
    scans: both modes of :func:`iter_scan_targets` select with it, so an
    exemption entry for any other path can never excuse a finding
    (``check_lint_exemptions.py`` refuses it)."""
    # git lists paths with '/' only; a backslash is part of a file name, not
    # a separator (#2024).
    parts = rel.split('/')
    return (parts[-1] not in SKIP_FILES
            and (os.path.splitext(parts[-1])[1].lower() in SCAN_EXTENSIONS
                 or parts[-1] in SCAN_FILENAMES)
            and not any(p in SKIP_DIRS for p in parts[:-1]))


def iter_scan_targets(full_scan, base):
    """Yield (filepath, rel_path) tuples for files to scan.

    Full-scan walks REPO_ROOT honoring SKIP_DIRS / SKIP_FILES / SCAN_EXTENSIONS /
    SCAN_FILENAMES.
    Diff-only asks git for changed files in current diff vs base, then applies
    the same filters.
    """
    if full_scan:
        for root, dirs, files in os.walk(REPO_ROOT):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for fname in files:
                filepath = os.path.join(root, fname)
                rel = Path(os.path.relpath(filepath, REPO_ROOT)).as_posix()
                if not in_exemption_scope(rel):
                    continue
                yield filepath, rel
    else:
        # Diff-only: ask git for changed files. A failed or timed-out git
        # raises DiffScanError (#1987) -- it must not end the walk as if no
        # file had changed.
        for rel in diff_changed_paths(base, REPO_ROOT):
            if not in_exemption_scope(rel):
                continue
            filepath = os.path.join(REPO_ROOT, rel)
            if not os.path.isfile(filepath):  # deleted in diff
                continue
            yield filepath, rel


def main():
    """CLI entry point: Prevent wrong repository name in source files."""
    parser = ToolArgumentParser(
        description='Check for wrong repository name in source files'
    )
    parser.add_argument(
        '--ci', action='store_true',
        help='Exit with code 1 if violations found'
    )
    parser.add_argument(
        '--fix', action='store_true',
        help='Auto-fix violations (only with --full-scan; partial-line rewrites in diff are unsafe)'
    )
    parser.add_argument(
        '--full-scan', action='store_true',
        help='Scan entire repo (default is diff-only — recommended for CI).'
    )
    parser.add_argument(
        '--diff-base', default=None,
        help='Override diff base (default: $LINT_DIFF_BASE / $GITHUB_BASE_REF / origin/main).'
    )
    args = parser.parse_args()

    # Before the import below: a caller error is named as one wherever the
    # tool runs, PyYAML or not.
    if args.fix and not args.full_scan:
        print(
            'ERROR: --fix requires --full-scan (partial-line rewrites in '
            'a diff context are unsafe).', file=sys.stderr,
        )
        return EXIT_CALLER_ERROR

    if args.fix:
        # The one mode that writes. See `scan_file_full` for why the import
        # is here.
        from _lib_io import exit_on_output_write_error  # noqa: E402, PLC0415
        return exit_on_output_write_error(_run)(args)
    return _run(args)


def _run(args):
    try:
        exemptions = LintExemptions('repo-name', scope='diff')
    except ExemptionFileError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_CALLER_ERROR

    # Resolve scan mode
    if args.full_scan:
        scan_mode = 'full-repo'
        base = None
    else:
        try:
            base, base_label = resolve_diff_base_labeled(args.diff_base)
        except DiffBaseMissingError as e:
            print(f'ERROR: {e}', file=sys.stderr)
            return EXIT_CALLER_ERROR
        scan_mode = f'diff vs {base_label}'

    total_violations = 0
    files_with_violations = 0

    try:
        targets = list(iter_scan_targets(args.full_scan, base))
    except DiffScanError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_CALLER_ERROR

    # #4250: with --fix, every file is scanned, and every one to rewrite
    # judged writable, before the first is written; the fixes are named once
    # all are. A file reached under a second name (a link) is fixed once, as
    # when the second scan read it already fixed.
    found = []
    fixes = []
    seen = set()
    for filepath, rel_path in targets:
        if args.fix:
            try:
                st = os.stat(filepath)
                key = (st.st_dev, st.st_ino)
            except OSError:
                key = None
            if key is not None and key in seen:
                continue
            violations, fixed_text = _scan_full(filepath, fix=True)
            if fixed_text is not None:
                fixes.append((filepath, fixed_text))
                if key is not None:
                    seen.add(key)
        elif args.full_scan:
            violations = scan_file_full(filepath)
        else:
            violations = scan_file_diff(filepath, base)
        if not args.fix:
            kept = []
            for line_num, line_text in violations:
                ex = exemptions.exempt(rel_path, line_text)
                if ex:
                    print(f'  EXEMPT: {rel_path}:{line_num} — {ex.reason}')
                else:
                    kept.append((line_num, line_text))
            violations = kept
        if violations:
            found.append((rel_path, violations))
    if fixes:
        write_fixes(fixes)
    for rel_path, violations in found:
        files_with_violations += 1
        total_violations += len(violations)
        action = 'FIXED' if args.fix else 'ERROR'
        for line_num, line_text in violations:
            print(f'  {action}: {rel_path}:{line_num}: {line_text}')

    if total_violations == 0:
        print(f'OK no wrong repo name found (mode={scan_mode}). All URLs use {CORRECT_REPO}.')
        return EXIT_OK

    if args.fix:
        print(
            f'\n✓ Fixed {total_violations} occurrence(s) in '
            f'{files_with_violations} file(s).'
        )
        print(f'  Replaced: {WRONG_REPO_URL} → {CORRECT_REPO_URL}')
        return EXIT_OK

    print(
        f'\n✗ Found {total_violations} occurrence(s) of wrong repo '
        f'name in {files_with_violations} file(s) (mode={scan_mode}).'
    )
    print(f'  Wrong:   {WRONG_REPO_URL}')
    print(f'  Correct: {CORRECT_REPO_URL}')
    print(
        f'\n  Run with --full-scan --fix to auto-correct, or manually replace.'
        '\n  If a line is legitimate, add an entry to lint-exemptions.toml'
        '\n  (lint = "repo-name", path, match = text from the reported line that'
        '\n  is unique in the file, reason). See docs/internal/lint-policy.md §5.'
    )
    if args.ci:
        return EXIT_VIOLATION
    return EXIT_OK


# Backward-compat alias (see comment above scan_file_full).
scan_file = scan_file_full


if __name__ == '__main__':
    import _lib_exitcodes
    _lib_exitcodes.run(main)
