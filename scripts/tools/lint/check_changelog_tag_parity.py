#!/usr/bin/env python3
"""check_changelog_tag_parity.py — CHANGELOG release headings match the git tags.

A released version is a fact git already holds: a ``vX.Y.Z`` platform tag.
CHANGELOG.md restates it as a ``## [vX.Y.Z]`` heading, and a restatement
nothing checks drifts (#4294: a note said the v2.0.0-preview series had no
tag while three such tags existed, and its "released in" version was moved
forward by four release sweeps). This gate holds the two sets equal:

  * every final platform tag (``vX.Y.Z``, no pre-release suffix) at or above
    the oldest heading of CHANGELOG.md has a ``## [vX.Y.Z]`` heading;
  * every ``## [vX.Y.Z]`` heading has that tag — except the newest heading
    when it is above every tag (a release being wrapped up: the CHANGELOG is
    distilled before the tag is pushed).

Pre-release tags (``v2.0.0-preview.2``) are not releases and are ignored.
Tags below the oldest heading belong to CHANGELOG-archive.md, out of scope.
The line tags (``exporter/v*``, ``tools/v*`` …) are not platform releases.

Fail-closed: a checkout with no final ``v*`` tag (a shallow clone) cannot be
judged and exits 2 naming that; it never passes as "nothing to compare".

Usage:   python3 scripts/tools/lint/check_changelog_tag_parity.py [--ci]
Exit:    0 equal | 1 a heading or a tag is missing (with --ci) | 2 cannot judge

Lint class: (a) structural parity (docs/internal/lint-policy.md). #4294.
"""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]
CHANGELOG = REPO_ROOT / "CHANGELOG.md"
HEADING_RE = re.compile(r"^## \[v(\d+)\.(\d+)\.(\d+)\]", re.MULTILINE)
FINAL_TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")

Version = tuple[int, int, int]


def headings(text: str) -> list[Version]:
    """The ``## [vX.Y.Z]`` release headings of *text*, in file order."""
    return [(int(a), int(b), int(c)) for a, b, c in HEADING_RE.findall(text)]


def final_tags(names: list[str]) -> set[Version]:
    """The final platform tags among *names* (pre-releases and line tags dropped)."""
    out = set()
    for name in names:
        m = FINAL_TAG_RE.match(name.strip())
        if m:
            out.add((int(m[1]), int(m[2]), int(m[3])))
    return out


def compare(heads: list[Version], tags: set[Version]) -> tuple[list[Version], list[Version]]:
    """(tags without a heading, headings without a tag), both sorted.

    Only tags at or above the oldest heading count; the newest heading may be
    untagged while it is above every tag (a release being wrapped up)."""
    if not heads:
        return sorted(tags), []
    floor = min(heads)
    in_scope = {t for t in tags if t >= floor}
    missing_heading = sorted(in_scope - set(heads))
    newest = max(heads)
    missing_tag = sorted(h for h in set(heads) - tags
                         if not (h == newest and (not tags or newest > max(tags))))
    return missing_heading, missing_tag


def _git_tags() -> list[str]:
    result = subprocess.run(
        ["git", "tag", "--list", "v*"],
        cwd=str(REPO_ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=60,
    )
    if result.returncode != 0:
        raise OSError(result.stderr.strip() or f"git tag exited {result.returncode}")
    return result.stdout.splitlines()


def _fmt(v: Version) -> str:
    return "v%d.%d.%d" % v


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--ci", action="store_true", help="exit 1 on findings")
    args = ap.parse_args()

    try:
        text = CHANGELOG.read_text(encoding="utf-8")
        names = _git_tags()
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"ERROR: cannot read CHANGELOG.md or the git tags: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    tags = final_tags(names)
    if not tags:
        print("ERROR: no final v* tag in this checkout (a shallow clone?); "
              "fetch the tags (git fetch --tags) — the parity cannot be judged",
              file=sys.stderr)
        return EXIT_CALLER_ERROR
    heads = headings(text)
    if not heads:
        print("ERROR: CHANGELOG.md has no `## [vX.Y.Z]` heading", file=sys.stderr)
        return EXIT_CALLER_ERROR

    missing_heading, missing_tag = compare(heads, tags)
    if not missing_heading and not missing_tag:
        print(f"OK {len(heads)} CHANGELOG release heading(s) match the v* tags "
              f"from {_fmt(min(heads))} up.")
        return EXIT_OK
    print("❌ CHANGELOG.md release headings and the v* platform tags differ:")
    for v in missing_heading:
        print(f"  tag {_fmt(v)} has no `## [{_fmt(v)}]` heading in CHANGELOG.md")
    for v in missing_tag:
        print(f"  heading `## [{_fmt(v)}]` has no git tag {_fmt(v)}")
    return EXIT_VIOLATION if args.ci else EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
