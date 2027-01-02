"""How a tenant rule pack reads a series of a tenant's exporter (ADR-402).

An author writes the plain selector (``mysql_up``, ``rate(redis_x[5m])``);
``generate_rulepack_derived.py`` writes the read below in its place, so the
spelling lives here alone::

    (mysql_up{job="tenant-exporters", tenant!=""}
     or on(namespace, da_cluster)
     mysql_up{tenant=""} * on(namespace) group_left(tenant) tenant:exporter_namespace:info)

* First operand: the platform's own job names the tenant at scrape time. ⛔ No
  other job's ``tenant`` is believed: a scrape that does not write the label
  keeps the one the exporter serves, and that would put one tenant's series
  under another's name.
* Second operand: every other job. conf.d says whose its namespace is
  (``tenant:exporter_namespace:info``, rule-pack-liveness.yaml); a namespace
  nobody declared is not read.
* ``or on(namespace, da_cluster)``: where the platform's job already reads
  this metric in a namespace, the other jobs' copy is left out. An exporter
  scraped by both would otherwise count twice in every sum.

Two kinds of series are not read this way: the platform's own (thresholds,
states, recorded names — ``reserved_series_regex``), and those under
SCRAPE_NAMED_PREFIXES.
"""
from __future__ import annotations

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib_metric_sources  # noqa: E402

TENANT_LABEL = "tenant"
NAMESPACE_LABEL = "namespace"
CLUSTER_LABEL = "da_cluster"
#: The (tenant, namespace) pairs conf.d declares, one row per namespace.
NAMESPACE_RECORD = _lib_metric_sources.TENANT_NAMESPACE_RECORD
#: Takes `tenant` from the namespace; the left side's own (empty) is replaced.
NAMESPACE_JOIN = f"* on({NAMESPACE_LABEL}) group_left({TENANT_LABEL}) {NAMESPACE_RECORD}"
JOB_MATCHER = f'job="{_lib_metric_sources.TENANT_EXPORTER_JOB}"'

#: The targets of every tenant exporter, whichever job scrapes it
#: (rule-pack-liveness.yaml): `up` itself does not say what it scrapes.
TARGET_UP_RECORD = _lib_metric_sources.TENANT_TARGET_UP_RECORD

#: Series whose tenant only the scrape can name. A probe's namespace is the
#: prober's, not the endpoint's owner's, and a blackbox job that was there
#: before the pack must not start to alert (the pack is opt-in by job).
SCRAPE_NAMED_PREFIXES = ("probe_",)


class ReadError(ValueError):
    """A selector this module cannot rewrite; a human has to look."""


def _add(selector: str, matchers: str) -> str:
    """*selector* (``x``, ``x{a="b"}``) with *matchers* after its own."""
    if selector.endswith("}"):
        return f"{selector[:-1]}, {matchers}}}"
    return f"{selector}{{{matchers}}}"


def platform_selector(selector: str) -> str:
    """*selector*, the series whose tenant the platform's job named."""
    return _add(selector, f'{JOB_MATCHER}, {TENANT_LABEL}!=""')


def unnamed_selector(selector: str) -> str:
    """*selector*, the series no scrape named a tenant for."""
    return _add(selector, f'{TENANT_LABEL}=""')


def read(selector: str, wrap=lambda s: s) -> str:
    """The read of *selector*; *wrap* puts a range function around each side
    (``lambda s: f"rate({s}[5m])"``)."""
    return f"({operands(selector, wrap)})"


def operands(selector: str, wrap=lambda s: s) -> str:
    """:func:`read` without its parentheses, for a place that has them."""
    return (f"{wrap(platform_selector(selector))} or on({NAMESPACE_LABEL}, {CLUSTER_LABEL}) "
            f"{wrap(unnamed_selector(selector))} {NAMESPACE_JOIN}")


def read_of_tenant(metric: str, tenant: str, wrap=lambda s: s) -> str:
    """:func:`read` of *metric* for one tenant (*tenant* escaped as a label
    value), as a query a tool asks: the same series the rules judge."""
    named = f'{metric}{{{JOB_MATCHER}, {TENANT_LABEL}="{tenant}"}}'
    return (f"({wrap(named)} or on({NAMESPACE_LABEL}, {CLUSTER_LABEL}) "
            f'{wrap(unnamed_selector(metric))} {NAMESPACE_JOIN}{{{TENANT_LABEL}="{tenant}"}})')


_RESERVED: "list[re.Pattern]" = []


def is_exporter_series(metric: str) -> bool:
    """Whether *metric* is read through :func:`read`: no name of the
    platform's, none under SCRAPE_NAMED_PREFIXES."""
    if not _RESERVED:
        _RESERVED.append(re.compile(_lib_metric_sources.reserved_series_regex()))
    return not metric.startswith(SCRAPE_NAMED_PREFIXES) and _RESERVED[0].fullmatch(metric) is None


