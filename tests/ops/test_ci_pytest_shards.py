"""Contract for CI's sharded pytest legs (`--shard=K/N`, tests/_shard.py).

A shard split fails in exactly one dangerous direction: silently. If the
matrix lists fewer shards than the command divides by, or two jobs disagree on
which shard owns a test, some tests run nowhere and every job is still green.
These tests pin what keeps the N jobs covering the tree exactly once:

1. the assignment is a pure function of the nodeid (not ``hash()``, which is
   salted per process),
2. the real conftest hook partitions a real collection — disjoint, and the
   union is the unsharded collection,
3. each sharded ci.yml job's matrix is exactly ``1..N``, and everything else
   that needs ``N`` reads it from there (``strategy.job-total``),
4. with per-file timings (#5052), every shard splits by the one file the
   plan job uploads, and the gate's merge — which compares the shards'
   fingerprints of the timings and untimed files they split by — expects all N (the
   split and the comparison themselves: tests/ops/test_plan_pytest_shards.py).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _shard import parse_shard_spec, shard_of  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"
# Resolved on PATH, not passed bare (#2560, same as #2328): on Windows
# CreateProcess searches System32 before PATH, so a bare "bash" is WSL's.
_BASH = shutil.which("bash")

# Every ci.yml job that runs pytest with --shard. A job that starts passing
# --shard without being listed here is caught by
# test_every_sharded_job_is_pinned below.
SHARDED_JOBS = ("python-tests-run",)

_TOTAL = "${{ strategy.job-total }}"
_SHARD_ARG_RE = re.compile(r"--shard=(\$\{\{.*?\}\}|\S*?)/(\$\{\{.*?\}\}|\S+)")

SAMPLE_IDS = [f"tests/pkg/test_m{i % 17}.py::test_case[{i}]" for i in range(600)]


@pytest.mark.parametrize("n", [1, 2, 3, 4, 7])
def test_every_nodeid_lands_in_exactly_one_shard(n):
    for nid in SAMPLE_IDS:
        assert 1 <= shard_of(nid, n) <= n
    counts = [sum(shard_of(nid, n) == k for nid in SAMPLE_IDS)
              for k in range(1, n + 1)]
    assert sum(counts) == len(SAMPLE_IDS)
    # Not a balance guarantee, only a check that the hash is not degenerate
    # (e.g. everything mapped to shard 1).
    assert min(counts) > 0


def test_assignment_does_not_depend_on_the_process_hash_seed():
    """Two processes with different PYTHONHASHSEED must agree.

    Regressing shard_of to ``hash()`` makes this fail: str hashes differ per
    seed, so xdist workers / CI jobs would each compute a different partition.
    """
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]);"
        "from _shard import shard_of;"
        "print(','.join(str(shard_of(f'x::t{i}', 3)) for i in range(200)))"
    )
    outs = set()
    for seed in ("1", "2", "12345"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        proc = subprocess.run(
            [sys.executable, "-c", code, str(REPO_ROOT / "tests")],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=60, check=True,
        )
        outs.add(proc.stdout.strip())
    assert len(outs) == 1


@pytest.mark.parametrize("spec", ["0/3", "4/3", "1/0", "3", "a/b", "-1/3", ""])
def test_malformed_spec_is_rejected(spec):
    with pytest.raises(ValueError):
        parse_shard_spec(spec)


def test_wellformed_spec_parses():
    assert parse_shard_spec("2/3") == (2, 3)
    assert parse_shard_spec(" 1/1 ") == (1, 1)


def _collect(*extra: str) -> set[str]:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q",
         "-p", "no:cacheprovider", "-p", "no:xdist",
         str(Path(__file__).relative_to(REPO_ROOT)), *extra],
        cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return {line for line in proc.stdout.splitlines() if "::" in line}


def test_the_conftest_hook_partitions_a_real_collection():
    """Through tests/conftest.py, not the helper: shards are disjoint and
    their union is the unsharded collection."""
    full = _collect()
    assert full, "collected nothing — the partition check below would be vacuous"
    parts = [_collect(f"--shard={k}/2") for k in (1, 2)]
    assert parts[0].isdisjoint(parts[1])
    assert parts[0] | parts[1] == full


@pytest.mark.parametrize("option", ["--shard=4/3", "--shard="])
def test_a_malformed_shard_option_is_a_usage_error(option):
    """`--shard=` included: treated as "not given", it ran the whole tree."""
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q",
         "-p", "no:cacheprovider", "-p", "no:xdist",
         str(Path(__file__).relative_to(REPO_ROOT)), option],
        cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
    )
    # pytest's UsageError exit code; a silent "collected 0" would be rc 5.
    assert proc.returncode == 4, proc.stdout + proc.stderr


def _ci_jobs() -> dict:
    return yaml.safe_load(CI_YML.read_text(encoding="utf-8"))["jobs"]


def _pytest_runs(job: dict) -> list[str]:
    return [s["run"] for s in job.get("steps", [])
            if isinstance(s.get("run"), str) and re.search(r"\bpytest\b", s["run"])]


def test_every_sharded_job_is_pinned():
    sharded = {jid for jid, job in _ci_jobs().items()
               if any("--shard" in r for r in _pytest_runs(job))}
    assert sharded == set(SHARDED_JOBS)


@pytest.mark.parametrize("job_id", SHARDED_JOBS)
def test_the_matrix_is_the_only_place_the_shard_count_is_written(job_id):
    """A number written a second time would stay behind when the list changes,
    and then a slice of the tree runs nowhere while every job stays green.
    `strategy.job-total` counts the whole matrix, so another axis would break it."""
    job = _ci_jobs()[job_id]
    matrix = job["strategy"]["matrix"]
    assert set(matrix) == {"shard"}, f"{job_id}: job-total is N only for a one-axis matrix"
    assert matrix["shard"] == list(range(1, len(matrix["shard"]) + 1))
    args = [m for r in _pytest_runs(job) for m in _SHARD_ARG_RE.findall(r)]
    assert args == [("${{ matrix.shard }}", _TOTAL)]
    assert job["name"].endswith("(${{ matrix.shard }}/%s)" % _TOTAL)


def test_every_required_shard_runs_this_contract_unsharded():
    """Sharded like everything else, this file would run in ONE shard, and a
    matrix edit dropping that shard would silence the only check that notices
    (CodeRabbit on #2103). Pin the unsharded step that runs it in every shard."""
    this = str(Path(__file__).relative_to(REPO_ROOT).as_posix())
    runs = _pytest_runs(_ci_jobs()["python-tests-run"])
    unsharded = [r for r in runs if this in r and "--shard" not in r]
    assert unsharded, (
        f"python-tests-run has no unsharded step running {this}; without it "
        "the matrix check runs in a single shard and can be dropped with it")


def _combine_script() -> str:
    runs = [s["run"] for s in _ci_jobs()["python-tests"]["steps"]
            if s.get("name", "").startswith("Combine shards")]
    assert len(runs) == 1, "the combine step moved or was renamed"
    return runs[0]


@pytest.mark.skipif(_BASH is None, reason="needs bash on PATH")
@pytest.mark.parametrize("present,shards", [(0, 3), (2, 3), (4, 3), (0, 0)])
def test_the_combine_step_fails_on_missing_shards(tmp_path, present, shards):
    """The combine runs in the python-tests gate AFTER its verdict step, so it
    only ever runs once every shard succeeded — and each shard uploads with
    `if-no-files-found: error`. A missing file there is a broken pipeline,
    and a report over fewer shards would under-report coverage (a smaller
    denominator) on a REQUIRED check. Run the real step script: zero files
    must not reach `cp` as a literal glob, and any count but that of the timings files fails."""
    for k in range(1, shards + 1):
        d = tmp_path / "timings-shards" / f"pytest-timings-shard{k}"
        d.mkdir(parents=True)
        (d / f"pytest-timings-shard{k}.json").write_text("{}", encoding="utf-8")
    for k in range(1, present + 1):
        d = tmp_path / "coverage-shards" / f"coverage-data-shard{k}"
        d.mkdir(parents=True)
        (d / ".coverage").write_bytes(b"")
    proc = subprocess.run([_BASH, "-c", _combine_script()], cwd=tmp_path,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    assert proc.returncode != 0, proc.stdout + proc.stderr
    assert f"found {present}" in proc.stdout, proc.stdout
    assert "cannot stat" not in proc.stderr, proc.stderr


@pytest.mark.skipif(_BASH is None, reason="needs bash on PATH")
def test_the_combine_step_accepts_every_shard(tmp_path):
    """The other side: a count that always refused would pass the cases above.
    `python` is a stand-in; coverage itself is not under test."""
    for k in (1, 2, 3):
        for d, f in ((f"coverage-shards/coverage-data-shard{k}", ".coverage"),
                     (f"timings-shards/pytest-timings-shard{k}", f"pytest-timings-shard{k}.json")):
            (tmp_path / d).mkdir(parents=True)
            (tmp_path / d / f).write_text("{}", encoding="utf-8")
    script = 'python() { echo "python $*"; }\n' + _combine_script()
    proc = subprocess.run([_BASH, "-c", script], cwd=tmp_path,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "combine .coverage.shard1 .coverage.shard2 .coverage.shard3" in proc.stdout


def test_the_combine_runs_only_after_the_verdict():
    """The coverage steps carry no `if:` and sit after the verdict step: a
    failed shard stops the job before the combine, so the floor is never
    judged on partial data. Reordering them, or giving them an `if:`, would
    combine a run whose shards did not all finish."""
    steps = _ci_jobs()["python-tests"]["steps"]
    verdict = [i for i, s in enumerate(steps)
               if "needs.python-tests-run.result" in str(s.get("env", {}))]
    combine = [i for i, s in enumerate(steps)
               if s.get("name", "").startswith("Combine shards")]
    assert verdict == [0], f"the verdict must be the first step, found {verdict}"
    assert combine and combine[0] > verdict[0]
    assert "if" not in steps[combine[0]], "the combine step must not carry an if:"


def test_every_shard_measures_through_sysmon():
    """COVERAGE_CORE=sysmon is what made folding coverage into the required
    leg affordable (#4224); without it the C tracer adds ~+46% (tests/lint,
    measured locally) to the required leg's critical path."""
    steps = _ci_jobs()["python-tests-run"]["steps"]
    cov = [s for s in steps
           if "pytest tests/" in str(s.get("run", "")) and "--cov" in str(s.get("run"))]
    assert len(cov) == 1, "exactly one sharded pytest step runs with --cov"
    assert (cov[0].get("env") or {}).get("COVERAGE_CORE") == "sysmon"


# ── timings-weighted split (#5052) ──────────────────────────────────────────


def test_the_merge_checks_the_shards_before_the_combine_counts_them():
    """The combine counts coverage files against the timings files, which are
    every shard only once the merge has read their K/N."""
    steps = _ci_jobs()["python-tests"]["steps"]
    names = [s.get("name", "") for s in steps]
    merge = names.index("Merge shard timings")
    assert merge < next(i for i, n in enumerate(names) if n.startswith("Combine shards"))
    assert "if" not in steps[merge] and "continue-on-error" not in steps[merge]
    assert "plan_pytest_shards.py merge" in steps[merge]["run"]


def test_every_shard_splits_by_the_one_file_the_plan_job_uploads():
    """Every shard must split by the SAME timings, or tests run twice or
    nowhere with every shard green: the plan job uploads one file, each shard
    downloads exactly that artifact and passes the file it lands as; the
    shards wait for the plan job, which carries no `if:` (a skipped plan
    would skip every shard, and the gate reads a skip as red)."""
    jobs = _ci_jobs()
    plan, run = jobs["python-tests-plan"], jobs["python-tests-run"]
    assert "if" not in plan
    assert "python-tests-plan" in run["needs"]
    ups = [s["with"] for s in plan["steps"] if "upload-artifact" in str(s.get("uses", ""))]
    assert len(ups) == 1, ups
    downs = [s["with"] for s in run["steps"]
             if "download-artifact" in str(s.get("uses", ""))
             and s.get("with", {}).get("name") == ups[0]["name"]]
    assert len(downs) == 1, f"no shard step downloads {ups[0]['name']}"
    landed = f"{downs[0]['path']}/{Path(ups[0]['path']).name}"
    for cmd in _pytest_runs(run):
        if "--shard=" in cmd:
            assert f"--shard-timings={landed}" in cmd.split(), (
                f"the sharded pytest does not split by {landed}: {cmd}")
