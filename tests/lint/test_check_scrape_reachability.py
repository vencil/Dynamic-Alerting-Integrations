"""Tests for scripts/tools/lint/check_scrape_reachability.py (TRK-340 / #1203).

The gate asserts every rule-consumed leaf metric is admitted by at least one
scrape job of k8s/03-monitoring/configmap-prometheus.yaml. Each test pins one
branch of that contract:
  - the live repo is green (0 DEAD, 0 unknown-source: the federation charts'
    series that were ledgered are helm-service families since #1595 D1b)
  - sanity anchors: the cadvisor job's three filter layers parse correctly,
    and the PRE-#1203 scrape face (tenant-api ns absent from the SD list /
    alertmanager unannotated) classifies the victim metrics DEAD — injected,
    so the regression pin survives the repo fix
  - each classification branch (REACHABLE / REACHABLE-IF-EXPORTED /
    UNKNOWN-SOURCE / DEAD) and the KNOWN_UNKNOWN_SOURCE exit-lock
  - the CLI exit-code contract (--ci escalates, bare run is report-only)
"""
from __future__ import annotations

import functools
import importlib.util
import re
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = REPO_ROOT / "scripts" / "tools" / "lint" / "check_scrape_reachability.py"

_spec = importlib.util.spec_from_file_location("check_scrape_reachability", _SCRIPT)
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)


# ── synthetic scrape faces (exercise parse_scrape_jobs on the way in) ────────

#: #5140: every tenant job drops the platform's own series names.
_TENANT_DROP = ("    metric_relabel_configs:\n"
                "      - source_labels: [__name__]\n        action: drop\n"
                f"        regex: \"{gate._lib_metric_sources.reserved_series_regex()}\"\n")

# The scrape face as it stood BEFORE the #1203 fix: monitoring-components SD
# list lacks tenant-api. Used by the regression pins below.
_PRE_FIX_PROM_YML = """
scrape_configs:
  - job_name: "prometheus"
    static_configs:
      - targets: ["localhost:9090"]
  - job_name: "tenant-exporters"
    kubernetes_sd_configs:
      - role: endpointslice
    relabel_configs:
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_scrape]
        action: keep
        regex: "true"
      - source_labels: [__meta_kubernetes_namespace]
        action: keep
        regex: "db-.+"
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]
        action: keepequal
        target_label: __meta_kubernetes_endpointslice_port
      - source_labels: [__meta_kubernetes_namespace]
        target_label: tenant
      - source_labels: [__meta_kubernetes_namespace]
        target_label: namespace
      - source_labels: [namespace]
        action: keep
        regex: .+
      - source_labels: [__meta_kubernetes_pod_name]
        target_label: pod
      - source_labels: [pod]
        action: keep
        regex: .+
__TENANT_DROP__  - job_name: "monitoring-components"
    kubernetes_sd_configs:
      - role: service
        namespaces:
          names: ["monitoring", "vector"]
    relabel_configs:
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_scrape]
        action: keep
        regex: "true"
  - job_name: "kubelet-cadvisor"
    kubernetes_sd_configs:
      - role: node
    metric_relabel_configs:
      - source_labels: [namespace]
        action: keep
        regex: "db-.+"
      - source_labels: [__name__]
        action: keep
        regex: "container_cpu_usage_seconds_total|container_memory_working_set_bytes"
      - source_labels: [container]
        action: drop
        regex: "|POD"
""".replace("__TENANT_DROP__", _TENANT_DROP)

_TENANT_API_SVC = {"name": "tenant-api", "namespace": "tenant-api",
                   "annotations": {"prometheus.io/scrape": "true",
                                   "prometheus.io/port": "8080"}}
_ALERTMANAGER_SVC_BARE = {"name": "alertmanager", "namespace": "monitoring",
                          "annotations": {}}
_ALERTMANAGER_SVC_ANNOTATED = {"name": "alertmanager", "namespace": "monitoring",
                               "annotations": {"prometheus.io/scrape": "true",
                                               "prometheus.io/port": "9093"}}


def _pre_fix_jobs():
    return gate.parse_scrape_jobs(_PRE_FIX_PROM_YML)


# The scrape face since #1425: platform chart Services are kept by LABEL in any
# namespace (`platform-components`), and every other job drops that label so a
# platform Service has exactly one scraping job. monitoring-components keeps only
# the raw `monitoring` manifests (alertmanager, kube-state-metrics). Since #3483
# the platform job discovers endpoint slices (every pod a target) and keeps only
# the target on the annotated port (each pod once).
_FACE_PROM_YML = """
scrape_configs:
  - job_name: "prometheus"
    static_configs:
      - targets: ["localhost:9090"]
  - job_name: "tenant-exporters"
    kubernetes_sd_configs:
      - role: endpointslice
    relabel_configs:
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_scrape]
        action: keep
        regex: "true"
      - source_labels: [__meta_kubernetes_namespace]
        action: keep
        regex: "db-.+"
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]
        action: keepequal
        target_label: __meta_kubernetes_endpointslice_port
      - source_labels: [__meta_kubernetes_namespace]
        target_label: tenant
      - source_labels: [__meta_kubernetes_namespace]
        target_label: namespace
      - source_labels: [namespace]
        action: keep
        regex: .+
      - source_labels: [__meta_kubernetes_pod_name]
        target_label: pod
      - source_labels: [pod]
        action: keep
        regex: .+
      - source_labels: [__meta_kubernetes_service_label_dynamic_alerting_io_scrape]
        action: drop
        regex: "platform"
__TENANT_DROP__  - job_name: "platform-components"
    kubernetes_sd_configs:
      - role: endpointslice
    relabel_configs:
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_scrape]
        action: keep
        regex: "true"
      - source_labels: [__meta_kubernetes_service_label_dynamic_alerting_io_scrape]
        action: keep
        regex: "platform"
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]
        action: keepequal
        target_label: __meta_kubernetes_endpointslice_port
      - source_labels: [__meta_kubernetes_service_name]
        target_label: job
      - source_labels: [job]
        action: keep
        regex: .+
      - source_labels: [__meta_kubernetes_namespace]
        target_label: namespace
      - source_labels: [namespace]
        action: keep
        regex: .+
  - job_name: "monitoring-components"
    kubernetes_sd_configs:
      - role: service
        namespaces:
          names: ["monitoring"]
    relabel_configs:
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_scrape]
        action: keep
        regex: "true"
      - source_labels: [__meta_kubernetes_service_label_dynamic_alerting_io_scrape]
        action: drop
        regex: "platform"
""".replace("__TENANT_DROP__", _TENANT_DROP)


def _face_jobs():
    return gate.parse_scrape_jobs(_FACE_PROM_YML)


def _face_job(jobs, name):
    return next(j for j in jobs if j["job"] == name)


def _check(consumed, jobs, services, known_unknown=None, delegated_reads=None):
    return gate.run_check(
        consumed=consumed, outputs=set(), jobs=jobs, services=services,
        known_unknown=known_unknown or {}, delegated_reads=delegated_reads or {})


# threshold-exporter's series, READ OFF its Go source (#4533). A hand tuple of
# the names stood here, extended by every PR that added a family the rule
# trees read (#1285, #2452, #2592, #3831, #4263, #4391, #4414, #4415); a family
# added or removed in Go without touching it left these tests judging a stale
# set. The source is scripts/tools/metric_labels.json, which
# `generate_metric_labels.py --check` keeps equal to the Go (pre-commit + CI),
# read through `_lib_metric_sources.declared_family`.
#
# All of them are emitted by one binary / one registry / one /metrics handler,
# so all share ONE scrape provenance — the threshold-exporter Service in ns
# `monitoring`. The declaration sites, named so verify_diff's text_map
# schedules this test when one moves:
#   components/threshold-exporter/app/internal/scrape/collector.go — user_* +
#       the tenant_* info metrics + da_config_event + da_partition_owner +
#       da_tenant_metrics_over_limit (per-scrape ConstMetric); wired in by
#       components/threshold-exporter/app/collector.go
#   components/threshold-exporter/app/internal/scrape/config_metrics.go — the
#       cumulative da_config_* collectors, registered onto the same registry;
#       mutated through components/threshold-exporter/app/config_metrics.go
#   components/threshold-exporter/app/main.go            — mounts the handler
_MS = gate._lib_metric_sources
_TE_FAMILIES = tuple(sorted(_MS.declared_labels()[_MS.THRESHOLD_EXPORTER_CHART]))


@functools.cache
def _consumed_threshold_exporter_series() -> tuple:
    """The series of threshold-exporter's families the real rule trees read."""
    consumed, _outputs = gate.collect_rule_trees()
    return tuple(sorted(m for m in consumed
                        if _MS.declared_family(_MS.THRESHOLD_EXPORTER_CHART, m) is not None))


# ── the live repo ─────────────────────────────────────────────────────────

def test_real_repo_is_green():
    """Post-#1203: 0 DEAD, 0 new unknown-source, 0 stale exemptions."""
    result = gate.run_check()
    assert result["errors"] == [], result["errors"]
    assert result["counts"].get(gate.DEAD, 0) == 0


def test_ledger_is_exactly_the_live_unknown_source_set():
    """Every KNOWN_UNKNOWN_SOURCE entry must still be demanded AND still be
    unknown-source (exit-lock keeps the ledger honest on the real artifacts).
    Empty since #1595 D1b — and nothing on the real tree is unknown-source."""
    result = gate.run_check()
    assert len(result["infos"]) == len(gate.KNOWN_UNKNOWN_SOURCE) == 0
    assert result["counts"].get(gate.UNKNOWN_SOURCE, 0) == 0
    assert not any("STALE-EXEMPTION" in e for e in result["errors"])


# The federation charts' series, by the chart that emits them (#1595 D1b).
# LITERAL: the reconciler emits the two federation_gateway_* names (it counts the
# gateway's reload refusals off the gateway's log stream), the gateway's audit
# sidecar emits the two tenant_* names.
_FEDERATION_SERIES = {
    "federation_revocation_channel_up": "helm/federation-reconciler",
    "federation_revocation_tamper_suspected": "helm/federation-reconciler",
    "federation_revocation_last_reconcile_timestamp_seconds": "helm/federation-reconciler",
    "federation_revocation_live_set_rejected_lines": "helm/federation-reconciler",
    "federation_gateway_revocation_load_errors": "helm/federation-reconciler",
    "federation_gateway_revoked_set_reload_rejected": "helm/federation-reconciler",
    "federation_gateway_revoked_set_missing": "helm/federation-reconciler",
    "federation_gateway_revocation_withdrawn": "helm/federation-reconciler",
    "tenant_federation_requests_total": "helm/federation-gateway",
    "tenant_log_query_requests_total": "helm/federation-gateway",
}


