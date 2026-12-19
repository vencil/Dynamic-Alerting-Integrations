#!/usr/bin/env python3
"""check_portal_asset_shipping.py — runtime-loaded portal assets must ship in the da-portal image.

Why this exists
---------------
`components/da-portal/Dockerfile` copies `docs/assets/` **file by file** (an
allowlist), while mkdocs publishes `docs/` **wholesale** to GitHub Pages. The
two surfaces therefore disagree silently: a tool that fetches a new
`docs/assets/*.json` works on the public Pages site, in `try-local` (compose
bind-mounts the repo) and in every test — and 404s only inside the built,
self-hosted image, which no CI job renders.

That is not hypothetical. Before this lint THREE already-shipped assets were
missing from the Dockerfile:

  * `recommendation-data.json` — self-service-portal's Alert Preview tab
  * `template-data.json`       — Config Template Gallery
  * `design-tokens.css`        — the `<link>` of BOTH portal HTML shells

nginx makes it worse than a plain 404: `location ~* \\.(json|yaml)$` has no
`try_files`, so the SPA fallback does not apply and the fetch fails outright;
the tools fall through to their offline-fallback branch (or render untokenised)
with nothing in CI to notice.

The contract
------------
Every asset the portal loads at runtime from the `/assets/` URL namespace must
be reachable in the image — either COPYed by name, or under a whole-directory
COPY — **and land at the same URL** the browser asks for (a file copied to the
wrong destination is as broken as one not copied at all).

Scan surfaces
-------------
  * `tools/portal/src/**` + `tools/portal/entries/**`
    (`.js` / `.jsx` / `.ts` / `.tsx`)
      — bundled by esbuild into `docs/assets/dist/<tool>.js`, which
        `/assets/jsx-loader.html` loads. `fetch()` resolves relative URLs
        against the DOCUMENT, not the script, so a bare `'x.json'` in a
        component is `/assets/x.json` — NOT a path relative to the source file.
  * `docs/assets/**/*.html` — served at `/assets/…`  → relative base `/assets/`
        (a page in a subdirectory resolves against its own directory)
  * `docs/interactive/**/*.html` — served at `/interactive/…` → base
        `/interactive/`, which is why the Hub writes `'../assets/flows.json'`
        for the very same file the components call `'flows.json'`.

Recognised load sites: `fetch(…)` and the portal's data-file helper
`fetchPageData(…)`, `XHR.open(method, …)`, `.src = …`
assignments, and resource-loading tags (`_LOAD_ATTR`). Two readers run and
either one's reading counts (#4867 L1): patterns over the raw text (the load
sites, and tags with a tag pattern, `_JS_TAG_RE`), and the standard library's
HTML tokenizer over a page, whose tags (quoting, entities, attribute order
decoded), `<script>` bodies and the attribute values a browser runs or
renders (`_runs_or_renders`) are read too. The tokenizer
is not a browser's (no script double-escape state; older releases misread
`<!-->`), so it only adds: a shape it misreads still reaches the raw-text
reader. A Python whose tokenizer fails the probe of early-ending comments is
refused (exit 2). Every `<base href>`
adds a base the page's relative URLs are also resolved against. A URL is read
as the request it makes: the URL parser's cleanup (C0 controls and spaces
trimmed, tabs and newlines removed, `\\` read as `/`), query and fragment
dropped, percent escapes decoded (nginx maps the decoded path to a file).
`.href = …` is
deliberately NOT a load site: every occurrence in this tree is navigation
(`window.location.href`) or a blob download anchor (`a.href = URL.create…`),
so scanning it produced only false positives. Static `<link href>` — the one
shape that IS a resource load — is covered by the tag scanner instead.

Fail-closed
-----------
A missing/unparseable Dockerfile, zero parsed `COPY` instructions, or an empty
scan corpus is a CALLER ERROR (exit 2), never a silent pass. A load site whose
URL cannot be resolved statically (a bare function parameter, a member
expression) is a VIOLATION unless registered in `EXEMPTIONS` below — so a new
dynamic asset path must be reasoned about, not merely ignored. `EXEMPTIONS`
entries that stop matching are reported too, keeping the registry honest.

Deliberately NOT covered (honest boundaries):
  * A reference to a `/assets/` path that does not exist in `docs/assets/` is
    skipped — a dangling reference is a different defect (and a different
    lint's jurisdiction); this gate only asserts SHIPPING of real files.
  * A path assembled entirely at runtime whose static prefix is a directory is
    checked at DIRECTORY granularity (e.g. `'../assets/dist/' + name + '.js'`
    only proves `dist/` is copied wholesale, not that the bundle exists).
  * Identifier tracing is by NAME within one file, not by scope: a `fetch(url)`
    whose `url` is a parameter binds to an unrelated `const url = …` elsewhere
    in the same file if one exists. Over-checking (the common case, a stricter
    assertion) is harmless; the residual under-check needs a file that fetches
    an asset through a wrapper AND reuses the name for an API URL. No such
    file exists today, and an AST/scope analyser is not worth the weight —
    prefer a literal at the call site.
  * DYNAMIC element construction is invisible. Only `.src = …` is scanned, so
    `link.href = '…'` on a constructed `<link>`, `el.setAttribute('src', …)`,
    and `new Image().src`-style indirection through a helper all pass unseen.
    `.href = …` stays unscanned by choice (see above — navigation-only in this
    tree); `setAttribute` is simply not implemented. Prefer a static tag or a
    direct `.src =` so this gate can see the load.
  * TAG COVERAGE is the element→attribute table `_LOAD_ATTR`. A URL list
    (`srcset`), `<video poster>`, `<input type=image src>` and SVG `<use href>`
    are not read, and neither is CSS: a `url(…)` in a `style` attribute, a
    `<style>` block or a stylesheet is no load to this gate. An attribute
    value is re-read as markup or script only where the browser runs or
    renders it (`on…`, `srcdoc`, a `javascript:` URL, a value an SVG
    `<animate>`/`<set>` sets; see `_runs_or_renders`): entity-encoded markup
    inside `title`, `alt` or `data-*` is text the browser never fetches from,
    so it is not decoded and re-read (written literally, the raw-text reader
    still reads it, as it reads a tag in a comment). In a JS source only the
    pattern reads markup (a JSX element), and it does not model `data-href=`
    before `href`, `>` inside a value or entities. Over-checking, by design: a tag in an HTML comment,
    in `<noscript>`, or after `<script/>` (which HTML does not close) is read
    as a load though a browser does not fetch it, and an entity-encoded
    `onclick="fetch(&quot;…&quot;)"` also yields an unresolvable `&quot`
    from the raw text (register it, or write the handler in a script). The URL cleanup
    is the part of the URL standard a path needs; IDNA, ports and the rest of
    the host are not read.
  * DYNAMIC `import()` is not a recognised load site. esbuild resolves static
    `import` at build time into the bundle (which `dist/` COPYs wholesale), but
    a runtime `import('/assets/…')` would be neither bundled nor checked.
  * `.ts`/`.tsx` ARE in the corpus but have never been exercised — no
    TypeScript exists under `tools/portal/src`/`entries` yet, so the extractor
    regexes are unproven against TS-only syntax (e.g. `fetch(url as string)`,
    which would resolve to nothing and therefore be reported as unresolvable —
    fail-closed, but noisy).

Lint class (lint-policy.md §2): (a) enumerable — the SOT is the Dockerfile's
COPY set on one side and the source tree's load sites on the other.

Usage
-----
  python3 scripts/tools/lint/check_portal_asset_shipping.py

Exit codes:
  0 = every runtime-loaded /assets/ path is shipped by the image
  1 = an asset is not COPYed, or a load site is unresolvable and unregistered
  2 = caller/environment error (Dockerfile missing, unparseable, empty corpus)
"""
from __future__ import annotations

