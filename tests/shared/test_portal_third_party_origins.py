"""test_portal_third_party_origins.py — which third-party URLs the shipped portal may load (#4527).

lucide-react used to load as a UMD script off unpkg; it is bundled from
tools/portal's lockfile now. Scope: what the portal ships — the da-portal
image and the two Helm charts that serve it.

**The boundary is the Content-Security-Policy**, because it is what the
browser enforces: a load it forbids fails however the HTML spells the URL
(entities, srcset, image-set(), xhr, ...). So the main check reads the CSP
each shipped nginx config sends with every portal page — the image's
nginx.conf and the charts as ``helm template`` renders them, with nginx's
location selection and add_header inheritance (tests/shared/_nginx_conf.py)
— and requires, per page and config:

* exactly the policies it can read: a page with no CSP, a value holding a
  variable (``$csp``) or a line break, an unknown or mis-cased directive
  (``scriptSrc``), or a directive given twice fails closed;
* ``default-src`` present, and every source-taking directive's sources a
  subset of ``_CSP_ALLOWED`` (the one allowlist): no wildcard, no bare
  scheme, no bare host — a third-party source is a path pinned to a
  version, derived from ``_CDN_URLS``;
* every URL the loader loads from a CDN allowed by ``script-src``.

A CSP declared anywhere else in the repo is a failure too ("not read"),
unless the file is listed in ``_CSP_MENTION_EXEMPT`` with its reason.

The rest is early warning, not the boundary, and is not complete:

* nothing names unpkg (the bare host, so concatenation and JSON escaping
  are caught);
* the loader's CDN / vendor tables are read fail-closed and equal
  ``vendor_download.sh --print-urls`` and ``_CDN_URLS``;
* a scan of the load sites it can recognise (``src``/``href``/``data`` on
  loading elements, ``@import``/``url()``, ``import()``, ``import from``,
  ``fetch()``, ``new Worker()``, ``.src =``, ``setAttribute``) in the
  shipped pages, the portal source and the built bundles. It misses
  entity-encoded URLs, srcset candidates after the first, image-set(),
  ``xhr.open``, values holding ``>``, and anything assembled at runtime;
  the CSP stops those.

Not modelled (documented, not checked): nginx's ``\\t``/``\\r``/``\\n``
escapes inside a quoted value (read literally, so such a value fails as
unreadable); where ``report-uri``/``report-to`` send reports; and the
``always`` flag — without it nginx adds the CSP to 2xx/3xx responses only,
so a 4xx/5xx page goes out with none.

Not covered: the mkdocs site (mkdocs.yml, served by GitHub Pages, whose
headers this repo does not set — its copy of docs/assets/jsx-loader.html
runs with no CSP); non-HTML documents opened directly (an .svg); the Go
API's own header (components/tenant-api, default-src 'none').

lucide-react's being bundled is checked by the build itself
(tools/portal/tests/lucide-bundled.test.ts).
"""
from __future__ import annotations

import json
import os
import posixpath
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import pytest

import _nginx_conf as nc
from _tree import repo_files

_REPO = Path(__file__).resolve().parents[2]
_SELF = Path(__file__).resolve()
_LOADER = _REPO / "docs" / "assets" / "jsx-loader.html"
_DIST = _REPO / "docs" / "assets" / "dist"
_VENDOR_DOWNLOAD = _REPO / "scripts" / "tools" / "vendor_download.sh"
_PORTAL_PACKAGE = _REPO / "tools" / "portal" / "package.json"
_PORTAL_LOCK = _REPO / "tools" / "portal" / "package-lock.json"

_REACT_REASON = ("React / ReactDOM UMD globals; the tool bundles carry their own React, "
                 "so nothing on the page reads these any more (follow-up to drop them)")
# Every third-party URL the portal may load, each with its reason. Adding one
# — even on a host already here — is a decision for review.
_CDN_URLS = {
    "https://cdnjs.cloudflare.com/ajax/libs/react/18.3.1/umd/react.production.min.js": _REACT_REASON,
    "https://cdnjs.cloudflare.com/ajax/libs/react-dom/18.3.1/umd/react-dom.production.min.js": _REACT_REASON,
}
_CDN_HOSTS = frozenset(urlsplit(u).hostname for u in _CDN_URLS)
# The CSP path source for each: its directory, which carries the version.
_CDN_SOURCES = frozenset(posixpath.dirname(u) + "/" for u in _CDN_URLS)

