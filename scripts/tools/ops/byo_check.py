#!/usr/bin/env python3
"""byo_check.py — BYO Prometheus & Alertmanager integration verification.

Automates the manual curl + jq verification steps documented in:
  - byo-prometheus-integration.md: Steps 1-3 + End-to-End checklist
  - byo-alertmanager-integration.md: step 4

Usage:
  # Check BYO Prometheus integration (Steps 1-3)
  python3 byo_check.py prometheus \
    --prometheus http://localhost:9090

  # Check BYO Alertmanager integration
  python3 byo_check.py alertmanager \
    --alertmanager http://localhost:9093

  # Check both
  python3 byo_check.py all \
    --prometheus http://localhost:9090 \
    --alertmanager http://localhost:9093

  # JSON output for CI
  python3 byo_check.py all --json
"""

import os
import re
import sys

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, '..'))  # Repo subdir layout
from _lib_io import add_prometheus_arg, prometheus_url  # noqa: E402
from _lib_validation import url_type  # noqa: E402
from _lib_prometheus import probe_health  # noqa: E402
from _lib_exitcodes import add_json_arg  # noqa: E402  (--json, one definition)
# #3133: every answer is checked by the lib (prometheus_instant's shape
# check, one count reading); a query not answered is a failed check, never
# a missing one or an advisory.
from _lib_prometheus import (  # noqa: E402
    QueryError, alertmanager_alerts, alertmanager_silences, alertmanager_status,
    collapse_replicas, instant_or_error, prometheus_rules, prometheus_status_config,
    vector_count, vector_sample)
# #4097: the one reading of the running config's cluster identity
# (federation_check's — no second reader here).
from _lib_cluster_identity import (  # noqa: E402
    CLUSTER_IDENTITY_LABEL, CLUSTER_IDENTITY_UNSET, NotAConfigRendering, cluster_identity,
    external_labels)
from _lib_exitcodes import partial_answer  # noqa: E402
import _lib_checks  # noqa: E402  (the checklist's exit rule and rendering)
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_i18n import i18n_text  # noqa: E402
# #1132 structural check is the SINGLE implementation in _grar_validate.py (the
# generator's fail-closed invariant); reuse it here so the BYO runtime check and
# the generation-time guard can never disagree on "is this equal-label gated".
from _grar_validate import find_ungated_equal_label_inhibits  # noqa: E402
# #3206 (ADR-203 §12): the running config is read as Alertmanager loads it.
import _lib_consumer_read  # noqa: E402
# #4434: the one judgement of `tenant` among the external labels.
import _lib_metric_sources  # noqa: E402

# The orchestrator's one query call: (rows, None) or (None, why).
query_prometheus = instant_or_error

#: Step 2: the exporter's targets, selected as the platform alerts select them
#: (ThresholdExporterAbsent / Down / TooFewReplicas read `up{job="<Service name>"}`).
#: A scrape job that leaves `job` as its own name yields no such series, so it
#: fails here instead of passing a looser match while the alerts break (#4582).
(THRESHOLD_EXPORTER_JOB,) = _lib_metric_sources.CHART_SERVICEMONITOR_JOBS[
    _lib_metric_sources.THRESHOLD_EXPORTER_CHART]
THRESHOLD_EXPORTER_UP_QUERY = f'up{{job="{THRESHOLD_EXPORTER_JOB}"}}'
#: ThresholdExporterTooFewReplicas fires below this many `up == 1` series; a
#: scrape of the Service address shows as one (#4582). Pinned to the alert by
#: tests/ops/test_byo_check.py.
THRESHOLD_EXPORTER_MIN_REPLICAS = 2

#: Step 3: the rule group names of the shipped rule packs (rule-packs/
#: rule-pack-*.yaml), matched exactly. A keyword match on the name missed the
#: groups without a pack prefix (tenant-liveness, federation-audit, …) and
#: counted a customer's own group whose name held a pack word. The image does
#: not carry every pack, so the set is GENERATED into _rule_packs_generated
#: (`make rulepack-regen`; the threshold-registry-check hook fails while it
#: is stale); tests/ops/test_byo_check.py holds it equal to the packs' groups.
from _rule_packs_generated import SHIPPED_RULE_GROUPS as DA_RULE_GROUPS  # noqa: E402

#: Step 2b: how many user_threshold rows the exporter serves, replica-independent.
THRESHOLD_ROWS_QUERY = f"count({collapse_replicas('user_threshold')})"


# ---------------------------------------------------------------------------
# Pure judge helpers (da-tools ROI refactor W5). Each takes a query result that
# the orchestrator already fetched (+ its error) and returns the check dict —
# NO IO, NO side effects. check_prometheus() stays the orchestrator: it issues
# the queries and appends what these return, keeping the control flow that must
# NOT change (Step-0 early return, Step-1 fallback query, Step-4/5 follow-up
# query gating). Behavior is byte-identical to the pre-refactor inline judges —
# the #452/#737 caller_error classification and every pass/warn/fail/skip
# boundary are preserved verbatim.
# ---------------------------------------------------------------------------
def _query_failed(check, err):
    """The check a query that was not answered produces (#452/#737: a
    caller error, exit 2; #3133: on every step, never left out or a warn)."""
    return {
        "check": check,
        "status": "fail",
        "caller_error": True,
        "detail": f"Query failed: {err[:60]}",
    }


def _count(check, results):
    """``(count, None)`` — None for an empty answer — or ``(None, check)``
    when the sample is not a finite count (#3133; it used to crash)."""
    try:
        return vector_count(results), None
    except QueryError as exc:
        return None, _query_failed(check, str(exc))


def _judge_reachable(err):
    """Judge Step 0 (prometheus_reachable) from the /-/healthy probe.

    `err` is the health-probe failure (an error string from `probe_health`,
    historically the raised exception — only its str() is used), or None on
    success.
    The orchestrator owns the actual probe call AND the early return (Prometheus
    down → append this fail then stop); this only forms the check dict.
    """
    if err is None:
        return {
            "check": "prometheus_reachable",
            "status": "pass",
            "detail": "Prometheus is healthy",
        }
    return {
        "check": "prometheus_reachable",
        "status": "fail",
        "caller_error": True,  # #452/#737: transport failure = caller-error (exit 2)
        "detail": f"Cannot reach Prometheus: {str(err)[:60]}",
    }


def _judge_cluster_identity(config_yaml, err, endpoint_absent=False):
    """Judge `cluster_identity` (ADR-401 §Contract items 1 and 7, #4097): the running
    Prometheus says which cluster it is in — `global.external_labels.da_cluster`
    — a single cluster too.

    `config_yaml` is the loaded config as `/api/v1/status/config` prints it,
    `err` why it was not read (then `config_yaml` is None). Not read is a
    caller error, as a query not answered is: "could not measure" never reads
    as "measured, missing", and never as a pass. A text that is not a
    Prometheus config rendering (empty, no top-level `global:`) was not read
    either.

    `endpoint_absent`: the server answered HTTP 404 for the endpoint — it is
    not a Prometheus but a query layer in front of some (Thanos Querier),
    which has no configuration of its own to show (VictoriaMetrics answers
    otherwise: `_judge_victoriametrics_identity`). There is
    nothing to read here and no way for the operator to make it readable, so
    the check is a skip that says so and where to look instead; every other
    failure stays a caller error.
    """
    if endpoint_absent:
        return {
            "check": "cluster_identity",
            "status": "skip",
            "detail": "Not checked: this endpoint does not serve /api/v1/status/config "
                      "(HTTP 404) — a query layer such as Thanos Querier; "
                      "check each Prometheus behind it with "
                      "`da-tools federation-check edge --prometheus <url>`",
        }
    if not err:
        try:
            labels = external_labels(config_yaml)
        except NotAConfigRendering as exc:
            err = f"not a Prometheus configuration ({exc})"
    if err:
        return {
            "check": "cluster_identity",
            "status": "fail",
            "caller_error": True,
            "detail": f"Config not read (/api/v1/status/config): {str(err)[:60]} — "
                      f"external_labels.{CLUSTER_IDENTITY_LABEL} could not be checked",
        }
    identity = cluster_identity(labels)
    if identity:
        return {
            "check": "cluster_identity",
            "status": "pass",
            "detail": f"external_labels.{CLUSTER_IDENTITY_LABEL} = {identity}",
        }
    return {
        "check": "cluster_identity",
        "status": "fail",
        "detail": CLUSTER_IDENTITY_UNSET,
    }


