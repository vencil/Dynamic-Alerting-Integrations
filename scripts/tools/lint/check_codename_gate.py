#!/usr/bin/env python3
"""check_codename_gate.py — Layer 2 glossary-driven codename gate (#469).

Layer 1 (``check_codename_leak.py``, #462/#468) hard-codes a catalog of known
codename regexes. That list is inherently *lagging*: every new codename family
coined in v2.9.0+ leaks silently until a human notices and adds a regex —
whack-a-mole. This is the *self-healing* Layer 2.

The SSOT moves into ``docs/glossary.md`` ("## 內部代號 — 禁止用於對外文件" /
"## Explicitly Internal — Do Not Use in Customer Docs"). Registering a new
codename family is one table row there — no code change. The glossary-PR diff
becomes the human gatekeeping moment.

Two complementary detectors run over the same customer-facing scope as Layer 1:

  1. Internal-pattern scan (the TEETH, deterministic, zero-FP): every codename
     template registered in the glossary is compiled to a regex and matched
     directly. A hit is a confirmed leak → counted as a hard violation.
     This is the maintainable successor to Layer 1's hard-coded PATTERNS.

  2. Shape scan (the DISCOVERY, soak/FP-prone): broad regexes catch anything
     that merely *looks like* a codename (hyphen-tags, two-word capitalised
     phrases, Phase/version suffixes). Each shape token is then classified:
       - matches an Internal template   → already counted in (1)
       - listed in glossary Approved     → OK (pass)
       - matches a built-in safe pattern → OK (ADR-NNN, CVE-, SHA-, UTF-, …)
       - otherwise                       → UNREGISTERED → "register first"

Glossary registries are parsed straight from ``docs/glossary.md``:
  - Approved  = every ``**Term**`` entry in the alphabetical dictionary
                (+ parenthetical abbreviations), case-insensitive.
  - Internal  = the codename templates in the Internal section's table.

The portal (#4402) is read the way Layer 1 reads it, through the same
functions: only the files its production bundle ships (esbuild's metafile
inputs), and in them only the text a user can see — a source's string
literals, template text and JSX text (TypeScript parser), a JSON data file's
strings. Comments and front matter are not read. Each line of such a piece
of text is one line for the detectors below.

Template syntax (readers can ignore; the lint compiles it):
  ``{N}`` → a run of digits      ``{X}``  → a single ASCII letter
  ``{x}`` → a single lowercase   ``{AE}`` → a single uppercase A–E
All other characters are literal.

Rollout (per #469 step 3): ship as a non-blocking warn-mode manual hook first
(``stages: [manual]``, no ``--strict``), soak 1–2 weeks to seed the glossary
and measure the unregistered-token rate, then promote to ``--strict`` + auto
stage once that rate is low.

Usage:
    # Full report (default scope, full-file scan — the soak/measurement mode)
    python3 scripts/tools/lint/check_codename_gate.py

    # CI gate: exit 1 on confirmed internal leaks only (unregistered = warn)
    python3 scripts/tools/lint/check_codename_gate.py --ci

    # CI gate, fully promoted: unregistered tokens also fail
    python3 scripts/tools/lint/check_codename_gate.py --ci --strict

    # Wider exploratory scope (also the other files under helm/, tests/)
    python3 scripts/tools/lint/check_codename_gate.py --scope full

Exemptions (lint-policy.md §5): a legitimate finding is excused by an entry in
lint-exemptions.toml with ``lint = "codename-gate"``, the file's path, and a
``match`` that is a substring of the reported line (the whole line, as read:
for portal files the visible text, for da-tools the help text). The scan reads
every file whole, so an entry for a scanned file that excuses nothing is stale
and fails the run. Entries cover internal-pattern leaks only: an unregistered
shape token is answered by registering it in the glossary, and the hook's
``--ci`` run (no ``--strict``) skips discovery, so an entry written for one
would read as stale there.

Exit codes:
    0  no hard violations
    1  hard violation(s) found (with --ci): internal leak, or — with --strict —
       any unregistered shape token; or a stale exemption
    2  lint-exemptions.toml unreadable or invalid; glossary registries empty —
       glossary.md missing or section renamed;
       or the portal could not be read (its bundle's inputs could not be
       listed, or a shipped file could not be parsed)
"""
from __future__ import annotations

