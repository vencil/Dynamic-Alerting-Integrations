"""No tenant exporter brings in a series only the platform writes (#5140).

The rules select threshold-exporter's series by name, and match recorded
thresholds `on(tenant)`. A tenant's exporter serving `user_state_filter` puts
its tenant in maintenance outside conf.d; one serving a recorded threshold
makes the match many-to-many, and Prometheus fails that rule for every tenant.
The scrape drops both: `_lib_metric_sources.reserved_series_regex`. A label on
the exporter's OWN series can fail a rule too: two series that differ only in a
label the alert sets become one alert, which Prometheus refuses for the whole
rule. So no alert may let such a label through.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

import _lib_consumer_read
import _lib_metric_sources as sources

REPO = Path(__file__).resolve().parents[2]
PACKS = [*_lib_consumer_read.RULE_PACKS.files_under(REPO),
         *_lib_consumer_read.COMPILED_EXAMPLES.files_under(REPO)]


def _dropped(name: str) -> bool:
    return re.fullmatch(sources.reserved_series_regex(), name) is not None


def _recorded() -> set[str]:
    return {r["record"] for p in PACKS
            for g in yaml.safe_load(p.read_text(encoding="utf-8")).get("groups") or []
            for r in g["rules"] if "record" in r}


def test_every_recorded_name_is_dropped_and_the_plain_ones_are_the_ledger():
    recorded = _recorded()
    assert len(recorded) > 100
    assert [n for n in sorted(recorded) if not _dropped(n)] == []
    assert {n for n in recorded if ":" not in n} == set(sources.RECORDED_WITHOUT_COLON)
    assert {n.split(":")[0] for n in recorded if ":" in n} == set(sources.RECORDED_PREFIXES)


def test_every_family_threshold_exporter_serves_is_dropped():
    families = sources.declared_labels()[sources.THRESHOLD_EXPORTER_CHART]
    assert {"user_threshold", "user_state_filter", "da_partition_owner"} <= set(families)
    assert [f for f in families if not _dropped(f)] == []


def test_every_optional_sources_metric_is_dropped():
    """A tenant's exporter serving `obi_…` would answer for what OBI measures."""
    registry = yaml.safe_load((REPO / "rule-packs" / "threshold-registry.yaml").read_text(encoding="utf-8"))
    prefixes = [p for s in registry["optional_sources"].values() for p in s["metric_prefixes"]]
    assert "obi_" in prefixes
    assert [p for p in prefixes if not _dropped(p + "http_server_request_duration_seconds_count")] == []


@pytest.mark.parametrize("name", [
    "user_logins_total", "tenant_orders_total", "user_threshold_total", "mysql_up", "upload_total",
    "vllm:num_requests_running"])
def test_an_applications_own_name_is_kept(name):
    assert not _dropped(name)


def test_no_shipped_exporter_metric_is_dropped():
    registry = yaml.safe_load((REPO / "rule-packs" / "threshold-registry.yaml").read_text(encoding="utf-8"))
    # kube-state-metrics and the kubelet are the platform's, not a tenant's exporter.
    prefixes = [p for pack in registry["packs"].values() for p in pack.get("metric_prefixes") or []
                if sources.resolve_family(p + "x") is None]
    assert len(prefixes) > 10
    assert [p for p in prefixes if _dropped(p + "x")] == []


# ── what byo-check / federation-check edge say about a customer's config ────
_JOB = """
global: {}
scrape_configs:
  - job_name: "%s"
    metrics_path: %s
    static_configs:
      - targets: ["x:9104"]
        labels: {%s}
%s"""
_RELABEL = ("    metric_relabel_configs:\n      - source_labels: [__name__]\n"
            "        action: %s\n        regex: '%s'\n")


