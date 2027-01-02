#!/usr/bin/env python3
"""Exporter kind → presence metric, read from the threshold registry, and the rules made from it (#3771, #4097).

A tenant declares the exporters it runs in ``_expected_exporters`` (a list of
kinds); the threshold-exporter turns each into a ``tenant_expected_exporter{
tenant, pack}`` series. ``TenantExporterAbsent`` (rule-packs/rule-pack-liveness.yaml)
asks, per (tenant, pack), whether an exporter OF THAT KIND is reporting — one
term per kind, ``or``-ed:

    tenant_expected_exporter{pack="<kind>"} unless on(tenant) <metric>{job="tenant-exporters"}

An entry may also be ``kind@cluster`` (ADR-401 §Contract item 6): the series then
carries ``expected_cluster`` and the question is asked per cluster — see
"Per cluster" below.

``up`` cannot answer that — no label on it says which kind of exporter a
target is — so the answer is read from a metric only that kind of exporter
emits, on every scrape it answers, whether or not what it watches is
reachable (``mysql_up`` is 0 when MariaDB is down and still present; a target
that does not answer leaves no series at all). A KIND is a rule pack of
rule-packs/threshold-registry.yaml that names such a metric in ``presence:``
— the one table (:func:`presence_table`). Each metric stays spelled by name:
the tools that ask which metrics a rule reads
(``_lib_consumer_read.promql_metric_names``) do not see names inside a
``__name__=~`` matcher.

The expression is written INTO each alert that needs it — TenantExporterAbsent
and TenantExporterUndeclared (liveness pack) — rather than recorded once and
read back (#3771 review). MassExporterOutage (platform pack) needs it twice,
too long for VictoriaMetrics, so the rule before it in its own group records
it (``tenant:exporter_reporting:info``): the two are never apart. A recording
rule one alert reads is a second rule that has to be loaded with it, in the
same Prometheus, before it: a hand-split copy, a pack loaded alone, or the
federation split (records on the edge, alerts on the central Prometheus,
which pulls only ``{tenant!=""}`` series) each left the alert reading an
empty vector — silent, or paging for every declared pair. Inline, each alert
reads only the raw tenant-labelled series it always read. The presence
metrics are not in the packs either: most are ``default_on: false``.

Why each metric (read from the exporter's own source):

* mariadb       ``mysql_up`` — prom/mysqld-exporter, emitted every scrape
                (0 when the server is unreachable); the MariaDB pack reads it.
* postgresql    ``pg_up`` — prometheus-community/postgres_exporter, same shape.
* redis         ``redis_up`` — oliver006/redis_exporter, same shape.
* mongodb       ``mongodb_up`` — percona/mongodb_exporter, same shape.
* oracle        ``query_interval{query="oracle_liveness"}`` — query-exporter
                running rule-packs/exporters/oracle.yaml (#3833). query-exporter
                keeps serving while the database is down and reports no 0 (its
                gauges expire), so presence reads the built-in query_interval of
                the liveness query: set at start-up, served while the exporter
                runs, whatever the database's state.
* db2           ``query_interval{query="db2_liveness"}`` — query-exporter
                running rule-packs/exporters/db2.yaml (#3833), the same shape
                as oracle.
* kafka         ``kafka_brokers`` — danielqsj/kafka_exporter: Collect emits it
                first, unconditionally (kafka_exporter.go, clusterBrokers); the
                exporter has no ``kafka_up``.
* clickhouse    ``ClickHouseMetrics_TCPConnection`` — there is no separate
                exporter: the server's built-in endpoint
                (src/Server/PrometheusMetricsWriter.cpp) writes every
                CurrentMetrics value with the ``ClickHouseMetrics_`` prefix on
                each scrape, 0 included; the ClickHouse pack reads this one.
                The endpoint is the server, so "absent" means the server.
* elasticsearch ``elasticsearch_exporter_build_info`` — the exporter registers
                ``versioncollector.NewCollector("elasticsearch_exporter")``
                (main.go), always emitted; the health / node collectors emit
                nothing when the cluster call fails, so none of them is a
                presence signal.
* rabbitmq      ``rabbitmq_identity_info`` — the built-in rabbitmq_prometheus
                plugin (prometheus_rabbitmq_core_metrics_collector.erl,
                emit_identity_info on every endpoint). The endpoint is the
                broker, so "absent" means the broker (#3833: the EOL
                kbudde/rabbitmq_exporter and its ``rabbitmq_up`` are no
                longer supported).
* jvm           ``jvm_memory_used_bytes`` — the heap used series of
                client_java, Micrometer and the jmx_exporter javaagent >= 1.0
                (#3833: jmx_exporter before 1.0 and its
                ``jvm_memory_bytes_used`` are no longer read). Many applications expose
                ``jvm_*`` without anyone meaning to run "a JVM exporter", so
                the registry marks the pack ``undeclared_notice: false``:
                TenantExporterUndeclared does not name it, a tenant may still
                declare it.
* nginx         ``nginx_up`` — nginx/nginx-prometheus-exporter, written on
                every scrape.
* blackbox      ``probe_success`` — prometheus/blackbox_exporter, prober/
                handler.go: set on every /probe it answers, 0 when the endpoint
                fails. One series per probed endpoint, so "absent" means no
                endpoint of the tenant is being probed.

Every series is read under ``job="tenant-exporters"`` — the scrape contract
liveness is written for — so a same-named series from elsewhere does not count.

The kinds are the registry's and nobody else's: the exporter's allowed-kind
table (generated), the ``_expected_exporters`` enum of
docs/schemas/tenant-config.schema.json and ``JOB_KIND_MAP`` (generated into
``_rule_packs_generated`` from the pack catalog's ``job_names``, which
``check_threshold_registry.py --ci`` keeps to these kinds) are held to them
by ``tests/rulepacks/test_exporter_presence.py``, which also
holds the three alerts' ``expr`` equal to :func:`alert_exprs` (``--write`` and
the check mode compare the parsed ``expr``, not a text block).

Per cluster (``kind@cluster``, #4097)
-------------------------------------
``tenant_expected_exporter{tenant, pack, expected_cluster}`` says the kind must
report FROM that cluster; a row without ``expected_cluster`` keeps the meaning
above (one cluster reporting is enough). The cluster a presence series is from
is its ``da_cluster`` — the external label of the Prometheus it came through,
so it is on the series where two clusters' data meet (a central Prometheus)
and on nothing a Prometheus scraped itself.

* TenantExporterAbsent is two branches joined by ``or``
  (:func:`absent_expr`). Rows with ``expected_cluster`` are reduced to one per
  (tenant, pack, expected_cluster), the cluster is copied into ``da_cluster``
  and ``expected_cluster`` dropped — the alert's identity is (tenant, pack,
  da_cluster) — then, kind by kind, ``unless on(tenant, da_cluster)
  <metric>``. A second ``unless on(tenant)`` reads the presence series that
  carry NO ``da_cluster`` (the same selector with ``da_cluster=""``): such a series counts
  for every declared cluster. That is what a Prometheus that scrapes the
  exporters itself sees, so ``kind@cluster`` there reads as the bare kind
  instead of paging for every declared cluster of every tenant. It is a
  term of the expression, not a gate on "do I see labelled series": a gate
  would flip whenever a federation link flaps, and reset ``for:``.
  Rows without ``expected_cluster`` take the rule as it was.
* TenantExporterUndeclared is per (tenant, pack, da_cluster) on its left
  already. What is declared for such a row: the kind alone; or the kind for
  that cluster; or — a row with no ``da_cluster`` — the kind for any cluster.
* MassExporterOutage counts (tenant, pack) PAIRS, and a pair with entries for
  three clusters is three rows: both sides are reduced to pairs first, and a
  pair is absent when TenantExporterAbsent's expression has any row for it.
  A pair carries no ``da_cluster`` either: floor and ratio are the fleet's.
  It asks that of its own record (:func:`absent_pairs_expr`).

Regenerate the three expressions after editing the registry or a template::

    python3 scripts/tools/_lib_exporter_presence.py --write

Standard library only (the block is rendered as text, not through a YAML
emitter, so the committed file is byte-stable).
"""
from __future__ import annotations

