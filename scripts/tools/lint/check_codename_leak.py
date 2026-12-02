#!/usr/bin/env python3
"""check_codename_leak.py — Block internal codenames from leaking to user-facing files.

Scans for internal planning artifacts (Phase .a / Track A / TD-030 / S#101 /
PR-2d / B-4 / C-12 / Wave 3 / HA-11) in user-facing surfaces. These markers
are useful in CHANGELOG / docs/internal/** for AI agents and maintainers, but
confuse external readers who have no access to the planning context.

Scoped to T0 (public README) and T3 (component README + CLI --help) by
default. CHANGELOG.md and docs/internal/** are intentionally allowed.

Lint class: (b) per docs/internal/lint-policy.md (negative pattern + false-
positive escape allowlist). Default scan scope: **diff-only** — only lines
ADDED in the current PR's diff are checked, so engineer A's prior legitimate
use doesn't get re-flagged when engineer B touches the same file. Override
with --full-scan for occasional manual full-file audit.

Usage:
    # Diff-only (default; CI sets LINT_DIFF_BASE)
    python3 scripts/tools/lint/check_codename_leak.py [--ci]

    # Manual full-file scan (e.g., for periodic audit)
    python3 scripts/tools/lint/check_codename_leak.py --full-scan [--ci]

    # Wider exploratory scope (T1 + T2 docs)
    python3 scripts/tools/lint/check_codename_leak.py --scope full

Bypass (per lint-policy.md §4): if a finding is intentional, add to PR body:
    bypass-lint: codename-leak
    reason: <≥30 words explaining why this is legitimate>
CI passes ${{ github.event.pull_request.body }} via $PR_BODY env var or
--pr-body-file <path>; matched bypass turns hard-fail into warning + exit 0.

Portal (#4369, #4402): under ``tools/portal`` only the files the production
bundle ships are scanned, as esbuild's metafile lists them
(``node tools/portal/build.mjs --inputs``, through ``_lib_portal_bundle``):
the sources the entries import and the JSON data files they import. A
README, a CLAUDE.md or a source nothing imports is not shipped and not
scanned. When the inputs cannot be listed (no node, esbuild missing, a build
that fails, no portal file among them) there is no scope: exit 2.

None of these files is read line by line. A ``.js`` / ``.jsx`` / ``.ts`` /
``.tsx`` file is parsed with the TypeScript compiler from the portal's own ``node_modules`` (the lockfile's
version), after the same front-matter strip the build applies
(``stripFrontmatter`` imported from ``tools/portal/esbuild-shared.mjs``), and
only text a reader can see is checked: string literals, template literal
text (with or without substitutions), JSX text and JSX attribute strings.
Comments (``//``, ``/* */``, JSDoc) and the front matter never reach the
patterns: the production bundle is minified and drops them. In diff mode a
literal counts when any of its lines is an added line (a template with
substitutions counts as one literal, from its opening to its closing
backtick); a hit is reported at the line of the literal it sits on. So a
multi-line template or JSX text is checked whole: editing one of its lines
reports an old codename on another line of the same literal too. That is by
design (one literal is one piece of UI text), not a false positive.

A shipped ``.json`` file is checked string by string: every JSON string
token, object keys included, since the portal renders keys as well as values
(``Object.keys`` / ``Object.entries`` over the data files); numbers, booleans
and the structure are not text. A file of another type in the bundle has no
reader here: exit 2 until one is added.

Out of scope, by construction: the patterns match a literal's source text,
not its decoded value, so an escaped codename (``"PR-\\u0031"``, a JSX
entity) or one assembled from parts (concatenation, a variable) is not
caught. Those are deliberate evasion, which a static scan cannot stop.

The parse runs in node, located and judged through ``_lib_engine``
(``("node", "visible-text")``). It runs only when a portal source is in the
scan; then no node, no typescript under ``tools/portal/node_modules`` (run
``make portal-deps``) or another version than the lockfile's, or a node run
that does not return one result per file, or a file typescript cannot
parse, is no verdict: exit 2, with or without ``--ci``.

The pre-commit hooks' ``files:`` regex (this hook's and
``codename-gate-check``'s) mirrors DEFAULT_SCAN_PATHS, with the portal's
shipped files in place of the portal tree; the parity is held by
tests/lint/test_check_codename_leak_portal.py.

Exit codes:
    0  no leaks (or bypass matched with audit-trail warning)
    1  leaks found (with --ci)
    2  diff base ref missing (fix the CI workflow's fetch-depth or base ref),
       or the portal could not be read: the bundle's inputs could not be
       listed, or a shipped file could not be parsed (node / esbuild /
       typescript missing)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

# Make stdout tolerate non-ASCII on Windows shells (cp950, cp1252).
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

# Helpers from this lint family
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))  # Repo subdir layout
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
import _lib_engine  # noqa: E402
import _lib_portal_bundle  # noqa: E402
from _lint_helpers import (  # noqa: E402
    DiffBaseMissingError,
    get_diff_added_lines,
    parse_bypass_tag,
    resolve_diff_base_labeled,
)

REPO_ROOT = Path(__file__).resolve().parents[3]

# T0 + T3 surfaces. Internal docs (docs/internal/**, CHANGELOG.md) intentionally
# excluded — codenames are legitimate there. Expand the list as cleanup batches
# move to new tiers.
DEFAULT_SCAN_PATHS = [
    # T0 — public README
    "README.md",
    "README.en.md",
    # T3 — component README + entrypoint help text
    "components/da-tools/README.md",
    "components/da-portal/README.md",
    "components/threshold-exporter/README.md",
    "components/tenant-api/README.md",
    "components/da-tools/app/entrypoint.py",
    # T1 — end-user docs (v2.8.0 #462: expanded into default scope after
    # observed customer-facing leakage in benchmarks.md / cli-reference / etc).
    # docs/internal/** intentionally excluded — codenames are legitimate there.
    # Single-file entries are listed in both `.md` and `.en.md` forms to ensure
    # both language editions are covered (directory entries cover both via
    # rglob, but single-file entries do not).
    "docs/getting-started",
    "docs/migration-guide.md",
    "docs/migration-guide.en.md",
    "docs/migration-engine.md",
    "docs/migration-engine.en.md",
    "docs/migration-toolkit-installation.md",
    "docs/migration-toolkit-installation.en.md",
    "docs/integration",
    "docs/scenarios",
    "docs/troubleshooting.md",
    "docs/troubleshooting.en.md",
    "docs/cheat-sheet.md",
    "docs/cheat-sheet.en.md",
    "docs/cli-reference.md",
    "docs/cli-reference.en.md",
    "docs/architecture-and-design.md",
    "docs/architecture-and-design.en.md",
    "docs/glossary.md",
    "docs/glossary.en.md",
    "docs/governance-security.md",
    "docs/governance-security.en.md",
    "docs/custom-rule-governance.md",
    "docs/custom-rule-governance.en.md",
    "docs/benchmarks.md",
    "docs/benchmarks.en.md",
    "docs/api",
    "docs/design",
    "docs/adr",
    "docs/shadow-monitoring-sop.md",
    "docs/shadow-monitoring-sop.en.md",
    "docs/vcs-integration-guide.md",
    "docs/grafana-dashboards.md",
    "docs/grafana-dashboards.en.md",
    "docs/interactive-tools.md",
    "docs/interactive-tools.en.md",
    "rule-packs/README.md",
    # T0 — the portal's own UI text (#4369, #4402). Not walked: the files the
    # production bundle ships stand in for the tree (_lib_portal_bundle), and
    # they are parsed, so only literals, JSX text and JSON strings are
    # checked. Its README / CLAUDE.md are developer docs and do not ship.
    "tools/portal",
]

# Wider set used by --scope full. Adds helm/ + tests/ where some internal
# fixtures + lint self-tests legitimately reference codenames. Reserved for
# manual periodic audit, not CI default.
FULL_SCAN_PATHS = DEFAULT_SCAN_PATHS + [
    "helm",
    "tests",
]

# Codename patterns. Each has a regex + a short label for the violation
# message. Word boundaries are tightened where false positives are common.
PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    # Dot-prefixed lowercase ("Phase .a / .b / .c") is unambiguously the
    # internal sprint codename for this project. The plain "Phase A" form is
    # NOT flagged because user-facing playbooks legitimately structure work
    # as "Phase A: Triage / Phase B: Convert"; the internal-codename-paired
    # use ("Phase B Track A") is caught via Track instead.
    ("Phase .a/.b/.c letter", re.compile(r"\bPhase\s+\.[a-e]\b")),
    # Note: "Phase 2 / Phase 3" digit form intentionally NOT added — too many
    # FPs from legitimate prose ("Phase 1: Mtime Guard" as algorithm step,
    # "Phase 0-2 scoring" in journey-density metric, etc). The B-1 Phase 2
    # anti-pattern is already caught via the B-1 letter-prefix id below; we
    # rely on that to gate the entire phrase rather than the suffix alone.
    ("Track A/B/C letter", re.compile(r"\bTrack\s+[A-E]\b")),
    ("Wave N", re.compile(r"\bWave\s+\d+\b")),
    ("TD-NNN ticket", re.compile(r"\bTD-\d{2,}\b")),
    ("S#NN sprint id", re.compile(r"\bS#\d+\b")),
    ("HA-NN sprint id", re.compile(r"\bHA-\d+\b")),
    # Letter-prefixed planning ids: B-4, C-12, etc. Restrict to capital A-E
    # followed by 1-3 digits so ISO codes like UTF-8 don't match. Excludes
    # things at start-of-word so "ABC-12" doesn't match.
    ("Letter-prefix planning id", re.compile(r"(?<![A-Za-z0-9])[A-E]-\d{1,3}\b")),
    ("PR-N internal id", re.compile(r"\bPR-\d+[a-z]?\b")),
    # Decision-tag codenames: DEC-B, DEC-F, etc. Used in v2.8.0/v2.9.0
    # closure threads to label cross-cutting maintainer decisions. Customer
    # docs should name the decision outcome, not the internal tag.
    ("DEC-X decision tag", re.compile(r"\bDEC-[A-Z]\b")),
    # Release-suffix codenames: "v2.7.0-final", "v2.8.0-rc1",
    # "v2.0.0-preview.4", etc. The public release is just "v2.7.0" — the
    # "-final" / "-rc" / "-preview" suffix is an internal staging marker
    # (which of the many candidate builds actually became the tag).
    # `preview\d*` covers "preview", "preview2", "preview.4" (the trailing
    # `.4` lies past the word boundary so the match stops at `preview` —
    # fine for line-level leak detection). Customer docs reference plain
    # semver.
    (
        "version -final/-rc/-preview suffix",
        re.compile(
            r"\bv\d+\.\d+\.\d+-(?:final|alpha|beta|rc\d*|preview\d*)\b"
        ),
    ),
    # Note: R0/R1/R2 release-train ids intentionally NOT added. The pattern
    # \bR[0-3]\b has too many false positives (CPU registers, region tier
    # labels, etc.) and the only actual leakage observed is in internal docs.
    # If customer-facing leakage emerges, add a more contextual pattern like
    # \brelease\s+R[0-3]\b instead of the bare token.
]

# Substrings that look like a hit but are legitimate. Lines containing any of
# these are skipped entirely.
ALLOW_LINE_SUBSTRINGS = (
    "SHA-256",
    "SHA-1",
    "SHA-512",
    "MD-5",
    "RFC-",
    "ISO-",
    "UTF-8",
    "UTF-16",
    "HTTP/",
    "TLS-",
    "CVE-",
    "CWE-",
    "GHSA-",
)

SKIP_FILE_NAMES = {".DS_Store"}
SKIP_EXT = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".pdf", ".zip"}

# Per-file allowlist — files where codenames are the documented subject
# matter, not incidental leakage. These are excluded from the scan entirely
# because the ADR/spec literally explains the codename namespace using
# representative examples (S#74, HA-11, TD-NNN, TRK-NNN, etc).
#
# Keep this list short. Adding here means accepting that the file IS internal
# planning content even though it lives under docs/. The long-term fix is to
# move the file to docs/internal/, but the move requires updating mkdocs nav
# and cross-refs across the repo, which is out of scope for v2.8.0 #462.
PER_FILE_ALLOWLIST = (
    # ADR-019 documents the TRK-NNN planning-id namespace system itself.
    # Migration tables (TD-022 → TRK-222, HA-11 → TRK-011) and regex spec
    # examples ("Resolves TD-30 → TD-30") are core content, not leakage.
    "docs/adr/019-planning-ssot.md",
    # The glossary's "內部代號 — 禁止用於對外文件" section is the SSOT for the
    # Layer 2 codename gate (#469): it deliberately enumerates the forbidden
    # codenames (B-1 / Phase .a / Track A / Wave 3 / …) as the catalog. Same
    # rationale as ADR-019 — the codenames ARE the documented subject matter.
    # The Layer 2 gate (check_codename_gate.py) likewise never scans these.
    "docs/glossary.md",
    "docs/glossary.en.md",
)

# Pure code-comment lines (not user-visible). These are skipped because
# codenames in source-level comments are legitimate dev annotations — only
# strings rendered to users (docstrings, --help output, README body) need
# to be clean. Markdown HTML comments are NOT skipped: they show up in the
# raw .md view that contributors browse on GitHub.
_CODE_COMMENT_PREFIXES = {
    ".py": ("#",),
    ".sh": ("#",),
    ".bash": ("#",),
    ".go": ("//",),
    ".js": ("//",),
    ".ts": ("//",),
    ".jsx": ("//",),
    ".tsx": ("//",),
}


PORTAL_DIR = REPO_ROOT / "tools" / "portal"
#: The DEFAULT_SCAN_PATHS entry whose files are the bundle's shipped inputs.
PORTAL_ROOT = "tools/portal"
#: Shipped files the TypeScript parser reads; ``.json`` is read here.
PORTAL_SOURCE_SUFFIXES = (".js", ".jsx", ".ts", ".tsx")
PORTAL_JSON_SUFFIX = ".json"

#: The node driver (ESM). It loads the lockfile's typescript from the
#: portal's own node_modules and the build's front-matter strip from
#: esbuild-shared.mjs; reads ``[{path, source}]`` on stdin; prints one
#: ``{path, nodes: [{start, end, text}], error}`` per file, where *start* / *end* are
#: 1-based lines and *text* is the literal's source slice. Comments are trivia
#: to the parser and are never visited. A typescript it cannot load is exit 3
#: with the remedy on stderr.
NODE_DRIVER = r"""
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';
import { readFileSync, realpathSync } from 'node:fs';
import { join, sep } from 'node:path';

