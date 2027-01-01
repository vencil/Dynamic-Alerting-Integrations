#!/usr/bin/env python3
"""End-to-end test of docs/integration/ebpf-request-metrics.md.

A real OBI watches uninstrumented applications in a kind cluster; a real
Prometheus runs the guide's scrape job and the rules `da-guard` compiles from
conf.d/. The OBI configuration, the scrape job and the error-count rule are read
out of the guide, so what is tested is what a reader copies.

Scenarios:
  attribution  half of alpha's requests fail: its alert fires. 2% of beta's do,
               under the 5% threshold: beta stays quiet. A tenth of alpha's
               requests take 1.5 s: its p99 alert fires, beta's does not
  forgery      mallory's pod claims beta's namespace (annotation and
               OTEL_RESOURCE_ATTRIBUTES) and answers only 5xx: beta stays
               quiet, mallory's own alert fires
  idle         beta gets no more requests: its absence alert fires alone
  obi-gone     without OBI every tenant's absence alert fires (the limitation
               the guide states) and so does ObiNotMeasuring; they clear once
               OBI is back
  obi-blind    OBI runs and is scraped but measures nothing: ObiNotMeasuring
               names the node
  database     OBI started after the connection: failed queries are counted and
               executions of a prepared statement are not (why the guide says
               not to alert on database metrics), until the client reconnects

Needs docker, kubectl, kind, go (or $DA_GUARD_BINARY), and a kernel with
kprobes and BTF. Every run creates a kind cluster of its own and never touches
another: it installs a privileged DaemonSet and its own Prometheus.

Exit: 0 every scenario held / 1 one did not / 2 the environment could not be
set up (no scenario ran).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "tools"))
import _lib_toolchain  # noqa: E402
from _lib_yaml_strict import strict_safe_load  # noqa: E402

GUIDE = ROOT / "docs" / "integration" / "ebpf-request-metrics.md"
MANIFESTS = HERE / "manifests.yaml"
KIND_NODE_IMAGE = re.search(r"^KIND_NODE_IMAGE=(\S+)", (ROOT / "toolchain/kind-node-image.env").read_text(
    encoding="utf-8"), re.M)[1]
TEAMS = {"team-a": "alpha", "team-b": "beta", "team-evil": "mallory"}
HTTP = "obi_http_server_request_duration_seconds_count"
ERRORS = "obi_http_server_request_errors_count"
DB = "obi_db_client_operation_duration_seconds_count"


class SetupFailed(Exception):
    """The environment, not the product: exit 2."""


def guide_yaml(text: str, first_key: str) -> dict:
    """The guide's one YAML block whose top level has *first_key*."""
    blocks = [strict_safe_load(b) for b in re.findall(r"```yaml\n(.*?)```", text, re.S)]
    found = [b for b in blocks if first_key in b]
    if len(found) != 1:
        raise SetupFailed(f"{GUIDE.name}: {len(found)} YAML blocks with `{first_key}:`, want 1")
    return found[0]


def run(*cmd: str, stdin: str | None = None) -> str:
    try:
        done = subprocess.run(cmd, input=stdin, capture_output=True, encoding="utf-8",
                              check=False, timeout=900)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SetupFailed(f"{' '.join(cmd[:6])}: {exc}") from exc
    if done.returncode:
        raise SetupFailed(f"{' '.join(cmd[:6])}: rc {done.returncode}\n{done.stderr.strip()[-2000:]}")
    return done.stdout


class Cluster:
    def __init__(self, context: str):
        self.context = context

    def kubectl(self, *args: str, stdin: str | None = None) -> str:
        return run("kubectl", "--context", self.context, *args, stdin=stdin)

    def configmap(self, namespace: str, name: str, data: dict[str, str]) -> None:
        self.kubectl("apply", "-f", "-", stdin=json.dumps({
            "apiVersion": "v1", "kind": "ConfigMap",
            "metadata": {"name": name, "namespace": namespace}, "data": data}))

    def query(self, expr: str) -> list[dict]:
        path = "/api/v1/namespaces/monitoring/services/prometheus:9090/proxy/api/v1/query?"
        out = json.loads(self.kubectl("get", "--raw", path + urllib.parse.urlencode({"query": expr})))
        return out["data"]["result"]

    def not_measuring(self) -> set[str]:
        """Where ObiNotMeasuring fires: a node, or "" for the cluster."""
        return {r["metric"].get("node", "") for r in self.query(
            'ALERTS{alertname="ObiNotMeasuring", alertstate="firing", alert_source="platform"}')}

    def firing(self) -> set[tuple[str, str]]:
        return {(r["metric"]["tenant"], r["metric"]["name"])
                for r in self.query('ALERTS{alertstate="firing", tenant!=""}')}