import contextlib
import os
import re
import sys
from pathlib import Path
from typing import Iterator

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import _lib_exitcodes  # noqa: E402  (the one exit path: tests/shared/test_single_exit_path.py)
from _lib_consumer_read import RULE_PACKS  # noqa: E402  (#3471: the rule-pack file names)
from _lib_output import (  # noqa: E402  (#3981: the artifact entry)
    exit_on_output_write_error, is_special_file, write_repo_artifacts)
from _lib_i18n import detect_cli_lang  # noqa: E402  (dev-rules §9: CLI help 語言)
import _lib_metric_sources  # noqa: E402  (the up of every exporter target)
import _lib_pack_catalog  # noqa: E402  (each pack's alert_prefix)
import _lib_tenant_read  # noqa: E402  (ADR-402: how a tenant exporter's series is read)

#: The label of ``tenant_expected_exporter`` that carries the kind — the label
#: ``user_threshold_unset{tenant, pack, key}`` already uses.
KIND_LABEL = "pack"
#: The label of ``tenant_expected_exporter`` that carries the cluster of a
#: ``kind@cluster`` entry (collector.go collectTenantExpectedExporter). Not
#: CLUSTER_LABEL: a row for a kind alone, federated from an edge, arrives with
#: that edge's ``da_cluster`` stamped on it and would read as declared.
EXPECTED_CLUSTER_LABEL = "expected_cluster"
#: ADR-401: the label that says which cluster a series came from
#: (check_cluster_identity.CLUSTER_LABEL; pinned equal by
#: tests/rulepacks/test_exporter_presence.py).
CLUSTER_LABEL = "da_cluster"


