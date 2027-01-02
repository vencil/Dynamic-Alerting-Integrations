#!/usr/bin/env python3
"""Split Rule Packs into edge (Part 1) and central (Parts 2+3) YAML files.

Federation Scenario B: Edge clusters run Part 1 (raw metric normalization),
central cluster runs Parts 2+3 (threshold comparison + alerting).

Usage:
    generate_rule_pack_split.py --rule-packs-dir rule-packs/ --output-dir split-output/
    generate_rule_pack_split.py --output-dir split-output/ --operator --namespace monitoring
    generate_rule_pack_split.py --rule-packs-dir rule-packs/ --gitops --dry-run
    generate_rule_pack_split.py --rule-packs-dir rule-packs/ --json > report.json

Output structure:
    split-output/
      ├── edge-rules/
      │   └── rule-pack-*.yaml (Groups: *-normalization only)
      ├── central-rules/
      │   └── rule-pack-*.yaml (Groups: *-threshold-normalization + *-alerts)
      └── validation-report.json

Exit codes:
    0  Success
    1  Validation failure (metric mismatch)
    2  Error (file I/O, YAML parse)
"""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

try:
    import yaml
except ImportError:
    yaml = None

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))

# `try_utf8_stdout`: on a legacy Windows cp950/cp936 console, emoji print as
# themselves; without it they degrade to backslash escapes (importing
# _lib_compat already sets errors="backslashreplace", so not a crash) (#489).
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import add_json_arg  # noqa: E402  (--json, one definition)
sys.path.insert(0, _THIS_DIR)
sys.path.insert(0, os.path.join(_THIS_DIR, '..'))
# Standard library only, so the PyYAML-less fallback below keeps it (#3415).
from _lib_label import safe_label  # noqa: E402
import _lib_input  # noqa: E402  (#3755: what --rule-packs-dir selects; standard library only)
from _lib_validation import output_dir_type  # noqa: E402  (#3107; standard library only)

# #3981: the writers come from `_lib_output`, which loads with the standard
# library only (pinned by
# `test_the_output_entries_need_neither_pyyaml_nor_lib_constants`). So the
# no-PyYAML run has them too: an unusable `--output-dir` is rc 2 and one line
# naming the flag there as well, and there is no unwrapped fallback left.
from _lib_output import (  # noqa: E402
    ensure_dir_or_die, exit_on_output_write_error, open_operator_output,
    write_operator_output_or_die,
)

# Standard library only (`_lib_i18n` imports no other `_lib_*`), so the
# PyYAML-less run speaks DA_LANG too. It used to come through the shared-lib
# facade (retired by #5021), which needs PyYAML: without it every message fell
# back to English.
from _lib_i18n import detect_cli_lang, i18n_text as t  # noqa: E402

from _lib_exitcodes import (  # noqa: E402
    EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR, die_caller_error, partial_answer)
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
import _lib_consumer_read  # noqa: E402  (#3206: rule packs as Prometheus reads them)
import _registry_lib  # noqa: E402  (#4270: the exporter kinds' metric prefixes)
import _lib_tenant_read  # noqa: E402  (the record a read of an exporter's series joins)
import _lib_metric_sources  # noqa: E402  (#4219: the series Prometheus manufactures)


def _safe_write(path: str, content: str):
    """Write one split rule file through the operator entry.

    #1641: every path written here descends from ``--output-dir``; an
    unusable path is rc=2 + one line naming that flag, not a traceback at
    rc=1 (which reads as "edge/central metric mismatch"). #3107: opened by
    the kernel, ``0o600``.
    """
    write_operator_output_or_die(path, content, flag="--output-dir")


def _safe_mkdir(path: Path):
    """``mkdir -p``; same error shape as :func:`_safe_write`. It runs before
    any rule pack is parsed, so the no-PyYAML run reaches it too (#3981)."""
    ensure_dir_or_die(path, flag="--output-dir")


# ─ Metric extraction from PromQL expressions ────────────────────────────


def metrics_read(exprs: List[str]) -> Set[str]:
    """Every metric the expressions read, off Prometheus' parse tree
    (``_lib_consumer_read.promql_metric_names``, #4219) — never off the text:
    a name scan misses ``ALERTS`` and a metric before a comma, and takes a
    keyword or a label for a metric. An expression the parser refuses raises
    its ``InputRefused``."""
    out: Set[str] = set()
    for names in _lib_consumer_read.promql_metric_names(list(exprs), raise_refused=True):
        out.update(names)
    return out


def extract_recording_outputs(rules: List[Dict[str, Any]]) -> Set[str]:
    """Extract all recording rule output metric names (record: field)."""
    outputs = set()
    for rule in rules:
        if "record" in rule:
            outputs.add(rule["record"])
    return outputs


# ─ Validation ───────────────────────────────────────────────────────────