def test_federation_series_route_to_the_chart_that_emits_them():
    """#1595 D1b: both federation charts label their scrape Service for the
    platform job, so their series are helm-service families (REACHABLE on the
    label face) instead of ledgered UNKNOWN-SOURCE. TRK-353 / #1250's cohort
    (`channel_up` with its siblings) is kept: one family, one chart."""
    classes = gate.run_check()["classes"]
    for m, chart in _FEDERATION_SERIES.items():
        key, kind, spec = gate._resolve_family(m)
        assert (kind, spec) == ("helm-service", chart), (m, key, kind, spec)
        assert classes[m][0] == gate.REACHABLE, (m, classes[m])


def test_repo_victim_metrics_are_reachable_after_fix():
    """The #1203 victim metrics still consumed by a rule are REACHABLE on the
    fixed manifests. No rule reads tenant_api_sse_clients (removed) or
    tenant_api_uptime_seconds any more; tenant_api_rate_limit_active_callers,
    on the same scrape path, stands in for them."""
    classes = gate.run_check()["classes"]
    for m in ("tenant_api_rate_limit_active_callers",
              "tenant_api_config_reload_failures_total",
              "tenant_api_config_last_reload_successful",
              "alertmanager_notifications_failed_total"):
        assert classes[m][0] == gate.REACHABLE, (m, classes[m])


# ── sanity anchor: cadvisor three-layer parse ─────────────────────────────

def test_cadvisor_three_filter_layers_parse_from_real_configmap():
    """The repo cadvisor job must parse into its three load-bearing layers:
    namespace keep db-.+, a __name__ keep allowlist, and the container ''|POD
    drop. If the parser stops seeing any of them, every container_* verdict
    from this gate is untrustworthy."""
    jobs = gate.load_repo_jobs()
    cad = next(j for j in jobs if j["job"] == "kubelet-cadvisor")
    assert ("keep", ["namespace"], "db-.+") in cad["label_rules"]
    assert ("drop", ["container"], "|POD") in cad["label_rules"]
    keeps = [rx for action, rx in cad["name_rules"] if action == "keep"]
    assert len(keeps) == 1
    # the tight-on-purpose allowlist (see configmap comments): 10 entries
    assert len(keeps[0].split("|")) == 10


# ── sanity anchor: the pre-#1203 face classifies the victims DEAD ─────────

def test_pre_fix_tenant_api_is_dead():
    """Injected pre-fix scrape face: no job keeps tenant-api's Service → DEAD.
    This is the regression pin for the #1203 bug. (Since #1594 the family is
    helm-service, so the injected Service is not consulted — the verdict rests
    on the job face alone, which since #1425 means a job keeping the platform
    scrape label in every namespace; the chart's annotation and label are
    pinned by the render test.)"""
    result = _check(
        consumed={"tenant_api_rate_limit_active_callers": {"platform::TenantApiReadHANeeded"}},
        jobs=_pre_fix_jobs(),
        services=[_TENANT_API_SVC],
    )
    assert result["classes"]["tenant_api_rate_limit_active_callers"][0] == gate.DEAD
    assert any("tenant_api_rate_limit_active_callers" in e and "DEAD" in e
               for e in result["errors"]), result["errors"]


def test_pre_fix_unannotated_alertmanager_is_dead():
    result = _check(
        consumed={"alertmanager_notifications_failed_total": {"platform::AmFailing"}},
        jobs=_pre_fix_jobs(),
        services=[_ALERTMANAGER_SVC_BARE],
    )
    cls, reason = result["classes"]["alertmanager_notifications_failed_total"]
    assert cls == gate.DEAD
    assert "annotation" in reason


def test_annotated_alertmanager_is_reachable_even_on_pre_fix_face():
    """The alertmanager fix is annotation-side only — the monitoring ns was
    always in the SD list, so annotating the Service alone revives it."""
    result = _check(
        consumed={"alertmanager_notifications_failed_total": {"platform::AmFailing"}},
        jobs=_pre_fix_jobs(),
        services=[_ALERTMANAGER_SVC_ANNOTATED],
    )
    assert (result["classes"]["alertmanager_notifications_failed_total"][0]
            == gate.REACHABLE)


# ── classification branches ───────────────────────────────────────────────

def test_static_family_is_reachable():
    result = _check(
        consumed={"prometheus_rule_evaluation_failures_total": {"p::x"}},
        jobs=_pre_fix_jobs(), services=[])
    assert (result["classes"]["prometheus_rule_evaluation_failures_total"][0]
            == gate.REACHABLE)


def test_name_filtered_allowlisted_metric_is_reachable():
    result = _check(
        consumed={"container_cpu_usage_seconds_total": {"k::rec"}},
        jobs=_pre_fix_jobs(), services=[])
    assert (result["classes"]["container_cpu_usage_seconds_total"][0]
            == gate.REACHABLE)


def test_name_filtered_rejected_metric_is_dead():
    """A container_* metric outside the cadvisor __name__ allowlist has no
    other source — DEAD (this is what catches an allowlist/consumer drift)."""
    result = _check(
        consumed={"container_network_receive_bytes_total": {"k::rec"}},
        jobs=_pre_fix_jobs(), services=[])
    cls, reason = result["classes"]["container_network_receive_bytes_total"]
    assert cls == gate.DEAD
    assert "allowlist" in reason


def test_tenant_exporter_family_is_reachable_if_exported():
    result = _check(consumed={"mysql_up": {"mariadb::MariaDBClusterDown"}},
                    jobs=_pre_fix_jobs(), services=[])
    assert result["classes"]["mysql_up"][0] == gate.REACHABLE_IF_EXPORTED
    assert result["errors"] == []


def test_every_real_exporter_liveness_gauge_still_routes_by_prefix():
    """No collateral from dropping the `*_up` suffix clause (TRK-353 / #1250).

    Every `<family>_up` gauge the two rule trees actually consume must still
    reach the tenant-exporter face through _FEDERATED_EXPORTER_PREFIXES. Pinned
    as a set, so a future prefix-list edit that orphans one of them is loud.
    """
    consumed = {m: {f"pack::{m}Down"} for m in
                ("mysql_up", "pg_up", "redis_up", "mongodb_up",
                 "oracledb_up", "db2_up")}
    result = _check(consumed=consumed, jobs=_pre_fix_jobs(), services=[])
    for m in consumed:
        assert result["classes"][m][0] == gate.REACHABLE_IF_EXPORTED, (
            m, result["classes"][m])
    assert result["errors"] == []


def test_platform_gauge_ending_in_up_is_not_tenant_exporter_face():
    """The #1250 defect itself, and the mutation proof that the gate now bites.

    A zero-label platform gauge whose name merely ends in `_up` used to be
    classified REACHABLE-IF-EXPORTED with the factually wrong reason
    "tenant-exporters face (annotated db-* ns Service)" — a class that is never
    an error, so the gate stayed silent AND the exit-lock refused to let the
    metric be ledgered (STALE-EXEMPTION). It must now fall through to
    UNKNOWN-SOURCE and, unledgered, be a hard error. (The real gauge,
    federation_revocation_channel_up, is a pinned helm-service family since
    #1595 D1b; an unrouted name of the same shape keeps the pin.)
    """
    result = _check(
        consumed={"somepack_platform_channel_up": {"platform::EvidenceChannelDown"}},
        jobs=_pre_fix_jobs(), services=[])
    cls, reason = result["classes"]["somepack_platform_channel_up"]
    assert cls == gate.UNKNOWN_SOURCE, (cls, reason)
    assert "tenant-exporters face" not in reason
    assert any("NEW-UNKNOWN-SOURCE" in e and "somepack_platform_channel_up" in e
               for e in result["errors"]), result["errors"]


def test_platform_gauge_ending_in_up_can_be_ledgered():
    """The other half of the defect: with the shortcut gone, the ledger row the
    exit-lock used to reject is now accepted (INFO, not STALE-EXEMPTION)."""
    result = _check(
        consumed={"somepack_platform_channel_up": {"platform::EvidenceChannelDown"}},
        jobs=_pre_fix_jobs(), services=[],
        known_unknown={"somepack_platform_channel_up": "reconciler helm-only (#1203)"})
    assert result["errors"] == []
    assert any("somepack_platform_channel_up" in i for i in result["infos"])


def test_tenant_exporter_family_dead_without_exporter_face():
    """No job admits an annotated db-* Service → even the runtime-optimistic
    class collapses to DEAD."""
    jobs = [j for j in _pre_fix_jobs() if j["job"] != "tenant-exporters"]
    result = _check(consumed={"mysql_up": {"mariadb::MariaDBClusterDown"}},
                    jobs=jobs, services=[])
    assert result["classes"]["mysql_up"][0] == gate.DEAD


def test_kubelet_prefix_wins_over_kube_prefix():
    """Longest-prefix matching: kubelet_* routes to the volume-stats name
    filter, NOT the kube-state-metrics Service (substring trap pin)."""
    prefix, kind, spec = gate._resolve_family("kubelet_volume_stats_available_bytes")
    assert (kind, spec) == ("name-filtered", "kubelet-volume-stats")
    prefix, kind, spec = gate._resolve_family("kube_pod_info")
    assert kind == "service" and spec == ("monitoring", "kube-state-metrics")


# ── threshold-exporter provenance (#1285) ─────────────────────────────────

def test_threshold_exporter_series_all_route_to_one_family():
    """da_* / user_* / the tenant_* info metrics share ONE scrape source.

    They used to be excluded from the leaf set outright, on a value-origin
    argument ("conf.d-synthesised"). Value origin is not scrape provenance:
    every family threshold-exporter's source declares is registered on its
    single /metrics registry, so each must resolve to the threshold-exporter
    family.
    """
    assert len(_TE_FAMILIES) > 1
    for m in _TE_FAMILIES:
        fam = gate._resolve_family(m)
        assert fam is not None, m
        _key, kind, spec = fam
        # Assert the LITERAL chart, not gate.THRESHOLD_EXPORTER_CHART —
        # comparing the constant against itself passes even if someone retargets
        # the family at the wrong chart (measured: that mutation left this test
        # green when the spec was a namespace).
        assert (kind, spec) == ("helm-service", "helm/threshold-exporter"), (m, fam)


