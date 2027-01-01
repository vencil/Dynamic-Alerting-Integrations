#!/usr/bin/env python3
"""What OBI costs: CPU, memory and latency with and without it.

`measure` runs the guide's OBI configuration in a kind cluster of its own
against a Go server that does almost nothing (scripts/bench/httpload), at fixed
request rates. Each round visits every arm in a random order:

  off-1, off-2  no OBI, twice: what differs between the two is noise
  idle          OBI watches another service on the node, not the application
  go            the guide's configuration; OBI probes the Go functions
  generic       the same with OBI's Go support off: the kernel probes it uses
                for other languages, on the same application

`record` keeps the measured runs (one file per machine) in
docs/assets/obi-overhead-bench.json, the only source of these numbers in
docs/integration/ebpf-request-metrics{,.en}.md; `render` writes the tables from
it, and tests/ops/test_obi_overhead.py fails when they differ.

Usage:
  overhead.py measure --out FILE [--rounds 5] [--seconds 20]
  overhead.py record --run RUN_ID FILE [FILE ...]
  overhead.py render

`measure` needs what run.py needs, plus cgroup v2 on the host.
Exit: 0 done / 2 it could not be measured or recorded.
"""
from __future__ import annotations

import argparse
import copy
import datetime
import json
import os
import platform
import random
import re
import secrets
import statistics
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

import run as e2e
from run import GUIDE, MANIFESTS, ROOT, Cluster, SetupFailed, run, strict_safe_load

sys.path.insert(0, str(ROOT / "scripts" / "ops"))
from _lib_output import exit_on_output_write_error, write_repo_artifacts  # noqa: E402
from bench_rule_scale import BenchError, with_block  # noqa: E402

RESULT = ROOT / "docs" / "assets" / "obi-overhead-bench.json"
DOCS = {"zh": GUIDE, "en": GUIDE.with_suffix(".en.md")}
MARKS = ("<!-- OBI_OVERHEAD_START -->", "<!-- OBI_OVERHEAD_END -->")
ARMS = ("off-1", "off-2", "idle", "go", "generic")
# OBI logs this when it loads the kernel probes for languages other than Go; it
# loads them with the first such process it watches, not before.
KERNEL_PROBES = 'msg="Launching p.Tracer" component=generic.Tracer'
RATES = (500, 2000)
AGREE = 0.9
SERVED = re.compile(r'^http_server_request_duration_seconds_count\{[^}]*\binstance="team-a\.[^}]*\} (\S+)', re.M)
CGROUPS = Path("/sys/fs/cgroup")
# A probe on a Go function fires in every process running that file, so the
# load must not run the application's.
IMAGES = {"app": "obi-e2e/httpload:app", "load": "obi-e2e/httpload:load"}


# --- measure ---------------------------------------------------------------

def node_cpu() -> float:
    """CPU seconds every process of this machine has used. Not /proc/stat: it
    samples at clock ticks and misses most of work this short."""
    return sum(usage(p.parent) for p in CGROUPS.glob("*/cpu.stat"))


def usage(cgroup: Path) -> float:
    return int(re.search(r"^usage_usec (\d+)$", (cgroup / "cpu.stat").read_text(encoding="utf-8"), re.M)[1]) / 1e6


class Pod:
    """One pod's own cgroup on the host; BPF maps count as its creator's memory."""

    def __init__(self, cluster: Cluster, namespace: str):
        (pod,) = json.loads(cluster.kubectl("-n", namespace, "get", "pods", "-o", "json"))["items"]
        uid = pod["metadata"]["uid"].replace("-", "_")
        found = [p for p in CGROUPS.rglob(f"*pod{uid}.slice") if (p / "cpu.stat").is_file()]
        if len(found) != 1:
            raise SetupFailed(f"{namespace}: {len(found)} cgroups of pod {uid}, want 1 (cgroup v2?)")
        self.path, self.node_ip = found[0], pod["status"]["hostIP"]

    def _stat(self, name: str, key: str) -> int:
        return int(re.search(rf"^{key} (\d+)$", (self.path / name).read_text(encoding="utf-8"), re.M)[1])

    def cpu(self) -> float:
        return usage(self.path)

    def memory_mib(self) -> float:
        used = int((self.path / "memory.current").read_text(encoding="utf-8"))
        return (used - self._stat("memory.stat", "inactive_file")) / 2**20


