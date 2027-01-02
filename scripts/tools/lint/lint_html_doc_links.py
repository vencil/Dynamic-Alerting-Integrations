#!/usr/bin/env python3
"""lint_html_doc_links.py — Raw HTML doc-link validator for MkDocs output.

Why this exists
---------------
``check_doc_links.py`` scans Markdown only. Raw HTML files embedded under
``docs/`` (notably ``docs/interactive/*.html``) have historically slipped
through because they author links assuming **two incompatible mental models**
at once:

1. **GitHub repo browsing** — treats ``docs/`` as a real folder, so
   ``../../docs/foo.md`` works.
2. **MkDocs rendered site** — flattens ``docs/`` into the site root and
   (with ``use_directory_urls: true``) rewrites ``foo.md`` → ``foo/``.

With GH Pages subpath deployment (``/Dynamic-Alerting-Integrations/``),
``../../`` from ``interactive/index.html`` escapes the project root entirely
and lands at ``https://vencil.github.io/`` → 404.

This linter catches that class of bug in raw ``.html`` files under ``docs/``.

Rules enforced
--------------
For every ``href=`` / ``src=`` attribute in ``docs/**/*.html`` and in the
portal source (``tools/portal/src/**/*.{js,jsx}``: the page scripts and the
tools, which run in ``/assets/jsx-loader.html``):

- **R1** — Forbid ``../../`` (two-level parent). From any file under
  ``docs/interactive/`` or ``docs/getting-started/``, two levels up exits the
  site root. Use ``../<name>/`` (single level) or an external URL instead.

- **R2** — Forbid ``.md`` extensions in ``href``. MkDocs with
  ``use_directory_urls: true`` rewrites ``foo.md`` → ``foo/``. Raw HTML must
  use the rewritten form.

- **R3** — Forbid ``docs/`` prefix. After MkDocs build, ``docs/`` becomes
  the site root; any link starting with ``docs/`` is wrong.

- **R4** — Forbid links to top-level repo files that are not MkDocs pages
  (``README.md``, ``CLAUDE.md``, ``LICENSE``). They should point to the
  external GitHub URL instead.

- **R5** — A documentation page is linked by its full site URL
  (``mkdocs.yml`` ``site_url``), not by a relative path: the da-portal image
  serves the same files without the documentation site, and nginx there
  answers a missing path with the Hub.

And for every URL written in those files, in an attribute or not:

- **R6** — A documentation-site URL or a ``blob/main`` URL of this repo
  (also as ``${REPO_BASE}/<path>``) names something that exists, and so does
  a ``docs/….md`` path written as text. A path that is computed
  (``rule-pack-${pack}.yaml``) is not checked.

Whitelist
---------
- External URLs (``http://``, ``https://``, ``mailto:``, ``//``)
- Fragment-only (``#anchor``)
- Data URIs (``data:``)
- Asset paths kept as-is (``../assets/``, ``assets/``, ``img/``)

Usage
-----
::

    python3 scripts/tools/lint/lint_html_doc_links.py          # report mode
    python3 scripts/tools/lint/lint_html_doc_links.py --ci      # exit 1 on failures
    python3 scripts/tools/lint/lint_html_doc_links.py --verbose # show all links

Exit codes
----------
- ``0`` — clean or report-only mode
- ``1`` — violations found and ``--ci`` flag set
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path
import os

# Pull `try_utf8_stdout` from the shared compat lib at scripts/tools/.
# Migrated in #489 Phase B (was missing encoding setup → would crash on
# legacy Windows cp950/cp936 consoles when printing emoji to stdout).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_portal_pages import PortalPagesError, page_scripts  # noqa: E402  (#4984)
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DOCS_ROOT = PROJECT_ROOT / "docs"

PORTAL_SRC = PROJECT_ROOT / "tools" / "portal" / "src"
REPO_BLOB = "https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/"
_SITE_URL_RE = re.compile(r"^site_url:\s*(\S+)\s*$", re.MULTILINE)
# The rest of a URL: up to a quote, a space, or what closes the markup.
_URL_TAIL = r"([^\s\"'`<>)）]*)"
# Relative targets that are files the portal ships, not documentation pages.
_SHIPPED_RE = re.compile(r"(?:^|/)(?:assets|interactive|img)/|^\.?/?$|\.\w+$")

# Attribute extractor: href="..." or src="..." (single or double quote)
#: A repo path to a document that is not the tail of a URL or a longer path.
_DOC_PATH_RE = re.compile(r"(?<![\w./}-])docs/[\w./-]+\.md\b")
_ATTR_RE = re.compile(r"""(?:href|src)\s*=\s*["']([^"']+)["']""", re.IGNORECASE)

# Top-level repo files not published by MkDocs (README.md excluded via
# mkdocs.yml exclude_docs). Linking to these with a relative path is wrong.
_REPO_ONLY_FILES = {
    "README.md",
    "README.en.md",
    "CLAUDE.md",
    "LICENSE",
    "LICENSE.md",
    "CONTRIBUTING.md",
}


@dataclass
class Violation:
    """A single rule violation found in a raw HTML file under docs/."""

    path: str
    line: int
    rule: str
    target: str
    hint: str


def _is_external_or_anchor(target: str) -> bool:
    """True if the target is external, a fragment, or a data URI — skip."""
    t = target.strip()
    if not t:
        return True
    if t.startswith(("http://", "https://", "mailto:", "tel:", "ftp://", "//", "data:", "#")):
        return True
    return False


def _check_target(target: str) -> list[tuple[str, str]]:
    """Return list of (rule_id, hint) violations for a single target."""
    issues: list[tuple[str, str]] = []

    if _is_external_or_anchor(target):
        return issues

    # Strip query / fragment for analysis
    clean = target.split("#", 1)[0].split("?", 1)[0]
    if not clean:
        return issues

    # R1: two-level parent escape
    if "../../" in clean:
        issues.append((
            "R1",
            "'../../' escapes site root under GH Pages subpath. "
            "Use single-level '../<name>/' or an external https:// URL.",
        ))

    # R2: .md extension
    if re.search(r"\.md(?:/|$)", clean):
        issues.append((
            "R2",
            "MkDocs with use_directory_urls rewrites '.md' → '/'. "
            "Use '<name>/' (trailing slash) instead of '<name>.md'.",
        ))

    # R3: docs/ prefix
    if re.match(r"^(?:\./)?docs/", clean) or "/docs/" in clean:
        issues.append((
            "R3",
            "'docs/' is the MkDocs site root after build. "
            "Drop the 'docs/' prefix from the link target.",
        ))

    # R4: linking to repo-only top-level files
    # Match basenames that appear at the tail of the path.
    basename = clean.rstrip("/").split("/")[-1]
    if not issues and "${" not in clean and not _SHIPPED_RE.search(clean):
        issues.append((
            "R5",
            "The da-portal image serves this file without the documentation site. "
            "Link the page by its full site URL (mkdocs.yml site_url).",
        ))

    if basename in _REPO_ONLY_FILES:
        issues.append((
            "R4",
            f"'{basename}' is not published by MkDocs. Use the external GitHub URL: "
            f"'https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/{basename}'.",
        ))

    return issues


def site_url() -> str:
    """The documentation site's base URL, from mkdocs.yml, ending in ``/``."""
    m = _SITE_URL_RE.search((PROJECT_ROOT / "mkdocs.yml").read_text(encoding="utf-8"))
    if not m:
        raise PortalPagesError("mkdocs.yml has no `site_url:`")
    return m.group(1).rstrip("/") + "/"