#: A MetricsQL-only expression: VictoriaMetrics answers 1, a Prometheus or a
#: Thanos Querier rejects it. This tells what the endpoint is by what it does.
METRICSQL_PROBE = "WITH (x = 1) x"
CLUSTERS_ON_SERIES_QUERY = f"count by({CLUSTER_IDENTITY_LABEL}) (up)"


def _is_victoriametrics(prom_url, config_yaml, http_status):
    """True when the config endpoint answered as VictoriaMetrics' does
    (single-node: 200 with an empty `yaml`; vmselect: HTTP 400) and the server
    evaluates MetricsQL. After any other answer it is not asked."""
    if config_yaml != "" and http_status != 400:
        return False
    results, err = query_prometheus(prom_url, METRICSQL_PROBE)
    return not err and [vector_sample(r) for r in results] == [1]


def _judge_victoriametrics_identity(results, err):
    """Judge `cluster_identity` on VictoriaMetrics. It has no scrape config of
    its own, but vmagent writes its external labels on every series it sends,
    so the stored series say which cluster they are from."""
    check = "cluster_identity"
    if err:
        return _query_failed(check, err)
    if not results:
        return {"check": check, "status": "warn",
                "detail": "VictoriaMetrics has no `up` series: nothing is scraped into it yet, so "
                          f"{CLUSTER_IDENTITY_LABEL} could not be checked"}
    clusters = [r.get("metric", {}).get(CLUSTER_IDENTITY_LABEL, "") for r in results]
    if not all(clusters):
        return {"check": check, "status": "fail",
                "detail": f"Some `up` series in VictoriaMetrics have no {CLUSTER_IDENTITY_LABEL} — add it "
                          "under global.external_labels in vmagent's -promscrape.config (ADR-401)"}
    if len(clusters) > 1:
        return {"check": check, "status": "warn",
                "detail": f"VictoriaMetrics holds {len(clusters)} clusters ({', '.join(sorted(clusters)[:10])}): "
                          f"vmalert must not set -external.label={CLUSTER_IDENTITY_LABEL}=..., it overwrites "
                          "the label and alerts then name the wrong cluster"}
    return {"check": check, "status": "pass",
            "detail": f"VictoriaMetrics: every `up` series has {CLUSTER_IDENTITY_LABEL} "
                      f"({clusters[0]})"}


def _judge_external_tenant(config_yaml):
    """Judge `external_labels_tenant` (#4434): the running Prometheus' external
    labels do not write `tenant` — Prometheus adds them to every alert it
    sends, so every platform alert would carry a tenant. None when the config
    was not read: `cluster_identity` already reports that, once."""
    if config_yaml is None:
        return None
    try:
        labels = external_labels(config_yaml)
    except NotAConfigRendering:
        return None
    problem = _lib_metric_sources.external_tenant_problem(labels)
    if problem:
        return {"check": "external_labels_tenant", "status": "fail", "detail": problem}
    return {"check": "external_labels_tenant", "status": "pass",
            "detail": f"external_labels.{_lib_metric_sources.TENANT_LABEL} is not set"}


#: Step 1 (#5267): the job the rule packs select, by its exact name. A looser
#: match also takes threshold-exporter's own targets, and the check then passes
#: with no tenant exporter scraped.
TENANT_EXPORTER_TARGETS_QUERY = (
    f'count by(tenant) (up{{job="{_lib_metric_sources.TENANT_EXPORTER_JOB}"}})')


def _judge_step1_tenant_label(results, err):
    """Judge Step 1: the tenants' exporters are scraped, each with `tenant`."""
    check = "step1_tenant_label"
    job = _lib_metric_sources.TENANT_EXPORTER_JOB
    if err:
        return _query_failed(check, err)
    if not results:
        return {
            "check": check,
            "status": "warn",
            "detail": f'No targets in job "{job}": no tenant exporter is scraped, or its '
                      "job has another name. The rule packs read this job only, so "
                      "database alerts never fire (check relabel_configs)",
        }
    tenants = sorted(filter(None, (r.get("metric", {}).get("tenant") for r in results)))
    found = f"tenant label found on {len(tenants)} tenant(s): {', '.join(tenants[:10])}"
    if len(tenants) < len(results):
        return {
            "check": check,
            "status": "warn",
            "detail": f'Some targets in job "{job}" have no tenant label, so their alerts '
                      "never fire (check relabel_configs)" + (f"; {found}" if tenants else ""),
        }
    return {"check": check, "status": "pass", "detail": found}


def _judge_step2_threshold_exporter_scrape(results, err):
    """Judge Step 2 (threshold-exporter scrape)."""
    if err:
        return _query_failed("step2_threshold_exporter_scrape", err)
    elif results:
        all_up = all(vector_sample(r) == 1 for r in results)
        if not all_up:
            return {
                "check": "step2_threshold_exporter_scrape",
                "status": "warn",
                "detail": f"{len(results)} target(s), some targets DOWN",
            }
        if len(results) < THRESHOLD_EXPORTER_MIN_REPLICAS:
            return {
                "check": "step2_threshold_exporter_scrape",
                "status": "warn",
                "detail": f"{len(results)} target(s), all UP, but "
                          "ThresholdExporterTooFewReplicas fires below "
                          f"{THRESHOLD_EXPORTER_MIN_REPLICAS} — one target per pod "
                          "is expected; a scrape of the Service address shows as one",
            }
        return {
            "check": "step2_threshold_exporter_scrape",
            "status": "pass",
            "detail": f"{len(results)} target(s), all UP",
        }
    else:
        return {
            "check": "step2_threshold_exporter_scrape",
            "status": "fail",
            "detail": f"No {THRESHOLD_EXPORTER_UP_QUERY} series — the platform alerts "
                      "select this job, so they read the exporter as absent",
        }


def _judge_step2_user_threshold_metrics(results, err):
    """Judge Step 2b (user_threshold metrics present)."""
    if err:
        return _query_failed("step2_user_threshold_metrics", err)
    elif results:
        count, failed = _count("step2_user_threshold_metrics", results)
        if failed:
            return failed
        return {
            "check": "step2_user_threshold_metrics",
            "status": "pass" if count > 0 else "warn",
            "detail": f"{count} user_threshold series found",
        }
    else:
        return {
            "check": "step2_user_threshold_metrics",
            "status": "fail",
            "detail": "No user_threshold metrics found",
        }