# Metrics a CENTRAL rule may legitimately read that are NOT produced by the
# edge→central recording pipeline (defect ii — the validator used to compare
# central inputs against edge recording outputs ONLY, flagging every
# self-produced / federated-external input).
#
# ⚠ FEDERATION-ALIGNED SCOPE (ADR-401 pull-aggregate). The federation match[]
# selector is `{tenant!=""}` (docs/integration/federation-integration.md) — the central
# cluster federates ONLY series that CARRY A TENANT LABEL. That draws the decisive
# line for "may a central rule read this raw series":
#   • PER-TENANT exporter raw (one exporter per tenant; the scrape relabel stamps
#     `tenant`) IS tenant-labeled → federated → legal on central. This covers the
#     DB liveness / topology family every pack's *Down / *ExporterAbsent /
#     *NoPrimary alert depends on: bare `up`, and the db-exporter raws
#     (the exporter kinds' `metric_prefixes` in the threshold registry) —
#     INCLUDING each family's own liveness gauge (`mysql_up`, `pg_up`, …), which
#     is admitted by its family prefix like every other raw of that family, NOT
#     by its name ending in `_up` (TRK-353; see _is_external_pipeline_input).
#   • CLUSTER-LEVEL kube-state-metrics / kubelet raw (`kube_*` / `kubelet_*`) is
#     NAMESPACE-labeled, NOT tenant-labeled (pack evidence: recordings keep the
#     declared tenants' namespaces and do `label_replace(...,"tenant","$1",
#     "namespace",...)` to DERIVE tenant) → NOT federated → absent on central. A
#     central rule reading it is a genuine federation topology bug, so `kube_` /
#     `kubelet_` are the ONLY raw families NOT excused here (audited ledger:
#     KNOWN_CENTRAL_RAW_EXEMPTIONS — empty since the #1168 sentinel fix).
#
# External inputs recognised:
#   1. Platform-synthesised config — threshold-exporter / conf.d injection
#      (ADR-105), never a rule-pack recording: every tenant-labelled family
#      threshold-exporter serves (user_threshold, tenant_metadata_info,
#      da_config_event, da_partition_owner, … — read off its source, below).
#   2. Bare `up` — the scrape-synthesised per-target liveness series (tenant-labeled
#      by the tenant-exporter job's relabel; it carries no family prefix to match).
#   3. Per-tenant db-exporter raw families (tenant-labeled, federated), each
#      family's own `<family>_up` liveness gauge included via its prefix.
#
# NARROW BY CONSTRUCTION — a recording-namespace metric (contains ':') is NEVER
# external: it must be pipeline-produced, so a dropped recording group is still
# caught (defect iii guard). A bare reference matching none of these (a typo
# `missing_metric`, OR namespace-only kube_*/kubelet_* on central) is reported.
#
# Input 1 is READ OFF threshold-exporter's Go source (#4533), not listed: a
# series it serves (`_lib_metric_sources.declared_family`, the generated
# metric_labels.json that `generate_metric_labels.py --check` keeps equal to
# the Go) whose labels name `tenant` or are built at run time
# (`tenant_presence` is None). A hand list here (four names plus a `user_`
# prefix) had to be extended by every PR adding such a family, and the
# prefix excused any `user_*` name, a typo included.
def _is_platform_config_metric(metric: str) -> bool:
    """True if threshold-exporter serves *metric* with a `tenant` label
    (federated, so a central rule may read it)."""
    return (_lib_metric_sources.declared_family(
                _lib_metric_sources.THRESHOLD_EXPORTER_CHART, metric) is not None
            and _lib_metric_sources.tenant_presence(metric) is None)


def served_with_tenant() -> List[str]:
    """Every family ``_is_platform_config_metric`` holds for."""
    families = _lib_metric_sources.declared_labels()[_lib_metric_sources.THRESHOLD_EXPORTER_CHART]
    return sorted(f for f in families if _is_platform_config_metric(f))


# Per-tenant exporter families (tenant-labeled → federated → legal on central).
# Deliberately EXCLUDES kube_/kubelet_ (namespace-labeled → not federated): the
# kubernetes pack has no `presence:`, so it is no exporter kind. A new per-tenant
# exporter declares its `metric_prefixes` in the registry; a new kube_/kubelet_
# on central is a bug caught by KNOWN_CENTRAL_RAW_EXEMPTIONS.
# Read from the registry's `metric_prefixes` of every exporter kind (#4270):
# a hand copy here wrote ClickHouse as `clickhouse_`, which no ClickHouse
# metric is named.
_FEDERATED_EXPORTER_PREFIXES = _registry_lib.tenant_exporter_prefixes()


# query-exporter's built-in metrics (#3833): served by every query-exporter a
# tenant runs (rule-packs/exporters/*.yaml), tenant-labelled by the same scrape.
# Named one by one, not by a `query_` prefix: the family is the exporter, and
# the packs tell its instances apart by the `query` label.
_QUERY_EXPORTER_BUILTINS = frozenset({
    "query_interval", "query_timestamp",
    "query_latency_bucket", "query_latency_count", "query_latency_sum",
    "queries_total", "database_errors_total",
})