def served(obi: Pod) -> float:
    """Requests OBI has counted for the application."""
    try:
        with urllib.request.urlopen(f"http://{obi.node_ip}:8999/metrics", timeout=10) as resp:  # nosec B310
            return sum(map(float, SERVED.findall(resp.read().decode())))
    except OSError as exc:
        raise SetupFailed(f"OBI's metrics: {exc}") from exc


def settled(obi: Pod) -> float:
    """served(), once it has stopped growing: OBI exports in batches."""
    seen = [served(obi)]
    while len(seen) < 15 and (len(seen) < 4 or seen[-1] != seen[-3]):
        time.sleep(2)
        seen.append(served(obi))
    return seen[-1]


def load(cluster: Cluster, rate: int, seconds: int) -> dict:
    # By address: a slow DNS answer is not the application's latency.
    address = cluster.kubectl("-n", "team-a", "get", "service/app", "-o", "jsonpath={.spec.clusterIP}")
    got = json.loads(cluster.kubectl(
        "-n", "load", "exec", "deploy/load", "--", "/load/httpload", "load",
        "-url", f"http://{address}:8080/orders", "-rate", str(rate), "-seconds", str(seconds)))
    if got["failed"] or got["rps"] < 0.98 * rate:
        raise SetupFailed(f"the load did not hold at {rate}/s: {got}")
    return got


def obi_objects(arm: str, image: str) -> tuple[dict, list[dict]]:
    """OBI's configuration file and DaemonSet in *arm*."""
    config = e2e.guide_yaml(GUIDE.read_text(encoding="utf-8"), "discovery")
    if arm == "idle":
        config["discovery"]["instrument"] = [{"k8s_namespace": "other"}]
    text = MANIFESTS.read_text(encoding="utf-8").replace("${OBI_IMAGE}", image)
    docs = [d for d in map(strict_safe_load, text.split("\n---\n"))
            if d["metadata"].get("namespace") == "obi" or d["kind"].startswith("ClusterRole")]
    (daemonset,) = [d for d in docs if d["kind"] == "DaemonSet"]
    (container,) = daemonset["spec"]["template"]["spec"]["containers"]
    # run.py shortens the TTL to save its own time; the guide leaves the default.
    container["env"] = [e for e in container["env"] if e["name"] != "OTEL_EBPF_PROMETHEUS_TTL"]
    if arm != "go":
        container["env"].append({"name": "OTEL_EBPF_SKIP_GO_SPECIFIC_TRACERS", "value": "true"})
    return config, docs


def enter(cluster: Cluster, arm: str, image: str) -> Pod | None:
    """The cluster in *arm*, warmed up; OBI's pod when the arm has one."""
    cluster.kubectl("-n", "obi", "delete", "daemonset,pod", "--all", "--wait", "--timeout=120s")
    obi = None
    if not arm.startswith("off"):
        config, docs = obi_objects(arm, image)
        cluster.configmap("obi", "obi", {"obi.yaml": json.dumps(config)})
        cluster.kubectl("apply", "-f", "-", stdin=json.dumps({"apiVersion": "v1", "kind": "List", "items": docs}))
        cluster.kubectl("-n", "obi", "rollout", "status", "ds/obi", "--timeout=240s")
        obi = Pod(cluster, "obi")

        def ready() -> bool:
            load(cluster, RATES[0], 2)
            log = cluster.kubectl("-n", "obi", "logs", "ds/obi")
            return served(obi) > 0 if arm != "idle" else KERNEL_PROBES in log and served(obi) == 0
        e2e.wait(f"{arm}: OBI is up", ready, 240)
        if (KERNEL_PROBES in cluster.kubectl("-n", "obi", "logs", "ds/obi")) != (arm != "go"):
            raise SetupFailed(f"{arm}: OBI loaded the other kind of probes")
    load(cluster, RATES[-1], 8)
    return obi


