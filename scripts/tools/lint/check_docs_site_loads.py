#!/usr/bin/env python3
"""check_docs_site_loads.py — the built docs site loads no third-party file unpinned (#4918).

Reads the site ``mkdocs build`` wrote (scripts/tools/lint/mkdocs_strict_check.sh
runs this on the ``site/`` it leaves behind), so it sees what the theme writes
into every page, not only what the docs sources say. Five rules:

1. Every ``<script src>`` and ``<link href>`` in a built ``.html`` that names
   another origin is pinned and hash-checked: an exact ``@X.Y.Z`` in the
   path, an SRI ``integrity`` hash and ``crossorigin="anonymous"``. A
   ``<link>`` counts unless every one of its ``rel`` values is ``canonical``
   or ``alternate`` (they name a page, they load nothing). Google Fonts
   (``theme.font``: the CSS varies by browser, so it can carry no hash, and
   its ``preconnect``) and ``extra.polyfills`` fail here.
2. Every page that loads the pinned mermaid script, or holds a mermaid
   diagram, has the inline stub ``<script id="mermaid-fallback-stub">``
   directly after that script (docs/overrides/main.html). Without it Material
   loads mermaid@11 from unpkg (major only, no hash) when the pinned file
   fails its hash or does not load, which undoes the hash check.
3. The theme's own scripts (``assets/javascripts/**/*.js``) name exactly the
   hosts in ``THEME_HOSTS`` at the start of a string literal. This is a
   tripwire for a Material upgrade, not a boundary: a URL assembled at run
   time, or one that does not start its string, is not seen. A host the
   theme stops naming fails too, so the list cannot go stale.
4. No inline ``<script>`` in a built page names a host at the start of a
   string literal. Material's analytics is such a script: it builds a
   ``<script>`` for googletagmanager at run time, so rule 1 never sees a tag.
   Same tripwire limit as rule 3.
5. No page shows an icon shortcode (``:material-rocket:``) as text. It does
   when the name is wrong, or when scripts/mkdocs/material_icons.py did not put
   in Material's index; neither makes ``mkdocs build --strict`` warn. Text inside
   ``<code>``, ``<script>`` and ``<style>`` is not read.

Not covered: pages not built from the theme (docs/assets/jsx-loader.html,
docs/interactive/) are scanned by rule 1 but have no stub to check; what the
theme loads through a URL it builds at run time. The site is served by GitHub
Pages, which sends no CSP header (#4918 item 1, option C, is
deferred).

Usage:   python3 scripts/tools/lint/check_docs_site_loads.py [SITE_DIR]
Exit:    0 clean | 1 findings | 2 SITE_DIR is not a built site

Lint class: (a) enumerated source of truth for rule 3 (the pinned Material
version in requirements/ci-constraints.txt); rules 1, 2, 4 and 5 need no list.
"""

import argparse
import os
import re
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]
STUB_ID = "mermaid-fallback-stub"

# Hosts the pinned Material bundle names at the start of a string literal,
# each with what it is for. Exactly these: a theme upgrade that adds or drops
# one fails rule 3 until this list and the reasoning are brought up to date.
THEME_HOSTS: dict[str, str] = {
    "api.github.com": "the repository's star and fork counts in the header (a fetch)",
    "unpkg.com": "two fallbacks: mermaid@11 when window.mermaid is undefined (the "
                 "stub keeps it defined, rule 2) and resize-observer-polyfill when "
                 "the browser has no ResizeObserver (known residual)",
}

# A quoted value may hold ">", so the tag ends at the first ">" outside quotes.
_TAG = re.compile(r"""<(script|link)\b(?:"[^"]*"|'[^']*'|[^'">])*>""", re.I | re.S)
_ATTR = re.compile(r"""([\w-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))""", re.S)
_EXTERNAL = re.compile(r"^(?:[a-z][a-z0-9+.-]*:)?//", re.I)
# In the path: a version in the query string pins nothing.
_EXACT = re.compile(r"^[^?#]*@\d+\.\d+\.\d+/")
_SRI = re.compile(r"^sha(?:256|384|512)-[A-Za-z0-9+/]+={0,2}$")
_SRI_LEN = {"sha256": 44, "sha384": 64, "sha512": 88}
_NAMES_A_PAGE = frozenset({"canonical", "alternate"})
_MERMAID_DIAGRAM = re.compile(r"""class\s*=\s*["'][^"']*\bmermaid\b""", re.I)
# As the HTML parser ends a script: "</script" then whitespace, "/" or ">";
# anything up to the next ">" is part of the end tag ("</script\t\n bar>").
_END = r"</script(?:[\s/][^>]*)?>"
_SCRIPT_END = re.compile(_END, re.I)
_URL_LITERAL = re.compile(r"""["'`]https?://([A-Za-z0-9.-]+)""")
_INLINE_SCRIPT = re.compile(r"""<script\b((?:"[^"]*"|'[^']*'|[^'">])*)>(.*?)""" + _END, re.I | re.S)


# The icon sets Material bundles; what is inside these elements is not page text.
_ICON = re.compile(r":(?:material|octicons|fontawesome|simple)-[a-z0-9-]+:")
_NOT_TEXT = re.compile(r"<(code|script|style)\b.*?</\1\s*>", re.I | re.S)