import os
import posixpath
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_i18n import i18n_text  # noqa: E402
import _lib_portal_pages  # noqa: E402  (#4984)

REPO_ROOT = Path(__file__).resolve().parents[3]
DOCKERFILE = REPO_ROOT / "components" / "da-portal" / "Dockerfile"

# Where the image serves its document root from (nginx.conf `root`).
HTML_ROOT = "/usr/share/nginx/html"
# The URL namespace this gate polices. Everything else a portal file loads
# (`/api/v1/…` proxied to tenant-api, `/preview`) is not a
# file the image is supposed to carry.
ASSETS_URL = "/assets/"

# Load sites whose URL cannot be resolved statically. Key: "<repo path>::<expr>"
# — stable under line moves, and invalidated the moment the expression itself
# changes. Each MUST carry a reason establishing it is not an /assets/ path.
EXEMPTIONS: dict[str, str] = {
    "tools/portal/src/interactive/tools/_common/api/api-fetch.js::path":
        "apiFetch's own fetch(path) — it throws before the request unless path "
        "is a string starting with /api/ that resolves under /api/; never an "
        "asset",
    "tools/portal/src/interactive/tools/_common/api/api-fetch.js::name":
        "fetchPageData's own fetch(name) — every fetchPageData(…) call site is "
        "itself a load site read here, so the data file it names is checked "
        "there",
}


class DockerfileParseError(RuntimeError):
    """Raised when the COPY set cannot be established — never fail open."""


# ── Reference extraction ────────────────────────────────────────────

