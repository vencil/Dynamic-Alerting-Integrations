"""test_portal_nginx_single_source.py — one source for the blocks the portal's three nginx configs share (#4783).

The portal is served by three nginx configs: the da-portal image's
``components/da-portal/nginx.conf`` (``docker run``), the da-portal chart's
ConfigMap and the tenant-api chart's portal container. Their security headers
and static locations had drifted apart (#4783: a per-location ``add_header``
in one of them dropped the CSP for every asset). The blocks they share now
live in the image's nginx.conf only, each between
``# >>> portal-shared: <name>`` and ``# <<< portal-shared: <name>``; the two
charts carry generated copies between the same markers.

The security headers are the exception (#4984): they live in their own file,
``components/da-portal/security-headers.conf``, which the image's nginx.conf
includes. The charts' ``security-headers`` block is generated from it with
``'unsafe-inline'`` kept in ``script-src`` and ``style-src`` (``_LOOSEN``): a
chart can run an image whose pages still carry inline script and style. Once
a portal release ships the file, the charts include it instead and the copy
goes.

This file is the generator and its gate:

* every copy equals its source block, re-indented to the copy's marker —
  ``REGEN_PORTAL_NGINX=1`` rewrites the copies, then the check runs;
* each file carries exactly the blocks the table below says (a deleted marker
  pair is red, not "nothing to compare");
* a block holds no ``{{`` (helm would evaluate it in the copies);
* every rendered config carries its blocks (a block wrapped in a template
  condition and not rendered is red), read from ``helm template`` like the
  other portal nginx tests (tests/shared/_nginx_conf.py).

What the shared blocks must say — cache policy, security headers on every
response, the CSP allowlist, the simulate 501 — is checked per URL by
test_portal_cache_policy.py, test_portal_third_party_origins.py and
test_portal_simulate_not_provided.py; this file only keeps the copies one.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

import _nginx_conf as nc

_REPO = Path(__file__).resolve().parents[2]
SOURCE = "components/da-portal/nginx.conf"
HEADERS = "components/da-portal/security-headers.conf"
# Every file carrying shared blocks, and which: the source carries them all
# but security-headers, generated from HEADERS.
BLOCKS = {
    SOURCE: ("simulate-not-provided", "static-locations"),
    "helm/da-portal/templates/configmap-nginx.yaml":
        ("security-headers", "simulate-not-provided", "static-locations"),
    # /api/ is oauth2-proxy's upstream in the tenant-api pod: tenant-api
    # itself answers simulate with the same code (test_portal_simulate_not_provided.py).
    "helm/tenant-api/templates/_helpers.tpl": ("security-headers", "static-locations"),
}
# The shipped config (nc.SHIPPED_IDS) each file renders into.
RENDERED_FROM = {
    "components/da-portal/nginx.conf": SOURCE,
    "helm/da-portal": "helm/da-portal/templates/configmap-nginx.yaml",
    "helm/da-portal customData": "helm/da-portal/templates/configmap-nginx.yaml",
    "helm/tenant-api": "helm/tenant-api/templates/_helpers.tpl",
}
_REGEN = "REGEN_PORTAL_NGINX"
_OPEN = re.compile(r"^(?P<indent>[ \t]*)# >>> portal-shared: (?P<name>\S+)[ \t]*$")
_CLOSE = re.compile(r"^(?P<indent>[ \t]*)# <<< portal-shared: (?P<name>\S+)[ \t]*$")
# A line that starts like a marker but is not one (prose naming the markers
# mid-line is fine).
_NEAR = re.compile(r"^[ \t]*#[ \t]*[<>]+[ \t]*portal-shared")


class Block:
    def __init__(self, name: str, indent: str, start: int, end: int, body: list[str]) -> None:
        self.name, self.indent, self.start, self.end, self.body = name, indent, start, end, body


def blocks(text: str, where: str) -> dict[str, Block]:
    """{name: Block} for the marker pairs in *text*; start/end are the
    marker lines' indexes, body is the lines between them with the marker's
    indent removed."""
    lines = text.split("\n")
    out: dict[str, Block] = {}
    open_: tuple[str, str, int] | None = None
    for i, line in enumerate(lines):
        if m := _OPEN.match(line):
            assert open_ is None, f"{where}:{i + 1}: {m['name']!r} opens inside {open_[0]!r}"
            assert m["name"] not in out, f"{where}:{i + 1}: {m['name']!r} appears twice"
            open_ = (m["name"], m["indent"], i)
        elif m := _CLOSE.match(line):
            assert open_ is not None and open_[0] == m["name"], (
                f"{where}:{i + 1}: {m['name']!r} closes, but {open_ and open_[0]!r} is open")
            assert m["indent"] == open_[1], f"{where}:{i + 1}: {m['name']!r} closes at another indent"
            name, indent, start = open_
            body = []
            for j, b in enumerate(lines[start + 1:i], start + 2):
                assert not b.strip() or b.startswith(indent), (
                    f"{where}:{j}: less indented than the {name!r} marker")
                body.append(b[len(indent):] if b.strip() else "")
            out[name] = Block(name, indent, start, i, body)
            open_ = None
        elif _NEAR.match(line):
            raise AssertionError(f"{where}:{i + 1}: malformed portal-shared marker: {line.strip()!r}")
    assert open_ is None, f"{where}: {open_[0]!r} never closes"
    return out


def _read(rel: str) -> str:
    return (_REPO / rel).read_text(encoding="utf-8")


# What the charts' copy of the headers changes: each must occur exactly once
# in the image's CSP.
_LOOSEN = (("script-src 'self';", "script-src 'self' 'unsafe-inline';"),
           ("style-src 'self';", "style-src 'self' 'unsafe-inline';"))
_CHART_HEADERS_PREAMBLE = [
    "# ── Security headers ──────────────────────────────────────",
    f"# Generated from {HEADERS} (the image's own",
    "# headers) with 'unsafe-inline' kept in script-src and style-src: this",
    "# chart may run an image whose pages still carry inline script and style.",
    "# Sent on every response. ⛔ No location may carry its own add_header:",
    "# nginx then drops every server-level add_header for that response",
    "# (tests/shared/test_portal_cache_policy.py reads them per URL).",
]


def chart_headers(text: str, where: str) -> list[str]:
    """The charts' security-headers block: *text*'s directives (comments
    dropped), the CSP loosened by ``_LOOSEN``, under a fixed preamble."""
    out = []
    for line in text.split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        assert line == line.lstrip(), f"{where}: an indented directive: {line!r}"
        if line.lower().startswith("add_header content-security-policy "):
            for old, new in _LOOSEN:
                assert line.count(old) == 1, (
                    f"{where}: the CSP holds {line.count(old)} {old!r}, expected one to loosen")
                line = line.replace(old, new)
        out.append(line)
    return _CHART_HEADERS_PREAMBLE + out


def _source_blocks() -> dict[str, Block]:
    out = blocks(_read(SOURCE), SOURCE)
    out["security-headers"] = Block("security-headers", "", -1, -1, chart_headers(_read(HEADERS), HEADERS))
    return out


def regenerate(text: str, where: str, source: dict[str, Block]) -> str:
    """*text* with each shared block replaced by the source's, re-indented."""
    lines = text.split("\n")
    for b in sorted(blocks(text, where).values(), key=lambda b: b.start, reverse=True):
        body = [b.indent + s if s else "" for s in source[b.name].body]
        lines[b.start + 1:b.end] = body
    return "\n".join(lines)


