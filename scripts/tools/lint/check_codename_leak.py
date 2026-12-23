#!/usr/bin/env python3
"""check_codename_leak.py — Block internal codenames from leaking to user-facing files.

Scans for internal planning artifacts (Phase .a / Track A / TD-030 / S#101 /
PR-2d / B-4 / C-12 / Wave 3 / HA-11) in user-facing surfaces. These markers
are useful in CHANGELOG / docs/internal/** for AI agents and maintainers, but
confuse external readers who have no access to the planning context.

Scope (#4457): every tracked Markdown file (``git ls-files``, ``.en.md``
included; mkdocs' suffixes, any case: MARKDOWN_SUFFIXES) is scanned unless it belongs to a category in MARKDOWN_EXCLUDES
(docs/internal/**, changelog.d/, CHANGELOG*, agent instructions, tests/,
third_party, ...), each listed with its reason, or is in CODENAME_SUBJECT_FILES.
A new ``.md`` is in scope the moment it is staged: nothing to add to a list.
Beside the Markdown: the da-tools entrypoint's --help, the help text of the
tools the da-tools image ships (below), the other files under the doc
directories in DEFAULT_SCAN_PATHS, and what the portal ships (below).
When the tracked Markdown cannot be listed (not a git work tree, git fails,
or it lists none), there is no scope: exit 2.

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

    # Wider exploratory scope (also the non-Markdown files under helm/, tests/)
    python3 scripts/tools/lint/check_codename_leak.py --scope full

Exemptions (lint-policy.md §5): an intentional finding is excused by an entry
in lint-exemptions.toml with ``lint = "codename-leak"``, the file's path, and
a ``match`` that is a substring of the reported text (the Markdown line; for
portal files the visible text node; for da-tools the help segment). Portal and
help files are read whole in every mode, and Markdown under ``--full-scan``:
an entry for such a file that excuses nothing fails the run.

Portal (#4369, #4402): the portal is scanned as the files its production
bundle ships, as esbuild's metafile lists them (``node
tools/portal/build.mjs --inputs``, through ``_lib_portal_bundle``): the
sources the entries import and the JSON data files they import, including
a file elsewhere in the repo that the portal imports or a symlink under it
points at. A source nothing imports is not shipped and not scanned. Being
under ``tools/portal`` does not make a file the portal's (#4457): its
README is a Markdown file like any other, in the Markdown scope.

The data files the sources fetch at run time are shipped too (#4465): each
``fetchPageData('<name>')`` call names a file the browser loads from beside
``/assets/jsx-loader.html``, i.e. ``docs/assets/<name>`` here, and its
strings reach the reader as an imported JSON file's do. The list is read off
the sources' syntax tree, not kept by hand; ``x.fetchPageData(...)`` and
``x['fetchPageData'](...)`` are calls too. A use of ``fetchPageData`` whose
file cannot be told from the code (an argument that is not one string
literal, the function aliased or passed as a value, another ``function
fetchPageData`` than api-fetch.js's, a call through ``x[k]`` in a file that
can import that module), a name fetchPageData itself refuses, or a name
with no file behind it is exit 2. So are the JSON files under ``/assets/``
that the portal's pages and sources load some other way (jsx-loader's and
the Hub's ``fetch('flows.json')``), read off their load sites by
``check_portal_asset_shipping``; a load site whose URL cannot be told, and
that lint has not registered as not an asset, is exit 2.

The tool registry (``docs/assets/tool-registry.yaml``, #4850) ships as
build output (``dist/tool-registry.json``, and its ``roles:`` defined into
the bundles), so it is read at the source, and only what the build
publishes of it: each tool's public fields and the Hub's sections, as
``publicRegistry`` in ``tools/portal/registry-entries.mjs`` returns them,
asked of node at run time (no field list is kept here). ``file:`` paths,
build-only fields and comments are not read. A registry the build cannot
load, or whose published strings the YAML walk does not all find, is exit 2.

When the inputs cannot be listed (no node, esbuild missing, a build that
fails, no portal file among them), or one of them is not a repo file whose
text can be read (outside the repo, a ``?`` / ``#`` import suffix, a
``data:`` URL), there is no scope: exit 2.

da-tools help (DATOOLS_HELP_ROOT): the ``.py`` files of the image's computed
shipped set (``scripts/tools/lint/_shipped_set.py``), each read through its
syntax tree: every string literal that is not a docstring (help text reaches
argparse through positional helper arguments, local variables and text
tables as well as ``help=``, so no narrower rule finds all of it), and the
docstrings a module reads back through ``__doc__``: the module docstring
when it names ``__doc__`` (``epilog=__doc__``), every docstring when it reads
``<obj>.__doc__``. Comments and other docstrings are not read. Like the portal, each such file is checked whole in diff mode
too: help is assembled from literals far from the line a PR touches, and a
file first imported into the image ships all of its help. The shipped set
not computing is no scope: exit 2. The hooks fire on every ``.py`` under
``scripts/tools``: whether a file ships is decided by the imports of others.

None of the portal's files is read line by line. A ``.js`` / ``.jsx`` / ``.ts`` /
``.tsx`` file is parsed with the TypeScript compiler from the portal's own ``node_modules`` (the lockfile's
version), after the same front-matter strip the build applies
(``stripFrontmatter`` imported from ``tools/portal/esbuild-shared.mjs``), and
only text a reader can see is checked: string literals, template literal
text (with or without substitutions), JSX text and JSX attribute strings.
Comments (``//``, ``/* */``, JSDoc) and the front matter never reach the
patterns: the production bundle is minified and drops them. A hit is
reported at the line of the literal it sits on.

Diff mode does not narrow the portal: every shipped file is checked whole,
as in --full-scan. A file a PR first imports into the bundle ships all of
its old text, though none of its lines was added; and a multi-line template
or JSX text is one piece of UI text. So a PR that touches one line of a
shipped file is told about an old codename anywhere in it. That is by
design, not a false positive (the portal is clean, so it costs the parse
only).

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
(``("node", "visible-text")``). It runs when a portal source is in the
scan; then no node, no typescript under ``tools/portal/node_modules`` (run
``make portal-deps``) or another version than the lockfile's, or a node run
that does not return one result per file, or a file typescript cannot
parse, is no verdict: exit 2, with or without ``--ci``.

The pre-commit hooks' ``files:`` / ``exclude:`` (this hook's and
``codename-gate-check``'s) mirror the scope: every ``.md`` less
MARKDOWN_EXCLUDES, the other DEFAULT_SCAN_PATHS entries, the portal's
shipped files in place of the portal tree, and every ``.py`` under
``scripts/tools`` for the da-tools help; the parity over every tracked
file is held by tests/lint/test_check_codename_leak_portal.py.

Exit codes:
    0  no leaks (or bypass matched with audit-trail warning)
    1  leaks found (with --ci)
    2  diff base ref missing (fix the CI workflow's fetch-depth or base ref),
       the tracked Markdown could not be listed, or the portal could not be
       read: the bundle's inputs could not be listed, a fetchPageData use
       names no file the lint can tell, or a shipped file could not be
       parsed (node / esbuild / typescript missing); or the da-tools shipped
       set did not compute, or a shipped tool could not be parsed
"""
from __future__ import annotations

import argparse
import ast
import fnmatch
import functools
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Hashable, Iterable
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
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
import _lib_engine  # noqa: E402
import _lib_portal_bundle  # noqa: E402
import _lib_portal_pages  # noqa: E402  (#4984)
import check_portal_asset_shipping as _asset_shipping  # noqa: E402
from _lint_helpers import (  # noqa: E402
    DiffBaseMissingError,
    get_diff_added_lines,
    resolve_diff_base_labeled,
)
from _lint_exemptions import ExemptionFileError, LintExemptions, stale_message  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]

#: The DEFAULT_SCAN_PATHS entry that stands for every tracked Markdown file
#: (``git ls-files``, ``.en.md`` included) outside MARKDOWN_EXCLUDES (#4457).
#: A new Markdown file is in scope the moment it is added: only a stable
#: category of internal files is left out, never a file by name (that is
#: CODENAME_SUBJECT_FILES, below).
MARKDOWN_ROOT = "*.md"

#: What a Markdown file is: mkdocs' own list (``mkdocs.utils.markdown_extensions``,
#: mkdocs 1.6, which the site builds with; pinned equal by
#: tests/lint/test_check_codename_leak.py), compared without case, since
#: ``README.MD`` renders on GitHub as well as ``README.md`` does.
MARKDOWN_SUFFIXES = (".markdown", ".mdown", ".mkdn", ".mkd", ".md")


def is_markdown(name: str) -> bool:
    """Whether file name / path *name* is Markdown (MARKDOWN_SUFFIXES, any case)."""
    return name.lower().endswith(MARKDOWN_SUFFIXES)


