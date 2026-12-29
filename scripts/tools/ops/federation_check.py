#!/usr/bin/env python3
"""federation_check.py — Multi-cluster federation integration verification.

Automates the "Verify" steps of docs/integration/federation-integration.md:
  - Edge cluster: external_labels, tenant label, federate endpoint
  - Central cluster: edge metrics received, recording rules, threshold-exporter
  - End-to-end: cross-cluster alert status, tenant health

Usage:
  # Check edge cluster
  python3 federation_check.py edge \
    --prometheus http://edge-prometheus:9090

  # Check central cluster
  python3 federation_check.py central \
    --prometheus http://central-prometheus:9090

  # Full end-to-end check (central + list of edge URLs)
  python3 federation_check.py e2e \
    --prometheus http://central-prometheus:9090 \
    --edge-urls http://edge-1:9090,http://edge-2:9090

  # JSON output for CI
  python3 federation_check.py central --prometheus http://central:9090 --json
"""

import os
import sys
import urllib.parse

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, '..'))  # Repo subdir layout
from _lib_io import add_prometheus_arg, prometheus_url  # noqa: E402
from _lib_validation import url_list_type  # noqa: E402
from _lib_prometheus import probe_health  # noqa: E402
from _lib_exitcodes import add_json_arg  # noqa: E402  (--json, one definition)
# #3133: every answer is checked by the lib; a query not answered is a failed
# check, never a missing one.
from _lib_prometheus import (  # noqa: E402
    QueryError, collapse_replicas, instant_or_error, prometheus_rules,
    prometheus_status_config, vector_count)
# The one reading of "which cluster is this Prometheus in" (#4097): byo_check
# and onboard_platform judge with the same names.
from _lib_cluster_identity import (  # noqa: E402
    CLUSTER_IDENTITY_LABEL, CLUSTER_IDENTITY_UNSET, NotAConfigRendering, cluster_identity,
    external_labels)
from _lib_exitcodes import EXIT_CALLER_ERROR, die_caller_error, partial_answer  # noqa: E402
import _lib_checks  # noqa: E402  (the checklist's exit rule and rendering)
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_i18n import i18n_text  # noqa: E402
# #4434: the one judgement of `tenant` among the external labels.
import _lib_metric_sources  # noqa: E402
# Which series the edge's recording rules need from central: the split tool's
# own answer, so the check and the split report name the same series.
from generate_rule_pack_split import edge_central_inputs, served_with_tenant  # noqa: E402
import _lib_consumer_read  # noqa: E402
from _lib_label import safe_label  # noqa: E402
import _lib_input  # noqa: E402  (--edge-rules: the split tool's edge-rules/)

# The module's one query call: (rows, None) or (None, why).
query_prometheus = instant_or_error

#: How many user_threshold rows central sees, replica-independent (#3483).
THRESHOLD_ROWS_QUERY = f"count({collapse_replicas('user_threshold')})"


def _query_failed(check, err):
    """The check a query that was not answered produces (#452/#737: a
    caller error, exit 2; #3133: on every step, never left out)."""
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


