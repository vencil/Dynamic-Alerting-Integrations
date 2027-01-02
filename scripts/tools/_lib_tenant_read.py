"""How a tenant rule pack reads a series of a tenant's exporter (ADR-402).

An author writes the plain selector (``mysql_up``, ``rate(redis_x[5m])``);
``generate_rulepack_derived.py`` writes the read below in its place, so the
spelling lives here alone::

    (mysql_up{job="tenant-exporters", tenant!=""}
     or on(namespace, da_cluster, instance)
     mysql_up{tenant=""} * on(namespace) group_left(tenant) tenant:exporter_namespace:info)

* First operand: the platform's own job names the tenant at scrape time. ⛔ No
  other job's ``tenant`` is believed: a scrape that does not write the label
  keeps the one the exporter serves, and that would put one tenant's series
  under another's name.
* Second operand: every other job. conf.d says whose its namespace is
  (``tenant:exporter_namespace:info``, rule-pack-liveness.yaml); a namespace
  nobody declared is not read.
* ``or on(namespace, da_cluster, instance)``: a target the platform's job
  already reads is left out of the other jobs' copy. An exporter scraped by
  both would otherwise count twice in every sum. ⛔ Not the whole namespace:
  that would leave out the targets only the other job scrapes, and nothing
  would fire when one of them stops. Two scrapes that give one exporter
  different ``instance`` values do count twice.

Two kinds of series are not read this way: the platform's own (thresholds,
states, recorded names) and those only the scrape can name a tenant for
(``_lib_exporter_presence.is_exporter_series``).
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib_metric_sources  # noqa: E402

TENANT_LABEL = "tenant"
NAMESPACE_LABEL = "namespace"
CLUSTER_LABEL = "da_cluster"
#: One scraped target, whichever job scrapes it.
TARGET_LABELS = [NAMESPACE_LABEL, CLUSTER_LABEL, "instance"]
#: The (tenant, namespace) pairs conf.d declares, one row per namespace.
NAMESPACE_RECORD = _lib_metric_sources.TENANT_NAMESPACE_RECORD
#: Takes `tenant` from the namespace; the left side's own (empty) is replaced.
NAMESPACE_JOIN = f"* on({NAMESPACE_LABEL}) group_left({TENANT_LABEL}) {NAMESPACE_RECORD}"
JOB_MATCHER = f'job="{_lib_metric_sources.TENANT_EXPORTER_JOB}"'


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
    return (f"{wrap(platform_selector(selector))} or on({', '.join(TARGET_LABELS)}) "
            f"{wrap(unnamed_selector(selector))} {NAMESPACE_JOIN}")


def read_of_tenant(metric: str, tenant: str, wrap=lambda s: s) -> str:
    """:func:`read` of *metric* for one tenant (*tenant* escaped as a label
    value), as a query a tool asks: the same series the rules judge. A target
    the platform's job reads leaves the other jobs' copy out
    whichever tenant it names, so that is asked before one is picked."""
    named = f'{metric}{{{JOB_MATCHER}, {TENANT_LABEL}="{tenant}"}}'
    return (f"({wrap(named)} or {unshadowed(unnamed_selector(metric), metric, wrap)} "
            f'{NAMESPACE_JOIN}{{{TENANT_LABEL}="{tenant}"}})')


def unshadowed(unnamed: str, metric: str, wrap=lambda s: s) -> str:
    """*unnamed* (a selector of *metric*), less the targets where the
    platform's job reads *metric* — for whichever tenant."""
    return (f"({wrap(unnamed)} unless on({', '.join(TARGET_LABELS)}) "
            f"{wrap(platform_selector(metric))})")
