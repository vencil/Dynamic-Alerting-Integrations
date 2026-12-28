#!/usr/bin/env python3
"""check_changelog_tag_parity.py — CHANGELOG release headings match the git tags.

A released version is a fact git already holds: a ``vX.Y.Z`` platform tag,
on a commit with a date. CHANGELOG.md and CHANGELOG-archive.md restate both as
``## [vX.Y.Z] ... (YYYY-MM-DD)`` headings, and a restatement nothing checks
drifts (#4294: a note said the v2.0.0-preview series had no tag while three
such tags existed; #4396: the archive had a heading for a version never tagged,
missed a tagged one, and seven headings named another day than their tag).
This gate holds them equal, over the two files together:

  * every final platform tag (``vX.Y.Z``, no pre-release suffix) has exactly
    one ``## [vX.Y.Z]`` heading;
  * every heading has that tag — except a release being wrapped up (the
    CHANGELOG is distilled before the tag is pushed), and a heading excused in
    lint-exemptions.toml (lint "changelog-tag-parity", ``match`` = the heading
    line's ``## [vX.Y.Z]``, with the reason it stays; #4941). The wrap-up excuse is
    narrow: only the first release heading of CHANGELOG.md, and only when its
    version is the next major, minor or patch of the newest tag. It is
    computed from the tags alone (not from CLAUDE.md's platform version) so
    the gate reads no second restatement; a far-future or archived heading
    gets no excuse;
  * a heading's date is the date, in UTC, of the commit its tag points to
    (owner decision on #4396: not the tag object's date, not the GitHub
    Release's);
  * a line that looks like a release heading (``### v1.0.0``, ``## [V1.0.0]``,
    ``## [v1.0.0+b1]``, ``## [v01.0.0]`` …) but is not the exact
    ``## [vX.Y.Z]`` form is a finding: otherwise it is a release this gate
    cannot see.

The checks are enforced differently, so a tag pushed from a release branch
cannot turn every unrelated pull request red:

  * a heading without its tag, a version with two headings, a malformed
    heading and an exemption that excused nothing fail always — only an edit
    to the CHANGELOG files or the exemption file adds them. ⚠️ Two tag-side
    events also land here, on purpose (fail-closed): pushing a tag for an
    excused version (v0.13.0) makes its exemption stale, and deleting a tag
    leaves its heading untagged; either turns every pull request red until the
    CHANGELOG or the exemption is fixed;
  * a tag without its heading and a heading date that is not its tag's date
    fail when a CHANGELOG file differs from the diff base
    (``_lint_helpers.resolve_diff_base``), and are a warning otherwise. A
    hotfix tag pushed from a release branch (v2.9.1 was) leaves main short of
    its heading, and a tag pushed a day after the wrap-up PR guessed its date
    leaves that heading a day off, until a change to the CHANGELOG fixes it.

``--pre-tag`` (``make pre-tag``) adds an advisory: the newest heading, still
untagged, should carry the UTC date of HEAD — the commit about to be tagged.

Date versions (``v2027.1.0``, ADR-504) have no heading: their changes are in the
GitHub Release, put together from changelog.d/ (release_notes.py). Pre-release
tags (``v2.0.0-preview.2``) are not releases and are ignored.
The line tags (``exporter/v*``, ``tools/v*`` …) are not platform releases.

Fail-closed: a checkout with no final ``v*`` tag (a shallow clone), one where
a tag's commit cannot be read, or a shallow clone where a heading's tag is
missing (only some tags fetched) cannot be judged and exits 2 naming that; it
never passes as "nothing to compare", nor fails as a false "no tag".

Usage:   python3 scripts/tools/lint/check_changelog_tag_parity.py [--ci] [--diff-base REF] [--pre-tag]
Exit:    0 equal (or only warned) | 1 a finding (with --ci) | 2 cannot judge
         (no tag, an unreadable tag commit or CHANGELOG file, a shallow clone
         missing tags, no diff base)

Lint class: (a) structural parity (docs/internal/lint-policy.md). #4294, #4396.
"""

import argparse
import datetime
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Callable, NamedTuple

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_compat import workflow_command  # noqa: E402  (#4626)
import _lint_helpers  # noqa: E402
from _lint_exemptions import ExemptionFileError, LintExemptions  # noqa: E402  (#4941)