def check_edge(prom_url):
    """Verify edge cluster configuration."""
    checks = []

    # 1. Prometheus reachable (shared probe_health — scheme-validated; r3 W2)
    _body, probe_err = probe_health(f"{prom_url}/-/healthy")
    if probe_err is None:
        checks.append({
            "check": "edge_prometheus_reachable",
            "status": "pass",
            "detail": f"Prometheus at {prom_url} is healthy",
        })
    else:
        checks.append({
            "check": "edge_prometheus_reachable",
            "status": "fail",
            "caller_error": True,  # #452/#737: transport failure = caller-error (exit 2)
            "detail": f"Cannot reach: {probe_err[:60]}",
        })
        return checks

    # 2. external_labels configured
    try:
        config_yaml = prometheus_status_config(prom_url)
        # A text that is not Prometheus' rendering of a config (empty, no
        # top-level `global:`) was not read: "no external_labels" would be a
        # measurement that never happened.
        labels = external_labels(config_yaml)
    except (QueryError, NotAConfigRendering) as exc:
        # #3133: unreachable, an error status or a malformed answer — all
        # caller-error; a `status: error` used to read as "no external_labels".
        checks.append({
            "check": "edge_external_labels",
            "status": "fail",
            "caller_error": True,
            "detail": f"Config API failed: {str(exc)[:60]}",
        })
    else:
        if labels is None:
            checks.append({
                "check": "edge_external_labels",
                "status": "fail",
                "detail": "No external_labels configured",
            })
        elif labels.get("cluster"):
            checks.append({
                "check": "edge_external_labels",
                "status": "pass",
                "detail": "external_labels with cluster label found",
            })
        else:
            checks.append({
                "check": "edge_external_labels",
                "status": "warn",
                "detail": "external_labels found but 'cluster' label may be missing",
            })
        # ADR-401: the platform's own cluster identity. The rule packs group and
        # match per (tenant, da_cluster); Prometheus attaches this label to what
        # leaves it (alerts, /federate, remote write). Without it two edges'
        # series arrive at the centre indistinguishable and merge.
        identity = cluster_identity(labels)
        if identity:
            checks.append({
                "check": "edge_cluster_identity",
                "status": "pass",
                "detail": f"external_labels.{CLUSTER_IDENTITY_LABEL} = {identity}",
            })
        else:
            checks.append({
                "check": "edge_cluster_identity",
                "status": "fail",
                "detail": CLUSTER_IDENTITY_UNSET,
            })
        # #4434: `tenant` among the external labels is on every alert this
        # edge sends — every platform alert would carry a tenant.
        tenant_problem = _lib_metric_sources.external_tenant_problem(labels)
        checks.append({
            "check": "edge_external_tenant",
            "status": "fail" if tenant_problem else "pass",
            "detail": tenant_problem
            or f"external_labels.{_lib_metric_sources.TENANT_LABEL} is not set",
        })
        checks.append(_lib_metric_sources.judge_reserved_series(
            "edge_reserved_series", config_yaml))

    # 3. tenant label exists on metrics
    results, err = query_prometheus(prom_url, 'count by(tenant) (up{tenant!=""})')
    if err:
        checks.append(_query_failed("edge_tenant_label", err))
    elif results:
        tenants = sorted(r.get("metric", {}).get("tenant", "?") for r in results)
        checks.append({
            "check": "edge_tenant_label",
            "status": "pass",
            "detail": f"tenant label on {len(tenants)} tenant(s): {', '.join(tenants[:10])}",
        })
    else:
        checks.append({
            "check": "edge_tenant_label",
            "status": "warn",
            "detail": "No targets with tenant label found",
        })

    # 4. Federate endpoint accessible — a probe: not reaching it is the
    # finding (warn), as for the other probes (#3133 keeps probes as they are).
    federate_url = f"{prom_url}/federate?match[]=" + urllib.parse.quote('{tenant!=""}')
    content, probe_err = probe_health(federate_url)
    if probe_err:
        checks.append({
            "check": "edge_federate_endpoint",
            "status": "warn",
            "detail": f"Federate endpoint not accessible: {probe_err[:60]}",
        })
    else:
        line_count = len(content.strip().split("\n")) if content.strip() else 0
        checks.append({
            "check": "edge_federate_endpoint",
            "status": "pass" if line_count > 0 else "warn",
            "detail": f"Federate endpoint returned {line_count} lines",
        })

    return checks


