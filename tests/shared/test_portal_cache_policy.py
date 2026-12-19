"""test_portal_cache_policy.py — which portal files each nginx lets a browser keep for a week (#4529).

The loader asks for ``../assets/dist/<tool>.js`` and links
``../assets/dist/tailwind.css``: fixed names that change content on every
build. A week of ``immutable`` caching on them would keep a browser on the
old tool after an upgrade, so they are revalidated (``expires -1``:
Cache-Control no-cache, and nginx's ETag makes an unchanged file a 304).
The chunks the entries import are named by content hash
(``chunk-<hash>.js``): a new build is a new name, so they keep the 7-day
rule.

Each shipped config — the image's nginx.conf as written, the Helm charts as
``helm template`` renders them (tests/shared/_nginx_conf.py) — is read with
nginx's tokenizer, location selection and directive inheritance: the
``expires`` and ``add_header Cache-Control`` in force for a URL are the
selected location's own, or, when it sets none, the enclosing location's,
server's or http block's (nginx replaces, never merges, add_header across
levels). The URLs come from the build, not from a list here:

* every tool in docs/assets/tool-registry.yaml → ``/assets/dist/<key>.js``;
* the stylesheets the loader and the Hub link;
* the page scripts the two pages load (``/assets/dist/page-<name>.js``, read
  off their ``<script src>`` by ``_lib_portal_pages``, #4984) and the pages
  themselves: a page and its scripts are one version, so neither may be
  kept from an older build while the other is new;
* a chunk named the way esbuild names it when build.mjs sets no
  ``chunkNames`` (checked below).

What the reader does not model fails, not passes: ``if``, ``include``
(other than ``mime.types``), ``rewrite``, ``error_page``,
``more_set_headers``, ``add_header_inherit`` and named locations make
``_nginx_conf.parse()`` raise, so a shipped config using one is a red here
(tests/shared/_nginx_conf.py, checked by
test_portal_third_party_origins.py's table).
"""
from __future__ import annotations

import posixpath
import re
from pathlib import Path

import pytest
import yaml

import _lib_portal_pages
import _nginx_conf as nc

_REPO = Path(__file__).resolve().parents[2]
_REGISTRY = _REPO / "docs" / "assets" / "tool-registry.yaml"
_BUILD = _REPO / "tools" / "portal" / "build.mjs"
_LOADER = _REPO / "docs" / "assets" / "jsx-loader.html"
_HUB = _REPO / "docs" / "interactive" / "index.html"
_SHARED = _REPO / "tools" / "portal" / "esbuild-shared.mjs"
_DIST_URL = "/assets/dist/"
# esbuild's default chunk name, `[name]-[hash]` with name "chunk": 8
# characters of base32 (A-Z, 2-7).
_CHUNK_URL = _DIST_URL + "chunk-ABCD2345.js"


def cache_of(nodes: list[nc.Node], at: int) -> tuple[list[str], list[str]]:
    """(expires values, Cache-Control add_header values) in force at *at*."""
    return ([a[0] for a in nc.effective(nodes, at, "expires") if a],
            nc.headers(nodes, at, "Cache-Control"))


def revalidated(nodes: list[nc.Node], at: int) -> bool:
    expires, cc = cache_of(nodes, at)
    return (expires == ["-1"]
            and not any("immutable" in v.lower() or re.search(r"max-age=[1-9]", v, re.I) for v in cc))


def _entry_urls() -> list[str]:
    keys = [t["key"] for t in yaml.safe_load(_REGISTRY.read_text(encoding="utf-8"))["tools"]]
    assert keys, "docs/assets/tool-registry.yaml lists no tools"
    return [f"{_DIST_URL}{key}.js" for key in keys]


def _stylesheet_urls() -> list[str]:
    """The stylesheets the portal's two shells link, as /assets/ URLs."""
    urls = set()
    for page, base in ((_LOADER, "/assets/"), (_HUB, "/interactive/")):
        html = page.read_text(encoding="utf-8")
        for href in re.findall(r"<link\b[^>]*\brel=[\"']stylesheet[\"'][^>]*\bhref=[\"']([^\"']+)[\"']", html):
            urls.add(posixpath.normpath(href if href.startswith("/") else base + href))
    assert _DIST_URL + "tailwind.css" in urls, f"the loader links no dist/tailwind.css: {urls}"
    return sorted(urls)