REPO_ROOT = Path(__file__).resolve().parents[3]
#: Repo-relative POSIX paths, read under REPO_ROOT. A heading's ``source`` is one
#: of these, so it is the very string a lint-exemptions.toml ``path`` names.
CHANGELOGS = ("CHANGELOG.md", "CHANGELOG-archive.md")
_NUM = r"(0|[1-9]\d*)"
HEADING_RE = re.compile(rf"^## \[v{_NUM}\.{_NUM}\.{_NUM}\]([^\n]*)$", re.MULTILINE)
# Anything that looks like a release heading; one HEADING_RE does not take is
# a finding, so a variant cannot hide a release from the gate.
LOOSE_HEADING_RE = re.compile(r"^#{1,6}\s*\[?[vV]?\d+\.\d+\.\d+[^\n]*$", re.MULTILINE)
DATE_RE = re.compile(r"\((\d{4}-\d{2}-\d{2})\)\s*$")
FINAL_TAG_RE = re.compile(rf"^v{_NUM}\.{_NUM}\.{_NUM}$")

Version = tuple[int, int, int]
#: A tag whose first number is a year is a date version (ADR-504).
FIRST_YEAR = 2000

def in_exemption_scope(rel: str) -> bool:
    """Whether this lint reads *rel* (lint-exemptions.toml's scope question)."""
    return rel in CHANGELOGS


def _exemptions() -> LintExemptions:
    """Headings that name a version no tag carries, excused with a reason."""
    return LintExemptions("changelog-tag-parity", scope="full", root=REPO_ROOT)


class Heading(NamedTuple):
    version: Version
    date: str | None
    source: str
    text: str = ""  # the heading line, what a lint-exemptions.toml match sees


class Findings(NamedTuple):
    missing_tag: list[Version]
    duplicate: list[Version]
    bad_exception: list[str]
    missing_heading: list[Version]
    wrong_date: list[tuple[Heading, str]]

    def always(self) -> bool:
        return bool(self.missing_tag or self.duplicate or self.bad_exception)

    def on_change(self) -> bool:
        return bool(self.missing_heading or self.wrong_date)


def headings(text: str, source: str = "CHANGELOG.md") -> list[Heading]:
    """The ``## [vX.Y.Z]`` release headings of *text*, in file order."""
    out = []
    for h in HEADING_RE.finditer(text):
        a, b, c, rest = h.groups()
        m = DATE_RE.search(rest)
        out.append(Heading((int(a), int(b), int(c)), m[1] if m else None, source, h[0]))
    return out


def malformed_headings(text: str) -> list[str]:
    """Lines that look like a release heading but are not ``## [vX.Y.Z]``."""
    return [m[0] for m in LOOSE_HEADING_RE.finditer(text) if not HEADING_RE.match(m[0])]


def final_tags(names: list[str]) -> set[Version]:
    """The final platform tags among *names* (pre-releases, line tags and
    date versions dropped)."""
    out = set()
    for name in names:
        m = FINAL_TAG_RE.match(name.strip())
        if m and int(m[1]) < FIRST_YEAR:
            out.add((int(m[1]), int(m[2]), int(m[3])))
    return out


def next_versions(v: Version) -> set[Version]:
    """The next major, minor and patch of *v*."""
    return {(v[0] + 1, 0, 0), (v[0], v[1] + 1, 0), (v[0], v[1], v[2] + 1)}


def compare(heads: list[Heading], tags: dict[Version, str],
            excused: Callable[[Heading], bool] | None = None) -> Findings:
    """Every difference between the headings and the tags (tag -> UTC date).

    *heads* in file order, CHANGELOG.md first: the wrap-up excuse goes only to
    the first heading of CHANGELOG.md, when it is the next version of the
    newest tag. *excused* is asked only about a heading without its tag (so a
    lint-exemptions.toml entry is used only while its version stays untagged);
    ``bad_exception`` is left for the caller's stale entries."""
    versions = Counter(h.version for h in heads)
    first = heads[0] if heads else None
    wrap_up = None
    if (first is not None and first.source == CHANGELOGS[0] and tags
            and first.version in next_versions(max(tags))):
        wrap_up = first.version
    missing_tag = sorted({h.version for h in heads
                          if h.version not in tags and h.version != wrap_up
                          and not (excused is not None and excused(h))})
    wrong_date = [(h, tags[h.version]) for h in heads
                  if h.version in tags and h.date != tags[h.version]]
    return Findings(
        missing_tag=missing_tag,
        duplicate=sorted(v for v, n in versions.items() if n > 1),
        bad_exception=[],
        missing_heading=sorted(set(tags) - set(versions)),
        wrong_date=sorted(wrong_date, key=lambda p: p[0].version, reverse=True),
    )