def sample(cluster: Cluster, app: Pod, obi: Pod | None, rate: int, seconds: int) -> dict:
    counted = settled(obi) if obi else 0
    before = (app.cpu(), obi.cpu() if obi else 0, node_cpu())
    began = time.monotonic()
    got = load(cluster, rate, seconds)
    took = time.monotonic() - began
    after = (app.cpu(), obi.cpu() if obi else 0, node_cpu())
    app_cpu, obi_cpu, node = (round((b - a) / took, 4) for a, b in zip(before, after))
    row = {"rate": rate, "p50_us": round(got["p50_us"], 1), "p99_us": round(got["p99_us"], 1),
           "app_cpu": app_cpu, "obi_cpu": obi_cpu, "node_cpu": node}
    if obi:
        row["obi_mib"] = round(obi.memory_mib(), 1)
        row["counted"] = round((settled(obi) - counted) / got["sent"], 4)
    return row


def check_counted(arm: str, row: dict) -> None:
    """An arm that did not do what its name says is not a measurement of it."""
    want = (0, 0) if arm == "idle" else (0.95, 1.001)
    if "counted" in row and not want[0] <= row["counted"] <= want[1]:
        raise SetupFailed(f"{arm}: OBI counted {row['counted']:.1%} of the requests")


def build_images() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp, "httpload")
        run("sh", str(ROOT / "scripts/ops/go_build.sh"), str(ROOT / "scripts/bench"), "./httpload", str(binary))
        for role, tag in IMAGES.items():
            tar = Path(tmp, f"{role}.tar")
            with tarfile.open(tar, "w") as archive:
                archive.add(binary, f"{role}/httpload")
            run("docker", "import", str(tar), tag)


def measure(rounds: int, seconds: int, keep: bool) -> dict:
    image = e2e.image_refs()["OBI_IMAGE"]
    name = f"obi-overhead-{secrets.token_hex(4)}"
    cluster = Cluster(f"kind-{name}")
    seed = secrets.randbelow(2**31)
    order, samples = random.Random(seed), []
    # `other` gets no requests: it is what OBI watches in the idle arm.
    apps = (("team-a", "app"), ("load", "load"), ("other", "other"))
    try:
        build_images()
        run("kind", "create", "cluster", "--name", name, "--image", e2e.KIND_NODE_IMAGE, "--wait", "120s")
        run("kind", "load", "docker-image", *IMAGES.values(), "--name", name)
        for ns in ("obi", *(ns for ns, _ in apps)):
            cluster.kubectl("create", "namespace", ns)
        for ns, app in apps:
            role = "app" if app == "app" else "load"
            cluster.kubectl("apply", "-f", "-", stdin=json.dumps({
                "apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": app, "namespace": ns},
                "spec": {"selector": {"matchLabels": {"app": app}}, "template": {
                    "metadata": {"labels": {"app": app}},
                    "spec": {"containers": [{"name": app, "image": IMAGES[role], "imagePullPolicy": "Never",
                                             "command": [f"/{role}/httpload", "serve"]}]}}}}))
        cluster.kubectl("-n", "team-a", "expose", "deploy/app", "--port=8080")
        for ns, app in apps:
            cluster.kubectl("-n", ns, "rollout", "status", f"deploy/{app}", "--timeout=120s")
        e2e.wait("the load reaches the application", lambda: load(cluster, RATES[0], 2), 120)
        app_pod = Pod(cluster, "team-a")
        for number in range(rounds):
            for arm in order.sample(ARMS, len(ARMS)):
                obi = enter(cluster, arm, image)
                for rate in RATES:
                    row = {"round": number, "arm": arm, **sample(cluster, app_pod, obi, rate, seconds)}
                    print(json.dumps(row), flush=True)
                    check_counted(arm, row)
                    samples.append(row)
    except BaseException:
        for args in (("get", "pods", "-A", "-o", "wide"), ("-n", "obi", "logs", "ds/obi", "--tail=60")):
            try:
                print(cluster.kubectl(*args), file=sys.stderr)
            except SetupFailed as exc:
                print(exc, file=sys.stderr)
        raise
    finally:
        if not keep:
            run("kind", "delete", "cluster", "--name", name)
    cpu = re.search(r"^model name\s*: (.+)$", Path("/proc/cpuinfo").read_text(encoding="utf-8"), re.M)
    return {"date": datetime.datetime.now(datetime.timezone.utc).date().isoformat(),
            "obi": image.split("@")[0].rpartition(":")[2], "cpu": cpu[1] if cpu else platform.machine(),
            "cpus": os.cpu_count(), "kernel": platform.release(), "seconds": seconds,
            "rounds": rounds, "seed": seed, "samples": samples}