def is_federated_exporter_metric(metric: str) -> bool:
    """True if *metric* belongs to a per-tenant exporter family.

    The ONE provenance predicate for the tenant-exporter face, imported by
    check_scrape_reachability so the two tools cannot drift apart. Before
    TRK-353 / #1250 the prefix tuple was shared but each tool carried its OWN
    `*_up` suffix shortcut on top of it — so the shared half looked like an SSOT
    while the duplicated half diverged exactly where it mattered.
    """
    return (metric.startswith(_FEDERATED_EXPORTER_PREFIXES)
            or metric in _QUERY_EXPORTER_BUILTINS)


def _is_external_pipeline_input(metric: str) -> bool:
    """True if *metric* is a federated external input a central rule may read.

    Federation-aligned (ADR-401, match[]=`{tenant!=""}`): recording-namespace
    (excused elsewhere as pipeline-produced), platform-injected config, bare `up`
    scrape liveness, and per-tenant db-exporter raw — each family's own `*_up`
    gauge included, admitted by its family prefix. All tenant-labeled and
    federated. Namespace-labeled kube_*/kubelet_* is NOT federated → NOT
    external here.

    ⛔ PROVENANCE IS DECIDED BY FAMILY, NEVER BY NAME SHAPE (TRK-353 / #1250).
    A `metric.endswith("_up")` shortcut used to sit above the family clauses,
    here and in check_scrape_reachability. It bought nothing — every exporter
    liveness gauge consumed by rule-packs/ already matches
    _FEDERATED_EXPORTER_PREFIXES — while silently excusing PLATFORM gauges that
    merely end in `_up` (`federation_revocation_channel_up`: a zero-label gauge
    from the federation-reconciler Deployment, not a tenant exporter). Do not
    re-add a suffix rule; register the family prefix above instead.

    FORWARD NOTE: this tool's input face is rule-packs/ only, so no platform
    gauge reaches this predicate today. If the platform rule tree ever enters it
    (a direction #1203 part 2 is weighing), the reconciler/gateway gauges will
    be reported as dangling central references — they are platform-local-on-
    central, a provenance category this validator does not model. Give them that
    category; do NOT excuse them by name shape again.
    """
    if metric == _lib_tenant_read.NAMESPACE_RECORD:
        # The liveness pack's, recorded on the edge. A central read of an
        # exporter's series names it only for the series without a tenant,
        # and none of those is federated.
        return True
    if ":" in metric:
        return False
    if metric in _lib_metric_sources.MANUFACTURED:
        # `up` and the alert series: Prometheus writes them on central itself
        return True
    if _is_platform_config_metric(metric):
        return True
    if is_federated_exporter_metric(metric):
        return True
    return False


# ─ Known central-side raw-KSM references (pack topology-bug ledger) ────────────
#
# Central ALERT rules that read a raw CLUSTER-LEVEL kube-state-metrics / kubelet
# series directly. Those series are namespace-labeled (not tenant-labeled), so
# federation's `match[]={tenant!=""}` does NOT pull them → they are absent on the
# central cluster → the alert is permanently inert there. This is a PACK-AUTHORING
# topology bug (the pack must add an EDGE normalisation recording that derives a
# tenant-labeled `tenant:*`/`:core` signal and federate THAT, as the container /
# node-health / ha-replicas groups already do). A listed entry prints a fail-loud
# WARN without failing the run; a NEW (unlisted) kube_/kubelet_-on-central makes
# the tool exit 1 (audited ledger, NOT a blanket escape hatch).
#
# Scope note: per-tenant exporter raw (db liveness/topology: `up`, mysql_global_*,
# kafka_brokers, mongodb_rs_members_state, rabbitmq_identity_info, …)
# IS tenant-labeled → federated → legal on central (see _FEDERATED_EXPORTER_*),
# so those *Down/*ExporterAbsent/*NoPrimary alerts are NOT topology bugs.
#
# EMPTY since #1168: the 2 grandfathered KSM sentinels
# (VersionAwareThresholdInert / CustomRecipeDiskInert) got edge normalisation
# recordings (tenant:kube_pod_info:count / tenant:kube_pod_labels:count /
# tenant:kube_pods_running:count / tenant:kubelet_volume_stats:count) and their
# alerts now read only federated recordings. Keep the mechanism: any future
# raw-on-central lands here ONLY with an issue-tracked justification.
#   file → { raw_metric: "alert + why it reads raw" }
KNOWN_CENTRAL_RAW_EXEMPTIONS: Dict[str, Dict[str, str]] = {}


# ─ Inputs the EDGE needs from central ──────────────────────────────────────
#
# The other direction of the same contract. An edge recording that reads a
# series threshold-exporter serves (it runs on central only, ADR-401) gets
# nothing on the edge unless the edge federates that series FROM central. The
# kubernetes pack's tenant scope is one case: its edge recordings keep
# only the namespaces of the tenants declared in conf.d, read off
# `tenant_metadata_info` (rule-pack-kubernetes.yaml,
# kubernetes-tenant-scope-normalization). An edge without it evaluates every
# scoped recording against an empty set and stays silent, so the split names
# these inputs per file (report `validation.edge_central_inputs`, a NOTE line
# in the text output) for the operator to add to the edge's federation job
# (docs/integration/federation-integration.md). Read off the same parse
# tree and the same "threshold-exporter serves it" predicate as the central
# check above, so a new pack reading such a series on the edge is listed
# without editing this file.
def edge_central_inputs(edge_groups: List[Dict[str, Any]]) -> List[str]:
    """The series threshold-exporter serves that the edge rules of one pack
    read: the edge must federate them from central."""
    exprs = [str(r.get("expr", "")) for g in edge_groups for r in g.get("rules", [])]
    return sorted(m for m in metrics_read(exprs) if _is_platform_config_metric(m))