const portal = process.env.DA_PORTAL_DIR;
const modules = join(portal, 'node_modules');
const remedy = ' — run `make portal-deps` (npm ci in tools/portal)\n';
const fail = (why) => { process.stderr.write(why + remedy); process.exit(3); };
const require = createRequire(join(portal, 'package.json'));
let resolved;
try {
  resolved = realpathSync(require.resolve('typescript'));
} catch (e) {
  fail(`typescript is not installed under ${modules}`);
}
// The lockfile's typescript, and only the portal's own: node would also find
// one in a parent directory or on NODE_PATH, at whatever version.
if (!resolved.startsWith(realpathSync(portal) + sep + 'node_modules' + sep)) {
  fail(`typescript resolved outside ${modules} (${resolved})`);
}
const lock = JSON.parse(readFileSync(join(portal, 'package-lock.json'), 'utf8'));
const want = lock.packages && lock.packages['node_modules/typescript']
  && lock.packages['node_modules/typescript'].version;
const have = JSON.parse(readFileSync(join(modules, 'typescript', 'package.json'), 'utf8')).version;
if (!want || have !== want) {
  fail(`typescript ${have} is installed, the lockfile pins ${want || 'none'}`);
}
const ts = require('typescript');
const shared = await import(pathToFileURL(join(portal, 'esbuild-shared.mjs')).href);
const K = ts.SyntaxKind;
const VISIBLE = new Set([
  K.StringLiteral, K.NoSubstitutionTemplateLiteral,
  K.TemplateHead, K.TemplateMiddle, K.TemplateTail, K.JsxText,
]);
const kindFor = (p) => p.endsWith('.tsx') ? ts.ScriptKind.TSX
  : p.endsWith('.ts') ? ts.ScriptKind.TS
  : p.endsWith('.jsx') ? ts.ScriptKind.JSX : ts.ScriptKind.JS;