def check_central(prom_url):
    """Verify central cluster configuration."""
    checks = []

    # 1. Prometheus reachable (shared probe_health — scheme-validated; r3 W2)
    _body, probe_err = probe_health(f"{prom_url}/-/healthy")
    if probe_err is None:
        checks.append({
            "check": "central_prometheus_reachable",
            "status": "pass",
            "detail": f"Prometheus at {prom_url} is healthy",
        })
    else:
        checks.append({
            "check": "central_prometheus_reachable",
            "status": "fail",
            "caller_error": True,  # #452/#737: transport failure = caller-error (exit 2)
            "detail": f"Cannot reach: {probe_err[:60]}",
        })
        return checks

    # 2. Edge metrics received, counted by the label the rule packs tell clusters
    # apart with (ADR-401). A row without it is not a cluster: central's own
    # targets have none (Prometheus adds external labels only to what leaves it),
    # and neither has an edge that does not set it; the two look the same here.
    results, err = query_prometheus(prom_url, 'count by(da_cluster) (up{tenant!=""})')
    names = [r.get("metric", {}).get("da_cluster", "") for r in results or []]
    clusters = sorted(n for n in names if n)
    if err:
        checks.append(_query_failed("central_edge_metrics", err))
    elif clusters:
        unlabelled = ("; some targets have no da_cluster (central's own, or an edge "
                      "that does not set it)" if len(clusters) < len(names) else "")
        checks.append({
            "check": "central_edge_metrics",
            "status": "pass",
            "detail": f"Metrics from {len(clusters)} cluster(s): {', '.join(clusters[:10])}{unlabelled}",
        })
    else:
        # Fallback: check tenant-labeled metrics without da_cluster. Its error is
        # a failed check (#3133) — it was discarded and read as "none found".
        results2, err2 = query_prometheus(prom_url, 'count(up{tenant!=""})')
        count, failed = ((None, _query_failed("central_edge_metrics", err2)) if err2
                         else _count("central_edge_metrics", results2))
        if failed:
            checks.append(failed)
        elif count is not None:
            checks.append({
                "check": "central_edge_metrics",
                "status": "warn",
                "detail": f"{count} tenant-labeled targets (no da_cluster label — may be single-cluster)",
            })
        else:
            checks.append({
                "check": "central_edge_metrics",
                "status": "fail",
                "detail": "No tenant-labeled metrics found on central",
            })

    # 3. threshold-exporter scrape
    # Distinct rows, not samples: each replica serves every row (#3483).
    results, err = query_prometheus(prom_url, THRESHOLD_ROWS_QUERY)
    if err:
        checks.append(_query_failed("central_threshold_exporter", err))
    elif results:
        count, failed = _count("central_threshold_exporter", results)
        checks.append(failed or {
            "check": "central_threshold_exporter",
            "status": "pass" if count > 0 else "warn",
            "detail": f"{count} user_threshold series found",
        })
    else:
        checks.append({
            "check": "central_threshold_exporter",
            "status": "fail",
            "detail": "No user_threshold metrics found",
        })

    # 4. Recording rules producing output
    results, err = query_prometheus(
        prom_url, 'count(count by(__name__) ({__name__=~"tenant:.*"}))'
    )
    if err:
        checks.append(_query_failed("central_recording_rules", err))  # #3133: was dropped
    elif results:
        count, failed = _count("central_recording_rules", results)
        checks.append(failed or {
            "check": "central_recording_rules",
            "status": "pass" if count > 0 else "warn",
            "detail": f"{count} tenant:* recording rule metric names",
        })
    else:
        checks.append({
            "check": "central_recording_rules",
            "status": "warn",
            "detail": "No tenant:* metrics found",
        })

    # 5. Alert rules loaded
    try:
        groups = prometheus_rules(prom_url, rule_type="alert", timeout=10)
    except QueryError as exc:
        # #3133: unreachable, an error status or a malformed answer — all
        # caller-error; the last two used to read as "0 alert rules" (warn).
        checks.append({
            "check": "central_alert_rules",
            "status": "fail",
            "caller_error": True,
            "detail": f"Rules API failed: {str(exc)[:60]}",
        })
    else:
        alert_count = sum(len(g.get("rules", [])) for g in groups)
        firing = sum(
            len(r.get("alerts", []))
            for g in groups
            for r in g.get("rules", [])
        )
        checks.append({
            "check": "central_alert_rules",
            "status": "pass" if alert_count > 0 else "warn",
            "detail": f"{alert_count} alert rules loaded, {firing} currently firing",
        })

    return checks


def _tenants_of(prom_url, metric):
    """``(tenants that have a row of *metric* there, None)`` or ``(None, why)``."""
    rows, err = query_prometheus(prom_url, f'group by(tenant) ({metric}{{tenant!=""}})')
    if err:
        return None, err
    return {r.get("metric", {}).get("tenant", "") for r in rows or []}, None


def _named(tenants):
    listed = sorted(tenants)
    return ", ".join(listed[:10]) + (f" (+{len(listed) - 10} more)" if len(listed) > 10 else "")


#: The series threshold-exporter always serves, and what central having none is.
#: tenant_metadata_info has a row per tenant whatever the tenant declares; no
#: user_threshold means no tenant has a threshold yet, which a new platform is;
#: no da_tenant_namespace, a threshold-exporter that does not serve it yet.
#: The others are served only where a tenant declares them: none is an answer.
_NONE_ON_CENTRAL = {"tenant_metadata_info": "fail", "da_tenant_namespace": "warn",
                    "user_threshold": "warn"}


def _record_names(paths):
    """The ``record:`` names of the rule files *paths*; an unreadable file is
    the caller's error (ConsumerReadError)."""
    return {rule["record"]
            for rule_file in _lib_consumer_read.prometheus_rule_files(paths)
            for doc in rule_file.documents
            for group in doc.get("groups", [])
            for rule in group.get("rules", []) if "record" in rule}


