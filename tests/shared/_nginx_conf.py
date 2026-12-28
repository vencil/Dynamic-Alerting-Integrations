"""_nginx_conf.py — the portal's nginx configs as nginx reads them (#4527, #4529).

Tests that ask "what does the shipped portal send for this URL" read the
configs here, not by grepping the repo:

* ``shipped_configs()`` — the image's nginx.conf as COPYed and the Helm
  charts as ``helm template`` renders them (da-portal with its defaults and
  with ``customData.enabled``; tenant-api with the render baseline), so a
  rule a template condition drops is not counted; in each, the image's own
  files it includes (``IMAGE_INCLUDES``) are written in their place;
* ``parse()`` — nginx's own tokenizer rules (``ngx_conf_read_token``):
  quoted strings, ``#`` comments, ``{`` ending an unquoted token (so an
  unquoted ``{8}`` in a regex is the config error nginx reports, not a
  quantifier), and a directive name that is not a name is "unknown
  directive";
* ``select()`` — ``ngx_http_core_find_location``, level by level: an exact
  ``=`` match wins; otherwise the level's longest matching prefix is taken
  and its nested locations searched (an exact or regex match found there
  wins); then, unless that prefix is ``^~``, the level's regexes in file
  order (and their nested locations); else the prefix found. ``^~`` stops
  the regexes of its own level only;
* ``effective()`` — a directive's inheritance (``add_header``, ``expires``):
  a level that sets it at all replaces everything above it; a level that
  does not inherits from the enclosing location, then server, then http;
* ``headers()`` — what ``add_header`` sends for a response status: without
  ``always``, only on 2xx/3xx codes nginx lists (``ADD_HEADER_STATUSES``),
  so an error page goes out without it; an empty value sends nothing.

In a quoted string and in a bare word alike the tokenizer reads the escapes
nginx reads: ``\\t``, ``\\r``, ``\\n`` as the characters, ``\\"``, ``\\'``,
``\\\\`` as themselves; any other backslash is kept.

What this module does not model is refused, not skipped: ``parse()``
raises ``ConfigError`` on ``if``, ``include`` (other than ``mime.types``,
and the image's own files, which ``shipped_config()`` expands first),
``rewrite``, ``error_page``, ``more_set_headers``, ``add_header_inherit``, a
named location (``location @x``) and a ``try_files`` falling back to one —
each can send a response whose headers come from somewhere ``select()`` does
not look (measured on nginx 1.24 for ``if`` and ``try_files … @f``: the
looser CSP is what the browser got). ``map``/``set`` variables are not
resolved either; a value holding ``$`` is reported as unreadable by the
callers.

That nginx itself accepts these configs is not decided here: CI loads the
image's config and helm/da-portal's ConfigMap in the built image's nginx
(``scripts/ops/portal_nginx_load_check.sh``, component-docker-build.yaml).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import NamedTuple

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "helm"))
from _render_baseline import baseline_args  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
IMAGE_CONF = REPO / "components" / "da-portal" / "nginx.conf"
# The image's own files a config may include (the charts mount nothing over
# them): the path the Dockerfile COPYs each
# file to → the file (test_portal_image_nginx_conf.py pins the COPY).
IMAGE_INCLUDES = {
    "/etc/nginx/da-portal/security-headers.conf": "components/da-portal/security-headers.conf",
}
_INCLUDE = re.compile(r"^(?P<indent>[ \t]*)include[ \t]+(?P<path>[^\s;#]+)[ \t]*;[ \t]*$")
# (id, chart, extra helm args): what each chart serves the portal with.
RENDERS = [
    ("helm/da-portal", "helm/da-portal", []),
    ("helm/da-portal customData", "helm/da-portal", ["--set", "customData.enabled=true"]),
    ("helm/tenant-api", "helm/tenant-api", []),
]
SHIPPED_IDS = ["components/da-portal/nginx.conf"] + [r[0] for r in RENDERS]
# The files those configs are written in: a CSP anywhere else is not read.
SOURCE_FILES = (
    "components/da-portal/nginx.conf",
    "components/da-portal/security-headers.conf",
    "helm/da-portal/templates/configmap-nginx.yaml",
    "helm/tenant-api/templates/_helpers.tpl",
)


class ConfigError(ValueError):
    """What `nginx -t` would refuse."""


class Node(NamedTuple):
    name: str
    args: tuple[str, ...]
    parent: int | None
    block: bool
    line: int


_NAME = re.compile(r"[a-z_][a-z0-9_]*")
# Directives that can make the response come from somewhere select() does
# not look, or change which headers it carries: refused (see the docstring).
UNSUPPORTED = ("if", "include", "rewrite", "error_page", "more_set_headers", "add_header_inherit")


def _unsupported(n: "Node") -> str | None:
    if n.name == "include" and len(n.args) == 1 and n.args[0].rsplit("/", 1)[-1] == "mime.types":
        return None
    if n.name in UNSUPPORTED:
        return f"{n.name!r} is not modelled"
    if n.name == "location" and n.args and n.args[0].startswith("@"):
        return "a named location is not modelled"
    if n.name == "try_files" and n.args and n.args[-1].startswith("@"):
        return "try_files to a named location is not modelled"
    return None


# ngx_conf_read_token's escapes, in a quoted string and in a bare word
# alike: `\"`, `\'`, `\\` stand for themselves; `\t`, `\r`, `\n` for a tab,
# carriage return and newline (#4867 L4). Any other backslash is kept as
# written.
_QUOTED_ESCAPES = {'"': '"', "'": "'", "\\": "\\", "t": "\t", "r": "\r", "n": "\n"}


def _unescape(word: str) -> str:
    out, k = [], 0
    while k < len(word):
        if word[k] == "\\" and k + 1 < len(word):
            out.append(_QUOTED_ESCAPES.get(word[k + 1], word[k:k + 2]))
            k += 2
        else:
            out.append(word[k])
            k += 1
    return "".join(out)


def _tokens(text: str):
    i, n, line = 0, len(text), 1
    while i < n:
        c = text[i]
        if c == "\n":
            line += 1
            i += 1
        elif c in " \t\r":
            i += 1
        elif c == "#":
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif c in ";{}":
            yield c, c, line
            i += 1
        elif c in "\"'":
            j, buf, start = i + 1, [], line
            while j < n and text[j] != c:
                if text[j] == "\\" and j + 1 < n:
                    nxt = text[j + 1]
                    buf.append(_QUOTED_ESCAPES.get(nxt, text[j:j + 2]))
                    j += 2
                    continue
                line += text[j] == "\n"
                buf.append(text[j])
                j += 1
            if j >= n:
                raise ConfigError(f"line {start}: unterminated quoted string")
            j += 1
            if j < n and text[j] not in " \t\r\n;{":
                raise ConfigError(f"line {line}: unexpected {text[j]!r} after a quoted string")
            yield "q", "".join(buf), start
            i = j
        else:
            j, variable = i, False
            while j < n:
                ch = text[j]
                if ch == "{" and variable:      # ${name}
                    j += 1
                    continue
                variable = False
                if ch == "\\" and j + 1 < n:
                    j += 2
                    continue
                if ch == "$":
                    variable = True
                    j += 1
                    continue
                if ch in " \t\r\n;{":
                    break
                j += 1
            yield "w", _unescape(text[i:j]), line
            i = j


def parse(text: str) -> list[Node]:
    """Every directive, blocks included, in file order, with its parent."""
    nodes: list[Node] = []
    stack: list[int | None] = [None]
    cur: list[tuple[str, str, int]] = []

    def add(block: bool, line: int) -> int:
        kind, name, _ = cur[0]
        if kind != "w" or not _NAME.fullmatch(name):
            raise ConfigError(f"line {cur[0][2]}: unknown directive {name!r}")
        node = Node(name, tuple(v for _, v, _ in cur[1:]), stack[-1], block, cur[0][2])
        if why := _unsupported(node):
            raise ConfigError(f"line {node.line}: {why}, so the config cannot be read")
        nodes.append(node)
        return len(nodes) - 1

    for kind, value, line in _tokens(text):
        if kind in ("w", "q"):
            cur.append((kind, value, line))
        elif kind == ";":
            if not cur:
                raise ConfigError(f"line {line}: unexpected ';'")
            add(False, line)
            cur = []
        elif kind == "{":
            if not cur:
                raise ConfigError(f"line {line}: unexpected '{{'")
            stack.append(add(True, line))
            cur = []
        else:
            if cur or len(stack) == 1:
                raise ConfigError(f"line {line}: unexpected '}}'")
            stack.pop()
    if cur or len(stack) > 1:
        raise ConfigError("unexpected end of file, expecting ';' or '}'")
    return nodes


def servers(nodes: list[Node]) -> list[int]:
    return [i for i, n in enumerate(nodes) if n.name == "server" and n.block]


def _loc(n: Node) -> tuple[str, str]:
    """(modifier, pattern) of a location node."""
    if n.args and n.args[0] in ("=", "~", "~*", "^~") and len(n.args) == 2:
        return n.args
    if len(n.args) == 1:
        return ("@", n.args[0]) if n.args[0].startswith("@") else ("", n.args[0])
    raise ConfigError(f"line {n.line}: invalid location {n.args}")


def _find(nodes: list[Node], url: str, parent: int) -> tuple[int | None, bool]:
    level = [i for i, n in enumerate(nodes) if n.parent == parent and n.name == "location" and n.block]
    mods = {i: _loc(nodes[i]) for i in level}
    for i in level:
        if mods[i] == ("=", url):
            return i, True
    prefixes = [i for i in level if mods[i][0] in ("", "^~") and url.startswith(mods[i][1])]
    best = max(prefixes, key=lambda i: len(mods[i][1]), default=None)
    found, noregex = None, False
    if best is not None:
        found, noregex = best, mods[best][0] == "^~"
        inner, final = _find(nodes, url, best)
        if final:
            return inner, True
        found = inner if inner is not None else found
    if not noregex:
        for i in level:
            mod, pattern = mods[i]
            if mod in ("~", "~*") and re.search(pattern, url, re.I if mod == "~*" else 0):
                inner, _ = _find(nodes, url, i)
                return (inner if inner is not None else i), True
    return found, False


def select(nodes: list[Node], url: str, server: int) -> int:
    """The node whose settings serve *url*: a location, or the server itself."""
    loc, _ = _find(nodes, url, server)
    return server if loc is None else loc


def effective(nodes: list[Node], at: int | None, name: str) -> list[tuple[str, ...]]:
    """The args of every *name* directive in force at node *at*."""
    while at is not None:
        own = [n.args for n in nodes if n.parent == at and n.name == name and not n.block]
        if own:
            return own
        at = nodes[at].parent
    return [n.args for n in nodes if n.parent is None and n.name == name and not n.block]


# The response codes add_header applies to without `always`
# (ngx_http_headers_filter); any other status, a 404 or 500 page included,
# gets only the headers marked `always`.
ADD_HEADER_STATUSES = frozenset({200, 201, 204, 206, 301, 302, 303, 304, 307, 308})


def headers(nodes: list[Node], at: int, header: str, status: int = 200) -> list[str]:
    """The values of the response header *header* that add_header sends at
    *at* on a response with *status*: without `always`, only on the codes in
    ``ADD_HEADER_STATUSES`` (#4867 L4). An empty value sends no header."""
    return [a[1] for a in effective(nodes, at, "add_header")
            if len(a) >= 2 and a[0].lower() == header.lower() and a[1] != ""
            and (status in ADD_HEADER_STATUSES or (len(a) >= 3 and a[2] == "always"))]


def _nginx_texts(rendered: str) -> list[str]:
    out = []
    for doc in yaml.safe_load_all(rendered):
        if isinstance(doc, dict) and doc.get("kind") == "ConfigMap":
            out += [v for v in (doc.get("data") or {}).values()
                    if isinstance(v, str) and re.search(r"\bserver\s*\{", v)]
    return out


def render(chart: str, extra: list[str]) -> list[str]:
    """The nginx configs in *chart*'s rendered ConfigMaps."""
    import _helm
    proc = _helm.render(REPO / chart, *baseline_args(REPO / chart), *extra)
    assert proc.returncode == 0, proc.stderr
    return _nginx_texts(proc.stdout)


def expand_image_includes(text: str) -> str:
    """*text* with each ``include`` of an ``IMAGE_INCLUDES`` path replaced by
    that file, re-indented to the include; any other include is left for
    ``parse()`` to refuse."""
    out = []
    for line in text.split("\n"):
        m = _INCLUDE.match(line)
        if m and m["path"] in IMAGE_INCLUDES:
            body = (REPO / IMAGE_INCLUDES[m["path"]]).read_text(encoding="utf-8")
            out += [m["indent"] + b if b.strip() else "" for b in body.rstrip("\n").split("\n")]
        else:
            out.append(line)
    return "\n".join(out)


def shipped_config(config_id: str) -> str:
    """The one portal nginx config *config_id* ships, the image's own files
    it includes expanded."""
    if config_id == SHIPPED_IDS[0]:
        return expand_image_includes(IMAGE_CONF.read_text(encoding="utf-8"))
    _, chart, extra = next(r for r in RENDERS if r[0] == config_id)
    texts = render(chart, extra)
    assert len(texts) == 1, f"{config_id}: {len(texts)} nginx configs in the rendered ConfigMaps"
    return expand_image_includes(texts[0])