def validate_central_references_edge(
    edge_outputs: Set[str],
    central_inputs: Set[str],
    filename: str,
    central_outputs: Optional[Set[str]] = None,
) -> Tuple[bool, List[str]]:
    """Check that every federated metric a central rule reads is produced upstream.

    A central input is a genuine dangling reference iff it is NONE of:
    (a) produced by an edge recording rule (``edge_outputs``);
    (b) produced by a central recording rule in the SAME bundle
        (``central_outputs`` — e.g. ``tenant_version:alert_threshold:*`` recorded
        by the ``-threshold-normalization`` group and consumed by that bundle's
        own ``-alerts`` group; defect ii-a);
    (c) a recognised external pipeline input — raw exporter / liveness /
        platform-injected config (defect ii-b; see _is_external_pipeline_input).

    Returns:
        (is_valid, missing_metrics)
    """
    available = set(edge_outputs)
    if central_outputs:
        available |= set(central_outputs)
    missing = sorted(
        m for m in central_inputs
        if m not in available and not _is_external_pipeline_input(m)
    )
    return (not missing), missing


# ─ Rule Pack Splitting ──────────────────────────────────────────────────


_CENTRAL_SUFFIXES = ("-threshold-normalization", "-alerts")
_EDGE_SUFFIX = "-normalization"


def _group_follows_suffix(name: str) -> bool:
    """True if *name* follows the -normalization / -threshold-normalization /
    -alerts naming convention (so it routes as a whole group by suffix).

    Non-suffix groups route per-rule by data-locality instead (see
    split_rule_pack) — used to drive the fail-loud routing WARN.
    """
    return name.endswith(_CENTRAL_SUFFIXES) or name.endswith(_EDGE_SUFFIX)


#: The compiler's record of which clusters have a sample of an `absence`
#: custom alert's metric (custom_alert_compile.go absencePresent).
_ABSENCE_PRESENT = "custom:present:"
_ABSENCE_CORE_PREFIX = "custom:absence__"

#: The compiler's record of each (recipe_id, severity) it wrote a rule for. It
#: reads no series; central's CustomAlertRulesNotLoaded reads it, and without a
#: `tenant` label the `{tenant!=""}` federation never brings an edge's copy.
_COMPILED_INFO = "custom_recipe_info"


def absence_judgement(groups: List[Dict[str, Any]]) -> Set[str]:
    """The recordings that judge an ``absence`` custom alert: its threshold and
    its cores. They run on central.

    "Present in any of the tenant's clusters" (ADR-401) is answered only where
    every cluster's ``custom:present:<id>`` arrives. On an edge each cluster the
    tenant does not run in would read as "gone" and fire."""
    names = extract_recording_outputs([r for g in groups for r in g.get("rules", [])])
    ids = {n[len(_ABSENCE_PRESENT):] for n in names if n.startswith(_ABSENCE_PRESENT)}
    return {n for n in names for i in ids
            if n == f"custom:threshold:{i}" or n.startswith(f"custom:{i}:")}


def absence_judged_per_edge(edge_groups: List[Dict[str, Any]]) -> List[str]:
    """Absence cores left on the edge: a pack compiled before the compiler
    recorded ``custom:present:<id>``."""
    return sorted(n for n in extract_recording_outputs(
        [r for g in edge_groups for r in g.get("rules", [])])
        if n.startswith(_ABSENCE_CORE_PREFIX))


def compiled_info_without_severity(central_groups: List[Dict[str, Any]]) -> bool:
    """Whether central gets a ``custom_recipe_info`` with no ``severity``: a pack
    compiled before the compiler recorded it, every shape of which central's
    CustomAlertRulesNotLoaded reads as not loaded."""
    return any(r.get("record") == _COMPILED_INFO and not (r.get("labels") or {}).get("severity")
               for g in central_groups for r in g.get("rules", []))


