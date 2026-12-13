#!/usr/bin/env python3
"""da-tools capacity baseline at the supported tenant count (2500).

    make perf-datools-baseline                     # 2500 tenants, table on stdout
    python3 tests/perf/datools_capacity_baseline.py --tenants 2500 --json out.json

Not a pytest file (no ``test_`` prefix): it takes minutes and is a
measurement, not a gate. It is the before/after reference for the da-tools
refactor's performance work.

What it runs, each as its own ``python`` process through ``_count_child.py``
(the da-tools script run as ``__main__`` under an audit hook):

=====================  =====================================================
batch-diagnose         ``--json --workers 5`` over a flat tree served as the
                       ConfigMap a fake kubectl answers for
threshold-recommend    ``--json --config-dir <hierarchical tree>``
offboard               pre-check (no ``--execute``) of one tenant,
                       ``--skip-state-check``, hierarchical tree
drift-detect           ``--dirs <tree>,<copy> --json`` (configmap mode), the
                       copy differing in one tenant file
config-history         ``snapshot`` of the hierarchical tree (fresh copy)
=====================  =====================================================

The trees come from ``scripts/tools/dx/generate_tenant_fixture.py`` (seed 42,
``--with-defaults``), which writes through da-guard. Prometheus is an
in-process stub that counts requests by path and answers a range selector
with one fixed 1008-sample series per tenant it selects — as Prometheus
does: a ``tenant="x"`` matcher selects x, ``tenant=~"a|b"`` each tenant the
regex matches, none every tenant of the trees, each row labelled with its
``tenant`` — and every other query with an empty vector; kubectl is a fake on PATH (deployment + ConfigMap from the
flat tree, one Running pod per tenant namespace, empty logs). da-guard is
real: ``$DA_GUARD_BINARY``, else ``.build/da-guard`` (``make da-guard-build``).

Counts are deterministic for a given tree and stub answer; wall time is
informational (machine-dependent). "opens" counts only what the Python
process opened under the tree; files a Go helper reads are behind the
``spawns`` count of that helper.
"""
from __future__ import annotations

import argparse
import contextlib
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / "scripts" / "tools"
CHILD = Path(__file__).resolve().parent / "_count_child.py"
GENERATOR = TOOLS / "dx" / "generate_tenant_fixture.py"

#: The supported tenant count (owner ruling, #4535).
SUPPORTED_TENANTS = 2500

#: Per child process (generator, tool, build); a tool past it is a hang.
#: batch-diagnose took ~1800s at 2500 tenants on the day the baseline was
#: taken, so this is twice that.
_TIMEOUT = 3600

_FAKE_KUBECTL = r'''#!{python}
"""Fake kubectl for the capacity baseline: answers from $FAKE_KUBECTL_STATE."""
import json, os, sys
state = os.environ["FAKE_KUBECTL_STATE"]
argv = sys.argv[1:]
words = [a for a in argv if not a.startswith("-")]
def flag(name):
    for i, a in enumerate(argv):
        if a == name and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return None
verb = words[0] if words else ""
if verb == "get" and len(words) >= 3 and words[1] in ("deployment", "deployments", "deploy"):
    sys.stdout.write(open(os.path.join(state, "deployment.json"), encoding="utf-8").read())
elif verb == "get" and len(words) >= 3 and words[1] in ("configmap", "configmaps", "cm"):
    sys.stdout.write(open(os.path.join(state, "configmap.json"), encoding="utf-8").read())
elif verb == "get" and len(words) >= 2 and words[1] in ("pods", "pod"):
    ns = flag("-n") or flag("--namespace") or "default"
    pod = {{"metadata": {{"name": "mariadb-0", "namespace": ns}},
           "status": {{"phase": "Running", "containerStatuses": [
               {{"name": "mariadb", "ready": True, "restartCount": 0,
                "state": {{"running": {{}}}}}}]}}}}
    json.dump({{"apiVersion": "v1", "kind": "List", "items": [pod]}}, sys.stdout)
elif verb == "logs":
    pass
else:
    sys.stderr.write("fake kubectl: unhandled " + " ".join(argv) + "\n")
    sys.exit(1)
'''


_T0 = 1_780_000_000
_SERIES = [[_T0 + 600 * i, str(40 + (i * 7) % 23)] for i in range(1008)]


_TENANT_EQ = re.compile(r'tenant="((?:[^"\\]|\\.)*)"')
_TENANT_RE = re.compile(r'tenant=~"((?:[^"\\]|\\.)*)"')