def test_each_file_carries_exactly_its_blocks() -> None:
    for rel, names in BLOCKS.items():
        found = sorted(blocks(_read(rel), rel))
        assert found == sorted(names), f"{rel}: portal-shared blocks {found}, expected {sorted(names)}"


def _origin(name: str) -> str:
    """The file a block is generated from."""
    return HEADERS if name == "security-headers" else SOURCE


def test_the_source_blocks_are_safe_to_copy_into_a_template() -> None:
    for name, b in _source_blocks().items():
        assert any(line.strip() and not line.lstrip().startswith("#") for line in b.body), (
            f"{_origin(name)}: block {name!r} is empty")
        bad = [line for line in b.body if "{{" in line or "}}" in line]
        assert not bad, f"{_origin(name)}: block {name!r} holds template delimiters: {bad}"


@pytest.mark.parametrize("rel", [r for r in BLOCKS if r != SOURCE])
def test_every_copy_is_its_source_block(rel: str) -> None:
    source = _source_blocks()
    text = _read(rel)
    fresh = regenerate(text, rel, source)
    if os.environ.get(_REGEN) and fresh != text:
        (_REPO / rel).write_text(fresh, encoding="utf-8")
        text = fresh
    drift = [name for name, b in blocks(text, rel).items()
             if b.body != source[name].body]
    assert not drift, (
        f"{rel}: portal-shared block(s) {drift} differ from what they are generated from "
        f"({', '.join(sorted({_origin(n) for n in drift}))}). Edit that, "
        f"then regenerate: {_REGEN}=1 python3 -m pytest {Path(__file__).relative_to(_REPO)} -q")


