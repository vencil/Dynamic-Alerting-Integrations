#!/usr/bin/env python3
"""bench_rule_scale.py — what rule evaluation costs as tenants are added.

Runs a real Prometheus and threshold-exporter on this machine (no cluster),
scrapes synthetic tenants that have monitoring data, and reads Prometheus' own
evaluation metrics. With every database down it also runs a real Alertmanager
that calls one webhook per tenant.

docs/assets/rule-scale-bench.json holds the last recorded run and is the only
source of the numbers in docs/benchmarks{,.en}.md: `render` writes the tables
from it, and tests/ops/test_bench_rule_scale.py fails when they differ.

Usage:
  make bench-rule-scale                    # measure, record, render (hours: run it in the background)
  bench_rule_scale.py render [--check]     # tables from the recorded run
"""
from __future__ import annotations

import argparse
import concurrent.futures
import http.server
import itertools
import json
import os
import platform
import re
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

_REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(_REPO / "scripts" / "tools"), str(_REPO / "scripts" / "tools" / "ops")]
import _lib_consumer_read  # noqa: E402
import _lib_engine  # noqa: E402
import _lib_exitcodes  # noqa: E402
from _lib_exitcodes import (  # noqa: E402
    EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION, ToolArgumentParser)
from _lib_output import exit_on_output_write_error, write_repo_artifacts  # noqa: E402
from _grar_render import assemble_alertmanager_yml, load_base_config  # noqa: E402
from _grar_routes import generate_inhibit_rules, generate_routes  # noqa: E402
from _lib_prometheus import TRANSPORT_ERRORS  # noqa: E402
from generator_service import SUPPORTED_TENANTS  # noqa: E402

RESULT = _REPO / "docs" / "assets" / "rule-scale-bench.json"
DOCS = {"zh": _REPO / "docs" / "benchmarks.md", "en": _REPO / "docs" / "benchmarks.en.md"}
START, END = "<!-- RULE_SCALE_BENCH_START -->", "<!-- RULE_SCALE_BENCH_END -->"
# The decision-maker page shows only what one shared rule set saves.
_ROLE = _REPO / "docs" / "getting-started"
VALUE_DOCS = {"zh": _ROLE / "for-decision-makers.md", "en": _ROLE / "for-decision-makers.en.md"}
VALUE_START, VALUE_END = "<!-- RULE_SCALE_VALUE_START -->", "<!-- RULE_SCALE_VALUE_END -->"

# The packs every synthetic tenant sends metrics for. The DB ones are also what
# the shared-versus-copied comparison loads.
DB_PACKS = ("mariadb", "redis", "postgresql")
DATA_PACKS = DB_PACKS + ("kubernetes",)
DB_INSTANCES, PODS = 2, 3
# Tenants run plain Redis. A Redis instance that sends redis_sentinel_* is a
# Sentinel to the rules, which count none of those as a server that is down.
NOT_PLAIN_REDIS = ("redis_cluster_", "redis_sentinel_")
# What an outage fires for every tenant, one alert per DB pack.
OUTAGE_ALERTS = ("MariaDBClusterDown", "RedisClusterDown", "PostgreSQLClusterDown")
# Seconds before the first sample: a range window costs its full price only
# once it is full, so a sample taken earlier reads too fast. The longest window
# the rules read of these tenants' data is 1h.
WARMUP_S = 3600
# Prometheus cuts the series' chunks where a 2 h block ends (UTC), all of them
# at once, and from then on every 30 minutes at a 15 s interval. Before its
# first block end the length depends on when it was started (5 to 57 minutes).
BLOCK_S = 2 * 3600
# Seconds sampled, one sample per evaluation: one such round, because the time
# grows while a chunk fills and drops when it is cut. Whole minutes, so that a
# group the packs evaluate every 60 s weighs in the CPU figure as often as it runs.
SAMPLED_S = 30 * 60
# The reference deployment runs two, and each serves every threshold; with one,
# ThresholdExporterTooFewReplicas fires after 5 minutes.
EXPORTERS = 2
DEPLOYED = _REPO / "k8s" / "03-monitoring" / "configmap-prometheus.yaml"
DEPLOYED_ALERTMANAGER = DEPLOYED.with_name("configmap-alertmanager.yaml")
PLACEHOLDER = "TENANTPLACEHOLDER"

