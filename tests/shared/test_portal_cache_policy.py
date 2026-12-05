"""test_portal_cache_policy.py — which portal files each nginx lets a browser keep for a week (#4529).

The loader asks for ``../assets/dist/<tool>.js`` and links
``../assets/dist/tailwind.css``: fixed names that change content on every
build. A week of ``immutable`` caching on them would keep a browser on the
old tool after an upgrade, so they are revalidated (``expires -1``:
Cache-Control no-cache, and nginx's ETag makes an unchanged file a 304).
The chunks the entries import are named by content hash
(``chunk-<hash>.js``): a new build is a new name, so they keep the 7-day
rule.

This file answers the question the way nginx does, for each config that
serves the portal — the image's nginx.conf as written, the Helm charts as
``helm template`` renders them (da-portal with its defaults and with
``customData.enabled``; tenant-api with the render baseline), so a rule a
template condition drops is not counted. It lists the ``location`` blocks
and picks the one nginx would use for a URL, level by level as nginx does:
an exact ``=`` match wins; otherwise the longest matching prefix is taken
and its nested locations searched (an exact or regex match found there
wins); then, unless that level's longest prefix is ``^~``, the level's
regex locations in file order; else the prefix found. A ``^~`` stops the
regexes of its own level only: an outer ``^~`` hides the outer regexes from
everything nested in it, an inner ``^~`` does not hide the outer ones.
The URLs come from the build, not from a list here:

* every entry in tools/portal/manifest.json → ``/assets/dist/<entry>.js``;
* ``/assets/dist/tailwind.css``;
* a chunk named the way esbuild names it when build.mjs sets no
  ``chunkNames`` (checked below).
"""
from __future__ import annotations

import json
import posixpath
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "helm"))
from _render_baseline import baseline_args  # noqa: E402