#: Series whose tenant only the scrape can name. A probe's namespace is the
#: prober's, not the endpoint's owner's, and a blackbox job that was there
#: before the pack must not start to alert (the pack is opt-in by job).
SCRAPE_NAMED_PREFIXES = ("probe_",)

_RESERVED: "list[re.Pattern]" = []


def is_exporter_series(metric: str) -> bool:
    """Whether *metric* is read through :func:`_lib_tenant_read.read`: no name of the
    platform's, none under SCRAPE_NAMED_PREFIXES."""
    if not _RESERVED:
        _RESERVED.append(re.compile(_lib_metric_sources.reserved_series_regex()))
    return not metric.startswith(SCRAPE_NAMED_PREFIXES) and _RESERVED[0].fullmatch(metric) is None


def _registry():
    ops_dir = os.path.join(_HERE, "ops")
    if ops_dir not in sys.path:
        sys.path.insert(0, ops_dir)
    import _registry_lib  # noqa: PLC0415  (scripts/tools/ops)
    return _registry_lib


#: The threshold registry and the pack catalog the tables below are read
#: from: None is this tree's; :func:`registry_of` points them at another
#: checkout's.
_REGISTRY_FILE: "str | None" = None
_CATALOG_FILE: "str | None" = None


@contextlib.contextmanager
def registry_of(root: "str | os.PathLike[str]") -> Iterator[None]:
    """Read the threshold registry and the pack catalog from the checkout at
    *root* while the block runs (a generator's ``--root``: the rule packs it
    rewrites and the presence table and alert names it writes into them come
    from the same tree, #4570)."""
    global _REGISTRY_FILE, _CATALOG_FILE
    saved = _REGISTRY_FILE, _CATALOG_FILE
    _REGISTRY_FILE = os.path.join(os.fspath(root), *_registry().REGISTRY_REL)
    _CATALOG_FILE = os.path.join(os.fspath(root), *_lib_pack_catalog.SHIPS_WITH[0].split("/"))
    try:
        yield
    finally:
        _REGISTRY_FILE, _CATALOG_FILE = saved


def _registry_doc() -> dict:
    """The registry document. Under :func:`registry_of` it is the caller's
    input like the rule packs beside it, so what is wrong with it is a
    ValueError naming the file (the CLIs' one-line rc 2), not a crash: a FIFO
    (it would block the read, #3981), YAML that does not parse or repeats a
    key, a document that is not a mapping, or one with no ``presence:``."""
    lib = _registry()
    path = _REGISTRY_FILE
    if path is not None and is_special_file(Path(path)):
        raise ValueError(f"{path}: not a regular file")
    import yaml  # noqa: PLC0415 - the registry reader's own dependency
    try:
        doc = lib.load_registry(path)
    except yaml.YAMLError as exc:
        why = " ".join(str(exc).split())          # the CLIs answer in one line
        raise ValueError(f"{path or lib.REGISTRY_PATH}: {why}") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("packs"), dict) \
            or not lib.pack_presence(doc):
        raise ValueError(f"{path or lib.REGISTRY_PATH}: no pack declares presence:")
    return doc


def presence_table() -> dict[str, tuple[str, ...]]:
    """kind → the selector(s) whose presence under job="tenant-exporters"
    means an exporter of that kind is answering (several: any one counts).
    Every registry pack with ``presence:``, in the registry's order."""
    lib = _registry()
    return lib.pack_presence(_registry_doc())


