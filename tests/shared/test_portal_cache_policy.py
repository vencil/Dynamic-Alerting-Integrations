"""test_portal_cache_policy.py — which portal files each nginx lets a browser keep for a week (#4529).

The loader asks for ``../assets/dist/<tool>.js`` and links
``../assets/dist/tailwind.css``: fixed names that change content on every
build. A week of ``immutable`` caching on them would keep a browser on the
old tool after an upgrade, so they are revalidated (``expires -1``:
Cache-Control no-cache, and nginx's ETag makes an unchanged file a 304).
The chunks the entries import are named by content hash
(``chunk-<hash>.js``): a new build is a new name, so they keep the 7-day
rule.

This file answers the question the way nginx does, for each of the three
configs that serve the portal: it lists the config's ``location`` blocks and
picks the one nginx would use for a URL (an exact ``=`` match first, then
the first regex location in the file that matches — nested ones included,
since every regex location here sits in the server block or in
``location /``). The URLs come from the build, not from a list here:

* every entry in tools/portal/manifest.json → ``/assets/dist/<entry>.js``;
* ``/assets/dist/tailwind.css``;
* a chunk named the way esbuild names it when build.mjs sets no
  ``chunkNames`` (checked below).
"""
from __future__ import annotations

import json
import posixpath
import re
from pathlib import Path
from typing import NamedTuple

import pytest

_REPO = Path(__file__).resolve().parents[2]
_CONFIGS = [
    _REPO / "components" / "da-portal" / "nginx.conf",          # the da-portal image
    _REPO / "helm" / "da-portal" / "templates" / "configmap-nginx.yaml",
    _REPO / "helm" / "tenant-api" / "templates" / "_helpers.tpl",  # the logged-in portal
]
_MANIFEST = _REPO / "tools" / "portal" / "manifest.json"
_BUILD = _REPO / "tools" / "portal" / "build.mjs"
_LOADER = _REPO / "docs" / "assets" / "jsx-loader.html"
_HUB = _REPO / "docs" / "interactive" / "index.html"
_SHARED = _REPO / "tools" / "portal" / "esbuild-shared.mjs"
_DIST_URL = "/assets/dist/"
# esbuild's default chunk name, `[name]-[hash]` with name "chunk": 8
# characters of base32 (A-Z, 2-7).
_CHUNK_URL = _DIST_URL + "chunk-ABCD2345.js"

_LOCATION = re.compile(r"\blocation\s+(=|~\*|~|\^~)?\s*(\S+)\s*\{")


def _block(text: str, start: int) -> str:
    """The body of the `{ … }` block whose `{` is the first one at or after *start*."""
    i = text.index("{", start)
    depth = 0
    for j in range(i, len(text)):
        depth += {"{": 1, "}": -1}.get(text[j], 0)
        if depth == 0:
            return text[i + 1:j]
    raise AssertionError("unbalanced braces")


class Loc(NamedTuple):
    mod: str          # "", "=", "~", "~*", "^~"
    pattern: str
    directives: str   # the block's own lines, nested locations left out
    parent: int | None
    start: int
    end: int


def locations(text: str) -> list[Loc]:
    """Every location block, in file order, with the one it is nested in."""
    out: list[Loc] = []
    for m in _LOCATION.finditer(text):
        body = _block(text, m.start())
        open_at = text.index("{", m.start())
        end = open_at + 1 + len(body)
        # Only the block's own lines: drop the bodies of nested locations.
        own = re.sub(r"\blocation\b[^{]*\{", "\0", body)
        depth, kept = 0, []
        for ch in own:
            if ch == "\0":
                depth += 1
            elif depth and ch == "{":
                depth += 1
            elif depth and ch == "}":
                depth -= 1
            elif not depth:
                kept.append(ch)
        directives = [line.strip() for line in "".join(kept).splitlines()
                      if line.strip() and not line.strip().startswith("#")]
        parent = None
        for i in range(len(out) - 1, -1, -1):
            if out[i].start < m.start() < out[i].end:
                parent = i
                break
        out.append(Loc(m.group(1) or "", m.group(2), "\n".join(directives), parent,
                       m.start(), end))
    return out


def _regex_matches(loc: Loc, url: str) -> bool:
    return re.search(loc.pattern, url, re.I if loc.mod == "~*" else 0) is not None


def select(locs: list[Loc], url: str, parent: int | None = None) -> Loc | None:
    """The location nginx uses for *url*, its way: at each level an exact
    match wins; otherwise the longest prefix is found and its nested
    locations searched first (a regex found there wins); then, unless that
    prefix is `^~`, this level's regexes in file order; else the prefix."""
    level = [i for i, loc in enumerate(locs) if loc.parent == parent]
    for i in level:
        if locs[i].mod == "=" and locs[i].pattern == url:
            return locs[i]
    prefixes = [i for i in level if locs[i].mod in ("", "^~") and url.startswith(locs[i].pattern)]
    best = max(prefixes, key=lambda i: len(locs[i].pattern), default=None)
    candidate = None
    if best is not None:
        inner = select(locs, url, best)
        if inner is not None and inner.mod in ("~", "~*", "="):
            return inner
        candidate = inner or locs[best]
        if candidate.mod == "^~":
            return candidate
    for i in level:
        if locs[i].mod in ("~", "~*") and _regex_matches(locs[i], url):
            return locs[i]
    return candidate