def _children(node: dict) -> "list[dict]":
    return [node[k] for k in ("expr", "param", "lhs", "rhs") if isinstance(node.get(k), dict)] \
        + list(node.get("args") or [])


def _ranged(node: dict) -> "dict | None":
    """The selector *node* reads: itself, or a range function's argument."""
    if node["kind"] == "selector":
        return None if node["range"] else node
    if node["kind"] == "call":
        ranged = [a for a in node["args"] if a["kind"] == "selector" and a["range"]]
        return ranged[0] if len(ranged) == 1 else None
    return None


def _platform_matchers(selector: dict) -> "list[dict]":
    return [m for m in selector["matchers"]
            if (m["name"], m["type"], m["value"]) in (
                ("job", "=", _lib_metric_sources.TENANT_EXPORTER_JOB), (TENANT_LABEL, "!=", ""))]


def _unnamed(selector: dict) -> bool:
    """Whether *selector* asks for the series no scrape named a tenant for:
    the author's own question, not a value of a tenant's."""
    return any((m["name"], m["type"], m["value"]) == (TENANT_LABEL, "=", "") for m in selector["matchers"])


def is_read(node: dict) -> bool:
    """Whether *node* is the ``or`` of a written read."""
    if node["kind"] != "binary" or node["op"] != "or" or node["matching"] is None:
        return False
    m, lhs, rhs = node["matching"], _ranged(node["lhs"]), node["rhs"]
    return (m["on"] and m["labels"] == [NAMESPACE_LABEL, CLUSTER_LABEL]
            and lhs is not None and len(_platform_matchers(lhs)) == 2
            and rhs["kind"] == "binary" and rhs["op"] == "*"
            and rhs["rhs"]["kind"] == "selector" and rhs["rhs"]["name"] == NAMESPACE_RECORD)


def _sites(node: dict, parent: "dict | None" = None):
    """(node to replace, node holding the selector, the selector, whether the
    place has parentheses of its own) for every exporter series the tree
    reads, a written read counting once."""
    # A pair of parentheses around the series alone becomes the read's own.
    whole = parent if parent is not None and parent["kind"] == "paren" else node
    enclosed = whole is node and parent is not None and (
        parent["kind"] == "aggregate" and node is parent["expr"] and parent["param"] is None)
    if is_read(node):
        yield whole, node["lhs"], _ranged(node["lhs"]), enclosed
        return
    sel = _ranged(node)
    if sel is not None:
        if is_exporter_series(sel["name"]) and not _unnamed(sel):
            yield whole, node, sel, enclosed
        return
    if node["kind"] == "selector" and is_exporter_series(node["name"]):
        raise ReadError(f"{node['name']}: a range outside a range function")
    for child in _children(node):
        yield from _sites(child, node)


def _plain(raw: bytes, sel: dict) -> "tuple[str, int]":
    """(*sel* without the platform's matchers, where its range or offset
    starts)."""
    name = next((m for m in sel["matchers"] if m["name"] == "__name__"), None)
    if not sel["name"] or name is None or name["start"] != sel["start"]:
        raise ReadError("an exporter series selected without its name")
    drop = _platform_matchers(sel)
    others = [m for m in sel["matchers"] if m is not name]
    for m in others:
        if m not in drop and m["name"] in (TENANT_LABEL, "job"):
            raise ReadError(f"{sel['name']}: a matcher on {m['name']} beside the tenant read")
    if not others:
        return sel["name"], name["end"]
    close = raw.index(b"}", max(m["end"] for m in others)) + 1
    # A matcher's span is its value's, as written (quotes and escapes stay).
    kept = [f'{m["name"]}{m["type"]}{raw[m["start"]:m["end"]].decode()}' for m in others if m not in drop]
    return sel["name"] + (f"{{{', '.join(kept)}}}" if kept else ""), close


def expand(expr: str, tree: dict) -> str:
    """*expr* with every exporter series it reads written as :func:`read`.
    *tree* is its ``promql_shape`` tree. Writing twice changes nothing."""
    raw = expr.encode("utf-8")
    for whole, holder, sel, enclosed in sorted(_sites(tree), key=lambda s: -s[0]["start"]):
        plain, tail = _plain(raw, sel)
        before = raw[holder["start"]:sel["start"]].decode()
        after = raw[tail:holder["end"]].decode()
        spelled = (operands if enclosed else read)(plain, lambda s: before + s + after)
        raw = raw[:whole["start"]] + spelled.encode() + raw[whole["end"]:]
    return raw.decode("utf-8")