def _judge_step3_rule_packs_loaded(groups, err):
    """Judge Step 3 (Rule Packs loaded). Input is ``data.groups`` of the
    /api/v1/rules answer, as ``prometheus_rules`` checked it."""
    if err:
        return {
            "check": "step3_rule_packs_loaded",
            "status": "fail",
            # #3133: not answered, an error status or a malformed answer —
            # all caller-error; a `status: error` used to read as "no rule
            # groups found" (exit 1).
            "caller_error": True,
            "detail": f"Rules API failed: {err[:60]}",
        }
    da_groups = [g for g in groups if str(g.get("name")) in DA_RULE_GROUPS]
    # Check for evaluation errors
    eval_errors = []
    for g in da_groups:
        for r in g.get("rules", []):
            if r.get("lastError"):
                eval_errors.append(f"{r.get('name', '?')}: {r['lastError'][:40]}")

    if da_groups:
        rule_count = sum(len(g.get("rules", [])) for g in da_groups)
        status = "pass" if not eval_errors else "warn"
        detail = f"{len(da_groups)} rule groups, {rule_count} rules"
        if eval_errors:
            detail += f", {len(eval_errors)} evaluation error(s)"
        return {
            "check": "step3_rule_packs_loaded",
            "status": status,
            "detail": detail,
        }
    else:
        return {
            "check": "step3_rule_packs_loaded",
            "status": "fail",
            "detail": "No Dynamic Alerting rule groups found",
        }


def _judge_step3b_recording_rules_output(results, err):
    """Judge Step 3b (recording rules producing output).

    A query error is a failed check (#3133; it used to append nothing, so the
    step left the report and the run could pass).
    """
    if err:
        return _query_failed("step3_recording_rules_output", err)
    if results:
        count, failed = _count("step3_recording_rules_output", results)
        if failed:
            return failed
        return {
            "check": "step3_recording_rules_output",
            "status": "pass" if count > 0 else "warn",
            "detail": f"{count} tenant:* recording rule metric names producing output",
        }
    return {
        "check": "step3_recording_rules_output",
        "status": "warn",
        "detail": "No tenant:* metrics found (rules may not have evaluated yet)",
    }


def _judge_e2e_vector_matching(results, err):
    """Judge E2E (Vector matching verification).

    A query error is a failed check (#3133; it used to append nothing).
    """
    if err:
        return _query_failed("e2e_vector_matching", err)
    if results:
        count, failed = _count("e2e_vector_matching", results)
        if failed:
            return failed
        return {
            "check": "e2e_vector_matching",
            "status": "pass" if count > 0 else "warn",
            "detail": f"{count} tenant(s) have threshold normalization output",
        }
    return {
        "check": "e2e_vector_matching",
        "status": "warn",
        "detail": "No threshold normalization output (may need data + threshold to exist)",
    }


#: Step 3c (#3778): MariaDB instances the connection-usage ratio can read.
MYSQL_PRESENT_QUERY = "count(mysql_global_status_threads_connected)"
#: Instances with a connection count but no usable max_connections: the same
#: label match as the rule's division (rule-pack-mariadb.yaml
#: `tenant:mysql_connection_usage:percent`), so these drop out of the ratio and
#: their connection alerts stay silent.
MYSQL_NO_MAX_CONNECTIONS_QUERY = (
    "count(mysql_global_status_threads_connected"
    " unless (mysql_global_variables_max_connections > 0))"
)


def _judge_step3c_mysql_max_connections(present, err, missing, missing_err):
    """Judge Step 3c (#3778): MariaDBHighConnections divides threads_connected
    by mysql_global_variables_max_connections, which mysqld_exporter only
    exports with its global_variables collector (on by default). An instance
    without it (or reading 0) drops out of the ratio — its connection alerts
    never fire — so a MariaDB fleet missing it is a warn that names the
    collector. No MariaDB series at all is a skip (the pack is not in use)."""
    check = "step3c_mysql_max_connections"
    if err:
        return _query_failed(check, err)
    present_count, failed = (None, None) if not present else _count(check, present)
    if failed:
        return failed
    if not present_count:
        return {
            "check": check,
            "status": "skip",
            "detail": "No mysql_global_status_threads_connected series — MariaDB pack N/A",
        }
    if missing_err:
        return _query_failed(check, missing_err)
    missing_count, failed = (0, None) if not missing else _count(check, missing)
    if failed:
        return failed
    if missing_count:
        return {
            "check": check,
            "status": "warn",
            "detail": f"{missing_count} of {present_count} MariaDB instance(s) have no "
                      "mysql_global_variables_max_connections above 0 — enable "
                      "mysqld_exporter's global_variables collector "
                      "(--collect.global_variables, on by default); without it "
                      "MariaDBHighConnections / Critical never fire for them.",
        }
    return {
        "check": check,
        "status": "pass",
        "detail": f"{present_count} MariaDB instance(s) all export "
                  "mysql_global_variables_max_connections",
    }


def _judge_step4_disk_recipe_prereq(declaring, err, arriving, arriving_err, running,
                                    running_err=None):
    """Judge Step 4 (disk-recipe prerequisite — kubelet volume-stats).

    Pure verdict over already-fetched query results. The orchestrator issues the
    declaring query first and ONLY issues the arriving/running follow-ups when a
    disk recipe is actually declared; in the short-circuit paths it passes
    arriving/arriving_err/running as None, which the err / not-declaring early
    returns below never touch. An error of any of the three queries is a failed
    check (#3133): a volume-stats query that was not answered used to be a warn,
    and the running query's error was discarded — its empty result then read as
    "no tenant running yet".
    """
    if err:
        return _query_failed("step4_disk_recipe_prereq", err)
    elif not declaring:
        return {
            "check": "step4_disk_recipe_prereq",
            "status": "skip",
            "detail": "No disk-fill recipes declared (kubelet_volume_stats_*) — step N/A",
        }
    declaring_tenants = {r.get("metric", {}).get("tenant", "?") for r in declaring}
    # Tenants whose attributed volume-stats actually arrive (the real outcome).
    # available_bytes is a faithful proxy — kubelet emits the family together.
    arriving_tenants = {r.get("metric", {}).get("tenant", "?") for r in (arriving or [])}
    running_tenants = {r.get("metric", {}).get("tenant", "?") for r in (running or [])}
    # NOTE: the three tenant sets derive `tenant` differently and only line up under
    # the 1:1 conf.d-id == namespace convention (ADR-402 §"Tenant attribution of infrastructure metrics"): declaring =
    # user_threshold.tenant (the conf.d id, exporter-emitted); arriving / running =
    # namespace (via label_replace; #4178: no scrape writes it). A non-1:1 tenant
    # silently drops out of `candidates` — conservative (under-flags, never
    # false-fails), matching the runtime sentinel's own 1:1-only behavior.
    # Only tenants we can CONFIRM have running pods (the running-pods guard). NO
    # fallback to "all declaring": if a workload simply hasn't deployed yet (or KSM
    # isn't scraped), we must NOT hard-fail it — that is the onboarding window, not
    # a broken pipeline. All verdicts below key on this confirmed-running set.
    candidates = declaring_tenants & running_tenants
    missing = sorted(candidates - arriving_tenants)
    if arriving_err or running_err:
        return _query_failed("step4_disk_recipe_prereq", arriving_err or running_err)
    elif not candidates:
        # No declaring tenant is confirmed running — workloads not deployed yet, or
        # kube_pod_status_phase isn't scraped. Can't conclude a pipeline gap; advise.
        return {
            "check": "step4_disk_recipe_prereq",
            "status": "warn",
            "detail": f"{len(declaring_tenants)} disk recipe(s) declared but no declaring "
                      "tenant has running pods yet — deploy the workloads (or verify "
                      "kube_pod_status_phase is scraped), then re-run.",
        }
    elif len(missing) == len(candidates):
        # EVERY running declaring tenant lacks volume-stats → platform-wide rollout
        # gap (volume-stats job / CSI missing) — the storm this step catches.
        return {
            "check": "step4_disk_recipe_prereq",
            "status": "fail",
            "detail": f"{len(candidates)} running tenant(s) declared a disk recipe but NO "
                      "kubelet_volume_stats arrive from their namespaces. Verify (1) CSI "
                      "NodeGetVolumeStats, (2) a kubelet volume-stats scrape job that keeps "
                      "every declared tenant's namespace (the shipped job keeps only db-* "
                      "namespaces: widen its regex for any other tenant). "
                      "CustomRecipeDiskInert will fire for all.",
        }
    elif missing:
        return {
            "check": "step4_disk_recipe_prereq",
            "status": "warn",
            "detail": "volume-stats arrive for some tenants, but these declaring+running "
                      f"tenant(s) have none: {', '.join(missing[:10])} — check PVC mount / "
                      "CSI / that the tenant's namespace is its id (1:1) / that the "
                      "volume-stats scrape job keeps that namespace.",
        }
    else:
        return {
            "check": "step4_disk_recipe_prereq",
            "status": "pass",
            "detail": f"{len(candidates)} running disk-recipe tenant(s) all have "
                      "volume-stats from their namespaces",
        }


