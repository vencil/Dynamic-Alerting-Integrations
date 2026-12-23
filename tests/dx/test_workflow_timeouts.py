"""Unit tests for scripts/tools/dx/workflow_timeouts.py (#4999 T3).

Pure functions only — the formula, the percentile, the job-name mapping and
the flags — plus `main()` against a stubbed `gh`. Nothing here reaches the
network.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

import workflow_timeouts as wt  # noqa: E402


@pytest.mark.parametrize("p95,cap", [
    (0.1, 25),    # additive margin dominates: 15.1 + 5 -> 25
    (5.0, 25),    # 20.0 + 5 exactly stays 25
    (7.5, 30),    # 22.5 + 5 -> 30
    (16.8, 40),   # 2x dominates: 33.6 + 5 -> 40
    (26.4, 60),   # 52.8 + 5 -> 60
    (15.0, 35),   # the two arms meet: 30 + 5 -> 35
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
    ("run", {"name": "Python Tests — run (${{ matrix.shard }}/${{ strategy.job-total }})"},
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


@pytest.mark.parametrize("cap,floor,longest,flags", [
    (20, 15.1, 3.0, []),
    (60, 15.1, 3.0, []),                      # generous is not flagged
    (15, 15.1, 3.0, [wt.FLAG_TOO_TIGHT]),     # under the floor
    (20, 15.1, 19.7, []),
    (20, 15.1, 21.0, [wt.FLAG_TOO_TIGHT]),    # under the longest success
    (None, 15.1, 1.0, [wt.FLAG_TOO_TIGHT]),   # no cap at all
    (20, None, None, [wt.FLAG_NO_SAMPLES]),
    (55, 55.0, 30.0, []),                     # floor exactly at the cap
    (55, 55.02, 30.0, [wt.FLAG_TOO_TIGHT]),   # just past it
])
def test_classify(cap, floor, longest, flags) -> None:
    assert wt.classify(cap, floor, longest) == flags


def test_floor_is_unrounded_and_suggest_adds_a_bucket() -> None:
    assert wt.formula_floor(26.4) == pytest.approx(52.8)
    assert wt.formula_cap(26.4) == 60
    assert wt.formula_floor(0.1) == pytest.approx(15.1)


@pytest.mark.parametrize("p95", [0.1, 2.0, 4.9, 7.5, 10.0, 12.6, 26.4, 27.5, 30.0, 61.0])
def test_a_cap_written_at_the_suggestion_has_hysteresis(p95: float) -> None:
    """The cap written today stays quiet until the floor has grown past it:
    at least 5 minutes of floor, i.e. p95 +2.5 min on the 2x arm and +5 min
    on the +15 arm (the 2026-12-19 flips came at +0.01)."""
    cap = wt.formula_cap(p95)
    assert cap - wt.formula_floor(p95) >= wt.CAP_HEADROOM
    # The floor rises at most 2 min per minute of p95 (the 2x arm), 1 on the
    # +15 arm: so +2.5 always, +5 while the floor stays on the +15 arm.
    grow = 5.0 if p95 + 5.0 <= wt.CAP_ADDITIVE_MIN else 2.5
    assert wt.classify(cap, wt.formula_floor(p95 + grow - 0.01), 0) == []


def test_min_cap_is_the_flag_line_for_any_runtime() -> None:
    """MIN_CAP is the smallest cap the report never flags for a job that takes
    time (floor -> 15+), not the suggestion for one (25)."""
    assert wt.MIN_CAP == 20
    assert wt.classify(wt.MIN_CAP, wt.formula_floor(0.01), 0.01) == []
    assert wt.classify(wt.MIN_CAP - 5, wt.formula_floor(0.01), 0.01) == [wt.FLAG_TOO_TIGHT]
    assert wt.formula_cap(0.01) == 25


def _spec(file, job_id, cap, job):
    return wt.JobSpec(file, job_id, cap, wt.job_name_pattern(job_id, job),
                      literal=wt.literal_len(job_id, job))


def _ok(name, minutes=1):
    return {"name": name, "conclusion": "success", "started_at": "2026-12-19T10:00:00Z",
            "completed_at": f"2026-12-19T10:{minutes:02d}:00Z"}


def test_overlapping_patterns_go_to_the_most_literal_one() -> None:
    """nightly-image-scan.yaml: `scan ${{ matrix.name }}` also matches the
    names of its third-party and customer-delivered siblings; those must not
    be eaten by it (#5018 review)."""
    scan = _spec("nightly-image-scan.yaml", "scan", 25, {"name": "scan ${{ matrix.name }}"})
    third = _spec("nightly-image-scan.yaml", "scan-thirdparty", 25,
                  {"name": "scan ${{ matrix.name }} (third-party)"})
    deliv = _spec("nightly-image-scan.yaml", "scan-delivered", 25,
                  {"name": "scan ${{ matrix.name }} (customer-delivered)"})
    specs = [scan, third, deliv]  # file order: the broad one first
    assert wt.assign_samples(specs, [
        _ok("scan da-tools"), _ok("scan grafana (third-party)"),
        _ok("scan tenant-api (customer-delivered)"),
    ]) == []
    assert list(scan.legs) == ["scan da-tools"]
    assert list(third.legs) == ["scan grafana (third-party)"]
    assert list(deliv.legs) == ["scan tenant-api (customer-delivered)"]


def test_an_equal_claim_is_an_error_not_a_guess() -> None:
    a = _spec("w.yaml", "a", 20, {"name": "x ${{ matrix.a }}"})
    b = _spec("w.yaml", "b", 20, {"name": "${{ matrix.b }} y"})
    with pytest.raises(wt.AmbiguousName, match="w.yaml:a, w.yaml:b"):
        wt.assign_samples([a, b], [_ok("x y")])


def test_matrix_job_takes_its_worst_leg() -> None:
    spec = _spec("ci.yml", "run", 20, {"name": "Run (${{ matrix.n }})"})
    other = _spec("ci.yml", "gate", 20, {"name": "Gate"})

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
    assert (row.samples, row.p95, row.longest, row.formula) == (20, 9.0, 9.0, 30)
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
    monkeypatch.setattr(wt, "check_repo", lambda repo: None)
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
    assert "TOO_TIGHT: w.yaml a (cap 10, floor 19.0, suggest 25" in out
    assert "TOO_TIGHT: w.yaml b" not in out
    assert wt.main(argv + ["--strict"]) == wt.EXIT_VIOLATION


def test_main_unknown_workflow_is_a_caller_error(tmp_path, capsys) -> None:
    (tmp_path / "w.yaml").write_text("on: push\njobs: {}\n", encoding="utf-8")
    assert wt.main(["--workflow-dir", str(tmp_path), "--workflow", "nope.yaml"]) == \
        wt.EXIT_CALLER_ERROR


def test_main_gh_failure_is_rc2(tmp_path, monkeypatch, capsys) -> None:
    (tmp_path / "w.yaml").write_text("on: push\njobs: {}\n", encoding="utf-8")
    monkeypatch.setattr(wt, "check_repo", lambda repo: None)

    def boom(*_a):
        raise wt.GhError("gh api x failed (rc=1): HTTP 401")
    monkeypatch.setattr(wt, "successful_run_ids", boom)
    assert wt.main(["--workflow-dir", str(tmp_path)]) == wt.EXIT_CALLER_ERROR
    assert "HTTP 401" in capsys.readouterr().err


class _FakeGh:
    """Stands in for `subprocess.run`: answers by URL path."""

    def __init__(self, answers):
        self.answers = answers  # path prefix -> (rc, stdout, stderr)
        self.calls = []

    def __call__(self, cmd, **kw):
        assert "timeout" in kw
        path = cmd[2] if cmd[2] != "--paginate" else cmd[3]
        self.calls.append(path)
        for prefix, (rc, out, err) in self.answers.items():
            if path.startswith(prefix):
                return subprocess.CompletedProcess(cmd, rc, out, err)
        raise AssertionError(f"unexpected gh call {path}")


_WF = "on: push\njobs:\n  a:\n    name: A\n    runs-on: x\n    timeout-minutes: 20\n"


def test_unreadable_repo_is_rc2_before_any_workflow(tmp_path, monkeypatch, capsys) -> None:
    (tmp_path / "w.yaml").write_text(_WF, encoding="utf-8")
    fake = _FakeGh({"repos/nope/nope": (1, "", "gh: Not Found (HTTP 404)")})
    monkeypatch.setattr(wt.subprocess, "run", fake)
    rc = wt.main(["--workflow-dir", str(tmp_path), "--repo", "nope/nope", "--strict"])
    assert rc == wt.EXIT_CALLER_ERROR
    assert fake.calls == ["repos/nope/nope"]
    assert "cannot read repository nope/nope" in capsys.readouterr().err


def test_every_workflow_404_is_rc2(tmp_path, monkeypatch, capsys) -> None:
    for n in ("w.yaml", "v.yaml"):
        (tmp_path / n).write_text(_WF, encoding="utf-8")
    fake = _FakeGh({
        "repos/o/r/actions/": (1, "", "gh: Not Found (HTTP 404)"),
        "repos/o/r": (0, "o/r\n", ""),
    })
    monkeypatch.setattr(wt.subprocess, "run", fake)
    assert wt.main(["--workflow-dir", str(tmp_path), "--repo", "o/r"]) == wt.EXIT_CALLER_ERROR
    assert "404 for every workflow" in capsys.readouterr().err


def test_one_workflow_404_is_no_samples(tmp_path, monkeypatch, capsys) -> None:
    (tmp_path / "w.yaml").write_text(_WF, encoding="utf-8")
    (tmp_path / "v.yaml").write_text(_WF, encoding="utf-8")
    fake = _FakeGh({
        "repos/o/r/actions/workflows/v.yaml": (1, "", "gh: Not Found (HTTP 404)"),
        "repos/o/r/actions/workflows/w.yaml": (0, "7\n", ""),
        "repos/o/r/actions/runs/7/jobs": (0, json.dumps(_ok("A", 3)) + "\n", ""),
        "repos/o/r": (0, "o/r\n", ""),
    })
    monkeypatch.setattr(wt.subprocess, "run", fake)
    assert wt.main(["--workflow-dir", str(tmp_path), "--repo", "o/r"]) == wt.EXIT_OK
    out = capsys.readouterr().out
    assert "NO_SAMPLES: v.yaml a" in out and "no record of (1" in out


def test_main_ambiguous_name_is_rc2(tmp_path, monkeypatch, capsys) -> None:
    (tmp_path / "w.yaml").write_text(
        "on: push\njobs:\n  a:\n    name: x ${{ matrix.a }}\n    runs-on: x\n"
        "    timeout-minutes: 20\n  b:\n    name: ${{ matrix.b }} y\n    runs-on: x\n"
        "    timeout-minutes: 20\n", encoding="utf-8")
    _stub_gh(monkeypatch, {"x y": 1})
    assert wt.main(["--workflow-dir", str(tmp_path)]) == wt.EXIT_CALLER_ERROR
    assert "equally" in capsys.readouterr().err


def test_main_duplicate_key_is_rc2(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(wt, "check_repo", lambda repo: None)
    (tmp_path / "w.yaml").write_text(
        "on: push\njobs:\n  a:\n    runs-on: x\n  a:\n    runs-on: y\n", encoding="utf-8")
    assert wt.main(["--workflow-dir", str(tmp_path)]) == wt.EXIT_CALLER_ERROR
