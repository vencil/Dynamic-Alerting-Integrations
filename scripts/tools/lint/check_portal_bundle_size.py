#!/usr/bin/env python3
"""check_portal_bundle_size.py — Portal dist bundle size budget gate.

TRK-232a (#TBD). After TRK-230 Option C migrated all 43 portal JSX tools
to ESM dist-bundle, the dist directory has no upstream gate against
silent dependency bloat. This script enforces four budgets (the limits are
the constants below; every run prints the current largest file of each kind
next to its limit, so no current size is written here to go stale):

  1. Per-tool entry bundle      (PER_TOOL_LIMIT)
  2. Shared chunk (chunk-*.js)  (SHARED_CHUNK_LIMIT)
  3. Shipped stylesheet         (CSS_LIMIT; why this size: at the constant)
  4. Total shipped JS + CSS     (TOTAL_LIMIT; a one-shot build writes no .map
                                 source maps, #4868)

Which stylesheets ship is read, not listed (#4530): every ``*.css`` the
build wrote into the dist directory, plus every ``.css`` a portal page or
bundled source loads from ``/assets/`` — found by
check_portal_asset_shipping's reference scanner, the same reading that
decides what the da-portal image must COPY. A stylesheet a page loads that
is not on disk is a violation (``stylesheet-missing``), so a build that
stops writing ``tailwind.css`` cannot pass by having nothing to measure.
A query or fragment on the URL (``x.css?v=2``) is dropped before the
lookup. Violations and stats name a stylesheet by its ``/assets/`` URL,
since two folders feed the list.

Not covered, because the scanner does not see them: a stylesheet whose URL
is assembled at runtime outside ``dist/`` (``'themes/' + name + '.css'``;
only its directory is proven, and only ``dist/`` is globbed), one injected
through ``link.href = …``, one pulled in by ``@import``, and CSS outside
``/assets/``. A page's tags are read by check_portal_asset_shipping's
reader (#4867 L1: its raw text and an HTML tokenizer, the union), so a
``<link>``'s attribute order, quoting and entities no longer hide it; this
check inherits that reader's boundaries (its module docstring).

Deliberately out of scope: ``docs/assets/extra.css``. It styles the mkdocs
documentation site (``extra_css`` in mkdocs.yml), is loaded by no portal
page and is not in the da-portal image, so it is not portal payload; the
docs site has no runtime budget of its own here.

The intent is *catch accidents, not chase optimization*: a moment.js /
lodash full-bundle will trip the per-tool gate well before the totals
matter. Headroom is not uniform — the per-tool limit is close to the
largest entry (see the numbers above).

Usage:
    python3 scripts/tools/lint/check_portal_bundle_size.py [--ci] [--json]

Exit codes:
    0 — all budgets met
    1 — budget violation (--ci mode)
    2 — no portal pages found to read the loaded stylesheets from
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, List
import os

# Pull `try_utf8_stdout` from the shared compat lib at scripts/tools/.
# Migrated in #489 Phase B (was missing encoding setup → would crash on
# legacy Windows cp950/cp936 consoles when printing emoji to stdout).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION, Report  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
import check_portal_asset_shipping as _shipping  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
DIST_DIR = REPO_ROOT / "docs" / "assets" / "dist"
# The tree whose pages and bundled sources are read for the stylesheets they
# load (check_portal_asset_shipping.scan_files). Read at call time, like
# DIST_DIR, so tests point both at a synthetic tree.
PAGES_ROOT = REPO_ROOT


class NoPortalPages(Exception):
    """No page or source to read the loaded stylesheets from: no verdict (rc 2)."""

# Budgets in bytes
PER_TOOL_LIMIT = 100 * 1024          # 100 KB
SHARED_CHUNK_LIMIT = 200 * 1024      # 200 KB
# Per shipped stylesheet. What it is for is the accident, not slow growth.
# tailwind.css is generated from exactly the files esbuild bundled
# (tailwind-build.mjs), so it grows with the classes the code uses; what
# blows it up is a safelist or a plugin that emits classes nobody uses. On
# 2026-12-16 (tailwindcss 3.4.19, minified as the build does) a safelist of
# every class came to 10164 KB, while the whole portal's tailwind.css was
# 43 KB and the hand-written design-tokens.css 22 KB. A whole CSS framework
# dropped in by hand is the same kind of accident: bootstrap.min.css 5.3.9
# is 227 KB, bulma.min.css 1.0.4 is 662 KB. The limit sits between: about
# 3.5 times today's largest, below all of those (#4868 P3). Not caught: a
# small safelist. Every bg colour shade with hover/focus/active/disabled came
# to 127 KB, under the limit.
CSS_LIMIT = 150 * 1024
TOTAL_LIMIT = 4 * 1024 * 1024        # 4 MB


def classify(name: str) -> str:
    """Categorize a dist file: 'chunk' for shared bundles, 'tool' for entries."""
    if name.startswith("chunk-"):
        return "chunk"
    return "tool"


def fmt_kb(n: int) -> str:
    return f"{n / 1024:.1f} KB"


def fmt_mb(n: int) -> str:
    return f"{n / (1024 * 1024):.2f} MB"


def loaded_stylesheet_urls(root: Path) -> List[str]:
    """``/assets/...css`` URLs the portal's pages and bundled sources load."""
    files = _shipping.scan_files(root)
    if not files:
        raise NoPortalPages(
            f"no portal pages or sources under {root}: the layout "
            f"check_portal_asset_shipping.scan_files() reads has moved"
        )
    urls = set()
    for path in files:
        rel = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        for _expr, url in _shipping.extract_references(rel, text):
            url = url.split("#", 1)[0].split("?", 1)[0]
            if url.lower().endswith(".css"):
                urls.add(url)
    return sorted(urls)