const files = JSON.parse(readFileSync(0, 'utf8'));
const results = [];
for (const f of files) {
  const text = shared.stripFrontmatter(f.source);
  const sf = ts.createSourceFile(f.path, text, ts.ScriptTarget.Latest, true, kindFor(f.path));
  const line = (pos) => sf.getLineAndCharacterOfPosition(pos).line + 1;
  const nodes = [];
  const emit = (start, end, gate) => {
    if (end <= start) return;
    const node = { start: line(start), end: line(end - 1), text: text.slice(start, end) };
    if (gate) node.gate = [line(gate.getStart(sf)), line(gate.end - 1)];
    nodes.push(node);
  };
  // The pieces of a template with substitutions are one piece of UI text:
  // diff mode decides on the whole TemplateExpression, not on each piece.
  const templateOf = (n) => n.kind === K.TemplateHead ? n.parent
    : (n.kind === K.TemplateMiddle || n.kind === K.TemplateTail) ? n.parent.parent : null;
  const visit = (n) => {
    if (n.kind === K.JsxText) {
      if (!n.containsOnlyTriviaWhiteSpaces) emit(n.pos, n.end);
    } else if (VISIBLE.has(n.kind)) {
      emit(n.getStart(sf), n.end, templateOf(n));
    }
    ts.forEachChild(n, visit);
  };
  visit(sf);
  // A file the parser could not read has literals it never saw: no verdict.
  const d = (sf.parseDiagnostics || [])[0];
  const error = d ? `${line(d.start)}: ${ts.flattenDiagnosticMessageText(d.messageText, ' ')}` : null;
  results.push({ path: f.path, nodes, error });
}
process.stdout.write(JSON.stringify(results));
"""


def is_portal_file(path: Path) -> bool:
    """True for a file under ``tools/portal``: in the scan only when the
    bundle ships it, and then read through a parser, never line by line."""
    try:
        path.resolve().relative_to(PORTAL_DIR.resolve())
    except ValueError:
        return False
    return True


class PortalParseUnavailable(Exception):
    """The portal could not be read: no verdict (exit 2)."""


def portal_shipped_files() -> list[Path]:
    """The portal files the production bundle ships (the scan's portal
    scope). Raises :class:`PortalParseUnavailable` when they cannot be
    listed: an empty scope would read as a clean one."""
    try:
        return _lib_portal_bundle.shipped_files(PORTAL_DIR)
    except _lib_portal_bundle.PortalBundleUnavailable as e:
        raise PortalParseUnavailable(f"{e}\nthe portal ({PORTAL_ROOT}) was not scanned") from None


#: One JSON string token. Outside a string, valid JSON has no `"`, so a left
#: to right scan finds every key and value string, each on one line.
_JSON_STRING_RE = re.compile(r'"(?:[^"\\\n]|\\.)*"')


def json_string_nodes(text: str) -> list[tuple[int, int, str]]:
    """Every string token of a JSON document, keys included, as
    ``(line, line, token)``. Keys count because the portal renders them too
    (``Object.keys`` / ``Object.entries`` over its data files), and the lint
    cannot tell which ones reach the screen; numbers, booleans and the
    structure are not text. Raises ``ValueError`` for text that is not JSON."""
    json.loads(text)
    out: list[tuple[int, int, str]] = []
    for m in _JSON_STRING_RE.finditer(text):
        line = text.count("\n", 0, m.start()) + 1
        out.append((line, line, m.group(0)))
    return out


def extract_visible_text(paths: list[Path], *, portal_dir: Path = PORTAL_DIR,
                         ) -> dict[Path, list[tuple[int, int, str]]]:
    """Every user-visible piece of text of each shipped portal file in
    *paths*, as ``(start_line, end_line, text)``: a source's literals and
    JSX text (the TypeScript parser), a JSON file's strings. A file that is
    not UTF-8 has none (it is the JSX syntax lint's finding, not this one's).

    Raises :class:`PortalParseUnavailable` when node or the portal's
    typescript is missing, the run does not cover every file, a JSON file is
    not JSON, or a file is of a type nothing here reads."""
    out: dict[Path, list[tuple[int, ...]]] = {}
    sources: list[dict] = []
    by_label: dict[str, Path] = {}
    for p in paths:
        suffix = p.suffix.lower()
        if suffix == PORTAL_JSON_SUFFIX:
            try:
                out[p] = json_string_nodes(p.read_text(encoding="utf-8"))
            except (UnicodeDecodeError, PermissionError):
                out[p] = []
            except ValueError as e:
                raise PortalParseUnavailable(
                    f"{p.as_posix()} is not JSON ({e}): its strings were not scanned") from None
            continue
        if suffix not in PORTAL_SOURCE_SUFFIXES:
            raise PortalParseUnavailable(
                f"{p.as_posix()} ships in the portal bundle, and nothing here reads a "
                f"{suffix or 'suffix-less'} file: its text was not scanned")
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, PermissionError):
            continue
        label = p.as_posix()
        by_label[label] = p
        sources.append({"path": label, "source": text})
    if not sources:
        return out
    node = _lib_engine.locate("node")
    if isinstance(node, _lib_engine.NoVerdict):
        raise PortalParseUnavailable(
            f"{node.reason}; the portal sources under {PORTAL_ROOT} were not scanned")
    env = dict(os.environ, DA_PORTAL_DIR=str(portal_dir.resolve()))
    result = _lib_engine.run(node, "visible-text",
                             ["--input-type=module", "-e", NODE_DRIVER],
                             stdin_text=json.dumps(sources), env=env, timeout=180,
                             expect={"paths": list(by_label)})
    if isinstance(result, _lib_engine.NoVerdict):
        raise PortalParseUnavailable(
            f"{result.message()}\nthe portal sources under {PORTAL_ROOT} were not scanned")
    unparsed = [f"{r['path']}:{r['error']}" for r in result.data if r.get("error")]
    if unparsed:
        raise PortalParseUnavailable(
            "typescript could not parse " + "; ".join(unparsed)
            + " — its literals were not scanned (lint_jsx_syntax.py names the syntax error)")
    for r in result.data:
        out[by_label[r["path"]]] = [(n["start"], n["end"], n["text"],
                                     *n.get("gate", (n["start"], n["end"])))
                                    for n in r["nodes"]]
    return out


def scan_nodes(nodes: list[tuple[int, ...]],
               added: set[int] | None = None) -> list[tuple[int, str, str, str]]:
    """The patterns over each literal, line by line. With *added* (diff
    mode), only a literal with at least one line in *added* is scanned, and
    then all of it: a literal is one piece of UI text. A node is
    ``(start, end, text)`` or ``(start, end, text, gate_start, gate_end)``;
    the gate (a template's whole expression) is what must touch *added*."""
    out: list[tuple[int, str, str, str]] = []
    for node in nodes:
        start, end, text = node[:3]
        gate_start, gate_end = node[3:5] if len(node) == 5 else (start, end)
        if added is not None and not any(gate_start <= ln <= gate_end for ln in added):
            continue
        for offset, seg in enumerate(text.split("\n")):
            seg = seg.rstrip("\r")
            for label, match in scan_line(seg):
                out.append((start + offset, label, match, seg.strip()))
    return out


def _is_code_comment(line: str, suffix: str) -> bool:
    prefixes = _CODE_COMMENT_PREFIXES.get(suffix)
    if not prefixes:
        return False
    stripped = line.lstrip()
    return any(stripped.startswith(p) for p in prefixes)


def iter_files(scan_paths: list[str]) -> list[Path]:
    """The files under *scan_paths*. The portal entry stands for the files
    its bundle ships (:func:`portal_shipped_files`), so this raises
    :class:`PortalParseUnavailable` when they cannot be listed."""
    allowlist_paths = {(REPO_ROOT / rel).resolve() for rel in PER_FILE_ALLOWLIST}
    out: list[Path] = []
    for entry in scan_paths:
        p = REPO_ROOT / entry
        if entry.rstrip("/") == PORTAL_ROOT:
            out.extend(f for f in portal_shipped_files() if f not in allowlist_paths)
            continue
        if not p.exists():
            continue
        if p.is_file():
            if p.resolve() not in allowlist_paths:
                out.append(p)
            continue
        for child in p.rglob("*"):
            if not child.is_file():
                continue
            if child.name in SKIP_FILE_NAMES:
                continue
            if child.suffix.lower() in SKIP_EXT:
                continue
            if child.resolve() in allowlist_paths:
                continue
            # The portal is in scope only through its own entry: what its
            # bundle ships, not what its tree holds (#4402).
            if is_portal_file(child):
                continue
            out.append(child)
    return out


def scan_line(line: str) -> list[tuple[str, str]]:
    if any(s in line for s in ALLOW_LINE_SUBSTRINGS):
        return []
    hits: list[tuple[str, str]] = []
    for label, pat in PATTERNS:
        m = pat.search(line)
        if m:
            hits.append((label, m.group(0)))
    return hits


def scan_file_full(path: Path) -> list[tuple[int, str, str, str]]:
    """Full-file scan (used by --full-scan and as fallback for newly-added files)."""
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, PermissionError):
        return []
    suffix = path.suffix.lower()
    out: list[tuple[int, str, str, str]] = []
    for i, line in enumerate(text.splitlines(), 1):
        if _is_code_comment(line, suffix):
            continue
        for label, match in scan_line(line):
            out.append((i, label, match, line.rstrip()))
    return out