# The one allowlist: the sources each directive may name. A source-taking
# directive not listed here may name only 'self' / 'none'.
_CSP_ALLOWED = {
    "script-src": {"'self'", "'unsafe-inline'", *_CDN_SOURCES},
    "style-src": {"'self'", "'unsafe-inline'"},
    "img-src": {"'self'", "data:"},
}
_CSP_DEFAULT_ALLOWED = {"'self'", "'none'"}
_CSP_SOURCE_DIRECTIVES = frozenset({
    "default-src", "script-src", "script-src-elem", "script-src-attr", "style-src",
    "style-src-elem", "style-src-attr", "img-src", "font-src", "connect-src", "media-src",
    "object-src", "frame-src", "child-src", "worker-src", "manifest-src", "prefetch-src",
    "fenced-frame-src", "base-uri", "form-action", "frame-ancestors",
})
# Directives whose values are not sources.
_CSP_OTHER_DIRECTIVES = frozenset({
    "report-uri", "report-to", "sandbox", "trusted-types", "require-trusted-types-for",
    "upgrade-insecure-requests", "block-all-mixed-content", "webrtc",
})
# Files that name the header without declaring a portal CSP, each with its reason.
_CSP_MENTION_EXEMPT = (
    (lambda rel: rel.endswith(".md"), "prose"),
    (lambda rel: rel.startswith("tests/") or rel.endswith("_test.go"), "test fixtures"),
    (lambda rel: rel.startswith("docs/schemas/"), "vendored CRD schema text"),
    (lambda rel: rel == "components/tenant-api/internal/handler/security_headers.go",
     "the Go API's own JSON responses (default-src 'none'), not portal pages"),
)
_BINARY = (".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".woff", ".woff2", ".ttf",
           ".pdf", ".gz", ".tgz", ".zip", ".jar")


# --------------------------------------------------------------------------
# CSP: the boundary
# --------------------------------------------------------------------------

def _pinned(source: str) -> bool:
    """A third-party path source with a version segment, ending in `/`."""
    u = urlsplit(source)
    return (u.scheme == "https" and bool(u.hostname) and source.endswith("/")
            and re.search(r"/\d+\.\d+\.\d+/", u.path) is not None)


def policy_violations(value: str) -> list[str]:
    """Why the CSP *value* is not acceptable; empty when it is."""
    if "$" in value or "\n" in value or "\r" in value:
        return [f"cannot read the value (a variable or a line break): {value[:80]!r}"]
    out, seen = [], set()
    for part in value.split(";"):
        words = part.split()
        if not words:
            continue
        name, sources = words[0], words[1:]
        if name not in _CSP_SOURCE_DIRECTIVES | _CSP_OTHER_DIRECTIVES:
            out.append(f"unknown directive {name!r} (fails closed)")
            continue
        if name in seen:
            out.append(f"{name} given twice")
        seen.add(name)
        if name in _CSP_SOURCE_DIRECTIVES:
            allowed = _CSP_ALLOWED.get(name, _CSP_DEFAULT_ALLOWED)
            extra = [s for s in sources if s not in allowed]
            if extra:
                out.append(f"{name} allows {extra}, not in the allowlist")
    if "default-src" not in seen:
        out.append("no default-src: every directive it does not name is unrestricted")
    return out


def _document_urls() -> list[str]:
    """The portal pages the image serves: the loader and the Hub tree."""
    pages = [p.relative_to(_REPO).as_posix() for p in repo_files(".html")]
    urls = ["/", "/assets/jsx-loader.html"]
    urls += ["/interactive/" + p[len("docs/interactive/"):] for p in pages if p.startswith("docs/interactive/")]
    assert "/interactive/index.html" in urls, urls
    return urls