def test_every_family_a_charts_source_declares_routes_to_that_chart():
    """#4533, the declared → routed half of the parity: a family a chart's Go
    source serves and the family table routes elsewhere (or nowhere) is judged
    against the wrong scrape face, and `tenant_presence` reads the wrong
    chart's labels for it. Measured: threshold_exporter_config_info routed
    nowhere until its exact row."""
    stray = [(chart, name, gate._resolve_family(name))
             for chart, families in _MS.declared_labels().items() for name in families
             if (gate._resolve_family(name) or (None,))[1:] != ("helm-service", chart)]
    assert stray == []


def test_every_exact_row_naming_a_sourced_chart_is_declared_by_its_source():
    """#4533, the routed → declared half for the exact rows: an exact row
    exists to hand ONE name to a chart, so for a chart whose Go source is read
    the name must be one it declares — a row left behind by a family removed
    in Go routes a dead name."""
    stray = [name for name, (kind, chart) in gate._FAMILY_EXACT.items()
             if kind == "helm-service" and chart in _MS.CHART_SOURCES
             and _MS.declared_family(chart, name) is None]
    assert stray == []


def test_threshold_exporter_series_are_leaves_and_reachable_on_real_repo():
    """Every threshold-exporter series a rule reads is judged by this gate,
    and all pass on the live manifests."""
    series = _consumed_threshold_exporter_series()
    # Not vacuous: the rule trees read each of the family shapes it serves.
    for shape in ("da_", "user_", "tenant_"):
        assert any(m.startswith(shape) for m in series), (shape, series)
    result = gate.run_check()
    classes = result["classes"]
    for m in series:
        assert m in classes, f"{m} is not in the leaf set — the exclusion is back"
        assert classes[m][0] == gate.REACHABLE, (m, classes[m])
    assert result["errors"] == [], result["errors"]


def test_threshold_exporter_family_is_exhaustive_on_the_real_repo():
    """The routed → declared half of the parity, on what the rules read.

    The prefix rows claim the WHOLE `da_`/`user_` namespace for one component.
    That claim is only safe while threshold-exporter is the only emitter. If
    another component (say the federation-gateway chart, helm-only and correctly
    ledgered UNKNOWN-SOURCE for its other metrics) grows a `da_`/`user_`-named
    series, the prefix would hand it a POSITIVELY FALSE provenance — "the
    threshold-exporter chart's Service" — and route it around the NEW-UNKNOWN-SOURCE
    exit-lock that exists to force exactly that classification decision.

    So every leaf routed to threshold-exporter must be a series its Go source
    declares (#4533: read off the source, where a hand list stood). A rule
    reading a family removed from the Go, or a typo the prefix swallows, turns
    this red too.
    """
    classes = gate.run_check()["classes"]
    routed = {m for m in classes
              if (gate._resolve_family(m) or (None,))[1:]
              == ("helm-service", "helm/threshold-exporter")}
    assert routed, "no leaf routes to threshold-exporter — the check speaks of nothing"
    undeclared = sorted(m for m in routed
                        if _MS.declared_family(_MS.THRESHOLD_EXPORTER_CHART, m) is None)
    assert undeclared == [], (
        "these leaves route to threshold-exporter but its Go source declares no such "
        "series — if another component emits them the prefix routing is wrong; if the "
        "family was removed, the rule reading it is dead; if it is new, regenerate "
        "scripts/tools/metric_labels.json (python3 scripts/tools/dx/generate_metric_labels.py). "
        "Names must be string literals in the prometheus.NewDesc / New<Kind>[Vec] call: any "
        "other form (a const, Sprintf, a helper's parameter, an Opts value, Namespace/Subsystem, "
        "promauto) makes the generator fail with an error (pkg/metricdecl): "
        f"{undeclared}")
    assert routed == set(_consumed_threshold_exporter_series())


def test_generator_family_is_tenant_apis_not_threshold_exporters():
    """#2903: the generator container has only a Unix socket; tenant-api
    appends its /metrics, so every `da_generator_*` series comes from the
    tenant-api target. Longest-prefix matching must route the family there,
    never through `da_` to threshold-exporter — and the rules that read it
    (GeneratorJudgementMemoryNearLimit) must find it reachable."""
    key, kind, spec = gate._resolve_family("da_generator_judgement_peak_rss_bytes")
    # Literal chart, not gate.TENANT_API_CHART: the row and the constant must
    # not be able to drift together.
    assert (key, kind, spec) == ("da_generator_", "helm-service", "helm/tenant-api")
    classes = gate.run_check()["classes"]
    gen = {m for m in classes if m.startswith("da_generator_")}
    assert gen >= {"da_generator_judgement_peak_rss_bytes", "da_generator_judgement_memory_limit_bytes",
                   # GeneratorTreeNearSupportedSize (#3354)
                   "da_generator_tree_tenants", "da_generator_supported_tenants",
                   # GeneratorJudgementNearDeadline (#5123)
                   "da_generator_judgement_deadline_ratio", "da_generator_judgement_runs_total"}, gen


def test_log_projection_family_is_the_vector_charts_not_threshold_exporters():
    """#4212: tenant-api's `log-projection run` runs as the vector chart's
    generator Deployment and is scraped through its `-log-projection-metrics`
    Service. Its `da_log_projection_*` series must route there by their own
    (longer) prefix, never through `da_` to threshold-exporter, and the
    LogProjection* alerts must find them reachable."""
    key, kind, spec = gate._resolve_family("da_log_projection_config_info")
    # Literal chart, not gate.VECTOR_CHART: see the test above.
    assert (key, kind, spec) == ("da_log_projection_", "helm-service", "helm/vector")
    classes = gate.run_check()["classes"]
    fam = {m for m in classes if m.startswith("da_log_projection_")}
    assert fam >= {"da_log_projection_read_failures_total", "da_log_projection_refused_total",
                   "da_log_projection_write_failures_total", "da_log_projection_config_info",
                   "da_log_projection_empty_fallback"}, fam
    # The hash Vector exports is Vector's own series, routed by `vector_`.
    assert gate._resolve_family("vector_projection_config_info")[2] == "helm/vector"
    assert "vector_projection_config_info" in classes


def test_threshold_exporter_series_die_if_a_name_filter_rejects_them():
    """The detection this change ACTUALLY adds, and the only one.

    The capability is per-metric: a `__name__` keep/drop in the scraping job
    that rejects THESE families specifically hits nothing else in the repo
    (measured: 13 DEAD, 0 collateral), so before #1285 it was invisible.
    """
    regex = "(da_|user_|tenant_metadata_info).*"
    jobs = _face_jobs()
    _face_job(jobs, "platform-components")["name_rules"].append(("drop", regex))
    consumed = {m: {f"platform::Consumer_{m}"} for m in _TE_FAMILIES}
    result = _check(consumed=consumed, jobs=jobs, services=[])
    rejected = {m for m in _TE_FAMILIES if re.fullmatch(regex, m)}
    # Guard against a vacuous pass: some names the filter rejects, some it
    # does not — those must survive, or this would also pass if everything
    # went DEAD.
    assert rejected and set(_TE_FAMILIES) - rejected
    for m in _TE_FAMILIES:
        want = gate.DEAD if m in rejected else gate.REACHABLE
        assert result["classes"][m][0] == want, (m, result["classes"][m])


@pytest.mark.parametrize("metric", ["process_open_fds", "mysql_up"])
def test_a_tenant_exporter_series_dies_if_the_job_drops_its_name(metric):
    """Admitting the exporter's Service is not enough: a `__name__` filter of
    the same job can still drop the series (#5089)."""
    jobs = _face_jobs()
    assert gate.classify(metric, jobs, [])[0] == gate.REACHABLE_IF_EXPORTED
    for job in jobs:
        job["name_rules"].append(("drop", metric))
    assert gate.classify(metric, jobs, [])[0] == gate.DEAD


@pytest.mark.parametrize("drift", ["namespace-listed", "label-keep-lost"])
def test_threshold_exporter_series_are_dead_if_the_platform_job_drifts(drift):
    """#1425: the family's premise is a job keeping the platform label in EVERY
    namespace — not any particular namespace. Both ways that premise can break
    must turn all of them DEAD: the job growing a namespace list again (the release
    is installed into Release.Namespace, which no list can name), and the job
    losing its label keep (it would then select nothing of the charts').
    """
    jobs = _face_jobs()
    job = _face_job(jobs, "platform-components")
    if drift == "namespace-listed":
        job["sd_namespaces"] = ["monitoring"]
    else:
        job["platform_label"] = None
    consumed = {m: {f"platform::Consumer_{m}"} for m in _TE_FAMILIES}
    result = _check(consumed=consumed, jobs=jobs, services=[])
    for m in _TE_FAMILIES:
        cls, reason = result["classes"][m]
        assert cls == gate.DEAD, (m, cls, reason)
        assert gate.PLATFORM_SCRAPE_LABEL in reason
    assert len([e for e in result["errors"] if "DEAD" in e]) == len(
        _TE_FAMILIES), result["errors"]


def test_threshold_exporter_series_are_reachable_on_the_label_face():
    """Control for the drift test: the unmodified face keeps them REACHABLE."""
    consumed = {m: {f"platform::Consumer_{m}"} for m in _TE_FAMILIES}
    result = _check(consumed=consumed, jobs=_face_jobs(), services=[])
    for m in _TE_FAMILIES:
        assert result["classes"][m][0] == gate.REACHABLE, (m, result["classes"][m])
    assert result["errors"] == [], result["errors"]


# ── one scraping job per platform Service (#1425) ─────────────────────────

def test_real_configmap_parses_the_label_face():
    """The repo Prometheus config: platform-components keeps the label in every
    namespace; monitoring-components and tenant-exporters drop it."""
    jobs = gate.load_repo_jobs()
    plat = _face_job(jobs, "platform-components")
    assert gate._keeps_platform_everywhere(plat), plat
    for name in ("monitoring-components", "tenant-exporters"):
        assert _face_job(jobs, name)["platform_label"] == "drop", name


@pytest.mark.parametrize("job_name,ns", [("monitoring-components", "monitoring"),
                                         ("tenant-exporters", "db-probe")])
