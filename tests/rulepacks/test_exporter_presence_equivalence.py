"""The per-kind absence expression says what "one table of every kind" said.

TenantExporterAbsent and MassExporterOutage match each kind's declared rows
against that kind's own metric, because that evaluates in about half the time.
The plain reading of the rule is the other one: label every presence series
with its kind, join them into one table, match the declared rows on
(tenant, pack). This module writes that plain form down (:func:`_reference`)
and has promtool evaluate both on random fleets: every row and value equal.

The hand-written promtool tests do not cover this: they declare a few kinds,
so an expression that leaves one out still passes them. Here every such slip
(:data:`_SLIPS`) has to be caught by the same fleets, which is also what shows
the fleets have absent pairs of every kind, in both branches.

The fleets are synthetic and seeded: the same ones on every run.
"""
from __future__ import annotations

import functools
import json
import os
import random
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import _lib_exporter_presence as presence
from _workflow_steps import load_workflow

ROOT = Path(__file__).resolve().parents[2]
_REQUIRE_ENV = "PRESENCE_PROMTOOL_REQUIRE"
_KINDS = presence.presence_table()
_FLEETS = 60


def _reference() -> str:
    """The absence of a declared expectation, by one table of all presence."""
    def table(unlabelled: bool) -> str:
        return " or ".join(
            f'label_replace(group by(tenant, da_cluster) ({presence.selector(m, unlabelled)}), '
            f'"pack", "{kind}", "", "")' for kind, metrics in _KINDS.items() for m in metrics)
    declared = 'tenant_expected_exporter{expected_cluster!=""}'
    rows = (f'label_replace(label_replace(max by(tenant, pack, expected_cluster) ({declared}), '
            '"da_cluster", "$1", "expected_cluster", "(.+)"), "expected_cluster", "", "", "")')
    return (f"({rows} unless on(tenant, pack, da_cluster) ({table(False)}) "
            f"unless on(tenant, pack) ({table(True)})) or "
            '(max without(instance, pod) (tenant_expected_exporter{expected_cluster=""}) '
            f"unless on(tenant, pack) ({table(False)}))")


def _series(metric: str, **labels: str) -> str:
    name, _, own = metric.partition("{")
    pairs = [own.rstrip("}")] if own else []
    return name + "{" + ", ".join(pairs + [f'{k}="{v}"' for k, v in labels.items() if v]) + "}"


def _fleet(rng: random.Random) -> list[dict]:
    """One fleet's series: who declares what, and what answers."""
    out = {'up{job="tenant-exporters", instance="any"}': 1}
    sick = rng.choice([0.05, 0.3, 0.8])
    for t in range(rng.randint(7, 11)):
        tenant = f"t-{t}"
        for kind in rng.sample([*_KINDS, "newer-kind"], rng.randint(1, 6)):
            for cluster in rng.choice([[""], [""], ["east"], ["east", "west"], ["", "west"]]):
                # Exporter replicas, and the copies two edges federate.
                for source in rng.choice([[""], ["east", "west"]]):
                    for pod in rng.choice([["a"], ["a", "b"]]):
                        out[_series("tenant_expected_exporter", tenant=tenant, pack=kind, pod=pod,
                                    instance=pod, expected_cluster=cluster, da_cluster=source)] = 1
            if rng.random() < sick or kind not in _KINDS:
                continue
            for metric in _KINDS[kind]:
                for cluster in rng.choice([[""], ["east"], ["west"], ["east", "west"]]):
                    # A 0 is presence; another job is not; an exporter's own
                    # labels, `pack` among them, mean nothing.
                    job = rng.choice(["tenant-exporters"] * 5 + ["other"])
                    for own in rng.choice([[""], ["x", "y"]]):
                        out[_series(metric, job=job, tenant=tenant, instance=own or "one",
                                    da_cluster=cluster, pack=own)] = rng.choice([0, 1])
    return [{"series": s, "values": f"{v}x2"} for s, v in out.items()]


@functools.lru_cache(maxsize=None)
def _fleets() -> list[list[dict]]:
    rng = random.Random(0)
    return [_fleet(rng) for _ in range(_FLEETS)]


