"""The kubernetes pack reads only the namespaces of the tenants declared in conf.d (#4990).

* Every recording that turns a namespaced Kubernetes series into a tenant
  (`label_replace(…, "tenant", …, "namespace", …)`) reaches the tenant set
  `tenant:namespace_declared:info`, and no rule of the pack picks namespaces
  by a pattern: the set is the one scope, not a second one beside a regex.
* On a split deployment the set's recording runs on the edge and the
  KubernetesTenantScopeMissing guard on central; the split names
  `tenant_metadata_info` as the series the edge must federate from central.
* What the guard does on that central half is run through promtool here (the
  full pack loaded at once computes the set on central and keeps it silent,
  rule-pack-kubernetes-tenant-scope_test.yaml case D).
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

import generate_rule_pack_split as grps  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
PACK = ROOT / "rule-packs" / "rule-pack-kubernetes.yaml"
SCOPE = "tenant:namespace_declared:info"
GUARD = "KubernetesTenantScopeMissing"
_TENANT_FROM_NAMESPACE = re.compile(r'"tenant",\s*"\$1",\s*"namespace"')


def _rules() -> list[dict]:
    doc = yaml.safe_load(PACK.read_text(encoding="utf-8"))
    return [r for g in doc["groups"] for r in g["rules"]]


def _records() -> dict[str, str]:
    return {r["record"]: r["expr"] for r in _rules() if "record" in r}


def _reaches_scope(expr: str, records: dict[str, str], seen: frozenset = frozenset()) -> bool:
    names = grps.metrics_read([expr])
    if SCOPE in names:
        return True
    return any(_reaches_scope(records[n], records, seen | {n})
               for n in names if n in records and n not in seen)


def test_every_namespace_to_tenant_recording_is_scoped():
    records = _records()
    derived = [name for name, expr in records.items() if _TENANT_FROM_NAMESPACE.search(expr)]
    assert derived, "the pack derives no tenant from a namespace: the check reads the wrong file"
    unscoped = [name for name in derived if not _reaches_scope(records[name], records)]
    assert unscoped == [], f"recordings that read namespaces outside the declared tenant set: {unscoped}"


def test_no_rule_picks_namespaces_by_pattern():
    """`namespace=~"…"` in a rule would be a second scope beside the set."""
    offenders = [r.get("record") or r.get("alert") for r in _rules()
                 if re.search(r'namespace\s*=~', r["expr"])]
    assert offenders == []


def test_the_split_puts_the_set_on_the_edge_and_names_its_input():
    doc = grps.load_rule_pack(str(PACK))
    edge, central = grps.split_rule_pack(doc["groups"])
    on_edge = {r.get("record") for g in edge for r in g["rules"]}
    on_central = {r.get("alert") for g in central for r in g["rules"]}
    assert SCOPE in on_edge
    assert GUARD in on_central
    assert grps.edge_central_inputs(edge) == ["tenant_metadata_info"]


_SPLIT_CENTRAL_TEST = """\
rule_files:
  - {central}
evaluation_interval: 1m
tests:
  # east federates the tenant set back with its cluster, west does not:
  # only west fires.
  - interval: 1m
    input_series:
      - series: 'tenant_metadata_info{{tenant="db-a"}}'
        values: '1x20'
      - series: 'up{{job="tenant-exporters", tenant="db-a", instance="10.1.0.1:9104", da_cluster="east"}}'
        values: '1x20'
      - series: 'tenant:namespace_declared:info{{tenant="db-a", namespace="db-a", da_cluster="east"}}'
        values: '1x20'
      - series: 'up{{job="tenant-exporters", tenant="db-a", instance="10.2.0.1:9104", da_cluster="west"}}'
        values: '1x20'
    alert_rule_test:
      - eval_time: 9m
        alertname: {guard}
        exp_alerts: []
      - eval_time: 12m
        alertname: {guard}
        exp_alerts:
          - exp_labels:
              alert_source: tenant
              maintenance: page
              severity: warning
              da_cluster: west
            exp_annotations:
              platform_summary: "Cluster west sends no tenant set — its Prometheus does not federate threshold-exporter's tenant metadata series from central, so every Kubernetes alert of the tenants there is silent"
              platform_summary_zh: "叢集 west 沒有租戶集合 — 它的 Prometheus 沒有從中央 federate threshold-exporter 的租戶 metadata 序列，該叢集上租戶的 Kubernetes 告警全部不會響"
              summary: "Kubernetes alerts are blind in cluster west — no tenant set on its Prometheus"
              summary_zh: "叢集 west 的 Kubernetes 告警看不到任何租戶 — 它的 Prometheus 沒有租戶集合"
              description: "Tenant exporters of cluster west reach central, but that cluster sends no tenant:namespace_declared:info. Its Prometheus evaluates the Kubernetes pack's recordings against an empty tenant set, so CPU, memory, restart, node and replica alerts cannot fire for its tenants. Add the federation job that pulls threshold-exporter's tenant metadata series from central to that Prometheus (docs/integration/federation-integration.md, edge evaluation)."
              description_zh: "叢集 west 的租戶 exporter 有送到中央，但該叢集沒有送 tenant:namespace_declared:info。它的 Prometheus 以空的租戶集合評估 Kubernetes pack 的錄製規則，該叢集租戶的 CPU、記憶體、重啟、節點與副本告警都不會響。請在那台 Prometheus 加上從中央拉 threshold-exporter 租戶 metadata 序列的 federation job（docs/integration/federation-integration.md 的邊緣評估一節）。"
              platform_runbook_url: "https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/docs/integration/federation-integration.md"
              runbook_url: ""
              owner: ""
              tier: ""
  # threshold-exporter gone on central: every edge loses the set with it,
  # which is ThresholdExporterAbsent's to report, not one alert per cluster.
  - interval: 1m
    input_series:
      - series: 'up{{job="tenant-exporters", tenant="db-a", instance="10.2.0.1:9104", da_cluster="west"}}'
        values: '1x20'
    alert_rule_test:
      - eval_time: 15m
        alertname: {guard}
        exp_alerts: []
"""


@pytest.mark.skipif(shutil.which("promtool") is None, reason="promtool not on PATH")
def test_the_guard_on_the_split_central_half(tmp_path):
    out = tmp_path / "split"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "tools" / "ops" / "generate_rule_pack_split.py"),
         "--rule-packs-dir", str(ROOT / "rule-packs"), "--output-dir", str(out), "--json"],
        capture_output=True, text=True, encoding="utf-8", timeout=300, check=False)
    assert proc.returncode == 0, proc.stdout[-1500:] + proc.stderr[-1500:]
    central = out / "central-rules" / PACK.name
    assert central.is_file()
    test = tmp_path / "central_test.yaml"
    test.write_text(_SPLIT_CENTRAL_TEST.format(central=central, guard=GUARD), encoding="utf-8")
    run = subprocess.run(["promtool", "test", "rules", str(test)], capture_output=True,
                         text=True, encoding="utf-8", timeout=120, check=False)
    assert run.returncode == 0, run.stdout[-3000:] + run.stderr[-2000:]