def _page_urls() -> list[str]:
    """The host pages (and the SPA fallback that serves the Hub for any path),
    and every page script they load (#4984)."""
    pages = _lib_portal_pages.host_pages()
    scripts = [f"{_DIST_URL}page-{src.name}" for src in sorted(_lib_portal_pages.mapping())]
    assert scripts, "the host pages load no page script"
    return ["/", "/interactive/", "/no-such-page",
            *(_lib_portal_pages.page_url_dir(p) + p.name for p in pages), *scripts]


@pytest.fixture(scope="module", params=nc.SHIPPED_IDS)
def conf(request) -> tuple[list[nc.Node], list[int]]:
    nodes = nc.parse(nc.shipped_config(request.param))
    servers = nc.servers(nodes)
    assert servers, f"{request.param}: no server block"
    return nodes, servers


def _where(nodes, at) -> str:
    return f"line {nodes[at].line} {nodes[at].name} {' '.join(nodes[at].args)}"


def test_every_entry_bundle_and_stylesheet_is_revalidated(conf) -> None:
    """Entries from the manifest, stylesheets from the shells' <link>s: all
    keep their names across builds."""
    nodes, servers = conf
    cached = [f"{u} → {_where(nodes, at)}: {cache_of(nodes, at)}"
              for s in servers for u in _entry_urls() + _stylesheet_urls()
              if not revalidated(nodes, at := nc.select(nodes, u, s))]
    assert not cached, "served without revalidation (immutable / long expires):\n  " + "\n  ".join(cached)


def test_pages_and_their_scripts_are_revalidated(conf) -> None:
    """A page and the scripts it loads change together: a week-old copy of
    either beside a new copy of the other breaks the page (#4984)."""
    nodes, servers = conf
    cached = [f"{u} → {_where(nodes, at)}: {cache_of(nodes, at)}"
              for s in servers for u in _page_urls()
              if not revalidated(nodes, at := nc.select(nodes, u, s))]
    assert not cached, "served without revalidation:\n  " + "\n  ".join(cached)


def test_hashed_chunks_stay_long_cached(conf) -> None:
    """The point of revalidating only the entries: the chunks (most of the
    bytes) are still served from cache without a round trip."""
    nodes, servers = conf
    for s in servers:
        at = nc.select(nodes, _CHUNK_URL, s)
        assert cache_of(nodes, at)[0] == ["7d"], (
            f"{_CHUNK_URL} → {_where(nodes, at)}: the hashed chunks lost their long cache")


def test_the_build_names_entries_and_chunks_the_way_the_urls_assume() -> None:
    """Entries are written as dist/<registry key>.js and chunks as
    chunk-<hash>.js only while build.mjs leaves esbuild's naming alone, and
    only while no entry is itself called chunk-*."""
    for src_file in (_BUILD, _SHARED):
        src = src_file.read_text(encoding="utf-8")
        assert not re.search(r"\b(entryNames|chunkNames|outExtension|outbase)\s*:", src), (
            f"{src_file.name} changes esbuild's output naming: derive the URLs in this test from it")
    assert not [u for u in _entry_urls() if u.startswith(_DIST_URL + "chunk-")], (
        "a registry key named chunk-*: it would be cached as a hashed chunk")
    # dist/page-<name>.js is a host page's own script (#4984), which the
    # loader refuses as a tool: a tool so named would clash with one.
    assert not [u for u in _entry_urls() if u.startswith(_DIST_URL + "page-")], (
        "a registry key named page-*: dist/page-*.js are the host pages' scripts")


def test_the_loader_asks_for_dist_entry_names() -> None:
    """The loader lives at /assets/; it must build the entry URL the configs
    revalidate, ../assets/dist/<name>.js. Its script is a page script since
    #4984, read with the page."""
    html = _lib_portal_pages.page_text(_LOADER)
    assert re.search(r"(?:const|var) distUrl = '\.\./assets/dist/' \+ name \+ '\.js';", html), (
        "jsx-loader.html (with its page scripts) no longer builds ../assets/dist/<name>.js")


# --------------------------------------------------------------------------
# the shipped configs agree (W2 #4783: they had drifted)
# --------------------------------------------------------------------------

