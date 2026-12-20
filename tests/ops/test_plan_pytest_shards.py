"""Timing-weighted Python shards (#5052): tests/_shard.py's file split and
scripts/ops/plan_pytest_shards.py, which moves the timings between runs.

What each group guards:
  * assign   — every collected file lands in exactly one shard, whatever the
               timings say (unknown files, none known, more shards than
               files); the plan is a function of the SET of files and the
               timings, not of collection order; heavy files are kept apart.
  * select   — empty timings is the nodeid hash, unchanged; non-empty keeps
               a file's tests together.
  * conftest — through the real hook, the shards of a real collection are
               disjoint and their union is the unsharded collection; a bad
               timings file is a usage error, never a silent fallback in
               one shard; `--shard-timings-out` writes {file: seconds},
               under xdist too.
  * fetch    — fail-open: every GitHub failure prints `{}` and exit 0.
  * merge    — fail-closed: a missing, extra or broken shard file is rc 1.
"""
from __future__ import annotations

import io
import json
import random
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "scripts" / "ops"))

import plan_pytest_shards as pps  # noqa: E402
from _shard import (  # noqa: E402
    assign_files, file_of, load_timings, select, shard_of)

FILES = [f"tests/pkg{i % 5}/test_m{i}.py" for i in range(40)]
SKEWED = {f: float((i * 37) % 101) for i, f in enumerate(FILES)}


def _partition(plan: dict[str, int], files, n: int) -> None:
    assert set(plan) == set(files), "a file was dropped or invented"
    assert all(1 <= k <= n for k in plan.values())


# ── assign ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("n", [1, 2, 4, 7])
@pytest.mark.parametrize("timings", [SKEWED, {}, {FILES[3]: 50.0}], ids=["all", "none", "one"])
def test_every_file_lands_in_exactly_one_shard(n, timings):
    _partition(assign_files(FILES, timings, n), FILES, n)


def test_more_shards_than_files_still_covers_each_once():
    plan = assign_files(FILES[:3], SKEWED, 8)
    _partition(plan, FILES[:3], 8)
    assert len(set(plan.values())) == 3, "two files shared a shard while others idled"


def test_the_plan_does_not_depend_on_collection_order():
    want = assign_files(FILES, SKEWED, 4)
    rng = random.Random(5052)
    for _ in range(5):
        shuffled = FILES * 2  # duplicates (one file, many tests) too
        rng.shuffle(shuffled)
        assert assign_files(shuffled, SKEWED, 4) == want
    # Nor on the mapping's insertion order.
    assert assign_files(FILES, dict(reversed(list(SKEWED.items()))), 4) == want


def test_heavy_files_are_kept_apart_and_loads_even_out():
    timings = {f: 1.0 for f in FILES}
    heavy = FILES[:4]
    timings.update({f: 500.0 for f in heavy})
    plan = assign_files(FILES, timings, 4)
    assert len({plan[f] for f in heavy}) == 4, plan
    loads = [sum(timings[f] for f in FILES if plan[f] == k) for k in range(1, 5)]
    # LPT's spread is at most one (light) job when every job is light.
    assert max(loads) - min(loads) <= 1.0, loads


def test_a_file_missing_from_the_timings_weighs_the_median():
    timings = {"a.py": 10.0, "b.py": 20.0, "c.py": 30.0}
    # As a 20 s file (the median), `new.py` is placed before `a.py` and joins
    # `b.py` (c | b+new | then a onto c). Weighed as anything below 10 s it
    # would come last and join `c.py` instead.
    plan = assign_files(["a.py", "b.py", "c.py", "new.py"], timings, 2)
    assert plan["new.py"] == plan["b.py"] != plan["c.py"]


def test_a_bad_shard_count_is_refused():
    with pytest.raises(ValueError):
        assign_files(FILES, SKEWED, 0)


# ── select ───────────────────────────────────────────────────────────────────

NODEIDS = [f"{f}::test_{j}[{p}]" for f in FILES for j in range(3) for p in "ab"]


@pytest.mark.parametrize("timings", [None, {}])
def test_empty_timings_is_the_nodeid_hash(timings):
    for k in (1, 2, 3):
        assert select(NODEIDS, k, 3, timings) == [shard_of(n, 3) == k for n in NODEIDS]