def csp_violations(text: str) -> list[str]:
    """Per server and page: the CSP the config sends, and what is wrong with it."""
    try:
        nodes = nc.parse(text)
    except nc.ConfigError as e:
        return [f"cannot read the config: {e}"]
    servers = nc.servers(nodes)
    if not servers:
        return ["no server block"]
    out = []
    for s in servers:
        for url in _document_urls():
            at = nc.select(nodes, url, s)
            values = nc.headers(nodes, at, "Content-Security-Policy")
            where = f"server@{nodes[s].line} {url} (line {nodes[at].line})"
            if not values:
                out.append(f"{where}: no Content-Security-Policy")
            for v in values:
                out += [f"{where}: {why}" for why in policy_violations(v)]
                srcs = next((p.split()[1:] for p in v.split(";") if p.split()[:1] == ["script-src"]), [])
                for cdn in _CDN_URLS:
                    if not any(s.endswith("/") and cdn.startswith(s) for s in srcs):
                        out.append(f"{where}: script-src does not allow {cdn}, which the loader loads")
    return out


@pytest.mark.parametrize("config_id", nc.SHIPPED_IDS)
def test_every_shipped_page_has_a_csp_within_the_allowlist(config_id: str) -> None:
    bad = csp_violations(nc.shipped_config(config_id))
    assert not bad, f"{config_id}:\n  " + "\n  ".join(bad)


def test_every_third_party_csp_source_is_a_pinned_path() -> None:
    bad = sorted(s for s in _CDN_SOURCES if not _pinned(s))
    assert not bad, f"not a version-pinned path source: {bad}"


def csp_inventory(files: list[tuple[str, str]]) -> list[str]:
    """Files declaring a CSP this guard does not read."""
    out = []
    for rel, text in files:
        if "content-security-policy" not in text.lower():
            continue
        if rel in nc.SOURCE_FILES or any(test(rel) for test, _ in _CSP_MENTION_EXEMPT):
            continue
        out.append(rel)
    return out


def test_no_csp_is_declared_where_this_guard_does_not_read() -> None:
    files = [(p.relative_to(_REPO).as_posix(), p.read_text(encoding="utf-8", errors="replace"))
             for p in repo_files() if p.suffix.lower() not in _BINARY and p != _SELF]
    bad = csp_inventory(files)
    assert not bad, ("Content-Security-Policy named where this guard does not read it "
                     "(add the config to _nginx_conf, or exempt it with a reason):\n  " + "\n  ".join(bad))


# --------------------------------------------------------------------------
# early warning: unpkg, the loader tables, recognisable load sites
# --------------------------------------------------------------------------

# The bare host: no scheme or // required, so 'https://' + 'unpkg.com/…'
# and "https:\/\/unpkg.com" are caught.
_UNPKG = re.compile(r"unpkg\.com", re.I)
_TEXT_SUFFIXES = (".html", ".htm", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".sh",
                  ".yaml", ".yml", ".json", ".conf", ".tpl", ".gotmpl", ".md", ".css",
                  ".py", ".go", ".toml", ".txt", "Dockerfile", "Makefile")


def test_nothing_references_unpkg() -> None:
    files = [p for p in repo_files(*_TEXT_SUFFIXES) if p != _SELF]
    files += sorted(_DIST.glob("*.js")) if _DIST.is_dir() else []
    hits = [str(p.relative_to(_REPO)) for p in files
            if _UNPKG.search(p.read_text(encoding="utf-8", errors="replace"))]
    assert not hits, "unpkg referenced in:\n  " + "\n  ".join(hits)


def test_lucide_react_is_pinned_exactly_and_locked() -> None:
    """The icons ship inside the bundles, so their version is the lockfile's:
    package.json names it exactly, and the lockfile agrees."""
    pkg = json.loads(_PORTAL_PACKAGE.read_text(encoding="utf-8"))
    declared = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}.get("lucide-react")
    assert declared and re.fullmatch(r"\d+\.\d+\.\d+", declared), (
        f"tools/portal/package.json declares lucide-react {declared!r}: not an exact version")
    lock = json.loads(_PORTAL_LOCK.read_text(encoding="utf-8"))
    locked = lock.get("packages", {}).get("node_modules/lucide-react", {}).get("version")
    assert locked == declared, f"package.json pins lucide-react {declared}, the lockfile has {locked}"