def undeclared_kinds() -> list[str]:
    """The kinds TenantExporterUndeclared names: every kind whose pack does
    not say ``undeclared_notice: false``."""
    lib = _registry()
    return lib.undeclared_notice_kinds(_registry_doc())


UNSET_NOTICE_SUFFIX = "ThresholdNotConfigured"


def alert_prefix_table() -> dict[str, str]:
    """pack → the prefix every alert of that pack carries: the pack catalog's
    ``alert_prefix`` (rule-packs/pack-catalog.yaml). Alertnames are unique
    across rule packs (check_vmalert_coverage), so the unconfigured-threshold
    alert is <prefix>ThresholdNotConfigured (#1200 D-A A3).
    check_threshold_registry.py --ci requires a prefix on every pack with an
    unset-notice key; tests/rulepacks/test_exporter_presence.py holds each
    prefix to the pack's own alerts."""
    catalog = _lib_pack_catalog.load_pack_catalog(_CATALOG_FILE)
    return {name: entry["alert_prefix"] for name, entry in catalog["packs"].items()
            if entry["alert_prefix"] is not None}


def unset_notice_alert(pack: str) -> str:
    """The unconfigured-threshold alert's name in *pack*."""
    prefixes = alert_prefix_table()
    if pack not in prefixes:
        raise ValueError(f"pack {pack!r} reads unset-notice keys but has no alert_prefix "
                         "(rule-packs/pack-catalog.yaml packs.<pack>.alert_prefix)")
    return prefixes[pack] + UNSET_NOTICE_SUFFIX


#: How far back TenantExporterUndeclared looks for a database exporter: an
#: undeclared tenant whose exporters all went down stays named for this long
#: (a gone exporter is not a fixed declaration), then the alert resolves.
#: 1h is the longest range the rule-pack CI policy allows
#: (.github/custom-rule-policy.yaml max_range_duration; only a GENERATED pack
#: may be granted more).
UNDECLARED_LOOKBACK = "1h"

LIVENESS_PACK = Path(RULE_PACKS.directory) / RULE_PACKS.file_name("liveness")
PLATFORM_PACK = Path(RULE_PACKS.directory) / RULE_PACKS.file_name("platform")

_PAD = "  "


#: The matcher of a presence series that carries no cluster.
UNLABELLED_SELECTOR = f'{CLUSTER_LABEL}=""'


def selector(metric: str, unlabelled: bool = False, lookback: "str | None" = None) -> str:
    """The read of presence series *metric*: a table entry is a bare name or a
    selector with its own matchers (query-exporter's built-ins are told apart
    by their `query` label). It is the read of every tenant exporter's series
    (``_lib_tenant_read.read``), so a kind counts as present exactly where its
    pack can judge it; a series only the scrape can name a tenant for
    (blackbox) counts under the tenant-exporters job alone. *unlabelled*: only
    the series that carry no ``da_cluster``. *lookback*: answered within it,
    not just now."""
    def wrap(one: str) -> str:
        return one if lookback is None else f"max_over_time({one}[{lookback}])"

    def add(matcher: str) -> str:
        return f"{metric[:-1]}, {matcher}}}" if metric.endswith("}") else f"{metric}{{{matcher}}}"

    if not is_exporter_series(metric.split("{")[0]):
        return wrap(add(_lib_tenant_read.JOB_MATCHER + (f", {UNLABELLED_SELECTOR}" if unlabelled else "")))
    return _lib_tenant_read.read(add(UNLABELLED_SELECTOR) if unlabelled else metric, wrap)


def _indent(text: str, depth: int) -> str:
    return "\n".join(_PAD * depth + line for line in text.split("\n"))


def presence_over_time_expr() -> str:
    """Every exporter that answered within UNDECLARED_LOOKBACK, over the kinds
    TenantExporterUndeclared names (:func:`undeclared_kinds`): one row per
    (tenant, da_cluster) and kind, the kind as ``pack``. That alert's rows ARE
    the presence, so the kind has to be written onto them.

    ⛔ Aggregated to exactly the labels the alert joins on: an exporter
    serving two series that differ only in a `pack` label of its own would
    otherwise become two equal label sets here, and Prometheus would fail the
    rule for every tenant (#5140). `by (…)`, not `without (pack)`: every other
    label an exporter serves (`instance`, `area`, `id`, …) costs a row and a
    label set per evaluation, and no join reads one."""
    table = presence_table()
    terms = []
    for kind in undeclared_kinds():
        inner = " or ".join(selector(m, lookback=UNDECLARED_LOOKBACK) for m in table[kind])
        terms.append(f'label_replace(group by(tenant, {CLUSTER_LABEL}) ({inner}), "{KIND_LABEL}", "{kind}", "", "")')
    return "\nor ".join(terms)