import argparse
import functools
import os
import re
import sys
from pathlib import Path

# Make stdout tolerate non-ASCII on Windows shells (cp950, cp1252).
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))  # Repo subdir layout
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lint_exemptions import ExemptionFileError, LintExemptions, stale_message  # noqa: E402

# Reuse Layer 1's scope + hygiene infrastructure verbatim so the two gates can
# never drift apart on *which* files count as customer-facing.
from check_codename_leak import (  # noqa: E402
    DEFAULT_SCAN_PATHS,
    FULL_SCAN_PATHS,
    ScopeUnavailable,
    _is_code_comment,
    extract_visible_text,
    help_lines,
    is_help_file,
    is_portal_file,
    iter_files,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
GLOSSARY_PATH = REPO_ROOT / "docs" / "glossary.md"
# Both glossary editions legitimately enumerate the codenames (they ARE the
# catalog) — never scan them for leaks.
GLOSSARY_SELF = {
    (REPO_ROOT / "docs" / "glossary.md").resolve(),
    (REPO_ROOT / "docs" / "glossary.en.md").resolve(),
}

# Heading text (ZH) that opens the Internal-codename table. Matched on the
# CJK title; the EN edition (glossary.en.md) is the bilingual mirror and is not
# parsed — glossary.md is the SSOT (S#101 ZH-primary policy).
INTERNAL_SECTION_RE = re.compile(r"^##\s+內部代號")

# Leading determiners/articles that, as the FIRST word of a two-word-cap shape
# token, mark it as sentence prose ("The Migration", "An Operator"), not a
# codename. Deterministic stopword skip — NOT statistical NLP (#469 explicitly
# rejects non-deterministic corpus/TF-IDF approaches). Single-char "A" never
# matches the shape (needs a lowercase tail), so it is not listed.
_LEADING_DETERMINERS = frozenset({
    "the", "an", "this", "that", "these", "those",
    "its", "our", "your", "their", "his", "her",
})

# ── Shape detectors (broad on purpose; see #469) ──────────────────────────
# These find tokens that merely *look like* a codename. Classification happens
# afterwards against the glossary registries.
SHAPE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    # Hyphen-tag: TRK-301, ADR-024, DEC-B, B-1, CVE-2024-1234, K8s-Master, …
    ("hyphen-tag", re.compile(r"(?<![A-Za-z0-9])[A-Z][A-Za-z]{0,4}-[A-Za-z0-9]+\b")),
    # Two-word capitalised: Migration Toolkit, Tenant Manager, Track A, …
    ("two-word-cap", re.compile(r"\b[A-Z][a-z]+\s+[A-Z]+[a-z0-9]*\b")),
    # NOTE: a generic "Phase <token>" shape is intentionally NOT a discovery
    # detector. Layer 1 established that "Phase 1 / Phase A" is legitimate
    # playbook prose (hundreds of FPs); only the dotted internal form
    # "Phase .a/.b/.c" is a codename, caught directly by the `Phase .{x}`
    # Internal template — not via shape discovery.
    # Version-suffix codename: v2.8.0-final / v2.0.0-preview …
    ("version-suffix", re.compile(r"\bv\d+\.\d+\.\d+-[A-Za-z0-9]+\b")),
]

