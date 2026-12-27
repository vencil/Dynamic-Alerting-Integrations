#!/usr/bin/env python3
"""stamp_release.py — write the release version over the placeholder (ADR-504).

The tree names its own version nowhere: every place that a release has to fill
in holds one placeholder, ``_lib_compat.DEV_VERSION``. A release checks out one
commit, runs this once, and builds everything from the stamped tree. The result
is never committed.

There is no list of files or patterns to keep: a file needs stamping exactly
when it holds the placeholder. What is left alone is listed in NOT_STAMPED, by
directory, because those files talk ABOUT the placeholder.

Usage:
    python3 scripts/tools/dx/stamp_release.py 2027.1.0            # rewrite
    python3 scripts/tools/dx/stamp_release.py 2027.1.0 --dry-run  # list only
    python3 scripts/tools/dx/stamp_release.py --last-release      # docs site

The version is ``YYYY.M.N`` (year, month without a leading zero, the n-th
release of that month from 0): valid SemVer, which Helm requires.

``--last-release`` is for the docs site, which deploys from main: its commands
must name something a reader can install, so it takes the newest ``vYYYY.M.N``
tag of this checkout.

Exit: 0 stamped (or listed); 1 nothing holds the placeholder (the tree was
stamped already); 2 bad version, or a file could not be read or written.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_THIS_DIR))
import _lib_exitcodes  # noqa: E402
from _lib_compat import DEV_VERSION, require_git_project_root, try_utf8_stdout  # noqa: E402
from _lib_exitcodes import (  # noqa: E402
    EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION, ToolArgumentParser)
from _lib_output import exit_on_output_write_error, write_repo_artifacts  # noqa: E402

#: The months are spelled out so that 2027.13.0 and 2027.01.0 are both refused.
VERSION_RE = re.compile(r"20[0-9]{2}\.(?:[1-9]|1[0-2])\.(?:0|[1-9][0-9]*)")

#: What `--last-release` answers until the first date-version release exists.
#: Delete it together with that branch once a vYYYY.M.N tag is on origin.
LAST_SEMVER_RELEASE = "2.9.0"
#: tenant-api had its own version line and was never published as 2.9.0.
LAST_SEMVER_TENANT_API = "2.9.8"

#: The placeholder as a whole token: not part of a longer version. It is never
#: written out in this file, which would then be stamped itself.
PLACEHOLDER_RE = re.compile(
    r"(?<![0-9A-Za-z.])(v?)" + re.escape(DEV_VERSION) + r"(?![0-9A-Za-z.-])")

#: The placeholder where it is tenant-api's: `tenant-api:v…`, `"tenant-api": "…"`,
#: `tenant-api --version …`. Goes with LAST_SEMVER_TENANT_API.
TENANT_API_RE = re.compile(r"""(tenant-api(?::v?|['"]:\s*['"]| --version ))"""
                           + re.escape(DEV_VERSION) + r"(?![0-9A-Za-z.-])")

#: A line that sets the tag to download from. Up to 2.9.0 the CLI files are
#: under `tools/v…`; the plain `v2.9.0` Release has none of them.
CLI_TAG_RE = re.compile(r'^(TAG=|\$TAG = ")(v)' + re.escape(DEV_VERSION) + r"(?![0-9A-Za-z.-])", re.MULTILINE)

#: Path prefixes whose files explain or test the placeholder. Nothing under
#: them ships or is built from.
NOT_STAMPED = (
    "tests/",
    "tools/portal/tests/",
    "docs/adr/",
    "docs/internal/",
    "changelog.d/",
    "CHANGELOG",
)


def tracked_files(root: Path) -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=root, check=True, timeout=60,
                         capture_output=True).stdout.decode("utf-8")
    return [p for p in out.split("\0") if p and not p.startswith(NOT_STAMPED)]


def last_release(root: Path) -> str:
    out = subprocess.run(["git", "tag", "--list", "v20*"], cwd=root, check=True, timeout=60,
                         capture_output=True).stdout.decode("utf-8")
    found = [t[1:] for t in out.split() if VERSION_RE.fullmatch(t[1:])]
    return max(found, key=lambda v: [int(n) for n in v.split(".")], default=LAST_SEMVER_RELEASE)


def stamped(text: str, version: str) -> tuple[str, int]:
    """*text* with every placeholder replaced, and how many there were."""
    own = 0
    if version == LAST_SEMVER_RELEASE:
        text, own = TENANT_API_RE.subn(lambda m: m.group(1) + LAST_SEMVER_TENANT_API, text)
        text, tags = CLI_TAG_RE.subn(lambda m: f"{m.group(1)}tools/{m.group(2)}{version}", text)
        own += tags
    text, count = PLACEHOLDER_RE.subn(lambda m: m.group(1) + version, text)
    return text, own + count


def plan(root: Path, version: str) -> dict[str, tuple[str, int]]:
    """path -> (new text, replacements) for every file that holds the placeholder."""
    needle = DEV_VERSION.encode()
    changes: dict[str, tuple[str, int]] = {}
    for rel in tracked_files(root):
        path = root / rel
        if path.is_symlink() or not path.is_file():
            continue  # a link's target is listed under its own path
        raw = path.read_bytes()
        if needle not in raw:
            continue
        new, count = stamped(raw.decode("utf-8"), version)
        if count:
            changes[rel] = (new, count)
    return changes


@exit_on_output_write_error
def main(argv: "list[str] | None" = None) -> int:
    try_utf8_stdout()
    parser = ToolArgumentParser(description=__doc__.split("\n\n", 1)[0])
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("version", nargs="?", help="release version, YYYY.M.N (no leading v)")
    which.add_argument("--last-release", action="store_true",
                       help="use the newest vYYYY.M.N tag in this checkout (docs site)")
    parser.add_argument("--dry-run", action="store_true",
                        help="list the files that would change; write nothing")
    args = parser.parse_args(argv)
    if not args.last_release and not VERSION_RE.fullmatch(args.version):
        print(f"ERROR: {args.version!r} is not YYYY.M.N (month 1-12, no leading "
              "zeros, no leading v)", file=sys.stderr)
        return EXIT_CALLER_ERROR
    root = Path(require_git_project_root(_THIS_DIR))
    try:
        version = last_release(root) if args.last_release else args.version
        changes = plan(root, version)
        if not changes:
            print(f"ERROR: no file holds {DEV_VERSION}: this tree was stamped "
                  "already; check out the commit again", file=sys.stderr)
            return EXIT_VIOLATION
        if not args.dry_run:
            write_repo_artifacts([(root / rel, text) for rel, (text, _n) in sorted(changes.items())])
        for rel, (_text, count) in sorted(changes.items()):
            print(f"{rel}: {count}")
    except (OSError, UnicodeDecodeError, subprocess.SubprocessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    total = sum(count for _text, count in changes.values())
    verb = "would stamp" if args.dry_run else "stamped"
    print(f"{verb} {version}: {total} place(s) in {len(changes)} file(s)")
    return EXIT_OK


if __name__ == "__main__":
    _lib_exitcodes.run(main)