def pack_presence(pack: str) -> tuple[str, ...]:
    """The presence selector(s) of *pack*'s exporter; () when it has none."""
    return presence_table().get(pack, ())


def unset_notice_packs() -> list[str]:
    """The packs that read a threshold key the platform ships no value for —
    each carries <prefix>ThresholdNotConfigured (#1200 D-A A3). Derived from the
    threshold registry, never listed here."""
    lib = _registry()
    return sorted(set(lib.unset_notice_keys(_registry_doc()).values()))


def unset_notice_expr(pack: str) -> str:
    """<prefix>ThresholdNotConfigured's expr for *pack*: every user_threshold_unset
    series of the pack for a tenant whose exporter of that kind is answering
    under the tenant-exporters job, outside maintenance. The exporter's own
    `instance` / `pod` are aggregated away first (as tenant_expected_exporter
    is): with two replicas each key would otherwise fire twice, and a rollout
    would restart the alert's `for:` with the new pod's series."""
    metrics = pack_presence(pack)
    if not metrics:
        raise ValueError(f"pack {pack!r} reads unset-notice keys but has no presence metric "
                         "(threshold-registry.yaml packs.<pack>.presence)")
    inner = " or ".join(selector(m) for m in metrics)
    return "\n".join([
        "(",
        f'  max without(instance, pod) (user_threshold_unset{{pack="{pack}"}})',
        "  and on(tenant)",
        f"  ({inner})",
        ")",
        "unless on(tenant)",
        '(user_state_filter{filter="maintenance"} == 1)',
    ])


def _expected_rows(matchers: str, per_cluster: bool) -> str:
    """The declared rows *matchers* selects, one per thing they are judged by."""
    if not per_cluster:
        return f'max without(instance, pod) (tenant_expected_exporter{{{EXPECTED_CLUSTER_LABEL}="", {matchers}}})'
    declared = f'tenant_expected_exporter{{{EXPECTED_CLUSTER_LABEL}!="", {matchers}}}'
    return (f"label_replace(label_replace(max by(tenant, {KIND_LABEL}, {EXPECTED_CLUSTER_LABEL}) ({declared}), "
            f'"{CLUSTER_LABEL}", "$1", "{EXPECTED_CLUSTER_LABEL}", "(.+)"), '
            f'"{EXPECTED_CLUSTER_LABEL}", "", "", "")')


def absent_expr() -> str:
    """TenantExporterAbsent: every declared expectation nothing answers for.

    Kind by kind: each kind's declared rows are matched against that
    kind's own metric, on the tenant, and the results ``or``-ed (they differ
    in ``pack``, so ``or`` keeps them all). Nothing is aggregated or relabelled
    on the presence side: ``unless`` reads only the labels it joins on, so what
    else an exporter serves (``instance``, a ``pack`` of its own) is ignored.
    Merging every kind's presence into one table first and matching that gives
    the same rows for about twice the evaluation time
    (test_exporter_presence_equivalence.py holds the two equal).

    Two branches, ``or``-ed (their label sets differ, so ``or`` keeps both):

    * per cluster — the rows with ``expected_cluster``, the cluster copied
      into ``da_cluster``; gone when a presence series of the kind carries
      that ``da_cluster``, or when one carries no ``da_cluster`` at all.
    * any cluster — the rows without ``expected_cluster``, labels included
      (``max without(instance, pod)`` keeps whatever else the scrape put on
      the row).

    Each ends with the rows of a kind the table does not have (an exporter
    newer than the rules): nothing can answer for them, so they are absent
    rather than silently unjudged.

    The per-cluster rows are reduced (``max by(tenant, pack, expected_cluster)``)
    before the cluster is copied. The reduction is not optional: the same entry
    federated from two edges arrives as two rows that differ only in the
    ``da_cluster`` each edge stamped, and writing the declared cluster over it
    would leave two series with one label set — an evaluation error, the rule
    silent. ``expected_cluster`` is then dropped: one alert per (tenant, pack,
    cluster) whatever else the rows carry.
    """
    table = presence_table()

    def branch(per_cluster: bool) -> str:
        terms = []
        for kind, metrics in table.items():
            lines = [_expected_rows(f'{KIND_LABEL}="{kind}"', per_cluster)]
            if per_cluster:
                lines += [f"{_PAD}unless on(tenant, {CLUSTER_LABEL}) {selector(m)}" for m in metrics]
                lines += [f"{_PAD}unless on(tenant) {selector(m, unlabelled=True)}" for m in metrics]
            else:
                lines += [f"{_PAD}unless on(tenant) {selector(m)}" for m in metrics]
            terms.append("\n".join(lines))
        terms.append(_expected_rows(f'{KIND_LABEL}!~"{"|".join(table)}"', per_cluster))
        return "\nor\n".join(terms)

    return "\n".join(["(", _indent(branch(True), 1), ")", "or", "(", _indent(branch(False), 1), ")"])