# --- summarise -------------------------------------------------------------

def compare(machines: list[dict], rate: int, metric: str, arm: str,
            base: tuple[str, ...] = ("off-1", "off-2")) -> tuple[float, float, float] | None:
    """What *arm* adds to *metric* over the mean of *base* in the same round:
    (median of all rounds, lowest and highest median of one machine). None when
    fewer than AGREE of the rounds changed in the same direction: rounds that
    differ only by noise go either way."""
    added = []
    for machine in machines:
        at = {(r["round"], r["arm"]): r[metric] for r in machine["samples"] if r["rate"] == rate}
        added.append([at[n, arm] - statistics.mean(at[n, b] for b in base) for n in range(machine["rounds"])])
    every = [x for rounds in added for x in rounds]
    if max(sum(x > 0 for x in every), sum(x < 0 for x in every)) < AGREE * len(every):
        return None
    each = [statistics.median(rounds) for rounds in added]
    return statistics.median(every), min(each), max(each)


def memory(machines: list[dict], arm: str) -> float:
    return max(r["obi_mib"] for m in machines for r in m["samples"] if r["arm"] == arm)


TEXT = {
    "zh": {
        "head": "| OBI 在做什麼 | 每秒請求 | OBI 用的 CPU | 應用多用的 CPU | 整台多用的 CPU | p50 多 | p99 多 |",
        "idle": "監測同節點的其他服務，不含這個", "go": "監測這個 Go 服務",
        "generic": "監測這個服務，只用核心探針（監測其他語言時的做法）",
        "below": "量不出來", "range": "{mid}（{low} 到 {high}）",
        "how": "OBI {obi}，{dates} 在 {n} 台 GitHub Actions 的 VM（{cpus} 顆 CPU）上各量 {rounds} 輪，"
               "每項 {seconds} 秒。數字是所有輪的中位數，括號裡是各台中位數的範圍；1000m 是一顆 CPU。"
               "應用是幾乎不做事的 Go 服務，沒有 OBI 時每秒 {rate} 個請求的 p50 是 {p50}、p99 是 {p99}。"
               "「整台」包含同一台上的負載產生器。不到九成的輪往同一個方向變時，寫量不出來。"
               "OBI 的記憶體在每次負載後讀，最高 {mib} MiB，沒有量啟動時的峰值；算到的請求最少 {counted}。",
        "list": "、",
    },
    "en": {
        "head": "| What OBI is doing | Requests/s | CPU OBI uses | Extra CPU in the application | Extra CPU on the machine | p50 added | p99 added |",
        "idle": "Watching another service on the node, not this one", "go": "Watching this Go service",
        "generic": "Watching this service with kernel probes only (how it watches other languages)",
        "below": "not measurable", "range": "{mid} ({low} to {high})",
        "how": "OBI {obi}, measured {dates} on {n} GitHub Actions VMs ({cpus} CPUs each), {rounds} rounds on each, "
               "{seconds} seconds per cell. Each number is the median of all rounds, with the range of the machines' "
               "medians in brackets; 1000m is one CPU. The application is a Go service that does almost nothing: "
               "without OBI, at {rate} requests/s, its p50 is {p50} and its p99 {p99}. \"The machine\" includes the load "
               "generator running on it. A cell is not measurable when fewer than nine rounds in ten changed in the "
               "same direction. OBI's memory, read after each load, was at most {mib} MiB; its peak at startup was not "
               "measured. It counted at least {counted} of the requests.",
        "list": ", ",
    },
}


def cores(value: float) -> str:
    return f"{value * 1000:.0f}m"


def latency(us: float) -> str:
    return f"{us / 1000:.2f} ms"