def wait(what: str, check, timeout: int) -> None:
    """Until check() is true; its AssertionError text says what was seen. A
    query may fail in between (a restart); one that still fails at the end is
    the environment's failure, not the scenario's."""
    start, seen, broken = time.monotonic(), "", False
    while time.monotonic() - start < timeout:
        try:
            if check():
                print(f"  ok   {what} ({time.monotonic() - start:.0f}s)", flush=True)
                return
            seen, broken = "condition false", False
        except (AssertionError, SetupFailed) as exc:
            seen, broken = str(exc), isinstance(exc, SetupFailed)
        time.sleep(3)
    raise (SetupFailed if broken else AssertionError)(f"{what}: not within {timeout}s; last: {seen}")


def alerts(cluster: Cluster, want: set[tuple[str, str]]):
    def check() -> bool:
        got = cluster.firing()
        assert got == want, f"firing {sorted(got)}, want {sorted(want)}"
        return True
    return check


def not_measuring(cluster: Cluster, want: set[str]):
    def check() -> bool:
        got = cluster.not_measuring()
        assert got == want, f"ObiNotMeasuring fires for {sorted(got)}, want {sorted(want)}"
        return True
    return check


def configure_obi(cluster: Cluster, config: dict) -> None:
    cluster.configmap("obi", "obi", {"obi.yaml": json.dumps(config)})
    cluster.kubectl("-n", "obi", "rollout", "restart", "ds/obi")
    cluster.kubectl("-n", "obi", "rollout", "status", "ds/obi", "--timeout=240s")