def _judge_step5_disk_iops_recipe_prereq(declaring, err, arriving, arriving_err, running,
                                         running_err=None):
    """Judge Step 5 (disk-IOPS-recipe prerequisite — container_fs).

    Same shape as Step 4; the orchestrator gates the arriving/running follow-up
    queries on a recipe being declared the same way, and an error of any of
    them is a failed check the same way (#3133).
    """
    if err:
        return _query_failed("step5_disk_iops_recipe_prereq", err)
    elif not declaring:
        return {
            "check": "step5_disk_iops_recipe_prereq",
            "status": "skip",
            "detail": "No disk-IOPS recipes declared (container_fs_*) — step N/A",
        }
    declaring_tenants = {r.get("metric", {}).get("tenant", "?") for r in declaring}
    arriving_tenants = {r.get("metric", {}).get("tenant", "?") for r in (arriving or [])}
    running_tenants = {r.get("metric", {}).get("tenant", "?") for r in (running or [])}
    candidates = declaring_tenants & running_tenants  # running-pods guard (as Step 4)
    missing = sorted(candidates - arriving_tenants)
    if arriving_err or running_err:
        return _query_failed("step5_disk_iops_recipe_prereq", arriving_err or running_err)
    elif not candidates:
        return {
            "check": "step5_disk_iops_recipe_prereq",
            "status": "warn",
            "detail": f"{len(declaring_tenants)} disk-IOPS recipe(s) declared but no declaring "
                      "tenant has running pods yet — deploy the workloads (or verify "
                      "kube_pod_status_phase is scraped), then re-run.",
        }
    elif len(missing) == len(candidates):
        return {
            "check": "step5_disk_iops_recipe_prereq",
            "status": "fail",
            "detail": f"{len(candidates)} running tenant(s) declared a disk-IOPS recipe but NO "
                      "container_fs arrives from their namespaces. Either container_fs_* is "
                      "not in the cadvisor scrape keep, OR the storage "
                      "bypasses cgroup blkio (network volumes like NFS/EFS report 0) so "
                      "container_fs cannot see it — the IOPS recipe will never fire. Confirm "
                      "with a representative load test before relying on it.",
        }
    elif missing:
        return {
            "check": "step5_disk_iops_recipe_prereq",
            "status": "warn",
            "detail": "container_fs arrives for some tenants, but these declaring+running "
                      f"tenant(s) have none: {', '.join(missing[:10])} — check the cadvisor "
                      "keep, or whether their volumes bypass blkio (network storage).",
        }
    else:
        return {
            "check": "step5_disk_iops_recipe_prereq",
            "status": "pass",
            "detail": f"{len(candidates)} running disk-IOPS-recipe tenant(s) all have "
                      "container_fs from their namespaces",
        }


#: #4990: the namespaces of the tenants declared in conf.d — the scope the
#: kubernetes rule pack reads (rule-pack-kubernetes.yaml records it as
#: `tenant:namespace_declared:info`). Read off threshold-exporter's
#: `tenant_metadata_info` directly: a BYO Prometheus may load the custom-alert
#: recipes without the kubernetes pack, so the recording may not exist there.
#: `max by(tenant)` folds the replicas; a tenant is its namespace (ADR-402).
DECLARED_TENANT_NAMESPACES = (
    'label_replace(max by(tenant) (tenant_metadata_info), "namespace", "$1", "tenant", "(.+)")'
)


#: #4178: a query for cAdvisor / kubelet series that still carry a scrape-written
#: `tenant` — the namespace→tenant relabel the docs taught before. Read per job.
STALE_INFRA_TENANT_QUERY = (
    'count by(job) (container_cpu_usage_seconds_total{tenant!=""}) '
    'or count by(job) (kubelet_volume_stats_capacity_bytes{tenant!=""})'
)


def _judge_step6_infra_tenant_label(found, err):
    """Judge Step 6 (#4178): no scrape writes `tenant` on cAdvisor's or the
    kubelet's series. They name the tenant only as `namespace`; the platform
    derives `tenant` from it, and a tenant's custom rule pins
    `namespace="<id>", tenant=""` on them — which selects nothing where a
    leftover relabel still writes `tenant`."""
    if err:
        return _query_failed("step6_infra_tenant_label", err)
    jobs = sorted({r.get("metric", {}).get("job", "?") for r in (found or [])})
    if jobs:
        return {
            "check": "step6_infra_tenant_label",
            "status": "warn",
            "detail": "cAdvisor / kubelet series carry a `tenant` label (job "
                      f"{', '.join(jobs[:10])}): remove the namespace→tenant relabel from "
                      "that scrape. They are read by `namespace`; a tenant custom rule that "
                      "matches namespace=\"<id>\", tenant=\"\" on them selects nothing "
                      "while the label is written.",
        }
    return {
        "check": "step6_infra_tenant_label",
        "status": "pass",
        "detail": "no cAdvisor / kubelet series carry a scrape-written `tenant`",
    }


#: Tenants threshold-exporter serves a threshold for and no metadata row.
#: It serves one row per tenant whatever the tenant declares, so a tenant with
#: thresholds and none lost it on the way (a relabel or a federation match).
TENANTS_WITHOUT_METADATA_QUERY = (
    'group by(tenant) (user_threshold{tenant!=""}) '
    'unless on(tenant) group by(tenant) (tenant_metadata_info)'
)


def _judge_step7_tenant_metadata(found, err):
    """Judge Step 7: every tenant with a threshold has its metadata row.

    The kubernetes pack reads only the namespaces of `tenant_metadata_info`. A
    tenant without the row has none of its alerts, and Steps 4 / 5 count it as
    not running — a pass. Every other alert loses the metadata annotations
    (runbook, owner, tier) for that tenant."""
    if err:
        return _query_failed("step7_tenant_metadata", err)
    tenants = sorted(r.get("metric", {}).get("tenant", "?") for r in (found or []))
    if tenants:
        return {
            "check": "step7_tenant_metadata",
            "status": "fail",
            "detail": f"{len(tenants)} tenant(s) have thresholds and no tenant_metadata_info: "
                      f"{', '.join(tenants[:10])}. The Kubernetes pack's alerts never fire "
                      "for them, and other alerts lack their owner and runbook. threshold-exporter "
                      "serves both series: look for a metric_relabel_configs or a federation "
                      "match[] that drops tenant_metadata_info.",
        }
    return {
        "check": "step7_tenant_metadata",
        "status": "pass",
        "detail": "every tenant with a threshold has tenant_metadata_info",
    }