# `fetchPageData(` is the portal's way to load a data file
# (tools/portal/src/interactive/tools/_common/api/api-fetch.js): a gate that
# only read `fetch(` would see none of them. `apiFetch(` is deliberately not
# a load site: it refuses any path outside /api/, so it can never load an
# asset.
_FETCH_RE = re.compile(r"\b(?:fetch|fetchPageData)\s*\(")
_XHR_OPEN_RE = re.compile(
    r"\.open\s*\(\s*['\"](?:GET|POST|HEAD|PUT|DELETE|PATCH)['\"]\s*,\s*", re.I
)
_URL_ASSIGN_RE = re.compile(r"\.src\s*=\s*(?!=)")

# ── Markup ──────────────────────────────────────────────────────────
# An HTML page's tags are read by the standard library's HTML tokenizer
# (`html.parser`), not by a pattern (#4867 L1). Every shape a tag regex had to
# be taught one by one — the three quoting forms, `data-href=` written before
# `href`, a `>` inside another attribute's value, entities in the value, two
# `href`s on one tag, a tag inside an HTML comment, `<script>`/`<style>` text —
# is tokenized the way the HTML syntax defines it, so none of them needs a
# rule of its own here.
#
# Element → the one attribute through which it loads a resource. `<a href>`
# (navigation) is deliberately absent. Attributes holding a URL *list*
# (`srcset`), `<video poster>`, `<input type=image src>` and SVG `<use href>`
# are not read.
_LOAD_ATTR = {
    "link": "href",
    "script": "src",
    "img": "src",
    "iframe": "src",
    "embed": "src",
    "source": "src",
    "audio": "src",
    "video": "src",
    "track": "src",
    "object": "data",
}
# What scan_files reads as a page (`*.html`).
_HTML_SUFFIX = ".html"

# Markup inside JavaScript text — a JSX element, or a tag string a script
# writes into the page (`el.innerHTML = '<img src="x.png">'`) — is not markup
# to an HTML tokenizer: a `<script>` body is raw text. That text is still read
# with a pattern, and only there: JS sources, and the bodies of a page's
# `<script>` elements. Tags assembled from pieces (`'<scr'+'ipt src="'+v+'">'`)
# never match — the tag name itself is split. All three attribute-value forms
# are accepted; the unquoted form excludes quotes/backticks, so a tag being
# concatenated (`'<img src=' + url + '>'`) fails to match rather than yielding
# a fragment. NOT modelled here (the page reader above does not have these
# limits): `data-href=` before `href`, a `>` inside a value, entities.
# Each tag with its own attribute only: `<img data=… src=…>` reads `src`, never
# `data` (only <object> loads through `data`). An unquoted value never starts
# with `&`: there it is a character reference (`src=&quot;…` inside an
# entity-encoded `srcdoc`), which only the tokenizer reader decodes.
_JS_TAG_RE = re.compile(
    r"<(?:" + "|".join(
        r"(?:" + "|".join(t for t, a in _LOAD_ATTR.items() if a == attr) + r")\b[^>]*?\b" + attr
        for attr in sorted(set(_LOAD_ATTR.values()))) + r")\s*=\s*"
    r"(?:\"([^\"]*)\"|'([^']*)'|([^\s\"'=<>`&][^\s\"'=<>`]*))",
    re.I,
)


class TokenizerUnfit(RuntimeError):
    """This Python's ``html.parser`` does not tokenize comments the way the
    HTML standard does, so a page read with it could hide a load (exit 2)."""


_C0_AND_SPACE = "".join(map(chr, range(0x21)))
# Attributes whose value is a URL a browser follows (navigates, submits,
# frames): a `javascript:` URL in one of them runs.
_URL_ATTRS = frozenset({"href", "src", "action", "formaction", "xlink:href"})
# SVG animation elements and the attributes that hold the values they set:
# animating a link's `href` to `javascript:…` runs it when the link is
# clicked (measured: Chrome 158, `values="javascript:…"`). A value list
# (`values="#;javascript:…"`) can hold it at any position, so the whole value
# is read.
_ANIMATION_TAGS = frozenset({"animate", "set"})
_ANIMATION_VALUE_ATTRS = frozenset({"to", "from", "by", "values"})