def _site_page_exists(page: str) -> bool:
    """True if the documentation site serves *page* (a path under site_url)."""
    lang = ""
    if page == "en" or page.startswith("en/"):
        lang, page = ".en", page[3:]
    if page.startswith("assets/dist/"):  # build output, not in git (#3738)
        return True
    root = DOCS_ROOT
    if page.startswith("rule-packs/"):  # scripts/mkdocs/rule_packs_bridge.py
        root = PROJECT_ROOT
    stem = page.strip("/")
    if not stem:
        return (root / f"index{lang}.md").is_file()
    if not page.endswith("/") and Path(stem).suffix:
        return (root / stem).is_file()
    return any((root / c).is_file() for c in (
        f"{stem}{lang}.md", f"{stem}/index{lang}.md",
        f"{stem}/README{lang}.md", f"{stem}/index.html"))


def _check_urls(text_line: str, site: str) -> list[tuple[str, str, str]]:
    """R6: (rule, target, hint) for each URL that names nothing."""
    out: list[tuple[str, str, str]] = []

    def found(prefix: str) -> list[str]:
        # A bare base (`REPO_BASE = '…/blob/main'`) has no path to check.
        return re.findall(re.escape(prefix) + _URL_TAIL, text_line)

    for tail in found(site):
        page = re.split(r"[?#]", tail, maxsplit=1)[0]
        if "${" not in page and not _site_page_exists(page):
            out.append(("R6", site + tail, "The documentation site has no such page."))
    for prefix in (REPO_BLOB, "${REPO_BASE}/"):
        for tail in found(prefix):
            path = re.split(r"[?#]", tail, maxsplit=1)[0]
            if path and "${" not in path and not (PROJECT_ROOT / path).exists():
                out.append(("R6", prefix + tail, "The repo has no such file."))
    # `${REPO_BASE}/${t('docs/x.md', 'docs/x.en.md')}`: both languages' paths.
    # A path in a string: `t()` arguments, link tables, text shown to the reader.
    for path in _DOC_PATH_RE.findall(text_line):
        if not (PROJECT_ROOT / path).exists():
            out.append(("R6", path, "The repo has no such file."))
    return out


