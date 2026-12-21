"""test_portal_third_party_origins.py — which third-party URLs the shipped portal may load (#4527).

lucide-react used to load as a UMD script off unpkg, and React / ReactDOM
as UMD scripts off cdnjs; all three are bundled from tools/portal's lockfile
now, so the portal loads no third-party URL at all (``_CDN_URLS`` is empty).
Scope: what the portal ships — the da-portal image and the two Helm charts
that serve it.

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
  version, derived from ``_CDN_URLS``.

A CSP declared anywhere else in the repo is a failure too ("not read"),
unless the file is listed in ``_CSP_MENTION_EXEMPT`` with its reason.

The rest is early warning, not the boundary, and is not complete:

* nothing names unpkg (the bare host, so concatenation and JSON escaping
  are caught), except the files in ``_UNPKG_MENTION_EXEMPT``, each with its
  reason;
* a scan of the load sites it can recognise (``src``/``href``/``data`` on
  loading elements, ``@import``/``url()``, ``import()``, ``import from``,
  a call whose first argument is the URL, to a name in
  tools/portal/tests/network-names.json (``fetch()``, ``new Worker()``, ...),
  ``.src =``, ``setAttribute``) in the
  shipped pages, the portal source and the built bundles. It misses
  entity-encoded URLs, srcset candidates after the first, image-set(),
  ``xhr.open``, values holding ``>``, and anything assembled at runtime;
  the CSP stops those.

Each page is read for a 200 and a 404 response: without ``always`` nginx
adds the CSP to 2xx/3xx responses only, so an error page would go out with
none. Where ``report-uri``/``report-to`` send reports is not read: a policy
with either fails closed. nginx's ``\\t``/``\\r``/``\\n`` escapes inside a
quoted value are read as the characters, so such a value fails as
unreadable (a line break) or is read as nginx sends it (a tab).

Not covered: the mkdocs site (mkdocs.yml, served by GitHub Pages, whose
headers this repo does not set — its copy of docs/assets/jsx-loader.html
runs with no CSP); non-HTML documents opened directly (an .svg); the Go
API's own header (components/tenant-api, default-src 'none').

lucide-react's being bundled is checked by the build itself
(tools/portal/tests/lucide-bundled.test.ts); React's is
``import { createRoot } from 'react-dom/client'`` in
tools/portal/entries/mount-tool.jsx, which every tool's entry calls.
"""
from __future__ import annotations

import functools
import json
import os
import posixpath
import re
from pathlib import Path
from urllib.parse import urlsplit

import pytest

import _nginx_conf as nc
from _tree import repo_files

_REPO = Path(__file__).resolve().parents[2]
_SELF = Path(__file__).resolve()
_DIST = _REPO / "docs" / "assets" / "dist"
_PORTAL_PACKAGE = _REPO / "tools" / "portal" / "package.json"
_PORTAL_LOCK = _REPO / "tools" / "portal" / "package-lock.json"