#: The tenants whose own namespace has a Pod. kube-state-metrics' series name
#: the namespace, and a tenant is its namespace (ADR-402). A central Prometheus
#: of several clusters holds no `kube_*`: there the edges' recording answers.
_TENANTS_WITH_PODS = (
    'group by(tenant) (label_replace(group by(namespace) (kube_pod_info), '
    '"tenant", "$1", "namespace", "(.+)")) '
    'or group by(tenant) (tenant:pod_state_metrics:count)'
)
#: Empty when neither source is there: nothing to judge the namespaces by.
POD_STATE_PRESENT_QUERY = 'group(kube_pod_info) or group(tenant:pod_state_metrics:count)'
#: Declared tenants with no Pod in the namespace of their own name.
TENANTS_WITHOUT_NAMESPACE_QUERY = (
    f'group by(tenant) (tenant_metadata_info) unless on(tenant) ({_TENANTS_WITH_PODS})'
)


def _judge_step8_tenant_namespace(present, err, missing, missing_err):
    """Judge Step 8: every declared tenant has a Pod in the namespace of its name.

    The Kubernetes pack reads only that namespace, so a tenant whose Pods run
    under another name has none of its alerts while its database alerts work.
    A warning, not a failure: a tenant whose database runs outside the cluster
    has no Pods and misses nothing. A central Prometheus sees only the edges'
    matches, not which clusters a tenant should be in, so there the verdict is
    "in at least one cluster" and each edge has to be asked for its own."""
    check = "step8_tenant_namespace"
    if err or missing_err:
        return _query_failed(check, err or missing_err)
    if not present:
        return {
            "check": check,
            "status": "skip",
            "detail": "No Pod data to judge by: either kube-state-metrics is not scraped, or "
                      "(a central Prometheus) no edge has a Pod in a namespace named like a "
                      "tenant. With several clusters, run this check on each edge",
        }
    tenants = sorted(r.get("metric", {}).get("tenant", "?") for r in (missing or []))
    if tenants:
        more = f" (+{len(tenants) - 10} more)" if len(tenants) > 10 else ""
        return {
            "check": check,
            "status": "warn",
            "detail": f"{len(tenants)} tenant(s) have no Pod in the namespace of the same name: "
                      f"{', '.join(tenants[:10])}{more}. CPU, memory, disk and Pod-state alerts "
                      "read only that namespace, so they never fire for these tenants. Give the "
                      "tenant ID and the namespace one name, or check that the kube-state-metrics "
                      "scrape keeps the namespace. Ignore this for a tenant whose workload runs "
                      "outside the cluster, or (on an edge) in another cluster.",
        }
    return {
        "check": check,
        "status": "pass",
        "detail": "every declared tenant has a Pod in the namespace of its name, in at least "
                  "one cluster (with several clusters, run this check on each edge)",
    }


