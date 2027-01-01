#!/usr/bin/env python3
"""Does OBI measure every pod again after it restarts?

OBI v1.0.1 documents that a pod's metrics can stay missing after it starts or
restarts, until OBI restarts, cause unconfirmed. Errors and latency of such a
pod raise no alert. This restarts many pods under the guide's configuration and
asks for each one whether OBI counted the requests it was sent:

  rollout    every pod is replaced
  container  every container is restarted inside its pod

Half of the pods run a Go server, half a Python one: OBI attaches differently.

Usage: restarts.py [--rounds 10] [--replicas 10] [--min-process-age 5s]

--min-process-age 0s takes away the wait OBI needs before a new process's
container can be read: a control, which shows whether this test can see the loss.

Needs what run.py needs. Exit: 0 every restarted pod was measured / 1 one was
not / 2 it could not be set up.
"""
from __future__ import annotations

import argparse
import json
import re
import secrets
import sys
import time
import urllib.request
from collections import Counter

import overhead
import run as e2e
from run import HERE, Cluster, SetupFailed, run

NAMESPACE = "team-a"
LIMIT = 180  # seconds; OBI looks at a process 5 s after it started
SERVED = re.compile(r'^http_server_request_duration_seconds_count\{[^}]*\binstance="team-a\.([^."]+)\.[^}]*\} (\S+)', re.M)


def deployment(app: str, replicas: int, container: dict, volumes: list[dict]) -> dict:
    return {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": app, "namespace": NAMESPACE},
            "spec": {"replicas": replicas, "selector": {"matchLabels": {"app": app}},
                     "strategy": {"rollingUpdate": {"maxSurge": 0, "maxUnavailable": "100%"}},
                     "template": {"metadata": {"labels": {"app": app}}, "spec": {
                         "terminationGracePeriodSeconds": 1, "volumes": volumes,
                         "containers": [{"name": app, "readinessProbe": {"tcpSocket": {"port": 8080}}, **container}]}}}}


class Node:
    """The cluster's one node, reached from this machine."""

    def __init__(self, cluster: Cluster, name: str):
        self.cluster, self.container = cluster, f"{name}-control-plane"
        self.ip = cluster.kubectl("get", "nodes", "-o", "jsonpath={.items[0].status.addresses[0].address}")

    def pods(self) -> dict[str, str]:
        """Name -> address of every application pod."""
        items = json.loads(self.cluster.kubectl("-n", NAMESPACE, "get", "pods", "-o", "json"))["items"]
        return {p["metadata"]["name"]: p["status"]["podIP"] for p in items
                if "deletionTimestamp" not in p["metadata"] and p["status"].get("podIP")}

    def request(self, addresses: list[str]) -> None:
        run("docker", "exec", self.container, "sh", "-c",
            "for a in " + " ".join(addresses) + "; do curl -s -o /dev/null -m 2 http://$a:8080/orders || true; done")

    def counted(self) -> Counter:
        """Pod -> requests OBI has counted."""
        try:
            with urllib.request.urlopen(f"http://{self.ip}:8999/metrics", timeout=10) as resp:  # nosec B310
                found = SERVED.findall(resp.read().decode())
        except OSError as exc:
            raise SetupFailed(f"OBI's metrics: {exc}") from exc
        total: Counter = Counter()
        for pod, value in found:
            total[pod] += float(value)
        return total

    def ready(self) -> None:
        for app in ("go", "python"):
            self.cluster.kubectl("-n", NAMESPACE, "rollout", "status", f"deploy/{app}", "--timeout=240s")


def measured(node: Node, before: Counter) -> tuple[list[float], list[str]]:
    """Seconds until each pod's requests were counted; the pods that never were."""
    left, took, start = node.pods(), [], time.monotonic()
    while left and time.monotonic() - start < LIMIT:
        node.request(list(left.values()))
        time.sleep(2)
        now = node.counted()
        # A count below the earlier one restarted from 0; 0 is a series that is gone.
        for pod in [p for p in left if now[p] and now[p] != before[p]]:
            del left[pod]
            took.append(time.monotonic() - start)
    return took, sorted(left)