def _revalidated(loc: Loc | None) -> bool:
    return (loc is not None and re.search(r"^expires\s+-1;", loc.directives, re.M) is not None
            and "immutable" not in loc.directives
            and not re.search(r"^expires\s+\d", loc.directives, re.M)
            and not re.search(r"max-age=[1-9]", loc.directives))


def _entry_urls() -> list[str]:
    entries = json.loads(_MANIFEST.read_text(encoding="utf-8"))["entries"]
    assert entries, "tools/portal/manifest.json lists no entries"
    return [f"{_DIST_URL}{name}.js" for name in entries]


@pytest.fixture(scope="module", params=_CONFIGS, ids=lambda p: str(p.relative_to(_REPO)))
def locs(request) -> list[Loc]:
    found = locations(request.param.read_text(encoding="utf-8"))
    assert found, f"{request.param}: no location blocks read"
    return found


def _stylesheet_urls() -> list[str]:
    """The stylesheets the portal's two shells link, as /assets/ URLs."""
    urls = set()
    for page, base in ((_LOADER, "/assets/"), (_HUB, "/interactive/")):
        html = page.read_text(encoding="utf-8")
        for href in re.findall(r"<link\b[^>]*\brel=[\"']stylesheet[\"'][^>]*\bhref=[\"']([^\"']+)[\"']", html):
            urls.add(posixpath.normpath(href if href.startswith("/") else base + href))
    assert _DIST_URL + "tailwind.css" in urls, f"the loader links no dist/tailwind.css: {urls}"
    return sorted(urls)


def test_every_entry_bundle_and_stylesheet_is_revalidated(locs) -> None:
    """Entries from the manifest, stylesheets from the shells' <link>s: all
    keep their names across builds."""
    urls = _entry_urls() + _stylesheet_urls()
    cached = [f"{u} → {(select(locs, u).mod, select(locs, u).pattern) if select(locs, u) else None}"
              for u in urls if not _revalidated(select(locs, u))]
    assert not cached, "served without revalidation (immutable / long expires):\n  " + "\n  ".join(cached)


def test_hashed_chunks_stay_long_cached(locs) -> None:
    """The point of revalidating only the entries: the chunks (most of the
    bytes) are still served from cache without a round trip."""
    loc = select(locs, _CHUNK_URL)
    assert loc is not None and re.search(r"^expires\s+7d;", loc.directives, re.M), (
        f"{_CHUNK_URL} → {loc}: the hashed chunks lost their long cache")


def test_the_build_names_entries_and_chunks_the_way_the_urls_assume() -> None:
    """Entries are written as dist/<manifest name>.js and chunks as
    chunk-<hash>.js only while build.mjs leaves esbuild's naming alone, and
    only while no entry is itself called chunk-*."""
    for src_file in (_BUILD, _SHARED):
        src = src_file.read_text(encoding="utf-8")
        assert not re.search(r"\b(entryNames|chunkNames|outExtension|outbase)\s*:", src), (
            f"{src_file.name} changes esbuild's output naming: derive the URLs in this test from it")
    assert not [u for u in _entry_urls() if u.startswith(_DIST_URL + "chunk-")], (
        "a manifest entry named chunk-*: it would be cached as a hashed chunk")


def test_the_loader_asks_for_dist_entry_names() -> None:
    """The loader lives at /assets/; it must build the entry URL the configs
    revalidate, ../assets/dist/<name>.js."""
    html = _LOADER.read_text(encoding="utf-8")
    assert re.search(r"var distUrl = '\.\./assets/dist/' \+ name \+ '\.js';", html), (
        "jsx-loader.html no longer builds ../assets/dist/<name>.js")


@pytest.mark.parametrize("url, expected", [
    ("/assets/dist/tenant-manager.js", "revalidate"),
    ("/assets/dist/chunk-UZRTQVBV.js", "7d"),
    ("/assets/dist/tailwind.css", "revalidate"),
    ("/assets/vendor/react.production.min.js", "7d"),
])
def test_select_emulates_nginx_order(url: str, expected: str) -> None:
    """The selection on a config written for it: exact beats regex, the first
    regex in file order wins, nested locations count."""
    conf = """server {
      location = /assets/dist/tailwind.css { expires -1; }
      location / {
        location ~ ^/assets/dist/(?!chunk-)[^/]+\\.js$ { expires -1; }
        location ~* \\.(js|css)$ { expires 7d; add_header Cache-Control "public, immutable"; }
      }
    }"""
    loc = select(locations(conf), url)
    assert (_revalidated(loc) and expected == "revalidate") or (
        loc is not None and "expires 7d;" in loc.directives and expected == "7d"), (url, loc)


def test_select_searches_the_prefix_locations_nested_regexes_first() -> None:
    """nginx tries the regexes nested in the longest matching prefix before
    the server-level ones, and `^~` stops the regex search altogether."""
    conf = """server {
      location ~ ^/assets/dist/(?!chunk-)[^/]+\\.js$ { expires -1; }
      location / {
        location ~* \\.js$ { expires 7d; }
      }
      location ^~ /static/ { expires 30d; }
      location ~* \\.js$ { expires -1; }
    }"""
    locs = locations(conf)
    assert "7d" in select(locs, "/assets/dist/tool.js").directives
    assert "30d" in select(locs, "/static/x.js").directives