# (name, layout, tenants, every database down)
#   all     every shipped rule pack
#   shared  the DB packs as shipped: one rule for every tenant
#   copied  the same DB rules written out once per tenant
SCENARIOS = (
    ("all-2", "all", 2, False),
    ("all-100", "all", 100, False),
    ("all-500", "all", 500, False),
    ("all-1000", "all", 1000, False),
    (f"all-{SUPPORTED_TENANTS}", "all", SUPPORTED_TENANTS, False),
    ("outage-500", "all", 500, True),
    (f"outage-{SUPPORTED_TENANTS}", "all", SUPPORTED_TENANTS, True),
    ("shared-100", "shared", 100, False),
    ("copied-100", "copied", 100, False),
)

# What runs side by side, in this order, so that the small runs wait out the
# warm-up once: together they use less than a tenth of the machine. The large
# ones run alone.
TOGETHER = (
    ("all-2", "all-100", "all-500", "shared-100", "copied-100"),
    ("all-1000",),
    ("outage-500",),
    (f"all-{SUPPORTED_TENANTS}",),
    (f"outage-{SUPPORTED_TENANTS}",),
)

_SELECTOR = re.compile(r"^([A-Za-z_:][\w:]*)(?:\{(.*?)\})?(?:[\[ ].*)?$", re.S)
_MATCHER = re.compile(r'(\w+)(=~|!~|!=|=)"((?:[^"\\]|\\.)*)"')
_IDENTITY = {"job", "tenant", "instance", "namespace", "pod", "container", "node"}
_K8S = re.compile(r"^(kube|container)_")
_UP = ("mysql_up", "redis_up", "pg_up")


class BenchError(Exception):
    """The run does not measure what it says; nothing is recorded."""


def deployed_interval() -> int:
    """The evaluation interval of the reference deployment, in seconds: what a
    group's time has to fit in, so what it is measured under."""
    (configmap,) = _lib_consumer_read.kubernetes_documents(str(DEPLOYED))
    config = _lib_consumer_read.prometheus_config(configmap["data"]["prometheus.yml"])
    text = str(config["global"]["evaluation_interval"])
    if not re.fullmatch(r"[1-9]\d*s", text):
        raise BenchError(f"{DEPLOYED.name}: evaluation_interval {text!r} is not whole seconds")
    return int(text[:-1])


def load_packs() -> dict:
    packs = _lib_consumer_read.RULE_PACKS
    paths = list(packs.files_under(_REPO))
    return {packs.member(p.name): {"groups": f.groups}
            for p, f in zip(paths, _lib_consumer_read.prometheus_rule_files(paths))}


def rules_of(packs: dict, names) -> list[dict]:
    return [r for n in names for g in packs[n]["groups"] for r in g["rules"]]


def input_metrics(packs: dict) -> dict:
    """{metric: {label: values the rules ask for}} the data packs read."""
    recorded = {r["record"] for r in rules_of(packs, packs) if "record" in r}
    out: dict = {}
    for reads in _lib_consumer_read.promql_reads(
            [r["expr"] for r in rules_of(packs, DATA_PACKS)]):
        for sel in reads["selectors"]:
            m = _SELECTOR.match(sel["selector"])
            if not m or m[1] in recorded or not re.match(
                    r"(mysql|redis|pg|kube|container)_", m[1]):
                continue
            if m[1].startswith(NOT_PLAIN_REDIS):
                continue
            labels = out.setdefault(m[1], {})
            for name, op, value in _MATCHER.findall(m[2] or ""):
                if name in _IDENTITY or op not in ("=", "=~") or not value:
                    continue
                values = [value] if op == "=" else [
                    v for v in value.split("|") if re.fullmatch(r"[\w ]+", v)]
                if values:
                    labels.setdefault(name, set()).update(values)
    return out


