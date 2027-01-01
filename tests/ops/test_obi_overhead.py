"""tests/obi-e2e/overhead.py: what the guide says OBI costs is what was
measured, and a difference inside the noise is not presented as a cost.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

E2E = Path(__file__).resolve().parents[1] / "obi-e2e"


@pytest.fixture(scope="module")
def overhead():
    """The module, with its sibling run.py importable as `run` only while it loads."""
    spec = importlib.util.spec_from_file_location("obi_overhead", E2E / "overhead.py")
    module = importlib.util.module_from_spec(spec)
    before, had = list(sys.path), sys.modules.pop("run", None)
    sys.path.insert(0, str(E2E))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = before
        sys.modules.pop("run", None)
        if had is not None:
            sys.modules["run"] = had
    return module


def _machine(overhead, **per_arm) -> dict:
    """One machine, two rounds; *per_arm* is each arm's app_cpu."""
    base = {"p50_us": 100.0, "p99_us": 200.0, "obi_cpu": 0.0, "node_cpu": 1.0, "obi_mib": 50.0, "counted": 1.0}
    arms = {"off-1": 0.10, "off-2": 0.12, "idle": 0.11, "go": 0.11, "generic": 0.11, **per_arm}
    return {"date": "2026-01-02", "obi": "v1", "cpus": 4, "rounds": 2, "seconds": 5,
            "samples": [{"round": n, "arm": arm, "rate": rate, **base, "app_cpu": cpu}
                        for n in range(2) for arm, cpu in arms.items() for rate in overhead.RATES]}


def test_the_documents_show_the_recorded_runs(overhead):
    result = json.loads(overhead.RESULT.read_text(encoding="utf-8"))
    stale = [p.name for p, old, new in overhead.rendered(result) if old != new]
    assert stale == [], "run: python3 tests/obi-e2e/overhead.py render"


def test_the_recorded_runs_did_what_their_arm_says(overhead):
    result = json.loads(overhead.RESULT.read_text(encoding="utf-8"))
    for machine in result["machines"]:
        for row in machine["samples"]:
            overhead.check_counted(row["arm"], row)
            assert ("counted" in row) == (not row["arm"].startswith("off"))


def _cell(overhead, machines: list[dict]) -> str:
    """Extra CPU in the application, as the table shows it for go at 500/s."""
    (row,) = [x for x in overhead.table({"machines": machines}, "en").splitlines()
              if x.startswith("| Watching this Go service | 500 ")]
    return row.split("|")[4].strip()


def test_a_cost_is_told_from_the_noise(overhead):
    dear, dearer, noisy = (_machine(overhead, go=cpu) for cpu in (0.15, 0.19, 0.15))
    assert _cell(overhead, [dear, dearer]) == "60m (40m to 80m)"
    next(r for r in noisy["samples"] if r["arm"] == "go" and r["rate"] == 500)["app_cpu"] = 0.05
    assert _cell(overhead, [noisy]) == overhead.TEXT["en"]["below"]
    assert _cell(overhead, [_machine(overhead)]) == overhead.TEXT["en"]["below"]


def test_the_rule_finds_no_cost_between_two_runs_without_obi(overhead):
    machines = json.loads(overhead.RESULT.read_text(encoding="utf-8"))["machines"]
    found = [(rate, metric) for rate in overhead.RATES for metric in ("app_cpu", "node_cpu", "p50_us", "p99_us")
             if overhead.compare(machines, rate, metric, "off-2", ("off-1",))]
    assert found == []


@pytest.mark.parametrize("arm,counted,fine", [
    ("go", 1.0, True), ("go", 0.9, False), ("go", 0.0, False),
    ("idle", 0.0, True), ("idle", 0.3, False)])
def test_an_arm_that_did_not_do_its_job_is_refused(overhead, arm, counted, fine):
    if fine:
        overhead.check_counted(arm, {"counted": counted})
    else:
        with pytest.raises(overhead.SetupFailed):
            overhead.check_counted(arm, {"counted": counted})


def test_a_recording_is_complete_and_of_one_configuration(overhead, tmp_path):
    good, other, short = (_machine(overhead) for _ in range(3))
    other["obi"] = "v2"
    short["samples"].pop()
    paths = {}
    for name, data in (("good", good), ("other", other), ("short", short)):
        paths[name] = str(tmp_path / name)
        Path(paths[name]).write_text(json.dumps(data), encoding="utf-8")
    result = overhead.recorded(7, [paths["good"], paths["good"]])
    assert json.loads(overhead.dump(result)) == result
    with pytest.raises(overhead.BenchError, match="differ in obi"):
        overhead.recorded(7, [paths["good"], paths["other"]])
    with pytest.raises(overhead.BenchError, match="every arm"):
        overhead.recorded(7, [paths["short"]])


def test_the_arms_differ_only_where_they_say(overhead):
    guide, objects = overhead.obi_objects("go", "image")
    idle, _ = overhead.obi_objects("idle", "image")
    assert idle["discovery"] != guide["discovery"]
    assert {k: v for k, v in idle.items() if k != "discovery"} == {
        k: v for k, v in guide.items() if k != "discovery"}
    skip_go = {"name": "OTEL_EBPF_SKIP_GO_SPECIFIC_TRACERS", "value": "true"}
    for arm in ("idle", "generic"):
        _, docs = overhead.obi_objects(arm, "image")
        (env,), (env_arm,) = ([c["env"] for d in docs_ if d["kind"] == "DaemonSet"
                               for c in d["spec"]["template"]["spec"]["containers"]]
                              for docs_ in (objects, docs))
        assert [e for e in env_arm if e not in env] == [skip_go], arm
