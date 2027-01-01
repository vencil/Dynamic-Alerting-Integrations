#!/usr/bin/env python3
"""Experiment: can a canary on every node tell that OBI measures nothing there?

Two canaries run on each node, both scraped by Prometheus:

  scrape   its only traffic is Prometheus, over one kept-alive connection
  probe    the kubelet's httpGet probe calls it too, on a new connection each time

Asked of each: is it measured again after OBI restarts, and does
"up but not measured" name the right node when OBI is gone from one node, and
when OBI runs but instruments nothing?

Needs what run.py needs. Exit: 0 measured, whatever the answers / 2 set-up.
"""
from __future__ import annotations

import json
import secrets
import sys
import time

import run as e2e
from run import GUIDE, HTTP, MANIFESTS, Cluster, SetupFailed, guide_yaml, run
from _lib_yaml_strict import strict_safe_load

KINDS = ("scrape", "probe")
IMAGE = "quay.io/prometheus/node-exporter:v1.9.1"
NOT_MEASURED = ('group by(node, kind) (up{{job="obi-canary"}} == 1) unless on(node, kind) '
                'label_replace(group by(node, exported_instance) ({http}{{namespace="obi"}}), '
                '"kind", "$1", "exported_instance", "obi[.]canary-([a-z]+)-.*")').format(http=HTTP)


def canary(kind: str) -> dict:
    container = {"name": "canary", "image": IMAGE,
                 "args": ["--collector.disable-defaults", "--web.listen-address=:9100"],
                 "ports": [{"name": "metrics", "containerPort": 9100}]}
    if kind == "probe":
        container["readinessProbe"] = {"httpGet": {"path": "/", "port": "metrics"}, "periodSeconds": 10}
    labels = {"app": "obi-canary", "kind": kind}
    return {"apiVersion": "apps/v1", "kind": "DaemonSet", "metadata": {"name": f"canary-{kind}", "namespace": "obi"},
            "spec": {"selector": {"matchLabels": labels},
                     "template": {"metadata": {"labels": labels}, "spec": {"containers": [container]}}}}


def pairs(rows: list[dict]) -> set[tuple[str, str]]:
    return {(r["metric"]["node"].rsplit("-", 1)[-1], r["metric"]["kind"]) for r in rows}


def watch(cluster: Cluster, what: str, seconds: int, until: set | None = None) -> None:
    """Print each change of OBI's `up` and of the canaries not measured."""
    start, last = time.monotonic(), None
    while time.monotonic() - start < seconds:
        try:
            up = {r["metric"]["node"].rsplit("-", 1)[-1]: r["value"][1] for r in cluster.query('up{job="obi"}')}
            dark = pairs(cluster.query(NOT_MEASURED))
        except SetupFailed as exc:
            print(f"  query failed: {str(exc)[:120]}", flush=True)
            continue
        if (up, dark) != last:
            last = (up, dark)
            print(f"  {what} {time.monotonic() - start:5.0f}s  obi up {up}  not measured {sorted(dark)}", flush=True)
        if until is not None and dark == until and time.monotonic() - start > 30 and len(up) == 2:
            return
        time.sleep(3)
    if until is not None:
        print(f"  {what}: NEVER reached {sorted(until)} in {seconds}s", flush=True)


def obi_config(cluster: Cluster, config: dict) -> None:
    cluster.configmap("obi", "obi", {"obi.yaml": json.dumps(config)})
    cluster.kubectl("-n", "obi", "rollout", "restart", "ds/obi")
    cluster.kubectl("-n", "obi", "rollout", "status", "ds/obi", "--timeout=240s")


