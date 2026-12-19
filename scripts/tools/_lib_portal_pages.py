"""The portal host pages and the scripts and stylesheets each one loads (#4984).

The two host pages, ``docs/interactive/index.html`` (the Hub) and
``docs/assets/jsx-loader.html``, carry no inline script and no inline style,
so the portal's CSP can do without ``'unsafe-inline'`` in ``script-src`` and
``style-src``. Each loads its own code with a plain
``<script src="../assets/dist/page-<name>.js">`` at the place the code runs,
and its own styles with ``<link rel="stylesheet" href="../assets/dist/page-<name>.css">``;
``tools/portal/build.mjs`` writes each file as a copy of
``tools/portal/src/pages/<name>.{js,css}``.

Which page loads which source is written once, in the pages' markup. This
module reads it from there, so a lint that used to read a page's inline JS
reads the same code now (:func:`page_text`), and a reference resolves against
the page that loads the script (:func:`document_of`).

Fail-closed, :class:`PortalPagesError` and never a shorter list:

* a page loads a ``page-*.js`` with no source under ``src/pages``;
* a page loads a ``page-*.js`` with ``type``, ``async`` or ``defer``: each
  changes when or how the code runs, so it is no longer the inline script it
  replaced;
* a page links a ``page-*.css`` with no source under ``src/pages``;
* a ``<script src>`` names a ``page-*`` file that is not ``.js``, or a
  stylesheet ``<link>`` one that is not ``.css`` (the browser would not run
  or apply it, yet the file would count as loaded);
* a source under ``src/pages`` that no page loads, or that two pages load;
* no host page, or no source at all.

The markup is read with the standard library's HTML tokenizer, so a
``<script>`` inside an HTML comment is not a script the page loads.
"""
from __future__ import annotations

import posixpath
from html.parser import HTMLParser
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PAGES_SRC = REPO_ROOT / "tools" / "portal" / "src" / "pages"
#: The host pages live here (the da-portal image copies both directories).
HOST_DIRS = ("docs/interactive", "docs/assets")
PAGE_PREFIX = "page-"
DIST_URL = "/assets/dist/"

#: Attributes that change when or how a classic script runs.
_REFUSED_ATTRS = ("type", "async", "defer")


class _ScriptTags(HTMLParser):
    """The attributes of every ``<script src>`` tag, and the ``href`` of every
    ``<link rel="stylesheet">``, in document order."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[dict[str, str | None]] = []
        self.stylesheets: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        found = dict(attrs)
        if tag == "script":
            if found.get("src"):
                self.tags.append(found)
        elif tag == "link" and "stylesheet" in (found.get("rel") or "").lower().split():
            if found.get("href"):
                self.stylesheets.append(found["href"] or "")

    handle_startendtag = handle_starttag


class PortalPagesError(Exception):
    """The pages' scripts cannot be read as one consistent mapping."""


def host_pages(root: Path = REPO_ROOT) -> list[Path]:
    """Every HTML page the portal serves from the two host directories."""
    pages = sorted(p for d in HOST_DIRS for p in (root / d).rglob("*.html") if p.is_file())
    if not pages:
        raise PortalPagesError(f"no host page under {', '.join(HOST_DIRS)}")
    return pages


def page_url_dir(page: Path, root: Path = REPO_ROOT) -> str:
    """The URL directory *page* is served at: docs/assets/x.html → /assets/."""
    rel = page.resolve().relative_to(root.resolve() / "docs").as_posix()
    parent = posixpath.dirname(rel)
    return f"/{parent}/" if parent else "/"


def _parsed(page: Path) -> _ScriptTags:
    parser = _ScriptTags()
    parser.feed(page.read_text(encoding="utf-8"))
    parser.close()
    return parser


def _page_file(page: Path, ref: str, root: Path) -> str:
    """The ``page-…`` file name *ref* (on *page*) names in dist/, or ""."""
    url = posixpath.normpath(posixpath.join(page_url_dir(page, root), ref))
    name = url[len(DIST_URL):] if url.startswith(DIST_URL) else ""
    return name if name.startswith(PAGE_PREFIX) and "/" not in name else ""


def page_scripts(page: Path, root: Path = REPO_ROOT) -> list[Path]:
    """The sources of the ``page-*.js`` scripts *page* loads, in load order."""
    out = []
    for attrs in _parsed(page).tags:
        src = attrs["src"] or ""
        name = _page_file(page, src, root)
        if not name:
            continue
        if not name.endswith(".js"):
            raise PortalPagesError(
                f"{page.relative_to(root)} loads {src} with <script src>: a page script is a .js file")
        refused = [a for a in _REFUSED_ATTRS if a in attrs]
        if refused:
            raise PortalPagesError(
                f"{page.relative_to(root)} loads {src} with {', '.join(refused)}: "
                "a page script runs as the classic, in-order script it replaced")
        source = root / "tools" / "portal" / "src" / "pages" / name[len(PAGE_PREFIX):]
        if not source.is_file():
            raise PortalPagesError(
                f"{page.relative_to(root)} loads {src}, but there is no "
                f"{source.relative_to(root)} for tools/portal/build.mjs to copy")
        out.append(source)
    return out


def page_styles(page: Path, root: Path = REPO_ROOT) -> list[Path]:
    """The sources of the ``page-*.css`` stylesheets *page* links, in order."""
    out = []
    for href in _parsed(page).stylesheets:
        name = _page_file(page, href, root)
        if not name:
            continue
        if not name.endswith(".css"):
            raise PortalPagesError(
                f"{page.relative_to(root)} links {href} as a stylesheet: a page stylesheet is a .css file")
        source = root / "tools" / "portal" / "src" / "pages" / name[len(PAGE_PREFIX):]
        if not source.is_file():
            raise PortalPagesError(
                f"{page.relative_to(root)} links {href}, but there is no "
                f"{source.relative_to(root)} for tools/portal/build.mjs to copy")
        out.append(source)
    return out


def mapping(root: Path = REPO_ROOT) -> dict[Path, Path]:
    """{source: the host page that loads it}, every source accounted for
    (``*.js`` and ``*.css`` alike)."""
    loaded: dict[Path, Path] = {}
    for page in host_pages(root):
        for source in [*page_scripts(page, root), *page_styles(page, root)]:
            if source in loaded and loaded[source] != page:
                raise PortalPagesError(
                    f"{source.relative_to(root)} is loaded by both "
                    f"{loaded[source].relative_to(root)} and {page.relative_to(root)}: "
                    "a relative URL in it cannot resolve the same way on both")
            loaded[source] = page
    pages_src = root / "tools" / "portal" / "src" / "pages"
    sources = sorted([*pages_src.glob("*.js"), *pages_src.glob("*.css")]) if pages_src.is_dir() else []
    if not sources:
        raise PortalPagesError(f"no page script under {pages_src.relative_to(root)}")
    orphans = [s for s in sources if s not in loaded]
    if orphans:
        raise PortalPagesError(
            "page scripts or styles no host page loads (build.mjs ships them anyway): "
            + ", ".join(str(s.relative_to(root)) for s in orphans))
    return loaded


def document_of(source: Path, root: Path = REPO_ROOT) -> Path:
    """The host page that loads *source*."""
    return mapping(root)[source]


def page_text(page: Path, root: Path = REPO_ROOT) -> str:
    """*page*'s markup followed by the text of every page script it loads:
    what its inline scripts used to be, for a lint that looks for a name."""
    parts = [page.read_text(encoding="utf-8")]
    parts += [s.read_text(encoding="utf-8") for s in page_scripts(page, root)]
    return "\n".join(parts)