@pytest.mark.usefixtures("da_read_env")
@pytest.mark.parametrize("label,text,status", [
    ("no drop", _JOB % ("mysql", "/metrics", "tenant: db-a", ""), "fail"),
    ("the drop", _JOB % ("mysql", "/metrics", "tenant: db-a",
                         _RELABEL % ("drop", sources.reserved_series_regex())), "pass"),
    ("a narrow keep does the same", _JOB % ("mysql", "/metrics", "tenant: db-a",
                                            _RELABEL % ("keep", "mysql_.*")), "pass"),
    ("a drop without the recorded names", _JOB % (
        "mysql", "/metrics", "tenant: db-a", _RELABEL % ("drop", "da_.*|user_.*")), "fail"),
    ("only the thresholds of the recorded names", _JOB % (
        "mysql", "/metrics", "tenant: db-a", _RELABEL % (
            "drop", sources.reserved_series_regex().replace("|tenant_version)", ")"))), "fail"),
    ("renamed after the drop", _JOB % ("mysql", "/metrics", "tenant: db-a", _RELABEL % (
        "drop", sources.reserved_series_regex())
        + "      - source_labels: [as]\n        target_label: __name__\n"), "fail"),
    ("a keep that names a platform series", _JOB % ("mysql", "/metrics", "tenant: db-a", _RELABEL % (
        "keep", "mysql_.*|kube_node_status_condition")), "fail"),
    ("a keep that names an optional source", _JOB % ("mysql", "/metrics", "tenant: db-a", _RELABEL % (
        "keep", "mysql_.*|obi_.*")), "fail"),
    ("a keep by suffix", _JOB % ("mysql", "/metrics", "tenant: db-a",
                                 _RELABEL % ("keep", ".*_total")), "fail"),
    ("a keep of two exporters", _JOB % ("mysql", "/metrics", "tenant: db-a", _RELABEL % (
        "keep", "(mysql|redis)_.*|go_goroutines")), "pass"),
    ("an anchored keep", _JOB % ("mysql", "/metrics", "tenant: db-a",
                                 _RELABEL % ("keep", "^mysql_.*$")), "pass"),
    ("an anchored keep that names a platform series", _JOB % ("mysql", "/metrics", "tenant: db-a",
        _RELABEL % ("keep", "^mysql_.*$|^kube_node_status_condition$")), "fail"),
    ("groups after the open part add no alternatives", _JOB % ("mysql", "/metrics", "tenant: db-a",
        _RELABEL % ("keep", "mysql_.*" + "(aa|bb)" * 40)), "pass"),
    ("more alternatives than are compared", _JOB % ("mysql", "/metrics", "tenant: db-a",
        _RELABEL % ("keep", "(aa|bb)" * 40)), "fail"),
    ("a labelmap onto the name after the drop", _JOB % ("mysql", "/metrics", "tenant: db-a", _RELABEL % (
        "drop", sources.reserved_series_regex())
        + "      - action: labelmap\n        regex: exported_metric\n"
          "        replacement: __name__\n"), "fail"),
    ("a templated target after the drop", _JOB % ("mysql", "/metrics", "tenant: db-a", _RELABEL % (
        "drop", sources.reserved_series_regex())
        + "      - source_labels: [as]\n        target_label: __${1}__\n"), "fail"),
    ("a labelmap that cannot write the name", _JOB % ("mysql", "/metrics", "tenant: db-a", _RELABEL % (
        "drop", sources.reserved_series_regex())
        + "      - action: labelmap\n        regex: (.+)\n"
          "        replacement: exported_$1\n"), "pass"),
    ("a path set by relabeling", (_JOB % ("mysql", "/probe", "tenant: db-a", "")
                                  + "    relabel_configs:\n      - target_label: __metrics_path__\n"
                                    "        replacement: /metrics\n"), "fail"),
    ("a job that writes no tenant", _JOB % ("node", "/metrics", "env: test", ""), "pass"),
    ("the contract's job name", _JOB % ("tenant-exporters", "/metrics", "env: test", ""), "fail"),
    ("a probe", _JOB % ("probes", "/probe", "tenant: db-a", ""), "pass"),
    ("a federation", _JOB % ("edge", "/federate", "tenant: db-a", ""), "pass"),
    ("a federation behind a prefix", _JOB % ("edge", "/prom/federate", "tenant: db-a", ""), "pass"),
])
def test_the_check_judges_the_effect(label, text, status):
    row = sources.judge_reserved_series("reserved_series", text)
    assert row["status"] == status, (label, row)
    if status == "fail":
        assert sources.reserved_series_regex() in row["detail"]


@pytest.mark.usefixtures("da_read_env")
def test_a_config_prometheus_refuses_is_not_a_pass():
    row = sources.judge_reserved_series("reserved_series", "global: {}\nscrape_configs: 3\n")
    assert (row["status"], row.get("caller_error")) == ("fail", True), row


# ── the labels an exporter may put on its own series ────────────────────────
def _rules() -> list[tuple[str, dict]]:
    return [(p.name, r) for p in PACKS
            for g in yaml.safe_load(p.read_text(encoding="utf-8")).get("groups") or []
            for r in g["rules"]]


