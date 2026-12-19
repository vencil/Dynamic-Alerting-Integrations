"""test_portal_unknown_path.py — every address with no file is sent to the Hub at "/" (#4984).

The Hub loads its files by relative URL (``../assets/dist/page-*.js``), kept
relative so the page also works under a sub-path (GitHub Pages). Answered
with the Hub's markup at an unknown address three levels deep
(``/a/b/c``), those URLs resolve to ``/a/assets/…`` and 404: the page has
no code and no styles; the same at a directory such as ``/assets/dist/``.
So the Hub is answered only at "/" and at ``/interactive/`` (its own
index.html), and nginx sends every other address with no file, a directory
included, to "/" with a 302: the browser loads the Hub where its relative
URLs resolve.

Read with nginx's rules (tests/shared/_nginx_conf.py), in every config the
portal ships: the image's and the two charts'. Measured on nginx 1.24 when
written: without ``?$args`` in try_files' last argument the query is
dropped (``/a/b/c?role=x`` → ``Location: /``); with ``absolute_redirect on``
(the default) the Location carries the scheme and port nginx listens on,
not the ones the browser used behind a proxy; and an ``index`` naming the
Hub made every directory with no index.html answer with the Hub's markup.
That nginx accepts the configs is loaded in the built image in CI
(``scripts/ops/portal_nginx_load_check.sh``).
"""
from __future__ import annotations

import pytest

import _nginx_conf as nc

_FALLBACK = "/__portal-unknown-path"


def _own(nodes: list[nc.Node], at: int, name: str) -> list[tuple[str, ...]]:
    return [n.args for n in nodes if n.parent == at and n.name == name and not n.block]


@pytest.fixture(scope="module", params=nc.SHIPPED_IDS)
def conf(request) -> tuple[str, list[nc.Node], int]:
    nodes = nc.parse(nc.shipped_config(request.param))
    servers = nc.servers(nodes)
    assert len(servers) == 1, f"{request.param}: {len(servers)} server blocks"
    return request.param, nodes, servers[0]


@pytest.mark.parametrize("url, tries", [
    ("/a/b/c", ("$uri", f"{_FALLBACK}?$args")),                       # a file that is not there
    ("/interactive", ("$uri", f"{_FALLBACK}?$args")),                 # a directory without its slash
    ("/assets/dist/", ("${uri}index.html", f"{_FALLBACK}?$args")),    # a directory
    ("/interactive/", ("${uri}index.html", f"{_FALLBACK}?$args")),    # the Hub's own directory
])
def test_an_address_with_no_file_falls_back_to_the_redirect(conf, url, tries) -> None:
    """Only the file itself or the directory's index.html answers; never
    ``$uri/`` (nginx's index, or its own 301), never the Hub's markup."""
    cid, nodes, server = conf
    at = nc.select(nodes, url, server)
    assert _own(nodes, at, "try_files") == [tries], (
        f"{cid}: {url} is served by line {nodes[at].line} {nodes[at].args} "
        f"with try_files {_own(nodes, at, 'try_files')}, not {tries}")


def test_the_hub_answers_at_root(conf) -> None:
    cid, nodes, server = conf
    at = nc.select(nodes, "/", server)
    assert nodes[at].args == ("=", "/"), f"{cid}: / is served by line {nodes[at].line} {nodes[at].args}"
    assert _own(nodes, at, "try_files") == [("/interactive/index.html", "=404")], (
        f"{cid}: / answers with {_own(nodes, at, 'try_files')}")


def test_the_redirect_keeps_the_query_and_is_relative(conf) -> None:
    cid, nodes, server = conf
    at = nc.select(nodes, _FALLBACK, server)
    assert nodes[at].name == "location" and nodes[at].args == ("=", _FALLBACK), (
        f"{cid}: {_FALLBACK} is not an exact location of its own (line {nodes[at].line})")
    assert _own(nodes, at, "return") == [("302", "/$is_args$args")], (
        f"{cid}: {_FALLBACK} answers {_own(nodes, at, 'return')}, not a 302 to \"/\" with the query")
    assert nc.effective(nodes, at, "absolute_redirect") == [("off",)], (
        f"{cid}: {_FALLBACK} without absolute_redirect off sends nginx's own scheme and port")


def test_no_index_names_the_hub(conf) -> None:
    """An ``index`` naming the Hub answers any directory with its markup."""
    cid, nodes, _ = conf
    named = [n.args for n in nodes if n.name == "index" and any("interactive" in a for a in n.args)]
    assert not named, f"{cid}: index {named}"