#: Every declared (tenant, pack) once, however many clusters it is declared
#: for, however many exporter replicas serve the row, and whichever Prometheus
#: the row came through: federated from the edges, the same declarations arrive
#: with each edge's ``da_cluster``, and a pair that kept it would be counted —
#: floor and ratio both — once per source instead of once in the fleet.
DECLARED_PAIRS = (f"max without (instance, pod, {EXPECTED_CLUSTER_LABEL}, {CLUSTER_LABEL}) "
                  "(tenant_expected_exporter)")


#: Which kinds of exporter each tenant has reporting, per cluster
#: (rule-pack-platform.yaml, the rule before MassExporterOutage in its group).
REPORTING_RECORD = "tenant:exporter_reporting:info"


def reporting_expr() -> str:
    """REPORTING_RECORD: one row per (tenant, da_cluster, kind) an exporter of
    that kind answers in now."""
    return "\nor ".join(
        f"label_replace(group by(tenant, {CLUSTER_LABEL}) ({' or '.join(selector(m) for m in metrics)}), "
        f'"{KIND_LABEL}", "{kind}", "", "")' for kind, metrics in presence_table().items())


def absent_pairs_expr() -> str:
    """The declared (tenant, pack) pairs TenantExporterAbsent has ANY row for
    — one row per pair, with the labels of :data:`DECLARED_PAIRS`, so the
    count of them divides by the count of those. Read from REPORTING_RECORD:
    the alert needs these pairs twice, and every kind's read written out twice
    is longer than the query VictoriaMetrics accepts (16384 bytes)."""
    declared = f'tenant_expected_exporter{{{EXPECTED_CLUSTER_LABEL}!=""}}'
    return "\n".join([
        DECLARED_PAIRS,
        f"and on(tenant, {KIND_LABEL}) (",
        f"  label_replace(max without(instance, pod, {CLUSTER_LABEL}) ({declared}), "
        f'"{CLUSTER_LABEL}", "$1", "{EXPECTED_CLUSTER_LABEL}", "(.+)")',
        f"    unless on(tenant, {KIND_LABEL}, {CLUSTER_LABEL}) {REPORTING_RECORD}",
        f"    unless on(tenant, {KIND_LABEL}) {REPORTING_RECORD}{{{UNLABELLED_SELECTOR}}}",
        "  or",
        f'  max without(instance, pod) (tenant_expected_exporter{{{EXPECTED_CLUSTER_LABEL}=""}})',
        f"    unless on(tenant, {KIND_LABEL}) {REPORTING_RECORD}",
        ")",
    ])