def split_rule_pack(groups: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Split groups into edge (Part 1) and central (Parts 2+3).

    Data-locality rule (ADR-401): every rule runs on the plane where its inputs
    live. edge = recording rules that normalise RAW exporter series; central =
    threshold + alert rules over FEDERATED ``tenant:*`` / ``:core`` / ``up`` /
    injected series.

    - Groups ending ``-threshold-normalization`` / ``-alerts`` → central (whole).
    - Groups ending ``-normalization`` → edge (whole). (Checked first, since
      ``-threshold-normalization`` also ends with ``-normalization``.) Less the
      recordings that judge an absence (``absence_judgement``) → central.
    - Groups following NO suffix convention → routed PER RULE (defect iii): a
      recording rule reads raw exporter series → edge; an alerting rule reads its
      own group's federated ``:core`` recording → central. A MIXED group
      (kubernetes-node-health / -ha-replicas: raw-reading recordings + an alert
      over their ``:core`` output) is thus split across BOTH planes. The compiled
      pack's ``custom_recipe_info`` goes to central, where it is read. Nothing is
      dropped — the old ``# else: skip`` discarded whole groups (state-matching's
      ``tenant:container_waiting_reason:count`` recording, the node-health /
      ha-replicas / sentinel groups, and the ENTIRE liveness + operational packs).
    """
    edge_groups: List[Dict[str, Any]] = []
    central_groups: List[Dict[str, Any]] = []
    judged_on_central = absence_judgement(groups)

    for group in groups:
        name = group.get("name", "")
        rules = group.get("rules", [])
        if name.endswith(_CENTRAL_SUFFIXES):
            central_groups.append(group)
        elif name.endswith(_EDGE_SUFFIX):
            moved = [r for r in rules if r.get("record") in judged_on_central]
            if moved:
                central_groups.append({**group, "rules": moved})
                rules = [r for r in rules if r.get("record") not in judged_on_central]
            if rules or not moved:
                edge_groups.append({**group, "rules": rules})
        else:
            # Non-suffix: per-rule data-locality. Alerts → central; everything
            # else (recording rules; also any malformed rule, so nothing drops)
            # → edge. A mixed group emits a subset-copy on each plane.
            # The compiled pack's info series is read on central (_COMPILED_INFO).
            def on_central(rule: Dict[str, Any]) -> bool:
                return "alert" in rule or rule.get("record") == _COMPILED_INFO
            central_rules = [r for r in rules if on_central(r)]
            edge_rules = [r for r in rules if not on_central(r)]
            if central_rules:
                central_groups.append({**group, "rules": central_rules})
            # ``or not rules``: an EMPTY non-suffix group has nothing to route,
            # but suffix groups preserve empty groups whole — so preserve it on
            # edge (the non-alert default) too, keeping the "nothing dropped"
            # invariant symmetric for a future empty group (CodeRabbit #1171).
            if edge_rules or not rules:
                edge_groups.append({**group, "rules": edge_rules})

    return edge_groups, central_groups


# ─ CRD Output ───────────────────────────────────────────────────────────


def to_prometheus_rule_crd(
    groups: List[Dict[str, Any]],
    filename: str,
    namespace: str = "monitoring",
) -> Dict[str, Any]:
    """Convert groups to PrometheusRule CRD.

    Metadata.name derived from filename (rule-pack-*.yaml → rule-pack-*)
    """
    # Extract base name: rule-pack-clickhouse.yaml → rule-pack-clickhouse
    base_name = Path(filename).stem

    crd = {
        "apiVersion": "monitoring.coreos.com/v1",
        "kind": "PrometheusRule",
        "metadata": {
            "name": base_name,
            "namespace": namespace,
            # #3427: the selector labels from the one definition every
            # PrometheusRule emitter shares (`_lib_consumer_read`).
            "labels": {
                **_lib_consumer_read.PROMETHEUS_RULE_SELECTOR_LABELS,
                "role": "alert-rules",
            },
        },
        "spec": {
            "groups": groups,
        },
    }
    return crd


# ─ YAML I/O with GitOps mode ────────────────────────────────────────────


def load_rule_pack(path: str, rule_file: Any = None) -> Dict[str, Any]:
    """The rule pack at *path* as Prometheus' rule loader reads it (#3206,
    ADR-203 §12: ``da-read prometheus-rules``); *rule_file* is its reading
    from a batch run (``process_rule_packs`` reads every pack in one run),
    read here when not given. A pack the loader refuses, or no da-read, is a
    ``RuntimeError`` naming the pack and the reason — never read another way.

    PyYAML is still required: the split rule files are written with it."""
    if not yaml:
        raise RuntimeError(t(
            "YAML 模組不可用，請安裝 PyYAML",
            "YAML module not available, install PyYAML"
        ))

    try:
        if rule_file is None:
            (rule_file,) = _lib_consumer_read.prometheus_rule_file_results([path])
        return rule_file.documents[0]
    except _lib_consumer_read.ConsumerReadError as e:
        raise RuntimeError(f"{t('載入失敗', 'Failed to load')} {path}: "
                           f"{_lib_consumer_read.error_text(e)}")


def dump_yaml(data: Dict[str, Any], gitops: bool = False) -> str:
    """Dump YAML with gitops determinism (sorted keys, no timestamps)."""
    if not yaml:
        raise RuntimeError("YAML module not available")

    return yaml.dump(
        data,
        default_flow_style=False,
        allow_unicode=True,
        sort_keys=gitops,
        explicit_start=False,
    )


# ─ Main Processing ─────────────────────────────────────────────────────


def process_rule_packs(
    rule_packs_dir: str,
    output_dir: str,
    operator: bool = False,
    namespace: str = "monitoring",
    gitops: bool = False,
    dry_run: bool = False,
    rule_pack_files: "Optional[List[Path]]" = None,
) -> Dict[str, Any]:
    """Process all rule packs in directory.

    *rule_pack_files*: the rule packs ``--rule-packs-dir`` selected
    (``_lib_input.selected``, #3755) — ``main`` judges and lists the
    directory once and hands them here. None (a library caller) reads the
    rule-pack declaration of *rule_packs_dir* itself.

    Returns validation report.
    """
    rule_packs_path = Path(rule_packs_dir)
    output_path = Path(output_dir)
    edge_dir = output_path / "edge-rules"
    central_dir = output_path / "central-rules"

    report = {
        "status": "success",
        "errors": [],
        "warnings": [],
        "processed_files": [],
        "validation": {
            "total_packs": 0,
            "edge_rules": 0,
            "central_rules": 0,
            "metric_mismatches": [],
            # file → series the edge must federate from central (see
            # edge_central_inputs)
            "edge_central_inputs": [],
            # packs this tool leaves out: they stay on central as they are
            "platform_packs": [],
        },
    }

    # The rule packs: the one declaration of which files in a rule-packs
    # directory are rule packs (#3426: rule-pack-*.yaml|yml; an undeclared
    # YAML there is named, never passed over). #1595 D1a: tenant packs only —
    # a declared platform pack (`PLATFORM_PACKS`) watches the platform's own
    # stack, has no edge normalization part, and is not split.
    try:
        if rule_pack_files is None:
            rule_pack_files = _lib_consumer_read.rule_pack_files(rule_packs_path)
        rule_files = []
        for f in rule_pack_files:
            if _lib_consumer_read.is_platform_pack(_lib_consumer_read.RULE_PACKS.member(f)):
                report["validation"]["platform_packs"].append(f.name)
            else:
                rule_files.append(f)
    except _lib_consumer_read.ConsumerReadError as e:
        report["errors"].append(f"rule packs: {_lib_consumer_read.error_text(e)}")
        report["status"] = "error"
        return report
    if not rule_files:
        report["errors"].append(
            t(f"未找到規則包檔案: {rule_packs_dir}", f"No rule pack files found in {rule_packs_dir}")
        )
        report["status"] = "error"
        return report

    # #3755 review: made only once there is something to split — a refusal
    # leaves no output tree behind.
    if not dry_run:
        _safe_mkdir(edge_dir)
        _safe_mkdir(central_dir)

    report["validation"]["total_packs"] = len(rule_files)

    # Every pack in one da-read run (#3206); without da-read every pack fails
    # with the same reason, as without PyYAML.
    try:
        readings = _lib_consumer_read.prometheus_rule_file_results(
            [str(f) for f in rule_files])
    except _lib_consumer_read.ConsumerReadError as e:
        readings = [None] * len(rule_files)
        report["status"] = "error"
        report["errors"].append(f"rule packs: {_lib_consumer_read.error_text(e)}")
        rule_files = []

    for rule_file, reading in zip(rule_files, readings):
        filename = rule_file.name
        try:
            data = load_rule_pack(str(rule_file), reading)
            groups = data.get("groups", [])

            if not groups:
                report["warnings"].append(f"{filename}: no groups found")
                continue

            # Split into edge and central
            edge_groups, central_groups = split_rule_pack(groups)

            # A group without the -normalization / -threshold-normalization /
            # -alerts suffix is routed per rule by data-locality (recordings →
            # edge, alerts → central). Only a group that holds both kinds is
            # worth a line: it is split, so one group name lands on both planes.
            # A single-kind group (the packs' `*-unset-thresholds` alerts) lands
            # whole on one plane and needs no line.
            for group in groups:
                name = group.get("name", "")
                kinds = {"record" if "record" in r else "alert"
                         for r in group.get("rules") or [] if isinstance(r, dict)}
                if not _group_follows_suffix(name) and len(kinds) > 1:
                    report["warnings"].append(
                        f"{filename}: group '{name}' has no "
                        "-normalization/-threshold-normalization/-alerts suffix "
                        "and holds recording and alerting rules → split per rule "
                        "(recordings→edge, alerts→central)"
                    )

            # Validation: extract metrics
            edge_outputs = set()
            central_outputs = set()
            central_inputs = set()

            for group in edge_groups:
                edge_outputs.update(extract_recording_outputs(group.get("rules", [])))

            central_exprs = []
            for group in central_groups:
                rules = group.get("rules", [])
                # Central bundles produce their own recording outputs
                # (tenant_version:alert_threshold:* etc.) consumed by their own
                # alerts — count them as available (defect ii-a).
                central_outputs.update(extract_recording_outputs(rules))
                central_exprs += [str(rule.get("expr", "")) for rule in rules]
            central_inputs.update(metrics_read(central_exprs))

            # Check metric references (defect ii): available = edge ∪ central
            # recording outputs; federated external inputs (up/*_up, injected)
            # excused. Raw exporter series are NOT excused → land in `missing`.
            is_valid, missing = validate_central_references_edge(
                edge_outputs, central_inputs, filename, central_outputs
            )

            # Partition `missing` into (a) grandfathered raw-on-central pack
            # topology bugs — fail-loud WARN, do NOT fail the run; (b) genuine
            # violations (a new/unlisted raw-on-central, or a real dangling
            # reference) — recorded as a mismatch → exit 1.
            exemptions = KNOWN_CENTRAL_RAW_EXEMPTIONS.get(filename, {})
            real_missing = []
            for m in missing:
                if m in exemptions:
                    report["warnings"].append(
                        f"{filename}: KNOWN raw-on-central (federation topology bug, "
                        f"grandfathered): '{m}' — {exemptions[m]}"
                    )
                else:
                    real_missing.append(m)

            is_valid = not real_missing
            if real_missing:
                report["validation"]["metric_mismatches"].append({
                    "file": filename,
                    "missing_in_edge": real_missing,
                })
                report["warnings"].append(
                    f"{filename}: {t('中央規則缺少邊緣輸出', 'central rules reference missing edge outputs')}: {real_missing}"
                )

            old = absence_judged_per_edge(edge_groups)
            if old:
                report["warnings"].append(f"{filename}: " + t(
                    f"{', '.join(old)} 會在每台邊緣各自判定，沒有這個租戶的叢集會誤報缺席；"
                    "請用這一版的 da-tools compile-custom-alerts 重編 pack 後再拆分",
                    f"{', '.join(old)} would be judged on each edge, and a cluster the tenant does "
                    "not run in would fire; recompile the pack with this da-tools "
                    "(compile-custom-alerts) and split again"))
            if compiled_info_without_severity(central_groups):
                report["warnings"].append(f"{filename}: " + t(
                    f"{_COMPILED_INFO} 沒有 severity 標籤，中央的 CustomAlertRulesNotLoaded 會把"
                    "每條自訂告警都報成未載入；請用這一版的 da-tools compile-custom-alerts "
                    "重編 pack 後再拆分",
                    f"{_COMPILED_INFO} has no severity label, so central's CustomAlertRulesNotLoaded "
                    "would report every custom alert as not loaded; recompile the pack with this "
                    "da-tools (compile-custom-alerts) and split again"))

            needs = edge_central_inputs(edge_groups)
            if needs:
                report["validation"]["edge_central_inputs"].append(
                    {"file": filename, "metrics": needs})

            # Write edge rules
            if edge_groups:
                edge_output = {"groups": edge_groups}
                if operator:
                    edge_output = to_prometheus_rule_crd(edge_groups, f"edge-{filename}", namespace)

                edge_yaml = dump_yaml(edge_output, gitops=gitops)
                edge_file = edge_dir / filename if not operator else edge_dir / f"edge-{filename}"

                if not dry_run:
                    _safe_write(str(edge_file), edge_yaml)

                report["validation"]["edge_rules"] += len(edge_groups)

            # Write central rules
            if central_groups:
                central_output = {"groups": central_groups}
                if operator:
                    central_output = to_prometheus_rule_crd(central_groups, f"central-{filename}", namespace)

                central_yaml = dump_yaml(central_output, gitops=gitops)
                central_file = central_dir / filename if not operator else central_dir / f"central-{filename}"

                if not dry_run:
                    _safe_write(str(central_file), central_yaml)

                report["validation"]["central_rules"] += len(central_groups)

            report["processed_files"].append({
                "file": filename,
                "edge_groups": len(edge_groups),
                "central_groups": len(central_groups),
                "valid": is_valid,
            })

        except _lib_consumer_read.ConsumerReadError as e:
            # #4219: the parser's reason too, as the loader's above
            report["status"] = "error"
            report["errors"].append(f"{filename}: {_lib_consumer_read.error_text(e)}")
        except Exception as e:
            report["status"] = "error"
            report["errors"].append(f"{filename}: {e}")

    # Write validation report
    if not dry_run:
        report_file = output_path / "validation-report.json"
        # #3107: the report is an operator output like the split files —
        # through the operator entry, opened by the kernel, 0o600. The bytes
        # are `json.dump`'s: no trailing newline. The no-PyYAML run writes it
        # too (every pack is an error there), through the same entry (#3981).
        with open_operator_output(str(report_file), flag="--output-dir") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)

    return report


# ─ CLI ──────────────────────────────────────────────────────────────────


@exit_on_output_write_error
def main():
    """Main entry point."""
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description=t(
            "把規則包拆成邊緣與中央兩份",
            "Split the rule packs into an edge part and a central part"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    # #3755: what --rule-packs-dir selects is declared (`_lib_input`, the
    # rule-pack declaration RULE_PACKS) and judged once, before anything is
    # written: not there (given or the default), no directory, unlistable,
    # or holding no rule pack is rc 2 naming the flag. An empty directory was
    # rc 2 already ("No rule pack files found", after the output tree had
    # been made, the flag not named).
    _lib_input.add_input(
        parser, "--rule-packs-dir", select=_lib_consumer_read.RULE_PACKS,
        empty=_lib_input.EMPTY_REFUSED, default="rule-packs",
        absent_default=_lib_input.ABSENT_REFUSED,
        metavar="DIR", help=t(
            "規則包目錄（預設：rule-packs）",
            "Rule pack directory (default: rule-packs)"
        ),
    )
    parser.add_argument(
        "--output-dir",
        default="split-output/",
        type=output_dir_type(),
        metavar="DIR", help=t(
            "輸出目錄（預設：split-output/）",
            "Output directory (default: split-output/)"
        ),
    )
    parser.add_argument(
        "--operator",
        action="store_true",
        help=t(
            "輸出成 PrometheusRule",
            "Write PrometheusRule objects"
        ),
    )
    parser.add_argument(
        "--namespace",
        default="monitoring",
        metavar="NS", help=t(
            "搭配 --operator，寫進物件的 namespace（預設：monitoring）",
            "With --operator, the namespace written into the objects (default: monitoring)"
        ),
    )
    parser.add_argument(
        "--gitops",
        action="store_true",
        help=t(
            "鍵值排序，讓每次輸出相同",
            "Sort keys, so every run gives the same output"
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=t(
            "只看結果，不寫檔",
            "Show the result and write no file"
        ),
    )
    add_json_arg(parser, t(
            "輸出 JSON",
            "Print JSON"
        ))

    args = parser.parse_args()

    # #3415 / #3755: judged before anything is written, once, by the
    # declaration (`_lib_input.selected`: a CallerError is rc 2 naming the
    # flag) — the one listing of the directory. A missing directory was "No
    # rule pack files found" (read as empty) after the output tree had been
    # created. An entry the rule-pack declaration does not cover (an
    # undeclared YAML beside the packs) is rc 2 too, naming it.
    lang = detect_cli_lang()
    try:
        selected_packs = _lib_input.selected(args, "rule_packs_dir", lang=lang)
    except _lib_consumer_read.ConsumerReadError as exc:
        die_caller_error(f"ERROR: --rule-packs-dir {safe_label(args.rule_packs_dir)}: "
                         f"{_lib_consumer_read.error_text(exc)}")
    # #3755 review: a directory of platform packs alone selects nothing this
    # tool splits (it splits tenant packs, #1595 D1a) — refused naming the
    # flag, in lint's words, before anything is written.
    if not [f for f in selected_packs if not _lib_consumer_read.is_platform_pack(
            _lib_consumer_read.RULE_PACKS.member(f))]:
        raise _lib_input.refuse_empty(
            f"--rule-packs-dir {safe_label(args.rule_packs_dir)}",
            f"{_lib_consumer_read.RULE_PACKS.wanted}, less the declared platform packs",
            lang=lang)
    report = process_rule_packs(
        rule_pack_files=selected_packs,
        rule_packs_dir=args.rule_packs_dir,
        output_dir=args.output_dir,
        operator=args.operator,
        namespace=args.namespace,
        gitops=args.gitops,
        dry_run=args.dry_run,
    )

    if args.json:
        # #3216: run() encodes it
        # #3617: the files processed are the partial answer, each error named
        # (none processed: rc 2, stdout empty).
        return partial_answer(report, EXIT_VIOLATION if report["validation"]["metric_mismatches"]
                              else EXIT_CALLER_ERROR if report["status"] == "error" else EXIT_OK,
                              unanswered=report["errors"] or ["rule packs: error"],
                              of=len(report["processed_files"]) + len(report["errors"]))
    # Text output
    if report["status"] == "success":
        print(t("✓ 規則包分割成功", "✓ Rule packs split successfully"))
        print(f"  {t('邊緣規則組', 'Edge rule groups')}: {report['validation']['edge_rules']}")
        print(f"  {t('中央規則組', 'Central rule groups')}: {report['validation']['central_rules']}")
        print(f"  {t('已處理檔案', 'Files processed')}: {len(report['processed_files'])}")
    else:
        print(t("✗ 發生錯誤", "✗ Error occurred"))
        for error in report["errors"]:
            print(f"  ERROR: {error}")

    if report["warnings"]:
        for warning in report["warnings"]:
            print(f"  WARN: {warning}")

    for need in report["validation"].get("edge_central_inputs", []):
        print(f"  NOTE: {t('邊緣須從中央 federate', 'edge must federate from central')} "
              f"({need['file']}): {', '.join(need['metrics'])}")
    needed = sorted({m for need in report["validation"].get("edge_central_inputs", [])
                     for m in need["metrics"]})
    if needed:
        names = "|".join(needed)
        print("  NOTE: " + t(
            f"邊緣的 match[]：'{{__name__=~\"{names}\"}}'；中央拉邊緣時排除同一組名字",
            f"match[] on the edge: '{{__name__=~\"{names}\"}}'; central excludes the same names "
            "when it pulls from the edges"))

    platform = report["validation"].get("platform_packs", [])
    if platform:
        print("  NOTE: " + t(
            f"不拆分、不在輸出裡，中央照原樣保留：{', '.join(platform)}",
            f"not split and not in the output, keep on central as is: {', '.join(platform)}"))

    if report["validation"]["metric_mismatches"]:
        print(t("\n⚠ 指標不匹配:", "\n⚠ Metric mismatches:"))
        for mismatch in report["validation"]["metric_mismatches"]:
            print(f"  {mismatch['file']}: {mismatch['missing_in_edge']}")

    # Exit codes
    if report["validation"]["metric_mismatches"]:
        sys.exit(EXIT_VIOLATION)
    if report["status"] == "error":
        sys.exit(EXIT_CALLER_ERROR)
    sys.exit(EXIT_OK)


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