def _utc_day(unix: str) -> str:
    return datetime.datetime.fromtimestamp(int(unix), tz=datetime.timezone.utc).date().isoformat()


def _git(*args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=str(REPO_ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=60,
    )
    if result.returncode != 0:
        raise OSError(result.stderr.strip() or f"git {args[0]} exited {result.returncode}")
    return result.stdout


def _git_tag_dates() -> dict[Version, str]:
    """Final platform tag -> UTC date of the commit it points to.

    ``<tag>^{commit}`` peels any chain of tag objects (a tag of a tag
    included) down to the commit. A tag whose commit cannot be read raises:
    its date is unknown, not absent."""
    names = [n for n in _git("tag", "--list", "v*").split() if final_tags([n])]
    if not names:
        return {}
    shas = _git("rev-parse", *(f"{n}^{{commit}}" for n in names)).split()
    if len(shas) != len(names):
        raise OSError("git rev-parse did not peel every v* tag to a commit")
    stamps = {}
    for line in _git("show", "-s", "--no-walk", "--format=%H %ct", *set(shas)).splitlines():
        sha, _, ct = line.partition(" ")
        stamps[sha] = ct
    out = {}
    for name, sha in zip(names, shas):
        if not stamps.get(sha):
            raise OSError(f"tag {name} does not point to a readable commit")
        out[next(iter(final_tags([name])))] = _utc_day(stamps[sha])
    return out


def _is_shallow() -> bool:
    return _git("rev-parse", "--is-shallow-repository").strip() == "true"


def _head_date() -> str:
    return _utc_day(_git("log", "-1", "--format=%ct", "HEAD").strip())


def changelog_changed(explicit_base: str | None) -> bool:
    """Whether a CHANGELOG file differs from the diff base (working tree included).

    Raises ``_lint_helpers.DiffBaseMissingError`` / ``DiffScanError`` when the
    base cannot be resolved or diffed; the caller exits 2."""
    base, _label = _lint_helpers.resolve_diff_base_labeled(explicit_base)
    return bool(_lint_helpers.diff_changed_paths(
        base, REPO_ROOT, CHANGELOGS))


def _fmt(v: Version) -> str:
    return "v%d.%d.%d" % v


def main() -> int:
    ap = ToolArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--ci", action="store_true", help="exit 1 on findings")
    ap.add_argument("--diff-base", default=None,
                    help="ref the CHANGELOG files are compared against to decide whether a "
                         "tag without its heading or a wrong heading date fails "
                         "(default: the repo's diff base)")
    ap.add_argument("--pre-tag", action="store_true",
                    help="also advise when the newest, untagged heading's date is not "
                         "HEAD's commit date in UTC (the date its tag will carry)")
    args = ap.parse_args()

    try:
        texts = [(rel, (REPO_ROOT / rel).read_text(encoding="utf-8")) for rel in CHANGELOGS]
        tags = _git_tag_dates()
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"ERROR: cannot read the CHANGELOG files or the git tags: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    heads = [h for name, text in texts for h in headings(text, name)]
    malformed = [(name, line) for name, text in texts for line in malformed_headings(text)]
    if not tags:
        print("ERROR: no final v* tag in this checkout (a shallow clone?); "
              "fetch the tags (git fetch --tags) — the parity cannot be judged",
              file=sys.stderr)
        return EXIT_CALLER_ERROR
    if not heads:
        print("ERROR: the CHANGELOG files have no `## [vX.Y.Z]` heading", file=sys.stderr)
        return EXIT_CALLER_ERROR

    try:
        exemptions = _exemptions()
    except ExemptionFileError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    found = compare(heads, tags,
                    lambda h: exemptions.exempt(h.source, h.text) is not None)
    stale = exemptions.unmatched(CHANGELOGS)
    found = found._replace(bad_exception=[
        f"lint-exemptions.toml entry {e.describe()} excused nothing — the version "
        f"is tagged now or no heading names it: delete the entry"
        for e in stale])
    if found.missing_tag:
        try:
            shallow = _is_shallow()
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"ERROR: cannot tell whether this clone is shallow: {exc}", file=sys.stderr)
            return EXIT_CALLER_ERROR
        if shallow:
            print("ERROR: this is a shallow clone and the tag(s) "
                  f"{', '.join(_fmt(v) for v in found.missing_tag)} are not here — it may "
                  "hold only some tags; fetch them all (git fetch --tags --unshallow) — "
                  "the parity cannot be judged", file=sys.stderr)
            return EXIT_CALLER_ERROR
    if args.pre_tag:
        _advise_pre_tag(heads, tags)
    if not found.always() and not found.on_change() and not malformed:
        print(f"OK {len(heads)} CHANGELOG release heading(s) match the v* tags and "
              "their commit dates (UTC).")
        return EXIT_OK
    enforce = False
    if found.on_change():
        try:
            enforce = changelog_changed(args.diff_base)
        except (_lint_helpers.DiffBaseMissingError, _lint_helpers.DiffScanError) as exc:
            print(f"ERROR: cannot tell whether the CHANGELOG files changed: {exc}",
                  file=sys.stderr)
            return EXIT_CALLER_ERROR
    failing = found.always() or bool(malformed) or enforce
    if failing:
        print("❌ CHANGELOG release headings and the v* platform tags differ:")
    for v in found.missing_tag:
        print(f"  heading `## [{_fmt(v)}]` has no git tag {_fmt(v)}")
    for v in found.duplicate:
        print(f"  `## [{_fmt(v)}]` is a heading more than once across "
              f"{' and '.join(CHANGELOGS)}")
    for line in found.bad_exception:
        print(f"  {line}")
    for name, line in malformed:
        print(f"  {name}: `{line.strip()}` looks like a release heading but is not "
              "`## [vX.Y.Z] …` (no leading zeros, lowercase v, no suffix) — this gate "
              "cannot read it")
    later = [(f"tag {_fmt(v)} has no `## [{_fmt(v)}]` heading in "
              f"{' or '.join(CHANGELOGS)} — bring the release's "
              f"section over from the tag (`git show {_fmt(v)}:CHANGELOG.md`)")
             for v in found.missing_heading]
    later += [(f"{h.source} `## [{_fmt(h.version)}]` is dated {h.date or '(no date)'}, "
               f"but tag {_fmt(h.version)} is on a commit of {day} (UTC) — "
               f"set the heading's date to ({day})")
              for h, day in found.wrong_date]
    for line in later:
        if enforce:
            print(f"  {line}")
        else:
            # Not this change's to fix (no CHANGELOG file is touched): say so
            # in the CI annotation format, without failing the run. The hook
            # is `verbose: true` so pre-commit shows this on a pass (#4396).
            workflow_command("warning", line, title="changelog-tag-parity")
    if not failing:
        return EXIT_OK
    return EXIT_VIOLATION if args.ci else EXIT_OK


def _advise_pre_tag(heads: list[Heading], tags: dict[Version, str]) -> None:
    """Advisory only: the date the newest heading will be checked against
    once its tag is pushed onto HEAD."""
    newest = max(heads, key=lambda h: h.version)
    if newest.version in tags:
        return
    try:
        day = _head_date()
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"⚠️  pre-tag: cannot read HEAD's commit date ({exc}); check the date of "
              f"`## [{_fmt(newest.version)}]` by hand")
        return
    if newest.date != day:
        print(f"⚠️  pre-tag: `## [{_fmt(newest.version)}]` is dated "
              f"{newest.date or '(no date)'}, but HEAD — the commit a tag pushed now "
              f"points to — is of {day} (UTC). After the tag, changelog-tag-parity "
              f"checks the heading against that date; fix it now, or in a PR after "
              "the tag.")


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