_TABLE_ENTRY = re.compile(r"""(\w+)\s*:\s*(?:vendorBase\s*\+\s*)?(['"])([^'"]*)\2\s*,?""")


def _js_object(html: str, name: str) -> dict[str, str]:
    """The ``key: 'value'`` pairs of ``var <name> = { … };`` in the loader.
    Fail-closed: a non-blank, non-comment line that is not one entry fails."""
    m = re.search(r"\bvar\s+" + re.escape(name) + r"\s*=\s*\{(.*?)\};", html, re.S)
    assert m, f"jsx-loader.html: no `var {name} = {{…}}` table"
    pairs, unread = {}, []
    for line in m.group(1).splitlines():
        s = line.strip()
        if not s or s.startswith("//"):
            continue
        e = _TABLE_ENTRY.fullmatch(s)
        if e:
            pairs[e.group(1)] = e.group(3)
        else:
            unread.append(s)
    assert not unread, f"jsx-loader.html `{name}`: lines this test cannot read: {unread}"
    assert pairs, f"jsx-loader.html: `{name}` has no entries"
    return pairs


def _vendor_list() -> dict[str, str]:
    bash = shutil.which("bash") or pytest.skip("bash is not on PATH")
    proc = subprocess.run([bash, str(_VENDOR_DOWNLOAD), "--print-urls"], cwd=_REPO,
                          capture_output=True, text=True, encoding="utf-8",
                          timeout=30, check=False)
    assert proc.returncode == 0, proc.stderr
    pairs = dict(line.split(" ", 1) for line in proc.stdout.splitlines() if line.strip())
    assert pairs, "vendor_download.sh --print-urls listed nothing"
    return pairs


def test_the_loader_tables_are_the_vendor_download_list() -> None:
    html = _LOADER.read_text(encoding="utf-8")
    cdn, local = _js_object(html, "cdn"), _js_object(html, "local")
    vendor = _vendor_list()
    assert cdn.keys() == local.keys(), f"cdn {sorted(cdn)} vs local {sorted(local)}"
    assert sorted(cdn.values()) == sorted(vendor.values()), (
        f"loader CDN table {sorted(cdn.values())} != vendor_download.sh {sorted(vendor.values())}")
    assert sorted(local.values()) == sorted(vendor), (
        f"loader vendor/ table {sorted(local.values())} != vendor_download.sh files {sorted(vendor)}")
    by_url = {url: name for name, url in vendor.items()}
    for key in cdn:
        assert by_url[cdn[key]] == local[key].split("/")[-1], (
            f"loader `{key}`: cdn is {cdn[key]} (vendor file {by_url[cdn[key]]}), "
            f"but local is {local[key]}")


def test_every_cdn_url_the_loader_uses_has_a_reason() -> None:
    cdn = set(_js_object(_LOADER.read_text(encoding="utf-8"), "cdn").values())
    unexplained = sorted(cdn - set(_CDN_URLS))
    assert not unexplained, (
        f"jsx-loader.html loads {unexplained}: bundle it (tools/portal) instead, "
        f"or add the URL to _CDN_URLS with the reason it cannot be bundled")
    stale = sorted(set(_CDN_URLS) - cdn)
    assert not stale, f"_CDN_URLS lists {stale}, which the loader no longer loads: remove it"


_LOAD_SITES = (
    re.compile(r"""<(?:script|link|img|iframe|frame|source|audio|video|embed|object|track|input|image|use)\b"""
               r"""[^>]*?\s(?:src|href|data|poster|srcset|xlink:href)\s*=\s*\\?["']?(?P<v>[^"'\s>\\]+(?:\\/[^"'\s>\\]*)*)""",
               re.I),
    re.compile(r"""@import\s+(?:url\(\s*)?["']?(?P<v>[^"')\s;]+)""", re.I),
    re.compile(r"""\burl\(\s*["']?(?P<v>[^"')\s]+)""", re.I),
    re.compile(r"""\b(?:import|fetch|importScripts|Worker|SharedWorker|EventSource|WebSocket|sendBeacon)\s*\(\s*["'`](?P<v>[^"'`\s]+)"""),
    re.compile(r"""\b(?:from|import)\s+["'](?P<v>[^"'\s]+)"""),
    re.compile(r"""\.(?:src|href|data)\s*=\s*["'`](?P<v>[^"'`\s]+)"""),
    re.compile(r"""setAttribute\(\s*["'](?:src|href|data)["']\s*,\s*["'`](?P<v>[^"'`\s]+)"""),
)
_ABSOLUTE = re.compile(r"(?:[a-z][a-z0-9+.-]*:)?//", re.I)