def test_a_job_that_keeps_a_platform_service_too_is_an_error(job_name, ns):
    """Without its drop, a platform Service is kept by two jobs. In a db-*
    namespace the tenant job also rewrites `job` and `tenant`, so
    up{job="threshold-exporter"} loses its target."""
    jobs = _face_jobs()
    _face_job(jobs, job_name)["platform_label"] = None
    errors = gate._platform_double_scrape(jobs)
    assert any("PLATFORM-DOUBLE-SCRAPE" in e and f"ns '{ns}'" in e
               and job_name in e for e in errors), errors


def test_the_label_face_scrapes_each_platform_service_once():
    """Control: the face with both drops reports nothing."""
    assert gate._platform_double_scrape(_face_jobs()) == []


_ENDPOINTS_JOB = """
  - job_name: "endpoints-sweep"
    kubernetes_sd_configs:
      - role: endpoints
    relabel_configs:
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_scrape]
        action: keep
        regex: "true"
"""
_ENDPOINTS_DROP = """      - source_labels: [__meta_kubernetes_service_label_dynamic_alerting_io_scrape]
        action: drop
        regex: "platform"
"""


def test_an_endpoints_role_job_counts_as_keeping_a_platform_service():
    """#1425 review F4a: the gate models only the `service` role's face; an
    endpoints / pod job reaches the same pods, so it is taken to keep them
    unless it drops the platform label — not silently assumed to keep nothing."""
    jobs = gate.parse_scrape_jobs(_FACE_PROM_YML + _ENDPOINTS_JOB)
    errors = gate._platform_double_scrape(jobs)
    assert any("PLATFORM-DOUBLE-SCRAPE" in e and "endpoints-sweep" in e
               for e in errors), errors


def test_an_endpoints_role_job_that_drops_the_label_is_fine():
    """Control for the F4a test: the same job with the drop reports nothing."""
    jobs = gate.parse_scrape_jobs(_FACE_PROM_YML + _ENDPOINTS_JOB + _ENDPOINTS_DROP)
    assert gate._platform_double_scrape(jobs) == []


def test_the_probe_namespaces_follow_the_tenant_jobs_regex():
    """#1425 review F4b: a tenant job keeping `tenant-.+` and not dropping the
    label double-scrapes a platform chart in `tenant-*`. A fixed probe list
    (`db-probe`) would never look there."""
    jobs = _face_jobs()
    tenant = _face_job(jobs, "tenant-exporters")
    tenant["ns_keep_regex"] = "tenant-.+"
    tenant["platform_label"] = None
    errors = gate._platform_double_scrape(jobs)
    assert any("PLATFORM-DOUBLE-SCRAPE" in e and "tenant-exporters" in e
               for e in errors), errors


def test_a_namespace_regex_the_gate_cannot_probe_is_an_error():
    """Fail closed: a regex no example can be derived for is reported, not
    skipped — a skipped namespace is an unchecked one."""
    jobs = _face_jobs()
    _face_job(jobs, "tenant-exporters")["ns_keep_regex"] = "[^/]+-db"
    errors = gate._platform_double_scrape(jobs)
    assert any("PLATFORM-PROBE-UNDERIVABLE" in e and "tenant-exporters" in e
               for e in errors), errors


@pytest.mark.parametrize("field,value,only_ns", [
    ("sd_namespaces", ["team-a"], "team-a"),
    ("ns_keep_regex", "team-.+", "team-probe"),
])
def test_an_endpoints_role_job_keeps_only_inside_its_namespace_face(field, value, only_ns):
    """F4a is conservative, not blanket: an endpoints job whose SD list or
    namespace-keep regex excludes a namespace keeps no platform Service there,
    so it double-scrapes only in its own namespaces."""
    jobs = gate.parse_scrape_jobs(_FACE_PROM_YML + _ENDPOINTS_JOB)
    _face_job(jobs, "endpoints-sweep")[field] = value
    errors = gate._platform_double_scrape(jobs)
    hit = [e for e in errors if "endpoints-sweep" in e]
    assert hit and all(f"ns '{only_ns}'" in e for e in hit), errors


@pytest.mark.parametrize("regex,example", [
    ("(db|tenant)-.+", "db-probe"),   # group + alternation: first branch
    ("db-[a-z]+", "db-a"),            # class range
    ("[xy]z", "xz"),                  # class literal
    (r"ns\d", "ns0"),                 # digit category
    (r"ns\w", "nsa"),                 # word category
    ("^db-x$", "db-x"),               # anchors add nothing
    ("a{2}", "aa"),                   # minimum repeat
    (r"ns\s", None),                  # a category it does not model
    ("[^/]+-db", None),               # negated class
])
def test_regex_example_derives_a_match_or_nothing(regex, example):
    """Every derived example fully matches its regex; what is not modelled
    yields None (reported as PLATFORM-PROBE-UNDERIVABLE), never a guess."""
    assert gate._regex_example(regex) == example


# ── the platform job sets `job` from the Service name (#1425 review F5) ───

def test_real_configmap_sets_the_platform_job_label_from_the_service():
    assert gate.copies(_face_job(gate.load_repo_jobs(), "platform-components"), "job")


@pytest.mark.parametrize("tail", [
    "",  # the relabel removed
    # a later step overwriting `job` wins
    """      - target_label: job
        replacement: platform-components
""",
])
def test_a_platform_job_without_the_service_name_job_label_is_an_error(tail):
    """Without it every platform target is job="platform-components" and
    up{job="threshold-exporter"} & co. select nothing."""
    yml = _FACE_PROM_YML.replace(
        """      - source_labels: [__meta_kubernetes_service_name]
        target_label: job
""", "" if not tail else """      - source_labels: [__meta_kubernetes_service_name]
        target_label: job
""" + tail)
    result = _check(consumed={}, jobs=gate.parse_scrape_jobs(yml), services=[])
    assert any("PLATFORM-JOB-LABEL" in e and "platform-components" in e
               for e in result["errors"]), result["errors"]


def test_the_label_face_sets_the_platform_job_label():
    """Control for the F5 test."""
    assert _check(consumed={}, jobs=_face_jobs(), services=[])["errors"] == []


# ── the platform job writes `namespace` as a ServiceMonitor does (#4488) ──

_NS_RELABEL = """      - source_labels: [__meta_kubernetes_namespace]
        target_label: namespace
"""


def test_real_configmap_writes_the_platform_namespace():
    assert gate.copies(_face_job(gate.load_repo_jobs(), "platform-components"), "namespace")


@pytest.mark.parametrize("replacement", [
    "",  # the relabel removed
    _NS_RELABEL + """      - target_label: namespace
        replacement: monitoring
""",  # a later step overwriting it wins
    _NS_RELABEL + """      - action: labeldrop
        regex: namespace
""",  # dropped after
    _NS_RELABEL + """      - action: labelmap
        regex: __meta_kubernetes_service_label_(.+)
""",  # a labelmap may write it from a Service label
    """      - source_labels: [__meta_kubernetes_pod_name]
        target_label: namespace
""",  # from another source
    _NS_RELABEL + """      - source_labels: [namespace]
        action: uppercase
        target_label: namespace
""",  # a case change after the copy
    _NS_RELABEL + """      - source_labels: [namespace]
        action: hashmod
        modulus: 4
        target_label: namespace
""",  # a hash after the copy
])
def test_a_platform_job_without_the_namespace_label_is_an_error(replacement):
    """Without it the platform alerts' annotations read an empty namespace and
    two installs in one cluster fold into one group: the one whose generator
    has no series is judged by the other's (LogProjectionConfigNotLoaded)."""
    assert _NS_RELABEL in _FACE_PROM_YML
    yml = _FACE_PROM_YML.replace(_NS_RELABEL, replacement)
    result = _check(consumed={}, jobs=gate.parse_scrape_jobs(yml), services=[])
    assert any("PLATFORM-NAMESPACE" in e and "platform-components" in e
               for e in result["errors"]), result["errors"]


# ── the platform job scrapes every pod exactly once (#3483) ──────────────

_SLICE_KEEP = """      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]
        action: keepequal
        target_label: __meta_kubernetes_endpointslice_port
"""
# The same selection for a role without a port meta label (v1 endpoints):
# capture __address__'s port first, then compare.
_ADDRESS_KEEP = """      - source_labels: [__address__]
        target_label: __tmp_scrape_port
        regex: .+:(\\d+)
        replacement: $1
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]
        action: keepequal
        target_label: __tmp_scrape_port
"""
_SLICE_ROLE = """  - job_name: "platform-components"
    kubernetes_sd_configs:
      - role: endpointslice
"""


def _with_role(role, yml=None):
    return (yml or _FACE_PROM_YML).replace(_SLICE_ROLE, _SLICE_ROLE.replace(
        "role: endpointslice", f"role: {role}"))


def _per_pod_errors(yml):
    return [e for e in _check(consumed={}, jobs=gate.parse_scrape_jobs(yml),
                              services=[])["errors"] if "PLATFORM-PER-POD" in e]


def test_real_configmap_scrapes_every_platform_pod_once():
    job = _face_job(gate.load_repo_jobs(), "platform-components")
    assert job["sd_roles"] == ["endpointslice"]
    assert job["port_select"]
    assert gate._platform_per_pod(gate.load_repo_jobs()) == []


def test_the_label_face_scrapes_every_pod_once():
    """Control for the PER-POD tests below."""
    assert _per_pod_errors(_FACE_PROM_YML) == []
    assert _face_job(_face_jobs(), "platform-components")["port_select"]


@pytest.mark.parametrize("role", ["endpoints", "endpointslice"])
def test_the_address_capture_form_also_selects_one_port(role):
    yml = _with_role(role, _FACE_PROM_YML.replace(_SLICE_KEEP, _ADDRESS_KEEP))
    assert _per_pod_errors(yml) == []


def test_the_slice_port_meta_is_not_a_port_label_for_the_endpoints_role():
    """v1 endpoints has no __meta_kubernetes_endpointslice_port: comparing the
    annotation with it keeps nothing."""
    errors = _per_pod_errors(_with_role("endpoints"))
    assert len(errors) == 1 and "keepequal" in errors[0], errors


def test_a_service_role_platform_job_is_an_error():
    """`role: service` scrapes the Service address: one replica per scrape, a
    dead replica never reads up 0 (#3483)."""
    errors = _per_pod_errors(_with_role("service"))
    assert len(errors) == 1 and "role: service" in errors[0], errors