# Token-level safe patterns: a shape match that is a well-known public
# identifier, not a codename. Token-level (not whole-line) so a real codename
# sharing a line with "SHA-256" is still caught.
SAFE_TOKEN_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"^ADR-\d+$"),          # public ADR refs (docs/adr/ is published)
    re.compile(r"^TRK-\d+$"),          # public tracking namespace (ADR-019); cited openly in ADRs
    re.compile(r"^CVE-\d", re.I),
    re.compile(r"^CWE-\d", re.I),
    re.compile(r"^GHSA-", re.I),
    re.compile(r"^RFC-?\d", re.I),
    re.compile(r"^ISO-?\d", re.I),
    re.compile(r"^SHA-(1|256|512)$", re.I),
    re.compile(r"^MD-?5$", re.I),
    re.compile(r"^UTF-(8|16|32)$", re.I),
    re.compile(r"^TLS-", re.I),
    re.compile(r"^HTTP", re.I),
    re.compile(r"^X-[A-Za-z0-9-]+$"),  # HTTP header fragments (X-Forwarded, X-Request, X-B3, X-Amzn…)
    re.compile(r"^v\d+\.\d+\.\d+$"),   # plain semver (no codename suffix)
]

SKIP_EXT = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".pdf", ".zip"}


# ── Template compiler ─────────────────────────────────────────────────────
_TEMPLATE_TOKEN_RE = re.compile(r"(\{N\}|\{X\}|\{x\}|\{AE\})")
_TEMPLATE_MAP = {
    "{N}": r"\d+",
    "{X}": r"[A-Za-z]",
    "{x}": r"[a-z]",
    "{AE}": r"[A-E]",
}


def compile_template(template: str) -> re.Pattern[str]:
    """Compile a glossary codename template (e.g. ``TRK-{N}``) to a regex.

    Placeholders map per ``_TEMPLATE_MAP``; every other character is literal.
    Anchored on both ends with a left look-behind (so ``AB-1`` does not match
    ``{AE}-{N}``) and a trailing ``\\b``.
    """
    parts = _TEMPLATE_TOKEN_RE.split(template)
    body = "".join(_TEMPLATE_MAP.get(p, re.escape(p)) for p in parts if p)
    return re.compile(r"(?<![A-Za-z0-9])" + body + r"\b")


# ── Glossary parsing ──────────────────────────────────────────────────────
def load_glossary(path: Path = GLOSSARY_PATH, internal_section_re=INTERNAL_SECTION_RE):
    """Parse glossary.md → (approved_terms:set[str], internal:list[(tmpl,regex)]).

    approved_terms are lower-cased. internal templates come from the Internal
    section's markdown table (first column, backtick-wrapped). ``path`` defaults
    to the ZH SSOT; ``internal_section_re`` lets callers (e.g. the ZH↔EN parity
    test) point the parser at the EN edition's heading.
    """
    approved: set[str] = set()
    internal: list[tuple[str, re.Pattern[str]]] = []
    if not path.exists():
        return approved, internal

    content = path.read_text(encoding="utf-8", errors="replace")
    lines = content.splitlines()

    # Approved: every **Term** bold entry + parentheticals.
    term_re = re.compile(r"^\*\*(.+?)\*\*")
    for line in lines:
        m = term_re.match(line)
        if not m:
            continue
        raw = m.group(1).strip()
        approved.add(raw.lower())
        # ZH terms use FULLWIDTH parens （）; English terms use ASCII (). Handle
        # both so e.g. "Tenant Manager（租戶管理介面）" registers the clean
        # "tenant manager" token, not just the paren-suffixed string.
        paren = re.search(r"[(（]([^)）]+)[)）]", raw)
        if paren:
            approved.add(paren.group(1).strip().lower())
        main = re.sub(r"\s*[(（][^)）]*[)）]\s*", "", raw).strip()
        if main:
            approved.add(main.lower())

    # Internal: scan rows of the Internal-section table; the first backtick
    # span on each table row is the codename template.
    in_section = False
    cell_re = re.compile(r"`([^`]+)`")
    for line in lines:
        if line.startswith("## "):
            in_section = bool(internal_section_re.match(line))
            continue
        if not in_section:
            continue
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        # Skip the header row and the |---|---| separator.
        if set(stripped) <= set("|-: "):
            continue
        if "代號模式" in stripped or "Codename pattern" in stripped:
            continue
        first_cell = stripped.split("|")[1] if "|" in stripped else ""
        cm = cell_re.search(first_cell)
        if cm:
            tmpl = cm.group(1).strip()
            internal.append((tmpl, compile_template(tmpl)))

    return approved, internal