def loaded_urls(text: str) -> list[str]:
    """Absolute URLs at the load sites this scan recognises (not all of them)."""
    out = []
    for site in _LOAD_SITES:
        for m in site.finditer(text):
            v = m.group("v").replace("\\/", "/")
            if _ABSOLUTE.match(v):
                out.append(v if not v.startswith("//") else "https:" + v)
    return out


def load_violation(url: str) -> str | None:
    host = urlsplit(url).hostname
    if host in _CDN_HOSTS and url not in _CDN_URLS:
        return f"{url} (a {host} URL not in _CDN_URLS)"
    return None if url in _CDN_URLS else url


def _shipped_sources() -> list[Path]:
    """The pages the image ships and the portal source."""
    out = []
    for p in repo_files(".html", ".htm", ".js", ".mjs", ".jsx", ".ts", ".tsx", ".css"):
        rel = p.relative_to(_REPO).as_posix()
        if (rel == "docs/assets/jsx-loader.html" or rel.startswith("docs/interactive/")
                or rel.startswith("tools/portal/src/")):
            out.append(p)
    return out


def test_no_recognisable_load_in_the_pages_or_portal_source_is_off_the_list() -> None:
    bad = [f"{p.relative_to(_REPO)}: {why}" for p in _shipped_sources()
           for url in loaded_urls(p.read_text(encoding="utf-8", errors="replace"))
           if (why := load_violation(url)) is not None]
    assert not bad, "loads a third-party URL not in _CDN_URLS:\n  " + "\n  ".join(bad)


def test_no_recognisable_load_in_the_built_bundles_is_off_the_list() -> None:
    """Runs in the Portal Tests job, which builds first and sets
    PORTAL_DIST_REQUIRED=1: there a missing dist fails instead of skipping."""
    built = sorted(p for p in _DIST.glob("*") if p.suffix in (".js", ".css")) if _DIST.is_dir() else []
    if not built:
        if os.environ.get("PORTAL_DIST_REQUIRED") == "1":
            pytest.fail("docs/assets/dist has no bundles, but PORTAL_DIST_REQUIRED=1")
        pytest.skip("docs/assets/dist is not built (make portal-build); CI checks it in Portal Tests")
    bad = [f"{p.name}: {why}" for p in built
           for url in loaded_urls(p.read_text(encoding="utf-8", errors="replace"))
           if (why := load_violation(url)) is not None]
    assert not bad, "the bundles load:\n  " + "\n  ".join(bad)


# --------------------------------------------------------------------------
# the readers, table-driven
# --------------------------------------------------------------------------

_GOOD = ("default-src 'self'; script-src 'self' 'unsafe-inline' " + " ".join(sorted(_CDN_SOURCES))
         + "; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; frame-ancestors 'self'")


def _server(header_lines: str, locations: str = "location / { try_files $uri /index.html; }") -> str:
    return "server {\n  listen 8080;\n  " + header_lines + "\n  " + locations + "\n}\n"


def test_the_good_policy_passes() -> None:
    assert csp_violations(_server(f'add_header Content-Security-Policy "{_GOOD}" always;')) == []


def _csp(policy: str, extra: str = "") -> str:
    return _server(f'add_header Content-Security-Policy "{policy}" always;{extra}')