def restart(node: Node, how: str) -> Counter:
    """Restart every pod; what OBI had counted by the time the old ones were gone."""
    if how == "rollout":
        node.cluster.kubectl("-n", NAMESPACE, "rollout", "restart", "deploy/go", "deploy/python")
        node.ready()
        return Counter()
    run("docker", "exec", node.container, "sh", "-c",
        f"crictl ps -q --label io.kubernetes.pod.namespace={NAMESPACE} | xargs -P 8 -n 1 crictl stop -t 1")
    time.sleep(15)  # the old processes' last requests are exported, readiness has seen the stop
    node.ready()
    return node.counted()


def main() -> int:
    ap = argparse.ArgumentParser(description="Restart many pods and ask OBI for each one.")
    ap.add_argument("--rounds", type=int, default=10)
    ap.add_argument("--replicas", type=int, default=10, help="of each of the two applications")
    ap.add_argument("--min-process-age", default="5s", help="OBI's default is 5s; 0s is the control")
    args = ap.parse_args()
    name = f"obi-restarts-{secrets.token_hex(4)}"
    cluster = Cluster(f"kind-{name}")
    images = e2e.image_refs()
    lost: list[str] = []
    try:
        overhead.build_images()
        run("kind", "create", "cluster", "--name", name, "--image", e2e.KIND_NODE_IMAGE, "--wait", "120s")
        run("kind", "load", "docker-image", overhead.IMAGES["app"], "--name", name)
        for ns in ("obi", NAMESPACE):
            cluster.kubectl("create", "namespace", ns)
        cluster.configmap(NAMESPACE, "app", {"app.py": (HERE / "app.py").read_text(encoding="utf-8")})
        config, docs = overhead.obi_objects("go", images["OBI_IMAGE"])
        config["discovery"]["min_process_age"] = args.min_process_age
        cluster.configmap("obi", "obi", {"obi.yaml": json.dumps(config)})
        docs += [
            deployment("go", args.replicas, {"image": overhead.IMAGES["app"], "imagePullPolicy": "Never",
                                             "command": ["/app/httpload", "serve"]}, []),
            deployment("python", args.replicas, {
                "image": images["PYTHON_IMAGE"], "command": ["python3", "/app/app.py", "serve"],
                "volumeMounts": [{"name": "app", "mountPath": "/app"}]},
                [{"name": "app", "configMap": {"name": "app"}}])]
        cluster.kubectl("apply", "-f", "-", stdin=json.dumps({"apiVersion": "v1", "kind": "List", "items": docs}))
        cluster.kubectl("-n", "obi", "rollout", "status", "ds/obi", "--timeout=240s")
        node = Node(cluster, name)
        node.ready()
        e2e.wait("OBI answers", lambda: node.counted() is not None, 120)
        took, missing = measured(node, Counter())
        print(f"start      {len(took)} measured, missing {missing}", flush=True)
        total: Counter = Counter()
        for number in range(args.rounds):
            for how in ("rollout", "container"):
                took, missing = measured(node, restart(node, how))
                total[how] += len(took) + len(missing)
                lost += [f"{number} {how} {pod}" for pod in missing]
                print(f"{number:>2} {how:<9} {len(took)} measured, slowest {max(took, default=0):.0f}s, "
                      f"missing {missing}", flush=True)
        print(f"min_process_age {args.min_process_age}: {len(lost)} of {total.total()} restarts "
              f"({dict(total)}) not measured within {LIMIT}s", flush=True)
    except SetupFailed as exc:
        print(f"could not run: {exc}", file=sys.stderr)
        return 2
    finally:
        if lost:
            print(cluster.kubectl("-n", "obi", "logs", "ds/obi", "--tail=80"), file=sys.stderr)
        run("kind", "delete", "cluster", "--name", name)
    return 1 if lost else 0


if __name__ == "__main__":
    sys.exit(main())
