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
a tool can print is matched against ``\\bv<digits>.<digits>.<digits>``: the
same strings check_codename_leak reads (``shipped_text_nodes``), i.e. every
string literal that is not a docstring (f-string text included), plus the
docstrings the module reads back through ``__doc__`` (``epilog=__doc__``
prints the module docstring in ``--help``). Comments and the other
docstrings are not text a tool sends anywhere, so they are not read.

ALLOWLIST holds the literals that stay, each with its reason. It only
shrinks: an entry is ``(path, literal)`` → ``(count, reason)`` and *count*
is how many times that literal occurs in that file, so one more occurrence
is an error just like a literal no entry names; fewer is an error too (lower
the count, or delete the entry when it reaches zero).
tests/lint/test_check_datools_version_literals.py pins the number of
entries, so a new entry is a visible edit there as well. ``literal`` ``"*"``
covers the whole file with no count: only for a generated file whose own
drift check keeps it equal to its generator's output, so a hand-added
literal fails there.

Usage:
    python3 scripts/tools/lint/check_datools_version_literals.py [--ci]

Exit: 0 clean (or findings without --ci); 1 findings or stale entries with
--ci; 2 the shipped set or a file could not be read.
"""
from __future__ import annotations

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
from check_codename_leak import shipped_text_nodes  # noqa: E402

ENTRYPOINT = "components/da-tools/app/entrypoint.py"
VERSION_RE = re.compile(r"\bv\d+\.\d+\.\d+")

#: ``(repo-relative path, literal or "*")`` → ``(occurrences, why it stays)``.
#: Only shrinks; ``"*"`` takes ``None`` (see the module docstring).
ALLOWLIST: "dict[tuple[str, str], tuple[int | None, str]]" = {
    ("scripts/tools/ops/_rule_packs_generated.py", "*"): (
        None,
        "generated from rule-packs/threshold-registry.yaml: the versions of "
        "third-party exporters a metric name belongs to, data of the registry "
        "(check_threshold_registry's check_rule_packs_module keeps the file "
        "equal to the generator's output)"),
    ("scripts/tools/ops/_grar_render.py", "v2.9.0"): (
        1,
        "names a released image whose output lacks the GENERATED marker: a "
        "fact about that release, not the current version"),
    ("scripts/tools/ops/_init_ci_github.py", "v2.9.0"): (
        4,
        "comments in the generated workflow on what images up to that "
        "release did: facts about released images"),
    ("scripts/tools/ops/_init_ci_gitlab.py", "v2.9.0"): (
        2,
        "comments in the generated pipeline on what images up to that "
        "release did: facts about released images"),
    ("scripts/tools/ops/rule_pack_diff.py", "v1.0.0"): (
        2,
        "an example rule-pack version in --help, not this project's version"),
    ("scripts/tools/ops/rule_pack_diff.py", "v2.0.0"): (
        2,
        "an example rule-pack version in --help, not this project's version"),
}


class Finding(NamedTuple):
    path: str
    line: int
    literal: str


def scan_source(source: str, path: str) -> "list[Finding]":
    """Every ``vX.Y.Z`` in a string of *source* a tool can print, one
    Finding per occurrence. Its line is where that string literal starts:
    the line inside a multi-line literal is not recoverable from its value
    (escapes, a backslash after the opening quotes)."""
    found: list[Finding] = []
    for start, _end, text in shipped_text_nodes(source):
        for m in VERSION_RE.finditer(text):
            found.append(Finding(path, start, m.group(0)))
    return sorted(found)


def scope() -> "list[str]":
    """The repo-relative files scanned: the shipped ``.py`` and the entrypoint."""
    return sorted(set(compute_tree().python) | {ENTRYPOINT})


def judge(findings: Iterable[Finding],
          allowlist: "dict[tuple[str, str], tuple[int | None, str]]",
          ) -> "tuple[list[Finding], list[str]]":
    """(findings no entry covers, problems with the allowlist itself).
    An entry whose literal occurs more often than its count covers none of
    them: every occurrence is reported, since which one is new is unknown."""
    findings = list(findings)
    hits: dict[tuple[str, str], list[Finding]] = {}
    loose: list[Finding] = []
    for f in findings:
        for key in ((f.path, f.literal), (f.path, "*")):
            if key in allowlist:
                hits.setdefault(key, []).append(f)
                break
        else:
            loose.append(f)
    problems: list[str] = []
    for key in sorted(allowlist):
        (p, lit), (count, why) = key, allowlist[key]
        got = hits.get(key, [])
        if not why.strip():
            problems.append(f"{p}: {lit!r} has no reason")
        if not got:
            problems.append(f"{p}: {lit!r} is allowlisted but no longer found — delete the entry")
        elif lit == "*":
            if count is not None:
                problems.append(f"{p}: a '*' entry takes no count (None), not {count!r}")
        elif count is None:
            problems.append(f"{p}: {lit!r} needs its occurrence count")
        elif len(got) > count:
            loose.extend(got)
        elif len(got) < count:
            problems.append(f"{p}: {lit!r} occurs {len(got)} time(s), the entry says "
                            f"{count} — lower the count")
    return sorted(loose), problems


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
        print(f"  {f.path}:{f.line}: hardcoded version {f.literal!r} in the string "
              f"literal starting here")
    for p in problems:
        print(f"  {p}")
    if not loose and not problems:
        print(f"OK no hardcoded vX.Y.Z in {len(files)} shipped file(s) "
              f"({len(ALLOWLIST)} allowlisted).")
        return EXIT_OK
    print(f"\nFAIL {len(loose)} hardcoded version(s), {len(problems)} allowlist problem(s).\n"
          "  Read the version from where it is kept (the image's VERSION file) or drop it;\n"
          "  a literal that must stay goes in ALLOWLIST with its count and reason (the list\n"
          "  only shrinks: its size is pinned in tests/lint/test_check_datools_version_literals.py).\n"
          "  An allowlisted literal that now occurs more often than its count is listed above\n"
          "  in full: the entry covers that many occurrences, not every one.")
    return EXIT_VIOLATION if args.ci else EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