def _url_to_path(url: str) -> Path:
    """Where an ``/assets/...`` URL lives on disk: ``dist/`` under DIST_DIR
    (the build output), the rest under the pages tree's docs/assets."""
    rest = url[len(_shipping.ASSETS_URL):]
    if rest.startswith("dist/"):
        return DIST_DIR / rest[len("dist/"):]
    return PAGES_ROOT / "docs" / "assets" / rest


def shipped_stylesheets() -> tuple[List[tuple[str, Path]], List[str]]:
    """([(url, path)] of stylesheets on disk, loaded URLs that have no file)."""
    dist_url = _shipping.ASSETS_URL + "dist/"
    found = {p.resolve(): (dist_url + p.name, p)
             for p in DIST_DIR.iterdir() if p.is_file() and p.suffix.lower() == ".css"}
    missing: List[str] = []
    for url in loaded_stylesheet_urls(PAGES_ROOT):
        path = _url_to_path(url)
        if path.is_file():
            found.setdefault(path.resolve(), (url, path))
        else:
            missing.append(url)
    return [found[k] for k in sorted(found)], missing


def run_check() -> tuple[List[Dict], Dict]:
    """Walk DIST_DIR, return (violations, stats)."""
    violations: List[Dict] = []
    stats = {
        "total_bytes": 0,
        "file_count": 0,
        "largest_tool": {"name": None, "bytes": 0},
        "largest_chunk": {"name": None, "bytes": 0},
        "largest_css": {"name": None, "bytes": 0},
        "css_count": 0,
    }

    if not DIST_DIR.is_dir():
        return [{
            "severity": "error",
            "kind": "dist-missing",
            "message": f"dist dir not found: {DIST_DIR}. Run `make portal-build` first.",
        }], stats

    for js in sorted(DIST_DIR.glob("*.js")):
        size = js.stat().st_size
        stats["total_bytes"] += size
        stats["file_count"] += 1

        kind = classify(js.name)
        if kind == "tool":
            if size > stats["largest_tool"]["bytes"]:
                stats["largest_tool"] = {"name": js.name, "bytes": size}
            if size > PER_TOOL_LIMIT:
                violations.append({
                    "severity": "error",
                    "kind": "per-tool-exceeded",
                    "file": js.name,
                    "size": size,
                    "limit": PER_TOOL_LIMIT,
                    "message": (
                        f"{js.name} is {fmt_kb(size)} (limit {fmt_kb(PER_TOOL_LIMIT)}). "
                        f"Investigate dependency additions, or split the tool into "
                        f"smaller subtree imports."
                    ),
                })
        elif kind == "chunk":
            if size > stats["largest_chunk"]["bytes"]:
                stats["largest_chunk"] = {"name": js.name, "bytes": size}
            if size > SHARED_CHUNK_LIMIT:
                violations.append({
                    "severity": "error",
                    "kind": "shared-chunk-exceeded",
                    "file": js.name,
                    "size": size,
                    "limit": SHARED_CHUNK_LIMIT,
                    "message": (
                        f"shared chunk {js.name} is {fmt_kb(size)} "
                        f"(limit {fmt_kb(SHARED_CHUNK_LIMIT)}). React + react-dom + "
                        f"shared deps live here; growth means a heavy dep is now "
                        f"shared by 2+ tools. Audit recent imports."
                    ),
                })

    stylesheets, missing = shipped_stylesheets()
    for url in missing:
        violations.append({
            "severity": "error",
            "kind": "stylesheet-missing",
            "file": url,
            "message": (
                f"{url} is loaded by a portal page but is not on disk. "
                + ("Run `make portal-build`; if it ran, the build stopped "
                   "writing this stylesheet."
                   if url.startswith(_shipping.ASSETS_URL + "dist/") else
                   "It is not a build output: the page links a file that is "
                   "not in docs/assets/.")
            ),
        })
    for url, css in stylesheets:
        size = css.stat().st_size
        stats["total_bytes"] += size
        stats["file_count"] += 1
        stats["css_count"] += 1
        if size > stats["largest_css"]["bytes"]:
            stats["largest_css"] = {"name": url, "bytes": size}
        if size > CSS_LIMIT:
            violations.append({
                "severity": "error",
                "kind": "stylesheet-exceeded",
                "file": url,
                "size": size,
                "limit": CSS_LIMIT,
                "message": (
                    f"stylesheet {url} is {fmt_kb(size)} "
                    f"(limit {fmt_kb(CSS_LIMIT)}). For tailwind.css: look for a "
                    f"content glob or safelist that pulls in far more classes "
                    f"than the bundle uses, or a plugin that emits every variant."
                ),
            })

    if stats["total_bytes"] > TOTAL_LIMIT:
        violations.append({
            "severity": "error",
            "kind": "total-exceeded",
            "size": stats["total_bytes"],
            "limit": TOTAL_LIMIT,
            "message": (
                f"total shipped JS + CSS is {fmt_mb(stats['total_bytes'])} "
                f"(limit {fmt_mb(TOTAL_LIMIT)}). Multiple tools have grown together; "
                f"this is the aggregate-cost gate."
            ),
        })

    return violations, stats


