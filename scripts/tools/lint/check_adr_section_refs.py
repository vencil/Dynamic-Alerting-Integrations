#!/usr/bin/env python3
"""check_adr_section_refs.py — an ADR section reference must name a section that exists.

ADR-027 §9 item 8. Code, docs and config cite design decisions as
``ADR-NNN §<section>``. An ADR is rewritten or renumbered and the citation
keeps pointing at a section that is gone — or, worse, at a different section
that now carries the number. Nothing breaks, so nothing notices: the reader
is sent to the wrong rationale.

What is checked, in every git-tracked text file:

1. ``ADR-NNN §<section>`` — and the sections chained after it
   (``ADR-036 §2, §3``, ``ADR-027 §2 / §7``, also joined by an
   ideographic comma or a CJK conjunction) — must match a heading of that
   ADR (``docs/adr/NNN-*.md``, the Chinese and the English file together):
     - a number (``§7``, ``§2.3``) matches a heading numbered so
       (``### 7. …``);
     - a code (``§D3``) matches a heading that starts with it (``### D3 …``);
     - a name (``§Consequences``, or a Chinese heading's name) matches a heading whose
       text, its leading number, code and symbols removed, starts with the
       name — or the other way round, since a name written in running CJK
       text has no word boundary after it — or holds it (three characters or
       more: ``§fail-open`` for "gateway fail-open").
   ``ADR-NNN`` naming no ADR file is a finding too.

   Two more shapes are the same reference and are checked the same way:
     - a link: ``[ADR-020](../adr/020-tenant-federation.md) §Gateway`` —
       the link target between ``ADR-NNN`` and ``§`` is skipped — or the
       section as the link text: ``ADR-NNN [§section](../adr/NNN-….md)``;
     - a line break: ``ADR-NNN`` (or its link) ends a line and the next line,
       its comment prefix (``#``, ``//``, ``--``, ``*``, ``;``, ``>``)
       removed, opens with ``§<section>`` — a code comment or a paragraph
       wrapped there; sections chained after it on that next line are
       checked too. The finding is reported on the line with ``ADR-NNN``.
       (A markdown heading right after such a line, ``## §X``, reads as a
       continuation too; the repository has none.)
2. ``ADR-027`` followed by a section code of the withdrawn 2026-07 draft
   (``D2-B``, ``LD-6 P4b``, ``MED-8``, …) is a finding whatever follows: those
   codes name sections the rewritten ADR does not have. The same holds for
   ``ADR-024`` and the codes of its rollout and the draft it replaced
   (``OQ-6``, ``PR3b``, ``AC-7``, ``Phase 1``, ``Pass-3``, ``§3 Reef 1``).
   A section number carrying a letter (``§2b``) is one token: it names no
   heading unless a heading is numbered so.
3. What a reference names inside its section (#4293), the section being the
   one its last § names — in either language's file: a section named in one
   language stands for the section at the same place in the other file:
     - a quoted name right after it (``ADR-036 §2 "Go is the only writer"``, also in
       “…” or 「…」) must appear in that section — its heading or its text,
       markup and spaces ignored: a quote is a section's name or a phrase of
       it, and a renamed one is the stale reference. A quote opened at the
       end of a line and closed on the next (its comment prefix removed) is
       one quote;
     - an item number right after it (``ADR-027 §9 item 8``, or its Chinese form)
       must be one of the numbered list items at the start of a line in the
       section (its subsections included).

4. A part of an ADR cited in a form other than § — ``ADR-NNN Decision 9``,
   ``decisions 3, 4``, ``contract 6``, ``point 7``, ``item 8``, ``section 9``,
   ``Part 1``, their Chinese forms, ``#6`` (one or two digits; an issue
   number has more), ``Capability B`` — right after ``ADR-NNN`` (or
   its link), a line break between them included, is a finding: such a form
   is checked against nothing, so it goes stale unseen (#5054). Write the
   section instead: ``ADR-017 §9``; a numbered list item inside a section as
   ``ADR-004 §Contract item 4`` (or its Chinese form), which check 3
   verifies. Not yet a finding: ``step N`` (and its Chinese form), the
   rollout steps in ADR-036 §7's table.

The parsing is shared with ``dx/adr_refs.py`` (which moves and renames
references) in ``scripts/tools/_lib_adr_refs.py``.

Not checked: a section cited without its ADR (``§7`` alone, ``see §3
below``) — inside an ADR that is its own; elsewhere it cannot be resolved.
Nor a break inside a reference (``ADR-024 §`` with the section on the next
line, or a chain ``§3、`` continued there), a link whose text does not end
with ``ADR-NNN`` (``[ADR-024 X](…) §3``), or a link target holding a space,
a title or a ``)``; none of these is written in the repository today. A YAML
double-quoted string continued by a backslash at the end of the line is not
joined either: it occurs only in the generated ConfigMap copies of
the rule packs, whose source files are checked.

Scope: ``git ls-files`` text files, minus ``SKIP_PATHS`` (each with its
reason). Heading text is read outside fenced code blocks.

Usage:  python3 scripts/tools/lint/check_adr_section_refs.py [--ci] [--json]
Exit:   0 clean | 1 findings (with --ci) | 2 cannot run (no git, no docs/adr)

Lint class: (a) enumerated SOT — the headings of docs/adr/ are the set; a
reference outside it is the finding. No allowlist and no bypass tag: a stale
reference is fixed by pointing it at the section that holds the decision now.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION, Report  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_adr_refs import (  # noqa: E402,F401  (Heading, load_*: this lint's tests read them here)
    ADR_DIR,
    NON_SECTION_HINT,
    Heading,
    Section,
    inside_section,
    load_adrs,
    load_sections,
    non_section_forms,
    references,
    section_exists,
)

REPO_ROOT = Path(__file__).resolve().parents[3]

# Paths not scanned, each with its reason. Keep it short: a stale reference
# anywhere else is fixed, not exempted.
SKIP_PATHS: dict[str, str] = {
    "CHANGELOG.md": "released notes record what a release said at the time; they are not rewritten",
    "docs/CHANGELOG.md": "a symlink to CHANGELOG.md, for the docs site",
    "tests/lint/test_check_adr_section_refs.py": "this lint's own fixtures: references made up to fail",
    "tests/dx/test_adr_refs.py": "adr_refs.py's fixtures: references to the ADRs of a made-up repository",
    "tests/shared/test_dry_run_no_write.py": "the dry-run harness's adr_refs fixture: a made-up repository's ADRs",
}
SKIP_SUFFIXES = (".golden", ".png", ".jpg", ".svg", ".ico", ".gz", ".woff", ".woff2", ".pdf")

# ADR-027's withdrawn draft codes (the "舊引用對照" table the rewrite
# retired): after "ADR-027" with only separators between, a finding.
_OLD_027 = re.compile(
    r"ADR-027(?:'s)?[\s/:：·,，(（-]*"
    r"(D1|D2-A|D2-B|D4|G4|O1|L7|Phase-1|MED-7|MED-8|LD-6(?:\s?P\d+[a-z]?)?)(?![\w-])"
)

# ADR-024's retired codes: the rollout batches and acceptance items of the
# draft it replaced, none of them a section of the ADR as written now.
_OLD_024 = re.compile(
    r"ADR-024(?:'s)?[\s/:：·,，(（-]*"
    r"(OQ-\d+|PR-?\d+[a-z]?|AC-\d+|Phase\s?\d+|Pass-\d+|§\s?3\s+Reef(?:\s?\d+)?)(?![\w-])"
)


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    adr: str
    section: str
    reason: str


def scan_text(path: str, text: str, adrs: dict[str, list[Heading]],
              sections: dict[str, list[Section]] | None = None) -> list[Finding]:
    """Every finding in one file's text. Without sections, what a reference
    names inside its section is not checked."""
    out: list[Finding] = []
    lines = text.splitlines()
    for lineno, line in enumerate(lines, 1):
        for m in _OLD_027.finditer(line):
            out.append(Finding(path, lineno, "027", m.group(1),
                               "a section code of the withdrawn draft; cite the section that holds it now"))
        for m in _OLD_024.finditer(line):
            out.append(Finding(path, lineno, "024", m.group(1),
                               "a code of the rollout or the replaced draft; cite the section that holds it now"))
        next_line = lines[lineno] if lineno < len(lines) else None
        for ref in references(line, next_line):
            headings = adrs.get(ref.adr)
            missing = False
            for tok in ref.sections:
                if headings is None:
                    out.append(Finding(path, lineno, ref.adr, tok, "no such ADR under docs/adr/"))
                    missing = True
                elif not section_exists(headings, tok):
                    out.append(Finding(path, lineno, ref.adr, tok, "no heading of the ADR has this number or name"))
                    missing = True
            if not missing and sections is not None:
                why = inside_section(sections.get(ref.adr, []), ref)
                if why:
                    out.append(Finding(path, lineno, ref.adr, ref.sections[-1], why))
    for lineno, adr, form in non_section_forms(text):
        out.append(Finding(path, lineno, adr, form, f"not a § reference; {NON_SECTION_HINT}"))
    out.sort(key=lambda f: f.line)
    return out


def tracked_files(root: Path) -> list[str]:
    res = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, timeout=60, check=True)
    return [p for p in res.stdout.decode("utf-8").split("\0") if p]


def find_findings(root: Path | None = None) -> list[Finding]:
    base = root if root is not None else REPO_ROOT
    files = tracked_files(base)
    adrs = load_adrs(base, set(files))
    sections = load_sections(base, set(files))
    if not adrs:
        raise FileNotFoundError(f"no tracked ADR under {base / ADR_DIR}")
    out: list[Finding] = []
    for rel in files:
        if rel in SKIP_PATHS or rel.endswith(SKIP_SUFFIXES):
            continue
        try:
            text = (base / rel).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue  # binary, or a submodule / link git tracks
        if "ADR-" not in text:
            continue
        out.extend(scan_text(rel, text, adrs, sections))
    return out


def main() -> int:
    ap = ToolArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ci", action="store_true", help="exit 1 on findings")
    ap.add_argument("--json", action="store_true", help="print findings as JSON")
    args = ap.parse_args()
    try:
        findings = find_findings()
    except (OSError, subprocess.SubprocessError) as e:
        print(f"check_adr_section_refs: cannot run: {e}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    status = EXIT_VIOLATION if findings and args.ci else EXIT_OK
    if args.json:
        return Report([asdict(f) for f in findings], status)  # run() encodes it
    if not findings:
        print("OK every ADR section reference names a section that exists.")
    else:
        print(f"❌ {len(findings)} ADR section reference(s) name no section of the ADR (ADR-027 §9 item 8):")
        for f in findings:
            print(f"  {f.path}:{f.line}: ADR-{f.adr} {f.section} — {f.reason}")
    return status


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