@pytest.mark.parametrize("second", ["service", "endpointslice", "endpoints"])
def test_a_platform_job_with_two_sd_configs_is_an_error(second):
    """sd_role keeps only the last entry; a second discovery (a `role: service`
    beside the slices, say) scrapes the pods again or one replica per scrape."""
    yml = _FACE_PROM_YML.replace(_SLICE_ROLE, _SLICE_ROLE + f"      - role: {second}\n")
    assert yml != _FACE_PROM_YML
    errors = _per_pod_errors(yml)
    assert len(errors) == 1 and "kubernetes_sd_configs" in errors[0], errors


def test_the_keepequal_operands_may_be_swapped():
    yml = _FACE_PROM_YML.replace(_SLICE_KEEP, """      - source_labels: [__meta_kubernetes_endpointslice_port]
        action: keepequal
        target_label: __meta_kubernetes_service_annotation_prometheus_io_port
""")
    assert _per_pod_errors(yml) == []
    yml = _FACE_PROM_YML.replace(_SLICE_KEEP, _ADDRESS_KEEP.replace(
        """      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]
        action: keepequal
        target_label: __tmp_scrape_port
""", """      - source_labels: [__tmp_scrape_port]
        action: keepequal
        target_label: __meta_kubernetes_service_annotation_prometheus_io_port
"""))
    assert _per_pod_errors(yml) == []


_OVERWRITE_TMP = """      - source_labels: [__meta_kubernetes_pod_name]
        target_label: __tmp_scrape_port
"""
_OVERWRITE_SLICE_PORT = """      - target_label: __meta_kubernetes_endpointslice_port
        replacement: "8080"
"""
_REWRITE_ADDRESS = """      - source_labels: [__address__, __meta_kubernetes_service_annotation_prometheus_io_port]
        target_label: __address__
        regex: ([^:]+)(?::\\d+)?;(\\d+)
        replacement: $1:$2
"""


@pytest.mark.parametrize("breakage", [
    "no_keepequal",              # the keep removed: one target per Service port
    "address_rewritten_before",  # __address__ forced to the annotated port first
    "address_rewritten_after",   # the kept target then scrapes another port
    "keepequal_on_other",        # keepequal against a label that is not the port
    "captured_label_overwritten",  # the captured port overwritten before the keep
    "slice_port_overwritten",    # the slice port meta overwritten before the keep
    "captured_label_dropped",    # labeldrop removes the captured port
])
def test_a_per_pod_platform_job_without_the_port_keep_is_an_error(breakage):
    face = _FACE_PROM_YML
    if breakage == "no_keepequal":
        yml = face.replace(_SLICE_KEEP, "")
    elif breakage == "address_rewritten_before":
        yml = face.replace(_SLICE_KEEP, _REWRITE_ADDRESS + _ADDRESS_KEEP)
    elif breakage == "address_rewritten_after":
        yml = face.replace(_SLICE_KEEP, _SLICE_KEEP + _REWRITE_ADDRESS)
    elif breakage == "keepequal_on_other":
        yml = face.replace(_SLICE_KEEP, _ADDRESS_KEEP.replace(
            "source_labels: [__address__]", "source_labels: [__meta_kubernetes_pod_name]"))
    elif breakage == "captured_label_overwritten":
        yml = face.replace(_SLICE_KEEP, _ADDRESS_KEEP.replace(
            """      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]""",
            _OVERWRITE_TMP + """      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]"""))
    elif breakage == "slice_port_overwritten":
        yml = face.replace(_SLICE_KEEP, _OVERWRITE_SLICE_PORT + _SLICE_KEEP)
    else:
        yml = face.replace(_SLICE_KEEP, _ADDRESS_KEEP.replace(
            """      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]""",
            """      - action: labeldrop
        regex: __tmp_.*
      - source_labels: [__meta_kubernetes_service_annotation_prometheus_io_port]"""))
    assert face != yml
    errors = _per_pod_errors(yml)
    assert len(errors) == 1 and "keepequal" in errors[0], errors


@pytest.mark.parametrize("regex,replacement,ok", [
    (r".+:(\d+)", "$1", True),
    (r".*:(\d+)", "${1}", True),
    (r"([^:]+):(\d+)", "$2", False),     # IPv6 `[fd00::1]:9598` does not match
    (r"(.+):\d+", "$1", False),          # captures the address, not the port
    (r"(.*)", "$1", False),
])
def test_captures_port(regex, replacement, ok):
    assert gate._captures_port({"regex": regex, "replacement": replacement}) is ok


# ── helm-service chart face (#1286) ───────────────────────────────────────
# The `helm-service` kind asserts only the JOB side: that some annotation-keep
# job keeps the platform scrape label in every namespace. That the chart
# actually RENDERS a Service carrying the annotation AND the label is ASSUMED —
# the gate never opens helm/.
#
# That blindness is deliberate, not laziness: pre-commit has no helm binary (the
# one helm-rendering hook is `stages: [manual]` because rendering the charts
# takes 1-2 min), and the repo's canonical template stripper
# (check_image_pin_capability.strip_helm_actions) DROPS whole-line template
# actions — so it would read threshold-exporter's
# `annotations:\n  {{- toYaml .Values.service.annotations | nindent 4 }}`
# as an EMPTY annotation map and produce a false DEAD on the very chart #1286
# was filed about.
#
# So the chart face is pinned HERE, by rendering. `helm` exists in CI (the
# pytest job installs it precisely so these tests stop
# silently skipping) and in the dev container; locally it skips.
_needs_helm = pytest.mark.needs_helm

# The helm-service families' specs: the charts their targets come from.
_HELM_SERVICE_CHARTS = {"helm/threshold-exporter", "helm/vector", "helm/tenant-api",
                        "helm/federation-gateway", "helm/federation-reconciler"}

# Rendered into a namespace no Prometheus job names, on purpose: since #1425 the
# install namespace is no premise, so a chart face that only held in one
# namespace would be the drift this catches.
_RENDER_NAMESPACE = "da-render-probe"

# Charts that refuse to render under bare defaults by design: each needs one
# operator choice that has nothing to do with its scrape Service. Rendered with
# the minimum that choice requires — tenant-api refuses until writeBack.mode is
# chosen (#2855) and needs a git repository in conf.d (#2903); the shared test
# baseline picks acknowledged direct mode + a pvc conf.d, adding no
# Service or annotation of its own; threshold-exporter refuses until
# thresholdConfig.configMaps names its shards (#4477, ADR-207). The minimum is
# the shared render baseline (tests/helm/_render_baseline.py).
sys.path.insert(0, str(REPO_ROOT / "tests" / "helm"))
from _render_baseline import baseline_args  # noqa: E402
import _helm  # noqa: E402

_RENDER_MINIMUM = {
    chart: baseline_args(REPO_ROOT / chart)
    for chart in ("helm/tenant-api", "helm/threshold-exporter")
}

# Charts whose scrape Service does NOT render under DEFAULT values, so the
# gate's REACHABLE verdict for that family currently rests on an operator
# opting in. EXIT-LOCKED: an entry that starts rendering must be deleted (the
# test below fails on it), so this map can only shrink.
# helm/vector left it in #1595: `metrics.enabled` now defaults to true, so its
# `-metrics` Service renders under defaults and the chart face is enforced by
# test_helm_service_charts_render_an_annotated_service_under_defaults. (Its
# `-log-projection-metrics` Service still needs logProjection.enabled — pinned
# when opted in by test_vectors_opt_in_services_carry_the_label_when_rendered.)
_KNOWN_UNRENDERED_UNDER_DEFAULTS: dict[str, str] = {}


def _helm_template(chart_rel: str, *extra: str) -> list[dict]:
    """Render a chart with its DEFAULT values (plus _RENDER_MINIMUM and *extra*)."""
    out = _helm.render(REPO_ROOT / chart_rel, "-n", _RENDER_NAMESPACE,
                       *_RENDER_MINIMUM.get(chart_rel, []), *extra, check=True)
    return [d for d in yaml.safe_load_all(out.stdout) if d]


def _scrape_services(docs: list[dict]) -> list[dict]:
    """Rendered Services carrying prometheus.io/scrape=true AND the platform
    scrape label — what `platform-components` keeps (#1425)."""
    hits = []
    for d in docs:
        if d.get("kind") != "Service":
            continue
        meta = d.get("metadata") or {}
        if ((meta.get("annotations") or {}).get(gate.SCRAPE_ANNOTATION) == "true"
                and (meta.get("labels") or {}).get(gate.PLATFORM_SCRAPE_LABEL)
                == gate.PLATFORM_SCRAPE_VALUE):
            hits.append(d)
    return hits


def test_every_helm_service_family_has_a_pinned_chart():
    """Exhaustiveness: adding a helm-service family forces a chart-face decision.

    Without this, a new `("foo_", "helm-service", "helm/foo")` row would inherit
    the REACHABLE-by-assumption verdict with nothing anywhere verifying that
    helm/foo ever renders a labelled, annotated Service. Runs without helm.
    """
    specs = {spec for _p, kind, spec in gate._FAMILY_TABLE if kind == "helm-service"}
    specs |= {spec for kind, spec in gate._FAMILY_EXACT.values()
              if kind == "helm-service"}
    assert specs == _HELM_SERVICE_CHARTS, (
        "helm-service family charts and the rendered chart faces disagree — "
        "add the new chart to _HELM_SERVICE_CHARTS (and, if it does not render a "
        f"Service under default values, to the ledger). Diff: "
        f"{specs ^ _HELM_SERVICE_CHARTS}")


@_needs_helm
def test_helm_service_charts_render_an_annotated_service_under_defaults():
    """#1286: the assumption the REACHABLE verdict rests on, actually checked.

    Renders each chart with DEFAULT values, into a namespace no job names, and
    requires a Service carrying prometheus.io/scrape=true AND the platform
    scrape label. Deleting either from the chart — the drift the gate cannot
    see — turns this red.
    """
    for chart in sorted(_HELM_SERVICE_CHARTS):
        if chart in _KNOWN_UNRENDERED_UNDER_DEFAULTS:
            continue
        hits = _scrape_services(_helm_template(chart))
        assert hits, (
            f"{chart} renders no Service carrying {gate.SCRAPE_ANNOTATION}=true and "
            f"{gate.PLATFORM_SCRAPE_LABEL}={gate.PLATFORM_SCRAPE_VALUE} under "
            "default values, but the gate classifies that family REACHABLE on "
            "the assumption that it does. Either restore the chart's scrape "
            "annotation and label, or — when default-off rendering is "
            "deliberate — add the namespace to _KNOWN_UNRENDERED_UNDER_DEFAULTS "
            "with a reason. ⛔ Do NOT reach for KNOWN_UNKNOWN_SOURCE while the "
            "family is still in _FAMILY_TABLE: classify() resolves the family "
            "BEFORE any ledger lookup, so the metric keeps classifying "
            "REACHABLE and the ledger row trips the exit-lock's STALE-EXEMPTION "
            "instead. Ledgering is only correct after the helm-service family "
            "entry itself is removed or reclassified.")