# Every third-party URL the portal may load, each with its reason. Adding one
# is a decision for review: bundle it from tools/portal's lockfile instead
# where at all possible (an air-gapped deployment cannot reach a CDN). Empty
# since React / ReactDOM stopped loading as UMD scripts off cdnjs (#4783).
_CDN_URLS: dict[str, str] = {}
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
# Directives that do not fall back to default-src (CSP Level 3: they are not
# fetch directives), so leaving one out allows anything: each must be present.
# The portal sets no <base>, so base-uri admits only 'none' (#4881).
_CSP_NO_FALLBACK = ("base-uri", "form-action", "frame-ancestors")
_CSP_ALLOWED["base-uri"] = {"'none'"}
# The image's own policy allows no inline script or style (#4984); the charts
# keep 'unsafe-inline' until they include the image's headers file
# (test_portal_nginx_single_source.py, _LOOSEN).
_CSP_ALLOWED_IMAGE = {name: allowed - {"'unsafe-inline'"} for name, allowed in _CSP_ALLOWED.items()}
_CSP_SOURCE_DIRECTIVES = frozenset({
    "default-src", "script-src", "script-src-elem", "script-src-attr", "style-src",
    "style-src-elem", "style-src-attr", "img-src", "font-src", "connect-src", "media-src",
    "object-src", "frame-src", "child-src", "worker-src", "manifest-src", "prefetch-src",
    "fenced-frame-src", "base-uri", "form-action", "frame-ancestors",
})
# Directives whose values are not sources.
# Where a report goes is not read: a policy that sends reports fails closed
# until the guard learns what an acceptable destination is (#4867 L4).
_CSP_REPORT_DIRECTIVES = frozenset({"report-uri", "report-to"})
_CSP_OTHER_DIRECTIVES = frozenset({
    "sandbox", "trusted-types", "require-trusted-types-for",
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


def policy_violations(value: str, allowlist: "dict[str, set[str]] | None" = None) -> list[str]:
    """Why the CSP *value* is not acceptable under *allowlist* (default
    ``_CSP_ALLOWED``); empty when it is."""
    allowlist = _CSP_ALLOWED if allowlist is None else allowlist
    if "$" in value or "\n" in value or "\r" in value:
        return [f"cannot read the value (a variable or a line break): {value[:80]!r}"]
    out, seen = [], set()
    for part in value.split(";"):
        words = part.split()
        if not words:
            continue
        name, sources = words[0], words[1:]
        if name in _CSP_REPORT_DIRECTIVES:
            out.append(f"{name} sends reports to {sources}: the destination is not read (fails closed)")
            continue
        if name not in _CSP_SOURCE_DIRECTIVES | _CSP_OTHER_DIRECTIVES:
            out.append(f"unknown directive {name!r} (fails closed)")
            continue
        if name in seen:
            out.append(f"{name} given twice")
        seen.add(name)
        if name in _CSP_SOURCE_DIRECTIVES:
            allowed = allowlist.get(name, _CSP_DEFAULT_ALLOWED)
            extra = [s for s in sources if s not in allowed]
            if extra:
                out.append(f"{name} allows {extra}, not in the allowlist")
    if "default-src" not in seen:
        out.append("no default-src: every directive it does not name is unrestricted")
    for name in _CSP_NO_FALLBACK:
        if name not in seen:
            out.append(f"no {name}: it does not fall back to default-src, so leaving it out allows anything")
    return out


def _document_urls() -> list[str]:
    """The portal pages the image serves: the loader and the Hub tree."""
    pages = [p.relative_to(_REPO).as_posix() for p in repo_files(".html")]
    urls = ["/", "/assets/jsx-loader.html"]
    urls += ["/interactive/" + p[len("docs/interactive/"):] for p in pages if p.startswith("docs/interactive/")]
    assert "/interactive/index.html" in urls, urls
    return urls


def csp_violations(text: str, allowlist: "dict[str, set[str]] | None" = None) -> list[str]:
    """Per server and page: the CSP the config sends, and what is wrong with it
    under *allowlist* (default ``_CSP_ALLOWED``)."""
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
            # A 404 or 500 page is a document too: without `always` nginx
            # sends it with no CSP (#4867 L4).
            for status in (200, 404):
                values = nc.headers(nodes, at, "Content-Security-Policy", status)
                where = f"server@{nodes[s].line} {url} {status} (line {nodes[at].line})"
                if nc.headers(nodes, at, "Content-Security-Policy-Report-Only", status):
                    out.append(f"{where}: a Content-Security-Policy-Report-Only header "
                               "sends reports this guard does not read (fails closed)")
                if not values:
                    out.append(f"{where}: no Content-Security-Policy")
                for v in values:
                    out += [f"{where}: {why}" for why in policy_violations(v, allowlist)]
    return out


@pytest.mark.parametrize("config_id", nc.SHIPPED_IDS)
def test_every_shipped_page_has_a_csp_within_the_allowlist(config_id: str) -> None:
    allowlist = _CSP_ALLOWED_IMAGE if config_id == nc.SHIPPED_IDS[0] else _CSP_ALLOWED
    bad = csp_violations(nc.shipped_config(config_id), allowlist)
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


@functools.cache
def _text_files() -> "tuple[tuple[str, str], ...]":
    return tuple((p.relative_to(_REPO).as_posix(), p.read_text(encoding="utf-8", errors="replace"))
                 for p in repo_files() if p.suffix.lower() not in _BINARY and p != _SELF)


def test_no_csp_is_declared_where_this_guard_does_not_read() -> None:
    bad = csp_inventory(list(_text_files()))
    assert not bad, ("Content-Security-Policy named where this guard does not read it "
                     "(add the config to _nginx_conf, or exempt it with a reason):\n  " + "\n  ".join(bad))


def test_every_csp_mention_exemption_still_exempts_a_file() -> None:
    """An exemption that matches no file naming the header is stale: it only
    widens what a future file may get past the inventory above."""
    naming = [rel for rel, text in _text_files() if "content-security-policy" in text.lower()]
    stale = [why for test, why in _CSP_MENTION_EXEMPT if not any(test(rel) for rel in naming)]
    assert not stale, f"_CSP_MENTION_EXEMPT entries that exempt nothing (delete them): {stale}"


# --------------------------------------------------------------------------
# early warning: unpkg, recognisable load sites
# --------------------------------------------------------------------------

# The bare host: no scheme or // required, so 'https://' + 'unpkg.com/…'
# and "https:\/\/unpkg.com" are caught.
_UNPKG = re.compile(r"unpkg\.com", re.I)
_TEXT_SUFFIXES = (".html", ".htm", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".sh",
                  ".yaml", ".yml", ".json", ".conf", ".tpl", ".gotmpl", ".md", ".css",
                  ".py", ".go", ".toml", ".txt", "Dockerfile", "Makefile", ".mk")


# Files that name the host to WATCH for it, never to load from it. Exact paths,
# so a new file has to come here with its reason; an entry that stops naming
# unpkg fails below, so the list cannot outlive its reason.
_UNPKG_MENTION_EXEMPT = {
    "scripts/tools/lint/check_docs_site_loads.py":
        "lists unpkg.com among the hosts the pinned Material bundle names, so a "
        "theme upgrade that adds or drops one fails the docs build (#4918)",
    "tests/shared/test_docs_site_loads.py":
        "the fixtures for that check: a theme bundle naming unpkg.com (#4918)",
}


def test_nothing_references_unpkg() -> None:
    files = [p for p in repo_files(*_TEXT_SUFFIXES) if p != _SELF]
    files += sorted(_DIST.glob("*.js")) if _DIST.is_dir() else []
    hits = [p.relative_to(_REPO).as_posix() for p in files
            if _UNPKG.search(p.read_text(encoding="utf-8", errors="replace"))]
    hits = [h for h in hits if h not in _UNPKG_MENTION_EXEMPT]
    assert not hits, "unpkg referenced in:\n  " + "\n  ".join(hits)


@pytest.mark.parametrize("rel", sorted(_UNPKG_MENTION_EXEMPT))
def test_every_unpkg_exemption_still_names_it(rel: str) -> None:
    path = _REPO / rel
    assert path.is_file() and _UNPKG.search(path.read_text(encoding="utf-8")), (
        f"{rel} is exempt from the unpkg scan but no longer names unpkg: drop it from _UNPKG_MENTION_EXEMPT")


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


# The browser APIs that send a request to a URL: the one list this scan and
# tools/portal/tests/network-calls-only-in-api-fetch.test.ts both read (#4918).
_NETWORK_NAMES_FILE = _REPO / "tools" / "portal" / "tests" / "network-names.json"
_NETWORK_DIRECTIVES = frozenset({"connect-src", "webrtc", "worker-src", "script-src"})


def load_network_names(path: Path = _NETWORK_NAMES_FILE) -> dict[str, bool]:
    """Each name in *path* mapped to its ``url_first_argument``. Raises
    ValueError on anything but a non-empty list of distinct identifiers, each
    with a known ``governed_by`` and a boolean ``url_first_argument``: the
    same contract loadNetworkNames() in network-calls-only-in-api-fetch.test.ts
    enforces."""
    doc = json.loads(path.read_text(encoding="utf-8"))
    entries = doc.get("names") if isinstance(doc, dict) else None
    if not isinstance(entries, list) or not entries:
        raise ValueError(f'{path}: "names" must be a non-empty array')
    names: dict[str, bool] = {}
    for i, e in enumerate(entries):
        e = e if isinstance(e, dict) else {}
        name, directive, url_first = e.get("name"), e.get("governed_by"), e.get("url_first_argument")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ValueError(f"{path}: names[{i}].name is not an identifier")
        if not isinstance(directive, str) or directive not in _NETWORK_DIRECTIVES:
            raise ValueError(f"{path}: names[{i}].governed_by is not one of {sorted(_NETWORK_DIRECTIVES)}")
        if not isinstance(url_first, bool):
            raise ValueError(f"{path}: names[{i}].url_first_argument is not true or false")
        if name in names:
            raise ValueError(f"{path}: a name is listed twice")
        names[name] = url_first
    return names


def _call_site(names: dict[str, bool]) -> re.Pattern[str]:
    """``name(<string literal>`` for each name whose first argument is the URL,
    and ``import(`` (a dynamic import)."""
    alternation = "|".join(["import", *(re.escape(n) for n, first in names.items() if first)])
    return re.compile(r"""\b(?:""" + alternation + r""")\s*\(\s*["'`](?P<v>[^"'`\s]+)""")


_CALL_SITE = _call_site(load_network_names())

_LOAD_SITES = (
    re.compile(r"""<(?:script|link|img|iframe|frame|source|audio|video|embed|object|track|input|image|use)\b"""
               r"""[^>]*?\s(?:src|href|data|poster|srcset|xlink:href)\s*=\s*\\?["']?(?P<v>[^"'\s>\\]+(?:\\/[^"'\s>\\]*)*)""",
               re.I),
    re.compile(r"""@import\s+(?:url\(\s*)?["']?(?P<v>[^"')\s;]+)""", re.I),
    re.compile(r"""\burl\(\s*["']?(?P<v>[^"')\s]+)""", re.I),
    _CALL_SITE,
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
         + "; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; frame-ancestors 'self'"
         + "; base-uri 'none'; form-action 'self'")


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
    ("base-uri off the list", _csp(_GOOD.replace("base-uri 'none'", "base-uri https://b.example")),
     "base-uri allows"),
    ("base-uri 'self': the portal sets no <base>",
     _csp(_GOOD.replace("base-uri 'none'", "base-uri 'self'")), "base-uri allows"),
    ("form-action off the list", _csp(_GOOD.replace("form-action 'self'", "form-action https://f.example")),
     "form-action allows"),
    # These three do not fall back to default-src: leaving one out allows anything.
    ("no base-uri", _csp(_GOOD.replace("; base-uri 'none'", "")), "no base-uri"),
    ("no form-action", _csp(_GOOD.replace("; form-action 'self'", "")), "no form-action"),
    ("no frame-ancestors", _csp(_GOOD.replace("; frame-ancestors 'self'", "")), "no frame-ancestors"),
    ("fenced-frame-src", _csp(_GOOD + "; fenced-frame-src https://e.example"), "fenced-frame-src allows"),
    ("connect-src off the list", _csp(_GOOD + "; connect-src 'self' https://api.example"), "connect-src allows"),
    ("the cdnjs React path this portal used to allow",
     _csp(_GOOD.replace("script-src", "script-src https://cdnjs.cloudflare.com/ajax/libs/react/18.3.1/umd/")),
     "not in the allowlist"),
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
    # Without `always` nginx sends the header on 200 but not on an error page.
    ("no always: an error page has no CSP",
     _server(f'add_header Content-Security-Policy "{_GOOD}";'), "no Content-Security-Policy"),
    ("report-uri", _csp(_GOOD + "; report-uri https://r.example/csp"), "sends reports to"),
    ("report-to", _csp(_GOOD + "; report-to csp-endpoint"), "sends reports to"),
    ("report-only header",
     _csp(_GOOD, "\n  add_header Content-Security-Policy-Report-Only \"default-src 'none'; "
          "report-uri https://r.example/c\" always;"), "Report-Only header"),
    # nginx sends no header for an empty value
    ("empty value", _server('add_header Content-Security-Policy "" always;'), "no Content-Security-Policy"),
])
def test_each_way_around_the_csp_fails(name: str, conf: str, reason: str) -> None:
    bad = csp_violations(conf)
    assert any(reason in b for b in bad), (name, bad)