@pytest.mark.usefixtures("da_read_env")
def test_no_alert_lets_a_series_bring_a_label_the_alert_sets():
    """`presence: never` is da-read's proof over the expression, following the
    recording rules. A platform source's metric is taken not to carry the
    label: a tenant cannot serve it (the scrape drops the name, and `job` of
    another target cannot be forged). `tenant` is the scrape's own label."""
    rules = _rules()
    records: dict[str, list[dict]] = {}
    for _, r in rules:
        if "record" in r:
            records.setdefault(r["record"], []).append(
                {"expr": r["expr"], "labels": r.get("labels") or {}})
    names = {n for ns in _lib_consumer_read.promql_metric_names(
        [r["expr"] for _, r in rules], raise_refused=True) for n in ns}
    platform = {n: "without" for n in names - set(records) if sources.resolve_family(n)}
    alerts = [(pack, r) for pack, r in rules if "alert" in r]
    assert len(alerts) > 250
    # job="threshold-exporter" only; and severity="critical" selected, and set.
    exempt = {"ThresholdExporterDown", "Custom_absence__app_heartbeat_total__absent__w10m__for1m",
              "Custom_absence__service_status_code__absent__w10m__for1m"}
    seen, bad = set(), []
    for label in sorted({k for _, r in alerts for k in r["labels"]} | {"alertname"}):
        if label == "tenant":
            continue
        setters = [(p, r) for p, r in alerts if label == "alertname" or label in r["labels"]]
        flows = _lib_consumer_read.promql_label_flow(
            label, [r["expr"] for _, r in setters], records, metrics=platform, jobs=())
        for (pack, r), flow in zip(setters, flows):
            if flow["presence"] != "never":
                seen.add(r["alert"])
                if r["alert"] not in exempt:
                    bad.append(f"{pack}: {r['alert']} lets `{label}` through")
    assert bad == [], "drop them with `max without(...)` around the series: " + "; ".join(bad)
    assert exempt <= seen, "an exemption nothing needs"


# ── what one tenant's forged series would do to another tenant's alert ──────
_REDIS = [
    'redis_connected_clients{tenant="t-b",instance="b:1"} 9',
    *(f'user_threshold{{tenant="{t}",component="redis",metric="connected_clients",severity="warning"}} 1'
      for t in ("t-a", "t-b"))]


def _firing(tmp_path, pack: str, alert: str, series: list[str]) -> subprocess.CompletedProcess:
    doc = {"rule_files": [str(REPO / "rule-packs" / f"rule-pack-{pack}.yaml")],
           "evaluation_interval": "1m",
           "tests": [{"interval": "1m",
                      "input_series": [{"series": s.rsplit(" ", 1)[0],
                                        "values": s.rsplit(" ", 1)[1] + "x20"} for s in series],
                      "promql_expr_test": [
                          {"expr": f'count(ALERTS{{alertname="{alert}",alertstate="firing",tenant="t-b"}})',
                           "eval_time": "15m", "exp_samples": [{"labels": "{}", "value": 1}]}]}]}
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return subprocess.run(["promtool", "test", "rules", str(path)], capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=60, check=False)


@pytest.mark.skipif(shutil.which("promtool") is None, reason="promtool not installed")
def test_a_forged_recorded_threshold_would_fail_the_rule_for_every_tenant(tmp_path):
    """Why recorded names are in the drop: the forged series is t-a's, and the
    alert that is lost is t-b's."""
    run = _firing(tmp_path, "redis", "RedisHighConnections", _REDIS)
    assert run.returncode == 0, run.stdout + run.stderr
    run = _firing(tmp_path, "redis", "RedisHighConnections", [
        *_REDIS, 'tenant:alert_threshold:redis_connected_clients{tenant="t-a",instance="a:1"} 1'])
    assert run.returncode != 0
    assert "many-to-many matching not allowed" in run.stdout + run.stderr


@pytest.mark.skipif(shutil.which("promtool") is None, reason="promtool not installed")
@pytest.mark.parametrize("pack,alert,metric", [
    ("mariadb", "MariaDBDown", "mysql_up"), ("redis", "RedisDown", "redis_up")])
def test_one_tenants_extra_labels_do_not_cost_another_its_alert(tmp_path, pack, alert, metric):
    run = _firing(tmp_path, pack, alert, [
        f'{metric}{{tenant="t-b",instance="b:1"}} 0',
        *(f'{metric}{{tenant="t-a",instance="a:1",severity="{n}"}} 0' for n in (1, 2))])
    assert run.returncode == 0, run.stdout + run.stderr