# ── Classification ────────────────────────────────────────────────────────
def _is_safe_token(token: str) -> bool:
    return any(p.match(token) for p in SAFE_TOKEN_PATTERNS)


def _approved_match(token: str, approved: set[str]) -> bool:
    """Case-insensitive approved-set lookup with a simple English plural fold.

    The glossary registers singular product terms ("Rule Pack", "Recording
    Rule"); docs use the plural just as often ("Rule Packs"). Folding a single
    trailing 's' lets the plural match without a second glossary row and keeps
    the warn-mode soak signal from drowning in trivial plural variants.
    """
    low = token.lower()
    if low in approved:
        return True
    if low.endswith("s") and low[:-1] in approved:
        return True
    return False


def scan_line(
    line: str,
    internal: list[tuple[str, re.Pattern[str]]],
    approved: set[str],
    discover: bool = True,
) -> tuple[list[tuple[str, str]], list[str]]:
    """Return (internal_hits, unregistered_tokens) for one line.

    internal_hits: list of (template, matched_text) — confirmed leaks.
    unregistered_tokens: shape tokens that are neither internal, approved, nor
    a built-in safe identifier — candidates that should be registered.

    ``discover=False`` skips the broad shape scan entirely and returns
    unregistered=[]. The shape scan is the expensive part; in ``--ci`` without
    ``--strict`` the hard-fail decision depends ONLY on internal_hits, so the
    discovery work is pure waste on the commit path (DX: keeps the auto-stage
    blocking hook fast). The internal-pattern scan — the teeth — always runs.
    """
    internal_hits: list[tuple[str, str]] = []
    internal_spans: list[str] = []
    for tmpl, rx in internal:
        for m in rx.finditer(line):
            internal_hits.append((tmpl, m.group(0)))
            internal_spans.append(m.group(0))

    if not discover:
        return internal_hits, []

    internal_span_set = set(internal_spans)
    unregistered: list[str] = []
    for label, rx in SHAPE_PATTERNS:
        for m in rx.finditer(line):
            token = m.group(0).strip()
            # Exact-match de-dup only: a shape token equal to an internal hit
            # is already reported as a leak, don't double-count it. Do NOT use
            # substring containment here — that wrongly suppresses a distinct
            # adjacent token (e.g. internal `DEC-B` hiding shape `DEC-Beta`),
            # which is exactly the family-extension case discovery must surface.
            if token in internal_span_set:
                continue
            if label == "two-word-cap":
                words = token.split(" ", 1)
                # Drop tokens led by a determiner ("The Migration") — sentence
                # prose, not a codename. Deterministic, not NLP.
                if words[0].lower() in _LEADING_DETERMINERS:
                    continue
                # Drop "<Word> <single-letter>" enumeration labels (Tier A,
                # Option B, Path A) — doc structure, not codenames. Registered
                # single-letter codenames (Track A) are unaffected: the
                # internal-pattern scan catches them before this point. Tradeoff:
                # a brand-new, not-yet-registered single-letter codename family
                # is invisible to *discovery* until registered — acceptable for
                # this warn-mode layer (the hard teeth are the internal scan).
                if len(words) == 2 and len(words[1]) == 1 and words[1].isalpha():
                    continue
            if _approved_match(token, approved):
                continue
            if _is_safe_token(token):
                continue
            unregistered.append(token)
    return internal_hits, unregistered