def test_a_quoted_escape_is_read_as_nginx_reads_it() -> None:
    """nginx turns \\t inside a quoted string into a tab: the sources stay apart."""
    assert csp_violations(_csp(_GOOD.replace("img-src 'self' data:", "img-src 'self'\\tdata:"))) == []


@pytest.mark.parametrize("written, read", [
    ('"a\\tb"', "a\tb"), ('"a\\rb\\nc"', "a\rb\nc"), ('"a\\"b"', 'a"b'), ('"a\\xb"', "a\\xb"),
    ("a\\tb", "a\tb"), ('a\\"b', 'a"b'), ("a\\xb", "a\\xb"),
    ('"a\\\\b"', "a\\b"), ("'a\\'b'", "a'b"),
])
def test_escapes_are_read_as_nginx_reads_them(written: str, read: str) -> None:
    """Quoted or bare, `\\t` `\\r` `\\n` are control characters and `\\"` a quote
    (nginx 1.24 sends them so); any other backslash stays."""
    nodes = nc.parse(f"add_header X {written} always;\n")
    assert nodes[0].args[1] == read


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
    ("fetchLater", "fetchLater('https://cdn.jsdelivr.net/x', {activateAfter: 1})"),
    ("WebTransport", "new WebTransport('https://cdn.jsdelivr.net:4433/wt')"),
    ("Worker", f"new Worker('{_JSD}')"),
    ("src assignment", f"s.src = '{_JSD}';"),
    ("setAttribute", f"s.setAttribute('src', '{_JSD}');"),
    ("css import", "@import url('https://fonts.googleapis.com/css2?family=X');"),
    ("the React UMD this portal used to load",
     '<script src="https://cdnjs.cloudflare.com/ajax/libs/react/18.3.1/umd/react.production.min.js"></script>'),
])
def test_a_recognisable_load_off_the_list_is_caught(name: str, text: str) -> None:
    urls = loaded_urls(text)
    assert urls and all(load_violation(u) for u in urls), (name, urls)


