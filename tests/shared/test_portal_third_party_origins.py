"""test_portal_third_party_origins.py — which third-party URLs the portal may load (#4527).

lucide-react used to load as a UMD script off unpkg; it is bundled from
tools/portal's lockfile now. These tests keep a CDN from coming back
unnoticed, and keep every Content-Security-Policy in step with what the
loader actually loads:

* nothing in the repo names unpkg at all — the bare host, so a URL split
  across a JS concatenation or JSON-escaped (``https:\\/\\/``) is caught too;
* the loader's CDN table and its offline ``vendor/`` table are read
  fail-closed (every line of the table must parse, single or double
  quotes) and name exactly the resources ``vendor_download.sh --print-urls``
  lists, which are exactly ``_CDN_URLS`` below, each with its reason;
* every place that *loads* a URL — an element's ``src``/``href``/``data``
  (``<script>``, ``<link>``, ``<img>``, ``<iframe>``…), a CSS ``@import`` /
  ``url()``, a Markdown image, and in JS ``import(…)``, ``import … from``,
  ``fetch(…)``, ``new Worker(…)``, ``.src =``, ``setAttribute('src', …)`` —
  in the portal shells and docs pages (``docs/**``: mkdocs passes raw HTML
  through, so a ``<script src>`` in Markdown loads), the portal source and
  the built ``dist/`` (when built) loads either a URL in ``_CDN_URLS`` or a
  host in ``_DOC_LOAD_HOSTS``;
* every Content-Security-Policy is found by the string, not by a list of
  files: each line naming the header must be read by one of the forms
  below (nginx ``add_header`` quoted or not, with a literal or a ``set``
  variable; ingress ``more_set_headers``; a ``<meta http-equiv>`` with
  either quote; Go's header table), or the test fails as "cannot measure";
  every directive that takes sources (all but report-uri / report-to and
  the few that take other values) allows no host the loader does not use,
  and a bare `https:` or `*` counts as every host.

Why load positions and not every URL: docs/** names 70+ hosts in ordinary
hyperlinks (github.com, prometheus.io, example hosts), and an ``<a href>``
loads nothing. Listing them would make the allowlist noise that nobody
reads in review.

Not covered: a load whose URL is assembled at runtime anywhere but the
loader's table (``s.src = base + name``), loads from Python / Go / shell
(the portal ships no such code), and pages outside ``docs/`` and
``tools/portal/src``. Within a host the URL list decides: lucide served
from cdnjs is a new URL and fails, though cdnjs is already allowed.

lucide-react's being bundled is checked by the build itself
(tools/portal/tests/lucide-bundled.test.ts).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import pytest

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

# Hosts a docs Markdown page (the mkdocs site, not the portal) may load from.
_DOC_LOAD_HOSTS = {
    "img.shields.io": "status badges (images) in docs/README-root*.md, the docs site's front page",
    "github.com": "the CI workflow badge image (actions/workflows/…/badge.svg) beside them",
}

# The bare host: no scheme or // required, so 'https://' + 'unpkg.com/…'
# and "https:\/\/unpkg.com" are caught.
_UNPKG = re.compile(r"unpkg\.com", re.I)
_TEXT_SUFFIXES = (".html", ".htm", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".sh",
                  ".yaml", ".yml", ".json", ".conf", ".tpl", ".gotmpl", ".md", ".css",
                  ".py", ".go", ".toml", ".txt", "Dockerfile", "Makefile")


# --------------------------------------------------------------------------
# loader tables
# --------------------------------------------------------------------------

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


# --------------------------------------------------------------------------
# load positions
# --------------------------------------------------------------------------

_LOAD_SITES = (
    # An element that fetches what its src / href / data names (not <a>).
    re.compile(r"""<(?:script|link|img|iframe|frame|source|audio|video|embed|object|track|input|image|use)\b"""
               r"""[^>]*?\s(?:src|href|data|poster|srcset|xlink:href)\s*=\s*\\?["']?(?P<v>[^"'\s>\\]+(?:\\/[^"'\s>\\]*)*)""",
               re.I),
    re.compile(r"""@import\s+(?:url\(\s*)?["']?(?P<v>[^"')\s;]+)""", re.I),
    re.compile(r"""\burl\(\s*["']?(?P<v>[^"')\s]+)""", re.I),
    re.compile(r"""!\[[^\]]*\]\(\s*<?(?P<v>[^)\s>]+)"""),
    re.compile(r"""\b(?:import|fetch|importScripts|Worker|SharedWorker|EventSource|WebSocket|sendBeacon)\s*\(\s*["'`](?P<v>[^"'`\s]+)"""),
    re.compile(r"""\b(?:from|import)\s+["'](?P<v>[^"'\s]+)"""),
    re.compile(r"""\.(?:src|href|data)\s*=\s*["'`](?P<v>[^"'`\s]+)"""),
    re.compile(r"""setAttribute\(\s*["'](?:src|href|data)["']\s*,\s*["'`](?P<v>[^"'`\s]+)"""),
)
_ABSOLUTE = re.compile(r"(?:[a-z][a-z0-9+.-]*:)?//", re.I)


def loaded_urls(text: str) -> list[str]:
    """Absolute URLs *text* loads, JSON-unescaped; relative ones are skipped."""
    out = []
    for site in _LOAD_SITES:
        for m in site.finditer(text):
            v = m.group("v").replace("\\/", "/")
            if _ABSOLUTE.match(v):
                out.append(v if not v.startswith("//") else "https:" + v)
    return out


def load_violation(url: str, *, docs_page: bool = False) -> str | None:
    """Why loading *url* is not allowed, or None. ``_DOC_LOAD_HOSTS`` counts
    only on a docs Markdown page, never in the portal's shells or source."""
    host = urlsplit(url).hostname
    if host in _CDN_HOSTS:
        return None if url in _CDN_URLS else f"{url} (a {host} URL not in _CDN_URLS)"
    return None if docs_page and host in _DOC_LOAD_HOSTS else url


def _load_scan_files() -> list[Path]:
    files = [p for p in repo_files(".html", ".htm", ".md", ".js", ".mjs", ".css")
             if p.relative_to(_REPO).parts[0] == "docs"]
    files += [p for p in repo_files(".js", ".mjs", ".jsx", ".ts", ".tsx", ".css", ".html")
              if p.relative_to(_REPO).as_posix().startswith("tools/portal/src/")]
    return files


# --------------------------------------------------------------------------
# CSP
# --------------------------------------------------------------------------

_V = r"""(?:"(?P<dq>[^"]*)"|'(?P<sq>[^']*)')"""
_CSP_FORMS = (
    re.compile(r"""add_header\s+(["']?)Content-Security-Policy\1\s+(?:"""
               r"""(?:"(?P<dq>[^"]*)"|'(?P<sq>[^']*)')|\$(?P<var>\w+))""", re.I),
    re.compile(r"""more_set_headers\s+(["'])Content-Security-Policy\s*:\s*(?P<dq>[^"']*)\1""", re.I),
    re.compile(r"""http-equiv\s*=\s*["']Content-Security-Policy["'][^>]*?\bcontent\s*=\s*""" + _V, re.I),
    re.compile(r"""\bcontent\s*=\s*""" + _V + r"""[^>]*?http-equiv\s*=\s*["']Content-Security-Policy["']""", re.I),
    re.compile(r"""["']Content-Security-Policy["']\s*,\s*""" + _V, re.I),
)
_COMMENT = re.compile(r"^\s*(?:#|//|\*|/\*|<!--|\{\{-?\s*/\*)")
# Files that name the header without declaring one, each with its reason.
_CSP_MENTION_EXEMPT = (
    (lambda rel: rel.endswith(".md"), "prose; a <meta> CSP in Markdown is still parsed"),
    (lambda rel: rel.startswith("tests/") or rel.endswith("_test.go"), "test fixtures"),
    (lambda rel: rel.startswith("docs/schemas/"), "vendored CRD schema text"),
)
_BINARY = (".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".woff", ".woff2", ".ttf",
           ".pdf", ".gz", ".tgz", ".zip", ".jar")


def csp_policies(text: str) -> tuple[list[tuple[int, str | None]], set[int]]:
    """``([(line, policy or None)], lines covered)``: every CSP *text* declares;
    ``None`` is one whose value this reader cannot resolve (an unset var)."""
    found, covered = [], set()
    for form in _CSP_FORMS:
        for m in form.finditer(text):
            first = text.count("\n", 0, m.start()) + 1
            covered.update(range(first, text.count("\n", 0, m.end()) + 2))
            groups = m.groupdict()
            policy = groups.get("dq") if groups.get("dq") is not None else groups.get("sq")
            if groups.get("var"):
                s = re.search(r"\bset\s+\$" + groups["var"] + r"\s+" + _V, text)
                policy = (s.group("dq") if s.group("dq") is not None else s.group("sq")) if s else None
            found.append((first, policy))
    return found, covered


def csp_scan() -> tuple[list[tuple[str, int, str | None]], list[str]]:
    """(sites, unread mentions) over every text file in the repo."""
    sites, unread = [], []
    for path in repo_files():
        rel = path.relative_to(_REPO).as_posix()
        if path.suffix.lower() in _BINARY or path == _SELF:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if "content-security-policy" not in text.lower():
            continue
        policies, covered = csp_policies(text)
        sites += [(rel, line, p) for line, p in policies]
        if any(test(rel) for test, _ in _CSP_MENTION_EXEMPT):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if "content-security-policy" in line.lower() and n not in covered and not _COMMENT.match(line):
                unread.append(f"{rel}:{n}: {line.strip()[:120]}")
    return sites, unread


# Directives whose values are not sources; every other directive is read.
_NON_SOURCE_DIRECTIVES = frozenset({
    "report-uri", "report-to", "sandbox", "trusted-types", "require-trusted-types-for",
    "upgrade-insecure-requests", "block-all-mixed-content", "plugin-types", "referrer",
    "require-sri-for",
})
_LOCAL_SCHEMES = frozenset({"data:", "blob:"})


def csp_sources(policy: str) -> set[str]:
    """Host sources of every source-taking directive: every source that is
    not a keyword ('self', 'unsafe-inline', 'none', …) or data:/blob:. A bare
    network scheme (`https:`) or `*` allows every host and is returned as
    `*`, which no loader host equals."""
    hosts = set()
    for directive in policy.split(";"):
        parts = directive.split()
        if not parts or parts[0].lower() in _NON_SOURCE_DIRECTIVES:
            continue
        for token in parts[1:]:
            if token.startswith("'") or token.lower() in _LOCAL_SCHEMES:
                continue
            if token == "*" or re.fullmatch(r"[a-z][a-z0-9+.-]*:", token, re.I):
                hosts.add("*")
                continue
            hosts.add(urlsplit(token if "//" in token else "//" + token).hostname or token)
    return hosts


def _csp_violations(sites) -> list[str]:
    return [f"{rel}:{line}: " + ("value not readable" if p is None else str(sorted(csp_sources(p) - _CDN_HOSTS)))
            for rel, line, p in sites if p is None or csp_sources(p) - _CDN_HOSTS]


# --------------------------------------------------------------------------
# the real tree
# --------------------------------------------------------------------------

def test_nothing_references_unpkg() -> None:
    """lucide-react is bundled; nothing may name unpkg again, the built dist
    included when it is there."""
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


def test_the_loader_tables_are_the_vendor_download_list() -> None:
    """The loader loads `cdn` (online) or `local` (offline vendor/) — both must
    name what vendor_download.sh fetches, entry for entry."""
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


def test_every_load_in_the_pages_and_portal_source_is_allowed() -> None:
    bad = []
    for path in _load_scan_files():
        for url in loaded_urls(path.read_text(encoding="utf-8", errors="replace")):
            if (why := load_violation(url, docs_page=path.suffix == ".md")) is not None:
                bad.append(f"{path.relative_to(_REPO)}: {why}")
    assert not bad, ("loads a third-party URL not in _CDN_URLS / _DOC_LOAD_HOSTS:\n  "
                     + "\n  ".join(bad))


def test_every_load_in_the_built_dist_is_allowed() -> None:
    if not _DIST.is_dir() or not any(_DIST.glob("*.js")):
        pytest.skip("docs/assets/dist is not built (make portal-build); "
                    "lucide-bundled.test.ts checks the bundles in Portal Tests")
    bad = [f"{p.name}: {why}" for p in sorted(_DIST.iterdir()) if p.suffix in (".js", ".css")
           for url in loaded_urls(p.read_text(encoding="utf-8", errors="replace"))
           if (why := load_violation(url)) is not None]
    assert not bad, "the bundles load:\n  " + "\n  ".join(bad)


def test_every_csp_is_read_and_allows_only_hosts_the_loader_uses() -> None:
    """Every line naming the header is read by a known form (else: cannot
    measure, fail), and no policy allows a host the loader does not use."""
    sites, unread = csp_scan()
    assert not unread, ("Content-Security-Policy named where no known form reads it "
                        "(cannot measure):\n  " + "\n  ".join(unread))
    portal = [s for s in sites if s[2] and "script-src" in s[2]]
    assert len(portal) >= 3, f"expected the three portal nginx CSPs, found {sites}"
    bad = _csp_violations(sites)
    assert not bad, "CSP allows hosts the loader does not load from:\n  " + "\n  ".join(bad)


# --------------------------------------------------------------------------
# the readers, table-driven: each row is a way around the guard
# --------------------------------------------------------------------------

_JSD = "https://cdn.jsdelivr.net/npm/lucide-react@0.436.0/dist/umd/lucide-react.min.js"


@pytest.mark.parametrize("text", [
    "<script src='https://unpkg.com/x'></script>",
    "<script src=\"//unpkg.com/lucide-react\"></script>",
    "var u = 'https://' + 'unpkg.com/lucide-react@0.436.0/dist/umd/lucide-react.min.js';",
    '{"src":"https:\\/\\/unpkg.com\\/lucide-react"}',
    "script-src 'self' UNPKG.COM",
])
def test_the_unpkg_pattern_needs_no_scheme(text: str) -> None:
    assert _UNPKG.search(text)


@pytest.mark.parametrize("name, text", [
    ("page script", f'<html><script src="{_JSD}"></script></html>'),
    ("loader raw script", f'<script src="{_JSD}"></script>\n<style>'),
    ("markdown raw html", f'# x\n\n<script src="{_JSD}"></script>\n'),
    ("protocol-relative link", '<link rel="stylesheet" href="//cdn.jsdelivr.net/x.css">'),
    ("json-escaped attr", '"<script src=\\"https:\\/\\/cdn.jsdelivr.net\\/x.js\\">"'),
    ("dynamic import", f"await import('{_JSD}');"),
    ("static import", "import x from 'https://esm.sh/lucide-react';"),
    ("fetch", "fetch(`https://cdn.jsdelivr.net/x.json`)"),
    ("src assignment", f"s.src = '{_JSD}';"),
    ("setAttribute", f"s.setAttribute('src', '{_JSD}');"),
    ("css import", "@import url('https://fonts.googleapis.com/css2?family=X');"),
    ("markdown image", "![x](https://cdn.jsdelivr.net/x.png)"),
    ("new url on an allowed host", '<script src="https://cdnjs.cloudflare.com/ajax/libs/lucide/0.436.0/lucide.min.js"></script>'),
])
def test_a_load_off_the_list_is_caught(name: str, text: str) -> None:
    urls = loaded_urls(text)
    assert urls and all(load_violation(u) for u in urls), (name, urls)


@pytest.mark.parametrize("text", [
    '<a href="https://github.com/x">x</a>',
    '<script src="dist/tool.js"></script>',
    f'<script src="{next(iter(_CDN_URLS))}"></script>',
])
def test_a_hyperlink_a_relative_load_or_a_listed_url_is_allowed(text: str) -> None:
    assert not [u for u in loaded_urls(text) if load_violation(u)]


def test_a_docs_badge_host_is_allowed_on_a_docs_page_only() -> None:
    url = loaded_urls("![v](https://img.shields.io/badge/v-1-green)")[0]
    assert load_violation(url, docs_page=True) is None
    assert load_violation(url) == url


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


@pytest.mark.parametrize("name, text", [
    ("quoted header name",
     "add_header \"Content-Security-Policy\" \"default-src 'self'; script-src https://cdn.jsdelivr.net\" always;"),
    ("set variable",
     "set $csp \"default-src 'self'; script-src https://cdn.jsdelivr.net\";\n"
     "add_header Content-Security-Policy $csp always;"),
    ("single-quoted meta",
     "<meta http-equiv=\"Content-Security-Policy\" content='default-src https://cdn.jsdelivr.net'>"),
    ("content before http-equiv",
     "<meta content=\"script-src https://cdn.jsdelivr.net\" http-equiv=\"Content-Security-Policy\">"),
    ("ingress more_set_headers",
     "more_set_headers \"Content-Security-Policy: script-src https://cdn.jsdelivr.net\";"),
    ("non-fetch directives",
     "add_header Content-Security-Policy \"default-src 'self'; base-uri https://cdn.jsdelivr.net; "
     "form-action https://evil.example\";"),
    ("fenced-frame-src",
     "add_header Content-Security-Policy \"default-src 'self'; fenced-frame-src https://evil.example\";"),
    ("bare host", "add_header Content-Security-Policy \"script-src 'self' unpkg.com\";"),
    ("wildcard subdomain", "add_header Content-Security-Policy \"script-src https://*.cloudflare.com\";"),
    ("bare scheme", "add_header Content-Security-Policy \"script-src 'self' https:\";"),
    ("unset variable", "add_header Content-Security-Policy $nowhere always;"),
])
def test_each_csp_form_is_read_and_its_extra_host_caught(name: str, text: str) -> None:
    policies, covered = csp_policies(text)
    mention = next(n for n, line in enumerate(text.splitlines(), 1)
                   if "content-security-policy" in line.lower())
    assert mention in covered, f"{name}: the line naming the header is not read"
    assert _csp_violations([("x", line, p) for line, p in policies]), (name, policies)


def test_an_unreadable_csp_line_counts_as_unmeasured(tmp_path, monkeypatch) -> None:
    """A header named in a form no reader knows is a failure, not a pass."""
    policies, covered = csp_policies('proxy_set_header Content-Security-Policy "x";')
    assert not policies and 1 not in covered


@pytest.mark.parametrize("policy, hosts", [
    ("default-src 'self'; script-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com; img-src 'self' data:",
     {"cdnjs.cloudflare.com"}),
    ("script-src 'self' unpkg.com https://cdn.example.org/x/; object-src 'none'",
     {"unpkg.com", "cdn.example.org"}),
    ("default-src 'none'; frame-ancestors 'none'", set()),
    ("script-src 'self' https:; img-src 'self' data: blob:", {"*"}),
    ("default-src *", {"*"}),
    ("default-src 'self'; report-uri https://r.example/csp; report-to csp-ep; sandbox allow-scripts", set()),
    ("base-uri https://b.example; form-action https://f.example", {"b.example", "f.example"}),
])
def test_csp_sources_reads_hosts_with_and_without_a_scheme(policy: str, hosts: set[str]) -> None:
    assert csp_sources(policy) == hosts