def check_prometheus(args):
    """Verify BYO Prometheus integration (Steps 1-3 + E2E).

    Orchestrator: issues the Prometheus queries (IO) and appends the check dicts
    returned by the pure `_judge_*` helpers above. Control flow that must NOT
    change lives here — the Step-0 early return (Prometheus down → stop), the
    Step-1 fallback query, and the Step-4/5 gating of the arriving/running
    follow-up queries on a recipe actually being declared.
    """
    checks = []
    prom_url = prometheus_url(args.prometheus)  # #3528: env judged here

    # 0. Prometheus reachable (shared probe_health — scheme-validated, does NOT
    #    go through query_prometheus; r3 W2). The judge forms the dict; the
    #    early return (stop when Prometheus is down) stays here in the
    #    orchestrator. `reach_err` is now the error *string* from probe_health
    #    (was the exception object) — _judge_reachable only ever str()s it.
    _body, reach_err = probe_health(f"{prom_url}/-/healthy")
    checks.append(_judge_reachable(reach_err))
    if reach_err is not None:
        return checks  # No point continuing if Prometheus is down

    # Cluster identity: the running config's external labels, before the
    # steps (it is a fact about this Prometheus, not about a tenant's data).
    config_status = None
    try:
        config_yaml, config_err = prometheus_status_config(prom_url), None
    except QueryError as exc:
        config_yaml, config_err = None, str(exc)
        # The status the server answered with, not a reading of the message.
        config_status = exc.http_status
    if _is_victoriametrics(prom_url, config_yaml, config_status):
        config_yaml = None
        checks.append(_judge_victoriametrics_identity(
            *query_prometheus(prom_url, CLUSTERS_ON_SERIES_QUERY)))
    else:
        checks.append(_judge_cluster_identity(config_yaml, config_err, config_status == 404))
    tenant_check = _judge_external_tenant(config_yaml)
    if tenant_check is not None:
        checks.append(tenant_check)
        # Same condition: a config that was not read is reported once, above.
        checks.append(_lib_metric_sources.judge_reserved_series("reserved_series", config_yaml))

    # Step 1: the tenants' exporters, with their tenant label
    results, err = query_prometheus(prom_url, TENANT_EXPORTER_TARGETS_QUERY)
    checks.append(_judge_step1_tenant_label(results, err))

    # Step 2: threshold-exporter scrape
    results, err = query_prometheus(prom_url, THRESHOLD_EXPORTER_UP_QUERY)
    checks.append(_judge_step2_threshold_exporter_scrape(results, err))

    # Step 2b: user_threshold metrics present
    # Distinct rows, not samples: each replica serves every row (#3483).
    results, err = query_prometheus(prom_url, THRESHOLD_ROWS_QUERY)
    checks.append(_judge_step2_user_threshold_metrics(results, err))

    # Step 3: Rule Packs loaded
    try:
        groups, err = prometheus_rules(prom_url, timeout=10), None
    except QueryError as exc:
        groups, err = None, str(exc)
    checks.append(_judge_step3_rule_packs_loaded(groups, err))

    # Step 3b: Recording rules producing output (no check appended on query error)
    results, err = query_prometheus(
        prom_url, 'count(count by(__name__) ({__name__=~"tenant:.*"}))'
    )
    checks.append(_judge_step3b_recording_rules_output(results, err))

    # E2E: Vector matching verification (no check appended on query error)
    results, err = query_prometheus(
        prom_url,
        "count(tenant:alert_threshold:mysql_connection_usage_percent > 0)"
    )
    checks.append(_judge_e2e_vector_matching(results, err))

    # Step 3c (#3778): the connection-usage ratio's denominator is there. The
    # follow-up runs only when MariaDB series exist (no mysql → skip).
    present, present_err = query_prometheus(prom_url, MYSQL_PRESENT_QUERY)
    missing = missing_err = None
    if not present_err and present:
        missing, missing_err = query_prometheus(prom_url, MYSQL_NO_MAX_CONNECTIONS_QUERY)
    checks.append(_judge_step3c_mysql_max_connections(present, present_err, missing,
                                                      missing_err))

    # Step 4: disk-recipe prerequisite (#692 P0③ W3) — kubelet volume-stats scraped
    # from the tenants' namespaces. Only meaningful if a tenant declared a disk-fill custom
    # alert (forecast/ratio over kubelet_volume_stats_*). This is the onboarding-time
    # shift-left of the runtime CustomRecipeDiskInert sentinel: catch a rollout gap
    # (disk recipes enabled but the volume-stats scrape job / CSI driver is
    # missing) BEFORE the sentinel fires for every declaring tenant. We verify the
    # ACTUAL flow — a static scrape-config lint can't prove CSI NodeGetVolumeStats /
    # nodes-proxy RBAC / the namespace keep actually match (see tests/manual/disk-stats-spike).
    # Scope MUST mirror the CustomRecipeDiskInert sentinel EXACTLY, or byo_check and the
    # runtime alert split-brain (Gemini adversarial finding). Two parts: (a) the SAME
    # metric set the sentinel's declared-leg matches — available_bytes OR used_bytes, as
    # an exact-OR, NOT a broad `=~kubelet_volume_stats_.*` regex that would also catch
    # capacity/inodes recipes the sentinel ignores; (b) the SAME namespace scope — the
    # declared tenants' namespaces (DECLARED_TENANT_NAMESPACES) — on the arriving and
    # running legs below. Keep both in sync with rule-pack-kubernetes.yaml's sentinel.
    declaring, err = query_prometheus(
        prom_url,
        'count by(tenant) ('
        'user_threshold{component="custom", metric="kubelet_volume_stats_available_bytes"}'
        ' or user_threshold{component="custom", metric="kubelet_volume_stats_used_bytes"})'
    )
    # Only issue the arriving/running follow-ups when a disk recipe is actually
    # declared (mirrors the original else-branch gating — no recipe / query error →
    # no extra queries). available_bytes is a faithful proxy for arriving stats —
    # kubelet emits the family together. Running-pods guard (mirrors the sentinel):
    # KSM carries namespace (not tenant); derive tenant via label_replace (1:1, same
    # idiom). An error of either follow-up is judged, never discarded (#3133).
    arriving = arriving_err = running = running_err = None
    if not err and declaring:
        arriving, arriving_err = query_prometheus(
            prom_url,
            # #4178: the kubelet's series name the tenant only as `namespace` (no
            # scrape writes `tenant`); a series that carries one keeps it — the
            # recipe compiler's own reading (custom_alert_compile.go tenantRead).
            'count by(tenant) (label_replace('
            'kubelet_volume_stats_available_bytes{tenant=""} '
            f'and on(namespace) {DECLARED_TENANT_NAMESPACES}, '
            '"tenant", "$1", "namespace", "(.+)") '
            'or kubelet_volume_stats_available_bytes{tenant!=""})'
        )
        running, running_err = query_prometheus(
            prom_url,
            'count by(tenant) (label_replace('
            'kube_pod_status_phase{phase="Running"} == 1 '
            f'and on(namespace) {DECLARED_TENANT_NAMESPACES}, '
            '"tenant", "$1", "namespace", "(.+)"))'
        )
    checks.append(_judge_step4_disk_recipe_prereq(declaring, err, arriving, arriving_err, running,
                                                  running_err))

    # Step 5: disk-IOPS-recipe prerequisite (#692 P0④) — container_fs scraped from
    # the tenants' namespaces. Only meaningful if a tenant declared a rate recipe over
    # container_fs_* (per-CONTAINER disk I/O, NOT per-PVC). Unlike volume-stats, IOPS has
    # NO runtime sentinel (cAdvisor is core-scraped, no CSI dependency → an inert IOPS
    # recipe is ALWAYS platform-side, so a per-tenant page would be noise to the wrong
    # audience). So THIS check is the SOLE net + the codified FIDELITY GATE: it catches
    # the cgroup-blkio-BYPASS case — NETWORK storage (NFS/EFS) routes I/O through the
    # network stack, bypassing blkio, so container_fs stays 0 even with a perfect scrape
    # (cAdvisor #1702). That surfaces here as "declared but none arrive" → fail-loud,
    # which IS the empirical proof that container_fs is high-fidelity on this cluster.
    declaring, err = query_prometheus(
        prom_url,
        'count by(tenant) (user_threshold{component="custom", metric=~"container_fs_.*"})'
    )
    # reads OR writes — NOT writes alone. A just-started pod that hasn't WRITTEN yet
    # still emits reads (it loaded its image/config), and some cAdvisor versions only
    # materialize a counter after its first I/O; checking writes alone would false-fail
    # a healthy local-disk tenant as "blkio-bypass" (adversarial edge case). If ANY of
    # the cgroup-fs family is present, blkio is not bypassed; if bypassed (NFS/EFS) the
    # whole family is absent. The family arrives together (same scrape). Gate the
    # follow-ups on a recipe being declared (as Step 4 / the original else-branch).
    arriving = arriving_err = running = running_err = None
    if not err and declaring:
        arriving, arriving_err = query_prometheus(
            prom_url,
            # #4178: cAdvisor's series name the tenant only as `namespace`; one
            # that carries a `tenant` keeps it, as the recipe compiler reads it.
            'count by(tenant) (label_replace('
            '(container_fs_reads_total{tenant=""} or container_fs_writes_total{tenant=""}) '
            f'and on(namespace) {DECLARED_TENANT_NAMESPACES}, '
            '"tenant", "$1", "namespace", "(.+)") '
            'or container_fs_reads_total{tenant!=""} or container_fs_writes_total{tenant!=""})'
        )
        running, running_err = query_prometheus(
            prom_url,
            'count by(tenant) (label_replace('
            'kube_pod_status_phase{phase="Running"} == 1 '
            f'and on(namespace) {DECLARED_TENANT_NAMESPACES}, '
            '"tenant", "$1", "namespace", "(.+)"))'
        )
    checks.append(_judge_step5_disk_iops_recipe_prereq(declaring, err, arriving, arriving_err,
                                                       running, running_err))

    # Step 6 (#4178): a leftover namespace→tenant relabel on cAdvisor / kubelet.
    found, err = query_prometheus(prom_url, STALE_INFRA_TENANT_QUERY)
    checks.append(_judge_step6_infra_tenant_label(found, err))

    # Step 7: a tenant with thresholds and no metadata row.
    found, err = query_prometheus(prom_url, TENANTS_WITHOUT_METADATA_QUERY)
    checks.append(_judge_step7_tenant_metadata(found, err))

    # Step 8 (#5275): a tenant whose ID is not the name of its namespace. The
    # second query is asked only where Pod state is there to judge by.
    present, err = query_prometheus(prom_url, POD_STATE_PRESENT_QUERY)
    missing = missing_err = None
    if not err and present:
        missing, missing_err = query_prometheus(prom_url, TENANTS_WITHOUT_NAMESPACE_QUERY)
    checks.append(_judge_step8_tenant_namespace(present, err, missing, missing_err))

    return checks


# ---------------------------------------------------------------------------
# Alertmanager inhibit-rule semantic analysis (#1132 防再犯).
#
# `amtool check-config` validates inhibit rules SYNTACTICALLY and is green on a
# rule that silently drops notifications. The bug class (PR #1132): an
# inhibit_rule lists a label in `equal:` that its matched alerts may not carry.
# Alertmanager treats a label MISSING FROM BOTH source and target as EQUAL
# (prometheus/alertmanager#1727, #507), so such alerts get silently suppressed;
# and if the SOURCE structurally cannot carry the label, the dedup never fires.
#
# The repo-side gate (tests/alertmanager-inhibit) proves this against the repo's
# own configs using Alertmanager's real matcher; the generator's
# assert_equal_labels_gated PREVENTS it at config-generation time. This BYO check
# is the runtime complement: it verifies the config ACTUALLY LOADED in a
# customer's live Alertmanager (which the generator never sees — hand-written,
# hand-edited, drifted, or produced by another tool).
#
# The structural "which equal-labels are ungated" decision is NOT re-implemented
# here: it reuses the generator's single find_ungated_equal_label_inhibits, so
# this check and the generation-time guard can never disagree. What this adds on
# top is LIVE confirmation — using the customer's real firing alerts to tell a
# genuine trap from a benign-but-ungated rule (the platform's own Silent Mode /
# Custom silence leave labels ungated yet are safe because every alert carries
# them).
# ---------------------------------------------------------------------------