@_needs_helm
def test_known_unrendered_charts_are_exit_locked():
    """The ledger may only shrink: a chart listed as not-rendering that starts
    rendering must be removed, so the exemption cannot outlive its reason."""
    for chart, reason in sorted(_KNOWN_UNRENDERED_UNDER_DEFAULTS.items()):
        hits = _scrape_services(_helm_template(chart))
        assert not hits, (
            f"{chart} NOW renders a labelled, scrape-annotated Service under "
            f"default values — delete the '{chart}' row from "
            f"_KNOWN_UNRENDERED_UNDER_DEFAULTS so the chart face is enforced "
            f"instead of exempted. Recorded reason was: {reason}")


@_needs_helm
def test_vectors_opt_in_services_carry_the_label_when_rendered():
    """Under DEFAULTS only `-metrics` renders (the log-projection Service needs
    logProjection.enabled). Once an operator opts in, both Vector Services must be
    ones `platform-components` keeps — otherwise opting in would still yield zero series, by label this
    time rather than by namespace (#1425)."""
    docs = _helm_template(
        "helm/vector", "--set", "metrics.enabled=true",
        "--set", "logProjection.enabled=true",
        "--set", "logProjection.state.namespace=tenant-api",
        "--set", "logProjection.confd.namespace=monitoring",
        "--set", "logProjection.generator.image.tag=v9.9.9")
    names = sorted(d["metadata"]["name"] for d in _scrape_services(docs))
    assert names == ["vector-log-projection-metrics", "vector-metrics"], names


def test_exact_family_does_not_swallow_other_charts_tenant_metrics():
    """⛔ Hazard pin: the tenant_* series are routed by EXACT NAME, never by a
    `tenant_` prefix.

    tenant_metadata_info / tenant_expected_exporter are threshold-exporter's;
    tenant_federation_requests_total / tenant_log_query_requests_total are the
    federation gateway's audit sidecar's (#1595 D1b). A `tenant_` prefix would
    hand one component's series to the other's Service. If a future author
    "simplifies" the exact rows into a prefix, this test must go red.
    """
    assert not [p for p, _k, _s in gate._FAMILY_TABLE if "tenant_".startswith(p) or p == "tenant_"]
    expected = {"tenant_metadata_info": gate.THRESHOLD_EXPORTER_CHART,
                "tenant_expected_exporter": gate.THRESHOLD_EXPORTER_CHART,
                "tenant_federation_requests_total": gate.FEDERATION_GATEWAY_CHART,
                "tenant_log_query_requests_total": gate.FEDERATION_GATEWAY_CHART}
    for m, chart in expected.items():
        assert gate._resolve_family(m) == (m, "helm-service", chart), (m, gate._resolve_family(m))
    # an unlisted tenant_* name routes nowhere — it is not swallowed by a prefix
    assert gate._resolve_family("tenant_something_new_total") is None


def test_exact_family_beats_prefix_family(monkeypatch):
    """Exact-name routing must win over prefix routing — an exact row exists
    precisely because the name's prefix belongs to a different component."""
    assert gate._resolve_family("vector_probe_series") == (
        "vector_", "helm-service", gate.VECTOR_CHART)
    monkeypatch.setitem(gate._FAMILY_EXACT, "vector_probe_series",
                        ("static", "prometheus"))
    assert gate._resolve_family("vector_probe_series") == (
        "vector_probe_series", "static", "prometheus")


def test_vector_family_reachable_via_the_platform_label():
    result = _check(
        consumed={"vector_buffer_discarded_events_total": {"p::VectorBufferEventsDropped"}},
        jobs=_face_jobs(), services=[])
    cls, reason = result["classes"]["vector_buffer_discarded_events_total"]
    assert cls == gate.REACHABLE
    # The helm-service reason must disclose that only the JOB side was checked,
    # and point at what DOES pin the chart face (#1286) rather than leaving the
    # reader to assume nothing does. It deliberately no longer carries the
    # federation-plane note: that is a vector_-specific scope boundary (module
    # docstring), not a property of the helm-service kind, and printing it on
    # every helm-service family misattributed it to all of them.
    assert "chart face not read here" in reason, reason
    assert "test_check_scrape_reachability" in reason, reason
    assert gate.VECTOR_CHART in reason and "every namespace" in reason, reason


# ── UNKNOWN-SOURCE + exit-lock ────────────────────────────────────────────

def test_new_unknown_source_is_an_error():
    result = _check(consumed={"somepack_brand_new_metric": {"x::A"}},
                    jobs=_pre_fix_jobs(), services=[])
    assert any("NEW-UNKNOWN-SOURCE" in e and "somepack_brand_new_metric" in e
               for e in result["errors"]), result["errors"]


def test_ledgered_unknown_source_is_info_only():
    result = _check(
        consumed={"somepack_helm_only_metric": {"p::SomeAlert"}},
        jobs=_pre_fix_jobs(), services=[],
        known_unknown={"somepack_helm_only_metric": "helm-only (#1203)"})
    assert result["errors"] == []
    assert any("somepack_helm_only_metric" in i for i in result["infos"])


def test_ledger_entry_no_longer_demanded_is_stale():
    result = _check(consumed={}, jobs=_pre_fix_jobs(), services=[],
                    known_unknown={"somepack_helm_only_metric": "helm-only"})
    assert any("STALE-EXEMPTION" in e and "demands it" in e
               for e in result["errors"]), result["errors"]


def test_ledger_entry_that_got_pinned_is_stale():
    """A ledgered metric that now classifies (e.g. its family got pinned in
    _FAMILY_TABLE) must leave the ledger — the exit-lock forces shrinkage."""
    result = _check(
        consumed={"da_log_projection_empty_fallback": {"p::LogProjectionEmptyFallback"}},
        jobs=_pre_fix_jobs(), services=[],
        known_unknown={"da_log_projection_empty_fallback": "stale ledger row"})
    assert any("STALE-EXEMPTION" in e and "got pinned" in e
               for e in result["errors"]), result["errors"]


# ── scope: what is delegated to kube-prometheus (#5089) ───────────────────

@pytest.mark.parametrize("metric,group", [
    ("node_cpu_seconds_total", "host"),
    ("node_filesystem_avail_bytes", "host"),
    ("apiserver_request_total", "control-plane"),
    ("etcd_server_has_leader", "control-plane"),
    ("kubelet_running_pods", "control-plane"),
    ("kube_node_spec_unschedulable", "cluster-object"),
    ("kube_persistentvolume_status_phase", "cluster-object"),
    # the tenant's own objects, whose names start like a delegated family's
    ("kubelet_volume_stats_available_bytes", None),
    ("kube_persistentvolumeclaim_status_phase", None),
    ("kube_pod_status_ready", None),
    ("container_cpu_usage_seconds_total", None),
    ("rabbitmq_node_mem_used", None),
])
def test_a_family_is_delegated_by_its_longest_prefix(metric, group):
    assert gate._lib_delegated_metrics.delegated_group(metric) == group
    assert group is None or group in gate._lib_delegated_metrics.DELEGATED_GROUPS


def test_a_delegated_metric_is_out_of_scope_even_when_a_job_admits_it():
    """kube_node_spec_unschedulable is REACHABLE (kube-state-metrics is
    scraped), so only the scope check can refuse it."""
    jobs, services = gate.load_repo_jobs(), gate.load_repo_services()
    metric = "kube_node_spec_unschedulable"
    assert gate.classify(metric, jobs, services)[0] == gate.REACHABLE
    errors = _check({metric: {"p::A"}}, jobs, services)["errors"]
    assert [e for e in errors if e.startswith("OUT-OF-SCOPE") and metric in e], errors
    named = _check({metric: {"p::A"}}, jobs, services, delegated_reads={metric: ("因", "why")})
    assert named["errors"] == []


def test_an_unscraped_delegated_metric_is_told_as_scope_not_as_unknown_source():
    """`node_*` has no scrape job here; told to "pin the family", an author
    would add one. The scope error is the only one."""
    errors = _check({"node_load1": {"p::A"}}, gate.load_repo_jobs(),
                    gate.load_repo_services())["errors"]
    assert len(errors) == 1 and errors[0].startswith("OUT-OF-SCOPE"), errors


def test_the_scope_does_not_bind_rules_compiled_from_tenant_alerts():
    jobs, services = gate.load_repo_jobs(), gate.load_repo_services()
    metric = "kube_node_spec_unschedulable"
    tenant = {"rule-packs/recipes/examples/rule-pack-custom-alerts.yaml::custom:metric:x"}
    for path in (c.partition("::")[0] for c in tenant):
        assert (Path(__file__).resolve().parents[2] / path).is_file(), path
    assert _check({metric: tenant}, jobs, services)["errors"] == []
    errors = _check({metric: tenant | {"rule-packs/rule-pack-kubernetes.yaml::A"}},
                    jobs, services)["errors"]
    assert len(errors) == 1 and errors[0].startswith("OUT-OF-SCOPE"), errors
    assert "rule-pack-kubernetes" in errors[0] and "custom-alerts" not in errors[0]
    alike = "rule-packs/rule-pack-foo-custom-alerts.yaml::A"
    assert _check({metric: {alike}}, jobs, services)["errors"], alike


def test_a_delegated_read_no_rule_makes_is_stale():
    errors = _check({}, gate.load_repo_jobs(), gate.load_repo_services(),
                    delegated_reads={"kube_node_info": ("因", "why")})["errors"]
    assert [e for e in errors if "STALE-EXEMPTION" in e and "kube_node_info" in e], errors


# ── leaf boundary ─────────────────────────────────────────────────────────

