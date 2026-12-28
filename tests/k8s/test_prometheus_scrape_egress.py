"""Prometheus egress admits every port a platform chart asks it to scrape (#1291).

WHY: `k8s/03-monitoring/network-policies.yaml` default-denies egress in the
monitoring namespace, so Prometheus reaches only the ports
`allow-prometheus-egress` lists. The `platform-components` scrape job
(`configmap-prometheus.yaml`) keeps every Service labelled
`dynamic-alerting.io/scrape: platform` in ANY namespace (#1425) and scrapes the
port its `prometheus.io/port` annotation names. The two sets were written in
different files and nothing compared them: Vector's 9598 (self-telemetry) and
9599 (then the projection-gate verdict, now the log-projection sidecar) were missing, so the four Vector platform alerts
had zero series and could never fire, while every lint called them REACHABLE.
A blocked scrape looks exactly like a healthy one with nothing to report.

Tenant exporters had the same hole: the `tenant-exporters` job takes whatever
port the Service annotates, and the policy listed only mysqld's 9104, so a
PostgreSQL exporter (9187) read `up=0` on a kind cluster with Calico (#4869).
The port is the tenant's choice, so no list can be complete: the policy admits
every TCP port of a pod in the cluster, and
test_prometheus_egress_admits_any_tenant_exporter_port holds it there.

WHAT IS CHECKED: render each chart that labels a Service for the platform job
(with the values that turn those Services on), take each such Service's scrape
port (a pod port, see below), and require it in a rule of
`allow-prometheus-egress` whose peer is `namespaceSelector: {}` — the chart's
namespace is not known here, so only an any-namespace rule admits it.

SECOND CHECK (#3483): the annotated port IS the pod port. The job discovers
endpoint slices (every pod a target, one per pod address × slice port) and
keeps the target whose port equals the annotation — the target's port is the
POD's, so an annotation naming a Service port that maps elsewhere would keep
nothing and the Service would silently stop being scraped. Checked under the
default values and with the Service ports moved (an operator setting
service.internalPort must not lose the target).

SCOPE BOUNDARY: the egress end only. The ingress end is each chart's own
NetworkPolicy; measured 2026-10-31, threshold-exporter and tenant-api admit
Prometheus on these ports and the vector chart ships no NetworkPolicy; the
federation reconciler admits its metrics port from the Prometheus namespace,
and the federation gateway does too since #1595 D1b (it admitted only its listen
port before, so the scrape was refused wherever the policy was enforced). A
cluster's own default-deny in the Vector namespace is outside this repo.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO_ROOT / "tests"))

sys.path.insert(0, str(_REPO_ROOT / "tests" / "helm"))
from _render_baseline import baseline_args  # noqa: E402
import _helm  # noqa: E402

_NETPOL = _REPO_ROOT / "k8s" / "03-monitoring" / "network-policies.yaml"
_POLICY = "allow-prometheus-egress"
_PLATFORM_LABEL = "dynamic-alerting.io/scrape"

# chart -> extra `helm template` args turning on every Service it labels for
# the platform job. `-metrics` follows metrics.enabled (default on since
# #1595; set explicitly so this stays independent of the default), and
# `-log-projection-metrics` needs logProjection.enabled.
_CHARTS = {
    "helm/threshold-exporter": [],
    "helm/tenant-api": [],  # its render base comes with every render (_render)
    "helm/vector": [
        "--set", "metrics.enabled=true",
        "--set", "logProjection.enabled=true",
        "--set", "logProjection.state.namespace=tenant-api",
        "--set", "logProjection.confd.namespace=monitoring",
        "--set", "logProjection.generator.image.tag=v9.9.9",
    ],
    # #1595 D1b: both federation charts label their scrape Service for the
    # platform job. The gateway's renders under defaults (auditLog.enabled).
    "helm/federation-gateway": [],
    "helm/federation-reconciler": [],
}

# Non-vacuity anchor, LITERAL on purpose: derived from the same render it would
# let an empty render pass. Every chart file under helm/*/templates that sets
# the platform label must appear here (test_every_platform_label_template_is_rendered).
_EXPECTED = {
    ("helm/threshold-exporter", "threshold-exporter", 8080),
    ("helm/tenant-api", "tenant-api", 8080),
    ("helm/vector", "vector-metrics", 9598),
    ("helm/vector", "vector-log-projection-metrics", 9599),
    ("helm/federation-gateway", "federation-gateway", 3903),
    ("helm/federation-reconciler", "federation-reconciler", 9099),
}

_needs_helm = pytest.mark.needs_helm


_SOURCE = re.compile(r"^# Source: [^/]+/(.+)$", re.MULTILINE)
_SERVICE_KIND = re.compile(r"^kind:\s*Service\s*$", re.MULTILINE)


def _render(chart: str, extra: list[str]) -> list[dict]:
    """Rendered objects, each with `_template` = the repo path of its template.

    Taken from the `# Source:` comment helm writes above every document (the
    first path segment is the chart NAME, so it is swapped for the chart dir).
    """
    out = _helm.render(_REPO_ROOT / chart, *baseline_args(_REPO_ROOT / chart), "-n", "some-ns",
                       *extra, check=True, timeout=60)
    docs = []
    for chunk in re.split(r"^---\s*$", out.stdout, flags=re.MULTILINE):
        d = yaml.safe_load(chunk)
        if not d:
            continue
        m = _SOURCE.search(chunk)
        d["_template"] = f"{chart}/{m.group(1)}" if m else None
        docs.append(d)
    return docs


def _container_ports(docs: list[dict], selector: dict) -> dict[str, int]:
    """name -> containerPort over the workloads whose pod labels match *selector*."""
    ports: dict[str, int] = {}
    for d in docs:
        if d.get("kind") not in {"Deployment", "DaemonSet", "StatefulSet"}:
            continue
        tpl = d["spec"]["template"]
        labels = (tpl.get("metadata") or {}).get("labels") or {}
        if not all(labels.get(k) == v for k, v in selector.items()):
            continue
        for c in tpl["spec"].get("containers", []):
            for p in c.get("ports") or []:
                if p.get("name"):
                    ports[p["name"]] = int(p["containerPort"])
    return ports


def _scrape_targets(templates: set[str] | None = None,
                    charts: dict[str, list[str]] | None = None) -> set[tuple[str, str, int, int]]:
    """(chart, service, annotated port, pod port) for every platform-labelled Service.

    The pod port is the annotated port when the Service routes to it, else None.

    *templates*, when given, collects the template file each one rendered from.
    *charts* replaces _CHARTS (chart -> extra `helm template` args).
    """
    found = set()
    for chart, extra in (_CHARTS if charts is None else charts).items():
        docs = _render(chart, extra)
        for d in docs:
            md = d.get("metadata") or {}
            if d.get("kind") != "Service" or (md.get("labels") or {}).get(_PLATFORM_LABEL) != "platform":
                continue
            ann = md.get("annotations") or {}
            if ann.get("prometheus.io/scrape") != "true":
                continue
            port = int(ann["prometheus.io/port"])
            # The pod ports this Service routes to (its targetPorts, names
            # resolved against the selected pods' container ports).
            named = _container_ports(docs, d["spec"]["selector"])
            pod_ports = []
            for sp in d["spec"]["ports"]:
                target = sp.get("targetPort", sp["port"])
                if isinstance(target, str):
                    assert target in named, (
                        f"{chart} Service {md['name']}: targetPort {target!r} names no container port")
                    target = named[target]
                pod_ports.append(int(target))
            # Since #3483 the platform job scrapes pods (role: endpointslice) and
            # keeps the target on the annotated port, so the annotation names a
            # POD port. None = it names no port this Service routes to: never scraped.
            found.add((chart, md["name"], port, port if port in pod_ports else None))
            if templates is not None:
                templates.add(d["_template"])
    return found


def _admits_any_namespace(port: int) -> bool:
    """Whether `allow-prometheus-egress` admits TCP *port* of a pod in any namespace."""
    docs = [d for d in yaml.safe_load_all(_NETPOL.read_text(encoding="utf-8")) if d]
    policy = next(d for d in docs
                  if d.get("kind") == "NetworkPolicy" and d["metadata"]["name"] == _POLICY)
    assert policy["spec"]["podSelector"] == {"matchLabels": {"app": "prometheus"}}, (
        f"{_POLICY} no longer selects app=prometheus — re-check what it governs")
    for rule in policy["spec"].get("egress") or []:
        if not any(peer == {"namespaceSelector": {}} for peer in rule.get("to") or []):
            continue
        # No `ports`, or an entry without `port`, means every port (NetworkPolicy API).
        for p in rule.get("ports") or [{}]:
            if p.get("protocol", "TCP") == "TCP" and p.get("port", port) == port:
                return True
    return False


# The exporters the rule packs read, on the ports they ship with, and one port
# no exporter defaults to: an annotation may name any port.
@pytest.mark.parametrize("port", [9104, 9187, 9121, 9216, 9114, 9308, 9113, 18765])
def test_prometheus_egress_admits_any_tenant_exporter_port(port: int) -> None:
    assert _admits_any_namespace(port), (
        f"{_POLICY} (k8s/03-monitoring/network-policies.yaml) drops TCP {port}: the "
        "`tenant-exporters` job scrapes the port a tenant's Service annotates, so an "
        "exporter on it reads up=0 wherever NetworkPolicy is enforced (#4869)")


@_needs_helm
def test_rendered_targets_cover_the_literal_anchor() -> None:
    got = {(c, s, p) for c, s, p, _ in _scrape_targets()}
    missing = _EXPECTED - got
    assert not missing, (
        f"expected platform scrape targets not rendered: {sorted(missing)} — a chart "
        "renamed its Service or the render args above stopped enabling it")


@_needs_helm
def test_prometheus_egress_admits_every_platform_scrape_port() -> None:
    blocked = sorted((c, s, p, t) for c, s, p, t in _scrape_targets()
                     if not _admits_any_namespace(p))
    assert not blocked, (
        f"{_POLICY} (k8s/03-monitoring/network-policies.yaml) does not admit, to any "
        f"namespace, these platform scrape targets (chart, service, port, pod port): "
        f"{blocked}. Prometheus gets zero series from them and every alert reading "
        f"them can never fire (#1291).")


@_needs_helm
def test_every_platform_label_template_is_rendered() -> None:
    """Every template that labels a Service for the platform job is rendered here.

    Per TEMPLATE, not per chart: a chart already in _CHARTS that adds a Service
    switched off by default would otherwise pass while its port is never checked.
    Its fix is render args in _CHARTS that turn it on.
    """
    # A Service template, not a ServiceMonitor that SELECTS by the label (#1595 D1b).
    labelled = {str(p.relative_to(_REPO_ROOT)).replace("\\", "/")
                for p in (_REPO_ROOT / "helm").glob("*/templates/**/*.yaml")
                if f"{_PLATFORM_LABEL}: platform" in (text := p.read_text(encoding="utf-8"))
                and _SERVICE_KIND.search(text)}
    assert labelled, "no chart template carries the platform scrape label — glob broke"
    rendered: set[str] = set()
    _scrape_targets(rendered)
    assert labelled == rendered, (
        f"templates labelling Services for the platform job {sorted(labelled)} "
        f"!= templates this test renders a scrape Service from {sorted(rendered)}")


# Non-default Service ports: the annotation must still name the pod port. A
# chart that annotates its Service port passes under defaults (where the two
# coincide) and silently loses its target as soon as an operator moves the
# Service port — tenant-api's annotation once read service.internalPort.
_MOVED_SERVICE_PORTS = {
    "helm/threshold-exporter": ["--set", "service.port=9090"],
    "helm/tenant-api": _CHARTS["helm/tenant-api"] + ["--set", "service.internalPort=9090"],
    "helm/vector": _CHARTS["helm/vector"],
    "helm/federation-gateway": ["--set", "service.port=9090"],
    "helm/federation-reconciler": [],
}


@_needs_helm
@pytest.mark.parametrize("charts", [None, _MOVED_SERVICE_PORTS],
                         ids=["defaults", "moved-service-ports"])
def test_every_platform_scrape_annotation_names_the_pod_port(charts) -> None:
    """`platform-components` (role: endpointslice) keeps the target whose port
    equals `prometheus.io/port`; a target's port is the pod's, not the
    Service's (#3483)."""
    mismatched = sorted((c, s, p, t) for c, s, p, t in _scrape_targets(charts=charts)
                        if p != t)
    assert not mismatched, (
        f"these platform Services annotate a scrape port that is not the pod port "
        f"(chart, service, annotated port, pod port): {mismatched}. The "
        f"platform-components job keeps only the endpoint whose port equals the "
        f"annotation, so these would never be scraped. Annotate the pod port.")