# One URL per kind of file the portal serves. The data files are what an
# operator replaces (volume mount / customData) and the deployment changes:
# they must be revalidated on every load.
_DATA_URLS = ("/assets/platform-data.json", "/assets/dist/tool-registry.json", "/assets/flows.json")
_PROBE_URLS = (
    _DIST_URL + "tenant-manager.js", _CHUNK_URL, _DIST_URL + "tenant-manager.js.map",
    _DIST_URL + "tailwind.css", "/assets/design-tokens.css", "/assets/logo.png",
    "/assets/jsx-loader.html", "/interactive/index.html", *_DATA_URLS,
)
# Sent on every response, assets included: X-Content-Type-Options matters
# most for scripts. A location's own add_header silently drops these.
_SECURITY_HEADERS = ("Content-Security-Policy", "X-Content-Type-Options", "X-Frame-Options",
                     "Referrer-Policy", "Permissions-Policy", "Strict-Transport-Security")


def _policies() -> dict[str, dict[str, tuple[tuple[str, ...], tuple[str, ...]]]]:
    """{config: {url: (expires, Cache-Control)}} for every shipped config."""
    out = {}
    for cid in nc.SHIPPED_IDS:
        nodes = nc.parse(nc.shipped_config(cid))
        (s,) = nc.servers(nodes)
        out[cid] = {u: tuple(map(tuple, cache_of(nodes, nc.select(nodes, u, s)))) for u in _PROBE_URLS}
    return out


def test_every_shipped_config_caches_each_kind_of_file_the_same_way() -> None:
    """The image, the da-portal chart (with and without customData) and the
    tenant-api chart serve the same files: one cache policy, not three."""
    pol = _policies()
    first, *rest = nc.SHIPPED_IDS
    drift = [f"{u}: {first} {pol[first][u]} vs {cid} {pol[cid][u]}"
             for cid in rest for u in _PROBE_URLS if pol[cid][u] != pol[first][u]]
    assert not drift, "the shipped nginx configs cache differently:\n  " + "\n  ".join(drift)


def test_data_files_are_revalidated(conf) -> None:
    nodes, servers = conf
    stale = [f"{u} → {_where(nodes, at)}: {cache_of(nodes, at)}"
             for s in servers for u in _DATA_URLS if not revalidated(nodes, at := nc.select(nodes, u, s))]
    assert not stale, "data served from cache without revalidation:\n  " + "\n  ".join(stale)


def test_nothing_is_immutable(conf) -> None:
    """`immutable` is only right for a name that carries its content hash;
    the long-cache patterns also match names that do not (.png, .svg, ...)."""
    nodes, servers = conf
    bad = [f"{u} → {_where(nodes, at)}" for s in servers for u in _PROBE_URLS
           if "immutable" in " ".join(cache_of(nodes, at := nc.select(nodes, u, s))[1]).lower()]
    assert not bad, "served as immutable:\n  " + "\n  ".join(bad)


def test_security_headers_reach_every_kind_of_file(conf) -> None:
    nodes, servers = conf
    # An error page (404) too: without `always` nginx drops them there.
    missing = [f"{u} {st} → {_where(nodes, at)}: no {h}" for s in servers for u in _PROBE_URLS
               for at in [nc.select(nodes, u, s)] for h in _SECURITY_HEADERS
               for st in (200, 404) if not nc.headers(nodes, at, h, st)]
    assert not missing, "security headers dropped (a location's own add_header?):\n  " + "\n  ".join(missing)


# --------------------------------------------------------------------------
# the emulation, on configs written for it
# --------------------------------------------------------------------------

def _pick(conf_text: str, url: str) -> tuple[list[nc.Node], int]:
    nodes = nc.parse(conf_text)
    return nodes, nc.select(nodes, url, nc.servers(nodes)[0])


def _expires(conf_text: str, url: str) -> list[str]:
    nodes, at = _pick(conf_text, url)
    return cache_of(nodes, at)[0]


@pytest.mark.parametrize("url, expected", [
    ("/assets/dist/tenant-manager.js", ["-1"]),
    ("/assets/dist/chunk-UZRTQVBV.js", ["7d"]),
    ("/assets/dist/tailwind.css", ["-1"]),
    ("/assets/lib/other.min.js", ["7d"]),
])
def test_select_emulates_nginx_order(url: str, expected: list[str]) -> None:
    """Exact beats regex, the first regex in file order wins, nested locations count."""
    conf = r"""server {
      location = /assets/dist/tailwind.css { expires -1; }
      location / {
        location ~ ^/assets/dist/(?!chunk-)[^/]+\.js$ { expires -1; }
        location ~* \.(js|css)$ { expires 7d; add_header Cache-Control "public, immutable"; }
      }
    }"""
    assert _expires(conf, url) == expected


