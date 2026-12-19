"""test_portal_asset_notice.py — what makes a host page say a file of it did not load (#4984).

Each host page (the Hub, jsx-loader) loads its code and styles as separate
files. When one fails, as when a rolling update sends the request to a pod
of the other version, the page shows its static ``#da-asset-notice`` with a
reload link (tests/e2e/portal-asset-notice.spec.ts runs it in a browser).
That works only while the markup keeps a few properties a browser test does
not pin, read here from the pages themselves:

* the page's asset guard is the first file it loads: a ``<script>`` or
  ``<link>`` load error does not bubble, so the guard's window listener only
  sees the files requested after it;
* the guard hides the notice at DOMContentLoaded when no file had failed;
  the markup's files have answered by then only if it ends with a classic
  script, which holds the parser until it has run (in Chromium a
  stylesheet's error event also arrives before DOMContentLoaded; a later
  error still shows the notice);
* the notice is in the markup with a link that reloads the page, and needs
  no script to be shown;
* the two pages' guards are the same file: two sources, since a source only
  one page loads is what ``_lib_portal_pages`` maps, and no copy may drift.
"""
from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path

import pytest

import _lib_portal_pages

_REPO = Path(__file__).resolve().parents[2]
_PAGES_SRC = _REPO / "tools" / "portal" / "src" / "pages"
_GUARDS = {
    "docs/interactive/index.html": "hub-asset-guard.js",
    "docs/assets/jsx-loader.html": "loader-asset-guard.js",
}


class _Markup(HTMLParser):
    """The files a page loads, in document order, and its notice."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.files: list[tuple[str, str]] = []  # ("script" | "stylesheet", url)
        self.notices: list[dict[str, str | None]] = []
        self.notice_links: list[str | None] = []
        self._in_notice = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        found = dict(attrs)
        if tag == "script" and found.get("src"):
            self.files.append(("script", found["src"] or ""))
        elif tag == "link" and "stylesheet" in (found.get("rel") or "").lower().split():
            self.files.append(("stylesheet", found.get("href") or ""))
        if found.get("id") == "da-asset-notice":
            self.notices.append(found)
            self._in_notice = 1
        elif self._in_notice and tag == "div":
            self._in_notice += 1
        if self._in_notice and tag == "a":
            self.notice_links.append(found.get("href"))

    def handle_endtag(self, tag: str) -> None:
        if self._in_notice and tag == "div":
            self._in_notice -= 1


def _markup(page: Path) -> _Markup:
    parser = _Markup()
    parser.feed(page.read_text(encoding="utf-8"))
    parser.close()
    return parser


def test_every_host_page_has_a_guard() -> None:
    pages = sorted(p.relative_to(_REPO).as_posix() for p in _lib_portal_pages.host_pages())
    assert pages == sorted(_GUARDS), (
        f"host pages {pages} but guards are named for {sorted(_GUARDS)}: "
        "a new host page needs its asset guard and #da-asset-notice (and an entry here)")


@pytest.mark.parametrize("page", sorted(_GUARDS))
def test_the_guard_is_the_first_file_the_page_loads(page: str) -> None:
    files = _markup(_REPO / page).files
    assert files, f"{page} loads no file"
    kind, url = files[0]
    expected = f"page-{_GUARDS[page][:-len('.js')]}.js"
    assert kind == "script" and url.rsplit("/", 1)[-1] == expected, (
        f"{page} loads {url} ({kind}) first; its asset guard {expected} must come first, "
        "or a file before it can fail unseen")


@pytest.mark.parametrize("page", sorted(_GUARDS))
def test_the_page_ends_with_a_classic_script(page: str) -> None:
    files = _markup(_REPO / page).files
    kind, url = files[-1]
    assert kind == "script", (
        f"{page}'s last file is the stylesheet {url}: the guard hides the notice at "
        "DOMContentLoaded, and only a script after it holds the parser until that stylesheet answers")


@pytest.mark.parametrize("page", sorted(_GUARDS))
def test_the_notice_is_in_the_markup_with_a_reload_link(page: str) -> None:
    markup = _markup(_REPO / page)
    assert len(markup.notices) == 1, f"{page} has {len(markup.notices)} #da-asset-notice"
    classes = (markup.notices[0].get("class") or "").split()
    assert "da-asset-notice" in classes, (
        f"{page}'s #da-asset-notice lacks class da-asset-notice (design-tokens.css hides it by that)")
    assert "" in markup.notice_links, (
        f"{page}'s notice has no reload link (<a href=\"\">, the page's own address): "
        f"links {markup.notice_links}")


def test_the_two_guards_are_the_same_file() -> None:
    texts = {name: (_PAGES_SRC / name).read_bytes() for name in sorted(set(_GUARDS.values()))}
    first, *rest = texts.items()
    for name, text in rest:
        assert text == first[1], f"{name} differs from {first[0]}: the two pages' guards must be one file"