def hold(what: str, check, seconds: int) -> None:
    """check() is true for *seconds*: an alert that is only late would show."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        check()
        time.sleep(3)
    print(f"  ok   {what} (held {seconds}s)", flush=True)


def image_refs() -> dict[str, str]:
    """Each manifest placeholder's image; an environment variable of the same
    name replaces it."""
    pins = strict_safe_load((HERE / "images.yaml").read_text(encoding="utf-8"))
    prom = strict_safe_load((ROOT / "k8s/03-monitoring/deployment-prometheus.yaml").read_text(encoding="utf-8"))
    pins["PROMETHEUS_IMAGE"] = next(c["image"] for c in prom["spec"]["template"]["spec"]["containers"]
                                    if c["name"] == "prometheus")
    version, digest = (_lib_toolchain.get("obi", key) for key in ("OBI_VERSION", "OBI_DIGEST"))
    pins["OBI_IMAGE"] = f"docker.io/otel/ebpf-instrument:{version}@{digest}"
    pins["THRESHOLD_EXPORTER_IMAGE"] = "obi-e2e/threshold-exporter:test"
    return {name: os.environ.get(name) or ref for name, ref in pins.items()}


def deploy(cluster: Cluster, images: dict[str, str], da_guard: str) -> None:
    text = GUIDE.read_text(encoding="utf-8")
    obi, scrape = guide_yaml(text, "discovery"), guide_yaml(text, "scrape_configs")
    scrape["global"] = {"scrape_interval": "5s", "evaluation_interval": "5s"}
    scrape["rule_files"] = ["/etc/prometheus/errors.yml", "/etc/prometheus/rules.yml"]
    scrape["scrape_configs"].append({
        "job_name": "threshold-exporter",
        "static_configs": [{"targets": ["threshold-exporter.monitoring:8080"]}]})
    rules = guide_yaml(text, "groups")
    for rule in (r for g in rules["groups"] for r in g["rules"] if "alert" in r):
        rule["for"] = "30s"  # the guide's 5m only makes the test wait
    compiled = json.loads(run(da_guard, "compile-custom-alerts", "--config-dir", str(HERE / "conf.d")))

    for ns in ("monitoring", "obi", *TEAMS):
        cluster.kubectl("apply", "-f", "-", stdin=json.dumps(
            {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": ns}}))
    for ns in TEAMS:
        cluster.configmap(ns, "app", {
            name: (HERE / name).read_text(encoding="utf-8") for name in ("app.py", "dbclient.py")})
    cluster.configmap("obi", "obi", {"obi.yaml": json.dumps(obi)})
    cluster.configmap("monitoring", "prometheus", {
        "prometheus.yml": json.dumps(scrape), "rules.yml": compiled["rules_yaml"],
        "errors.yml": json.dumps(rules)})
    cluster.configmap("monitoring", "conf-d", {
        p.name: p.read_text(encoding="utf-8") for p in sorted((HERE / "conf.d").glob("*.yaml"))})
    manifests = MANIFESTS.read_text(encoding="utf-8")
    for name, ref in images.items():
        manifests = manifests.replace(f"${{{name}}}", ref)
    cluster.kubectl("apply", "-f", "-", stdin=manifests)
    for ns, what in (("monitoring", "deploy/prometheus"), ("monitoring", "deploy/threshold-exporter"),
                     ("monitoring", "deploy/postgres"), ("team-a", "deploy/dbclient"),
                     ("obi", "ds/obi"), *((ns, f"deploy/{d}") for ns in TEAMS for d in ("api", "load"))):
        cluster.kubectl("-n", ns, "rollout", "status", what, "--timeout=240s")


def queries(cluster: Cluster, outcome: str) -> float:
    """Database calls a second that OBI counts; *outcome* matches error_type."""
    return sum(float(r["value"][1]) for r in cluster.query(
        f'sum(rate({DB}{{namespace="team-a", db_system_name="postgresql", error_type{outcome}}}[30s]))'))


def scenarios(cluster: Cluster) -> None:
    print("attribution + forgery", flush=True)
    wait("each application, and OBI itself, has series under its own namespace",
         lambda: {r["metric"].get("namespace") for r in cluster.query(f"count by(namespace)({HTTP})")}
         == {*TEAMS, "obi"}, 180)
    wait("ObiNotMeasuring is quiet", not_measuring(cluster, set()), 120)
    bad = {("alpha", "http_5xx"), ("alpha", "http_p99"), ("mallory", "http_5xx")}
    wait("5xx fires for alpha and mallory only, p99 for alpha only", alerts(cluster, bad), 120)
    hold("beta stays quiet while mallory claims its namespace", alerts(cluster, bad), 75)
    hold("ObiNotMeasuring stays quiet", not_measuring(cluster, set()), 45)
    # Without errors of its own, beta would be quiet whatever the rule divides by.
    share = [float(r["value"][1]) for r in cluster.query(
        f'sum(rate({ERRORS}{{namespace="team-b"}}[1m])) / sum(rate({HTTP}{{namespace="team-b"}}[1m]))')]
    if len(share) != 1 or not 0 < share[0] < 0.05:
        raise AssertionError(f"beta's share of 5xx is {share}, want one value between 0 and 0.05")
    print(f"  ok   beta answers {share[0]:.1%} with 5xx and does not alert", flush=True)
    # Without this the scenario could pass because OBI ignored the claim.
    claimed = {r["metric"].get("k8s_namespace_name")
               for r in cluster.query(f'count by(k8s_namespace_name)({HTTP}{{namespace="team-evil"}})')}
    if claimed != {"team-b"}:
        raise AssertionError(f"OBI no longer takes the claimed namespace (k8s_namespace_name is {claimed}): "
                             "the forgery scenario proves nothing; revisit the guide's warning")

    print("idle", flush=True)
    cluster.kubectl("-n", "team-b", "scale", "deploy/load", "--replicas=0")
    wait("beta without requests: only its absence alert joins",
         alerts(cluster, bad | {("beta", "http_gone")}), 240)

    print("obi-gone", flush=True)
    gone = {(t, "http_gone") for t in TEAMS.values()}
    cluster.kubectl("-n", "obi", "patch", "ds/obi", "--type=merge", "-p",
                    '{"spec":{"template":{"spec":{"nodeSelector":{"obi-e2e/off":"true"}}}}}')
    wait("without OBI every tenant's absence alert fires", alerts(cluster, gone), 240)
    wait("ObiNotMeasuring fires for the cluster", not_measuring(cluster, {""}), 120)
    cluster.kubectl("-n", "team-b", "scale", "deploy/load", "--replicas=1")
    cluster.kubectl("-n", "obi", "patch", "ds/obi", "--type=merge", "-p",
                    '{"spec":{"template":{"spec":{"nodeSelector":{"obi-e2e/off":null}}}}}')
    wait("OBI back: the absence alerts clear, the 5xx and p99 alerts return", alerts(cluster, bad), 240)
    wait("ObiNotMeasuring clears", not_measuring(cluster, set()), 120)

    print("obi-blind", flush=True)
    config = guide_yaml(GUIDE.read_text(encoding="utf-8"), "discovery")
    configure_obi(cluster, {**config, "discovery": {"instrument": [{"k8s_namespace": "nobody"}]}})
    (node,) = json.loads(cluster.kubectl("get", "nodes", "-o", "json"))["items"]
    wait("ObiNotMeasuring names the node", not_measuring(cluster, {node["metadata"]["name"]}), 240)
    up = [r["value"][1] for r in cluster.query('up{job="obi"}')]
    if up != ["1"]:
        raise AssertionError(f"up is {up}, want 1: this scenario is about an OBI that looks healthy")
    configure_obi(cluster, config)
    wait("OBI measures again: ObiNotMeasuring clears", not_measuring(cluster, set()), 240)
    wait("and the 5xx and p99 alerts return", alerts(cluster, bad), 240)

    print("database", flush=True)
    wait("failed queries on the older connection are counted", lambda: queries(cluster, '!=""') > 0, 120)

    def unseen() -> None:
        if seen := queries(cluster, '=""'):
            raise AssertionError(f"OBI counts {seen:.1f}/s of a statement prepared before it started: it no longer "
                                 "misses them; revisit what the guide says about alerting on database metrics")
        # Without this it would also pass while OBI measures no database call at all.
        if not queries(cluster, '!=""'):
            raise AssertionError("OBI stopped counting the failed queries too: this says nothing about the others")
    hold("its prepared statement is not, though it runs five times as often", unseen, 45)
    cluster.kubectl("-n", "team-a", "rollout", "restart", "deploy/dbclient")
    wait("once the client reconnects it is counted", lambda: queries(cluster, '=""') > queries(cluster, '!=""') > 0, 180)


def diagnostics(cluster: Cluster) -> None:
    for args in (("get", "pods", "-A", "-o", "wide"),
                 ("-n", "obi", "logs", "ds/obi", "--tail=60"),
                 ("-n", "monitoring", "logs", "deploy/prometheus", "--tail=30")):
        try:
            print(f"--- kubectl {' '.join(args)}\n{cluster.kubectl(*args)}", file=sys.stderr)
        except SetupFailed as exc:
            print(exc, file=sys.stderr)


def main() -> int:
    ap = argparse.ArgumentParser(description="End-to-end test of the eBPF request-metrics guide.")
    ap.add_argument("--keep", action="store_true", help="keep the kind cluster")
    args = ap.parse_args()
    name = f"obi-e2e-{secrets.token_hex(4)}"  # one per run: two at once cannot delete each other's
    cluster = Cluster(f"kind-{name}")
    images = image_refs()
    created = False
    try:
        da_guard = os.environ.get("DA_GUARD_BINARY")
        if not da_guard:
            run("make", "-C", str(ROOT), "da-guard-build")
            da_guard = str(ROOT / ".build" / "da-guard")
        run("docker", "build", "-t", images["THRESHOLD_EXPORTER_IMAGE"],
            "-f", str(ROOT / "components/threshold-exporter/app/Dockerfile"), str(ROOT))
        created = True  # before the call: a failed create can leave a cluster
        run("kind", "create", "cluster", "--name", name, "--image", KIND_NODE_IMAGE, "--wait", "120s")
        run("kind", "load", "docker-image", images["THRESHOLD_EXPORTER_IMAGE"], "--name", name)
        deploy(cluster, images, da_guard)
        try:
            scenarios(cluster)
        except AssertionError as exc:
            diagnostics(cluster)
            print(f"FAIL {exc}", file=sys.stderr)
            return 1
        print("every scenario held")
        return 0
    except SetupFailed as exc:
        diagnostics(cluster)
        print(f"could not run: {exc}", file=sys.stderr)
        return 2
    finally:
        if created and args.keep:
            print(f"kept: kind delete cluster --name {name}")
        elif created:
            try:
                run("kind", "delete", "cluster", "--name", name)
            except SetupFailed as exc:  # does not replace the scenarios' exit code
                print(f"the cluster was not deleted: {exc}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