def healthy_value(metric: str) -> str:
    """A value that fires no alert: limits and uptimes high, flags up, use 0."""
    if re.search(r"uptime|allocatable|limit|max_|maxmemory|_total$|size", metric):
        return "1e6"
    return "1" if re.search(r"(_up|running|_info|labels|status)$", metric) else "0"


def exposition(metrics: dict, tenants: list[str], outage: bool) -> tuple[bytes, bytes, int]:
    """(database exporters' page, Kubernetes page, number of series)."""
    pages: tuple = ([], [])
    for metric, labels in metrics.items():
        k8s = bool(_K8S.match(metric))
        value = "0" if outage and metric in _UP else healthy_value(metric)
        combos = [dict(zip(labels, c)) for c in itertools.islice(
            itertools.product(*(sorted(v) for v in labels.values())), 12)]
        for t in tenants:
            rows = ([{"namespace": t, "pod": f"{t}-{i}", "container": "app", "node": f"n{i}"}
                     for i in range(PODS)] if k8s else
                    [{"tenant": t, "instance": f"{t}-{i}:9104"} for i in range(DB_INSTANCES)])
            for row in rows:
                for combo in combos:
                    text = ",".join(f'{k}="{v}"' for k, v in {**row, **combo}.items())
                    pages[k8s].append(f"{metric}{{{text}}} {value}")
    db, k8s_page = ("\n".join(p).encode() + b"\n" for p in pages)
    return db, k8s_page, len(pages[0]) + len(pages[1])


def scoped_exprs(rules: list[dict]) -> list[str]:
    """Each expression with tenant=PLACEHOLDER set on every selector (by promtool)."""
    promtool, out = _lib_engine.locate("promtool"), []
    if isinstance(promtool, _lib_engine.NoVerdict):
        raise BenchError(promtool.message())
    for r in rules:
        ran = _lib_engine.run(
            promtool, "set-matcher",
            ["--experimental", "promql", "label-matchers", "set", "--type==",
             r["expr"], "tenant", PLACEHOLDER],
            timeout=30, expect={"value": PLACEHOLDER})
        if isinstance(ran, _lib_engine.NoVerdict):
            raise BenchError(ran.message())
        out.append(ran.data)
    return out


def write_rules(layout: str, packs: dict, tenants: list[str], out: Path) -> int:
    if layout == "copied":
        rules = [dict(r, expr=e) for r, e in zip(
            rules_of(packs, DB_PACKS), scoped_exprs(rules_of(packs, DB_PACKS)))]
        # A hand-written per-tenant rule would not look up its annotations.
        for r in rules:
            r.pop("annotations", None)
        text = json.dumps(rules)
        for t in tenants:
            (out / f"{t}.yaml").write_text(json.dumps(
                {"groups": [{"name": t, "rules": json.loads(text.replace(PLACEHOLDER, t))}]}),
                encoding="utf-8", newline="\n")
        return len(rules) * len(tenants)
    names = DB_PACKS if layout == "shared" else tuple(packs)
    for n in names:
        (out / f"{n}.yaml").write_text(yaml.safe_dump({"groups": packs[n]["groups"]}),
                                       encoding="utf-8", newline="\n")
    return len(rules_of(packs, names))


def alertmanager_config(tenants: list[str], port: int) -> str:
    """The reference deployment's alertmanager.yml with what the route generator
    adds for these tenants: a webhook each, to *port* of this machine."""
    (configmap,) = _lib_consumer_read.kubernetes_documents(str(DEPLOYED_ALERTMANAGER))
    routes, receivers, warnings = generate_routes(
        {t: {"receiver": {"type": "webhook", "url": f"http://127.0.0.1:{port}/hook/{t}"},
             "group_by": ["alertname", "tenant"], "group_wait": "30s",
             "group_interval": "5m", "repeat_interval": "4h"} for t in tenants},
        tenants=tenants)
    inhibit, problems = generate_inhibit_rules({t: "enable" for t in tenants})
    if warnings or problems:
        raise BenchError(f"the route generator warns: {(warnings + problems)[0]}")
    return assemble_alertmanager_yml(
        load_base_config(configmap["data"]["alertmanager.yml"], DEPLOYED_ALERTMANAGER.name),
        routes, receivers, inhibit)