def _mass(absent: str) -> str:
    """MassExporterOutage as shipped, with *absent* for its absence."""
    shipped = re.sub(r"\s+", " ", presence.mass_outage_expr())
    pairs = re.sub(r"\s+", " ", presence.absent_pairs_expr())
    assert shipped.count(pairs) == 2
    return shipped.replace(pairs, f"{presence.DECLARED_PAIRS} and on(tenant, pack) ({absent})")


def _replay(path: Path, pairs: list[tuple[str, str]]) -> subprocess.CompletedProcess:
    """promtool on every fleet: the two of each pair give the same rows."""
    exe = shutil.which("promtool")
    if exe is None:
        if os.environ.get(_REQUIRE_ENV) == "1":
            pytest.fail(f"{_REQUIRE_ENV}=1 but promtool is not on PATH")
        pytest.skip(f"promtool is not on PATH ({_REQUIRE_ENV}=1 makes this a failure)")
    checks = [{"expr": f"(({a}) unless ({b})) or (({b}) unless ({a})) or (({a}) != ({b}))",
               "eval_time": "1m", "exp_samples": []} for a, b in pairs]
    # JSON is YAML, and writes in a fraction of the time.
    record = path.with_name("record.yaml")
    record.write_text(json.dumps({"groups": [{"name": "g", "rules": [
        {"record": presence.REPORTING_RECORD, "expr": presence.reporting_expr()}]}]}), encoding="utf-8")
    path.write_text(json.dumps({"rule_files": [record.name], "evaluation_interval": "1m", "tests": [
        {"name": f"fleet {i}", "interval": "1m", "input_series": series, "promql_expr_test": checks}
        for i, series in enumerate(_fleets())]}), encoding="utf-8")
    return subprocess.run([exe, "test", "rules", str(path)], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120, check=False)


def test_per_kind_absence_equals_the_one_table_form(tmp_path):
    run = _replay(tmp_path / "t.yaml", [
        (presence.absent_expr(), _reference()),
        (presence.mass_outage_expr(), _mass(_reference()))])
    assert run.returncode == 0, (run.stdout + run.stderr)[-3000:]


def _drop_kind(expr: str, kind: str, per_cluster: bool) -> str:
    op = "!=" if per_cluster else "="
    row = f'tenant_expected_exporter{{expected_cluster{op}"", pack="{kind}"}}'
    assert row in expr
    return expr.replace(row, row[:-1] + ', pack="nobody"}')


_SLIPS = {
    **{f"{kind} left out{' per cluster' if c else ''}":
       (lambda e, kind=kind, c=c: _drop_kind(e, kind, c)) for kind in _KINDS for c in (False, True)},
    "a kind the table lacks is not judged":
        lambda e: re.sub(r'pack!~"[^"]*"', 'pack="nobody"', e),
    "any cluster answers for a declared one":
        lambda e: e.replace("unless on(tenant, da_cluster)", "unless on(tenant)"),
    "presence without a cluster does not count":
        lambda e: re.sub(r'\n *unless on\(tenant\) [^\n]*da_cluster=""\}', "", e),
    "another job's series counts":
        lambda e: e.replace('job="tenant-exporters"', 'job!=""'),
}


@pytest.mark.parametrize("slip", list(_SLIPS))
def test_the_fleets_catch(slip, tmp_path):
    shipped = presence.absent_expr()
    wrong = _SLIPS[slip](shipped)
    assert wrong != shipped
    run = _replay(tmp_path / "t.yaml", [(wrong, _reference())])
    output = run.stdout + run.stderr
    # A difference in rows — not an expression or file promtool could not read.
    assert run.returncode != 0 and "got:" in output and "parse error" not in output, output[-3000:]


@pytest.mark.parametrize("module", [
    Path(__file__).relative_to(ROOT).as_posix(), "tests/rulepacks/test_tenant_read.py"])
def test_ci_runs_it_where_promtool_is_required(module):
    """Python Tests has no promtool, so there what needs it skips."""
    steps = [(job, step) for job in load_workflow(ROOT / ".github/workflows/ci.yml")["jobs"].values()
             for step in job.get("steps", []) if module in str(step.get("run", ""))]
    assert len(steps) == 1
    job, step = steps[0]
    assert (step.get("env") or {}).get(_REQUIRE_ENV) == "1"
    installs = [s for s in job["steps"] if str(s.get("uses", "")) == "./.github/actions/install-tool"
                and (s.get("with") or {}).get("tool") == "promtool"]
    assert installs and job["steps"].index(installs[0]) < job["steps"].index(step)