#: What judges an `absence` custom alert, on central alone once the pack is
#: split (generate_rule_pack_split.absence_judgement).
_ABSENCE_JUDGEMENT = ("custom:absence__", "custom:threshold:absence__")


def _judge_edge_rules_loaded(rules, expected):
    """Every recording rule of ``--edge-rules`` is loaded on this edge and its
    last evaluation succeeded. Without it, an edge whose rule files did not
    load reads the same as one that evaluates nothing on purpose.

    By name: Prometheus prints an expression its own way. An older pack's
    absence verdict is the leftover that raises a false alert (this edge would
    judge a tenant that runs elsewhere, and central reads the same name)."""
    name = "edge_rules_loaded"
    loaded = {r.get("name", "") for r in rules}
    leftover = {n for n in loaded if n.startswith(_ABSENCE_JUDGEMENT)}
    if leftover:
        return {"check": name, "status": "fail",
                "detail": f"{len(leftover)} recording rule(s) of an older custom-alerts pack judge an "
                          f"absence on this edge: {_named(leftover)}. Central judges it now, and "
                          "would alert for every tenant this cluster does not run; recompile the pack, "
                          "split it again and replace the older one"}
    missing = expected - loaded
    if missing:
        return {"check": name, "status": "fail",
                "detail": f"{len(missing)} of {len(expected)} recording rules of --edge-rules are "
                          f"not loaded: {_named(missing)}. Check rule_files (or the "
                          "PrometheusRule selector) on this edge"}
    failing = {r.get("name", "") for r in rules
               if r.get("name") in expected and r.get("health") == "err"}
    if failing:
        return {"check": name, "status": "fail",
                "detail": f"{len(failing)} recording rule(s) fail to evaluate: {_named(failing)}. "
                          "The edge's /rules page has the error"}
    pending = {r.get("name", "") for r in rules
               if r.get("name") in expected and r.get("health") == "unknown"}
    if pending:
        return {"check": name, "status": "warn",
                "detail": f"{len(pending)} recording rule(s) are loaded and not evaluated yet: "
                          f"{_named(pending)}. Run this again after an evaluation interval"}
    return {"check": name, "status": "pass",
            "detail": f"all {len(expected)} recording rules of --edge-rules are loaded and evaluate"}


def _central_inputs_of(rules):
    """``(series threshold-exporter serves that *rules* read, names of the rules
    not judged)``. Not judged: a rule Prometheus' parser here refuses (an edge's
    own rule may use an experimental function its Prometheus has enabled), and
    one that selects such a series by a ``__name__`` pattern: a count over every
    series selects it without needing it, so that is no missing input either."""
    def inputs(some):
        return edge_central_inputs([{"rules": [{"expr": r.get("query", "")} for r in some]}])
    unread = []
    try:
        named = inputs(rules)
    except _lib_consumer_read.InputRefused:
        answers = _lib_consumer_read.promql_metric_names([r.get("query", "") for r in rules])
        refused = [isinstance(a, _lib_consumer_read.InputRefused) for a in answers]
        unread = [r.get("name", "?") for r, bad in zip(rules, refused) if bad]
        rules = [r for r, bad in zip(rules, refused) if not bad]
        named = inputs(rules)
    patterned = [r for r in rules if "__name__" in r.get("query", "")]
    if patterned:
        exprs = [r["query"] for r in patterned]
        hit = [False] * len(exprs)
        for family in served_with_tenant():
            if family not in named:
                for i, found in enumerate(_lib_consumer_read.promql_selectors(family, exprs)):
                    hit[i] = hit[i] or bool(found)
        unread += [r.get("name", "?") for r, by_pattern in zip(patterned, hit) if by_pattern]
    return named, unread