def portal_lines(nodes: list[tuple]) -> list[tuple[int, str]]:
    """``(line, text)`` for each line of each visible-text node (a literal,
    a JSX text, a JSON string), at its line in the file."""
    out: list[tuple[int, str]] = []
    for node in nodes:
        start, _end, text = node[:3]
        for offset, seg in enumerate(text.split("\n")):
            out.append((start + offset, seg.rstrip("\r")))
    return out


def gate_files(scan_paths: list[str]) -> list[Path]:
    """The files this gate reads under *scan_paths*: Layer 1's, less binary
    files and the glossary editions (they legitimately list codenames).
    Raises :class:`ScopeUnavailable` as :func:`iter_files` does."""
    return [fp for fp in iter_files(scan_paths)
            if fp.suffix.lower() not in SKIP_EXT and fp.resolve() not in GLOSSARY_SELF]


@functools.cache
def _exemption_scope() -> frozenset[str]:
    return frozenset(fp.relative_to(REPO_ROOT).as_posix()
                     for fp in gate_files(FULL_SCAN_PATHS))


def in_exemption_scope(rel: str) -> bool:
    """True when *rel* is a file this gate reads in its widest scope
    (``--scope full``): an entry anywhere else can never cover a finding
    (``check_lint_exemptions.py`` refuses it). Raises
    :class:`ScopeUnavailable` when that scope cannot be listed."""
    return rel in _exemption_scope()


