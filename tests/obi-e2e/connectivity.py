#!/usr/bin/env python3
"""Is OBI's count of failed TCP connections worth an alert?

An experiment, not a test of something shipped: it decides whether OBI stays in
this project. Three tenants call one shared PostgreSQL. Each fault is injected
once, and four views of it are compared:

  obi   obi_stat_tcp_failed_connections_total, by the calling namespace
  app   the callers' own error share: what an HTTP error alert sees, whatever
        measures it (ingress, SDK, OBI)
  pg    pg_up from postgres_exporter, next to the database

The three alerts wait equally long (1m window, 75s `for`: longer than one burst
stays in the window).

Criteria, fixed before the first run. OBI passes when all hold:
  1 db-down, policy and node-cut: `obi` fires for exactly the tenants that are
    cut off, within 120 s
  2 healthy and the four restarts: `obi` never fires
  3 in policy or node-cut `pg` stays quiet, so `obi` says something it does not
Reported and not judged: whether `app` fires as early as `obi` (then OBI only
adds the name of the dependency), each client's own failures, external targets,
the number of series.

Needs what run.py needs. Exit: 0 every criterion held / 1 one did not / 2 it
could not be measured.
"""
from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
from pathlib import Path

import overhead
import run as e2e
from run import HERE, ROOT, Cluster, SetupFailed, run, strict_safe_load

TEAMS = ("team-a", "team-b", "team-c")
MODES = ("short", "pool", "patient", "nolimit")
LIMIT = 120
WATCH = 180
FAILED = "obi_stat_tcp_failed_connections_total"
LABELS = ("k8s_src_namespace", "k8s_src_owner_name", "k8s_dst_namespace", "k8s_dst_owner_name", "dst_port",
          "network_tcp_handshake_role", "reason")
RULES = {"groups": [{"name": "connectivity", "rules": [
    # `other` is left out: seen in healthy clusters before. `unknown` is in: it is
    # what OBI calls a connect the application itself gave up on.
    {"alert": "obi", "for": "75s", "expr":
        "sum by (k8s_src_namespace, k8s_dst_owner_name) (increase(" + FAILED +
        '{network_tcp_handshake_role="client", dst_port="5432", reason!="other"}[1m])) >= 3'},
    {"alert": "app", "for": "75s", "expr":
        'sum by (namespace) (increase(app_db_calls_total{result="error"}[1m]))'
        " / sum by (namespace) (increase(app_db_calls_total[1m])) > 0.05"},
    {"alert": "pg", "for": "75s", "expr": "pg_up == 0 or absent(pg_up)"},
]}]}


def workload(ns: str, name: str, container: dict, node: str, **pod) -> dict:
    return {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": name, "namespace": ns},
            "spec": {"selector": {"matchLabels": {"app": name}}, "template": {
                "metadata": {"labels": {"app": name}},
                "spec": {"nodeSelector": {"kubernetes.io/hostname": node}, "terminationGracePeriodSeconds": 5,
                         "containers": [{"name": name, **container}], **pod}}}}


def service(ns: str, name: str, port: int) -> dict:
    return {"apiVersion": "v1", "kind": "Service", "metadata": {"name": name, "namespace": ns},
            "spec": {"selector": {"app": name}, "ports": [{"port": port}]}}


def client(ns: str, name: str, mode: str, host: str, port: int, image: str, node: str) -> dict:
    return workload(ns, name, {
        "image": image, "command": ["python3", "-u", "/app/pgclient.py", mode, host, str(port)],
        "ports": [{"name": "app-metrics", "containerPort": 9100}],
        "volumeMounts": [{"name": "app", "mountPath": "/app"}]}, node,
        volumes=[{"name": "app", "configMap": {"name": "app"}}])


def apply(cluster: Cluster, docs: list[dict]) -> None:
    cluster.kubectl("apply", "-f", "-", stdin=json.dumps({"apiVersion": "v1", "kind": "List", "items": docs}))