# A source pinned to an EXACT alertname (`alertname="X"`, NOT `=~`/`!=`) lets us
# look the source's real alerts up in the live list by label. This is the one
# tiny bit of matcher reading unique to the live layer — the negative lookahead
# `=(?!~)` keeps it from mistaking `alertname=~"..."` for an exact pin.
_ALERTNAME_PIN_RE = re.compile(r'^\s*alertname\s*=(?!~)\s*"?([^"]*?)"?\s*$')


def _source_pinned_alertname(rule):
    """The exact `alertname` a rule's SOURCE is pinned to, or None.

    Sentinel-source rules (Silent Mode, Custom silence) pin
    `alertname="X"`; identifying which firing alerts are this rule's source is an
    exact label lookup, NOT a re-implementation of Alertmanager matching.
    """
    matchers = rule.get("source_matchers")
    for s in matchers if isinstance(matchers, list) else []:
        if isinstance(s, str):
            m = _ALERTNAME_PIN_RE.match(s)
            if m and m.group(1):
                return m.group(1)
    exact = rule.get("source_match", {})
    if isinstance(exact, dict) and exact.get("alertname"):
        return exact["alertname"]
    return None


def _judge_inhibit_semantics(inhibit_rules, alerts_by_alertname):
    """Judge inhibit rules for the #1132 missing-label suppression trap.

    Every label in `equal:` must be presence-gated on at least one side (source
    OR target). A label gated on neither side lets alerts that lack it compare
    equal (missing == missing) — dedup dies and, worse, unrelated alerts get
    silently suppressed. That is exactly PR #1132.

    A raw structural check over-warns: the platform's own Silent Mode
    (`equal:[tenant]`) and Custom silence (`equal:[tenant,name]`) rules leave
    those labels ungated yet are correct, because every alert they touch really
    does carry them. So we CONFIRM against live data: `alerts_by_alertname` maps
    each firing alertname to the label-key sets observed on it (None when no
    alert data is available). For a sentinel-source rule we look up the source's
    own alerts and check whether they actually carry each ungated equal-label:

      - carried by every source alert            -> verified safe (no finding)
      - missing from a source alert              -> CONFIRMED trap (warn, #1132)
      - source not firing / not alertname-pinned -> unverified (advisory note)

    Verdict is advisory only: `warn` on a confirmed trap, else `pass` (an
    unverified shape is surfaced in the detail but does not flip the exit code —
    this tool must not fail a customer's pipeline on an unconfirmed heuristic).

    Known limitations (deliberate scope; live confirmation is exact only for the
    sentinel shapes the platform documents, which are the common BYO configs):
      - A source that is NOT alertname-pinned (e.g. a hand-written dedup rule
        whose source is just `severity="critical"`) is reported as UNVERIFIED
        even when the live alerts would confirm the trap. Confirming it would
        require matching alerts against the full source matcher set — delegate
        that to Alertmanager's own `/api/v2/alerts?filter=` rather than
        re-implementing matching here. The ungated label is still surfaced in
        the advisory, so the customer is told to gate or verify it.
      - Because a label gated on EITHER side is treated as safe, a rule that
        gates a label on the TARGET only while its source cannot carry it is a
        DEAD (never-fires) dedup rather than a silent-suppression trap; that
        fails safe (no lost notifications) and is out of scope for this warn.
    """
    key = "alertmanager_inhibit_semantics"
    if not isinstance(inhibit_rules, list):
        return {"check": key, "status": "warn",
                "detail": "inhibit_rules is not a list — cannot analyze equal-label safety"}
    analyzed = sum(1 for r in inhibit_rules if isinstance(r, dict))
    if analyzed == 0:
        return {"check": key, "status": "warn",
                "detail": "No parseable inhibit rules to analyze for equal-label safety"}

    confirmed_parts, unverified_parts = [], []
    # Structural pass = the generator's own find_ungated_equal_label_inhibits
    # (single source of truth); it returns only the rules with an equal-label
    # gated on NEITHER side. The live confirmation below is what this BYO check
    # adds on top of the generation-time guard.
    for i, rule, ungated in find_ungated_equal_label_inhibits(inhibit_rules):
        source_alertname = _source_pinned_alertname(rule)
        source_sets = None
        if alerts_by_alertname is not None and source_alertname is not None:
            source_sets = alerts_by_alertname.get(source_alertname)

        if source_sets:
            missing = [lbl for lbl in ungated
                       if any(lbl not in ks for ks in source_sets)]
            if missing:
                confirmed_parts.append(
                    f'rule[{i}] source="{source_alertname}" cannot carry {missing} '
                    f"(equal={ungated})")
            # else: every source alert carries them -> verified safe, no finding
        else:
            if not source_alertname:
                why = "source not alertname-pinned"
            elif alerts_by_alertname is None:
                why = "no live alert data"
            else:
                why = "source not firing"
            unverified_parts.append(f"rule[{i}] equal={ungated} ({why})")

    if confirmed_parts:
        detail = (
            "inhibit rule(s) whose source alert cannot carry an ungated equal-label: "
            "Alertmanager treats that label as equal-when-missing, so the rule is dead "
            "and/or silently suppresses unrelated alerts (PR #1132). Fix: make the source "
            'carry the label, drop it from equal:, or gate it (`<label>=~".+"`) on both '
            "sides. " + "; ".join(confirmed_parts))
        if unverified_parts:
            detail += " | Unverified (confirm manually): " + "; ".join(unverified_parts)
        return {"check": key, "status": "warn", "detail": detail}

    if unverified_parts:
        return {
            "check": key, "status": "pass",
            "detail": (f"{analyzed} inhibit rule(s) checked; no confirmed trap. Advisory — "
                       "equal-label(s) not presence-gated and not verifiable against live "
                       "alerts (confirm the label is always present or gate it, PR #1132): "
                       + "; ".join(unverified_parts)),
        }

    return {"check": key, "status": "pass",
            "detail": f"All {analyzed} inhibit rule(s): equal-labels are gated or "
                      "confirmed present on their source alerts (no #1132 trap)"}