def main() -> int:
    parser = ToolArgumentParser(
        description=__doc__.strip().splitlines()[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--ci", action="store_true", help="Exit non-zero on hard violations")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Promote unregistered shape tokens from warning to hard violation",
    )
    parser.add_argument(
        "--scope",
        choices=["default", "full"],
        default="default",
        help="default: Layer 1's scope. full: also the other files under helm/ and tests/.",
    )
    parser.add_argument("--verbose", action="store_true", help="List every finding's file:line")
    args = parser.parse_args()

    try:
        exemptions = LintExemptions("codename-gate", scope="full")
    except ExemptionFileError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    approved, internal = load_glossary()
    if not internal:
        print(
            "ERROR: no internal codename templates parsed from docs/glossary.md.\n"
            "  Expected a '## 內部代號 — 禁止用於對外文件' section with a template table.",
            file=sys.stderr,
        )
        return EXIT_CALLER_ERROR

    scan_paths = FULL_SCAN_PATHS if args.scope == "full" else DEFAULT_SCAN_PATHS
    try:
        files = gate_files(scan_paths)
        # The shipped portal files, read through Layer 1's parser: only the
        # text a user sees (#4402). Line by line, every comment would count.
        # A YAML scalar folded over two lines is judged with this glossary's
        # templates, not Layer 1's PATTERNS: a name only the glossary knows,
        # split by the fold, is in no single line (#4880).
        portal_text = extract_visible_text(
            [fp for fp in files if is_portal_file(fp)],
            scan=lambda text: set(scan_line(text, internal, approved, discover=False)[0]))
    except ScopeUnavailable as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    # Fast path: in --ci without --strict, only internal-pattern leaks gate, so
    # skip the expensive shape-discovery scan (DX — keeps the auto-stage hook
    # fast on the commit path). Discovery still runs in warn/report mode and
    # under --strict (where unregistered tokens DO gate).
    discover = args.strict or not args.ci

    internal_findings: list[tuple[str, int, str, str, str]] = []
    unregistered_counts: dict[str, int] = {}
    unregistered_findings: list[tuple[str, int, str, str]] = []
    exempted: list[tuple[str, int, str, str]] = []
    read_whole: set[str] = set()

    for fp in files:
        rel = fp.relative_to(REPO_ROOT).as_posix()
        if is_portal_file(fp):
            lines = portal_lines(portal_text.get(fp, []))
        elif is_help_file(fp):
            # The shipped da-tools tools: their help text only, as Layer 1
            # reads it (a comment or another docstring is not help).
            try:
                lines = help_lines(fp)
            except ScopeUnavailable as e:
                print(f"ERROR: {e}", file=sys.stderr)
                return EXIT_CALLER_ERROR
        else:
            try:
                text = fp.read_text(encoding="utf-8")
            except (UnicodeDecodeError, PermissionError):
                continue
            suffix = fp.suffix.lower()
            lines = [(i, line) for i, line in enumerate(text.splitlines(), 1)
                     if not _is_code_comment(line, suffix)]
        read_whole.add(rel)
        for i, line in lines:
            hits, unreg = scan_line(line, internal, approved, discover=discover)
            for tmpl, match in hits:
                ex = exemptions.exempt(rel, line)
                if ex:
                    exempted.append((rel, i, match, ex.reason))
                else:
                    internal_findings.append((rel, i, tmpl, match, line.rstrip()[:120]))
            for token in unreg:
                unregistered_counts[token] = unregistered_counts.get(token, 0) + 1
                unregistered_findings.append((rel, i, token, line.rstrip()[:120]))
    stale = exemptions.unmatched(read_whole)

    # ── Report ────────────────────────────────────────────────────────────
    print("=" * 68)
    print("CODENAME GATE (Layer 2, glossary-driven) — #469")
    print("=" * 68)
    print(f"Scanned files:          {len(files)} (scope={args.scope})")
    print(f"Glossary approved terms: {len(approved)}")
    print(f"Glossary internal tmpls: {len(internal)}")
    print(f"Internal leaks:          {len(internal_findings)}  (hard)")
    if discover:
        print(
            f"Unregistered tokens:     {len(unregistered_findings)} hits / "
            f"{len(unregistered_counts)} distinct  "
            f"({'hard' if args.strict else 'warn'})"
        )
    else:
        print("Unregistered tokens:     (discovery skipped — --ci fast path; run without --ci for the soak report)")
    print()

    if internal_findings:
        print("INTERNAL CODENAME LEAKS (registered as off-limits in glossary):")
        for rel, line_no, tmpl, match, snippet in internal_findings:
            print(f"  ✗ {rel}:{line_no}: '{match}' matches [{tmpl}] — {snippet}")
        print()

    if unregistered_counts:
        print(f"UNREGISTERED SHAPE TOKENS (top 30 of {len(unregistered_counts)} distinct):")
        for token, count in sorted(unregistered_counts.items(), key=lambda x: -x[1])[:30]:
            print(f"  ? `{token}` — {count} hit(s)")
        if args.verbose:
            print("  --- detail ---")
            for rel, line_no, token, snippet in unregistered_findings:
                print(f"      {rel}:{line_no}: `{token}` — {snippet}")
        print(
            "\n  Each token must be registered in docs/glossary.md:\n"
            "    customer-facing term → add a **Term** entry in the A–Z dictionary;\n"
            "    internal codename    → add a row to the '## 內部代號' table."
        )
        print()

    if exempted:
        print(f"EXEMPTED via lint-exemptions.toml ({len(exempted)}):")
        for rel, line_no, match, reason in exempted:
            print(f"  - {rel}:{line_no}: '{match}' — {reason}")
        print()

    if stale:
        print(stale_message(stale))
        print()

    hard = len(internal_findings) + (len(unregistered_findings) if args.strict else 0)

    if hard == 0 and not stale:
        print("OK no codename-gate violations.")
        return EXIT_OK

    if hard:
        print(
            f"FAIL {hard} hard violation(s).\n"
            "  Internal codenames belong in CHANGELOG.md / docs/internal/** only.\n"
            "  Register new proper nouns in docs/glossary.md (see section header).\n"
            "  Intentional? add an entry to lint-exemptions.toml:\n"
            '    [[exemption]]\n    lint = "codename-gate"\n    path = "<file>"\n'
            '    match = "<text from the reported line, unique in the file>"\n'
            '    reason = "<why this is legitimate>"\n'
            "  See docs/internal/lint-policy.md §5."
        )
    else:
        print("FAIL stale exemption(s) in lint-exemptions.toml (see above).")
    return EXIT_VIOLATION if args.ci else EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