def exporter_image() -> str:
    registry = strict_safe_load((ROOT / "rule-packs/threshold-registry.yaml").read_text(encoding="utf-8"))
    (exporter,) = registry["packs"]["postgresql"]["exporters"]
    return f"{exporter['image']}:{exporter['tag']}@{exporter['digest']}"


def deploy(cluster: Cluster, images: dict[str, str], near: str, far: str) -> None:
    for ns in ("monitoring", "obi", "shared", *TEAMS):
        cluster.kubectl("create", "namespace", ns)
    config, docs = overhead.obi_objects("go", images["OBI_IMAGE"])
    config["prometheus_export"]["features"] += ["stats_tcp_failed_connections", "stats_tcp_successful_connections"]
    # Without the addresses: one series per pod pair would be the other choice.
    dims = ["k8s.src.namespace", "k8s.src.owner.name", "k8s.dst.namespace", "k8s.dst.owner.name", "dst.port",
            "network.tcp.handshake.role"]
    config["attributes"]["select"]["obi.stat.tcp.failed.connections"] = {"include": [*dims, "reason"]}
    config["attributes"]["select"]["obi.stat.tcp.successful.connections"] = {"include": dims}
    cluster.configmap("obi", "obi", {"obi.yaml": json.dumps(config)})
    pods = [{"role": "pod"}]
    port = "__meta_kubernetes_pod_container_port_name"
    cluster.configmap("monitoring", "prometheus", {
        "rules.yml": json.dumps(RULES),
        "prometheus.yml": json.dumps({
            "global": {"scrape_interval": "5s", "evaluation_interval": "5s"},
            "rule_files": ["/etc/prometheus/rules.yml"],
            "scrape_configs": [
                {"job_name": "obi", "kubernetes_sd_configs": pods, "relabel_configs": [
                    {"source_labels": ["__meta_kubernetes_namespace", port], "regex": "obi;metrics", "action": "keep"}]},
                {"job_name": "app", "kubernetes_sd_configs": pods, "relabel_configs": [
                    {"source_labels": [port], "regex": "app-metrics", "action": "keep"},
                    {"source_labels": ["__meta_kubernetes_namespace"], "target_label": "namespace"},
                    {"source_labels": ["__meta_kubernetes_pod_label_app"], "target_label": "client"}]},
                {"job_name": "pg", "static_configs": [{"targets": ["pg-exporter.shared:9187"]}]}]})})
    docs += [d for d in map(strict_safe_load, e2e.MANIFESTS.read_text(encoding="utf-8").replace(
        "${PROMETHEUS_IMAGE}", images["PROMETHEUS_IMAGE"]).split("\n---\n"))
        if d["metadata"].get("namespace") == "monitoring" and d["metadata"]["name"] in ("reader", "prometheus")]
    docs += [
        workload("shared", "postgres", {
            "image": images["POSTGRES_IMAGE"], "env": [{"name": "POSTGRES_HOST_AUTH_METHOD", "value": "trust"}],
            "readinessProbe": {"exec": {"command": ["pg_isready", "-h", "127.0.0.1", "-U", "postgres"]},
                               "periodSeconds": 2}}, near),
        service("shared", "postgres", 5432),
        workload("shared", "pg-exporter", {"image": exporter_image(), "env": [
            {"name": "DATA_SOURCE_NAME",
             "value": "postgresql://postgres@postgres:5432/postgres?sslmode=disable&connect_timeout=3"}]}, near),
        service("shared", "pg-exporter", 9187)]
    for ns in TEAMS:
        cluster.configmap(ns, "app", {
            name: (HERE / name).read_text(encoding="utf-8") for name in ("pgclient.py", "dbclient.py")})
        docs += [client(ns, mode, mode, "postgres.shared", 5432, images["PYTHON_IMAGE"],
                        far if ns == "team-c" else near) for mode in MODES]
    apply(cluster, docs)
    for ns, what in (("shared", "deploy/postgres"), ("shared", "deploy/pg-exporter"), ("obi", "ds/obi"),
                     ("monitoring", "deploy/prometheus"), *((ns, f"deploy/{m}") for ns in TEAMS for m in MODES)):
        cluster.kubectl("-n", ns, "rollout", "status", what, "--timeout=240s")