def _selected(query: str, tenants: "list[str]") -> "list[str]":
    """The tenants a selector's tenant matcher selects (all without one)."""
    if m := _TENANT_EQ.search(query):
        return [m.group(1).replace('\\"', '"').replace("\\\\", "\\")]
    if m := _TENANT_RE.search(query):
        rx = re.compile(m.group(1).replace("\\\\", "\\"))
        return [t for t in tenants if rx.fullmatch(t)]
    return list(tenants)


class _Prom(http.server.BaseHTTPRequestHandler):
    counts: Counter = Counter()
    tenants: "list[str]" = []
    lock = threading.Lock()

    def _answer(self) -> None:
        path, _, qs = self.path.partition("?")
        with self.lock:
            self.counts[path] += 1
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            qs += "&" + self.rfile.read(length).decode("utf-8", "replace")
        query = (urllib.parse.parse_qs(qs).get("query") or [""])[0].strip()
        if path.endswith("query_range") or query.endswith("]"):
            # A range selector: one series per tenant selected, a sample every
            # 10 min over 7 days (1008 samples, enough for a HIGH-confidence
            # answer).
            data = {"resultType": "matrix", "result": [
                {"metric": {"tenant": t}, "values": _SERIES}
                for t in _selected(query, self.tenants)]}
        else:
            data = {"resultType": "vector", "result": []}
        body = json.dumps({"status": "success", "data": data}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _answer

    def log_message(self, *a) -> None:  # quiet
        pass


@contextlib.contextmanager
def stub_prometheus(tenants: "list[str]"):
    _Prom.counts = Counter()
    _Prom.tenants = tenants
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Prom)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}", _Prom.counts
    finally:
        srv.shutdown()
        srv.server_close()


def _da_guard() -> str:
    env = os.environ.get("DA_GUARD_BINARY")
    if env:
        return env
    built = REPO / ".build" / "da-guard"
    if not built.is_file():
        subprocess.run(["make", "da-guard-build"], cwd=REPO, check=True, timeout=_TIMEOUT)
    return str(built)


def generate(count: int, layout: str, out: Path, da_guard: str) -> None:
    env = {**os.environ, "DA_GUARD_BINARY": da_guard}
    subprocess.run([sys.executable, str(GENERATOR), "--count", str(count), "--layout", layout,
                    "--with-defaults", "--seed", "42", "--output", str(out)],
                   env=env, check=True, stdout=subprocess.DEVNULL, timeout=_TIMEOUT)


def kubectl_state(flat: Path, state: Path) -> None:
    """deployment.json + configmap.json for the fake kubectl: the flat tree as
    one ConfigMap `threshold-config`, mounted plain (not path-encoded)."""
    state.mkdir(parents=True)
    data = {p.name: p.read_text(encoding="utf-8") for p in sorted(flat.iterdir()) if p.is_file()}
    cm = {"apiVersion": "v1", "kind": "ConfigMap",
          "metadata": {"name": "threshold-config", "namespace": "monitoring"}, "data": data}
    dep = {"apiVersion": "apps/v1", "kind": "Deployment",
           "metadata": {"name": "threshold-exporter", "namespace": "monitoring"},
           "spec": {"template": {"spec": {
               "volumes": [{"name": "config", "configMap": {"name": "threshold-config"}}],
               "containers": [{"name": "threshold-exporter", "args": ["-config-dir=/etc/conf.d"],
                               "volumeMounts": [{"name": "config", "mountPath": "/etc/conf.d"}]}]}}}}
    (state / "configmap.json").write_text(json.dumps(cm), encoding="utf-8")
    (state / "deployment.json").write_text(json.dumps(dep), encoding="utf-8")