def experiment(cluster: Cluster, config: dict) -> None:
    print("start", flush=True)
    watch(cluster, "start", 300, set())
    for number in range(5):
        print(f"OBI restart {number}", flush=True)
        cluster.kubectl("-n", "obi", "delete", "pod", "-l", "app.kubernetes.io/name=obi")
        watch(cluster, f"restart {number}", 240, set())
    print("OBI gone from one node", flush=True)
    node = cluster.query('up{job="obi"}')[0]["metric"]["node"]
    affinity = {"nodeAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": {"nodeSelectorTerms": [
        {"matchExpressions": [{"key": "kubernetes.io/hostname", "operator": "NotIn", "values": [node]}]}]}}}
    cluster.kubectl("-n", "obi", "patch", "ds/obi", "--type=merge", "-p",
                    json.dumps({"spec": {"template": {"spec": {"affinity": affinity}}}}))
    print(f"  (gone from {node})", flush=True)
    watch(cluster, "one node", 150)
    cluster.kubectl("-n", "obi", "patch", "ds/obi", "--type=merge", "-p",
                    json.dumps({"spec": {"template": {"spec": {"affinity": None}}}}))
    watch(cluster, "back", 240, set())
    print("OBI up, instruments nothing", flush=True)
    obi_config(cluster, {**config, "discovery": {"instrument": [{"k8s_namespace": "nobody"}]}})
    watch(cluster, "blind", 120)
    obi_config(cluster, config)
    watch(cluster, "recovered", 240, set())


def main() -> int:
    name = f"obi-canary-{secrets.token_hex(4)}"
    cluster = Cluster(f"kind-{name}")
    images = e2e.image_refs()
    text = GUIDE.read_text(encoding="utf-8")
    config, scrape = guide_yaml(text, "discovery"), guide_yaml(text, "scrape_configs")
    config["discovery"]["instrument"].append({"k8s_namespace": "obi", "k8s_daemonset_name": "canary-*"})
    scrape["global"] = {"scrape_interval": "15s"}
    scrape["scrape_configs"].append({
        "job_name": "obi-canary",
        "kubernetes_sd_configs": [{"role": "pod", "namespaces": {"names": ["obi"]}}],
        "relabel_configs": [
            {"source_labels": ["__meta_kubernetes_pod_label_app"], "regex": "obi-canary", "action": "keep"},
            {"source_labels": ["__meta_kubernetes_pod_label_kind"], "target_label": "kind"},
            {"source_labels": ["__meta_kubernetes_pod_node_name"], "target_label": "node"}]})
    manifests = MANIFESTS.read_text(encoding="utf-8")
    for key, ref in images.items():
        manifests = manifests.replace(f"${{{key}}}", ref)
    docs = [d for d in map(strict_safe_load, manifests.split("\n---\n"))
            if d["kind"].startswith("ClusterRole") or d["metadata"].get("namespace") == "obi"
            or (d["metadata"].get("namespace") == "monitoring" and d["metadata"]["name"] in ("reader", "prometheus"))]
    (obi,) = [d for d in docs if d["kind"] == "DaemonSet"]
    container = obi["spec"]["template"]["spec"]["containers"][0]
    container["env"] = [e for e in container["env"] if e["name"] != "OTEL_EBPF_PROMETHEUS_TTL"]
    try:
        run("kind", "create", "cluster", "--name", name, "--image", e2e.KIND_NODE_IMAGE, "--wait", "120s",
            "--config", "-", stdin=json.dumps({"kind": "Cluster", "apiVersion": "kind.x-k8s.io/v1alpha4", "nodes": [
                {"role": "control-plane"}, {"role": "worker"}, {"role": "worker"}]}))
        for ns in ("obi", "monitoring"):
            cluster.kubectl("create", "namespace", ns)
        cluster.configmap("obi", "obi", {"obi.yaml": json.dumps(config)})
        cluster.configmap("monitoring", "prometheus", {"prometheus.yml": json.dumps(scrape)})
        docs += [canary(kind) for kind in KINDS]
        cluster.kubectl("apply", "-f", "-", stdin=json.dumps({"apiVersion": "v1", "kind": "List", "items": docs}))
        for what in ("ds/canary-scrape", "ds/canary-probe", "ds/obi"):
            cluster.kubectl("-n", "obi", "rollout", "status", what, "--timeout=240s")
        cluster.kubectl("-n", "monitoring", "rollout", "status", "deploy/prometheus", "--timeout=240s")
        experiment(cluster, config)
        for row in cluster.query(f'{HTTP}{{namespace="obi"}}'):
            print({k: v for k, v in row["metric"].items() if not k.startswith("__")}, row["value"][1], flush=True)
        e2e.diagnostics(cluster)
    except SetupFailed as exc:
        e2e.diagnostics(cluster)
        print(f"could not run: {exc}", file=sys.stderr)
        return 2
    finally:
        run("kind", "delete", "cluster", "--name", name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