def firing(cluster: Cluster) -> dict[str, set[str]]:
    got: dict[str, set[str]] = {"obi": set(), "app": set(), "pg": set()}
    for r in cluster.query('ALERTS{alertstate="firing"}'):
        m = r["metric"]
        got[m["alertname"]].add(m.get("k8s_src_namespace") or m.get("namespace") or "-")
    return got


def quiet(cluster: Cluster) -> bool:
    got = firing(cluster)
    assert not any(got.values()), f"still firing {got}"
    return True


def watch(cluster: Cluster, name: str, seconds: int) -> dict:
    """When each alert first fired for whom, and what was counted meanwhile."""
    start, first = time.monotonic(), {"obi": {}, "app": {}, "pg": {}}
    while (at := time.monotonic() - start) < seconds:
        for alert, who in firing(cluster).items():
            for w in who:
                first[alert].setdefault(w, round(at))
        time.sleep(2)
    window = f"[{seconds + 10}s]"
    counted = {tuple(r["metric"].get(k, "") for k in LABELS): round(float(r["value"][1]))
               for r in cluster.query(f"sum by ({', '.join(LABELS)}) (increase({FAILED}{window})) > 0.5")}
    calls = {f"{r['metric']['namespace']}/{r['metric']['client']}": round(float(r["value"][1]))
             for r in cluster.query('sum by (namespace, client) (increase(app_db_calls_total{result="error"}'
                                    f"{window})) > 0.5")}
    print(f"\n## {name}\nfirst fired (s): {json.dumps(first)}\napplication errors: {json.dumps(calls)}", flush=True)
    for key, n in sorted(counted.items()):
        print("  " + " | ".join(v or "-" for v in key) + f" | {n}", flush=True)
    return {"first": first, "errors": calls, "counted": [[*k, n] for k, n in sorted(counted.items())]}


def measure(cluster: Cluster, images: dict[str, str], near: str, far: str) -> dict:
    out = {}
    e2e.wait("every client works and OBI counts connections to the database", lambda: (
        len(cluster.query('increase(app_db_calls_total{result="ok"}[1m]) > 0')) == len(TEAMS) * len(MODES)
        and {r["metric"]["k8s_src_namespace"] for r in cluster.query(
            'count by (k8s_src_namespace) (obi_stat_tcp_successful_connections_total{dst_port="5432",'
            'network_tcp_handshake_role="client"})')} >= set(TEAMS)), 240)
    time.sleep(60)  # the start's own failures leave the window
    out["healthy"] = watch(cluster, "healthy", WATCH)
    out["series"] = {name: int(r["value"][1]) for name in (
        FAILED, "obi_stat_tcp_successful_connections_total") for r in cluster.query(f"count({name})")}
    print("series:", out["series"])

    def restarted(name: str, *cmds: tuple[str, ...]) -> None:
        for cmd in cmds:
            cluster.kubectl(*cmd)
        out[name] = watch(cluster, name, WATCH)
        e2e.wait("quiet again", lambda: quiet(cluster), 300)

    restarted("restart-db-rolling", ("-n", "shared", "rollout", "restart", "deploy/postgres"))
    restarted("restart-db-killed", ("-n", "shared", "delete", "pod", "-l", "app=postgres", "--wait=false"))
    restarted("restart-clients", *(("-n", ns, "rollout", "restart", "deploy") for ns in TEAMS))
    restarted("restart-obi", ("-n", "obi", "rollout", "restart", "ds/obi"))

    def fault(name: str, inject, undo) -> None:
        inject()
        out[name] = watch(cluster, name, WATCH)
        undo()
        e2e.wait("quiet again", lambda: quiet(cluster), 400)

    fault("db-down", lambda: cluster.kubectl("-n", "shared", "scale", "deploy/postgres", "--replicas=0"),
          lambda: cluster.kubectl("-n", "shared", "scale", "deploy/postgres", "--replicas=1"))
    policy = {"apiVersion": "networking.k8s.io/v1", "kind": "NetworkPolicy",
              "metadata": {"name": "db", "namespace": "shared"},
              "spec": {"podSelector": {"matchLabels": {"app": "postgres"}}, "policyTypes": ["Ingress"],
                       "ingress": [{"from": [{"namespaceSelector": {"matchExpressions": [{
                           "key": "kubernetes.io/metadata.name", "operator": "NotIn", "values": ["team-a"]}]}}]}]}}
    fault("policy", lambda: apply(cluster, [policy]),
          lambda: cluster.kubectl("-n", "shared", "delete", "networkpolicy", "db"))
    address = cluster.kubectl("-n", "shared", "get", "pod", "-l", "app=postgres", "--field-selector=status.phase=Running",
                              "-o", "jsonpath={.items[0].status.podIP}")
    fault("node-cut", lambda: run("docker", "exec", far, "ip", "route", "add", "blackhole", f"{address}/32"),
          lambda: run("docker", "exec", far, "ip", "route", "del", "blackhole", f"{address}/32"))
    # A database outside the cluster: does OBI name it in any way?
    outside = cluster.kubectl("get", "node", near, "-o", "jsonpath={.status.addresses[0].address}")
    apply(cluster, [client("team-b", "outside", "short", outside, 5999, images["PYTHON_IMAGE"], near)])
    out["outside"] = watch(cluster, "outside", 60)
    return out