def outage_problem(firing: dict, notified: set, tenants: list[str]) -> str | None:
    """Why a run with every database down did not measure one, or None.
    *firing*: {alertname: firing alerts}; *notified*: the (tenant, alertname)
    pairs a webhook was called for."""
    for alert in OUTAGE_ALERTS:
        if firing.get(alert, 0) != len(tenants):
            return f"{alert} fires for {firing.get(alert, 0):.0f} of {len(tenants)} tenants"
        missed = [t for t in tenants if (t, alert) not in notified]
        if missed:
            return f"{alert}: {len(missed)} of {len(tenants)} tenants were not notified"
    return None


def peak_rss_mib(pid: int) -> int:
    """The most memory the process has had in RAM so far."""
    status = Path(f"/proc/{pid}/status").read_text(encoding="ascii")
    return round(int(re.search(r"^VmHWM:\s+(\d+) kB$", status, re.M)[1]) / 1024)


def _serve(db: bytes, k8s: bytes, notified: set) -> http.server.ThreadingHTTPServer:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            sent = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            notified.add((self.path.rpartition("/")[2], sent["groupLabels"]["alertname"]))
            self.send_response(200)
            self.end_headers()

        def do_GET(self):  # noqa: N802
            body = db if self.path.startswith("/db") else k8s
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.socket.listen(1024)  # every tenant's webhook is called at once
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


_PORTS: set = set()


def _free_port() -> int:
    """A port no run got before: runs side by side bind theirs only later."""
    import socket  # noqa: PLC0415
    while True:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
            if port not in _PORTS:  # while bound, so no other thread has it
                _PORTS.add(port)
                return port


def cpu_cores(samples: list) -> float:
    """Average CPUs used between the first and the last of a counter's samples
    ([[unix time, "seconds"], …]), which hold their own scrape times."""
    if len(samples) < 2:
        raise BenchError("fewer than two samples of process_cpu_seconds_total")
    (start, before), (end, after) = samples[0], samples[-1]
    used = float(after) - float(before)
    if used < 0:
        raise BenchError("process_cpu_seconds_total went down: Prometheus restarted")
    return used / (end - start)


def start_delay(now: float) -> float:
    """Seconds to wait before starting, so that a block ends during the warm-up."""
    return max(0, BLOCK_S - now % BLOCK_S - WARMUP_S)


