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

A literal that stays is excused by an entry in lint-exemptions.toml with
``lint = "datools-version-literals"``, the file, and a ``match`` naming the
one source line it is on (lint-policy.md §5): one entry per occurrence, so
a new line spelling the same version is reported like any other, and an
entry whose line no longer carries a finding is stale (rc 1 with --ci).
tests/lint/test_check_datools_version_literals.py pins the number of these
entries, so a new one is a visible edit there as well.

GENERATED_FILES are out of scope (a rule, not an exemption): a generated
file whose own drift check keeps it equal to its generator's output, so a
hand-added literal fails there.

Usage:
    python3 scripts/tools/lint/check_datools_version_literals.py [--ci]

Exit: 0 clean (or findings without --ci); 1 findings or stale entries with
--ci; 2 the shipped set or a file could not be read, or lint-exemptions.toml
is unreadable or invalid.
"""
from __future__ import annotations

import os
import re
import sys
from typing import NamedTuple

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
for _dir in (_THIS_DIR, os.path.dirname(_THIS_DIR)):
    if _dir not in sys.path:
        sys.path.insert(0, _dir)
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402
from _lint_helpers import REPO_ROOT  # noqa: E402
from _shipped_set import ShippedSetError, compute_tree  # noqa: E402
from check_codename_leak import shipped_text_nodes  # noqa: E402
from _lint_exemptions import ExemptionFileError, LintExemptions, stale_message  # noqa: E402

ENTRYPOINT = "components/da-tools/app/entrypoint.py"
VERSION_RE = re.compile(r"\bv\d+\.\d+\.\d+")

#: Generated files left out of scope, each with why that is safe.
GENERATED_FILES: "dict[str, str]" = {
    "scripts/tools/ops/_rule_packs_generated.py":
        "generated from rule-packs/threshold-registry.yaml: the versions of "
        "third-party exporters a metric name belongs to, data of the registry "
        "(check_threshold_registry's check_rule_packs_module keeps the file "
        "equal to the generator's output)",
}


class Finding(NamedTuple):
    path: str
    line: int
    literal: str
    #: The source line this occurrence is on ("" when it cannot be placed):
    #: what an exemption's ``match`` is looked for in.
    text: str = ""


def scan_source(source: str, path: str) -> "list[Finding]":
    """Every ``vX.Y.Z`` in a string of *source* a tool can print, one
    Finding per occurrence. Its line is where that string literal starts:
    the line inside a multi-line literal is not recoverable from its value
    (escapes, a backslash after the opening quotes). Its text is the source
    line the occurrence is on: the n-th occurrence in the value is the n-th
    in the literal's source lines. An occurrence is left unplaced (text ""),
    so no entry can excuse it, when the two disagree (a version spelled
    across an escape; a version outside the string on those lines: a
    trailing comment, a second literal or an f-string's other text part) or
    when its line holds another occurrence too: an entry's ``match`` names a
    line, so it must name one occurrence. Unplaced is a false positive to
    fix in the source, never a version let through."""
    lines = source.splitlines()
    found: list[Finding] = []
    for start, end, text in shipped_text_nodes(source):
        in_value = [m.group(0) for m in VERSION_RE.finditer(text)]
        in_source = [(i, m.group(0)) for i in range(start - 1, min(end, len(lines)))
                     for m in VERSION_RE.finditer(lines[i])]
        if [lit for _i, lit in in_source] == in_value:
            per_line = [i for i, _lit in in_source]
            placed = [lines[i].strip() if per_line.count(i) == 1 else ""
                      for i in per_line]
        else:
            placed = [""] * len(in_value)
        for literal, line_text in zip(in_value, placed):
            found.append(Finding(path, start, literal, line_text))
    return sorted(found)


def scope() -> "list[str]":
    """The repo-relative files scanned: the shipped ``.py`` and the entrypoint,
    less GENERATED_FILES."""
    return sorted((set(compute_tree().python) | {ENTRYPOINT}) - set(GENERATED_FILES))


def in_exemption_scope(rel: str) -> bool:
    """A lint-exemptions.toml path this lint can report: a scanned file."""
    return rel in scope()


def main() -> int:
    parser = ToolArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--ci", action="store_true", help="exit 1 on any finding")
    args = parser.parse_args()
    try:
        exemptions = LintExemptions("datools-version-literals", scope="full", root=REPO_ROOT)
    except ExemptionFileError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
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
    loose = [f for f in findings if not exemptions.exempt(f.path, f.text)]
    stale = exemptions.unmatched(files)
    for f in loose:
        print(f"  {f.path}:{f.line}: hardcoded version {f.literal!r} in the string "
              f"literal starting here")
    if stale:
        print(stale_message(stale))
    if not loose and not stale:
        print(f"OK no hardcoded vX.Y.Z in {len(files)} shipped file(s) "
              f"({len(exemptions.used)} excused in lint-exemptions.toml).")
        return EXIT_OK
    print(f"\nFAIL {len(loose)} hardcoded version(s), {len(stale)} stale exemption(s).\n"
          "  Read the version from where it is kept (the image's VERSION file) or drop it;\n"
          "  a literal that must stay goes in lint-exemptions.toml (lint =\n"
          '  "datools-version-literals", match = text unique to its source line) with a\n'
          "  reason; the number of entries is pinned in\n"
          "  tests/lint/test_check_datools_version_literals.py.")
    return EXIT_VIOLATION if args.ci else EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