def test_only_recording_outputs_and_manufactured_series_are_not_leaves():
    """The leaf boundary drops recording-rule outputs and the two series
    Prometheus manufactures — nothing else.

    user_* / da_* used to be dropped here too as "conf.d-synthesised" (#1285).
    That is a claim about a series' VALUE, not about how it reaches Prometheus,
    and it hid 13 metrics from the only gate that asks whether their target is
    scrapeable at all — so they are leaves now.
    """
    leaves = gate.leaf_metrics(
        {"user_threshold": {"a"}, "da_config_event": {"b"}, "up": {"c"},
         "ALERTS": {"g"}, "tenant:mysql_connection_usage:ratio": {"d"},
         "produced_by_tree": {"e"}, "mysql_up": {"f"}},
        outputs={"produced_by_tree"})
    assert set(leaves) == {"mysql_up", "user_threshold", "da_config_event"}


# ── what a rule reads: Prometheus' parse tree (#4219) ─────────────────────
# Each shape below needed a patch to the text extractor this gate used to run
# (a metric before `)` or `,`, bare absent(), grouping labels and keywords,
# compact comparisons, matcher names, capitalised names). The parse tree
# reads them all with no patch; these pin that the gate's reading does.

@pytest.mark.parametrize("expr,want", [
    ("(time() - da_config_last_reload_complete_unixtime_seconds) > 600",
     ["da_config_last_reload_complete_unixtime_seconds"]),
    ("absent(federation_revocation_last_reconcile_timestamp_seconds)",
     ["federation_revocation_last_reconcile_timestamp_seconds"]),
    ('max without (instance, pod) (da_log_projection_empty_fallback{job="x"}) > 0',
     ["da_log_projection_empty_fallback"]),
    ("vector(1)", []),
    ("mysql_up==0", ["mysql_up"]),
    ("a==bool b", ["a", "b"]),
    ('kube_pod_status_ready{condition=~"t.*"}!=0', ["kube_pod_status_ready"]),
    ("rate(foo_total[5m])*100", ["foo_total"]),
    ('label_replace(rabbitmq_node_mem_alarm, "a", "b", "", "")', ["rabbitmq_node_mem_alarm"]),
    ("ClickHouseMetrics_TCPConnection > 0", ["ClickHouseMetrics_TCPConnection"]),
])
def test_what_a_rule_reads_comes_from_the_parse_tree(expr, want):
    assert gate._lib_consumer_read.promql_metric_names([expr], raise_refused=True) == [want]


def test_the_alert_series_are_manufactured_not_leaves():
    """#4219: ALERTS / ALERTS_FOR_STATE are read now (a capitalised name was
    skipped); Prometheus writes them, so neither is a scrape leaf."""
    leaves = gate.leaf_metrics({"ALERTS": {"a"}, "ALERTS_FOR_STATE": {"b"}, "x": {"c"}},
                               outputs=set())
    assert set(leaves) == {"x"}


# ── the CLI exit-code contract (main), independent of the real artifacts ──

def test_main_without_ci_is_report_only(monkeypatch):
    monkeypatch.setattr(gate, "run_check",
                        lambda: {"errors": ["some drift"], "infos": [],
                                 "classes": {}, "counts": {}})
    assert gate.main([]) == gate.EXIT_OK


def test_main_ci_fails_on_errors(monkeypatch):
    monkeypatch.setattr(gate, "run_check",
                        lambda: {"errors": ["a breach"], "infos": [],
                                 "classes": {}, "counts": {}})
    assert gate.main(["--ci"]) == gate.EXIT_VIOLATION


def test_main_ci_passes_when_clean(monkeypatch):
    monkeypatch.setattr(gate, "run_check",
                        lambda: {"errors": [], "infos": ["5 ledgered"],
                                 "classes": {}, "counts": {}})
    assert gate.main(["--ci"]) == gate.EXIT_OK


def test_a_refused_manifest_is_named_not_skipped(tmp_path):
    """#3426: a manifest kubectl's reading refuses used to be skipped (its
    Services silently missing); every one is named now, with its reason."""
    good = tmp_path / "svc.yaml"
    good.write_text("apiVersion: v1\nkind: Service\nmetadata:\n  name: s\n", encoding="utf-8")
    bad = tmp_path / "bad.yaml"
    bad.write_text("apiVersion: v1\nkind: Service\n---\n- not an object\n", encoding="utf-8")
    nokind = tmp_path / "nokind.yaml"
    nokind.write_text("metadata: {name: x}\n", encoding="utf-8")
    with pytest.raises(gate._lib_consumer_read.InputRefused) as exc:
        gate.parse_services([good, bad, nokind])
    assert "2 manifest(s)" in str(exc.value)
    lines = exc.value.stderr_lines
    assert any(str(bad) in ln and "the document is array" in ln for ln in lines), lines
    assert any(str(nokind) in ln and "it has no `kind`" in ln for ln in lines), lines
    assert gate.parse_services([good]) == [
        {"name": "s", "namespace": None, "annotations": {}, "labels": {}}]


