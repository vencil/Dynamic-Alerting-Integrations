#!/usr/bin/env python3
"""check_tenant_api_comment_history.py — tenant-api Go comments carry no delivery history.

A comment in tenant-api states a contract or an invariant: what is true now
and why it must stay true. Which pull request, cycle, phase or release
delivered the code belongs in the commit body and the changelog; a reader of
the code cannot decode those labels, and they go stale the moment the code
moves. A ticket number that explains an invariant (``#4888: ...``) stays:
it is not a delivery label and this lint does not read bare ticket numbers.

Scope: every comment (``//`` and ``/* */``) of every ``.go`` file under
components/tenant-api, tests included, ``testdata/`` directories left out.
String literals are not comments and are never read, so a metric's HELP text
or a message a client sees is out of scope by construction.

Markers: the planning-code shapes of ``check_codename_leak.PATTERNS`` that
apply to code comments (imported by label, not copied), plus the delivery
shapes Go comments carried: a pull-request sequence (``PR-3``, ``PR-10/11``,
``Pre-PR-8``), a pull-request number told as history (``PR #1234``), a
refactor cycle (``Cycle 4``), a phase or wave (``Phase C``), and a release
label (a comment that starts with ``v2.6.0``, or ``v2.8.0 Phase``/``B-6``).

Exemptions (lint-policy.md §5): a legitimate finding is excused by an entry
in lint-exemptions.toml with ``lint = "tenant-api-comment-history"``, the
file's path and a ``match`` that is a substring of the reported comment.
Every file in scope is read whole on every run, so an entry that excuses
nothing is stale and fails the run.

Usage:   python3 scripts/tools/lint/check_tenant_api_comment_history.py [--ci]
Exit:    0 clean | 1 findings or a stale exemption (with --ci) | 2 caller error
         (lint-exemptions.toml unreadable, or no file in scope)
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Iterator

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402
from _lint_exemptions import ExemptionFileError, LintExemptions, stale_message  # noqa: E402
from check_codename_leak import PATTERNS as CODENAME_PATTERNS  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]
LINT_NAME = "tenant-api-comment-history"

#: The tree this lint reads, relative to the repository root.
SCOPE_DIR = "components/tenant-api"

#: The codename catalog's entries that name a delivery slice in a code
#: comment. The others (TD-NNN tickets, sprint ids, DEC-X tags, release
#: suffixes) never appeared in tenant-api and stay with the prose lints.
_CODENAME_LABELS = (
    "PR-N internal id",
    "Phase .a/.b/.c letter",
    "Track A/B/C letter",
    "Letter-prefix planning id",
)

_VERSION = r"v\d+\.\d+\.\d+"

#: Delivery shapes beyond the catalog. Each says when or in which slice
#: something happened, never what is true now.
COMMENT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("pre-PR narrative", re.compile(r"\b[Pp]re-PR\b")),
    ("pull-request sequence", re.compile(r"\bPR-\d+/\d+\b|\bPR\d+\b")),
    ("pull-request number as history", re.compile(r"\bPR\s*#\d+")),
    ("refactor cycle", re.compile(r"\bCycle\s*\d+")),
    ("phase or wave", re.compile(r"\b(?:Phase|Wave)\s+(?:[A-Z]\b|\d)")),
    ("release label", re.compile(rf"^[-*\s]*\**{_VERSION}\b")),
    ("release with a planning tag", re.compile(
        rf"\b{_VERSION}(?:-pre)?\s+(?:Phase|Track|[A-E]-\d|issue\b)"
        rf"|\b{_VERSION}-pre\b|\b(?:In|in|Since|since)\s+{_VERSION}\b")),
]


def _codename_patterns() -> list[tuple[str, re.Pattern[str]]]:
    by_label = dict(CODENAME_PATTERNS)
    missing = [label for label in _CODENAME_LABELS if label not in by_label]
    if missing:
        raise RuntimeError(f"check_codename_leak.PATTERNS no longer has {missing}")
    return [(label, by_label[label]) for label in _CODENAME_LABELS]


PATTERNS = _codename_patterns() + COMMENT_PATTERNS


def scope_files(root: "Path | None" = None) -> list[Path]:
    """The ``.go`` files in scope under *root* (the repository by default), sorted."""
    root = REPO_ROOT if root is None else root
    base = root / SCOPE_DIR
    return sorted(
        p for p in base.rglob("*.go")
        if p.is_file() and "testdata" not in p.relative_to(base).parts
    )


def in_exemption_scope(rel: str) -> bool:
    """Whether this lint reads *rel*: ``scope_files``, nothing else."""
    return (REPO_ROOT / rel) in scope_files()


def go_comments(src: str) -> Iterator[tuple[int, str]]:
    """(line number, text) of every comment line in Go source *src*.

    A lexer of Go's string, rune and raw-string literals, so ``//`` inside a
    literal (a URL) is not a comment and a comment marker inside a comment
    is not a literal. A block comment yields one entry per line. The text
    keeps no ``//``, ``/*`` or ``*/`` and no leading ``*`` of a block line.
    """
    i, n, line = 0, len(src), 1
    while i < n:
        c = src[i]
        if c == "\n":
            line += 1
            i += 1
        elif c in "\"'":
            i += 1
            while i < n and src[i] != c and src[i] != "\n":
                i += 2 if src[i] == "\\" else 1
            i += 1
        elif c == "`":
            end = src.find("`", i + 1)
            end = n if end < 0 else end
            line += src.count("\n", i, end)
            i = end + 1
        elif src.startswith("//", i):
            end = src.find("\n", i)
            end = n if end < 0 else end
            yield line, src[i + 2:end]
            i = end
        elif src.startswith("/*", i):
            end = src.find("*/", i + 2)
            end = n if end < 0 else end
            for k, part in enumerate(src[i + 2:end].split("\n")):
                yield line + k, re.sub(r"^\s*\*(?!/)", "", part)
            line += src.count("\n", i, end)
            i = end + 2
        else:
            i += 1


def scan_text(src: str) -> list[tuple[int, str, str, str]]:
    """(line number, label, matched text, comment) for each marker in *src*."""
    hits = []
    for no, text in go_comments(src):
        stripped = text.strip()
        for label, pat in PATTERNS:
            m = pat.search(stripped)
            if m:
                hits.append((no, label, m.group(0), stripped))
    return hits


def main() -> int:
    ap = ToolArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ci", action="store_true", help="Exit 1 on findings.")
    args = ap.parse_args()

    try:
        exemptions = LintExemptions("tenant-api-comment-history", scope="full")
    except ExemptionFileError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    files = scope_files()
    if not files:
        print(f"ERROR: no .go file under {SCOPE_DIR}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    findings = []
    read: list[str] = []
    for path in files:
        rel = path.relative_to(REPO_ROOT).as_posix()
        read.append(rel)
        for no, label, match, text in scan_text(path.read_text(encoding="utf-8")):
            if exemptions.exempt(rel, text):
                continue
            findings.append((rel, no, label, match, text))

    stale = exemptions.unmatched(read)
    for rel, no, label, match, text in findings:
        print(f"{rel}:{no}: {label} {match!r}: {text}", file=sys.stderr)
    if findings:
        print(
            "\nA tenant-api comment states the contract and the invariant, not the\n"
            "delivery history. Rewrite it in the present tense and move which PR,\n"
            "cycle, phase or release did it to the commit body; keep a ticket number\n"
            "only where it explains an invariant. A legitimate finding takes an\n"
            f"entry in lint-exemptions.toml (lint = \"{LINT_NAME}\", path, match,\n"
            "reason; lint-policy.md §5).",
            file=sys.stderr,
        )
    if stale:
        print(stale_message(stale), file=sys.stderr)
    if findings or stale:
        return EXIT_VIOLATION if args.ci else EXIT_OK
    print(f"OK: no delivery history in the comments of {len(files)} tenant-api Go files")
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