@pytest.mark.parametrize("text", [
    '<a href="https://github.com/x">x</a>',
    '<script src="dist/tool.js"></script>',
])
def test_a_hyperlink_or_a_relative_load_is_allowed(text: str) -> None:
    assert not [u for u in loaded_urls(text) if load_violation(u)]


def test_the_call_site_scan_is_built_from_network_names_json() -> None:
    """Built from the file, not written by hand: short of it or beyond it fails."""
    assert _CALL_SITE in _LOAD_SITES
    assert _CALL_SITE.pattern == _call_site(load_network_names()).pattern


@pytest.mark.parametrize("name", [n for n, first in load_network_names().items() if first])
def test_every_listed_name_taking_a_url_first_is_a_load_site(name: str) -> None:
    assert loaded_urls(f"{name}('https://cdn.jsdelivr.net/x')") == ["https://cdn.jsdelivr.net/x"]


def _entry(**o: object) -> str:
    e = {"name": "fetch", "governed_by": "connect-src", "url_first_argument": True, **o}
    return json.dumps({"names": [{k: v for k, v in e.items() if v is not None}]})


def test_a_well_formed_network_names_file_is_read(tmp_path: Path) -> None:
    f = tmp_path / "n.json"
    f.write_text(_entry(), encoding="utf-8")
    assert load_network_names(f) == {"fetch": True}


@pytest.mark.parametrize("text, msg", [
    ("{}", "non-empty array"),
    ('{"names": []}', "non-empty array"),
    (_entry(name="fe tch"), r"names\[0\]\.name is not an identifier"),
    (_entry(name="$fetch"), r"names\[0\]\.name is not an identifier"),
    (_entry(name=None), r"names\[0\]\.name"),
    ('{"names": [null]}', r"names\[0\]\.name is not an identifier"),
    (_entry(governed_by="img-src"), r"names\[0\]\.governed_by"),
    (_entry(governed_by=["connect-src"]), r"names\[0\]\.governed_by"),
    (_entry(governed_by=None), r"names\[0\]\.governed_by"),
    (_entry(url_first_argument="yes"), r"names\[0\]\.url_first_argument"),
    (json.dumps({"names": [{"name": "fetch", "governed_by": "connect-src", "url_first_argument": True}] * 2}),
     "listed twice"),
])
def test_network_names_file_is_refused_when_malformed(tmp_path: Path, text: str, msg: str) -> None:
    f = tmp_path / "n.json"
    f.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=msg):
        load_network_names(f)