def test_with_timings_the_shards_partition_and_keep_files_whole():
    n = 4
    masks = [select(NODEIDS, k, n, SKEWED) for k in range(1, n + 1)]
    for i, nid in enumerate(NODEIDS):
        assert sum(m[i] for m in masks) == 1, f"{nid} ran {sum(m[i] for m in masks)} times"
    owner = {}
    for k, m in enumerate(masks, 1):
        for nid, kept in zip(NODEIDS, m):
            if kept:
                assert owner.setdefault(file_of(nid), k) == k, f"{file_of(nid)} split"


def test_file_of():
    assert file_of("tests/a/test_x.py::C::t[1::2]") == "tests/a/test_x.py"
    assert file_of("tests/a/test_x.py") == "tests/a/test_x.py"


@pytest.mark.parametrize("payload", ['[]', '{"a": -1}', '{"a": "1"}', '{"a": true}',
                                     '{"a": NaN}', "not json"])
def test_load_timings_is_strict(tmp_path, payload):
    p = tmp_path / "t.json"
    p.write_text(payload, encoding="utf-8")
    with pytest.raises(ValueError):
        load_timings(p)


def test_load_timings_missing_file_is_an_error(tmp_path):
    with pytest.raises(ValueError):
        load_timings(tmp_path / "absent.json")


# ── conftest ─────────────────────────────────────────────────────────────────

THIS = str(Path(__file__).relative_to(ROOT).as_posix())
SIBLING = "tests/ops/test_ci_pytest_shards.py"


def _pytest(*extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *extra],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=600,
    )


def _collect(*extra: str) -> list[str]:
    proc = _pytest("--collect-only", "-q", "-p", "no:xdist", THIS, SIBLING, *extra)
    assert proc.returncode in (0, 5), proc.stdout + proc.stderr
    return [line for line in proc.stdout.splitlines() if "::" in line]


def test_the_conftest_hook_partitions_by_timings(tmp_path):
    timings = tmp_path / "t.json"
    # Unequal weights so the two files land on different shards.
    timings.write_text(json.dumps({THIS: 9.0, SIBLING: 3.0}), encoding="utf-8")
    full = set(_collect())
    assert {file_of(n) for n in full} == {THIS, SIBLING}
    parts = [set(_collect(f"--shard={k}/2", f"--shard-timings={timings}")) for k in (1, 2)]
    assert parts[0].isdisjoint(parts[1])
    assert parts[0] | parts[1] == full
    assert all(len({file_of(n) for n in p}) == 1 for p in parts), "a file was split"


@pytest.mark.parametrize("payload, extra", [
    ('{"x": -1}', ["--shard=1/2"]),        # unusable file
    ('{}', []),                            # timings without --shard
])
def test_a_bad_timings_option_is_a_usage_error(tmp_path, payload, extra):
    timings = tmp_path / "t.json"
    timings.write_text(payload, encoding="utf-8")
    proc = _pytest("--collect-only", "-q", "-p", "no:xdist", THIS,
                   f"--shard-timings={timings}", *extra)
    assert proc.returncode == 4, proc.stdout + proc.stderr


@pytest.mark.parametrize("xdist", [["-p", "no:xdist"], ["-n", "2"]], ids=["serial", "xdist"])
def test_timings_out_records_every_file_that_ran(tmp_path, xdist):
    out = tmp_path / "sub" / "timings.json"
    proc = _pytest("-q", *xdist, SIBLING, "-k", "spec_parses or malformed_spec",
                   f"--shard-timings-out={out}")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert list(doc) == [SIBLING], doc
    assert doc[SIBLING] > 0


# ── fetch ────────────────────────────────────────────────────────────────────