# (name, config, the reason that must be reported): each row is pinned to its
# own reason, so a check that another one happens to cover cannot go missing.
@pytest.mark.parametrize("name, conf, reason", [
    ("no CSP at all", _server("add_header X-Frame-Options DENY;"), "no Content-Security-Policy"),
    ("a location's own add_header drops the server's CSP",
     _server(f'add_header Content-Security-Policy "{_GOOD}" always;',
             'location / { add_header Cache-Control no-cache; try_files $uri /index.html; }'),
     "no Content-Security-Policy"),
    ("variable", _server(f"set $csp \"{_GOOD}\";\n  add_header Content-Security-Policy $csp always;"),
     "cannot read the value"),
    ("a variable inside the value", _csp(_GOOD + "; connect-src 'self' $api"), "cannot read the value"),
    ("split across lines", _csp(_GOOD.replace("; style-src", ";\n    style-src")), "cannot read the value"),
    ("camelCase directive", _csp(_GOOD + "; connectSrc https://x.example/"), "unknown directive 'connectSrc'"),
    ("upper-case directive", _csp(_GOOD + "; Connect-Src https://x.example/"), "unknown directive 'Connect-Src'"),
    ("directive twice", _csp(_GOOD + "; default-src *"), "default-src given twice"),
    ("no default-src", _csp(_GOOD.replace("default-src 'self'; ", "")), "no default-src"),
    ("bare host", _csp(_GOOD.replace("script-src", "script-src cdnjs.cloudflare.com")), "not in the allowlist"),
    ("host without a pinned path",
     _csp(_GOOD.replace("script-src", "script-src https://cdnjs.cloudflare.com")), "not in the allowlist"),
    ("wildcard subdomain",
     _csp(_GOOD.replace("script-src", "script-src https://*.cloudflare.com")), "not in the allowlist"),
    ("bare scheme", _csp(_GOOD.replace("img-src", "img-src https:")), "not in the allowlist"),
    ("star", _csp(_GOOD + "; font-src *"), "not in the allowlist"),
    ("base-uri / form-action",
     _csp(_GOOD + "; base-uri https://b.example; form-action https://f.example"), "base-uri allows"),
    ("fenced-frame-src", _csp(_GOOD + "; fenced-frame-src https://e.example"), "fenced-frame-src allows"),
    ("connect-src off the list", _csp(_GOOD + "; connect-src 'self' https://api.example"), "connect-src allows"),
    ("a loader CDN URL not allowed", _csp("default-src 'self'; script-src 'self'"), "script-src does not allow"),
    # What _nginx_conf does not model is a red, not a pass (each measured on
    # nginx 1.24 by the reviewer to send, or be able to send, another CSP).
    ("if block", _csp(_GOOD, '\n  location /x { if ($arg_a) { add_header Content-Security-Policy "default-src *"; } }'),
     "'if' is not modelled"),
    ("named location", _csp(_GOOD, '\n  location @f { add_header Content-Security-Policy "default-src *"; }'),
     "a named location is not modelled"),
    ("try_files to a named location", _server(f'add_header Content-Security-Policy "{_GOOD}" always;',
                                              "location / { try_files $uri @f; }"),
     "try_files to a named location is not modelled"),
    ("rewrite", _csp(_GOOD, "\n  rewrite ^/a$ /b last;"), "'rewrite' is not modelled"),
    ("include", _csp(_GOOD, "\n  include /etc/nginx/conf.d/csp.conf;"), "'include' is not modelled"),
    ("error_page", _csp(_GOOD, "\n  error_page 404 /404.html;"), "'error_page' is not modelled"),
    ("more_set_headers", _csp(_GOOD, "\n  more_set_headers 'Content-Security-Policy: default-src *';"),
     "'more_set_headers' is not modelled"),
    ("add_header_inherit", _csp(_GOOD, "\n  add_header_inherit off;"), "'add_header_inherit' is not modelled"),
])
def test_each_way_around_the_csp_fails(name: str, conf: str, reason: str) -> None:
    bad = csp_violations(conf)
    assert any(reason in b for b in bad), (name, bad)


def test_include_of_mime_types_is_read() -> None:
    """The one include the shipped configs use only maps extensions to types."""
    assert csp_violations(_csp(_GOOD, "\n  include /etc/nginx/mime.types;")) == []


