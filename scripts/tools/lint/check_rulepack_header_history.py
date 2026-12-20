#!/usr/bin/env python3
"""check_rulepack_header_history.py — Rule-pack comment gate: no delivery history in pack, registry and recipe comments.

The comments of a rule pack, of the threshold registry and of a recipe file
are read by whoever deploys or tunes the pack. It states what is true
now: what the pack covers, what each key means, which invariant a ticket
tracks. When something happened (which pull request, stage, wave or phase
delivered it, which ruling locked it on which date, the release that added
it) belongs in the commit body and the changelog, and a reader cannot decode
the planning codes anyway. A ticket number that names a live invariant or an
open tracking item stays.

Scope: every full-line comment (a line whose first non-blank character is
``#``: the header, the comments between groups and rules, and comment lines
inside a block scalar such as an ``expr``) of

  - the rule packs (``_lib_consumer_read.RULE_PACKS``)
  - rule-packs/threshold-registry.yaml
  - rule-packs/pack-catalog.yaml
  - rule-packs/recipes/*.yaml

Lines between ``# >>> GENERATED:`` and ``# <<< GENERATED:`` markers are left
out: their text is rendered from the registry, and the registry is where it
is fixed.

Markers: every pattern of ``check_codename_leak.PATTERNS`` (the repository's
one catalog of internal planning codes, imported, not copied), plus the
delivery-history shapes that catalog leaves to prose elsewhere but that a
pack comment never needs: ``HEADER_PATTERNS`` below.

Exemptions (lint-policy.md §5): a legitimate finding is excused by an entry
in lint-exemptions.toml with ``lint = "rulepack-header-history"``, the file's
path and a ``match`` that is a substring of the reported line. Every file in
scope is read whole on every run, so an entry that excuses nothing is stale
and fails the run.

Usage:   python3 scripts/tools/lint/check_rulepack_header_history.py [--ci]
Exit:    0 clean | 1 findings or a stale exemption (with --ci) | 2 caller error
         (lint-exemptions.toml unreadable, or no file in scope)
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from _lib_consumer_read import RULE_PACKS  # noqa: E402
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402
from _lint_exemptions import ExemptionFileError, LintExemptions, stale_message  # noqa: E402
from check_codename_leak import PATTERNS as CODENAME_PATTERNS  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]
LINT_NAME = "rulepack-header-history"

#: The files beside the rule packs whose header this lint also reads, as
#: globs under the repository root. The rule packs themselves are
#: ``_lib_consumer_read.RULE_PACKS`` — the one declaration of their names.
SCOPE_GLOBS = (
    "rule-packs/threshold-registry.yaml",
    "rule-packs/pack-catalog.yaml",
    "rule-packs/recipes/*.yaml",
)

_GEN_BEGIN = "# >>> GENERATED:"
_GEN_END = "# <<< GENERATED:"

#: Delivery-history shapes beyond the codename catalog. Each says when or in
#: which planning slice something happened, never what is true now.
HEADER_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("pull-request sequence label", re.compile(r"\bPR-[A-Z]\b|\bPR\d+[a-z]?\b")),
    ("delivery stage id", re.compile(r"(?<![\w#./-])S\d{1,2}[a-z]?(?![\w-])")),
    ("phase or wave number", re.compile(r"\b(?:Phase|Wave|Cycle)\s*\d")),
    ("workstream or decision code", re.compile(
        r"\bWS\d|\bD-A\b|(?<![\w-])D\d{1,2}[a-z]?\b|\bDay-\d")),
    ("ticket sub-slice letter", re.compile(r"#\d+\s+[A-F]\d*[a-z]?\b")),
    ("locked ruling", re.compile(r"\bLOCKED\b")),
    ("dated note", re.compile(r"\b20\d\d-\d\d-\d\d\b")),
    ("release history", re.compile(
        r"\bv\d+\.\d+(?:\.\d+)?\+|^#\s*v\d+\.\d+(?:\.\d+)?:|\(v\d+\.\d+(?:\.\d+)?\)")),
    ("since-ticket narrative", re.compile(
        r"#\d+\s*起|\bsince\s+(?:#\d+|PR\b|S\d)", re.IGNORECASE)),
    ("ticket chain", re.compile(r"#\d+\s*(?:→|->)\s*#\d+")),
]

PATTERNS = list(CODENAME_PATTERNS) + HEADER_PATTERNS


def scope_files(root: "Path | None" = None) -> list[Path]:
    """The files in scope under *root* (the repository by default), sorted."""
    root = REPO_ROOT if root is None else root
    out: set[Path] = set(RULE_PACKS.named_in(root / RULE_PACKS.directory))
    for pattern in SCOPE_GLOBS:
        out.update(p for p in root.glob(pattern) if p.is_file())
    return sorted(out)


def in_exemption_scope(rel: str) -> bool:
    """Whether this lint reads *rel*: ``scope_files``, nothing else."""
    return (REPO_ROOT / rel) in scope_files()


def comment_lines(text: str) -> list[tuple[int, str]]:
    """(line number, line) of every full-line comment, generated blocks left out."""
    out: list[tuple[int, str]] = []
    generated = False
    for no, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith(_GEN_BEGIN):
            generated = True
            continue
        if stripped.startswith(_GEN_END):
            generated = False
            continue
        if not generated and stripped.startswith("#"):
            out.append((no, line))
    return out


def scan_text(text: str) -> list[tuple[int, str, str, str]]:
    """(line number, label, matched text, line) for each marker in a comment."""
    hits = []
    for no, line in comment_lines(text):
        # Patterns anchored at ``^#`` see the comment as if it began the
        # line; the reported line keeps its indent for diagnostics and for
        # exemption matching.
        body = line.lstrip()
        for label, pat in PATTERNS:
            m = pat.search(body)
            if m:
                hits.append((no, label, m.group(0), line.rstrip()))
    return hits


def main() -> int:
    ap = ToolArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ci", action="store_true", help="Exit 1 on findings.")
    args = ap.parse_args()

    try:
        exemptions = LintExemptions("rulepack-header-history", scope="full")
    except ExemptionFileError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    files = scope_files()
    if not files:
        print(f"ERROR: no file matches {RULE_PACKS.directory}/{RULE_PACKS.wanted}, "
              f"{', '.join(SCOPE_GLOBS)}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    findings = []
    read: list[str] = []
    for path in files:
        rel = path.relative_to(REPO_ROOT).as_posix()
        read.append(rel)
        for no, label, match, line in scan_text(path.read_text(encoding="utf-8")):
            if exemptions.exempt(rel, line):
                continue
            findings.append((rel, no, label, match, line))

    stale = exemptions.unmatched(read)
    for rel, no, label, match, line in findings:
        print(f"{rel}:{no}: {label} {match!r}: {line.strip()}", file=sys.stderr)
    if findings:
        print(
            "\nA pack comment states what is true now. Rewrite the line in the present\n"
            "tense and move when-it-happened to the commit body; keep a ticket number\n"
            "only where it names a live invariant or an open tracking item. A\n"
            "legitimate finding takes an entry in lint-exemptions.toml\n"
            f"(lint = \"{LINT_NAME}\", path, match, reason; lint-policy.md §5).",
            file=sys.stderr,
        )
    if stale:
        print(stale_message(stale), file=sys.stderr)
    if findings or stale:
        return EXIT_VIOLATION if args.ci else EXIT_OK
    print(f"OK: no delivery history in the comments of {len(files)} rule-pack, "
          "registry and recipe files")
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