def undeclared_expr() -> str:
    """TenantExporterUndeclared: per (tenant, pack, cluster), an exporter that
    answered and that no entry covers.

    Per (tenant, pack) (#3771 review): a tenant declaring [mariadb] while it
    also runs a redis exporter is named for redis. And per cluster (ADR-401,
    #4097): the left side is a row for each ``da_cluster`` the exporter
    answers in. Such a row is covered by

    * the kind written alone — ``unless on(tenant, pack)``;
    * the kind for that cluster — ``unless on(tenant, pack, da_cluster)``
      against the declared rows with their cluster copied into
      ``da_cluster``;
    * for a row with NO ``da_cluster`` (a Prometheus that scraped the
      exporter itself cannot say which cluster it is), the kind for any
      cluster: the same ``unless``, whose right side also carries each
      declared (tenant, pack) with no ``da_cluster`` — the label a left row
      without one matches on.

    So `mariadb@east` with a mariadb exporter answering in west names west:
    nothing pages if it stops. The guard joins on tenant: threshold-exporter
    down (no tenant_metadata_info at all) and a de-provisioned tenant (its
    config gone, the lookback's memory of its exporter not yet) both stay
    silent.
    """
    declared = f'tenant_expected_exporter{{{EXPECTED_CLUSTER_LABEL}!=""}}'
    return "\n".join([
        f"group by(tenant, {CLUSTER_LABEL}, {KIND_LABEL}) (",
        _indent(presence_over_time_expr(), 1),
        ")",
        f'unless on(tenant, {KIND_LABEL}) tenant_expected_exporter{{{EXPECTED_CLUSTER_LABEL}=""}}',
        f"unless on(tenant, {KIND_LABEL}, {CLUSTER_LABEL}) (",
        f"  label_replace(group by(tenant, {KIND_LABEL}, {EXPECTED_CLUSTER_LABEL}) ({declared}),",
        f'    "{CLUSTER_LABEL}", "$1", "{EXPECTED_CLUSTER_LABEL}", "(.+)")',
        f"  or group by(tenant, {KIND_LABEL}) ({declared})",
        ")",
        "and on(tenant) tenant_metadata_info",
        "unless on(tenant)",
        '(user_state_filter{filter="maintenance"} == 1)',
    ])


def mass_outage_expr() -> str:
    """MassExporterOutage: more than 5 tenants and over 10% of the declared
    (tenant, pack) pairs absent, while the job itself is there.

    The floor counts TENANTS (#3771 review): one tenant declaring seven kinds,
    all down, is seven pairs but no shared failure. The ratio counts PAIRS on
    both sides (#4097): a pair declared for three clusters is three rows of
    tenant_expected_exporter and up to three of TenantExporterAbsent — counted
    as rows, one such tenant would weigh three times in the numerator, the
    denominator, or both. Both are FLEET-WIDE: the pairs drop the `da_cluster`
    of the Prometheus the declaration came through (:data:`DECLARED_PAIRS`),
    so the same absent set gives one alert, with no `da_cluster`, however the
    declarations are split across sources. `count without` throughout — a `by (tenant)` would
    read to the platform-alert guard (_grar_validate) as an alert carrying a
    tenant label.
    """
    absent = absent_pairs_expr()
    return "\n".join([
        "(",
        f"  count without (tenant) (count without ({KIND_LABEL}) (",
        _indent(absent, 2),
        "  )) > 5",
        "  and",
        "  (",
        f"    count without (tenant, {KIND_LABEL}) (",
        _indent(absent, 3),
        "    )",
        "    /",
        f"    count without (tenant, {KIND_LABEL}) ({DECLARED_PAIRS})",
        "  ) > 0.1",
        ")",
        'unless on() (absent(up{job="tenant-exporters"}) '
        f"unless on() {_lib_metric_sources.TENANT_TARGET_UP_RECORD})",
    ])


#: Which targets (namespace, job, instance) of each cluster are a tenant exporter
#: whose scrape names no tenant (rule-pack-liveness.yaml).
EXPORTER_JOB_RECORD = "namespace_job:tenant_exporter:info"


def exporter_job_expr() -> str:
    """EXPORTER_JOB_RECORD: the targets whose scrape names no tenant and that
    are an exporter. `up` is the same for an exporter and for any other
    application, and one job may scrape both (``kubernetes-pods``); what tells
    them apart is that a presence series came from the target. The row stays
    while the target is scraped: an exporter that is down serves no presence
    series, and it is the one to judge. A target that never answered is not
    known to be an exporter: a declared tenant without another one is
    TenantExporterAbsent's.

    A kind TenantExporterUndeclared does not name (:func:`undeclared_kinds`:
    an application that happens to serve ``jvm_*``) is one where the tenant
    declares it."""
    named = undeclared_kinds()
    series = []
    for kind, metrics in presence_table().items():
        read = [_lib_tenant_read.unnamed_selector(m) for m in metrics if is_exporter_series(m.split("{")[0])]
        if kind not in named:
            read = [f"{m} and on(namespace) ({_lib_tenant_read.NAMESPACE_RECORD} "
                    f'and on(tenant) tenant_expected_exporter{{{KIND_LABEL}="{kind}"}})' for m in read]
        series += read
    return "\n".join([
        "group by(namespace, job, instance, da_cluster) (",
        _indent("\nor ".join(series), 1),
        ")",
        "or",
        f'({EXPORTER_JOB_RECORD} and on(namespace, job, instance, da_cluster) up{{tenant=""}})',
    ])