def check_edge_central_inputs(prom_url, edge_url, expected_records=None):
    """The recording rules this edge loaded read series
    threshold-exporter serves, and it runs on central only. For each such
    series, every tenant that has a row on central has one on the edge.

    A missing tenant is a silent loss: the edge's recordings come out empty
    (or, for `da_partition_owner`, count a partition for its owner) and no
    alert says so. Read per edge from the rules it loaded, so an edge being
    prepared for the switch is judged before central depends on it.

    The edge is to pull each series whole (the match[] rule-pack-split prints):
    an edge that pulls only some tenants is named, since nothing here says
    which tenants run in its cluster. Tenants are compared, not rows.

    *expected_records*: the names ``--edge-rules`` holds, or None."""
    name = "edge_central_inputs"
    try:
        groups = prometheus_rules(edge_url, rule_type="record", timeout=10)
        rules = [r for g in groups for r in g.get("rules", [])]
        metrics, unread = _central_inputs_of(rules)
    except QueryError as exc:
        return [_query_failed(name, f"rules API: {exc}")]
    except _lib_consumer_read.ConsumerReadError as exc:
        return [{"check": name, "status": "fail", "caller_error": True,
                 "detail": f"The edge's recording rules could not be read: {str(exc)[:200]}"}]
    checks = [] if expected_records is None else [_judge_edge_rules_loaded(rules, expected_records)]
    if unread:
        checks.append({"check": f"{name}/unread_rules", "status": "warn",
                       "detail": f"{len(unread)} recording rule(s) not judged: this tool's PromQL parser "
                                 "refuses them, or they select series by a __name__ pattern: "
                                 f"{_named(unread)}. Check by hand whether they need a series "
                                 "of central"})
    if not metrics:
        checks.append({"check": name, "status": "pass",
                       "detail": "No recording rule here reads a series threshold-exporter serves"
                       if rules else
                       "This edge loaded no recording rule: central evaluates the whole pack. If it "
                       "should run edge-rules/, name them with --edge-rules"})
        return checks
    for metric in metrics:
        check = f"{name}/{metric}"
        central, err = _tenants_of(prom_url, metric)
        if err:
            checks.append(_query_failed(check, f"central: {err}"))
            continue
        edge, err = _tenants_of(edge_url, metric)
        if err:
            checks.append(_query_failed(check, f"edge: {err}"))
            continue
        missing, extra = central - edge, edge - central
        if missing:
            checks.append({
                "check": check,
                "status": "fail",
                "detail": f"{len(missing)} of central's {len(central)} tenant(s) have no {metric} "
                          f"on this edge: {_named(missing)}. Its recording rules read it: add "
                          f"'{{__name__=\"{metric}\"}}' to the job that federates from central "
                          "(docs/integration/federation-integration.md)",
            })
        elif not central and metric in _NONE_ON_CENTRAL:
            checks.append({
                "check": check,
                "status": _NONE_ON_CENTRAL[metric],
                "detail": f"central has no {metric} at all, so neither has this edge. "
                          "Look for a metric_relabel_configs on central that drops it, or a "
                          "threshold-exporter older than this tool",
            })
        elif extra:
            checks.append({
                "check": check,
                "status": "warn",
                "detail": f"{len(extra)} tenant(s) have {metric} on this edge and not on central: "
                          f"{_named(extra)}. The edge does not read it from this central, or "
                          "central lost them",
            })
        else:
            checks.append({
                "check": check,
                "status": "pass",
                "detail": f"{metric}: the same {len(central)} tenant(s) as central",
            })
    return checks


def check_e2e(prom_url, edge_urls, expected_records=None):
    """End-to-end verification; *expected_records* as in
    ``check_edge_central_inputs``."""
    checks = []

    # Check each edge
    for edge_url in edge_urls:
        edge_url = edge_url.strip()
        if not edge_url:
            continue
        edge_checks = check_edge(edge_url)
        # An edge that does not answer is one finding, not one per question.
        if edge_checks and edge_checks[0]["status"] == "pass":
            edge_checks += check_edge_central_inputs(prom_url, edge_url, expected_records)
        for c in edge_checks:
            c["check"] = f"edge({edge_url.split('//')[1].split(':')[0]})/{c['check']}"
        checks.extend(edge_checks)

    # Check central
    central_checks = check_central(prom_url)
    checks.extend(central_checks)

    # Cross-cluster vector matching test
    results, err = query_prometheus(
        prom_url,
        "count(tenant:alert_threshold:mysql_connection_usage_percent > 0)"
    )
    if err:
        checks.append(_query_failed("e2e_cross_cluster_matching", err))  # #3133: was dropped
    elif results:
        count, failed = _count("e2e_cross_cluster_matching", results)
        checks.append(failed or {
            "check": "e2e_cross_cluster_matching",
            "status": "pass" if count > 0 else "warn",
            "detail": f"{count} tenant(s) have cross-cluster threshold matching",
        })
    else:
        checks.append({
            "check": "e2e_cross_cluster_matching",
            "status": "warn",
            "detail": "No cross-cluster matching output (may need data + threshold)",
        })

    return checks