def _attrs(tag: str) -> dict[str, str]:
    return {k.lower(): a or b or c for k, a, b, c in _ATTR.findall(tag)}


def external_loads(text: str) -> list[dict[str, str]]:
    """Attributes of every <script src> / <link href> tag naming another origin
    that loads something (a <link> only canonical/alternate loads nothing)."""
    out = []
    for m in _TAG.finditer(text):
        attrs = _attrs(m.group(0))
        is_script = m.group(1).lower() == "script"
        url = attrs.get("src" if is_script else "href", "").strip()
        if not _EXTERNAL.match(url):
            continue
        rels = set(attrs.get("rel", "").lower().split())
        if not is_script and rels and rels <= _NAMES_A_PAGE:
            continue
        out.append({**attrs, "_url": url, "_tag": m.group(0), "_end": str(m.end())})
    return out


def problems(load: dict[str, str]) -> list[str]:
    """What keeps one external load from being pinned and hash-checked."""
    out = []
    if not _EXACT.search(load["_url"]):
        out.append("no exact @X.Y.Z version in the URL")
    sri = load.get("integrity", "").strip()
    algo = sri.split("-", 1)[0]
    if not _SRI.match(sri) or len(sri) - len(algo) - 1 != _SRI_LEN.get(algo, -1):
        out.append("no sha256/384/512 integrity hash of the right length")
    if load.get("crossorigin", "").strip() != "anonymous":
        out.append('no crossorigin="anonymous"')
    return out


def stub_problems(text: str) -> list[str]:
    """Rule 2 for one page: the mermaid script is followed by the stub."""
    mermaid = [ld for ld in external_loads(text) if "/mermaid@" in ld["_url"]]
    if not mermaid:
        return ["a mermaid diagram, but no pinned mermaid script"] if _MERMAID_DIAGRAM.search(text) else []
    out = []
    for ld in mermaid:
        end = _SCRIPT_END.search(text, int(ld["_end"]))
        following = _TAG.match(text[end.end():].lstrip()) if end else None
        if not (following and following.group(1).lower() == "script"
                and _attrs(following.group(0)).get("id") == STUB_ID):
            out.append(f'{ld["_url"]}: not directly followed by <script id="{STUB_ID}">')
    return out


def inline_hosts(text: str) -> set[str]:
    """Rule 4 for one page: hosts an inline <script> (one with no src) names
    at the start of a string literal."""
    found: set[str] = set()
    for attrs, body in _INLINE_SCRIPT.findall(text):
        if "src" not in _attrs(f"<script {attrs}>"):
            found.update(h.lower() for h in _URL_LITERAL.findall(body))
    return found


def raw_icons(text: str) -> set[str]:
    """Rule 5 for one page: icon shortcodes left as text."""
    return set(_ICON.findall(_NOT_TEXT.sub("", text)))


def theme_hosts(js_files: list[Path]) -> set[str]:
    """Hosts named at the start of a string literal in *js_files*."""
    found: set[str] = set()
    for p in js_files:
        found.update(h.lower() for h in _URL_LITERAL.findall(p.read_text(encoding="utf-8", errors="replace")))
    return found


def check_site(site: Path) -> list[str]:
    """Every finding in the built site at *site*; raises FileNotFoundError when
    *site* is not a built site (no index.html, or no theme scripts)."""
    pages = sorted(site.rglob("*.html"))
    js = sorted((site / "assets" / "javascripts").rglob("*.js"))
    if not (site / "index.html").is_file() or not js:
        raise FileNotFoundError(f"{site}: not a built mkdocs site (index.html and assets/javascripts/*.js)")
    out = []
    for page in pages:
        text = page.read_text(encoding="utf-8", errors="replace")
        rel = page.relative_to(site).as_posix()
        out += [f"{rel}: {ld['_url']}: {why}" for ld in external_loads(text) for why in problems(ld)]
        out += [f"{rel}: {why}" for why in stub_problems(text)]
        out += [f"{rel}: an inline script names {h}" for h in sorted(inline_hosts(text))]
        out += [f"{rel}: {i} is shown as text, not drawn as an icon" for i in sorted(raw_icons(text))]
    hosts = theme_hosts(js)
    for h in sorted(hosts - set(THEME_HOSTS)):
        out.append(f"assets/javascripts: the theme names {h}, which THEME_HOSTS does not list")
    for h in sorted(set(THEME_HOSTS) - hosts):
        out.append(f"assets/javascripts: THEME_HOSTS lists {h}, which the theme no longer names")
    return out


def main() -> int:
    ap = ToolArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("site", nargs="?", default=str(REPO_ROOT / "site"),
                    help="the directory mkdocs build wrote (default: ./site)")
    args = ap.parse_args()
    try:
        findings = check_site(Path(args.site))
    except FileNotFoundError as e:
        print(f"check_docs_site_loads: {e}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    if not findings:
        print("OK the built docs site loads no third-party file unpinned and shows no raw icon shortcode.")
        return EXIT_OK
    print("❌ the built docs site loads third-party files unpinned (#4918), or shows an icon as text:")
    for f in findings:
        print(f"  {f}")
    return EXIT_VIOLATION


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
