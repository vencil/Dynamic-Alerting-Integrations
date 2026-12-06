"""Vector's scrape ports are reachable only from the scraping Prometheus (#1595 D2④).

WHY: with `metrics.enabled` on by default, Vector's self-telemetry on
`metrics.port` names the pipeline's components, the tenant projection's among
them, with their event counts; the log-projection generator (its own Deployment) serves the projected
tenant count and the config hash. Before this chart shipped no NetworkPolicy, so
any pod that could reach a Vector pod IP read them. Vector takes no other inbound traffic (api disabled, kubernetes_logs reads
node files), so the policy admits ONLY the scrape ports, ONLY from the scrape
namespace, and denies all ingress when no scrape port is rendered.

WHAT IS CHECKED (rendered with `helm template`):
* default: one Ingress-only policy selecting the DaemonSet's pods, one rule, from
  the `monitoring` namespace, on exactly `metrics.port`;
* every policy admits exactly the scrape ports of the pods it selects (the
  DaemonSet's `metrics`, the generator Deployment's `proj-metrics`, derived from
  the rendered containers, so a new listener without a policy port, or a policy
  port nothing listens on, is red), and every workload with a scrape port is
  selected by one policy;
* `scrapeNamespaceLabel: null` -> any namespace (`namespaceSelector: {}`), never
  a rule without `from` (which would admit every source);
* no scrape port -> `ingress: []` (deny all);
* `networkPolicy.enabled=false` renders nothing.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "tests"))

from _helm_gate import HAS_HELM  # noqa: E402

_CHART = str(_REPO / "helm" / "vector")
_PROJ = ["--set", "logProjection.enabled=true",
         "--set", "logProjection.state.namespace=tenant-api",
         "--set", "logProjection.confd.namespace=monitoring",
         "--set", "logProjection.generator.image.tag=v9.9.9"]

pytestmark = pytest.mark.skipif(not HAS_HELM, reason="helm CLI not on PATH")


def _render(*args: str) -> list[dict]:
    out = subprocess.run(["helm", "template", "t", _CHART, "-n", "x", *args],
                         check=True, capture_output=True, text=True, encoding="utf-8", timeout=120).stdout
    return [d for d in yaml.safe_load_all(out) if d]


def _policies(docs):
    return [d for d in docs if d["kind"] == "NetworkPolicy"]


def _workload_ports(w) -> set[int]:
    spec = w["spec"]["template"]["spec"]
    return {p["containerPort"]
            for c in spec["containers"] + (spec.get("initContainers") or [])
            for p in c.get("ports") or [] if p["name"] in ("metrics", "proj-metrics")}


def _scrape_ports(docs) -> set[int]:
    ds = next(d for d in docs if d["kind"] == "DaemonSet")
    return _workload_ports(ds)


def _admitted(policy) -> set[int]:
    return {p["port"] for rule in policy["spec"].get("ingress") or [] for p in rule["ports"]}


def test_default_admits_only_the_scrape_port_from_monitoring():
    docs = _render()
    [np] = _policies(docs)
    ds = next(d for d in docs if d["kind"] == "DaemonSet")
    assert np["spec"]["podSelector"]["matchLabels"].items() <= \
        ds["spec"]["template"]["metadata"]["labels"].items()
    assert np["spec"]["policyTypes"] == ["Ingress"]
    [rule] = np["spec"]["ingress"]
    assert rule["from"] == [{"namespaceSelector": {"matchLabels": {
        "kubernetes.io/metadata.name": "monitoring"}}}]
    assert _admitted(np) == _scrape_ports(docs) == {9598}


@pytest.mark.parametrize("args", [[], _PROJ, ["--set", "metrics.port=9700", *_PROJ],
                                  ["--set", "logProjection.generator.metricsPort=9700", *_PROJ]])
def test_admitted_ports_are_exactly_the_scrape_listeners(args):
    docs = _render(*args)
    workloads = [d for d in docs if d["kind"] in ("DaemonSet", "Deployment")]
    covered = []
    for np in _policies(docs):
        sel = np["spec"]["podSelector"]["matchLabels"]
        [w] = [w for w in workloads if sel.items() <= w["spec"]["template"]["metadata"]["labels"].items()]
        covered.append(w["metadata"]["name"])
        assert _admitted(np) == _workload_ports(w), w["metadata"]["name"]
        assert _admitted(np), "a scrape port is rendered in every case here"
    assert sorted(covered) == sorted(w["metadata"]["name"] for w in workloads if _workload_ports(w))


def test_null_namespace_label_means_any_namespace_not_any_source():
    [np] = _policies(_render("--set", "networkPolicy.scrapeNamespaceLabel=null"))
    [rule] = np["spec"]["ingress"]
    assert rule["from"] == [{"namespaceSelector": {}}]


def test_no_scrape_port_denies_all_ingress():
    docs = _render("--set", "metrics.enabled=false")
    [np] = _policies(docs)
    assert _scrape_ports(docs) == set()
    assert np["spec"]["policyTypes"] == ["Ingress"]
    assert np["spec"]["ingress"] == []


def test_disabled_renders_no_policy():
    assert _policies(_render("--set", "networkPolicy.enabled=false")) == []


def test_absent_map_takes_the_secure_default():
    """`helm upgrade --reuse-values` from a pre-0.11.0 release has no
    `networkPolicy` map. That must render the default policy (monitoring only),
    not fail the upgrade, not drop the policy, and not open every namespace."""
    [np] = _policies(_render("--set", "networkPolicy=null"))
    [rule] = np["spec"]["ingress"]
    assert rule["from"] == [{"namespaceSelector": {"matchLabels": {
        "kubernetes.io/metadata.name": "monitoring"}}}]