def table(result: dict, lang: str) -> str:
    t, machines = TEXT[lang], result["machines"]

    def extra(arm: str, rate: int, metric: str, unit) -> str:
        got = compare(machines, rate, metric, arm)
        return t["range"].format(**dict(zip(("mid", "low", "high"), map(unit, got)))) if got else t["below"]

    def median(arms: tuple[str, ...], rate: int, metric: str) -> float:
        return statistics.median(r[metric] for m in machines for r in m["samples"]
                                 if r["arm"] in arms and r["rate"] == rate)
    lines = [t["head"], "|---|---:|---:|---:|---:|---:|---:|"]
    for arm in ARMS[2:]:
        for rate in RATES:
            cells = [cores(median((arm,), rate, "obi_cpu"))]
            cells += [extra(arm, rate, m, cores) for m in ("app_cpu", "node_cpu")]
            cells += [extra(arm, rate, m, latency) for m in ("p50_us", "p99_us")]
            lines.append(f"| {t[arm]} | {rate:,} | {' | '.join(cells)} |")
    first, off = machines[0], ARMS[:2]
    lines += ["", t["how"].format(
        obi=first["obi"], dates=t["list"].join(sorted({m["date"] for m in machines})), n=len(machines),
        cpus=first["cpus"], rounds=first["rounds"], seconds=first["seconds"], rate=f"{RATES[-1]:,}",
        p50=latency(median(off, RATES[-1], "p50_us")), p99=latency(median(off, RATES[-1], "p99_us")),
        mib=round(max(memory(machines, arm) for arm in ARMS[2:])),
        counted=f"{min(r['counted'] for m in machines for r in m['samples'] if r['arm'] in ('go', 'generic')):.2%}")]
    return "\n".join(lines) + "\n"


def recorded(run_id: int, paths: list[str]) -> dict:
    """The machines of one workflow run, refused unless all measured the same thing."""
    machines = [json.loads(Path(p).read_text(encoding="utf-8")) for p in paths]
    for key in ("obi", "cpus", "rounds", "seconds"):
        if len({m[key] for m in machines}) != 1:
            raise BenchError(f"the machines differ in {key}: {[m[key] for m in machines]}")
    for path, m in zip(paths, machines):
        want = {(n, arm, rate) for n in range(m["rounds"]) for arm in ARMS for rate in RATES}
        if {(r["round"], r["arm"], r["rate"]) for r in m["samples"]} != want or len(m["samples"]) != len(want):
            raise BenchError(f"{path}: not one sample of every arm and rate in every round")
    return {"run": run_id, "machines": machines}


def dump(result: dict) -> str:
    """Readable JSON with one sample per line."""
    slim = copy.deepcopy(result)
    rows = [m.pop("samples") for m in slim["machines"]]
    for number, machine in enumerate(slim["machines"]):
        machine["samples"] = f"@{number}"
    text = json.dumps(slim, indent=2)
    for number, samples in enumerate(rows):
        body = ",\n".join("        " + json.dumps(r) for r in samples)
        text = text.replace(f'"@{number}"', f"[\n{body}\n      ]")
    return text + "\n"


def rendered(result: dict) -> list[tuple[Path, str, str]]:
    """(document, its text now, its text with the table)."""
    return [(path, old, with_block(path.name, old, *MARKS, table(result, lang)))
            for lang, path in DOCS.items() for old in [path.read_text(encoding="utf-8")]]


@exit_on_output_write_error
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    cmd = sub.add_parser("measure", help="measure on this machine (needs docker, kind, kubectl, go)")
    cmd.add_argument("--out", required=True, type=Path)
    cmd.add_argument("--rounds", type=int, default=5)
    cmd.add_argument("--seconds", type=int, default=20)
    cmd.add_argument("--keep", action="store_true", help="keep the kind cluster")
    cmd = sub.add_parser("record", help="keep these runs and render the tables")
    cmd.add_argument("--run", type=int, required=True, help="the GitHub Actions run they come from")
    cmd.add_argument("files", nargs="+")
    sub.add_parser("render", help="render the tables from the recorded runs")
    args = ap.parse_args()
    try:
        if args.cmd == "measure":
            got = measure(args.rounds, args.seconds, args.keep)
            args.out.write_text(json.dumps(got) + "\n", encoding="utf-8")
            print(table({"machines": [got]}, "zh"))
            return 0
        writes = []
        if args.cmd == "record":
            result = recorded(args.run, args.files)
            writes.append((RESULT, dump(result)))
        else:
            result = json.loads(RESULT.read_text(encoding="utf-8"))
        writes += [(path, new) for path, old, new in rendered(result) if old != new]
    except (AssertionError, SetupFailed, BenchError, OSError, ValueError, KeyError) as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    write_repo_artifacts(writes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