def scan_file_diff(path: Path, base: str) -> list[tuple[int, str, str, str]]:
    """Diff-only scan: only check lines ADDED in current diff vs ``base``.

    For files that are newly added (no base version), git diff still emits
    every line as added, so this returns the full content scanned. For files
    not present in current diff, returns empty list.
    """
    try:
        added_lines = get_diff_added_lines(path, base)
    except subprocess.CalledProcessError:
        # Unexpected git failure — fall back to full scan to err on safe side
        # (better to flag too much than miss). resolve_diff_base() should have
        # caught the common "base ref missing" case earlier.
        return scan_file_full(path)
    suffix = path.suffix.lower()
    out: list[tuple[int, str, str, str]] = []
    for line_no, line in added_lines:
        if _is_code_comment(line, suffix):
            continue
        for label, match in scan_line(line):
            out.append((line_no, label, match, line.rstrip()))
    return out


def _read_pr_body(pr_body_file: str | None) -> str | None:
    """Read PR body from --pr-body-file or $PR_BODY env var."""
    if pr_body_file:
        try:
            return Path(pr_body_file).read_text(encoding="utf-8")
        except (FileNotFoundError, PermissionError) as e:
            print(f"WARN: cannot read --pr-body-file {pr_body_file}: {e}", file=sys.stderr)
    return os.environ.get("PR_BODY") or None


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.strip().splitlines()[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--ci", action="store_true", help="Exit non-zero on any violation"
    )
    parser.add_argument(
        "--scope",
        choices=["default", "full"],
        default="default",
        help="default: T0 + core component READMEs. full: also T1 + remaining T3.",
    )
    parser.add_argument(
        "--full-scan",
        action="store_true",
        help="Scan full file content (default is diff-only — recommended for CI).",
    )
    parser.add_argument(
        "--diff-base",
        default=None,
        help="Override diff base (default: $LINT_DIFF_BASE env or origin/main).",
    )
    parser.add_argument(
        "--pr-body-file",
        default=None,
        help="Path to file containing PR body for bypass tag check.",
    )
    args = parser.parse_args()

    scan_paths = FULL_SCAN_PATHS if args.scope == "full" else DEFAULT_SCAN_PATHS
    try:
        files = iter_files(scan_paths)
    except PortalParseUnavailable as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    # Resolve scan mode
    base = None
    if args.full_scan:
        scan_mode = "full-file"
        scanner = lambda fp: scan_file_full(fp)  # noqa: E731
    else:
        try:
            base, base_label = resolve_diff_base_labeled(args.diff_base)
        except DiffBaseMissingError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return EXIT_CALLER_ERROR
        scan_mode = f"diff vs {base_label}"
        scanner = lambda fp: scan_file_diff(fp, base)  # noqa: E731

    # Shipped portal files are parsed (#4369, #4402); in diff mode only
    # those with added lines are read. None = every literal counts (full scan, or git failed
    # and the file falls back to a full scan as scan_file_diff does).
    portal_added: dict[Path, set[int] | None] = {}
    for fp in files:
        if not is_portal_file(fp):
            continue
        if base is None:
            portal_added[fp] = None
            continue
        try:
            added = {ln for ln, _ in get_diff_added_lines(fp, base)}
        except subprocess.CalledProcessError:
            portal_added[fp] = None
            continue
        if added:
            portal_added[fp] = added
    try:
        portal_nodes = extract_visible_text(list(portal_added))
    except PortalParseUnavailable as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    # Collect findings
    findings: list[tuple[str, int, str, str, str]] = []
    for fp in files:
        rel = fp.relative_to(REPO_ROOT).as_posix()
        if is_portal_file(fp):
            hits = (scan_nodes(portal_nodes[fp], portal_added[fp])
                    if fp in portal_nodes else [])
        else:
            hits = scanner(fp)
        for line_no, label, match, snippet in hits:
            findings.append((rel, line_no, label, match, snippet))

    # Bypass check (lint-policy.md §4)
    pr_body = _read_pr_body(args.pr_body_file)
    bypass_reason = parse_bypass_tag(pr_body, "codename-leak")

    # Emit
    for rel, line_no, label, match, snippet in findings:
        print(f"  {rel}:{line_no}: [{label}] '{match}' — {snippet[:120]}")

    total = len(findings)
    if total == 0:
        print(
            f"OK no codename leaks in {len(files)} file(s) "
            f"(mode={scan_mode}, scope={args.scope})."
        )
        return EXIT_OK

    if bypass_reason:
        print(
            f"\n⚠️  BYPASSED via PR body: {bypass_reason}\n"
            f"   {total} finding(s) above are author-acknowledged intentional.\n"
            f"   This PR retains audit trail; reviewer must confirm bypass is justified."
        )
        return EXIT_OK

    print(
        f"\nFAIL {total} codename leak(s) (mode={scan_mode}, scope={args.scope}).\n"
        f"  Codenames (Phase .c / Track A / TD-NNN / PR-N / S#NN / HA-NN /\n"
        f"  letter-id like C-12) belong in CHANGELOG.md or docs/internal/**\n"
        f"  only — never in user-facing surfaces. Replace with feature names\n"
        f"  or version labels.\n"
        f"\n"
        f"  If a finding is intentional, add to PR description:\n"
        f"    bypass-lint: codename-leak\n"
        f"    reason: <≥30 words explaining why this is legitimate>\n"
        f"  See docs/internal/lint-policy.md §4 for bypass spec."
        + (
            "\n\n  A tools/portal hit is reported per literal: a multi-line template\n"
            "  or JSX text is checked whole when any of its lines was added, so an\n"
            "  old codename on another line of it counts too (by design)."
            if any(is_portal_file(REPO_ROOT / rel) for rel, *_ in findings) else ""
        )
    )
    return EXIT_VIOLATION if args.ci else EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