_REPO = Path(__file__).resolve().parents[2]
_IMAGE_CONF = _REPO / "components" / "da-portal" / "nginx.conf"   # the da-portal image
# (id, chart, extra args): the charts as they render, not as they are written.
_RENDERS = [
    ("helm/da-portal", "helm/da-portal", []),
    ("helm/da-portal customData", "helm/da-portal", ["--set", "customData.enabled=true"]),
    ("helm/tenant-api", "helm/tenant-api", []),                       # the logged-in portal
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

_LOCATION = re.compile(r"""location\s+(=|~\*|~|\^~)?\s*("[^"]*"|'[^']*'|\S+)\s*\{""")


class Loc(NamedTuple):
    mod: str          # "", "=", "~", "~*", "^~"
    pattern: str
    directives: str   # the block's own lines, nested locations and comments left out
    parent: int | None


def _skip(text: str, j: int) -> int:
    """Past the quoted string or comment that starts at *j*."""
    if text[j] in "\"'":
        k = j + 1
        while k < len(text) and text[k] != text[j]:
            k += 2 if text[k] == "\\" else 1
        return k + 1
    k = text.find("\n", j)
    return len(text) if k < 0 else k


def locations(text: str) -> list[Loc]:
    """Every location block, in file order, with the one it is nested in.
    Reads nginx's syntax rather than counting braces: quoted strings and
    comments are skipped, and a location's header — whose regex may hold
    `{8}` — is taken whole, so neither opens a block."""
    out: list[Loc | None] = []

    def block(j: int, own: list[str] | None, parent: int | None) -> int:
        """Read from *j* to the `}` closing the current block; return its index."""
        while j < len(text):
            c = text[j]
            if c in "\"'" or (c == "#" and (j == 0 or text[j - 1].isspace())):
                k = _skip(text, j)
                if c != "#" and own is not None:
                    own.append(text[j:k])
                j = k
                continue
            m = None
            if c == "l" and (j == 0 or not (text[j - 1].isalnum() or text[j - 1] == "_")):
                m = _LOCATION.match(text, j)
            if m:
                idx = len(out)
                out.append(None)
                mine: list[str] = []
                j = block(m.end(), mine, idx) + 1
                pattern = m.group(2)
                if pattern[:1] in "\"'" and pattern[-1:] == pattern[:1]:
                    pattern = pattern[1:-1]
                lines = [line.strip() for line in "".join(mine).splitlines() if line.strip()]
                out[idx] = Loc(m.group(1) or "", pattern, "\n".join(lines), parent)
                continue
            if c == "{":
                j = block(j + 1, own, parent) + 1   # if / limit_except / server: same owner
                continue
            if c == "}":
                return j
            if own is not None:
                own.append(c)
            j += 1
        return j

    j = 0
    while j < len(text):
        j = block(j, None, None) + 1
    return [loc for loc in out if loc is not None]


def _regex_matches(loc: Loc, url: str) -> bool:
    return re.search(loc.pattern, url, re.I if loc.mod == "~*" else 0) is not None


def _find(locs: list[Loc], url: str, parent: int | None) -> tuple[Loc | None, bool]:
    """nginx's ngx_http_core_find_location for one level: (location, final)."""
    level = [i for i, loc in enumerate(locs) if loc.parent == parent]
    for i in level:
        if locs[i].mod == "=" and locs[i].pattern == url:
            return locs[i], True
    prefixes = [i for i in level if locs[i].mod in ("", "^~") and url.startswith(locs[i].pattern)]
    best = max(prefixes, key=lambda i: len(locs[i].pattern), default=None)
    found, noregex = None, False
    if best is not None:
        found, noregex = locs[best], locs[best].mod == "^~"
        inner, final = _find(locs, url, best)
        if final:
            return inner, True
        found = inner or found
    if not noregex:
        for i in level:
            if locs[i].mod in ("~", "~*") and _regex_matches(locs[i], url):
                inner, _ = _find(locs, url, i)
                return inner or locs[i], True
    return found, False


def select(locs: list[Loc], url: str) -> Loc | None:
    """The location nginx uses for *url* (see the module docstring)."""
    return _find(locs, url, None)[0]


def _revalidated(loc: Loc | None) -> bool:
    return (loc is not None and re.search(r"^expires\s+-1;", loc.directives, re.M) is not None
            and "immutable" not in loc.directives
            and not re.search(r"^expires\s+\d", loc.directives, re.M)
            and not re.search(r"Cache-Control[^\n]*max-age=[1-9]", loc.directives, re.I))


def _entry_urls() -> list[str]:
    entries = json.loads(_MANIFEST.read_text(encoding="utf-8"))["entries"]
    assert entries, "tools/portal/manifest.json lists no entries"
    return [f"{_DIST_URL}{name}.js" for name in entries]


def _nginx_configs(rendered: str) -> list[str]:
    """The nginx configs in a chart's rendered ConfigMaps."""
    out = []
    for doc in yaml.safe_load_all(rendered):
        if isinstance(doc, dict) and doc.get("kind") == "ConfigMap":
            out += [v for v in (doc.get("data") or {}).values()
                    if isinstance(v, str) and re.search(r"\bserver\s*\{", v) and "location" in v]
    return out


def render(chart: str, extra: list[str]) -> list[str]:
    helm = shutil.which("helm") or pytest.skip("helm is not on PATH")
    proc = subprocess.run([helm, "template", "t", str(_REPO / chart), *baseline_args(_REPO / chart), *extra],
                          capture_output=True, text=True, encoding="utf-8", timeout=120, check=False)
    assert proc.returncode == 0, proc.stderr
    confs = _nginx_configs(proc.stdout)
    assert confs, f"{chart} {extra}: no nginx config in the rendered ConfigMaps"
    return confs


@pytest.fixture(scope="module", params=["components/da-portal/nginx.conf"] + [r[0] for r in _RENDERS])
def locs(request) -> list[Loc]:
    if request.param == "components/da-portal/nginx.conf":
        texts = [_IMAGE_CONF.read_text(encoding="utf-8")]
    else:
        _, chart, extra = next(r for r in _RENDERS if r[0] == request.param)
        texts = render(chart, extra)
    assert len(texts) == 1, f"{request.param}: {len(texts)} portal nginx configs; pick one"
    found = locations(texts[0])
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


@pytest.mark.parametrize("name, conf, url, expires", [
    # Both measured against nginx 1.24 by the reviewer: Cache-Control max-age=604800.
    ("outer ^~ hides the outer regexes from its nested prefix",
     """server {
       location ^~ /assets/ { location /assets/dist/ { expires 7d; } }
       location ~ \\.js$ { expires -1; }
     }""", "/assets/dist/x.js", "7d"),
    ("inner ^~ does not hide the outer regexes",
     """server {
       location / { location ^~ /assets/dist/ { expires -1; } }
       location ~* \\.js$ { expires 7d; }
     }""", "/assets/dist/x.js", "7d"),
    ("a nested regex beats the outer ones",
     """server {
       location /assets/ { location ~ \\.js$ { expires 30d; } }
       location ~* \\.js$ { expires 7d; }
     }""", "/assets/dist/x.js", "30d"),
])
def test_select_applies_noregex_per_level(name: str, conf: str, url: str, expires: str) -> None:
    loc = select(locations(conf), url)
    assert loc is not None and f"expires {expires};" in loc.directives, (name, loc)


def test_a_regex_quantifier_or_a_quoted_brace_opens_no_block() -> None:
    """`{8}` in a location regex (quoted, as nginx needs, or not) and a `{`
    inside a quoted value must not shift where blocks end."""
    conf = """server {
      location ~ "^/assets/dist/chunk-[A-Z2-7]{8}\\.js$" { expires 7d; add_header X-A "a{b"; }
      location ~ ^/assets/dist/[^/]{1,64}\\.js$ { expires -1; }
      location / { try_files $uri =404; }
    }"""
    locs = locations(conf)
    assert [(l.mod, l.parent) for l in locs] == [("~", None), ("~", None), ("", None)]
    assert locs[0].pattern == "^/assets/dist/chunk-[A-Z2-7]{8}\\.js$"
    assert "expires 7d;" in select(locs, "/assets/dist/chunk-ABCD2345.js").directives
    assert "expires -1;" in select(locs, "/assets/dist/tool.js").directives
