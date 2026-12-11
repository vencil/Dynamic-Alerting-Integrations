#!/usr/bin/env python3
"""Bump `verified-at-version:` front-matter across the 4 operational playbooks.

Companion to `scripts/tools/lint/check_playbook_freshness.py`: that tool
*detects* drift, this one *writes* the new stamp during tag cut.

Scope is deliberately the same 4 files (`PLAYBOOK_PATHS`). `dev-rules.md`
also carries `verified-at-version:` but is governed separately.

Usage:
  python3 scripts/tools/dx/bump_playbook_versions.py --to v2.8.0
  python3 scripts/tools/dx/bump_playbook_versions.py --to v2.8.0 --check
  python3 scripts/tools/dx/bump_playbook_versions.py --to v2.8.0 --dry-run
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_compat import require_project_root  # noqa: E402  (#2852)
from _lib_output import (  # noqa: E402  (#3981: the artifact entry)
    exit_on_output_write_error, is_special_file, write_repo_artifacts)

# Canonical list, mirrored from check_playbook_freshness.py. Kept as a literal
# (not imported) so this tool works when the lint module is not on sys.path
# (e.g. invoked via `python3 <path>` without conftest bootstrap).
PLAYBOOK_PATHS = [
    "docs/internal/testing-playbook.md",
    "docs/internal/benchmark-playbook.md",
    "docs/internal/windows-mcp-playbook.md",
    "docs/internal/github-release-playbook.md",
]

VERSION_RE = re.compile(r"^v?\d+\.\d+\.\d+$")
FRONTMATTER_LINE_RE = re.compile(
    r"^(?P<prefix>verified-at-version:\s*)(?P<value>\S+)\s*$"
)


def find_repo_root() -> Path:
    """This tree's root (#2852): the tool's own tree, never the cwd's.

    It used to walk up from the cwd to the first `.git`, so a run from inside
    another checkout rewrote THAT checkout's playbooks.
    """
    return require_project_root(_THIS_DIR)


def _normalize_version(raw: str) -> str:
    raw = raw.strip()
    return raw if raw.startswith("v") else f"v{raw}"


def _read_frontmatter_block(text: str) -> tuple[int, int] | None:
    """Return (start_idx, end_idx_exclusive) of the YAML front-matter block.

    Returns None if the file has no front-matter. Indexes are line-based
    (0-based into splitlines(keepends=True) output).
    """
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip() != "---":
        return None
    for idx in range(1, len(lines)):
        if lines[idx].rstrip() == "---":
            return (1, idx)
    return None


def apply_bump(filepath: Path, target: str, write: bool) -> tuple[str, str]:
    """Apply bump to one file: :func:`plan_bump`, then (when *write*) the
    write through the artifact entry. Returns ``(status, detail)``."""
    status, detail, new = plan_bump(filepath, target)
    if write and new is not None:
        write_bumps([(filepath, new)])
    return status, detail


def write_bumps(writes: "list[tuple[Path, bytes]]") -> None:
    """Every planned playbook is judged before the first is written — #4250:
    writable by this process too, so a read-only later one leaves the
    earlier ones as they were — then written through the artifact entry
    (bytes as computed: CRLF stays CRLF); `main` and :func:`apply_bump`
    share this one path (#3981). Each is named once all are written; a
    write that still fails part-way (a full disk) names the playbooks
    already bumped in its error (#4312 review)."""
    write_repo_artifacts(writes)
    for filepath, _new in writes:
        print(f"  wrote {filepath}", flush=True)


def plan_bump(filepath: Path, target: str) -> "tuple[str, str, bytes | None]":
    """The bump of one file, computed and not written (#3981).

    Returns (status, detail, new bytes or None) where status is one of:
      - "UPDATED"      : value changes; the bytes to write
      - "OK"           : already at target value
      - "MISSING"      : no front-matter or no verified-at-version field
      - "CALLER_ERROR" : file unreadable / undecodable / not a regular file
    """
    if is_special_file(filepath):  # a FIFO would block the read
        return ("CALLER_ERROR", "read error: not a regular file", None)
    try:
        # Read bytes to preserve CRLF — read_text defaults to universal
        # newline translation which loses the original terminator.
        raw = filepath.read_bytes()
    except OSError as exc:
        return ("CALLER_ERROR", f"read error: {exc}", None)

    try:
        original = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        return ("CALLER_ERROR", f"decode error: {exc}", None)

    block = _read_frontmatter_block(original)
    if block is None:
        return ("MISSING", "no YAML front-matter", None)

    lines = original.splitlines(keepends=True)
    start, end = block
    found_idx: int | None = None
    current_value: str | None = None
    for idx in range(start, end):
        match = FRONTMATTER_LINE_RE.match(lines[idx].rstrip("\r\n"))
        if match:
            found_idx = idx
            current_value = match.group("value").strip().strip('"').strip("'")
            break

    if found_idx is None:
        return ("MISSING", "no verified-at-version field in front-matter", None)

    if _normalize_version(current_value or "") == target:
        return ("OK", current_value or "", None)

    old_line = lines[found_idx]
    newline = "\r\n" if old_line.endswith("\r\n") else "\n"
    new_line = f"verified-at-version: {target}{newline}"

    lines[found_idx] = new_line
    # Bytes, so the entry writes them as given: the terminators in `lines`
    # are byte-faithful (CRLF stays CRLF).
    return ("UPDATED", f"{current_value} -> {target}", "".join(lines).encode("utf-8"))


@exit_on_output_write_error
def main() -> int:
    parser = ToolArgumentParser(
        description=(
            "Bump verified-at-version across the 4 operational playbooks."
        )
    )
    parser.add_argument(
        "--to",
        required=True,
        metavar="vX.Y.Z",
        help="Target version (e.g. v2.8.0). 'v' prefix optional.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        help="Exit 1 if any playbook is not at --to value (no writes).",
    )
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Print planned changes without writing.",
    )
    args = parser.parse_args()

    if not VERSION_RE.match(args.to):
        print(
            f"error: --to must match vX.Y.Z (got {args.to!r})",
            file=sys.stderr,
        )
        return EXIT_CALLER_ERROR
    target = _normalize_version(args.to)

    repo_root = find_repo_root()
    write = not (args.check or args.dry_run)

    results: list[tuple[str, str, str]] = []
    writes: list[tuple[Path, bytes]] = []
    for rel in PLAYBOOK_PATHS:
        filepath = repo_root / rel
        if not filepath.exists():
            results.append(("MISSING", rel, "file not found"))
            continue
        status, detail, new = plan_bump(filepath, target)
        results.append((status, rel, detail))
        if new is not None:
            writes.append((filepath, new))

    # #3981: nothing is written while any playbook cannot be read, and every
    # target is judged before the first is written.
    if write and not any(r[0] == "CALLER_ERROR" for r in results):
        write_bumps(writes)

    updated = [r for r in results if r[0] == "UPDATED"]
    missing = [r for r in results if r[0] == "MISSING"]
    caller_errors = [r for r in results if r[0] == "CALLER_ERROR"]

    for status, rel, detail in results:
        marker = {
            "UPDATED": "~",
            "OK": "=",
            "MISSING": "!",
            "CALLER_ERROR": "x",
        }.get(status, "?")
        print(f"  {marker} {status:<12} {rel}  {detail}")

    # Caller-error wins: an unreadable/undecodable file means the tool could
    # not do its job (environment problem), regardless of mode. Report before
    # the user-actionable updated/missing → EXIT_VIOLATION checks.
    if caller_errors:
        print(
            f"\nerror: {len(caller_errors)} playbook(s) could not be read; "
            "nothing was written; fix the file/environment and retry",
            file=sys.stderr,
        )
        return EXIT_CALLER_ERROR

    if args.check:
        if updated:
            print(
                f"\n{len(updated)} playbook(s) need bump to {target}",
                file=sys.stderr,
            )
            return EXIT_VIOLATION
        if missing:
            print(
                f"\n{len(missing)} playbook(s) missing field; investigate",
                file=sys.stderr,
            )
            return EXIT_VIOLATION
        print(f"\nAll {len(results)} playbooks at {target}")
        return EXIT_OK

    if args.dry_run:
        print(
            f"\n[dry-run] would update {len(updated)} "
            f"playbook(s) to {target}"
        )
        return EXIT_OK

    if missing:
        print(
            f"\nwarning: {len(missing)} playbook(s) lack "
            "verified-at-version — skipped",
            file=sys.stderr,
        )
    print(f"\nBumped {len(updated)} playbook(s) to {target}")
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