def test_header_name_case_does_not_hide_a_csp() -> None:
    conf = _server(f"add_header content-security-policy \"{_GOOD}; font-src *\";")
    assert any("font-src allows" in b for b in csp_violations(conf))


def test_a_csp_outside_the_read_configs_is_reported() -> None:
    """The inventory is what makes a fifth config, a meta tag or an ingress
    snippet fail instead of going unread."""
    files = [
        ("components/da-portal/nginx.conf", "add_header Content-Security-Policy x;"),
        ("components/da-portal/extra.conf", 'add_header "Content-Security-Policy" "default-src *";'),
        ("docs/assets/x.html", "<meta http-equiv='content-security-policy' content='default-src *'>"),
        ("helm/da-portal/templates/ingress.yaml", 'more_set_headers "Content-Security-Policy: script-src *";'),
        ("docs/governance-security.md", "the Content-Security-Policy header"),
        ("tests/shared/x.py", "Content-Security-Policy"),
    ]
    assert csp_inventory(files) == ["components/da-portal/extra.conf", "docs/assets/x.html",
                                    "helm/da-portal/templates/ingress.yaml"]


@pytest.mark.parametrize("text", [
    "<script src='https://unpkg.com/x'></script>",
    "<script src=\"//unpkg.com/lucide-react\"></script>",
    "var u = 'https://' + 'unpkg.com/lucide-react@0.436.0/dist/umd/lucide-react.min.js';",
    '{"src":"https:\\/\\/unpkg.com\\/lucide-react"}',
    "script-src 'self' UNPKG.COM",
])
def test_the_unpkg_pattern_needs_no_scheme(text: str) -> None:
    assert _UNPKG.search(text)


_JSD = "https://cdn.jsdelivr.net/npm/lucide-react@0.436.0/dist/umd/lucide-react.min.js"


@pytest.mark.parametrize("name, text", [
    ("page script", f'<html><script src="{_JSD}"></script></html>'),
    ("protocol-relative link", '<link rel="stylesheet" href="//cdn.jsdelivr.net/x.css">'),
    ("json-escaped attr", '"<script src=\\"https:\\/\\/cdn.jsdelivr.net\\/x.js\\">"'),
    ("dynamic import", f"await import('{_JSD}');"),
    ("static import", "import x from 'https://esm.sh/lucide-react';"),
    ("fetch", "fetch(`https://cdn.jsdelivr.net/x.json`)"),
    ("src assignment", f"s.src = '{_JSD}';"),
    ("setAttribute", f"s.setAttribute('src', '{_JSD}');"),
    ("css import", "@import url('https://fonts.googleapis.com/css2?family=X');"),
    ("new url on an allowed host", '<script src="https://cdnjs.cloudflare.com/ajax/libs/lucide/0.436.0/lucide.min.js"></script>'),
])
def test_a_recognisable_load_off_the_list_is_caught(name: str, text: str) -> None:
    urls = loaded_urls(text)
    assert urls and all(load_violation(u) for u in urls), (name, urls)


@pytest.mark.parametrize("text", [
    '<a href="https://github.com/x">x</a>',
    '<script src="dist/tool.js"></script>',
    f'<script src="{next(iter(_CDN_URLS))}"></script>',
])
def test_a_hyperlink_a_relative_load_or_a_listed_url_is_allowed(text: str) -> None:
    assert not [u for u in loaded_urls(text) if load_violation(u)]


@pytest.mark.parametrize("name, body", [
    ("double-quoted entry",
     "react: 'https://a/r.js',\n      lucide: \"https://cdn.jsdelivr.net/x.js\""),
    ("two entries on a line", "react: 'https://a/r.js', lucide: 'https://b/l.js'"),
    ("an entry it cannot parse", "react: 'https://a/r.js',\n      lucide: base + 'l.js'"),
])
def test_the_loader_table_is_read_fail_closed(name: str, body: str) -> None:
    html = "var cdn = {\n      " + body + "\n    };"
    if name == "double-quoted entry":
        assert _js_object(html, "cdn")["lucide"] == "https://cdn.jsdelivr.net/x.js"
    else:
        with pytest.raises(AssertionError, match="cannot read"):
            _js_object(html, "cdn")