def _zip(name: str, payload: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(name, payload)
    return buf.getvalue()


def _gh(routes: dict[str, tuple[int, bytes]]):
    calls: list[str] = []

    def run(args):
        path = args[2]
        calls.append(path)
        for prefix, (rc, out) in routes.items():
            if path.startswith(prefix):
                return subprocess.CompletedProcess(args, rc, out, b"err")
        return subprocess.CompletedProcess(args, 1, b"", b"404")
    run.calls = calls
    return run


def test_fetch_takes_the_newest_unexpired_artifact():
    gh = _gh({
        "repos/o/r/actions/workflows/ci.yml/runs": (0, json.dumps(
            {"workflow_runs": [{"id": 3}, {"id": 2}, {"id": 1}]}).encode()),
        "repos/o/r/actions/runs/3/artifacts": (0, json.dumps({"artifacts": [
            {"id": 30, "name": "pytest-timings", "expired": True}]}).encode()),
        "repos/o/r/actions/runs/2/artifacts": (0, json.dumps({"artifacts": [
            {"id": 20, "name": "pytest-timings", "expired": False}]}).encode()),
        "repos/o/r/actions/artifacts/20/zip": (0, _zip("pytest-timings.json", b'{"t/a.py": 7}')),
    })
    timings, run_id = pps.fetch_timings("o/r", "ci.yml", "main", runner=gh)
    assert (timings, run_id) == ({"t/a.py": 7.0}, "2")
    assert "repos/o/r/actions/artifacts/30/zip" not in gh.calls, "an expired artifact was fetched"
    assert "repos/o/r/actions/runs/1/artifacts" not in gh.calls, "kept looking after one was found"
    listing = gh.calls[0]
    assert "branch=main" in listing and "event=push" in listing and "status=success" in listing


def test_fetch_failures_are_warnings_never_exceptions(capsys):
    # 1) the run listing itself fails (e.g. a token without actions: read)
    assert pps.fetch_timings("o/r", "ci.yml", "main", runner=_gh({})) == ({}, None)
    # 2) garbage everywhere: bad JSON, bad zip, wrong member, wrong shape
    gh = _gh({
        "repos/o/r/actions/workflows/ci.yml/runs": (0, json.dumps(
            {"workflow_runs": [{"id": 1}, {"id": 2}, {"id": 3}, {"id": 4}]}).encode()),
        "repos/o/r/actions/runs/1/artifacts": (0, b"not json"),
        "repos/o/r/actions/runs/2/artifacts": (0, json.dumps({"artifacts": [
            {"id": 9, "name": "pytest-timings", "expired": False}]}).encode()),
        "repos/o/r/actions/artifacts/9/zip": (0, b"not a zip"),
        "repos/o/r/actions/runs/3/artifacts": (0, json.dumps({"artifacts": [
            {"id": 8, "name": "pytest-timings", "expired": False}]}).encode()),
        "repos/o/r/actions/artifacts/8/zip": (0, _zip("pytest-timings.json", b'{"p": -1}')),
        "repos/o/r/actions/runs/4/artifacts": (0, json.dumps({"artifacts": [
            {"id": 7, "name": "pytest-timings", "expired": False}]}).encode()),
        "repos/o/r/actions/artifacts/7/zip": (0, _zip("other.json", b'{"p": 1}')),
    })
    assert pps.fetch_timings("o/r", "ci.yml", "main", runner=gh) == ({}, None)
    assert capsys.readouterr().err.count("::warning") >= 5


def test_fetch_cli_prints_an_empty_object_and_exits_zero_when_everything_fails(
        monkeypatch, capsys):
    monkeypatch.setattr(pps.fetch_timings, "__defaults__", (
        lambda args: subprocess.CompletedProcess(args, 1, b"", b"no network"),))
    assert pps.main(["fetch-timings", "--repo", "o/r", "--workflow", "ci.yml"]) == 0
    assert json.loads(capsys.readouterr().out) == {}


# ── merge ────────────────────────────────────────────────────────────────────


def _write(tmp_path: Path, name: str, doc) -> Path:
    p = tmp_path / name
    p.write_text(json.dumps(doc) if not isinstance(doc, str) else doc, encoding="utf-8")
    return p


def test_merge_sums_a_file_split_across_shards(tmp_path, capsys):
    a = _write(tmp_path, "a.json", {"x.py": 1.25, "y.py": 2})
    b = _write(tmp_path, "b.json", {"x.py": 0.75})
    assert pps.main(["merge", "--expect", "2", str(a), str(b)]) == 0
    assert json.loads(capsys.readouterr().out) == {"x.py": 2.0, "y.py": 2.0}


@pytest.mark.parametrize("case", ["count", "shape", "missing"])
def test_merge_is_fail_closed(tmp_path, case, capsys):
    good = _write(tmp_path, "g.json", {"x.py": 1})
    files = {
        "count": [good],
        "shape": [good, _write(tmp_path, "bad.json", {"x.py": -2})],
        "missing": [good, tmp_path / "absent.json"],
    }[case]
    assert pps.main(["merge", "--expect", "2", *map(str, files)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "::error" in captured.err