def test_a_crashed_da_crdecode_is_raised_not_a_skipped_file(tmp_path, monkeypatch):
    """#3407 review: a da-crdecode that crashes (a Go panic exits 2 with stderr, as a
    refusal does) is no answer about the file, so it is raised (a caller
    error in `main`) — never a manifest silently missing its Services."""
    svc = tmp_path / "svc.yaml"
    svc.write_text("apiVersion: v1\nkind: Service\nmetadata:\n  name: s\n", encoding="utf-8")
    fake = tmp_path / "fake-da-crdecode"
    fake.write_text("#!/bin/sh\necho 'panic: boom' >&2\nexit 2\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("DA_CRDECODE_BINARY", str(fake))
    with pytest.raises(gate._lib_consumer_read.ConsumerReadError) as exc:
        gate.parse_services([svc])
    assert not isinstance(exc.value, gate._lib_consumer_read.InputRefused)


# ── ADR-401 / #4097: which cluster a Prometheus is in ────────────────────────
@pytest.mark.parametrize("text, ok", [
    ("global:\n  external_labels:\n    da_cluster: c1\n", True),
    ("global:\n  external_labels:\n    cluster: c1\n    da_cluster: c1\n", True),
    ("global:\n  external_labels:\n    cluster: c1\n", False),
    ("global:\n  external_labels:\n    da_cluster: ''\n", False),
    ("global:\n  scrape_interval: 15s\n", False),
    ("scrape_configs:\n  - job_name: x\n    relabel_configs:\n"
     "      - target_label: da_cluster\n        replacement: c1\n", False),
], ids=["set", "next-to-cluster", "only-cluster", "empty", "no-external-labels", "a-scrape-step-is-not-it"])
def test_a_prometheus_says_which_cluster_it_is_in(text, ok):
    errors = gate.external_label_errors(text)
    assert (errors == []) == ok
    if not ok:
        assert len(errors) == 1 and errors[0].startswith("CLUSTER-IDENTITY:")


@pytest.mark.parametrize("value, ok", [("db-a", False), ("", True), (None, True)],
                         ids=["set", "empty-is-no-label", "absent"])
def test_external_labels_may_not_write_tenant(value, ok):
    """#4434: an external label is on every alert Prometheus sends, so
    `tenant` there puts a tenant on every platform alert."""
    text = "global:\n  external_labels:\n    da_cluster: c1\n"
    if value is not None:
        text += f"    {gate._lib_metric_sources.TENANT_LABEL}: '{value}'\n"
    errors = gate.external_label_errors(text)
    assert (errors == []) == ok, errors
    if not ok:
        assert len(errors) == 1 and errors[0].startswith("EXTERNAL-TENANT:"), errors


def test_the_gate_itself_reports_an_external_tenant(monkeypatch):
    text = gate.load_repo_prometheus_text()
    planted = text.replace("da_cluster: lab", "da_cluster: lab\n    tenant: db-a")
    assert planted != text
    monkeypatch.setattr(gate, "load_repo_prometheus_text", lambda: planted)
    assert [e for e in gate.run_check(consumed={}, outputs=set(), services=[])["errors"]
            if e.startswith("EXTERNAL-TENANT:")]


def test_the_cluster_label_is_spelled_as_the_rule_side_reads_it():
    import check_cluster_identity
    assert gate.CLUSTER_LABEL == check_cluster_identity.CLUSTER_LABEL


def test_the_shipped_prometheus_config_says_its_cluster():
    text = gate.load_repo_prometheus_text()
    assert gate.external_label_errors(text) == []
    # … and nothing writes it at scrape time: one place, not five
    assert "target_label: da_cluster" not in text


def test_the_gate_itself_reports_a_missing_cluster_identity(monkeypatch):
    """On the gate's run path, for the repo's own config and for one passed in."""
    result = gate.run_check(consumed={}, outputs=set(), jobs=[], services=[],
                            prom_text="global:\n  scrape_interval: 15s\n")
    assert [e for e in result["errors"] if e.startswith("CLUSTER-IDENTITY:")]
    assert not [e for e in gate.run_check(consumed={}, outputs=set(), services=[])["errors"]
                if e.startswith("CLUSTER-IDENTITY:")]
    bare = gate.load_repo_prometheus_text().replace("da_cluster: lab", "zone: lab")
    assert bare != gate.load_repo_prometheus_text()
    monkeypatch.setattr(gate, "load_repo_prometheus_text", lambda: bare)
    assert [e for e in gate.run_check(consumed={}, outputs=set(), services=[])["errors"]
            if e.startswith("CLUSTER-IDENTITY:")]


# ── #4137: what label flow is told about tenant, held to the scrape ─────────

def _may_write_tenant(raw_job: dict) -> list[str]:
    """Every way the job (Prometheus' reading of its scrape_config) could put
    `tenant` on a series: a replace writing it (target or metric relabel), a
    labelmap (it writes whatever label names its regex yields — a node or
    Service label named `tenant` included), honor_labels (the target's own)."""
    found = []
    if raw_job.get("honor_labels"):
        found.append("honor_labels")
    for key in ("relabel_configs", "metric_relabel_configs"):
        for rc in raw_job.get(key) or []:
            action = rc.get("action", "replace")
            if action in ("replace", "lowercase", "uppercase") and rc.get("target_label") == "tenant":
                found.append(f"{key}: {action} into tenant")
            elif action == "labelmap":
                found.append(f"{key}: labelmap {rc.get('regex')}")
    return found


def test_families_told_without_tenant_are_scraped_by_jobs_that_cannot_write_it():
    """`tenant_presence` answers "without" for the static, service and
    name-filtered families (cAdvisor and the kubelet's volume stats, #4178);
    every job that admits one (the gate's own admission) must have no way to
    write tenant, or label flow would call a kept tenant dropped — and, the
    other way, a job learning to write it must move the family off "without"."""
    import _lib_consumer_read
    ms = gate._lib_metric_sources
    raw = {sc["job_name"]: sc for sc in
           _lib_consumer_read.prometheus_config(gate.load_repo_prometheus_text())["scrape_configs"]}
    jobs, services = gate.load_repo_jobs(), gate.load_repo_services()
    rows = [(k, kind, spec) for k, kind, spec in ms.FAMILY_TABLE]
    rows += [(k, kind, spec) for k, (kind, spec) in ms.FAMILY_EXACT.items()]
    checked = 0
    for key, kind, spec in rows:
        sample = key + "x" if key.endswith("_") else key
        if kind == "helm-service" and ms.declared_family(spec, sample) is not None:
            continue  # its chart's source answers: the next test judges it (#4387)
        told_without = ms.tenant_presence(sample) == "without"
        assert told_without == (kind in ("static", "service", "name-filtered", "compiled")), (key, kind)
        if not told_without or kind == "compiled":  # recorded, no job to judge
            continue
        if kind == "static":
            admitting = [j for j in jobs if j["job"] == spec and j["static"]]
        elif kind == "name-filtered":
            admitting = [j for j in jobs if j["job"] == spec]
        else:
            ns, name = spec
            svc = next(s for s in services if s["namespace"] == ns and s["name"] == name)
            admitting = [j for j in jobs if gate._service_admitted(svc, j)]
        assert admitting, f"{key}: no job admits it — the fact speaks of nothing"
        for j in admitting:
            assert _may_write_tenant(raw[j["job"]]) == [], (key, j["job"])
            checked += 1
    assert checked >= 5  # prometheus, alertmanager, kube-state-metrics, the two kubelet jobs


def test_a_charts_families_told_without_tenant_are_scraped_by_jobs_that_cannot_write_it():
    """#4387: a helm-service family is "without" exactly when its chart's Go
    source declares its labels and `tenant` is not among them (the generated
    metric_labels.json). That holds only while every job keeping the charts'
    Services has no way to write tenant itself — a job learning to must move
    these families back to "taken to carry it"."""
    import _lib_consumer_read
    ms = gate._lib_metric_sources
    raw = {sc["job_name"]: sc for sc in
           _lib_consumer_read.prometheus_config(gate.load_repo_prometheus_text())["scrape_configs"]}
    # A chart's Service as the gate sees it, in the namespaces it is installed
    # into: a tenant's (the case a tenant-scoped job could reach) and the
    # platform's. Every job that could keep it — Service-face roles exactly,
    # pod/endpoint roles conservatively — must have no way to write tenant.
    keeping = set()
    for ns in ("db-a", "monitoring"):
        svc = {"namespace": ns, "name": "chart", "annotations": {gate.SCRAPE_ANNOTATION: "true"},
               "labels": {gate.PLATFORM_SCRAPE_LABEL: gate.PLATFORM_SCRAPE_VALUE}}
        keeping |= {j["job"] for j in gate.load_repo_jobs() if gate._may_keep_platform_service(svc, j)}
    assert keeping, "no job keeps the platform Services — the fact speaks of nothing"
    for job in sorted(keeping):
        assert _may_write_tenant(raw[job]) == [], job
    told = 0
    for chart, families in ms.declared_labels().items():
        for name, entry in families.items():
            labels = entry["labels"]
            fam = ms.resolve_family(name)
            if fam is None or fam[1:] != ("helm-service", chart):
                continue  # a family the table routes to no chart, or another one: not this answer
            want = "without" if labels is not None and ms.TENANT_LABEL not in labels else None
            assert ms.tenant_presence(name) == want, (chart, name, labels)
            told += want == "without"
    assert told >= 20  # threshold-exporter's da_config_* and tenant-api's tenant_api_*


def test_a_family_the_source_does_not_spell_out_is_taken_to_carry_tenant():
    """#4387: null labels (a label set built at run time), a family no source
    declares, and a family declaring `tenant` are never "without"."""
    ms = gate._lib_metric_sources
    exporter = ms.declared_labels()[ms.THRESHOLD_EXPORTER_CHART]
    assert exporter["user_threshold"]["labels"] is None
    assert ms.tenant_presence("user_threshold") is None
    assert "tenant" in exporter["da_tenant_metrics_over_limit"]["labels"]
    assert ms.tenant_presence("da_tenant_metrics_over_limit") is None
    assert ms.tenant_presence("da_generator_judgement_peak_rss_bytes") is None  # Python, not in the table
    assert ms.tenant_presence("da_config_defaults_shadowed_total") == "without"
    # a histogram's series resolve to their family; a gauge writes no _count
    assert exporter["da_config_reload_duration_seconds"]["type"] == "histogram"
    assert ms.tenant_presence("da_config_reload_duration_seconds_bucket") == "without"
    assert exporter["da_config_unreadable_files"]["type"] == "gauge"
    assert ms.tenant_presence("da_config_unreadable_files_count") is None


def test_the_one_job_told_to_carry_tenant_writes_it_on_every_target():
    """label_flow tells da-read that every target of TENANT_EXPORTER_JOB
    carries tenant (its `up`, `scrape_*`, `go_*` …): the job writes it from
    the namespace, which a target always has."""
    ms = gate._lib_metric_sources
    job = next(j for j in gate.load_repo_jobs() if j["job"] == ms.TENANT_EXPORTER_JOB)
    assert job["writes_tenant"]
    import _lib_consumer_read
    raw = next(sc for sc in _lib_consumer_read.prometheus_config(gate.load_repo_prometheus_text())["scrape_configs"]
               if sc["job_name"] == ms.TENANT_EXPORTER_JOB)
    writes = [rc for rc in raw.get("relabel_configs") or []
              if rc.get("action", "replace") == "replace" and rc.get("target_label") == "tenant"]
    assert [rc.get("source_labels") for rc in writes] == [["__meta_kubernetes_namespace"]]


def test_a_per_target_or_alert_series_is_never_taken_to_carry_tenant():
    """`up`, Prometheus' per-scrape series, the client libraries' families
    and the alert series are no family of any one source (#4137 review)."""
    ms = gate._lib_metric_sources
    for name in ("up", "scrape_samples_scraped", "go_goroutines", "process_open_fds",
                 "promhttp_metric_handler_requests_total", "net_conntrack_dialer_conn_failed_total"):
        assert ms.tenant_presence(name) == "by-job", name
    for name in ("ALERTS", "ALERTS_FOR_STATE"):
        assert ms.tenant_presence(name) == "unknown", name
    for name in ("mysql_up", "user_threshold", "my_own_app_total"):
        assert ms.tenant_presence(name) is None, name


def test_labelmap_adjacent_captures_make_one_wildcard():
    """相鄰的 capture 併成一個切點：結果與逐一切相同，且大量重複的
    `$1` 不會讓比對式連串 `.*` 而回溯（labelmap 的 replacement）。"""
    rc = {"action": "labelmap", "regex": "foo_(.+)"}
    assert gate._rewrites({**rc, "replacement": "copied_$1"}, "namespace") is False
    assert gate._rewrites({**rc, "replacement": "${1}${2}"}, "namespace") is True
    many = {**rc, "replacement": "${1}" * 40 + "_x"}  # `$1_x` would name `1_x`
    assert gate._rewrites(many, "namespace") is False
    assert gate._rewrites(many, "pod_x") is True


@pytest.mark.parametrize("rc,label,may", [
    # one capture between literal text: the name written is the capture
    ({"action": "labelmap", "regex": "foo_(bar)"}, "namespace", False),
    ({"action": "labelmap", "regex": "__meta_kubernetes_pod_label_(.+)"}, "namespace", True),
    ({"action": "labelmap", "regex": "x_(pod|node)"}, "pod", True),
    # two captures, or a replacement that is not the capture: as spelt
    ({"action": "labelmap", "regex": "x_(.*)_(.*)", "replacement": "$1$2"}, "pod", True),
    ({"action": "labelmap", "regex": "x_(.*)", "replacement": "copied_$1"}, "pod", False),
    # a templated target_label is a writer when it can spell the label
    ({"source_labels": ["a"], "target_label": "p${1}od"}, "pod", True),
    ({"source_labels": ["a"], "target_label": "x_${1}"}, "pod", False),
    # comparisons and filters never write
    ({"action": "keepequal", "source_labels": ["a"], "target_label": "pod"}, "pod", False),
    ({"action": "keep", "source_labels": ["pod"], "regex": ".+"}, "pod", False),
    # RE2 reads `{,1}` as text, Python as a repetition: may remove (review)
    ({"action": "labelkeep", "regex": "namespac{,1}e|__.*"}, "namespace", True),
    ({"action": "labelkeep", "regex": "namespace|__.*"}, "namespace", False),
    # an action this gate does not know may write anything
    ({"action": "rename", "target_label": "x"}, "pod", True),
])
def test_rewrites_reads_what_a_step_may_write(rc, label, may):
    """#4883: the standard tail's writer predicate (R1 / R2)."""
    assert gate._rewrites(rc, label) is may


@pytest.mark.parametrize("rc,writes", [
    ({"action": "labelmap", "regex": "__meta_kubernetes_service_label_(.+)"}, False),
    ({"action": "labelmap", "regex": "__meta_kubernetes_pod_annotation_(.*)",
      "replacement": "${1}"}, False),
    ({"action": "labelmap", "regex": "__meta_kubernetes_pod_label_(.+)",
      "replacement": "__meta_kubernetes_$1"}, True),
    ({"action": "labelmap", "regex": "x_(.+)"}, True),
    ({"source_labels": ["a"], "target_label": "__meta_kubernetes_namespace"}, True),
    ({"source_labels": ["a"], "target_label": "${1}_meta_x"}, True),
    ({"source_labels": ["a"], "target_label": "tenant"}, False),
    ({"action": "labeldrop", "regex": "__meta_.+"}, False),
])
def test_writes_meta_spares_only_the_kubernetes_labelmap(rc, writes):
    """#4883 R4: a step that may write a `__meta_…` label could feed a copy."""
    assert gate._writes_meta(rc) is writes
