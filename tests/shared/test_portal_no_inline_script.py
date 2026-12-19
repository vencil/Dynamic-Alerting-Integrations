"""test_portal_no_inline_script.py — the portal's pages carry no inline script (#4984).

The CSP the portal ships is to drop ``'unsafe-inline'`` from ``script-src``:
then an inline ``<script>`` body, an ``on*="…"`` attribute and a
``javascript:`` URL do not run. The pages' own code lives in
``tools/portal/src/pages/<name>.js`` and each page loads it with a plain
``<script src>`` (``_lib_portal_pages``).

The browser enforces the policy on what the E2E specs open (the CSP fixture,
#4961); this test reads every page the portal serves, whether or not a spec
opens it, and every page script. It parses the markup with Python's HTML
tokenizer, not a regex, so attribute order, case and quoting do not matter.

What it cannot see: markup a script assembles at run time (``innerHTML``
with ``onclick="…"``). Only the E2E guard sees that, and only on the paths
the specs take — the reason the flow's Next and Done buttons have one.
"""
from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path

import pytest

import _lib_portal_pages

_REPO = Path(__file__).resolve().parents[2]


class _InlineFinder(HTMLParser):
    """Records every inline script body, event-handler attribute and
    ``javascript:`` URL, with its line."""

    _URL_ATTRS = {"href", "src", "action", "formaction", "data", "xlink:href"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: list[str] = []
        self._in_script: tuple[int, bool] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        line = self.getpos()[0]
        names = {k.lower() for k, _ in attrs}
        for k, v in attrs:
            k = k.lower()
            if k.startswith("on"):
                self.found.append(f"line {line}: <{tag} {k}=…> (an inline event handler)")
            elif k in self._URL_ATTRS and v and "".join(v.split()).lower().startswith("javascript:"):
                self.found.append(f"line {line}: <{tag} {k}={v!r}> (a javascript: URL)")
        if tag.lower() == "script":
            self._in_script = (line, "src" in names)

    def handle_data(self, data: str) -> None:
        if self._in_script is not None:
            line, has_src = self._in_script
            if data.strip() and not has_src:
                self.found.append(f"line {line}: an inline <script> body")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script":
            self._in_script = None


def _inline_in(html: str) -> list[str]:
    finder = _InlineFinder()
    finder.feed(html)
    finder.close()
    return finder.found


@pytest.mark.parametrize("page", _lib_portal_pages.host_pages(), ids=lambda p: p.name)
def test_a_page_runs_no_inline_script(page: Path) -> None:
    found = _inline_in(page.read_text(encoding="utf-8"))
    assert not found, (
        f"{page.relative_to(_REPO)} carries code the CSP blocks once script-src has no "
        "'unsafe-inline' (#4984). Move it to tools/portal/src/pages/<name>.js and load "
        "it with <script src=\"../assets/dist/page-<name>.js\">; use addEventListener, "
        "not on*=\"…\":\n  " + "\n  ".join(found))


def test_every_page_script_is_loaded_by_exactly_one_page() -> None:
    """build.mjs ships every file of src/pages; each must be a page's, and a
    page may load only scripts that exist (mapping raises otherwise)."""
    loaded = _lib_portal_pages.mapping()
    assert loaded, "no page script"


# -- the finder's own controls: what it must catch, and must not --------------

@pytest.mark.parametrize("html, what", [
    ("<script>\nalert(1)\n</script>", "an inline <script> body"),
    ("<SCRIPT type='text/javascript'>x()</SCRIPT>", "an inline <script> body"),
    ('<a href="#" onclick="go()">x</a>', "inline event handler"),
    ('<body ONLOAD="go()">', "inline event handler"),
    ("<img src=x onerror='go()'>", "inline event handler"),
    ('<a href=" JavaScript:go()">x</a>', "javascript: URL"),
    ('<form action="javascript:go()">', "javascript: URL"),
])
def test_the_finder_catches(html: str, what: str) -> None:
    found = _inline_in(html)
    assert found and what in found[0], (html, found)


@pytest.mark.parametrize("html", [
    '<script src="../assets/dist/page-x.js"></script>',
    '<script src="x.js">\n</script>',
    '<a href="../interactive/">on the page</a>',
    '<p>onclick="go()" written as text</p>',
    '<!-- <script>old()</script> -->',
    '<a data-onclick="x" href="javascript-guide/">x</a>',
])
def test_the_finder_leaves(html: str) -> None:
    assert _inline_in(html) == [], html


def _tree(tmp_path: Path, hub: str) -> Path:
    """A repo with one host page and two page-script sources."""
    (tmp_path / "docs" / "interactive").mkdir(parents=True)
    (tmp_path / "docs" / "assets").mkdir(parents=True)
    pages = tmp_path / "tools" / "portal" / "src" / "pages"
    pages.mkdir(parents=True)
    for name in ("a.js", "b.js"):
        (pages / name).write_text("var x = 1;\n", encoding="utf-8")
    (tmp_path / "docs" / "interactive" / "index.html").write_text(hub, encoding="utf-8")
    return tmp_path


_A = '<script src="../assets/dist/page-a.js"></script>'
_B = '<script src="../assets/dist/page-b.js"></script>'


def test_the_mapping_reads_the_scripts_a_page_loads(tmp_path: Path) -> None:
    root = _tree(tmp_path, _A + _B)
    hub = root / "docs" / "interactive" / "index.html"
    assert [s.name for s in _lib_portal_pages.page_scripts(hub, root)] == ["a.js", "b.js"]
    assert set(_lib_portal_pages.mapping(root).values()) == {hub}


@pytest.mark.parametrize("b_tag", [
    "<!-- " + _B + " -->",                                  # commented out: not loaded
    '<script data-src="../assets/dist/page-b.js"></script>',  # not a src
], ids=["comment", "data-src"])
def test_a_script_the_page_does_not_run_leaves_its_source_an_orphan(
        tmp_path: Path, b_tag: str) -> None:
    root = _tree(tmp_path, _A + b_tag)
    with pytest.raises(_lib_portal_pages.PortalPagesError, match="no host page loads"):
        _lib_portal_pages.mapping(root)


@pytest.mark.parametrize("attr", ['type="module"', "defer", "async"])
def test_a_page_script_that_would_not_run_in_order_is_refused(
        tmp_path: Path, attr: str) -> None:
    root = _tree(tmp_path, _A + f'<script {attr} src="../assets/dist/page-b.js"></script>')
    with pytest.raises(_lib_portal_pages.PortalPagesError, match="classic, in-order"):
        _lib_portal_pages.mapping(root)
