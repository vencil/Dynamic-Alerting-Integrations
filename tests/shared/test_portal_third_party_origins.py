"""test_portal_third_party_origins.py — which third-party hosts the portal may load from (#4527).

lucide-react used to load as a UMD script off unpkg; it is bundled from
tools/portal's lockfile now. These tests keep a CDN from coming back
unnoticed, and keep every Content-Security-Policy in step with what the
loader actually loads:

* nothing in the repo references unpkg (a page, a script, a CSP, the vendor
  download list, a doc's raw HTML);
* the loader's CDN table and its offline ``vendor/`` table name exactly the
  resources ``vendor_download.sh --print-urls`` lists, so neither side can
  gain an entry alone;
* every CDN host the loader uses is in ``_CDN_HOSTS`` below, each with the
  reason it is still there — a new one needs an entry here, in review;
* every Content-Security-Policy in the repo (the sites are found by scanning,
  not listed) allows no host the loader does not use.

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
_LOADER = _REPO / "docs" / "assets" / "jsx-loader.html"
_VENDOR_DOWNLOAD = _REPO / "scripts" / "tools" / "vendor_download.sh"
_PORTAL_PACKAGE = _REPO / "tools" / "portal" / "package.json"
_PORTAL_LOCK = _REPO / "tools" / "portal" / "package-lock.json"

# The CDN hosts the loader may still load from, each with its reason. Adding a
# host is a decision for review, not a side effect of editing the loader.
_CDN_HOSTS = {
    "cdnjs.cloudflare.com":
        "React / ReactDOM UMD globals; the tool bundles carry their own React, "
        "so nothing on the page reads these any more (follow-up to drop them)",
}

# Any reference to unpkg, with or without a scheme.
_UNPKG = re.compile(r"(?:https?:)?//(?:[\w-]+\.)*unpkg\.com", re.I)

# A CSP as nginx sends it, or as a page declares it.
_CSP_SITES = (
    re.compile(r"add_header\s+Content-Security-Policy\s+\"([^\"]+)\"", re.I),
    re.compile(r"add_header\s+Content-Security-Policy\s+'([^']+)'", re.I),
    re.compile(r"http-equiv=[\"']Content-Security-Policy[\"'][^>]*\bcontent=\"([^\"]+)\"", re.I),
    re.compile(r"\bcontent=\"([^\"]+)\"[^>]*http-equiv=[\"']Content-Security-Policy[\"']", re.I),
)
_CONFIG_SUFFIXES = (".conf", ".yaml", ".yml", ".tpl", ".gotmpl", ".html", ".htm")


def _js_object(html: str, name: str) -> dict[str, str]:
    """The ``key: 'value'`` pairs of ``var <name> = { … };`` in the loader."""
    m = re.search(r"\bvar\s+" + re.escape(name) + r"\s*=\s*\{(.*?)\};", html, re.S)
    assert m, f"jsx-loader.html: no `var {name} = {{…}}` table"
    pairs = re.findall(r"(\w+)\s*:\s*((?:vendorBase\s*\+\s*)?'[^']*')", m.group(1))
    assert pairs, f"jsx-loader.html: `{name}` has no entries"
    return {k: v.split("'")[1] for k, v in pairs}


def _vendor_list() -> dict[str, str]:
    bash = shutil.which("bash") or pytest.skip("bash is not on PATH")
    proc = subprocess.run([bash, str(_VENDOR_DOWNLOAD), "--print-urls"], cwd=_REPO,
                          capture_output=True, text=True, encoding="utf-8",
                          timeout=30, check=False)
    assert proc.returncode == 0, proc.stderr
    pairs = dict(line.split(" ", 1) for line in proc.stdout.splitlines() if line.strip())
    assert pairs, "vendor_download.sh --print-urls listed nothing"
    return pairs


def csp_sources(policy: str) -> set[str]:
    """Host sources of a CSP: every source that is not a keyword ('self',
    'unsafe-inline', 'none', …) or a bare scheme (data:, blob:)."""
    hosts = set()
    for directive in policy.split(";"):
        for token in directive.split()[1:]:
            if token.startswith("'") or re.fullmatch(r"[a-z][a-z0-9+.-]*:", token, re.I):
                continue
            hosts.add(urlsplit(token if "//" in token else "//" + token).hostname or token)
    return hosts


def csp_sites() -> list[tuple[str, str]]:
    """(repo path, policy) for every CSP the repo declares."""
    found = []
    for path in repo_files(*_CONFIG_SUFFIXES):
        text = path.read_text(encoding="utf-8", errors="replace")
        for pattern in _CSP_SITES:
            for m in pattern.finditer(text):
                found.append((str(path.relative_to(_REPO)), m.group(1)))
    return found


def test_nothing_references_unpkg() -> None:
    """lucide-react is bundled; nothing may load from unpkg again. Markdown
    too: mkdocs passes raw HTML through, so a <script src> there loads."""
    hits = []
    for path in repo_files(".html", ".js", ".mjs", ".jsx", ".ts", ".tsx", ".sh",
                           ".yaml", ".yml", ".json", ".conf", ".tpl", ".md"):
        if _UNPKG.search(path.read_text(encoding="utf-8", errors="replace")):
            hits.append(str(path.relative_to(_REPO)))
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


def test_every_cdn_host_the_loader_uses_has_a_reason() -> None:
    cdn = _js_object(_LOADER.read_text(encoding="utf-8"), "cdn")
    hosts = {urlsplit(u).hostname for u in cdn.values()}
    unexplained = sorted(hosts - set(_CDN_HOSTS))
    assert not unexplained, (
        f"jsx-loader.html loads from {unexplained}: bundle it (tools/portal) instead, "
        f"or add the host to _CDN_HOSTS with the reason it cannot be bundled")
    stale = sorted(set(_CDN_HOSTS) - hosts)
    assert not stale, f"_CDN_HOSTS lists {stale}, which the loader no longer loads: remove it"


def test_every_csp_allows_only_hosts_the_loader_uses() -> None:
    """A CSP that allows a host the page never loads is an open door; the
    sites are every CSP in the repo, found by scanning."""
    sites = csp_sites()
    portal = [s for s in sites if "script-src" in s[1] or "default-src 'self'" in s[1]]
    assert len(portal) >= 3, f"expected the three portal nginx CSPs, found {sites}"
    cdn = _js_object(_LOADER.read_text(encoding="utf-8"), "cdn")
    loaded = {urlsplit(u).hostname for u in cdn.values()}
    bad = [f"{path}: {sorted(csp_sources(policy) - loaded)}"
           for path, policy in sites if csp_sources(policy) - loaded]
    assert not bad, "CSP allows hosts the loader does not load from:\n  " + "\n  ".join(bad)


@pytest.mark.parametrize("policy, hosts", [
    ("default-src 'self'; script-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com; img-src 'self' data:",
     {"cdnjs.cloudflare.com"}),
    ("script-src 'self' unpkg.com https://cdn.example.org/x/; object-src 'none'",
     {"unpkg.com", "cdn.example.org"}),
    ("default-src 'none'; frame-ancestors 'none'", set()),
])
def test_csp_sources_reads_hosts_with_and_without_a_scheme(policy: str, hosts: set[str]) -> None:
    assert csp_sources(policy) == hosts