def _markdown_stem(name: str) -> str:
    low = name.lower()
    for suffix in MARKDOWN_SUFFIXES:
        if low.endswith(suffix):
            return name[: -len(suffix)]
    return name


#: Markdown that may name codenames: ``(kind, pattern, reason)``. *kind* is
#: ``dir`` (a path prefix), ``segment`` (a directory of that name anywhere)
#: or ``name`` (fnmatch over the file name less its Markdown suffix). Each
#: entry is a category of files written for maintainers or agents, or not
#: ours, so a codename in it is not a leak. The hooks' ``exclude:`` mirrors
#: this list (tests/lint/test_check_codename_leak_portal.py).
MARKDOWN_EXCLUDES: tuple[tuple[str, str, str], ...] = (
    ("dir", "docs/internal/",
     "maintainer and agent playbooks; planning ids are their working vocabulary"),
    ("dir", "changelog.d/",
     "unreleased changelog fragments, which cite the issues and planning ids they close"),
    ("name", "CHANGELOG*",
     "release history (CHANGELOG.md, CHANGELOG-archive.md and the docs/CHANGELOG.md "
     "copy the site publishes): it records which ticket shipped what"),
    ("dir", ".github/",
     "workflow notes for contributors, and the issue / PR templates; a template's text "
     "does reach an outside reporter, which this lint then leaves unchecked"),
    ("dir", ".agents/", "agent skills and role prompts (the SSOT)"),
    ("dir", ".claude/", "agent adapters generated from .agents/"),
    ("dir", ".cursor/", "agent adapters generated from .agents/"),
    ("name", "CLAUDE", "agent instructions, wherever the directory"),
    ("name", "AGENTS", "agent instructions, wherever the directory"),
    ("dir", "tests/",
     "test docs and fixtures; some hold codenames on purpose, as lint inputs"),
    ("segment", "third_party",
     "vendored upstream code and its docs; not our text"),
)

# Non-Markdown files in the default scope: the CLI entrypoint's --help, and
# the other files (an OpenAPI spec, examples) under these doc directories.
# Their Markdown comes from MARKDOWN_ROOT, never from a walk here.
#: The DEFAULT_SCAN_PATHS entry that stands for the help text of the tools
#: the da-tools image ships (the computed shipped set's ``.py`` files).
DATOOLS_HELP_ROOT = "scripts/tools"

DEFAULT_SCAN_PATHS = [
    MARKDOWN_ROOT,
    "components/da-tools/app/entrypoint.py",
    # The shipped tools' string literals, read through ast: not walked, see
    # shipped_text_nodes.
    DATOOLS_HELP_ROOT,
    "docs/getting-started",
    "docs/integration",
    "docs/scenarios",
    "docs/api",
    "docs/design",
    "docs/adr",
    # T0 — the portal's own UI text (#4369, #4402, #4465). Not walked: the
    # files the production bundle ships stand in for the tree
    # (_lib_portal_bundle), with the data files its sources fetch at run time
    # (fetchPageData), and they are parsed, so only literals, JSX text and
    # JSON strings are checked. Its Markdown is in MARKDOWN_ROOT.
    "tools/portal",
]

# Wider set used by --scope full: also the non-Markdown files under helm/ and
# tests/, where some internal fixtures and lint self-tests legitimately
# reference codenames. MARKDOWN_EXCLUDES hold here too. Reserved for manual
# periodic audit, not CI default.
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
#
# A scope rule, not an exemption (#4941): these files are never read, by this
# lint or by the Layer 2 gate, which takes its files from iter_files. An
# exemption for a finding goes in lint-exemptions.toml. Each key is a tracked
# file (tests/lint/test_check_codename_leak.py holds that).
CODENAME_SUBJECT_FILES: dict[str, str] = {
    "docs/adr/501-one-source-for-planning-items.md":
        "documents the TRK-NNN planning-id namespace itself: its migration "
        "tables (TD-022 → TRK-222) and regex examples are the content",
    "docs/glossary.md":
        "its 內部代號 section is the catalog the Layer 2 gate reads "
        "(GLOSSARY_PATH): the codenames are what it lists",
    "docs/glossary.en.md":
        "the English edition of that catalog",
}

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
#: fetchPageData also takes YAML (api-fetch.js ``PAGE_DATA``, #4570).
PORTAL_YAML_SUFFIXES = (".yaml", ".yml")

