"""No mkdocs nav entry points under docs/internal/ (#4457).

The codename lints leave ``docs/internal/**`` unscanned (MARKDOWN_EXCLUDES in
scripts/tools/lint/check_codename_leak.py) on one premise: an internal page is
built, so links to it resolve, but the public site never offers it to a
reader in its nav. ``not_in_nav: internal/`` does not keep a page out of the
nav, and mkdocs does not warn when the two overlap, so this test is what
holds the premise.
"""
from __future__ import annotations

import posixpath
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
MKDOCS_YML = REPO_ROOT / "mkdocs.yml"


class _Loader(yaml.SafeLoader):
    """SafeLoader that reads mkdocs.yml's python tags (``!!python/name:``)
    and ``!ENV`` as plain values instead of refusing them: only ``nav`` is
    read here."""


_Loader.add_multi_constructor("tag:yaml.org,2002:python/", lambda _l, _s, _n: None)
_Loader.add_multi_constructor("!", lambda _l, _s, _n: None)


def nav_paths(nav) -> list[str]:
    """Every page path in a mkdocs nav, at any depth (a ``title: path`` item,
    a bare path, or a section's list)."""
    out: list[str] = []
    stack = [nav]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, dict):
            stack.extend(item.values())
    return out


_DEFAULT_PORT = {"http": 80, "https": 443}


def _same_host(url, site) -> bool:
    """Same host, case aside; a port written out must be the site's own
    (``:443`` on an https site is the site)."""
    if (url.hostname or "") != (site.hostname or ""):
        return False
    return url.port is None or url.port == (site.port or _DEFAULT_PORT.get(site.scheme))


def _site_relative(p: str, site_url: str | None) -> str | None:
    """*p* as a path under the site's root, or None for a link off the site.
    A URL (``https://host/<site path>/…``, ``//host/…`` included) or a
    path-absolute link (``/<site path>/…``) under *site_url* is a page of this
    site (#4570): mkdocs renders it as a plain link, and it reaches the page
    all the same. Hosts compare without case and with default ports filled
    in; dot segments are resolved before the path is compared."""
    url = urlsplit(p)
    site = urlsplit(site_url or "")
    base = site.path if site.path.endswith("/") else site.path + "/"
    if url.scheme or url.netloc:
        scheme = url.scheme or site.scheme      # `//host/…` takes the page's
        if not site_url or scheme not in ("http", "https") \
                or not _same_host(url, site):
            return None
        path = url.path
    elif p.startswith("/"):
        if not site_url:
            return None
        path = url.path       # a query or fragment is not part of the path
    else:
        return posixpath.normpath(url.path.replace("\\", "/"))
    path = posixpath.normpath(path) + ("/" if path.endswith("/") else "")
    return path[len(base):] if path.startswith(base) else None


def internal_entries(nav, site_url: str | None = None) -> list[str]:
    """The nav paths that resolve under docs_dir's ``internal/``: a relative
    path, or a link under *site_url*. A link off the site is not a page of
    it."""
    out = []
    for p in nav_paths(nav):
        rel = _site_relative(p, site_url)
        if rel is None:
            continue
        parts = [s for s in rel.replace("\\", "/").split("/") if s not in ("", ".")]
        if parts and parts[0] == "internal":
            out.append(p)
    return sorted(out)


def _cfg():
    cfg = yaml.load(MKDOCS_YML.read_text(encoding="utf-8"), Loader=_Loader)  # noqa: S506
    assert isinstance(cfg, dict) and cfg.get("nav"), "mkdocs.yml has no nav: the guard read nothing"
    assert cfg.get("site_url"), "mkdocs.yml has no site_url: links under it cannot be told"
    return cfg


def test_no_nav_entry_points_under_internal():
    cfg = _cfg()
    nav, site = cfg["nav"], cfg["site_url"]
    assert len(nav_paths(nav)) > 50, "the nav parse found almost no pages: the reader broke"
    assert internal_entries(nav, site) == [], (
        "docs/internal/** must stay out of the public nav (the codename lints "
        f"do not scan it): {internal_entries(nav, site)}")


@pytest.mark.parametrize("nav,hit", [
    ([{"A": [{"B": "internal/x.md"}]}], ["internal/x.md"]),
    (["internal/y.md"], ["internal/y.md"]),
    ([{"A": "./internal/z.md"}], ["./internal/z.md"]),
    ([{"A": "scenarios/a.md"}, {"B": "https://example.com/internal/x"}], []),
    ([{"A": "internalx/a.md"}], []),
    ([{"A": "a/../internal/w.md"}], ["a/../internal/w.md"]),
    ([{"A": "internal/v.md#/../../a"}], ["internal/v.md#/../../a"]),
])
def test_the_guard_reads_every_shape_of_nav_entry(nav, hit):
    assert internal_entries(nav) == hit


_SITE = "https://example.org/Proj/"


@pytest.mark.parametrize("entry,hit", [
    # #4570 (CodeRabbit round 7): a link under the site's own URL reaches the
    # internal page as surely as a relative path does
    ("https://example.org/Proj/internal/x/", True),
    ("HTTPS://Example.org/Proj/internal/x/", True),
    ("http://example.org/Proj/internal/", True),
    ("/Proj/internal/x/", True),
    ("https://example.org/Proj/scenarios/a/", False),
    ("https://example.org/Other/internal/x/", False),
    ("https://elsewhere.org/Proj/internal/x/", False),
    ("/Other/internal/x/", False),
    ("mailto:a@example.org", False),
    ("//example.org/Proj/internal/x/", True),
    ("https://example.org:443/Proj/internal/x/", True),
    ("https://example.org/Proj/a/../internal/x/", True),
    ("/Proj/a/../internal/x/", True),
    ("https://example.org:8443/Proj/internal/x/", False),
    ("https://example.org/Proj/internal/../a/", False),
    # #4825 review: dot segments in a fragment or query are not the path's
    ("/Proj/internal/x/#/../../../scenarios/", True),
    ("/Proj/internal/x/?q=/../../../scenarios/", True),
])
def test_a_link_under_site_url_is_a_page_of_the_site(entry, hit):
    assert internal_entries([{"A": entry}], _SITE) == ([entry] if hit else [])