def collect_portal_sources() -> list[Path]:
    """Every .js / .jsx file of the portal source."""
    return sorted(p for ext in ("*.js", "*.jsx") for p in PORTAL_SRC.rglob(ext))


def scan_file(path: Path, site: str = "") -> list[Violation]:
    """Scan a single HTML file and return any violations found."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []

    rel = str(path.relative_to(PROJECT_ROOT))
    violations: list[Violation] = []

    for lineno, line in enumerate(text.splitlines(), 1):
        for match in _ATTR_RE.finditer(line):
            target = match.group(1)
            for rule_id, hint in _check_target(target):
                violations.append(
                    Violation(
                        path=rel,
                        line=lineno,
                        rule=rule_id,
                        target=target,
                        hint=hint,
                    )
                )
        if site:
            violations.extend(
                Violation(path=rel, line=lineno, rule=rule_id, target=target, hint=hint)
                for rule_id, target, hint in _check_urls(line, site))

    return violations


def collect_html_files() -> list[Path]:
    """Return all .html files under docs/ (recursive), docs/overrides/ left out.

    That directory holds the theme's Jinja templates: mkdocs renders their
    links (``{{ … | url }}``) per page, and no image or browser gets the files
    themselves. ``mkdocs build --strict`` covers the pages made from them.

    Uses os.walk with onerror=ignore so stray unreadable entries (e.g. a
    broken symlink on a mounted filesystem) do not abort the whole scan.
    """
    import os

    if not DOCS_ROOT.exists():
        return []

    results: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(DOCS_ROOT, onerror=lambda _e: None):
        # Skip symlinked dirs that would resolve outside docs/
        dirnames[:] = [d for d in dirnames if not d.startswith(".")
                       and Path(dirpath) / d != DOCS_ROOT / "overrides"]
        for name in filenames:
            if name.endswith(".html"):
                results.append(Path(dirpath) / name)
    return sorted(results)


def main() -> int:
    """CLI entry point: scan raw HTML docs for link-pattern violations."""
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description="Lint links in raw HTML under docs/ and in the portal source."
    )
    parser.add_argument("--ci", action="store_true", help="Exit 1 on violations")
    parser.add_argument(
        "--verbose", "-v", action="store_true", help="List every scanned file"
    )
    args = parser.parse_args()

    files = collect_html_files()
    if not files:
        print("✓ No HTML files found under docs/")
        return EXIT_OK
    try:
        site = site_url()
        scripts = {s for f in files for s in page_scripts(f)}
        files += sorted(scripts | set(collect_portal_sources()))
    except (OSError, PortalPagesError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    all_violations: list[Violation] = []
    for f in files:
        if args.verbose:
            print(f"  scan {f.relative_to(PROJECT_ROOT)}")
        all_violations.extend(scan_file(f, site))

    if not all_violations:
        print(f"✓ {len(files)} HTML and portal source file(s) — no link violations")
        return EXIT_OK

    # Group violations by file for cleaner reporting
    by_file: dict[str, list[Violation]] = {}
    for v in all_violations:
        by_file.setdefault(v.path, []).append(v)

    print(f"✗ {len(all_violations)} violation(s) in {len(by_file)} file(s):\n")
    for path, items in sorted(by_file.items()):
        print(f"  {path}")
        for v in items:
            print(f"    [{v.rule}] line {v.line}: {v.target}")
            print(f"          → {v.hint}")
        print()

    print(
        "Fix guide: MkDocs flattens docs/ and GH Pages deploys under a project "
        "subpath. Raw HTML under docs/ must use link forms that match the rendered "
        "site, not the repo file tree."
    )

    return EXIT_VIOLATION if args.ci else EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