def measure(layout: str, n: int, outage: bool, packs: dict, prometheus: str,
            exporter: str, alertmanager: str, interval: int) -> dict:
    tenants = [f"synth-{i:04d}" for i in range(n)]
    db, k8s, n_series = exposition(input_metrics(packs), tenants, outage)
    with tempfile.TemporaryDirectory(prefix="bench-rule-scale-") as tmp:
        work = Path(tmp)
        (work / "conf.d").mkdir()
        (work / "rules").mkdir()
        shipped = _REPO / "components/threshold-exporter/config/conf.d/_defaults.yaml"
        (work / "conf.d" / "_defaults.yaml").write_bytes(shipped.read_bytes())
        for t in tenants:
            (work / "conf.d" / f"{t}.yaml").write_text(yaml.safe_dump(
                {"tenants": {t: {"_expected_exporters": list(DB_PACKS)}}}),
                encoding="utf-8", newline="\n")
        n_rules = write_rules(layout, packs, tenants, work / "rules")

        notified: set = set()
        srv = _serve(db, k8s, notified)
        prom_port, am_port, data_port = _free_port(), _free_port(), srv.server_address[1]
        exp_ports = [_free_port() for _ in range(EXPORTERS)]

        def job(name, *ports, path="/metrics"):
            return {"job_name": name, "honor_labels": True, "metrics_path": path,
                    "static_configs": [{"targets": [f"127.0.0.1:{p}" for p in ports]}]}
        alerting, alerted_by = {}, []
        if outage:  # with no alert firing, Alertmanager has nothing to do
            (work / "alertmanager.yml").write_text(
                alertmanager_config(tenants, data_port), encoding="utf-8", newline="\n")
            alerting = {"alerting": {"alertmanagers": [
                {"static_configs": [{"targets": [f"127.0.0.1:{am_port}"]}]}]}}
            alerted_by = [[alertmanager, f"--config.file={work}/alertmanager.yml",
                           f"--storage.path={work}/alertmanager", "--cluster.listen-address=",
                           f"--web.listen-address=127.0.0.1:{am_port}"]]
        (work / "prometheus.yml").write_text(yaml.safe_dump({
            **alerting,
            "global": {"scrape_interval": f"{interval}s", "evaluation_interval": f"{interval}s"},
            "rule_files": [f"{work}/rules/*.yaml"],
            "scrape_configs": [
                job("prometheus", prom_port), job("threshold-exporter", *exp_ports),
                job("tenant-exporters", data_port, path="/db"), job("kube", data_port, path="/k8s")],
        }), encoding="utf-8", newline="\n")

        def query(expr: str) -> list:
            url = (f"http://127.0.0.1:{prom_port}/api/v1/query?"
                   + urllib.parse.urlencode({"query": expr}))
            with urllib.request.urlopen(url, timeout=30) as resp:  # nosec B310  # fixed http://127.0.0.1
                return json.load(resp)["data"]["result"]

        def value(expr: str) -> float:
            rows = query(expr)
            if not rows:
                raise BenchError(f"no data for {expr}")
            return float(rows[0]["value"][1])

        procs = []
        try:
            with open(work / "log", "w", encoding="utf-8", newline="\n") as log:
                for cmd in (
                        *alerted_by,  # first: procs[0] below
                        *([exporter, "-config-dir", f"{work}/conf.d",
                           "-listen", f"127.0.0.1:{p}"] for p in exp_ports),
                        [prometheus, f"--config.file={work}/prometheus.yml",
                         f"--storage.tsdb.path={work}/tsdb",
                         f"--web.listen-address=127.0.0.1:{prom_port}"]):
                    procs.append(subprocess.Popen(cmd, stdout=log, stderr=log))
            time.sleep(WARMUP_S)
            evals, slowest = [], []
            for _ in range(SAMPLED_S // interval):  # a sample reads the last evaluation
                time.sleep(interval)
                evals.append(value("sum(prometheus_rule_group_last_duration_seconds)"))
                slowest.append(value("max(prometheus_rule_group_last_duration_seconds)"))
            cpu = query('process_cpu_seconds_total{job="prometheus"}'
                        f"[{SAMPLED_S + interval}s]")  # n intervals lie between n + 1 samples

            # What makes a cheap number worthless: rules with nothing to
            # compute, rules that failed or were skipped, alerts firing that a
            # healthy fleet would not have.
            for counter in ("prometheus_rule_evaluation_failures_total",
                            "prometheus_rule_group_iterations_missed_total"):
                if value(f"sum({counter})"):
                    raise BenchError(f"{counter} is not 0")
            if value("count(up == 1)") != 3 + EXPORTERS:
                raise BenchError("a scrape target is down")
            recorded = {r["record"] for r in rules_of(packs, DB_PACKS) if "record" in r}
            per_tenant = value(
                f'count(count by(tenant) ({{__name__=~"{"|".join(sorted(recorded))}"}}))')
            if per_tenant != n:
                raise BenchError(f"only {per_tenant:.0f} of {n} tenants have recorded data")
            firing = {r["metric"]["alertname"]: float(r["value"][1]) for r in query(
                'count by(alertname) (ALERTS{alertstate="firing",severity=~"warning|critical"})')}
            if firing and not outage:
                raise BenchError(f"alerts fire on healthy tenants: {sorted(firing)}")
            alerts = {}
            if outage:
                problem = outage_problem(firing, notified, tenants)
                if problem:
                    raise BenchError(problem)
                alerts = {"firing_alerts": round(sum(firing.values())),
                          "alertmanager_peak_rss_mib": peak_rss_mib(procs[0].pid)}
            cores = cpu_cores(cpu[0]["values"] if cpu else [])
            rss = value('process_resident_memory_bytes{job="prometheus"}')
        finally:
            for p in procs:
                p.terminate()
            for p in procs:
                p.wait()
            srv.shutdown()
    return {"rules": n_rules, "tenant_series": n_series,
            "eval_ms": round(statistics.median(evals) * 1e3, 1),
            "slowest_group_ms": round(statistics.median(slowest) * 1e3, 1),
            "prometheus_cpu_cores": round(cores, 3),
            "prometheus_rss_mib": round(rss / 2 ** 20), **alerts}


def named_version(binary: str) -> str | None:
    """The release a binary names; one built with `go install` names none."""
    said = subprocess.run([binary, "--version"], capture_output=True, encoding="utf-8",
                          timeout=30, check=True)
    found = re.search(r"version (\d\S*)", said.stdout + said.stderr)
    return found[1] if found else None


def prometheus_version(binary: str) -> str:
    """The release a binary names, or for one that names none its Go module
    version (v0.317.0 is release 3.17.0)."""
    named = named_version(binary)
    if named:
        return named
    module = subprocess.run(["go", "version", "-m", binary], capture_output=True,
                            encoding="utf-8", timeout=30, check=True).stdout
    found = re.search(r"\bmod\s+github\.com/prometheus/prometheus\s+v0\.(\d)(\d\d)\.(\d+)", module)
    if not found:
        raise BenchError(f"{binary} does not say which Prometheus it is")
    return f"{found[1]}.{int(found[2])}.{found[3]}"


def record(args) -> dict:
    packs, interval = load_packs(), deployed_interval()
    versions = {"prometheus": prometheus_version(args.prometheus),
                "alertmanager": named_version(args.alertmanager)}
    if not versions["alertmanager"]:
        raise BenchError(f"{args.alertmanager} does not say which Alertmanager it is")
    runs: dict = {name: [] for name, *_ in SCENARIOS}
    asked = {name: what for name, *what in SCENARIOS}
    for i in range(args.repeat):  # whole rounds, so drift hits every scenario alike
        for names in TOGETHER:
            time.sleep(start_delay(time.time()))
            with concurrent.futures.ThreadPoolExecutor(len(names)) as pool:
                rows = pool.map(lambda name: measure(
                    *asked[name], packs, args.prometheus, args.exporter,
                    args.alertmanager, interval), names)
                for name, row in zip(names, rows):
                    runs[name].append(row)
                    print(f"[{i + 1}/{args.repeat}] {name}: {json.dumps(row)}",
                          file=sys.stderr, flush=True)
    return {
        "measured_on": time.strftime("%Y-%m-%d", time.gmtime()),
        "repeat": args.repeat,
        "interval_s": interval,
        "warmup_s": WARMUP_S,
        "cpus": len(os.sched_getaffinity(0)),
        "arch": platform.machine(),
        **versions,
        "scenarios": {name: {"tenants": n, "outage": outage, **{
            k: statistics.median(r[k] for r in runs[name]) for k in runs[name][0]}}
            for name, _layout, n, outage in SCENARIOS},
    }


TEXT = {
    "zh": {
        "scale": "| 情境 | 規則數 | 評估時間 | 最慢群組 | Prometheus CPU | Prometheus 記憶體 |",
        "copy": "| 100 租戶，同樣的告警 | 規則數 | 評估時間 | Prometheus CPU | Prometheus 記憶體 |",
        "cores": "{n} 顆", "tenants": "{n} 租戶", "outage": "{n} 租戶，資料庫全部停機",
        "shared": "一套規則共用（本平台）", "copied": "每個租戶複製一套",
        "ratio": "同樣的告警，共用一套的規則數是逐租戶複製的 1/{rules}，評估快約 {speed} 倍，"
                 "記憶體少約 {mem}%。",
        "how": "量測條件：{date}，Prometheus {prom}，{cpus} 顆 CPU（{arch}），評估間隔 {interval} 秒（同參考部署；規則包另訂間隔的群組照原樣），每個情境{runs}，每次啟動 {warmup} 分鐘後才取樣。"
               "每個租戶都有 MariaDB、Redis、PostgreSQL 與 Kubernetes 的監控資料，共 {series} 條序列"
               "（只含規則會讀的指標，真實 exporter 通常送得更多）。"
               "評估時間是所有規則群組耗時的總和；群組會並行，實際等待時間較短。"
               "CPU 是取樣期間 Prometheus 平均用掉的核數，含抓取。",
        "once": "只跑 1 次", "median": "跑 {n} 次取中位數",
        "value": "| 100 個租戶，同樣的告警 | 每個租戶複製一套 | 一套共用（本平台） |",
        "value_rules": "要維護的規則", "value_eval": "算完一輪", "value_mem": "Prometheus 記憶體",
        "value_how": "合成資料的實測（{date}，每個情境{runs}），不是客戶環境的數字。用 {cpus} 顆 CPU 最大測到 {largest} 個租戶，"
                     "規則每 {interval} 秒評估一次，沒有漏掉任何一次，資料庫全部停機時也是。",
    },
    "en": {
        "scale": "| Scenario | Rules | Evaluation time | Slowest group | Prometheus CPU | Prometheus memory |",
        "copy": "| 100 tenants, the same alerts | Rules | Evaluation time | Prometheus CPU | Prometheus memory |",
        "cores": "{n} CPUs", "tenants": "{n} tenants", "outage": "{n} tenants, every database down",
        "shared": "One shared rule set (this platform)", "copied": "One copy per tenant",
        "ratio": "For the same alerts, the shared set has 1/{rules} of the rules, evaluates about "
                 "{speed}× faster and uses about {mem}% less memory.",
        "how": "Measured {date} on Prometheus {prom}, {cpus} CPUs ({arch}), evaluating every "
               "{interval} s as the reference deployment does (groups with their own interval keep it), {runs} "
               "scenario, each sampled {warmup} minutes after start. Every tenant has MariaDB, Redis, PostgreSQL and Kubernetes "
               "metrics, {series} series in all (only the metrics the rules read; real exporters "
               "usually send more). Evaluation time is the sum over all rule groups; groups run in parallel, "
               "so the wall-clock time is shorter. CPU is what Prometheus used on average while "
               "sampled, scraping included.",
        "once": "a single run per", "median": "the median of {n} runs per",
        "value": "| 100 tenants, the same alerts | One copy per tenant | One shared set (this platform) |",
        "value_rules": "Rules to maintain", "value_eval": "One evaluation round",
        "value_mem": "Prometheus memory",
        "value_how": "Measured on synthetic data ({date}, {runs} scenario), not in a customer environment. The largest "
                     "run had {largest} tenants on {cpus} CPUs: with an evaluation every {interval} s, none was missed, "
                     "also with every database down.",
    },
}


def runs(result: dict, t: dict) -> str:
    """A single run has no median; the page has to say so."""
    return t["once"] if result["repeat"] == 1 else t["median"].format(n=result["repeat"])


def tables(result: dict, lang: str) -> str:
    t, rows = TEXT[lang], result["scenarios"]

    def ms(v):
        return f"{v:,.0f} ms"

    def cores(r):
        return t["cores"].format(n=f"{r['prometheus_cpu_cores']:.2f}")
    lines = [t["scale"], "|---|---:|---:|---:|---:|---:|"]
    for name, layout, n, outage in SCENARIOS:
        if layout != "all":
            continue
        r = rows[name]
        lines.append(f"| {t['outage' if outage else 'tenants'].format(n=f'{n:,}')} "
                     f"| {r['rules']:,} | {ms(r['eval_ms'])} | {ms(r['slowest_group_ms'])} | {cores(r)} "
                     f"| {r['prometheus_rss_mib']:,} MiB |")
    shared, copied = rows["shared-100"], rows["copied-100"]
    lines += ["", t["copy"], "|---|---:|---:|---:|---:|"]
    lines += [f"| {t[k]} | {r['rules']:,} | {ms(r['eval_ms'])} | {cores(r)} "
              f"| {r['prometheus_rss_mib']:,} MiB |"
              for k, r in (("shared", shared), ("copied", copied))]
    lines += ["", t["ratio"].format(
        rules=round(copied["rules"] / shared["rules"]),
        speed=round(copied["eval_ms"] / shared["eval_ms"]),
        mem=round(100 * (1 - shared["prometheus_rss_mib"] / copied["prometheus_rss_mib"])))]
    lines += ["", t["how"].format(
        date=result["measured_on"], prom=result["prometheus"], cpus=result["cpus"],
        arch=result["arch"], runs=runs(result, t), interval=result["interval_s"],
        warmup=result["warmup_s"] // 60,
        series=round(shared["tenant_series"] / shared["tenants"]))]
    return "\n".join(lines) + "\n"


def value_table(result: dict, lang: str) -> str:
    """The shared-versus-copied comparison, for a reader who decides, not operates.

    "None was missed" is what measure() enforces; slowest_group_ms is a median,
    so it can contradict that sentence but not prove a bound on every round."""
    t, rows = TEXT[lang], result["scenarios"]
    shared, copied = rows["shared-100"], rows["copied-100"]
    late = [n for n, r in rows.items() if r["slowest_group_ms"] >= result["interval_s"] * 1e3]
    if late:
        raise BenchError(f"a rule group overran the evaluation interval in {', '.join(late)}: "
                         "the decision-maker page may not say no evaluation was missed")
    lines = [t["value"], "|---|---:|---:|"]
    lines += [f"| {t[label]} | {copied[key]:,.0f}{unit} | {shared[key]:,.0f}{unit} |"
              for label, key, unit in (("value_rules", "rules", ""), ("value_eval", "eval_ms", " ms"),
                                       ("value_mem", "prometheus_rss_mib", " MiB"))]
    lines += ["", t["value_how"].format(
        date=result["measured_on"], runs=runs(result, t), interval=result["interval_s"], cpus=result["cpus"],
        largest=f"{max(r['tenants'] for r in rows.values()):,}")]
    return "\n".join(lines) + "\n"


def with_block(name: str, text: str, start_mark: str, end_mark: str, body: str) -> str:
    """*text* of document *name* with *body* between the two marks."""
    head, start, rest = text.partition(start_mark + "\n")
    _old, end, tail = rest.partition(end_mark)
    if not (start and end):
        raise BenchError(f"{name} has no {start_mark} … {end_mark} block")
    return head + start + "\n" + body + "\n" + end + tail


def rendered(result: dict) -> list[tuple[Path, str, str]]:
    """(document, its text now, its text with this result's tables)."""
    out = []
    for docs, start_mark, end_mark, render in (
            (DOCS, START, END, tables), (VALUE_DOCS, VALUE_START, VALUE_END, value_table)):
        for lang, path in docs.items():
            text = path.read_text(encoding="utf-8")
            out.append((path, text, with_block(
                path.name, text, start_mark, end_mark, render(result, lang))))
    return out


@exit_on_output_write_error
def main() -> int:
    parser = ToolArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    rec = sub.add_parser("record", help="measure every scenario, record it, render the tables")
    rec.add_argument("--prometheus", default="prometheus", help="Prometheus binary")
    rec.add_argument("--exporter", required=True, help="threshold-exporter binary")
    rec.add_argument("--alertmanager", default="alertmanager", help="Alertmanager binary")
    rec.add_argument("--repeat", type=int, default=3)
    ren = sub.add_parser("render", help="render the tables from the recorded run")
    ren.add_argument("--check", action="store_true", help="exit 1 if a table is out of date")
    args = parser.parse_args()
    try:
        writes = []
        if args.cmd == "record":
            result = record(args)
            writes.append((RESULT, json.dumps(result, indent=2) + "\n"))
        else:
            result = json.loads(RESULT.read_text(encoding="utf-8"))
        docs = rendered(result)
    except (BenchError, _lib_consumer_read.ConsumerReadError,
            subprocess.CalledProcessError, *TRANSPORT_ERRORS) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    stale = [(path, new) for path, old, new in docs if old != new]
    if args.cmd == "render" and args.check:
        for path, _new in stale:
            print(f"{path.name} is out of date: run bench_rule_scale.py render")
        return EXIT_VIOLATION if stale else EXIT_OK
    write_repo_artifacts(writes + stale)
    return EXIT_OK


if __name__ == "__main__":
    _lib_exitcodes.run(main)