def main() -> "int | Report":
    try_utf8_stdout()
    parser = ToolArgumentParser(description="Portal dist bundle size budget")
    parser.add_argument("--ci", action="store_true", help="exit 1 on violation")
    parser.add_argument("--json", action="store_true", help="JSON output")
    args = parser.parse_args()

    try:
        violations, stats = run_check()
    except (NoPortalPages, _shipping.TokenizerUnfit) as exc:  # no verdict, never a pass
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    status = EXIT_VIOLATION if args.ci and violations else EXIT_OK

    if args.json:
        return Report({
            "stats": stats,
            "violations": violations,
            "limits": {
                "per_tool": PER_TOOL_LIMIT,
                "shared_chunk": SHARED_CHUNK_LIMIT,
                "stylesheet": CSS_LIMIT,
                "total": TOTAL_LIMIT,
            },
            "summary": {"errors": len(violations)},
        }, status)  # #3216: run() encodes it
    else:
        print(f"Portal shipped JS + CSS budget check ({stats['file_count']} files, "
              f"{fmt_mb(stats['total_bytes'])} total, limit {fmt_mb(TOTAL_LIMIT)})")
        if stats["largest_tool"]["name"]:
            t = stats["largest_tool"]
            print(f"  largest tool:  {t['name']} = {fmt_kb(t['bytes'])} "
                  f"(limit {fmt_kb(PER_TOOL_LIMIT)})")
        if stats["largest_chunk"]["name"]:
            c = stats["largest_chunk"]
            print(f"  largest chunk: {c['name']} = {fmt_kb(c['bytes'])} "
                  f"(limit {fmt_kb(SHARED_CHUNK_LIMIT)})")
        if stats["largest_css"]["name"]:
            c = stats["largest_css"]
            print(f"  largest CSS:   {c['name']} = {fmt_kb(c['bytes'])} "
                  f"(limit {fmt_kb(CSS_LIMIT)}; {stats['css_count']} stylesheet(s))")
        print()

        if not violations:
            print("✓ All bundle size budgets met.")
        else:
            for v in violations:
                print(f"✗ [{v['kind']}] {v['message']}")
            print(f"\nTotal violations: {len(violations)}")

    return status


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)  # #3216: run() encodes the --json document