def _runs_or_renders(tag: str, name: str, value: str) -> bool:
    """True for an attribute value the browser executes or renders as a
    document: an event handler (every one is named `on…`; a non-standard
    `on…` name is read too), `srcdoc`, a value an SVG `<animate>`/`<set>`
    sets (:data:`_ANIMATION_VALUE_ATTRS`, read whole whatever it starts with;
    `<animateMotion>`/`<animateTransform>` set a path or a transform, never a
    link), or a `javascript:` URL in an attribute the browser follows
    (:data:`_URL_ATTRS`). That scheme is read as a browser reads it: leading
    C0 controls and spaces are dropped, tabs and newlines inside it ignored,
    case ignored.

    Not read: a value a page's own script copies into the DOM (`data-tpl`
    then `innerHTML = el.dataset.tpl`) — the browser loads that only through
    the script, which this gate does not trace; write such markup in the
    script itself, where it is read."""
    if name.startswith("on") or name == "srcdoc":
        return True
    if tag in _ANIMATION_TAGS and name in _ANIMATION_VALUE_ATTRS:
        return True
    if name not in _URL_ATTRS:
        return False
    scheme = re.sub(r"[\t\n\r]", "", value.lstrip(_C0_AND_SPACE))
    return scheme[:11].lower() == "javascript:"