CUT = {"db-down": set(TEAMS), "policy": {"team-a"}, "node-cut": {"team-c"}}


def judge(out: dict) -> list[str]:
    """The criteria that did not hold."""
    bad = []
    for name, want in CUT.items():
        got = out[name]["first"]["obi"]
        if set(got) != want or max(got.values()) > LIMIT:
            bad.append(f"1 {name}: obi fired {got}, want {sorted(want)} within {LIMIT}s")
    for name in ("healthy", "restart-db-rolling", "restart-db-killed", "restart-clients", "restart-obi"):
        if got := out[name]["first"]["obi"]:
            bad.append(f"2 {name}: obi fired {got}")
    if all(out[name]["first"]["pg"] for name in ("policy", "node-cut")):
        bad.append("3 pg_up saw both policy and node-cut")
    return bad


def main() -> int:
    ap = argparse.ArgumentParser(description="Is OBI's count of failed TCP connections worth an alert?")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    name = f"obi-conn-{secrets.token_hex(4)}"
    cluster, images = Cluster(f"kind-{name}"), e2e.image_refs()
    near, far = f"{name}-worker", f"{name}-worker2"
    try:
        run("kind", "create", "cluster", "--name", name, "--image", e2e.KIND_NODE_IMAGE, "--wait", "180s",
            "--config", "-", stdin=json.dumps({
                "kind": "Cluster", "apiVersion": "kind.x-k8s.io/v1alpha4",
                "nodes": [{"role": "control-plane"}, {"role": "worker"}, {"role": "worker"}]}))
        deploy(cluster, images, near, far)
        try:
            out = measure(cluster, images, near, far)
        except AssertionError as exc:  # never became quiet or ready: nothing to judge
            raise SetupFailed(str(exc)) from exc
        # A fault the callers did not notice was not injected.
        for scenario, want in CUT.items():
            if not want <= {c.split("/")[0] for c in out[scenario]["errors"]}:
                raise SetupFailed(f"{scenario}: the callers saw no errors: {out[scenario]['errors']}")
        bad = out["failed_criteria"] = judge(out)
        args.out.write_text(json.dumps(out, indent=1), encoding="utf-8")
        print("\n" + ("\n".join(f"FAIL criterion {b}" for b in bad) or "every criterion held"))
        return 1 if bad else 0
    except SetupFailed as exc:
        e2e.diagnostics(cluster)
        print(f"could not measure: {exc}", file=sys.stderr)
        return 2
    finally:
        run("kind", "delete", "cluster", "--name", name)


if __name__ == "__main__":
    sys.exit(main())