def check_alertmanager(args):
    """Verify BYO Alertmanager integration."""
    checks = []
    am_url = args.alertmanager

    # 1. Alertmanager reachable + lifecycle API (shared probe_health —
    #    scheme-validated; the probe target is Alertmanager /-/ready, the
    #    helper is endpoint-agnostic; r3 W2)
    _body, probe_err = probe_health(f"{am_url}/-/ready")
    if probe_err is None:
        checks.append({
            "check": "alertmanager_ready",
            "status": "pass",
            "detail": "Alertmanager is ready",
        })
    else:
        checks.append({
            "check": "alertmanager_ready",
            "status": "fail",
            "caller_error": True,  # transport failure = caller-error (exit 2)
            "detail": f"Cannot reach Alertmanager: {probe_err[:60]}",
        })
        return checks

    # 2. Check AM config for tenant routes
    inhibit_rules = None       # None = config unavailable; [] = none configured
    inhibit_parse_err = None
    try:
        status = alertmanager_status(am_url)
    except QueryError as exc:
        # #3133: a status answer not read (unreachable, or malformed: config
        # null, original not a string) is a failed check — the malformed ones
        # used to read as "No tenant routing found" (exit 0).
        checks.append({
            "check": "alertmanager_config",
            "status": "fail",
            "caller_error": True,
            "detail": f"Status API failed: {str(exc)[:60]}",
        })
    else:
        config_str = status["config"]["original"]
        has_tenant_routes = "tenant" in config_str
        has_inhibit = "inhibit_rules" in config_str
        checks.append({
            "check": "alertmanager_tenant_routes",
            "status": "pass" if has_tenant_routes else "warn",
            "detail": "Tenant routing matchers found in config"
                      if has_tenant_routes
                      else "No tenant routing found (generate-routes may not have been applied)",
        })
        checks.append({
            "check": "alertmanager_inhibit_rules",
            "status": "pass" if has_inhibit else "warn",
            "detail": "inhibit_rules present (severity dedup / silent mode)"
                      if has_inhibit
                      else "No inhibit_rules found",
        })
        # Read the config for the semantic inhibit check appended after step 3
        # (it enriches with live-alert data fetched there) as Alertmanager
        # loads it (`da-read alertmanager`, ADR-203 §12, #3206) — not PyYAML.
        # No da-read is no reading: a failed check (exit 2), never a skip.
        try:
            parsed_cfg = _lib_consumer_read.alertmanager_config(config_str)
            inhibit_rules = parsed_cfg.get("inhibit_rules") or []
        except _lib_consumer_read.ConsumerReadError as exc:
            # ⛔ The type decides, not "stderr is not empty": a da-read that
            # timed out, crashed, exited other than 2 or printed no JSON has
            # stderr too, and is no answer about the config — a failed check
            # (rc 2), never the warn below (CodeRabbit on #3407).
            if isinstance(exc, _lib_consumer_read.InputRefused):
                inhibit_parse_err = exc.detail()
            else:
                checks.append({
                    "check": "alertmanager_inhibit_semantics",
                    "status": "fail",
                    "caller_error": True,
                    "detail": f"Cannot read the Alertmanager config as Alertmanager does: {exc}",
                })

    # 3. Check current alerts
    # #3133: alerts not read are a failed check (exit 2) — they used to be a
    # warn, and a body that is not a list passed as "0 active alert(s)".
    alerts_by_alertname = None   # {alertname: [set(label keys), ...]}; None = no data
    try:
        alerts = alertmanager_alerts(am_url)
    except QueryError as exc:
        checks.append({
            "check": "alertmanager_alerts",
            "status": "fail",
            "caller_error": True,
            "detail": f"Alerts API failed: {str(exc)[:60]}",
        })
    else:
        alerts_by_alertname = {}
        for a in alerts:
            labels = a.get("labels", {})
            name = labels.get("alertname")
            if name:
                alerts_by_alertname.setdefault(name, []).append(set(labels.keys()))
        checks.append({
            "check": "alertmanager_alerts",
            "status": "pass",
            "detail": f"{len(alerts)} active alert(s) in Alertmanager",
        })

    # 3b. Inhibit-rule semantic safety (#1132 防再犯). Skipped silently when the
    # config was unreachable or carries no inhibit rules (the presence check at
    # step 2 already covers "none configured"); flagged when the config would not
    # parse (a real problem the string-existence check used to miss).
    # ⚠️ A warn, not a fail, on purpose: this text is `config.original` from
    # the RUNNING Alertmanager's status API — that Alertmanager loaded it. A
    # refusal by da-read (Alertmanager's loader at the version the da-tools
    # image pins) therefore says the two Alertmanager versions disagree about
    # the config, not that the cluster runs a config Alertmanager refuses; what
    # is lost is this one analysis, named here with the loader's reason. A
    # reading that could not be had at all is the fail above (caller error).
    if inhibit_parse_err is not None:
        checks.append({
            "check": "alertmanager_inhibit_semantics",
            "status": "warn",
            "detail": f"Alertmanager's config loader refuses the running config (da-read, "
                      f"at the da-tools image's Alertmanager version), so its "
                      f"inhibit rules were not analyzed: {inhibit_parse_err[:160]}",
        })
    elif inhibit_rules:
        checks.append(_judge_inhibit_semantics(inhibit_rules, alerts_by_alertname))

    # 4. Check silences (maintenance windows)
    # #3133: silences not read are a failed check (exit 2), no longer a warn.
    try:
        silences = alertmanager_silences(am_url)
    except QueryError as exc:
        checks.append({
            "check": "alertmanager_silences",
            "status": "fail",
            "caller_error": True,
            "detail": f"Silences API failed: {str(exc)[:60]}",
        })
    else:
        active_silences = [s for s in silences
                           if s.get("status", {}).get("state") == "active"]
        checks.append({
            "check": "alertmanager_silences",
            "status": "pass",
            "detail": f"{len(active_silences)} active silence(s)",
        })

    return checks


def format_output(section, checks, json_output=False):
    """Format and print check results."""
    if json_output:
        return {"section": section, "checks": checks}

    _lib_checks.print_section(section, checks, 40)
    return None


def main():
    """CLI entry point: BYO Prometheus & Alertmanager integration verification."""
    parser = ToolArgumentParser(
        description=i18n_text(
            "檢查你自己的 Prometheus 與 Alertmanager 有沒有正確接上平台",
            "Check that your own Prometheus and Alertmanager are connected to the platform correctly"),
    )
    parser.add_argument(
        "target",
        choices=["prometheus", "alertmanager", "all"],
        help=i18n_text("要檢查哪一個；all 是兩個都檢查",
                       "Which one to check; all is both"),
    )
    add_prometheus_arg(parser,
                       help_text=i18n_text(
                           "Prometheus 的位址（預設：$PROMETHEUS_URL，否則 http://localhost:9090）",
                           "Prometheus address (default: $PROMETHEUS_URL, else http://localhost:9090)"))
    parser.add_argument("--alertmanager", default="http://localhost:9093",
                        type=url_type(empty="refuse"), metavar="URL",  # #3528
                        help=i18n_text("Alertmanager 的位址（預設：http://localhost:9093）",
                                       "Alertmanager address (default: http://localhost:9093)"))
    add_json_arg(parser)
    args = parser.parse_args()

    all_results = []
    every_row = []  # #452/#737: a transport/load failure → exit 2, not 1 (_lib_checks)

    targets = (
        ["prometheus", "alertmanager"]
        if args.target == "all"
        else [args.target]
    )

    for target in targets:
        if target == "prometheus":
            checks = check_prometheus(args)
        elif target == "alertmanager":
            checks = check_alertmanager(args)
        else:
            continue

        every_row.extend(dict(c, section=target) for c in checks)
        if args.json:
            all_results.append({"section": target, "checks": checks})
        else:
            format_output(target, checks)

    # #452/#737: caller-error (cannot reach Prometheus/AM, query/API failed)
    # wins over violation — the tool could not do its job.
    status = _lib_checks.exit_code(every_row)
    if args.json:
        # #3617: a check whose read got no answer is named; the rest is the
        # partial answer (none answered: rc 2, stdout empty).
        return partial_answer({  # #3216: run() encodes it
            "tool": "byo-check",
            "status": _lib_checks.overall(every_row),
            "sections": all_results,
        }, status,
            unanswered=_lib_checks.unanswered(
                every_row, lambda c: f"{c['section']} {c['check']}: {c.get('detail', '')}"),
            of=len(every_row))

    _lib_checks.print_overall(_lib_checks.has_failure(every_row))
    sys.exit(status)


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