def format_output(section, checks):
    """Format and print check results."""
    _lib_checks.print_section(section, checks, 45)


def main():
    """CLI entry point: Multi-cluster federation integration verification."""
    parser = ToolArgumentParser(
        description=i18n_text(
            "檢查多叢集的邊緣與中央有沒有接好",
            "Check that the edges and the central cluster are connected correctly"),
    )
    parser.add_argument(
        "target",
        choices=["edge", "central", "e2e"],
        help=i18n_text("要檢查邊緣、中央，還是全部",
                       "Check an edge, the central cluster, or everything"),
    )
    add_prometheus_arg(parser,
                       help_text=i18n_text(
                           "要檢查的 Prometheus；e2e 時給中央的位址（預設：$PROMETHEUS_URL，否則 http://localhost:9090）",
                           "Prometheus to check; for e2e, the central one (default: $PROMETHEUS_URL, else http://localhost:9090)"))
    parser.add_argument("--edge-urls", type=url_list_type(empty="refuse"), metavar="URLS",
                        help=i18n_text("每台邊緣 Prometheus 的位址，用逗號分隔；e2e 用",
                                       "Addresses of the edge Prometheus servers, separated by commas; for e2e"))
    _lib_input.add_input(
        parser, "--edge-rules", select=_lib_consumer_read.RULE_PACKS,
        empty=_lib_input.EMPTY_REFUSED, metavar="DIR",
        help=i18n_text(
            "rule-pack-split 寫出的 edge-rules 目錄；給了就確認每台邊緣都載入了裡面的規則，e2e 用",
            "The edge-rules directory rule-pack-split wrote; with it, every edge must have loaded those rules; for e2e"))
    add_json_arg(parser)
    args = parser.parse_args()
    if args.edge_rules is not None and args.target != "e2e":
        parser.error("--edge-rules is for e2e mode")

    if args.target == "edge":
        checks = check_edge(prometheus_url(args.prometheus))  # #3528: env judged here
        section = "edge"
    elif args.target == "central":
        checks = check_central(prometheus_url(args.prometheus))
        section = "central"
    elif args.target == "e2e":
        # #3528: url_list_type parsed it — a list, every item a usable URL
        edge_urls = args.edge_urls or []
        if not edge_urls:
            print("ERROR: --edge-urls required for e2e mode", file=sys.stderr)
            sys.exit(EXIT_CALLER_ERROR)
        try:
            files = _lib_input.selected(args, "edge_rules", lang="en")
            expected = _record_names(files) if files else None
        except _lib_consumer_read.ConsumerReadError as exc:
            die_caller_error(f"ERROR: --edge-rules {safe_label(str(args.edge_rules))}: "
                             f"{_lib_consumer_read.error_text(exc)}. It reads what rule-pack-split "
                             "writes without --operator")
        old = {n for n in expected or () if n.startswith(_ABSENCE_JUDGEMENT)}
        if old:
            die_caller_error(f"ERROR: --edge-rules {safe_label(str(args.edge_rules))}: split from a "
                             f"custom-alerts pack an older da-tools compiled ({_named(old)}); "
                             "recompile it and split again")
        if expected is not None and not expected:
            die_caller_error(f"ERROR: --edge-rules {safe_label(str(args.edge_rules))}: "
                             "no recording rule in it")
        checks = check_e2e(prometheus_url(args.prometheus), edge_urls, expected)
        section = "e2e"
    else:
        sys.exit(EXIT_CALLER_ERROR)

    # #452/#737: transport/connectivity failures (cannot reach Prometheus,
    # query/API failed) are caller-errors (exit 2), not findings (exit 1).
    status = _lib_checks.exit_code(checks)

    if args.json:
        # #3617: see byo-check — the unanswered checks named, or rc 2 with
        # stdout empty when none was answered.
        return partial_answer({  # #3216: run() encodes it
            "tool": "federation-check",
            "section": section,
            "status": _lib_checks.overall(checks),
            "checks": checks,
        }, status,
            unanswered=_lib_checks.unanswered(
                checks, lambda c: f"{c['check']}: {c.get('detail', '')}"),
            of=len(checks))
    format_output(section, checks)
    _lib_checks.print_overall(_lib_checks.has_failure(checks))
    sys.exit(status)


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
