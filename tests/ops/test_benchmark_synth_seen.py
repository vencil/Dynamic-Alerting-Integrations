"""benchmark.sh --under-load counts only this inject's samples (#4570).

The inject-to-series latency is the time until every synthetic tenant has a
user_threshold sample scraped after the inject started. Two ways to end that
wait early are pinned here:

* a sample scraped earlier in the second the inject started: the start is
  compared to the fraction of a second, not to the whole second;
* a sample from another target serving a tenant of the same name: only the
  exporter's own job and namespace count.

DRIFT-PROOF: the query is the script's own (`synth_seen_query`, with the
constants it reads, taken out of scripts/benchmark.sh and run by bash), and it
is evaluated by the real Prometheus engine (promtool), so a change to how the
query is spelled cannot leave this test passing on the old meaning.
"""
from __future__ import annotations

import ast
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from _pysource import parse_py

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "benchmark.sh"
BENCH_SYNTH = REPO / "scripts" / "ops" / "bench_synth_tenants.py"
_PROMTOOL = shutil.which("promtool")
_BASH = shutil.which("bash")


def _script_parts() -> str:
    """The EXPORTER_* assignments and the synth_seen_query function, as the
    script has them (no other line of it runs)."""
    text = SCRIPT.read_text(encoding="utf-8")
    consts = re.findall(r"^EXPORTER_(?:JOB|NS)=.*$", text, re.M)
    fn = re.search(r"^synth_seen_query\(\) \{\n.*?^\}\n", text, re.M | re.S)
    assert len(consts) == 2 and fn, "benchmark.sh no longer defines what this test reads"
    return "\n".join(consts) + "\n" + fn.group(0)


def _query(since_ns: str) -> subprocess.CompletedProcess:
    return subprocess.run([_BASH, "-c", _script_parts() + 'synth_seen_query "$1"', "_", since_ns],
                          capture_output=True, text=True, encoding="utf-8", timeout=30)


def _const(name: str) -> str:
    m = re.search(rf'^{name}="([^"]*)"$', SCRIPT.read_text(encoding="utf-8"), re.M)
    assert m, name
    return m.group(1)


def test_the_exporter_namespace_is_the_one_the_inject_rewrites():
    """bench_synth_tenants.py rewrites the Deployment in its NAMESPACE; the
    query must count that namespace's exporter, not a copy of the literal."""
    tree = parse_py(BENCH_SYNTH)
    ns = [n.value.value for n in tree.body
          if isinstance(n, ast.Assign) and len(n.targets) == 1
          and isinstance(n.targets[0], ast.Name) and n.targets[0].id == "NAMESPACE"
          and isinstance(n.value, ast.Constant)]
    assert ns == [_const("EXPORTER_NS")]


@pytest.mark.skipif(_BASH is None, reason="bash not on PATH")
# Epoch seconds (the start's old shape) would compare the sample timestamps
# with ~1.7 and count every sample there is.
@pytest.mark.parametrize("bad", ["", "1765526400", "176552640012345678",
                                 "17655264001234567890", "176552640012345678x", "-1"])
def test_a_start_that_is_not_epoch_nanoseconds_is_refused(bad):
    r = _query(bad)
    assert r.returncode == 2 and r.stdout == "", (r.returncode, r.stdout, r.stderr)


def _series(tenant: str, values: str, job: str | None = None, ns: str | None = None) -> dict:
    job = job or _const("EXPORTER_JOB")
    ns = ns or _const("EXPORTER_NS")
    return {"series": f'user_threshold{{job="{job}", namespace="{ns}", tenant="{tenant}"}}',
            "values": values}


@pytest.mark.skipif(_PROMTOOL is None or _BASH is None, reason="promtool or bash not on PATH")
def test_only_samples_after_the_inject_from_the_injected_exporter_count(tmp_path):
    # Samples every 100ms from t=0; the inject starts at t=10.5s.
    # `_xN` is N empty steps, so `_x106 1` is one sample at 10.6s and
    # `_x102 1` one at 10.2s.
    # The script takes a real `date +%s%N` (19 digits); the integer seconds
    # are moved back onto promtool's timeline, the fraction is the script's.
    r = _query("1000000010500000000")
    assert r.returncode == 0, r.stderr
    assert r.stdout.endswith(" > 1000000010.500000000)"), r.stdout
    expr = r.stdout[: -len("1000000010.500000000)")] + "10.500000000)"
    doc = {
        # ⚠️ promtool loads the input only up to the last evaluation step at
        # or before eval_time (3.15 measured: with a 1m step, eval_time 6s
        # sees the t=0 sample alone), so the step is the sample spacing.
        "evaluation_interval": "100ms",
        "tests": [{
            "interval": "100ms",
            "input_series": [
                _series("synth-0000", "_x106 1"),          # after the inject: counts
                _series("synth-0001", "_x102 1"),          # same second, before it
                _series("synth-0002", "_x106 1", job="other-exporter"),
                _series("synth-0003", "_x106 1", ns="elsewhere"),
            ],
            "promql_expr_test": [{
                "expr": expr, "eval_time": "10700ms",
                "exp_samples": [{"labels": '{tenant="synth-0000"}', "value": 1}],
            }],
        }],
    }
    f = tmp_path / "synth_seen_test.yaml"
    f.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    p = subprocess.run([_PROMTOOL, "test", "rules", str(f)], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=60)
    assert p.returncode == 0, f"{expr}\n{p.stdout}\n{p.stderr}"
