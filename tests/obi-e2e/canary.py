#!/usr/bin/env python3
"""Experiment: what on a node can tell that OBI measures nothing there?

Candidates, each on two nodes:

  self     OBI measures itself: Prometheus' scrape of OBI is the traffic
  scrape   a canary whose only traffic is Prometheus, over a kept-alive connection
  probe    a canary the kubelet's httpGet probe calls too, on new connections

Beside them, two tenant workloads, to see whether they are measured when the
candidates are: a Python server (kernel probes) and Prometheus (a large Go one).

Needs what run.py needs. Exit: 0 measured, whatever the answers / 2 set-up.
"""
from __future__ import annotations

import json
import re
import secrets
import sys
import time

import run as e2e
from run import GUIDE, HERE, HTTP, MANIFESTS, Cluster, SetupFailed, guide_yaml, run
from _lib_yaml_strict import strict_safe_load

KIND = re.compile(r"^(?:obi|team-a)[.](self|scrape|probe|python|large|obi)-")
IMAGE = "quay.io/prometheus/node-exporter:v1.9.1"
NODES = ("worker", "worker2")
ALL = {(n, k) for n in NODES for k in ("self", "scrape", "probe", "python", "large")}


def workload(namespace: str, kind: str, container: dict, volumes: list[dict] | None = None) -> dict:
    labels = {"app": "obi-canary" if namespace == "obi" else "tenant", "kind": kind}
    return {"apiVersion": "apps/v1", "kind": "DaemonSet", "metadata": {"name": kind, "namespace": namespace},
            "spec": {"selector": {"matchLabels": labels}, "template": {"metadata": {"labels": labels}, "spec": {
                "terminationGracePeriodSeconds": 1, "volumes": volumes or [],
                "containers": [{"name": kind, **container}]}}}}


def workloads(images: dict[str, str]) -> list[dict]:
    exporter = {"image": IMAGE, "args": ["--collector.disable-defaults", "--web.listen-address=:9100"],
                "ports": [{"name": "metrics", "containerPort": 9100}]}

    def probe(path: str, port: int) -> dict:
        return {"readinessProbe": {"httpGet": {"path": path, "port": port}, "periodSeconds": 10}}
    return [
        workload("obi", "scrape", exporter), workload("obi", "probe", {**exporter, **probe("/", 9100)}),
        workload("team-a", "large", {"image": images["PROMETHEUS_IMAGE"], **probe("/-/ready", 9090)}),
        workload("team-a", "python", {
            "image": images["PYTHON_IMAGE"], "command": ["python3", "/app/app.py", "serve"], **probe("/orders", 8080),
            "volumeMounts": [{"name": "app", "mountPath": "/app"}]}, [{"name": "app", "configMap": {"name": "app"}}])]


def short(node: str) -> str:
    return node.rsplit("-", 1)[-1]


def watch(cluster: Cluster, what: str, seconds: int, until: set | None = None) -> None:
    """Print each change of OBI's `up` and of what is not measured."""
    start, last = time.monotonic(), None
    while time.monotonic() - start < seconds:
        try:
            up = {short(r["metric"]["node"]): r["value"][1] for r in cluster.query('up{job="obi"}')}
            rows = cluster.query(f"group by(node, exported_instance) ({HTTP})")
        except SetupFailed as exc:
            print(f"  query failed: {str(exc)[:120]}", flush=True)
            time.sleep(3)
            continue
        seen = {(short(r["metric"]["node"]), m[1].replace("obi", "self")) for r in rows
                if (m := KIND.match(r["metric"]["exported_instance"]))}
        dark = ALL - seen
        if (up, dark) != last:
            last = (up, dark)
            print(f"  {what} {time.monotonic() - start:5.0f}s  obi up {up}  not measured "
                  f"{'ALL' if dark == ALL else sorted(dark)}", flush=True)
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
    for number in range(4):
        print(f"OBI restart {number}", flush=True)
        cluster.kubectl("-n", "obi", "delete", "pod", "-l", "app.kubernetes.io/name=obi")
        watch(cluster, f"restart {number}", 150, set())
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
    watch(cluster, "back", 150, set())
    print("OBI up, instruments nothing", flush=True)
    obi_config(cluster, {**config, "discovery": {"instrument": [{"k8s_namespace": "nobody"}]}})
    watch(cluster, "blind", 120)
    obi_config(cluster, config)
    watch(cluster, "recovered", 150, set())


def main() -> int:
    name = f"obi-canary-{secrets.token_hex(4)}"
    cluster = Cluster(f"kind-{name}")
    images = e2e.image_refs()
    text = GUIDE.read_text(encoding="utf-8")
    config, scrape = guide_yaml(text, "discovery"), guide_yaml(text, "scrape_configs")
    config["discovery"]["instrument"].append({"k8s_namespace": "obi"})
    # Replaces the default list, which excludes OBI itself.
    config["discovery"]["default_exclude_instrument"] = [{"exe_path": "*otelcol*"}]
    scrape["global"] = {"scrape_interval": "15s"}
    scrape["scrape_configs"].append({
        "job_name": "obi-canary",
        "kubernetes_sd_configs": [{"role": "pod", "namespaces": {"names": ["obi"]}}],
        "relabel_configs": [
            {"source_labels": ["__meta_kubernetes_pod_label_app"], "regex": "obi-canary", "action": "keep"},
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
        for ns in ("obi", "monitoring", "team-a"):
            cluster.kubectl("create", "namespace", ns)
        cluster.configmap("obi", "obi", {"obi.yaml": json.dumps(config)})
        cluster.configmap("monitoring", "prometheus", {"prometheus.yml": json.dumps(scrape)})
        cluster.configmap("team-a", "app", {"app.py": (HERE / "app.py").read_text(encoding="utf-8")})
        docs += workloads(images)
        cluster.kubectl("apply", "-f", "-", stdin=json.dumps({"apiVersion": "v1", "kind": "List", "items": docs}))
        for ns, what in (("obi", "ds/scrape"), ("obi", "ds/probe"), ("team-a", "ds/large"), ("team-a", "ds/python"),
                         ("obi", "ds/obi")):
            cluster.kubectl("-n", ns, "rollout", "status", what, "--timeout=240s")
        cluster.kubectl("-n", "monitoring", "rollout", "status", "deploy/prometheus", "--timeout=240s")
        experiment(cluster, config)
        for row in cluster.query(f'{HTTP}'):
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