@pytest.mark.parametrize("config_id", nc.SHIPPED_IDS)
def test_every_rendered_config_carries_its_blocks(config_id: str) -> None:
    """Indent-insensitive: the rendered lines hold each block's lines, in
    order and contiguous; the image's config holds HEADERS itself, as its
    include is expanded."""
    rendered = [line.strip() for line in nc.shipped_config(config_id).splitlines()]
    joined = "\n".join(rendered)
    expected = {name: b.body for name, b in _source_blocks().items()}
    names = BLOCKS[RENDERED_FROM[config_id]]
    if config_id == nc.SHIPPED_IDS[0]:
        expected["security-headers"] = _read(HEADERS).rstrip("\n").split("\n")
        names += ("security-headers",)
    missing = [name for name in names
               if "\n".join(line.strip() for line in expected[name]) not in joined]
    assert not missing, f"{config_id}: rendered config lacks portal-shared block(s) {missing}"


def test_the_image_includes_the_headers_file() -> None:
    assert nc.IMAGE_INCLUDES == {"/etc/nginx/da-portal/security-headers.conf": HEADERS}
    assert "include /etc/nginx/da-portal/security-headers.conf;" in _read(SOURCE)


def test_the_charts_headers_differ_from_the_image_only_by_unsafe_inline() -> None:
    image = [line for line in _read(HEADERS).split("\n") if line.strip() and not line.startswith("#")]
    chart = [line for line in chart_headers(_read(HEADERS), HEADERS) if not line.startswith("#")]
    assert [line.replace(" 'unsafe-inline'", "") for line in chart] == image
    csp = next(line for line in chart if "Content-Security-Policy" in line)
    assert "script-src 'self' 'unsafe-inline';" in csp and "style-src 'self' 'unsafe-inline';" in csp


@pytest.mark.parametrize("csp, why", [
    ("default-src 'self'; style-src 'self';", "0 \"script-src 'self';\""),
    ("script-src 'self'; script-src 'self'; style-src 'self';", "2 \"script-src 'self';\""),
])
def test_chart_headers_refuses_a_csp_it_cannot_loosen(csp: str, why: str) -> None:
    with pytest.raises(AssertionError, match=why):
        chart_headers(f'add_header Content-Security-Policy "{csp}" always;\n', "t")


def test_the_table_covers_every_shipped_config() -> None:
    assert sorted(RENDERED_FROM) == sorted(nc.SHIPPED_IDS)
    assert set(RENDERED_FROM.values()) == set(BLOCKS)


# --------------------------------------------------------------------------
# the generator itself
# --------------------------------------------------------------------------

_SRC = """server {
    # >>> portal-shared: a
    add_header X 1;
    location / {
        try_files $uri =404;
    }
    # <<< portal-shared: a
}
"""


def test_regenerate_reindents_to_the_copys_marker() -> None:
    copy = "server {\n  # >>> portal-shared: a\n  stale;\n  # <<< portal-shared: a\n}\n"
    out = regenerate(copy, "copy", blocks(_SRC, "src"))
    assert out == ("server {\n  # >>> portal-shared: a\n  add_header X 1;\n  location / {\n"
                   "      try_files $uri =404;\n  }\n  # <<< portal-shared: a\n}\n")
    assert regenerate(out, "copy", blocks(_SRC, "src")) == out


@pytest.mark.parametrize("text, why", [
    ("# >>> portal-shared: a\n", "never closes"),
    ("# >>> portal-shared: a\n# <<< portal-shared: b\n", "closes"),
    ("# >>> portal-shared: a\n# <<< portal-shared: a\n# >>> portal-shared: a\n# <<< portal-shared: a\n",
     "twice"),
    ("  # >>> portal-shared: a\nx;\n  # <<< portal-shared: a\n", "less indented"),
    ("# >> portal-shared: a\n", "malformed"),
])
def test_malformed_markers_are_refused(text: str, why: str) -> None:
    with pytest.raises(AssertionError, match=why):
        blocks(text, "t")