@pytest.mark.parametrize("name, conf, url, expires", [
    ("a nested regex in the longest prefix beats the outer ones",
     r"""server {
       location ~ ^/assets/dist/(?!chunk-)[^/]+\.js$ { expires -1; }
       location / { location ~* \.js$ { expires 7d; } }
     }""", "/assets/dist/tool.js", ["7d"]),
    ("^~ stops the regexes of its level",
     r"""server {
       location ^~ /static/ { expires 30d; }
       location ~* \.js$ { expires -1; }
     }""", "/static/x.js", ["30d"]),
    # Both measured against nginx 1.24 by the reviewer: Cache-Control max-age=604800.
    ("outer ^~ hides the outer regexes from its nested prefix",
     r"""server {
       location ^~ /assets/ { location /assets/dist/ { expires 7d; } }
       location ~ \.js$ { expires -1; }
     }""", "/assets/dist/x.js", ["7d"]),
    ("inner ^~ does not hide the outer regexes",
     r"""server {
       location / { location ^~ /assets/dist/ { expires -1; } }
       location ~* \.js$ { expires 7d; }
     }""", "/assets/dist/x.js", ["7d"]),
    ("after a regex match, its nested locations are searched",
     r"""server {
       location ~ \.js$ {
         expires -1;
         location ~ ^/assets/dist/chunk- { expires 7d; }
       }
     }""", "/assets/dist/chunk-ABCD2345.js", ["7d"]),
    ("a nested location with no expires inherits its parent's",
     r"""server {
       location ~ \.js$ {
         expires -1;
         location ~ ^/assets/dist/chunk- { add_header X-A a; }
       }
     }""", "/assets/dist/chunk-ABCD2345.js", ["-1"]),
])
def test_select_follows_nginx_level_by_level(name: str, conf: str, url: str, expires: list[str]) -> None:
    assert _expires(conf, url) == expires, name


@pytest.mark.parametrize("name, conf, revalidates", [
    ("server-level immutable is inherited by a location with no add_header",
     r"""server {
       add_header Cache-Control "public, immutable";
       location ~ ^/assets/dist/[^/]+\.js$ { expires -1; }
     }""", False),
    ("a location's own add_header replaces the server's",
     r"""server {
       add_header Cache-Control "public, immutable";
       location ~ ^/assets/dist/[^/]+\.js$ { expires -1; add_header X-Frame-Options DENY; }
     }""", True),
    ("expires inherited from the server",
     r"""server {
       expires 7d;
       location ~ ^/assets/dist/[^/]+\.js$ { add_header X-A a; }
     }""", False),
    ("a Cache-Control max-age in the location",
     r"""server {
       location ~ ^/assets/dist/[^/]+\.js$ { expires -1; add_header Cache-Control "max-age=3600"; }
     }""", False),
])
def test_revalidation_follows_add_header_and_expires_inheritance(name: str, conf: str, revalidates: bool) -> None:
    nodes, at = _pick(conf, "/assets/dist/tool.js")
    assert revalidated(nodes, at) is revalidates, (name, cache_of(nodes, at))


def test_a_quoted_regex_quantifier_or_brace_opens_no_block() -> None:
    """`{8}` inside a quoted location regex, and a `{` inside a quoted value,
    are text, as for nginx."""
    conf = r"""server {
      location ~ "^/assets/dist/chunk-[A-Z2-7]{8}\.js$" { expires 7d; add_header X-A "a{b"; }
      location ~ "^/assets/dist/[^/]{1,64}\.js$" { expires -1; }
      location / { try_files $uri =404; }
    }"""
    nodes = nc.parse(conf)
    locs = [n for n in nodes if n.name == "location"]
    assert [n.args for n in locs] == [("~", r"^/assets/dist/chunk-[A-Z2-7]{8}\.js$"),
                                      ("~", r"^/assets/dist/[^/]{1,64}\.js$"), ("/",)]
    assert _expires(conf, "/assets/dist/chunk-ABCD2345.js") == ["7d"]
    assert _expires(conf, "/assets/dist/tool.js") == ["-1"]


@pytest.mark.parametrize("conf", [
    r"server { location ~ ^/assets/dist/[^/]{1,64}\.js$ { expires -1; } }",
    r"server { location ~ ^/x{8}$ { expires -1; } }",
    "server { location / { expires -1; }",
    'server { add_header X "a"b; }',
])
def test_what_nginx_t_rejects_is_rejected(conf: str) -> None:
    """An unquoted `{` ends the token in nginx, so an unquoted `{n}` in a
    location regex is `nginx -t`'s "unknown directive", not a quantifier."""
    with pytest.raises(nc.ConfigError):
        nc.parse(conf)