class _PageReader(HTMLParser):
    """Collect a page's resource loads, its ``<base href>`` values and the
    text read as JavaScript (``<script>`` bodies and the attribute values
    :func:`_runs_or_renders` names), as the HTML tokenizer reads them."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        # In HTML content `<![CDATA[` opens a bogus comment that ends at the
        # first `>` (CDATA sections exist only in SVG/MathML). Releases that
        # lack this switch fail the probe below.
        if hasattr(self, "_set_support_cdata"):
            self._set_support_cdata(False)
        self.loads: list[str] = []
        self.base_hrefs: list[str] = []
        self.scripts: list[str] = []
        self._in_script = False

    def handle_starttag(self, tag, attrs):
        # The first of two same-named attributes is the one the browser keeps.
        first: dict[str, str | None] = {}
        for name, value in attrs:
            first.setdefault(name, value)
        if tag == "base" and first.get("href") is not None:
            self.base_hrefs.append(first["href"] or "")
        attr = _LOAD_ATTR.get(tag)
        if attr is not None and first.get(attr) is not None:
            self.loads.append(first[attr] or "")
        # An attribute value the browser runs or renders can hold markup or
        # script a tag pattern sees (`srcdoc="<img src=…>"`,
        # `onclick="el.innerHTML='<img src=…>'"`, `href="javascript:…"`).
        # Only those: any other value (`title`, `alt`, `data-*`) is text the
        # browser never fetches from, and its decoded `<link …>` would be a
        # load no EXEMPTION can clear.
        self.scripts.extend(v for n, v in attrs if v and _runs_or_renders(tag, n, v))
        if tag == "script":
            self._in_script = True
            self.scripts.append("")

    def handle_endtag(self, tag):
        if tag == "script":
            self._in_script = False

    def handle_data(self, data):
        if self._in_script:
            self.scripts[-1] += data


# Shapes the HTML standard ends early, each followed by a load: `<!-->` and
# `<!--->` close at once, and `<![CDATA[` in HTML content is a bogus comment
# that ends at the first `>`. A tokenizer that reads past one takes the load
# after it for a comment. Older CPython patch releases did (3.11/3.12 in this
# container). Checked once, by reading, not by version number.
_TOKENIZER_PROBES = (
    # Each followed by a later `-->` or `]]>`: a tokenizer that reads past
    # the early end swallows up to it, and only then.
    ('<!--><img src="a"> -->', "a"),
    ('<!---><img src="a"> -->', "a"),
    ('<![CDATA[ > <img src="a"> ]]>', "a"),
)
_tokenizer_ok: bool | None = None


def _read_page(text: str) -> _PageReader:
    global _tokenizer_ok
    if _tokenizer_ok is None:
        _tokenizer_ok = all(_tokenize(markup).loads == [load]
                            for markup, load in _TOKENIZER_PROBES)
    if not _tokenizer_ok:
        raise TokenizerUnfit(
            f"html.parser of Python {sys.version.split()[0]} does not end a comment "
            "where the HTML standard does (`<!-->`, `<![CDATA[`); run this check "
            "with a newer Python")
    return _tokenize(text)


def _tokenize(text: str) -> _PageReader:
    reader = _PageReader()
    reader.feed(text)
    reader.close()
    return reader


def _page_bases(page: str, base_hrefs: list[str]) -> list[str]:
    """The bases a page's relative URLs are resolved against: the page's own
    directory, and the directory of every ``<base href>`` in it that names a
    path on this server (relative, root-relative, or the path of an
    ``http(s)`` URL, whose host this check cannot know).

    Every candidate, not the one a browser picks: a ``<base>`` inside
    ``<template>``, one after the tags it would move, or one on another host
    can each make the browser use a different base than the first ``<base>``
    suggests. Reading a URL against each candidate only checks more; picking
    one could hide a load (#4867 L1)."""
    out = [page]
    for href in base_hrefs:
        text = _clean_url_text(href)
        scheme = re.match(r"^([a-z][a-z0-9+.-]*):", text, re.I)
        if scheme:
            if scheme.group(1).lower() not in ("http", "https"):
                continue  # data:, javascript: … — no path on this server
            text = text[len(scheme.group(0)):]
            if text.startswith("//"):  # `https:../x/` is a path, as is `https:/x/`
                text = re.sub(r"^//[^/?#]*", "", text) or "/"
        elif text.startswith("//"):
            text = re.sub(r"^//[^/?#]*", "", text) or "/"
        url = _to_url(page, text)
        if url is None:
            continue
        cand = url if url.endswith("/") else posixpath.dirname(url) + "/"
        if cand not in out:
            out.append(cand)
    return out


_IDENT_RE = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")
_TEMPLATE_LEAD_IDENT_RE = re.compile(r"^`\$\{\s*([A-Za-z_$][A-Za-z0-9_$]*)\s*\}")
_NON_FILE_SCHEME_RE = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|//|#|\?)", re.I)

_MAX_EXPR = 500  # a URL expression longer than this is not a path we can read


def _read_expression(text: str, start: int) -> str:
    """Return the first argument expression beginning at `start`.

    Stops at the top-level ``,`` or the closing ``)``/``;``, honouring nesting
    and quoting so that ``fetch(`a${f(x, y)}b`, {…})`` yields the template, not
    a fragment of it.
    """
    out: list[str] = []
    depth = 0
    quote: str | None = None
    i, n = start, min(len(text), start + _MAX_EXPR)
    while i < n:
        ch = text[i]
        if quote is not None:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "'\"`":
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            if depth == 0:
                break
            depth -= 1
        elif depth == 0 and (ch == "," or ch == ";"):
            break
        out.append(ch)
        i += 1
    return "".join(out).strip()


def _leading_literal(expr: str) -> tuple[str, bool] | None:
    """Split a literal-led expression into ``(static prefix, is_whole_url)``.

    ``None`` when the expression does not start with a string literal, or when
    a template starts with an interpolation (no static prefix to anchor on).
    """
    if not expr or expr[0] not in "'\"`":
        return None
    quote, buf, i = expr[0], [], 1
    while i < len(expr):
        ch = expr[i]
        if ch == "\\":
            i += 2
            continue
        if quote == "`" and ch == "$" and expr[i:i + 2] == "${":
            return ("".join(buf), False) if buf else None
        if ch == quote:
            return "".join(buf), expr[i + 1:].strip() == ""
        buf.append(ch)
        i += 1
    return None


def _assignment_rhs(text: str, name: str) -> str | None:
    """Find ``const <name> = <rhs>`` in the same file and return the rhs —
    only when it is the file's one declaration of *name* (#4570).

    A ``const`` is the one binding the language itself keeps to one value:
    assigning it again, destructuring included, is a TypeError. A ``let`` or
    ``var`` may be given another value in shapes no text match can list (a
    destructuring pattern over lines, with a default or a comment inside, a
    for-in/of variable, ``+=``), so a name declared with either is not traced
    and reads as unresolvable (a violation, exit 1, unless exempted), never as
    a wrong URL.

    NOT COVERED: scopes. A parameter or inner declaration of the same name is
    another binding, read past as before; two ``const`` declarations of it
    (two scopes) are not traced."""
    word = re.escape(name) + r"(?![\w$])"
    if re.search(r"\b(?:let|var)\s+" + word, text):
        return None
    decls = list(re.finditer(r"\bconst\s+" + word + r"\s*=\s*", text))
    if len(decls) != 1:
        return None
    return _read_expression(text, decls[0].end())


def _resolve(expr: str, text: str, depth: int = 0) -> tuple[str, bool] | None:
    """Resolve a load-site expression to ``(static prefix, is_whole_url)``.

    Single-hop identifier tracing only: enough for the two idioms in the tree
    (a `const URL = '…'` hoisted above the call, and a `` `${CONST}/…` ``
    template), and deliberately short of a call-graph analysis — a wrapper whose
    URL arrives as a parameter stays unresolvable, i.e. reported.
    """
    literal = _leading_literal(expr)
    if literal is not None:
        return literal
    if depth >= 2:
        return None
    name = None
    if _IDENT_RE.match(expr):
        name, has_tail = expr, False
    else:
        lead = _TEMPLATE_LEAD_IDENT_RE.match(expr)
        if lead is not None:
            name, has_tail = lead.group(1), True
    if name is None:
        return None
    rhs = _assignment_rhs(text, name)
    if rhs is None:
        return None
    inner = _resolve(rhs, text, depth + 1)
    if inner is None:
        return None
    return inner[0], (inner[1] and not has_tail)


def page_base(rel_path: str, root: Path = _lib_portal_pages.REPO_ROOT) -> str:
    """The URL directory a relative reference in `rel_path` resolves against
    (*root*: the repo whose host pages load the page scripts)."""
    if rel_path.startswith("tools/portal/src/pages/"):
        # A host page's own script (#4984): it runs in the page whose
        # <script src> loads it, the Hub (/interactive/) or the loader.
        try:
            page = _lib_portal_pages.document_of(root / rel_path, root)
        except (KeyError, _lib_portal_pages.PortalPagesError) as e:
            raise DockerfileParseError(f"no host page loads {rel_path}: {e}") from e
        return _lib_portal_pages.page_url_dir(page, root)
    if rel_path.startswith("tools/portal/"):
        # Bundled into /assets/dist/*.js and loaded by /assets/jsx-loader.html;
        # relative fetch() resolves against that DOCUMENT.
        return ASSETS_URL
    if rel_path.startswith("docs/"):
        parent = posixpath.dirname(rel_path[len("docs/"):])
        return f"/{parent}/" if parent else "/"
    raise DockerfileParseError(f"no page base defined for {rel_path}")


def _clean_url_text(text: str) -> str:
    """What the URL parser does to a URL's text before it reads it: leading
    and trailing C0 controls and spaces go, every tab and newline goes, and in
    an http(s) URL a backslash is a slash. ``" tok\\nens.css"`` and
    ``"..\\\\assets\\\\x"`` request ``tokens.css`` and ``../assets/x``."""
    text = text.strip("".join(map(chr, range(0x21))))
    text = re.sub(r"[\t\n\r]", "", text)
    return text.replace("\\", "/")


def _to_url(base: str, literal: str) -> str | None:
    """The path a request for *literal* asks this server for, or ``None`` for
    another scheme or origin. The query and fragment are dropped and percent
    escapes decoded: nginx decodes the path before it maps it to a file, so
    ``tok%65ns.css?v=2`` is a request for ``tokens.css`` (#4867 L1)."""
    literal = _clean_url_text(literal)
    if not literal or _NON_FILE_SCHEME_RE.match(literal):
        return None
    path = re.split(r"[?#]", literal, maxsplit=1)[0]
    joined = unquote(path if path.startswith("/") else base + path)
    # nginx merges repeated slashes (`merge_slashes on`), and POSIX normpath
    # keeps a leading `//`.
    joined = re.sub(r"/{2,}", "/", joined)
    url = posixpath.normpath(joined)
    return url + "/" if joined.endswith("/") and not url.endswith("/") else url


def extract_references(rel_path: str, text: str, *,
                       base: str | None = None,
                       root: Path = _lib_portal_pages.REPO_ROOT) -> list[tuple[str, str]]:
    """Return ``(expression, url-or-empty)`` pairs for every load site.

    An empty url marks an unresolvable expression (EXEMPTIONS territory). A url
    ending in ``/`` is a directory requirement from a runtime-assembled path.
    *base* is the URL directory relative references resolve against; by
    default the page base of *rel_path* (:func:`page_base`). A bundle input
    passes ``ASSETS_URL`` wherever it sits in the repo: bundled, it runs in
    ``/assets/jsx-loader.html``.

    An HTML page (``.html``, what :func:`scan_files` reads) is tokenized (:class:`_PageReader`): its
    tags are read from the markup, its ``<script>`` bodies and the attribute
    values :func:`_runs_or_renders` names as JavaScript text, and, when *base* is not given, each ``<base href>`` adds
    a base its relative URLs are also resolved against (:func:`_page_bases`).
    Raises :class:`TokenizerUnfit` when this Python's tokenizer cannot be
    trusted with comments.
    """
    page = _read_page(text) if rel_path.endswith(_HTML_SUFFIX) else None
    if base is not None:
        bases = [base]
    else:
        bases = [page_base(rel_path, root)]
        if page is not None:
            bases = _page_bases(bases[0], page.base_hrefs)
    found: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(expr: str, resolved: tuple[str, bool] | None) -> None:
        if not expr or expr in seen:
            return
        seen.add(expr)
        if resolved is None:
            found.append((expr, ""))
            return
        prefix, whole = resolved
        # A `?` or `#` in the static prefix ends the path: whatever follows at
        # run time is a query or fragment, not part of the file name.
        whole = whole or bool(re.search(r"[?#]", prefix))
        for b in bases:
            url = _to_url(b, prefix)
            if url is not None:
                one(expr, url, whole)

    def one(expr: str, url: str, whole: bool) -> None:
        # `ASSETS_URL` carries a trailing slash, so a site resolving to exactly
        # `/assets` failed the `startswith` test and vanished — neither a
        # violation nor a directory requirement. That silently disarmed the
        # more natural of the two equivalent idioms:
        #     const BASE = '/assets';   fetch(`${BASE}/x.json`)   ← was missed
        #     const BASE = '/assets/';  fetch(`${BASE}x.json`)    ← was caught
        # Fold the bare directory form onto the canonical one; either way all a
        # runtime-assembled tail proves is that the directory itself must ship.
        # Exact equality, not a prefix test, so `/assetsx` stays out.
        if url == ASSETS_URL.rstrip("/"):
            url = ASSETS_URL
        if not url.startswith(ASSETS_URL):
            return
        if not whole:  # runtime tail → only the containing directory is proven
            url = url[: url.rfind("/") + 1]
        if (expr, url) not in found:
            found.append((expr, url))

    # Two readers, and what either reads counts. The raw text is read as
    # before (every load-site pattern and tag pattern over the whole file);
    # a page is also tokenized, and its tags, `<script>` bodies and the
    # attribute values a browser runs or renders (decoded:
    # `onclick="fetch(&quot;x.json&quot;)"`) are read too.
    # html.parser is not a browser's tokenizer (no script double-escape
    # state, older releases misread `<!-->`), so it only ever adds to what
    # the raw text gives: a misreading can over-check, never hide a load
    # the raw text shows (#4867 L1).
    # Names are traced within the reader's own text: the raw file, or the
    # page's decoded script text joined (a name's one `const` would
    # otherwise be seen twice and not traced).
    scripts = page.scripts if page is not None else []
    readings = [([text], text), (scripts, "\n".join(scripts))]
    js_texts = [text] + scripts
    for pattern in (_FETCH_RE, _XHR_OPEN_RE, _URL_ASSIGN_RE):
        for chunks, scope in readings:
            for js in chunks:
                for match in pattern.finditer(js):
                    expr = _read_expression(js, match.end())
                    add(expr, _resolve(expr, scope))
    if page is not None:
        for value in page.loads:
            add(f'"{value}"', (value, True))
    for js in js_texts:
        for match in _JS_TAG_RE.finditer(js):
            # Exactly one of the three quoting alternatives captured.
            value = next(g for g in match.groups() if g is not None)
            add(f'"{value}"', (value, True))
    return found


# ── Dockerfile COPY parsing ─────────────────────────────────────────

def parse_copies(text: str) -> list[tuple[tuple[str, ...], str]]:
    """Return ``(sources, destination)`` for every COPY, joining continuations."""
    copies: list[tuple[tuple[str, ...], str]] = []
    buffer = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not buffer and (not line or line.startswith("#")):
            continue
        if line.endswith("\\"):
            buffer += line[:-1] + " "
            continue
        line, buffer = buffer + line, ""
        if not re.match(r"^COPY\b", line, re.I):
            continue
        tokens = [t for t in line.split()[1:] if not t.startswith("--")]
        if len(tokens) < 2:
            raise DockerfileParseError(f"malformed COPY instruction: {line!r}")
        copies.append((tuple(tokens[:-1]), tokens[-1]))
    if not copies:
        raise DockerfileParseError("no COPY instructions found")
    return copies


def _dest_url(dest: str) -> str | None:
    if dest == HTML_ROOT:
        return "/"
    return dest[len(HTML_ROOT):] if dest.startswith(HTML_ROOT + "/") else None


def is_shipped(copies: list[tuple[tuple[str, ...], str]], url: str) -> bool:
    """Does some COPY put `url` (a file, or a directory when it ends in /) in place?"""
    wants_dir = url.endswith("/")
    for sources, dest in copies:
        dest_url = _dest_url(dest)
        if dest_url is None:
            continue
        for src in sources:
            if src.endswith("/"):  # whole-directory COPY
                prefix = dest_url if dest_url.endswith("/") else dest_url + "/"
                if url.startswith(prefix):
                    return True
            elif not wants_dir:
                landed = (
                    dest_url + posixpath.basename(src)
                    if dest_url.endswith("/")
                    else dest_url
                )
                if landed == url:
                    return True
    return False


# ── Scan corpus ─────────────────────────────────────────────────────

# `.ts`/`.tsx` match nothing under src/entries today (every TypeScript file in
# tools/portal lives under tests/, which the image never ships). They are here
# so that a gradual TypeScript migration cannot narrow this gate in silence:
# tools/portal/build.mjs already carries `ts`/`tsx` esbuild loaders, so a
# `.ts` module imported by an entry would be bundled into docs/assets/dist/ —
# shipped and scanned by esbuild, but invisible to a `.js`/`.jsx`-only corpus.
# Two extra globs now beats discovering the blind spot after the migration.
_SOURCE_EXTS = ("*.js", "*.jsx", "*.ts", "*.tsx")


def scan_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for sub in ("tools/portal/src", "tools/portal/entries"):
        base = root / sub
        if base.is_dir():
            for ext in _SOURCE_EXTS:
                files += [p for p in base.rglob(ext) if p.is_file()]
    assets = root / "docs" / "assets"
    if assets.is_dir():
        files += sorted(assets.rglob("*.html"))
    interactive = root / "docs" / "interactive"
    if interactive.is_dir():
        files += sorted(interactive.rglob("*.html"))
    return sorted(set(files))


def audit(root: Path) -> tuple[list[str], set[str]]:
    """Return ``(violations, exemption keys actually used)``."""
    dockerfile = root / "components" / "da-portal" / "Dockerfile"
    if not dockerfile.is_file():
        raise DockerfileParseError(f"Dockerfile not found: {dockerfile}")
    copies = parse_copies(dockerfile.read_text(encoding="utf-8"))

    files = scan_files(root)
    if not files:
        raise DockerfileParseError(
            "scan corpus is empty — the portal source layout moved; "
            "fix scan_files() rather than letting this pass silently"
        )

    violations: list[str] = []
    used: set[str] = set()
    for path in files:
        rel = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        for expr, url in extract_references(rel, text, root=root):
            if not url:
                key = f"{rel}::{expr}"
                if key in EXEMPTIONS:
                    used.add(key)
                else:
                    violations.append(
                        f"{rel}: cannot statically resolve the URL of "
                        f"`{expr}` — if it is not an /assets/ path, register "
                        f'it in EXEMPTIONS as "{key}"'
                    )
                continue
            if not url.endswith("/") and not (
                root / "docs" / "assets" / url[len(ASSETS_URL):]
            ).is_file():
                continue  # dangling reference — out of this gate's scope
            if not is_shipped(copies, url):
                kind = "directory" if url.endswith("/") else "file"
                violations.append(
                    f"{rel}: loads {url} ({kind}) but no COPY in "
                    f"components/da-portal/Dockerfile puts it there"
                )
    return violations, used


def main(argv: list[str] | None = None) -> int:
    # argparse with no flags — enforces the repo-wide CLI contract
    # (test_help_exits_zero / test_invalid_args_exits_nonzero): `--help`
    # exits 0; unknown flags exit 2 (argparse default). argv defaults to []
    # (not sys.argv) so importers/tests calling main() are not handed pytest's
    # own argv → argparse SystemExit(2).
    # Was a module-scope call (and, before that, a hand-rolled
    # sys.stdout.reconfigure block). Kept inside main() so importing this module
    # has no side effect on the caller's stdout, and so the guard applies to
    # whatever stream is live when main(argv) actually runs — this main() is
    # callable as a library function, unlike its sibling gate's. Legacy Windows
    # consoles are cp950/cp936 and cannot encode the CJK --help now carries.
    try_utf8_stdout()
    ToolArgumentParser(
        description=i18n_text(
            "驗證 portal 在 runtime 從 /assets/ URL 命名空間載入的每個資產，"
            "都確實被 da-portal image 出貨（Dockerfile 的 COPY 涵蓋集合）。",
            "Validate that every asset the portal loads at runtime from the "
            "/assets/ URL namespace is shipped by the da-portal image.",
        ),
    ).parse_args([] if argv is None else argv)

    try:
        violations, used = audit(REPO_ROOT)
    except (DockerfileParseError, TokenizerUnfit, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    stale = sorted(set(EXEMPTIONS) - used)
    if not violations and not stale:
        print(
            "OK: every runtime-loaded /assets/ path is shipped by "
            "components/da-portal/Dockerfile "
            f"({len(EXEMPTIONS)} registered unresolvable load site(s))."
        )
        return EXIT_OK

    if violations:
        print(f"FAIL: {len(violations)} portal asset-shipping violation(s):")
        for issue in violations:
            print(f"  - {issue}")
        print(
            "\nAn asset missing from the Dockerfile still works on GitHub "
            "Pages (mkdocs publishes docs/ wholesale) and in try-local (bind "
            "mount), so ONLY self-hosted image users see the failure. Fix by "
            "adding a COPY line to the shared-assets block, mirroring the "
            "existing ones (--chown=nginx:nginx, destination under "
            f"{HTML_ROOT}/assets/)."
        )
    if stale:
        print("\nFAIL: EXEMPTIONS entries no longer match any load site (remove them):")
        for key in stale:
            print(f"  - {key}")
    return EXIT_VIOLATION


def _cli() -> int:
    """The process entry: `main` with the command line (`main()` alone
    parses no arguments, for importers and tests)."""
    return main(sys.argv[1:])


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(_cli)