def run_tool(name: str, script: str, args: list[str], *, env: dict, roots: list[Path],
             work: Path, prom_counts: Counter | None) -> dict:
    counts_file = work / f"{name}.counts.json"
    env = {**env, "PERF_TREE_ROOTS": os.pathsep.join(str(r) for r in roots)}
    if prom_counts is not None:
        prom_counts.clear()
    t0 = time.monotonic()
    proc = subprocess.run([sys.executable, str(CHILD), str(counts_file), str(TOOLS / script), *args],
                          env=env, cwd=work, capture_output=True, text=True, encoding="utf-8",
                          timeout=_TIMEOUT)
    wall = time.monotonic() - t0
    doc = json.loads(counts_file.read_text(encoding="utf-8")) if counts_file.is_file() else {}
    doc.update(tool=name, rc=proc.returncode, wall_s=round(wall, 2),
               http=dict(sorted(prom_counts.items())) if prom_counts is not None else {},
               stderr_tail=proc.stderr.strip().splitlines()[-3:])
    return doc


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--tenants", type=int, default=SUPPORTED_TENANTS)
    ap.add_argument("--json", metavar="FILE", help="also write the results as JSON")
    ap.add_argument("--keep", action="store_true", help="keep the work directory")
    ap.add_argument("--only", help="comma-separated tool names to run")
    opts = ap.parse_args()

    da_guard = _da_guard()
    work = Path(tempfile.mkdtemp(prefix="datools-perf-"))
    try:
        hier, flat = work / "hier", work / "flat"
        t0 = time.monotonic()
        generate(opts.tenants, "hierarchical", hier, da_guard)
        generate(opts.tenants, "flat", flat, da_guard)
        gen_s = time.monotonic() - t0

        bindir = work / "bin"
        bindir.mkdir()
        kubectl = bindir / "kubectl"
        kubectl.write_text(_FAKE_KUBECTL.format(python=sys.executable), encoding="utf-8")
        kubectl.chmod(0o755)
        kubectl_state(flat, work / "kube")
        env = {**os.environ, "DA_GUARD_BINARY": da_guard,
               "PATH": f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}",
               "FAKE_KUBECTL_STATE": str(work / "kube")}
        env.pop("PROMETHEUS_URL", None)

        # drift-detect's second tree: a copy with one tenant file changed.
        drift = work / "drift"
        shutil.copytree(hier, drift)
        victim = sorted(p for p in drift.rglob("*.yaml") if not p.name.startswith("_"))[0]
        victim.write_text(victim.read_text(encoding="utf-8").replace('"gold"', '"silver"', 1)
                          .replace('"silver"', '"bronze"', 1), encoding="utf-8")
        tenant = sorted(p.stem for p in hier.rglob("*.yaml") if not p.name.startswith("_"))[0]
        snap = work / "snap"
        shutil.copytree(hier, snap)

        results = []
        tenants = sorted({p.stem for tree in (hier, flat) for p in tree.rglob("*.yaml")
                          if not p.name.startswith("_")})
        with stub_prometheus(tenants) as (prom, prom_counts):
            plan = [
                ("batch-diagnose", "ops/batch_diagnose.py",
                 ["--prometheus", prom, "--json", "--workers", "5"], [flat], prom_counts),
                ("threshold-recommend", "ops/threshold_recommend.py",
                 ["--config-dir", str(hier), "--prometheus", prom, "--json"], [hier], prom_counts),
                ("offboard", "ops/offboard_tenant.py",
                 ["--config-dir", str(hier), "--skip-state-check", tenant], [hier], None),
                ("drift-detect", "ops/drift_detect.py",
                 ["--dirs", f"{hier},{drift}", "--json"], [hier, drift], None),
                ("config-history snapshot", "ops/config_history.py",
                 ["--config-dir", str(snap), "snapshot"], [snap], None),
            ]
            only = set(opts.only.split(",")) if opts.only else None
            for name, script, args, roots, pc in plan:
                if only and name.split()[0] not in only:
                    continue
                print(f"running {name} …", file=sys.stderr, flush=True)
                results.append(run_tool(name, script, args, env=env, roots=roots,
                                        work=work, prom_counts=pc))
    finally:
        if opts.keep:
            print(f"work directory kept: {work}", file=sys.stderr)
        else:
            shutil.rmtree(work, ignore_errors=True)

    print(f"tenants={opts.tenants}  fixture generation {gen_s:.1f}s (two trees, informational)")
    print(f"{'tool':<26}{'rc':>3}{'wall_s':>9}{'http':>7}{'opens':>8}{'distinct':>9}  spawns")
    for r in results:
        spawns = ", ".join(f"{k}×{v}" for k, v in r.get("spawns", {}).items()) or "-"
        print(f"{r['tool']:<26}{r['rc']:>3}{r['wall_s']:>9.2f}{sum(r['http'].values()):>7}"
              f"{r.get('opens_total', 0):>8}{r.get('opens_distinct', 0):>9}  {spawns}")
    for r in results:
        if r["http"]:
            print(f"  {r['tool']} http: {r['http']}")
        if r["rc"] not in (0, 1):
            print(f"  {r['tool']} stderr: {r['stderr_tail']}")
    if opts.json:
        Path(opts.json).write_text(json.dumps({"tenants": opts.tenants, "results": results},
                                              indent=1, sort_keys=True), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