def alert_exprs() -> dict[tuple[Path, str], str]:
    """(pack, the alert's name — or the one record's) → its whole ``expr`` (no trailing newline)."""
    notices = {(Path(RULE_PACKS.directory) / RULE_PACKS.file_name(p), unset_notice_alert(p)):
               unset_notice_expr(p) for p in unset_notice_packs()}
    return {
        **notices,
        (LIVENESS_PACK, EXPORTER_JOB_RECORD): exporter_job_expr(),
        (LIVENESS_PACK, "TenantExporterAbsent"): absent_expr(),
        (LIVENESS_PACK, "TenantExporterUndeclared"): undeclared_expr(),
        (PLATFORM_PACK, REPORTING_RECORD): reporting_expr(),
        (PLATFORM_PACK, "MassExporterOutage"): mass_outage_expr(),
    }


def _expr_span(text: str, alert: str) -> tuple[int, int, str]:
    """(start, stop, indent) of the ``expr: |`` block scalar body of *alert*
    (an alert or a record); ValueError when the rule or a block-scalar expr is not there."""
    lines = text.split("\n")
    offsets, pos = [], 0
    for line in lines:
        offsets.append(pos)
        pos += len(line) + 1
    heads = [i for i, line in enumerate(lines) if line.strip() in (f"- alert: {alert}", f"- record: {alert}")]
    if len(heads) != 1:
        raise ValueError(f"rule {alert}: found {len(heads)} times, want 1")
    i = heads[0] + 1
    key_indent = len(lines[heads[0]]) - len(lines[heads[0]].lstrip()) + 2
    if lines[i].strip() != "expr: |" or len(lines[i]) - len(lines[i].lstrip()) != key_indent:
        raise ValueError(f"rule {alert}: the line after it is not `expr: |`")
    j = i + 1
    while j < len(lines) and (lines[j].strip() == "" or
                              len(lines[j]) - len(lines[j].lstrip()) > key_indent):
        j += 1
    return offsets[i + 1], offsets[j], " " * (key_indent + 2)


def rewrite(text: str, alert: str, expr: str) -> str:
    """*text* with *alert*'s expr body replaced by *expr*."""
    start, stop, pad = _expr_span(text, alert)
    body = "".join(pad + line + "\n" for line in expr.split("\n"))
    return text[:start] + body + text[stop:]


@exit_on_output_write_error
def main(argv: list[str] | None = None) -> int:
    zh = detect_cli_lang() == "zh"
    parser = _lib_exitcodes.ToolArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true",
                        help=("依 registry 的 presence 改寫各告警的 expr" if zh
                              else "rewrite the alerts' expr from the registry's presence table"))
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[2]),
                        help=("repo 根目錄：改寫它的規則包、讀它的 threshold registry（預設：本工作樹）" if zh
                              else "repository root whose rule packs are rewritten and whose "
                                   "threshold registry is read (default: this tree's)"))
    args = parser.parse_args(argv)
    stale = []
    texts: dict[Path, str] = {}
    originals: dict[Path, str] = {}
    try:
        with registry_of(args.root):
            exprs = alert_exprs()
        for (pack, alert), expr in exprs.items():
            path = Path(args.root) / pack
            text = texts.get(path)
            if text is None:
                # A FIFO would block the read (#3981); check mode is read-only,
                # so the stdin-tolerant test, not the artifact's.
                if is_special_file(path):
                    raise ValueError(f"{path}: not a regular file")
                text = originals[path] = path.read_text(encoding="utf-8")
            new = rewrite(text, alert, expr)
            if new != text:
                stale.append(f"{pack}: {alert}")
            texts[path] = new
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if not stale:
        print("exporter-presence expressions up to date")
        return 0
    if not args.write:
        for item in stale:
            print(f"{item}: expr is stale; run with --write", file=sys.stderr)
        return 1
    # #3981: only the packs that change, every one judged before the first
    # is written; a bad `--root` fails on the read above, before this. No
    # `flag=`: the write gate reads a `_`-prefixed module's writers as a
    # library's, forwarding a caller's flag. #4250: judged writable too, so
    # a read-only last pack no longer leaves the earlier ones rewritten.
    write_repo_artifacts([(path, text) for path, text in texts.items()
                          if text != originals[path]])
    for item in stale:
        print(f"{item}: expr rewritten")
    return 0


if __name__ == "__main__":
    _lib_exitcodes.run(main)