#: The node driver (ESM). It loads the lockfile's typescript from the
#: portal's own node_modules and the build's front-matter strip from
#: esbuild-shared.mjs; reads ``[{path, source}]`` on stdin; prints one
#: ``{path, nodes: [{start, end, text}], fetches, definitions, modules,
#: computed, error}`` per file, where *start* / *end* are 1-based lines and
#: *text* is the literal's source slice. Comments are trivia to the parser
#: and are never visited. The rest is for the runtime data files (#4465):
#: *fetches* ``[{line, name, text}]`` is every use of ``fetchPageData`` other
#: than a definition and a plain import of it, by name, ``x.fetchPageData``
#: or ``x['fetchPageData']``: a call whose first argument is a string literal
#: carries that literal's value as *name*; anything else (another argument,
#: an alias, the function passed as a value) has *name* null, and *text* is
#: the code there. *definitions* ``[{line}]`` are ``function fetchPageData``
#: declarations; *modules* ``[{kind, spec}]`` the file's static imports,
#: re-exports and ``import()`` / ``require()`` calls (kind ``dynamic``, with
#: *line* and *text*; *spec* null when not a literal); *evals* ``[{line,
#: text}]`` the ``eval(...)`` / ``Function(...)`` / ``new Function(...)``
#: calls by those names; *requires* ``[{line, text}]`` every reference to the
#: module ``require`` other than a direct ``require('<literal>')`` call;
#: *computed* ``[{line, text}]`` the calls through
#: ``x[k]`` with a key that is not a literal; *bindings* ``[{local, spec,
#: imported}]`` its import bindings (*imported* ``*`` for a namespace,
#: ``default``, or the name); *exports* ``[{spec, imported, exported}]``
#: (*spec* null for ``export { local }`` / ``export default local``,
#: *imported* ``*all`` for ``export *``); *uses* ``[{line, local, member,
#: text}]`` every reference to an import binding, *member* the name read in
#: ``x.name`` / ``x['literal']`` and null for any other use. A typescript it cannot load is exit 3 with the remedy on
#: stderr.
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
const FETCH = 'fetchPageData';
const files = JSON.parse(readFileSync(0, 'utf8'));
const results = [];
for (const f of files) {
  const text = shared.stripFrontmatter(f.source);
  const sf = ts.createSourceFile(f.path, text, ts.ScriptTarget.Latest, true, kindFor(f.path));
  const line = (pos) => sf.getLineAndCharacterOfPosition(pos).line + 1;
  const nodes = [];
  const fetches = [];
  const definitions = [];
  const modules = [];
  const computed = [];
  const literal = (a) => a && (a.kind === K.StringLiteral || a.kind === K.NoSubstitutionTemplateLiteral);
  // A use of fetchPageData through *callee* (the name, `x.fetchPageData`,
  // `x['fetchPageData']`): a call carries its first argument, anything else
  // (assigned, passed, destructured) is a use whose file cannot be told.
  const onCallee = (callee, at) => {
    const call = callee.parent;
    if (call && call.kind === K.CallExpression && call.expression === callee) {
      const a = call.arguments[0];
      fetches.push({ line: line(call.getStart(sf)), name: literal(a) ? a.text : null,
                     text: call.getText(sf) });
    } else {
      fetches.push({ line: line(at.getStart(sf)), name: null, text: callee.parent.getText(sf) });
    }
  };
  const onFetchName = (n) => {
    const p = n.parent;
    if (p.kind === K.ImportSpecifier || p.kind === K.ExportSpecifier) {
      // `import { fetchPageData as f }`: its calls go by another name.
      const imported = (p.propertyName || p.name).text;
      if (imported === FETCH && p.name.text !== FETCH) {
        fetches.push({ line: line(n.getStart(sf)), name: null, text: p.getText(sf) });
      }
      return;
    }
    if (p.kind === K.FunctionDeclaration && p.name === n) {  // a definition: the caller judges where
      definitions.push({ line: line(n.getStart(sf)) });
      return;
    }
    onCallee((p.kind === K.PropertyAccessExpression && p.name === n) ? p : n, n);
  };
  const onElementAccess = (n) => {
    const key = n.argumentExpression;
    if (literal(key)) {
      if (key.text === FETCH) onCallee(n, n);  // x['fetchPageData'](...)
      return;
    }
    // x[k](...): which function it calls cannot be told; the caller decides
    // whether x can be the fetchPageData module.
    const call = n.parent;
    if (call && call.kind === K.CallExpression && call.expression === n) {
      computed.push({ line: line(call.getStart(sf)), text: call.getText(sf) });
    }
  };
  const bindings = [];
  const exportsOut = [];
  const uses = [];
  const onModule = (n) => {
    if ((n.kind === K.ImportDeclaration || n.kind === K.ExportDeclaration) && n.moduleSpecifier) {
      const spec = literal(n.moduleSpecifier) ? n.moduleSpecifier.text : null;
      modules.push({ kind: n.kind === K.ImportDeclaration ? 'import' : 'reexport', spec });
      if (n.kind === K.ImportDeclaration && n.importClause) {
        const c = n.importClause;
        if (c.name) bindings.push({ local: c.name.text, spec, imported: 'default' });
        const nb = c.namedBindings;
        if (nb && nb.kind === K.NamespaceImport) {
          bindings.push({ local: nb.name.text, spec, imported: '*' });
        } else if (nb) {
          for (const e of nb.elements) {
            bindings.push({ local: e.name.text, spec, imported: (e.propertyName || e.name).text });
          }
        }
      } else if (n.kind === K.ExportDeclaration) {
        const ec = n.exportClause;
        if (!ec) exportsOut.push({ spec, imported: '*all', exported: null });
        else if (ec.kind === K.NamespaceExport) exportsOut.push({ spec, imported: '*', exported: ec.name.text });
        else for (const e of ec.elements) {
          exportsOut.push({ spec, imported: (e.propertyName || e.name).text, exported: e.name.text });
        }
      }
    } else if (n.kind === K.ExportDeclaration && n.exportClause && n.exportClause.kind === K.NamedExports) {
      // export { a } / export { a as b }: a local binding leaves the file.
      for (const e of n.exportClause.elements) {
        exportsOut.push({ spec: null, imported: (e.propertyName || e.name).text, exported: e.name.text });
      }
    } else if (n.kind === K.ExportAssignment && n.expression.kind === K.Identifier) {
      exportsOut.push({ spec: null, imported: n.expression.text, exported: 'default' });
    } else if (n.kind === K.CallExpression && (n.expression.kind === K.ImportKeyword
               || (n.expression.kind === K.Identifier && n.expression.text === 'require'
                   // a local that shadows the loader is another function (#4570)
                   && !shadowed(n.expression)))) {
      const a = n.arguments[0];
      modules.push({ kind: 'dynamic', spec: literal(a) ? a.text : null,
                     line: line(n.getStart(sf)), text: n.getText(sf) });
    }
  };
  // eval(...), Function(...), new Function(...): code built at run time,
  // whose calls no parser reads.
  const evals = [];
  const onEval = (n) => {
    if ((n.kind === K.CallExpression || n.kind === K.NewExpression)
        && n.expression.kind === K.Identifier
        && (n.expression.text === 'eval' || n.expression.text === 'Function')) {
      evals.push({ line: line(n.getStart(sf)), text: n.getText(sf) });
    }
  };
  // Every reference to an imported binding: `x.name` and `x['literal']`
  // carry the member, anything else (passed, assigned, destructured, spread,
  // a computed key, returned ...) has member null. The caller decides which
  // bindings are the fetchPageData module's namespace.
  const SKIP = new Set([K.ImportSpecifier, K.ImportClause, K.NamespaceImport,
                        K.ExportSpecifier, K.ExportAssignment]);
  const KEYED = new Set([K.PropertyAccessExpression, K.PropertyAssignment, K.MethodDeclaration,
                         K.PropertyDeclaration, K.PropertySignature, K.MethodSignature,
                         K.GetAccessor, K.SetAccessor, K.JsxAttribute, K.QualifiedName,
                         K.EnumMember]);
  const onUse = (n) => {
    const p = n.parent;
    if (!p || SKIP.has(p.kind)) return;
    if (KEYED.has(p.kind) && p.name === n) return;          // a key, not a reference
    if (p.kind === K.QualifiedName && p.right === n) return;
    if (p.kind === K.BindingElement && p.propertyName === n) return;
    let member = null;
    if (p.kind === K.PropertyAccessExpression && p.expression === n) member = p.name.text;
    else if (p.kind === K.ElementAccessExpression && p.expression === n
             && literal(p.argumentExpression)) member = p.argumentExpression.text;
    uses.push({ line: line(n.getStart(sf)), local: n.text, member,
                text: p.getText(sf).slice(0, 200) });
  };
  // The module `require`, as an allowlist (round 5): its one use read here
  // is the call written as `require('<literal>')` (in *modules* above, so a
  // fetch module loaded by it is caught). Any other reference to the name
  // -- `(require)(..)`, `require as X`, `require!`, assigned, `.call`,
  // `?.()`, `new`, passed, a shorthand property -- hands the module loader
  // on where esbuild still bundles what it loads and this lint does not see
  // it: *requires* ``[{line, text}]``. A name declared by a local
  // declaration in an enclosing scope (not `declare`, which esbuild drops)
  // is another binding and not judged; a scope this walk does not model
  // (a `var` hoisted out of a block) only adds an exit 2, never hides one.
  const requires = [];
  const REQ = 'require';
  const DECLARES = new Set([K.VariableDeclaration, K.Parameter, K.FunctionDeclaration,
                            K.FunctionExpression, K.ClassDeclaration, K.ClassExpression,
                            K.BindingElement, K.ImportSpecifier, K.ImportClause,
                            K.NamespaceImport, K.ImportEqualsDeclaration]);
  const ambient = (d) => {
    for (let a = d; a && a !== sf; a = a.parent) {
      if ((ts.getCombinedModifierFlags(a) & ts.ModifierFlags.Ambient)
          || (a.flags & ts.NodeFlags.Ambient)) return true;
    }
    return false;
  };
  // Whether *scope* itself declares the name: its parameters, a function
  // expression's own name, the declarations directly in its statement list,
  // a catch variable, a for-loop's initializer.
  const bindsIn = (name) => {
    let hit = false;
    const pat = (b) => {
      if (!b) return;
      if (b.kind === K.Identifier) { if (b.text === REQ) hit = true; return; }
      if (b.kind === K.ObjectBindingPattern || b.kind === K.ArrayBindingPattern) {
        for (const e of b.elements) if (e.kind === K.BindingElement) pat(e.name);
      }
    };
    pat(name);
    return hit;
  };
  const declaresHere = (scope) => {
    if (ts.isFunctionLike(scope)) {
      if (scope.kind === K.FunctionExpression && scope.name && scope.name.text === REQ) return true;
      if ((scope.parameters || []).some((q) => bindsIn(q.name))) return true;
      return false;
    }
    if (scope.kind === K.CatchClause) {
      return !!scope.variableDeclaration && bindsIn(scope.variableDeclaration.name);
    }
    if ((scope.kind === K.ForStatement || scope.kind === K.ForInStatement
         || scope.kind === K.ForOfStatement) && scope.initializer
        && scope.initializer.kind === K.VariableDeclarationList) {
      return scope.initializer.declarations.some((d) => bindsIn(d.name));
    }
    const stmts = scope.kind === K.SourceFile || scope.kind === K.Block
      || scope.kind === K.ModuleBlock ? scope.statements
      : scope.kind === K.CaseBlock ? scope.clauses.flatMap((c) => c.statements) : null;
    if (!stmts) return false;
    for (const st of stmts) {
      if (ambient(st)) continue;
      if (st.kind === K.VariableStatement
          && st.declarationList.declarations.some((d) => bindsIn(d.name))) return true;
      // A body-less function (a TS overload signature) is stripped by
      // esbuild like `declare`: it shadows nothing.
      if (st.kind === K.FunctionDeclaration && !st.body) continue;
      if ((st.kind === K.FunctionDeclaration || st.kind === K.ClassDeclaration)
          && st.name && st.name.text === REQ) return true;
      if (st.kind === K.ImportDeclaration && st.importClause && !st.importClause.isTypeOnly) {
        const c = st.importClause;
        if (c.name && c.name.text === REQ) return true;
        const nb = c.namedBindings;
        if (nb && nb.kind === K.NamespaceImport && nb.name.text === REQ) return true;
        if (nb && nb.kind === K.NamedImports
            && nb.elements.some((e) => !e.isTypeOnly && e.name.text === REQ)) return true;
      }
    }
    return false;
  };
  const shadowed = (n) => {
    for (let a = n.parent; a; a = a.parent) if (declaresHere(a)) return true;
    return false;
  };
  const onRequire = (n) => {
    const p = n.parent;
    if (!p || p.kind === K.SourceFile) return;
    if (DECLARES.has(p.kind) && p.name === n) return;        // a declaration, not a reference
    if (KEYED.has(p.kind) && p.name === n) return;           // a key: x.require, { require: 1 }
    if (p.kind === K.QualifiedName && p.right === n) return;
    if (p.kind === K.BindingElement && p.propertyName === n) return;
    if ((p.kind === K.ImportSpecifier || p.kind === K.ExportSpecifier) && p.propertyName === n) return;
    if (p.kind === K.CallExpression && p.expression === n && !p.questionDotToken
        && literal(p.arguments[0])) return;                  // require('<literal>')
    if (shadowed(n)) return;
    requires.push({ line: line(n.getStart(sf)), text: p.getText(sf).slice(0, 200) });
  };
  const emit = (start, end) => {
    if (end <= start) return;
    nodes.push({ start: line(start), end: line(end - 1), text: text.slice(start, end) });
  };
  const visit = (n) => {
    if (n.kind === K.Identifier && n.text === FETCH) onFetchName(n);
    // `export { 'fetchPageData' as get } from`: a module name may be a string
    if (n.kind === K.StringLiteral && n.text === FETCH && n.parent
        && (n.parent.kind === K.ImportSpecifier || n.parent.kind === K.ExportSpecifier)) {
      onFetchName(n);
    }
    if (n.kind === K.ElementAccessExpression) onElementAccess(n);
    onModule(n);
    onEval(n);
    if (n.kind === K.Identifier && n.text === REQ) onRequire(n);
    if (n.kind === K.JsxText) {
      if (!n.containsOnlyTriviaWhiteSpaces) emit(n.pos, n.end);
    } else if (VISIBLE.has(n.kind)) {
      emit(n.getStart(sf), n.end);
    }
    ts.forEachChild(n, visit);
  };
  visit(sf);
  const locals = new Set(bindings.map((b) => b.local));
  if (locals.size) {
    const walk = (n) => {
      if (n.kind === K.Identifier && locals.has(n.text)) onUse(n);
      ts.forEachChild(n, walk);
    };
    walk(sf);
  }
  // A file the parser could not read has literals it never saw: no verdict.
  const d = (sf.parseDiagnostics || [])[0];
  const error = d ? `${line(d.start)}: ${ts.flattenDiagnosticMessageText(d.messageText, ' ')}` : null;
  results.push({ path: f.path, nodes, fetches, definitions, modules, computed,
                 bindings, exports: exportsOut, uses, evals, requires, error });
}
process.stdout.write(JSON.stringify(results));
"""


#: The repo files the portal ships to a reader, from the last
#: :func:`portal_shipped_files`: the bundle's inputs (a file outside the
#: portal tree it imports or a symlink points at is one of them) and the data
#: files its sources fetch at run time.
_SHIPPED: frozenset[Path] = frozenset()

#: Where a ``fetchPageData(name)`` file lives, relative to the repo root. The
#: bundles run in ``/assets/jsx-loader.html`` (docs/assets/jsx-loader.html),
#: and fetchPageData takes a bare file name, which the browser resolves
#: against that document: ``/assets/<name>``, i.e. ``docs/assets/<name>`` in
#: this repo (mkdocs publishes docs/, the da-portal image copies docs/assets/).
PORTAL_PAGE_DIR = "docs/assets"
#: fetchPageData's own check on *name* (api-fetch.js ``PAGE_DATA``).
_PAGE_DATA_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*\.(?:json|ya?ml)$")


@functools.cache
def _exemption_scope() -> frozenset[str]:
    return frozenset(fp.relative_to(REPO_ROOT).as_posix()
                     for fp in iter_files(FULL_SCAN_PATHS))


def in_exemption_scope(rel: str) -> bool:
    """True when *rel* is a file this lint reads in its widest scope
    (``--scope full``): an entry anywhere else can never cover a finding
    (``check_lint_exemptions.py`` refuses it). Raises
    :class:`ScopeUnavailable` when that scope cannot be listed."""
    return rel in _exemption_scope()


def is_portal_file(path: Path) -> bool:
    """True for a file the portal ships to a reader (#4457): one its bundle
    ships, wherever in the repo, or a data file it fetches at run time. In
    the scan only through the portal entry, and read through a parser, never
    line by line. A file under ``tools/portal`` that does not ship (its
    README, a test) is not one: a Markdown file there is read like any
    other."""
    return path.resolve() in _SHIPPED


class ScopeUnavailable(Exception):
    """The files to scan could not be listed: no verdict (exit 2)."""


# ── da-tools shipped text (DATOOLS_HELP_ROOT) ──────────────────────────────
#: The shipped tools whose text the scan reads, set by iter_files.
_HELP_FILES: frozenset[Path] = frozenset()


def is_help_file(path: Path) -> bool:
    """True for a shipped da-tools ``.py`` whose text the scan reads
    (through :func:`shipped_text_nodes`, never line by line)."""
    return path.resolve() in _HELP_FILES


def datools_shipped_python() -> list[Path]:
    """The ``.py`` files of the da-tools image's computed shipped set.
    Raises :class:`ScopeUnavailable` when the set does not compute."""
    from _shipped_set import ShippedSetError, compute_tree  # noqa: PLC0415
    try:
        return [REPO_ROOT / rel for rel in compute_tree(REPO_ROOT).python]
    except (ShippedSetError, OSError) as exc:
        raise ScopeUnavailable(
            f"the da-tools shipped set could not be computed, so its help was not "
            f"scanned: {exc}") from exc


def shipped_text_nodes(source: str) -> list[tuple[int, int, str]]:
    """``(line, end line, text)`` of every string a shipped tool can print
    (see DATOOLS_HELP_ROOT in the module docstring): each string literal
    that is not a docstring, the module docstring when the module names
    ``__doc__``, every docstring when it reads ``<obj>.__doc__``.
    A ``SyntaxError`` propagates: the caller reports it as no verdict."""
    tree = ast.parse(source)
    docstrings: list[ast.Constant] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)) and node.body:
            first = node.body[0]
            if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                    and isinstance(first.value.value, str)):
                docstrings.append(first.value)
    module_doc = (docstrings[0] if isinstance(tree, ast.Module) and docstrings
                  and tree.body and getattr(tree.body[0], "value", None) is docstrings[0]
                  else None)
    names_doc = any(isinstance(n, ast.Name) and n.id == "__doc__" for n in ast.walk(tree))
    reads_attr_doc = any(isinstance(n, ast.Attribute) and n.attr == "__doc__"
                         for n in ast.walk(tree))
    read_docs: set[int] = set()
    if reads_attr_doc:
        read_docs = {id(d) for d in docstrings}
    elif names_doc and module_doc is not None:
        read_docs = {id(module_doc)}
    skip = {id(d) for d in docstrings} - read_docs
    out: dict[int, tuple[int, int, str]] = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in skip:
            out[id(n)] = (n.lineno, n.end_lineno or n.lineno, n.value)
    return sorted(out.values())


def help_lines(path: Path) -> list[tuple[int, str]]:
    """``(line, text)`` for each line of each help string of *path*.
    Raises :class:`ScopeUnavailable` when the file cannot be read or parsed."""
    try:
        nodes = shipped_text_nodes(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, SyntaxError) as exc:
        raise ScopeUnavailable(f"{path}: its help text was not read ({exc})") from exc
    return [(start + offset, seg.rstrip("\r"))
            for start, _end, text in nodes
            for offset, seg in enumerate(text.split("\n"))]


class PortalParseUnavailable(ScopeUnavailable):
    """The portal could not be read: no verdict (exit 2)."""


def md_exclusion(rel: str) -> str | None:
    """The MARKDOWN_EXCLUDES reason that leaves repo path *rel* (POSIX) out of
    the Markdown scope, or None when it is scanned."""
    parts = rel.split("/")
    for kind, pattern, reason in MARKDOWN_EXCLUDES:
        if ((kind == "dir" and rel.startswith(pattern))
                or (kind == "segment" and pattern in parts[:-1])
                or (kind == "name" and fnmatch.fnmatchcase(_markdown_stem(parts[-1]), pattern))):
            return reason
    return None


#: Every Markdown suffix, any case: ``:(icase)`` (git's pathspec magic) and
#: no ``glob``, so ``*`` also crosses ``/``.
_MARKDOWN_PATHSPECS = tuple(f":(icase)*{suffix}" for suffix in MARKDOWN_SUFFIXES)


def tracked_markdown() -> list[Path]:
    """Every tracked ``.md`` file (``git ls-files``, the index: a file staged
    for the commit counts) outside MARKDOWN_EXCLUDES. Raises
    :class:`ScopeUnavailable` when git cannot list them, or lists none: an
    empty scope would read as a clean one."""
    try:
        proc = subprocess.run(["git", "ls-files", "-z", "--", *_MARKDOWN_PATHSPECS],
                              cwd=REPO_ROOT, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ScopeUnavailable(
            f"git ls-files could not run ({e}): the Markdown was not scanned") from None
    if proc.returncode != 0:
        raise ScopeUnavailable(
            f"git ls-files failed in {REPO_ROOT} "
            f"({proc.stderr.decode('utf-8', 'replace').strip()}): the Markdown was not scanned")
    rels = [r for r in proc.stdout.decode("utf-8").split("\0") if r]
    if not rels:
        raise ScopeUnavailable(
            f"git ls-files lists no .md file in {REPO_ROOT}: the Markdown was not scanned")
    return [REPO_ROOT / r for r in sorted(rels)
            if is_markdown(r) and md_exclusion(r) is None and (REPO_ROOT / r).is_file()]


#: The one definition of fetchPageData, relative to the portal: a
#: ``function fetchPageData`` anywhere else is another function by that name,
#: whose calls this lint would read as the real one's.
FETCH_MODULE = "src/interactive/tools/_common/api/api-fetch.js"
#: The function itself, by its exported name (the JS walk's ``FETCH``).
_FETCH_NAME = "fetchPageData"
#: How esbuild completes a relative import (build.mjs resolveExtensions).
_RESOLVE_SUFFIXES = ("", ".js", ".jsx", ".ts", ".tsx",
                     "/index.js", "/index.jsx", "/index.ts", "/index.tsx")
#: The bundles' own directory: a load site that only proves a directory
#: (``'../assets/dist/' + name + '.js'``) under it loads a bundle, whose
#: text is the bundle inputs, already in the scope.
PORTAL_BUNDLE_URL_DIR = "/assets/dist/"
#: Runtime-loaded files read here: JSON. A load under PORTAL_BUNDLE_URL_DIR
#: is build output and skipped (the Hub's and loader's dist/tool-registry.json,
#: built from docs/assets/tool-registry.yaml, whose published fields are
#: scanned at the source: registry_published_nodes, #4850).
_LOADED_DATA_SUFFIXES = (".json",)
#: The pages ``check_portal_asset_shipping.scan_files`` reads beside the
#: sources: the portal's HTML shells and loaders.
PORTAL_PAGE_SUFFIXES = (".html",)


#: The host pages' own scripts (#4984): what was inline in the pages.
PORTAL_PAGE_SCRIPTS = "tools/portal/src/pages/"


def is_scope_page(rel: str) -> bool:
    """A page whose load sites decide the portal's runtime data (the HTML
    ``check_portal_asset_shipping.scan_files`` reads), or one of the scripts
    a page loads from ``tools/portal/src/pages/`` (its inline code before
    #4984): not scanned itself, but an edit to it can move the scope, so the
    hooks fire on it."""
    if rel.startswith(PORTAL_PAGE_SCRIPTS) and rel.endswith(".js"):
        return True
    if not rel.endswith(PORTAL_PAGE_SUFFIXES):
        return False
    return rel.startswith(("docs/assets/", "docs/interactive/"))


def _resolve_import(src: Path, spec: str) -> Path | None:
    """The file relative import *spec* in *src* names, as esbuild completes
    it; None for a package import or a file that is not there."""
    if not spec.startswith("."):
        return None
    base = str(src.parent / spec)
    for suffix in _RESOLVE_SUFFIXES:
        cand = Path(base + suffix)
        if cand.is_file():
            return cand.resolve()
    return None


def _fetch_page_data_files(parsed: dict[Path, dict], unknown: list[str]) -> set[Path]:
    """The files the ``fetchPageData(...)`` calls in *parsed* read (#4465),
    appending to *unknown* every use whose file cannot be told."""
    out: set[Path] = set()
    page_dir = REPO_ROOT / PORTAL_PAGE_DIR
    canon = (PORTAL_DIR / FETCH_MODULE).resolve()
    # The modules a file reaches fetchPageData through (*fetch_modules*: its
    # definition, any module that re-exports from one of them, any module
    # that exports a binding of one's namespace), and the names each module
    # exports that are such a namespace (*ns_exports*).
    fetch_modules = {canon}
    ns_exports: dict[Path, set[str]] = {}

    def namespace_locals(path: Path, p: dict) -> dict[str, Path]:
        """The bindings in *path* that hold a fetch module's namespace (an
        ``import * as``, or a name a module exports as one: ``default`` only
        when that module's default export is such a namespace), with the
        module each points at."""
        out_: dict[str, Path] = {}
        for b in p["bindings"]:
            t = _resolve_import(path, b["spec"]) if b["spec"] is not None else None
            if t is None:
                continue
            if ((t in fetch_modules and b["imported"] == "*")
                    or b["imported"] in ns_exports.get(t, ())):
                out_[b["local"]] = t
        return out_

    grew = True
    while grew:
        grew = False
        for path, p in parsed.items():
            rp = path.resolve()
            names: set[str] = set()
            is_fetch = rp in fetch_modules
            ns_locals = namespace_locals(path, p)
            for e in p["exports"]:
                if e["spec"] is None:            # export { local } / export default local
                    if e["imported"] in ns_locals:
                        names.add(e["exported"])
                        is_fetch = True
                    continue
                t = _resolve_import(path, e["spec"])
                if t is None:
                    continue
                # A re-export holds fetchPageData only when it carries it:
                # `export *`, `export * as x`, `export { fetchPageData }`, or
                # a name that is itself such a namespace (`export { a } from`
                # a barrel with `export * as a from` api-fetch).
                # `export { apiFetch } from` api-fetch does not (#4570).
                if t in fetch_modules and (
                        e["imported"] in ("*all", "*", _FETCH_NAME)
                        or e["imported"] in ns_exports.get(t, ())):
                    is_fetch = True
                    if e["imported"] == "*":       # export * as x from
                        names.add(e["exported"])
                if e["imported"] == "*all":
                    names |= ns_exports.get(t, set()) - {"default"}
                elif e["imported"] in ns_exports.get(t, ()):
                    names.add(e["exported"])
            if is_fetch and rp not in fetch_modules:
                fetch_modules.add(rp)
                grew = True
            if not names <= ns_exports.get(rp, set()):
                ns_exports.setdefault(rp, set()).update(names)
                grew = True
    for path, p in parsed.items():
        rel = (path.relative_to(REPO_ROOT).as_posix()
               if path.is_relative_to(REPO_ROOT) else path.as_posix())
        # A fetch module's namespace may be read only as `ns.name` or
        # `ns['literal']` (fetchPageData through it is a fetch above); any
        # other use hands the namespace on where its calls cannot be read.
        ns_locals = namespace_locals(path, p)
        for u in p["uses"]:
            t = ns_locals.get(u["local"])
            if t is None:
                continue
            if u["member"] is None:
                unknown.append(f"{rel}:{u['line']}: {' '.join(u['text'].split())[:120]} "
                               "(the namespace of a module that holds fetchPageData, used "
                               "other than as ns.name or ns['literal'])")
            elif u["member"] in ns_exports.get(t, ()):
                unknown.append(f"{rel}:{u['line']}: {' '.join(u['text'].split())[:120]} "
                               "(a namespace that holds fetchPageData, reached through "
                               "another namespace)")
        for m in p["modules"]:
            if m["kind"] == "dynamic" and m["spec"] is None:
                # esbuild expands a template import() into every file it
                # can match: which module, and what is called in it, is
                # not in the code.
                unknown.append(f"{rel}:{m['line']}: {' '.join(m['text'].split())[:120]} "
                               "(loads a module whose name is not a literal at run time)")
            elif m["kind"] == "dynamic" \
                    and _resolve_import(path, m["spec"]) in fetch_modules:
                unknown.append(f"{rel}: loads {m['spec']!r} at run time, a module that "
                               "holds fetchPageData: what it calls through it cannot be told")
        for r in p["requires"]:
            unknown.append(f"{rel}:{r['line']}: {' '.join(r['text'].split())[:120]} "
                           "(require used other than as a direct call require('<literal>'): "
                           "what it loads is bundled and cannot be told)")
        for ev in p["evals"]:
            unknown.append(f"{rel}:{ev['line']}: {' '.join(ev['text'].split())[:120]} "
                           "(eval / Function: code built at run time, which no parser reads)")
        for d in p["definitions"]:
            if path.resolve() != canon:
                unknown.append(f"{rel}:{d['line']}: defines another fetchPageData "
                               f"(the portal's is {PORTAL_ROOT}/{FETCH_MODULE})")
        # x[k](...) in a file that can hold the fetchPageData module: which
        # function it calls cannot be told. An import() whose module is not
        # a literal may be that module.
        reaches = path.resolve() in fetch_modules or any(
            m["spec"] is None or _resolve_import(path, m["spec"]) in fetch_modules
            for m in p["modules"])
        if reaches:
            for c in p["computed"]:
                unknown.append(f"{rel}:{c['line']}: {' '.join(c['text'].split())[:120]} "
                               "(a call through a computed member, in a file that can "
                               "reach fetchPageData)")
        for f in p["fetches"]:
            where = f"{rel}:{f['line']}: {' '.join(f['text'].split())[:120]}"
            name = f["name"]
            if name is None:
                unknown.append(f"{where} (not a call with a string literal)")
            elif not _PAGE_DATA_RE.match(name):
                unknown.append(f"{where} (fetchPageData refuses {name!r})")
            elif not (page_dir / name).is_file():
                unknown.append(f"{where} ({PORTAL_PAGE_DIR}/{name} is not a file)")
            else:
                out.add((page_dir / name).resolve())
    return out


def _loaded_data_files(sources: list[Path], unknown: list[str]) -> set[Path]:
    """The JSON files under ``/assets/`` that the portal's pages and shipped
    *sources* load at run time, read off their load sites by
    ``check_portal_asset_shipping`` (``fetch(...)``, ``fetchPageData(...)``,
    ``<script src>`` ...; the Hub's and jsx-loader's ``fetch('flows.json')``
    among them), appending to *unknown* every load site whose URL cannot be
    told and that lint has not registered as not an asset.

    The pages' own scripts (``tools/portal/src/pages``, :mod:`_lib_portal_pages`)
    count as the pages: they are what used to be inline in them (#4984).
    The sources are the bundle inputs only: a source no entry imports never
    ships, and its loads never run. The pages are the HTML files that lint
    reads (``scan_files``: ``docs/assets/**.html``, ``docs/interactive/**.html``)
    as they are on disk, an untracked one included: the Dockerfile copies the
    directories, and a page too many only adds loads to read (or exit 2)."""
    out: set[Path] = set()
    assets = REPO_ROOT / PORTAL_PAGE_DIR
    pages = [p for p in _asset_shipping.scan_files(REPO_ROOT)
             if p.suffix.lower() in PORTAL_PAGE_SUFFIXES]
    # The pages' own scripts (#4984): what was inline in them, so their loads
    # (the Hub's and jsx-loader's fetch('flows.json')) resolve against the
    # page that loads them.
    try:
        pages += sorted({s for p in pages for s in _lib_portal_pages.page_scripts(p, REPO_ROOT)})
    except _lib_portal_pages.PortalPagesError as e:
        raise PortalParseUnavailable(str(e)) from e
    page_set = set(pages)
    for path in sorted(page_set | {s for s in sources if s.is_relative_to(REPO_ROOT)}):
        rel = path.relative_to(REPO_ROOT).as_posix()
        # A bundle input runs in /assets/jsx-loader.html wherever it sits in
        # the repo (#4570: one outside tools/portal/ and docs/ had no page
        # base and raised); a page resolves against itself.
        base = None if path in page_set else _asset_shipping.ASSETS_URL
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError) as e:
            unknown.append(f"{rel}: cannot be read as UTF-8 ({e})")
            continue
        try:
            refs = _asset_shipping.extract_references(rel, text, base=base)
        except _asset_shipping.TokenizerUnfit as e:
            raise PortalParseUnavailable(str(e)) from e
        for expr, url in refs:
            if not url:
                if f"{rel}::{expr}" not in _asset_shipping.EXEMPTIONS:
                    unknown.append(f"{rel}: loads `{' '.join(expr.split())[:120]}`, "
                                   "a URL that cannot be told")
            elif url.endswith("/"):
                if url != PORTAL_BUNDLE_URL_DIR:
                    unknown.append(f"{rel}: loads a file assembled at run time under {url}")
            elif url.startswith(PORTAL_BUNDLE_URL_DIR):
                # Build output, not a repo file (gitignored, #3738): whether
                # it is on disk depends on whether a build ran, so it cannot
                # decide the scope. Its text is the bundle inputs' and, for
                # dist/tool-registry.json, the published fields of
                # docs/assets/tool-registry.yaml (in the scope through
                # portal_shipped_files, #4850).
                continue
            elif url.lower().endswith(_LOADED_DATA_SUFFIXES):
                f = assets / url[len(_asset_shipping.ASSETS_URL):]
                if f.is_file():   # a dangling reference shows nothing
                    out.add(f.resolve())
    return out


def runtime_data_files(sources: list[Path]) -> list[Path]:
    """The data files the portal reads at run time and shows (#4465): those
    its *sources* name in ``fetchPageData(...)`` (``PORTAL_PAGE_DIR/<name>``,
    off their syntax tree), and the JSON its pages and sources load from
    ``/assets/`` (:func:`_loaded_data_files`). Raises
    :class:`PortalParseUnavailable` for a use whose file cannot be read off
    the code: a fetchPageData argument that is not a string literal, an
    alias, the function passed as a value, another function by that name, a
    call through ``x[k]`` in a file that can reach it, the namespace of a
    module that holds it used other than as ``ns.name`` / ``ns['literal']``
    (an allowlist), such a module loaded by ``import()`` / ``require()``,
    an ``import()`` / ``require()`` whose module is not a literal, ``eval``
    or ``Function`` called by name, ``require`` used other than as a direct
    ``require('<literal>')`` call (anywhere in a shipped source), a name fetchPageData
    itself refuses or with no file behind it, a load site whose URL cannot
    be told. The lint cannot tell what that shows a reader."""
    unknown: list[str] = []
    out = _fetch_page_data_files(_parse_sources(sources), unknown)
    out |= _loaded_data_files(sources, unknown)
    if unknown:
        raise PortalParseUnavailable(
            "the data file a runtime load reads cannot be told from the code: "
            + "; ".join(unknown)
            + f"\nwrite fetchPageData('<file>') with the name of a file in {PORTAL_PAGE_DIR}/;"
              " the portal's runtime data was not scanned")
    return sorted(out)


def portal_shipped_files() -> list[Path]:
    """The repo files the portal ships to a reader (the scan's portal scope),
    wherever in the repo they live: its production bundle's inputs, the
    data files those sources fetch at run time (:func:`runtime_data_files`),
    and the tool registry, whose published fields the build writes to
    dist/tool-registry.json and defines into the bundles (#4850; only those
    are read: :func:`registry_published_nodes`). Raises
    :class:`PortalParseUnavailable` when they cannot be listed: an empty
    scope would read as a clean one."""
    global _SHIPPED
    _PUBLISHED.clear()
    try:
        files = _lib_portal_bundle.shipped_files(PORTAL_DIR, repo_root=REPO_ROOT)
    except _lib_portal_bundle.PortalBundleUnavailable as e:
        raise PortalParseUnavailable(f"{e}\nthe portal ({PORTAL_ROOT}) was not scanned") from None
    data = runtime_data_files([f for f in files if f.suffix.lower() in PORTAL_SOURCE_SUFFIXES])
    bundled = set(files)
    files = files + [d for d in data if d not in bundled]
    registry, published = published_registry(PORTAL_DIR)
    if registry not in set(files):
        # A registry the portal also loads whole is read whole; otherwise
        # only what the build publishes of it.
        _PUBLISHED[registry] = published
        files.append(registry)
    _SHIPPED = frozenset(files)
    return files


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


#: A scanner a multi-line YAML scalar is judged with: a string's hits, each
#: comparable (hashable). :func:`_scalar_text_nodes` asks it whether folding
#: the lines joins a hit no line holds alone. Layer 1's own (:func:`scan_line`)
#: is the default; Layer 2 passes its glossary's, whose templates Layer 1's
#: PATTERNS need not know (#4880).
Scan = Callable[[str], Iterable[Hashable]]


def yaml_string_nodes(text: str, *, scan: Scan | None = None,
                      ) -> list[tuple[int, int, str]]:
    """Every string scalar of a YAML document, keys included (the reason is
    :func:`json_string_nodes`'), as ``(line, line, text)`` nodes at the line
    each piece stands on. Numbers, booleans, null and the structure are not
    text. Raises ``ValueError`` for text that is not YAML.

    A plain, literal (``|``) or folded (``>``) scalar has no escapes, so its
    source lines are its text: each is a node at its own line. A quoted one
    may (``"a\\nb"``): its value, newlines joined by spaces, is one node at
    the line it starts on — as is a folded value whose match spans lines,
    a match as *scan* (:data:`Scan`) finds it."""
    import yaml  # noqa: PLC0415 - only a portal that ships YAML needs it
    docs = _compose_yaml(text)
    lines = text.split("\n")
    out: list[tuple[int, int, str]] = []
    seen: set[int] = set()
    stack = [d for d in docs if d is not None]
    while stack:
        node = stack.pop()
        if id(node) in seen:          # an alias is the node it names
            continue
        seen.add(id(node))
        if isinstance(node, yaml.ScalarNode):
            if node.tag != "tag:yaml.org,2002:str":
                continue
            out.extend(_scalar_text_nodes(node, lines, scan))
        elif isinstance(node, yaml.SequenceNode):
            stack.extend(node.value)
        elif isinstance(node, yaml.MappingNode):
            for k, v in node.value:
                stack.extend((k, v))
    return sorted(out)


def _compose_yaml(text: str) -> list:
    """The node trees of *text*, a repeated key refused (#4111). Raises
    ``ValueError`` for text that is not YAML."""
    import yaml  # noqa: PLC0415
    from _lib_yaml_strict import strict_compose_all  # noqa: PLC0415
    try:
        return strict_compose_all(text)
    except yaml.YAMLError as e:   # a repeated key included
        raise ValueError(str(e)) from None


def _scalar_text_nodes(node, lines: list[str], scan: Scan | None = None,
                       ) -> list[tuple[int, int, str]]:
    """One YAML scalar's text as :func:`yaml_string_nodes` reads it. The
    folded value is a node too when *scan* (default :func:`scan_line`) finds
    a hit in it that no source line holds: judged with the caller's scanner,
    not Layer 1's, or a name only Layer 2 knows split over two lines would be
    read by nobody (#4880)."""
    if scan is None:
        scan = scan_line
    out: list[tuple[int, int, str]] = []
    first, last = node.start_mark.line, node.end_mark.line
    # a block scalar's first line is its header (`| # note`), not text
    body = first + 1 if node.style in ("|", ">") else first
    if node.style in (None, "|", ">") and last > first:
        raw: set[Hashable] = set()
        for i in range(body, min(last, len(lines) - 1) + 1):
            seg = lines[i]
            if i == last:
                seg = seg[:node.end_mark.column]
            if i == first:
                seg = seg[node.start_mark.column:]
            out.append((i + 1, i + 1, seg))
            raw.update(scan(seg))
        # folding joins lines: a name split over two is one only in the value
        joined = node.value.replace("\n", " ")
        if not set(scan(joined)) <= raw:
            out.append((first + 1, first + 1, joined))
    else:
        out.append((first + 1, first + 1, node.value.replace("\n", " ")))
    return out


# ── the tool registry's published text (#4850) ─────────────────────────────
#: The node driver that asks the build what it publishes of the registry:
#: ``publicRegistry(loadRegistry(), loadHubSections())`` from
#: tools/portal/registry-entries.mjs, the same call build.mjs makes for
#: dist/tool-registry.json (whose ``roles`` the bundles also get through
#: registryDefines). The fields (PUBLIC_FIELDS) and sections (HUB_SECTIONS)
#: are the build's, read at run time: none is listed here.
PUBLISHED_REGISTRY_DRIVER = r"""
import { pathToFileURL } from 'node:url';
import { join } from 'node:path';
const m = await import(pathToFileURL(join(process.env.DA_PORTAL_DIR, 'registry-entries.mjs')).href);
const published = m.publicRegistry(m.loadRegistry(), m.loadHubSections());
process.stdout.write(JSON.stringify({ file: m.REGISTRY_FILE, published }));
"""

#: {registry file: what the build publishes of it}, set by portal_shipped_files.
_PUBLISHED: dict[Path, dict] = {}


def published_registry(portal_dir: Path = PORTAL_DIR) -> tuple[Path, dict]:
    """The registry file (registry-entries.mjs ``REGISTRY_FILE``) and what the
    build publishes of it (``publicRegistry``). Raises
    :class:`PortalParseUnavailable` when node cannot tell: the registry's
    published text would go unscanned."""
    node = _lib_engine.locate("node")
    if isinstance(node, _lib_engine.NoVerdict):
        raise PortalParseUnavailable(
            f"{node.reason}; the tool registry's published text was not scanned")
    portal = str(portal_dir.resolve())
    result = _lib_engine.run(node, "published-registry",
                             ["--input-type=module", "-e", PUBLISHED_REGISTRY_DRIVER],
                             env=dict(os.environ, DA_PORTAL_DIR=portal), cwd=portal,
                             timeout=120, no_stdin=True)
    if isinstance(result, _lib_engine.NoVerdict):
        raise PortalParseUnavailable(
            f"{result.message()}\nthe tool registry's published text was not scanned")
    return Path(result.data["file"]).resolve(), result.data["published"]


def _published_strings(value) -> int:
    """How many strings *value* (JSON) holds, object keys included."""
    if isinstance(value, str):
        return 1
    if isinstance(value, list):
        return sum(_published_strings(v) for v in value)
    if isinstance(value, dict):
        return sum(1 + _published_strings(v) for v in value.values())
    return 0


def registry_published_nodes(text: str, published: dict, *, scan: Scan | None = None,
                             ) -> list[tuple[int, int, str]]:
    """The text of the registry *text* that the build publishes, as
    :func:`yaml_string_nodes` reads it: each YAML scalar that stands where
    *published* (``publicRegistry``'s output) holds a string, keys included.
    What is not published (``file:``, ``shell:``, comments) is not read.

    Which scalars are text is the build's call, not PyYAML's: a scalar
    js-yaml reads as a string (``yes``) is read here too. Raises
    ``ValueError`` for text that is not YAML, and when the scalars found are
    not every published string (a merge key, a non-string key): the lint's
    walk does not see what the build ships. *scan* is
    :func:`yaml_string_nodes`'."""
    import yaml  # noqa: PLC0415
    docs = [d for d in _compose_yaml(text) if d is not None]
    if len(docs) != 1:
        raise ValueError(f"{len(docs)} YAML documents, not one")
    lines = text.split("\n")
    out: list[tuple[int, int, str]] = []
    found = 0

    def walk(node, pub) -> None:
        nonlocal found
        if isinstance(node, yaml.MappingNode) and isinstance(pub, dict):
            for k, v in node.value:
                key = k.value if isinstance(k, yaml.ScalarNode) else None
                if key in pub:
                    found += 1
                    out.extend(_scalar_text_nodes(k, lines, scan))
                    walk(v, pub[key])
        elif isinstance(node, yaml.SequenceNode) and isinstance(pub, list):
            for v, p in zip(node.value, pub):
                walk(v, p)
        elif isinstance(node, yaml.ScalarNode) and isinstance(pub, str):
            found += 1
            out.extend(_scalar_text_nodes(node, lines, scan))

    walk(docs[0], published)
    want = _published_strings(published)
    if found != want:
        raise ValueError(f"the build publishes {want} string(s) of it and {found} were "
                         "found in the YAML (a merge key or a non-string key?)")
    return sorted(out)


def extract_visible_text(paths: list[Path], *, portal_dir: Path = PORTAL_DIR,
                         scan: Scan | None = None,
                         ) -> dict[Path, list[tuple[int, int, str]]]:
    """Every user-visible piece of text of each shipped portal file in
    *paths*, as ``(start_line, end_line, text)``: a source's literals and
    JSX text (the TypeScript parser), a JSON or YAML file's strings; of the
    tool registry, only what the build publishes
    (:func:`registry_published_nodes`).

    *scan* (:data:`Scan`, default Layer 1's :func:`scan_line`) is the
    scanner a multi-line YAML scalar's folded value is judged with
    (:func:`_scalar_text_nodes`): a caller with other patterns passes its
    own. A source's or a JSON file's nodes do not depend on it.

    Raises :class:`PortalParseUnavailable` when node or the portal's
    typescript is missing, the run does not cover every file, a file cannot
    be read as UTF-8 (esbuild reads it as UTF-8 and ships it all the same:
    unread is unscanned, not clean), a JSON / YAML file is not JSON / YAML,
    or a file is of
    a type nothing here reads."""
    out: dict[Path, list[tuple[int, ...]]] = {}
    sources: list[Path] = []
    for p in paths:
        suffix = p.suffix.lower()
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError) as e:
            raise PortalParseUnavailable(
                f"{p.as_posix()} ships in the portal bundle and cannot be read as UTF-8 "
                f"({e}): its text was not scanned") from None
        published = _PUBLISHED.get(p.resolve())
        if published is not None:
            try:
                out[p] = registry_published_nodes(text, published, scan=scan)
            except ValueError as e:
                raise PortalParseUnavailable(
                    f"{p.as_posix()}: its published text cannot be read ({e}): "
                    "it was not scanned") from None
            continue
        if suffix == PORTAL_JSON_SUFFIX:
            try:
                out[p] = json_string_nodes(text)
            except ValueError as e:
                raise PortalParseUnavailable(
                    f"{p.as_posix()} is not JSON ({e}): its strings were not scanned") from None
            continue
        if suffix in PORTAL_YAML_SUFFIXES:
            try:
                out[p] = yaml_string_nodes(text, scan=scan)
            except ValueError as e:
                raise PortalParseUnavailable(
                    f"{p.as_posix()} is not YAML ({e}): its strings were not scanned") from None
            continue
        if suffix not in PORTAL_SOURCE_SUFFIXES:
            raise PortalParseUnavailable(
                f"{p.as_posix()} ships in the portal bundle, and nothing here reads a "
                f"{suffix or 'suffix-less'} file: its text was not scanned")
        sources.append(p)
    for p, parsed in _parse_sources(sources, portal_dir=portal_dir).items():
        out[p] = parsed["nodes"]
    return out


#: Parse results by (portal, path, text), so the scope (fetchPageData) and
#: the scan (visible text) start node once for the same files.
_PARSE_CACHE: dict[tuple[str, str, str], dict] = {}


def _parse_sources(paths: list[Path], *, portal_dir: Path = PORTAL_DIR) -> dict[Path, dict]:
    """``{path: {"nodes": [(start, end, text)], "fetches": [...]}}`` for each
    portal source in *paths*, through the TypeScript parser (NODE_DRIVER)
    that *portal_dir*'s lockfile pins. Raises :class:`PortalParseUnavailable`
    as :func:`extract_visible_text` documents."""
    portal = str(portal_dir.resolve())
    out: dict[Path, dict] = {}
    todo: list[dict] = []
    by_label: dict[str, tuple[Path, str]] = {}
    for p in paths:
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError) as e:
            raise PortalParseUnavailable(
                f"{p.as_posix()} ships in the portal bundle and cannot be read as UTF-8 "
                f"({e}): its text was not scanned") from None
        cached = _PARSE_CACHE.get((portal, p.as_posix(), text))
        if cached is not None:
            out[p] = cached
            continue
        by_label[p.as_posix()] = (p, text)
        todo.append({"path": p.as_posix(), "source": text})
    if not todo:
        return out
    node = _lib_engine.locate("node")
    if isinstance(node, _lib_engine.NoVerdict):
        raise PortalParseUnavailable(
            f"{node.reason}; the portal sources under {PORTAL_ROOT} were not scanned")
    env = dict(os.environ, DA_PORTAL_DIR=portal)
    result = _lib_engine.run(node, "visible-text",
                             ["--input-type=module", "-e", NODE_DRIVER],
                             stdin_text=json.dumps(todo), env=env, timeout=180,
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
        p, text = by_label[r["path"]]
        parsed = {"nodes": [(n["start"], n["end"], n["text"]) for n in r["nodes"]],
                  "fetches": r["fetches"], "definitions": r["definitions"],
                  "modules": r["modules"], "computed": r["computed"],
                  "bindings": r["bindings"], "exports": r["exports"], "uses": r["uses"],
                  "evals": r["evals"], "requires": r["requires"]}
        _PARSE_CACHE[(portal, r["path"], text)] = parsed
        out[p] = parsed
    return out


def scan_nodes(nodes: list[tuple[int, int, str]]) -> list[tuple[int, str, str, str]]:
    """The patterns over each ``(start, end, text)`` node, line by line, at
    its line in the file. Every node counts, in diff mode too (#4402: a
    shipped portal file is read whole)."""
    out: list[tuple[int, str, str, str]] = []
    for start, _end, text in nodes:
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
    """The files under *scan_paths*, each once. The portal entry stands for
    the files the portal ships (:func:`portal_shipped_files`), the Markdown
    entry for every tracked ``.md`` outside MARKDOWN_EXCLUDES
    (:func:`tracked_markdown`); a directory entry adds its other files. Raises
    :class:`ScopeUnavailable` when either list cannot be had."""
    global _SHIPPED, _HELP_FILES
    allowlist_paths = {(REPO_ROOT / rel).resolve() for rel in CODENAME_SUBJECT_FILES}
    # First, so a shipped file elsewhere in the repo is not also read as a
    # line-by-line file by another entry.
    if any(e.rstrip("/") == PORTAL_ROOT for e in scan_paths):
        shipped = portal_shipped_files()
    else:
        shipped, _SHIPPED = [], frozenset()
    out: list[Path] = []
    seen: set[Path] = set()

    root = REPO_ROOT.resolve()

    def add(f: Path) -> None:
        r = f.resolve()
        if r not in seen and r not in allowlist_paths:
            seen.add(r)
            # The file, not a link to it (#4570): diff mode asks git for the
            # lines added to the path it is given, and a link's are its
            # target string. A target outside the repo has no diff to ask
            # for; it keeps the path it was reached by.
            out.append(r if r.is_relative_to(root) else f)

    if any(e.rstrip("/") == DATOOLS_HELP_ROOT for e in scan_paths):
        help_files = datools_shipped_python()
        _HELP_FILES = frozenset(f.resolve() for f in help_files)
    else:
        help_files, _HELP_FILES = [], frozenset()

    for entry in scan_paths:
        if entry.rstrip("/") == PORTAL_ROOT:
            for f in shipped:
                add(f)
            continue
        if entry.rstrip("/") == DATOOLS_HELP_ROOT:
            for f in help_files:
                add(f)
            continue
        if entry == MARKDOWN_ROOT:
            for f in tracked_markdown():
                if not is_portal_file(f):
                    add(f)
            continue
        p = REPO_ROOT / entry
        if not p.exists():
            continue
        children = [p] if p.is_file() else sorted(p.rglob("*"))
        for child in children:
            if not child.is_file():
                continue
            if child.name in SKIP_FILE_NAMES:
                continue
            if child.suffix.lower() in SKIP_EXT:
                continue
            # Markdown is in scope through MARKDOWN_ROOT only (#4457), so
            # MARKDOWN_EXCLUDES hold whatever entry reaches a file.
            if is_markdown(child.name):
                continue
            # The portal is in scope only through its own entry: what it
            # ships, not what its tree holds (#4402); a shipped file
            # elsewhere is read through the parser, from that entry.
            if is_portal_file(child):
                continue
            add(child)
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


def main() -> int:
    parser = ToolArgumentParser(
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
        help="default: every tracked .md but the excluded categories, the CLI help, "
             "the portal. full: also the other files under helm/ and tests/.",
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
    args = parser.parse_args()

    try:
        exemptions = LintExemptions("codename-leak", scope="full")
    except ExemptionFileError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    scan_paths = FULL_SCAN_PATHS if args.scope == "full" else DEFAULT_SCAN_PATHS
    try:
        files = iter_files(scan_paths)
    except ScopeUnavailable as e:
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

    # Shipped portal files are parsed (#4369, #4402) and read whole in diff
    # mode too: a file this PR first imports into the bundle may carry an old
    # codename on lines it never touched, and it ships all the same. The
    # same scope Layer 2 reads; the portal is clean, so a PR that does not
    # touch it pays the parse only.
    try:
        portal_nodes = extract_visible_text([fp for fp in files if is_portal_file(fp)])
    except PortalParseUnavailable as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    # Collect findings
    findings: list[tuple[str, int, str, str, str]] = []
    exempted: list[tuple[str, int, str, str]] = []
    read_whole: set[str] = set()
    for fp in files:
        rel = fp.relative_to(REPO_ROOT).as_posix()
        if is_portal_file(fp) or is_help_file(fp) or args.full_scan:
            read_whole.add(rel)
        if is_portal_file(fp):
            hits = scan_nodes(portal_nodes[fp])
        elif is_help_file(fp):
            try:
                lines = help_lines(fp)
            except ScopeUnavailable as e:
                print(f"ERROR: {e}", file=sys.stderr)
                return EXIT_CALLER_ERROR
            hits = [(i, label, match, seg.strip())
                    for i, seg in lines for label, match in scan_line(seg)]
        else:
            hits = scanner(fp)
        for line_no, label, match, snippet in hits:
            ex = exemptions.exempt(rel, snippet)
            if ex:
                exempted.append((rel, line_no, match, ex.reason))
            else:
                findings.append((rel, line_no, label, match, snippet))
    stale = exemptions.unmatched(read_whole)

    # Emit
    for rel, line_no, label, match, snippet in findings:
        print(f"  {rel}:{line_no}: [{label}] '{match}' — {snippet[:120]}")
    for rel, line_no, match, reason in exempted:
        print(f"  EXEMPTED {rel}:{line_no}: '{match}' — {reason}")
    if stale:
        print(stale_message(stale))

    total = len(findings)
    if total == 0 and not stale:
        print(
            f"OK no codename leaks in {len(files)} file(s) "
            f"(mode={scan_mode}, scope={args.scope})."
        )
        return EXIT_OK
    if total == 0:
        print("\nFAIL stale exemption(s) in lint-exemptions.toml (see above).")
        return EXIT_VIOLATION if args.ci else EXIT_OK

    print(
        f"\nFAIL {total} codename leak(s) (mode={scan_mode}, scope={args.scope}).\n"
        f"  Codenames (Phase .c / Track A / TD-NNN / PR-N / S#NN / HA-NN /\n"
        f"  letter-id like C-12) belong only in CHANGELOG.md, docs/internal/**\n"
        f"  and the other MARKDOWN_EXCLUDES categories — never in user-facing\n"
        f"  surfaces. Replace with feature names\n"
        f"  or version labels.\n"
        f"\n"
        f"  If a finding is intentional, add an entry to lint-exemptions.toml\n"
        f"  (lint = \"codename-leak\", path, match = text from the reported line that\n"
        f"  is unique in the file, reason). See docs/internal/lint-policy.md §5."
        + (
            "\n\n  A portal hit is reported whatever this PR changed: every file the\n"
            "  portal bundle ships is checked whole, in diff mode too (a file first\n"
            "  imported here ships all of its old text). By design."
            if any(is_portal_file(REPO_ROOT / rel) for rel, *_ in findings) else ""
        )
    )
    return EXIT_VIOLATION if args.ci else EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
