"""Unit tests for scripts/tools/dx/workflow_timeouts.py (#4999 T3).

Pure functions only — the formula, the percentile, the job-name mapping and
the flags — plus `main()` against a stubbed `gh`. Nothing here reaches the
network.
"""
from __future__ import annotations

from pathlib import Path

import pytest

import workflow_timeouts as wt  # noqa: E402


@pytest.mark.parametrize("p95,cap", [
    (0.1, 20),    # additive margin dominates: 15.1 -> 20
    (5.0, 20),    # 20.0 exactly stays 20
    (7.5, 25),    # 22.5 -> 25
    (16.8, 35),   # 2x dominates: 33.6 -> 35
    (26.4, 55),   # 52.8 -> 55
    (15.0, 30),   # the two arms meet: 30 -> 30
])
def test_formula_cap(p95: float, cap: int) -> None:
    assert wt.formula_cap(p95) == cap


def test_ceil_to_is_not_fooled_by_float_noise() -> None:
    assert wt.ceil_to(0.1 * 3 * 50) == 15  # 15.000000000000002


def test_p95_nearest_rank() -> None:
    assert wt.p95([]) is None
    assert wt.p95([3.0]) == 3.0
    assert wt.p95(list(range(1, 21))) == 19  # ceil(0.95*20) = 19th
    assert wt.p95(list(range(1, 31))) == 29  # ceil(28.5) = 29th
    assert wt.p95([5, 1, 3]) == 5


@pytest.mark.parametrize("job_id,job,name,matches", [
    ("lint", {"name": "Lint"}, "Lint", True),
    ("lint", {"name": "Lint"}, "Lint Documentation", False),
    ("run", {"name": "Python Tests — run (${{ matrix.shard }}/4)"},
     "Python Tests — run (3/4)", True),
    ("race", {"name": "Race Detector (${{ matrix.module }} ${{ matrix.shard }}/${{ matrix.shards }})"},
     "Race Detector (components/tenant-api 2/3)", True),
    ("plan", {}, "plan", True),
    ("plan", {}, "plan (a, b)", True),
    ("plan", {}, "planner", False),
    ("x", {"name": "a.b"}, "aXb", False),  # regex metacharacters are literal
])
def test_job_name_pattern(job_id, job, name, matches) -> None:
    assert bool(wt.job_name_pattern(job_id, job).match(name)) is matches


@pytest.mark.parametrize("cap,formula,longest,flags", [
    (20, 20, 3.0, []),
    (60, 20, 3.0, []),                        # generous is not flagged
    (15, 20, 3.0, [wt.FLAG_TOO_TIGHT]),       # under the formula
    (20, 20, 19.7, []),
    (20, 20, 21.0, [wt.FLAG_TOO_TIGHT]),      # under the longest success
    (None, 20, 1.0, [wt.FLAG_TOO_TIGHT]),     # no cap at all
    (20, None, None, [wt.FLAG_NO_SAMPLES]),
])
def test_classify(cap, formula, longest, flags) -> None:
    assert wt.classify(cap, formula, longest) == flags


def test_matrix_job_takes_its_worst_leg() -> None:
    spec = wt.JobSpec("ci.yml", "run", 20,
                      wt.job_name_pattern("run", {"name": "Run (${{ matrix.n }})"}))
    other = wt.JobSpec("ci.yml", "gate", 20, wt.job_name_pattern("gate", {"name": "Gate"}))

    def job(name, minutes, conclusion="success"):
        return {"name": name, "conclusion": conclusion,
                "started_at": "2026-12-19T10:00:00Z",
                "completed_at": f"2026-12-19T10:{minutes:02d}:00Z"}

    jobs = [job("Run (1)", 2)] * 10 + [job("Run (2)", 9)] * 10 + [
        job("Run (2)", 40, "failure"),   # failed executions do not count
        job("Gate", 0, "skipped"),       # neither do skipped ones
        job("Renamed job", 1),
    ]
    unmatched = wt.assign_samples([spec, other], jobs)
    assert unmatched == ["Renamed job"]
    row = wt.summarise(spec)
    assert (row.samples, row.p95, row.longest, row.formula) == (20, 9.0, 9.0, 25)
    assert row.flags == [wt.FLAG_TOO_TIGHT]
    assert wt.summarise(other).flags == [wt.FLAG_NO_SAMPLES]


def test_reusable_call_is_listed_not_judged(tmp_path: Path) -> None:
    (tmp_path / "w.yaml").write_text(
        "on: push\njobs:\n  call:\n    uses: ./.github/workflows/x.yaml\n"
        "  own:\n    runs-on: ubuntu-24.04\n    timeout-minutes: 7\n",
        encoding="utf-8")
    specs = wt.load_specs(tmp_path / "w.yaml")
    rows = [wt.summarise(s) for s in specs]
    assert rows[0].flags == [wt.FLAG_REUSABLE]
    assert rows[1].cap == 7 and rows[1].flags == [wt.FLAG_NO_SAMPLES]


def _stub_gh(monkeypatch, durations: dict) -> None:
    monkeypatch.setattr(wt, "successful_run_ids", lambda repo, wf, limit: [1, 2])
    monkeypatch.setattr(wt, "run_jobs", lambda repo, rid: [
        {"name": n, "conclusion": "success", "started_at": "2026-12-19T10:00:00Z",
         "completed_at": f"2026-12-19T10:{m:02d}:00Z"} for n, m in durations.items()])


def test_main_reports_and_strict_fails_on_too_tight(tmp_path, monkeypatch, capsys) -> None:
    (tmp_path / "w.yaml").write_text(
        "on: push\njobs:\n  a:\n    name: A\n    runs-on: x\n    timeout-minutes: 10\n"
        "  b:\n    name: B\n    runs-on: x\n    timeout-minutes: 30\n",
        encoding="utf-8")
    _stub_gh(monkeypatch, {"A": 4, "B": 4})
    argv = ["--workflow-dir", str(tmp_path)]
    assert wt.main(argv) == wt.EXIT_OK
    out = capsys.readouterr().out
    assert "TOO_TIGHT: w.yaml a (cap 10, formula 20" in out
    assert "TOO_TIGHT: w.yaml b" not in out
    assert wt.main(argv + ["--strict"]) == wt.EXIT_VIOLATION


def test_main_unknown_workflow_is_a_caller_error(tmp_path, capsys) -> None:
    (tmp_path / "w.yaml").write_text("on: push\njobs: {}\n", encoding="utf-8")
    assert wt.main(["--workflow-dir", str(tmp_path), "--workflow", "nope.yaml"]) == \
        wt.EXIT_CALLER_ERROR


def test_main_gh_failure_is_rc2(tmp_path, monkeypatch, capsys) -> None:
    (tmp_path / "w.yaml").write_text("on: push\njobs: {}\n", encoding="utf-8")

    def boom(*_a):
        raise wt.GhError("gh api x failed (rc=1): HTTP 401")
    monkeypatch.setattr(wt, "successful_run_ids", boom)
    assert wt.main(["--workflow-dir", str(tmp_path)]) == wt.EXIT_CALLER_ERROR
    assert "HTTP 401" in capsys.readouterr().err


def test_main_duplicate_key_is_rc2(tmp_path, capsys) -> None:
    (tmp_path / "w.yaml").write_text(
        "on: push\njobs:\n  a:\n    runs-on: x\n  a:\n    runs-on: y\n", encoding="utf-8")
    assert wt.main(["--workflow-dir", str(tmp_path)]) == wt.EXIT_CALLER_ERROR
