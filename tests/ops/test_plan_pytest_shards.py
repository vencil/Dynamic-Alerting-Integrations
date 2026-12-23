"""Timing-weighted Python shards (#5052): tests/_shard.py's file split and
scripts/ops/plan_pytest_shards.py, which moves the timings between runs.

What each group guards:
  * assign   — every collected file lands in exactly one shard, whatever the
               timings say (unknown files, none known, more shards than
               files); a timed file's shard follows from the timings alone,
               and nothing from collection order; heavy files are kept apart.
  * select   — empty timings is the nodeid hash, unchanged; non-empty keeps
               a file's tests together.
  * conftest — through the real hook, the shards of a real collection are
               disjoint and their union is the unsharded collection; a bad
               timings file is a usage error, never a silent fallback in
               one shard; `--shard-timings-out` writes {file: seconds},
               under xdist too.
  * fetch    — fail-open: every GitHub failure prints `{}` and exit 0,
               and so does running out of the total time budget.
  * merge    — fail-closed: a missing, extra or broken shard file is rc 1,
               and so are shards whose fingerprints (untimed files,
               timings bytes) differ — the one place "every shard split the
               same way" is checked.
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
    assign_files, collection_fingerprint, file_of, load_timings, select, shard_of)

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
    plan = assign_files(FILES[:3], {f: SKEWED[f] for f in FILES[:3]}, 8)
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
    timings = {"a.py": 10.0, "b.py": 40.0}
    # Median 25: n1 and n2 join `a.py` (10 -> 35 -> 60), n3 joins `b.py` (40).
    # Much lighter, all three would join `a.py`; much heavier, n2 would not.
    plan = assign_files(["a.py", "b.py", "n1.py", "n2.py", "n3.py"], timings, 2)
    assert plan["n1.py"] == plan["n2.py"] == plan["a.py"] != plan["b.py"] == plan["n3.py"]


def test_a_timed_file_goes_to_the_same_shard_whatever_else_is_collected():
    """A shard skips the timed files it does not own before collecting, so it
    must know their shard without knowing the collection."""
    want = assign_files(SKEWED, SKEWED, 4)
    for files in (FILES[:7], FILES + ["tests/new_a.py", "tests/new_b.py"]):
        plan = assign_files(files, SKEWED, 4)
        assert {f: plan[f] for f in files if f in SKEWED} == {
            f: want[f] for f in files if f in SKEWED}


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


@pytest.mark.parametrize("seed", range(20))
def test_the_shards_partition_when_each_sees_only_its_own_timed_files(seed):
    """What CI runs: a shard collects its own timed files and every untimed
    one, so `select` gets a different list in each shard. Anything in the
    split that reads the collected timed files (the median, say) then puts an
    untimed file in two shards or none, and the fingerprints still agree."""
    rng = random.Random(seed)
    n = rng.choice([2, 3, 4])
    timings = {f"tests/t{i}.py": rng.choice([0.1, 1.0, 5.0, 50.0, 300.0])
               for i in range(rng.randint(n, 9))}
    new = [f"tests/new{i}.py" for i in range(rng.randint(2, 6))]
    owner = assign_files(timings, timings, n)
    ran: list[str] = []
    for k in range(1, n + 1):
        ids = [f"{f}::t" for f in [*(f for f in timings if owner[f] == k), *new]]
        ran += [i for i, kept in zip(ids, select(ids, k, n, timings)) if kept]
    assert sorted(ran) == sorted(f"{f}::t" for f in [*timings, *new])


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


@pytest.mark.parametrize("payload", [None, "not json", b"\xff\xfe", "[]"],
                         ids=["missing", "json", "utf8", "shape"])
def test_load_timings_errors_name_the_file(tmp_path, payload):
    p = tmp_path / "plan-input.json"
    if isinstance(payload, bytes):
        p.write_bytes(payload)
    elif payload is not None:
        p.write_text(payload, encoding="utf-8")
    with pytest.raises(ValueError, match="plan-input.json"):
        load_timings(p)


def test_the_fingerprint_is_the_set_of_files():
    a = collection_fingerprint(NODEIDS)
    assert a == collection_fingerprint(reversed(NODEIDS)), "order must not matter"
    assert a == collection_fingerprint(n for n in NODEIDS if n.endswith("[a]"))
    assert a != collection_fingerprint(n for n in NODEIDS if not n.startswith(FILES[0]))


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


@pytest.mark.parametrize("xdist", [["-p", "no:xdist"], ["-n", "2"]], ids=["serial", "xdist"])
@pytest.mark.parametrize("payload, extra", [
    ('{"x": -1}', ["--shard=1/2"]),        # unusable file
    ("not json", ["--shard=1/2"]),         # broken JSON
    (None, ["--shard=1/2"]),               # no file at all
    ('{}', []),                            # timings without --shard
], ids=["shape", "json", "missing", "no-shard"])
def test_a_bad_timings_option_is_a_usage_error(tmp_path, payload, extra, xdist):
    """rc 4 naming the file, under xdist too (raised in a worker's
    collection it was an INTERNALERROR, rc 3)."""
    timings = tmp_path / "plan-input.json"
    if payload is not None:
        timings.write_text(payload, encoding="utf-8")
    proc = _pytest("--collect-only", "-q", *xdist, THIS, f"--shard-timings={timings}", *extra)
    assert proc.returncode == 4, proc.stdout + proc.stderr
    if extra:
        assert "plan-input.json" in proc.stderr, proc.stderr


def test_a_foreign_timed_file_is_not_collected(tmp_path):
    """Skipped before import, not deselected after: that is the time saved.
    Through a directory argument, as CI runs it: pytest asks no ignore hook
    about a file named on the command line."""
    folder = "tests/preview"
    files = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / folder).glob("test_*.py"))
    assert len(files) >= 2, f"{folder} no longer holds two test files; pick another"
    timings = tmp_path / "t.json"
    timings.write_text(json.dumps({f: 1.0 for f in files}), encoding="utf-8")
    kept: list[str] = []
    for k in (1, 2):
        proc = _pytest("--collect-only", "-q", "-p", "no:xdist", folder,
                       f"--shard={k}/2", f"--shard-timings={timings}")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "deselected" not in proc.stdout, proc.stdout
        kept += sorted({file_of(ln) for ln in proc.stdout.splitlines() if "::" in ln})
    assert sorted(kept) == files


def test_a_file_without_a_timing_is_kept_by_exactly_one_shard(tmp_path):
    timings = tmp_path / "t.json"
    timings.write_text(json.dumps({THIS: 9.0}), encoding="utf-8")
    parts = [{file_of(n) for n in _collect(f"--shard={k}/3", f"--shard-timings={timings}")}
             for k in (1, 2, 3)]
    assert sorted(f for p in parts for f in p) == sorted([THIS, SIBLING]), parts


def _shard_out(tmp_path: Path, xdist: list[str], *extra: str) -> dict:
    out = tmp_path / "sub" / "timings.json"
    proc = _pytest("-q", *xdist, SIBLING, "-k", "spec_parses or malformed_spec",
                   "--shard=1/1", f"--shard-timings-out={out}", *extra)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(out.read_text(encoding="utf-8"))


@pytest.mark.parametrize("xdist", [["-p", "no:xdist"], ["-n", "2"]], ids=["serial", "xdist"])
def test_timings_out_records_every_file_that_ran_and_the_fingerprint(tmp_path, xdist):
    timings = tmp_path / "t.json"
    timings.write_text('{"x.py": 1}', encoding="utf-8")
    doc = _shard_out(tmp_path, xdist, f"--shard-timings={timings}")
    assert list(doc["seconds"]) == [SIBLING], doc
    assert doc["seconds"][SIBLING] > 0
    fp = doc["fingerprint"]
    # The collected files the timings do not name, before the shard split
    # (after -k / -m, which every shard applies alike).
    assert fp["untimed_files_sha256"] == collection_fingerprint([SIBLING + "::x"])
    import hashlib
    assert fp["timings_sha256"] == hashlib.sha256(timings.read_bytes()).hexdigest()
    assert (doc["shard"], fp["shards"]) == (1, 1)


def test_timings_out_says_which_shard_wrote_it(tmp_path):
    """K and N differ here, so writing one for the other shows: the gate tells
    the shards apart by nothing else. The hash split may leave shard 1 of 2
    empty for one file, so a timing for SIBLING puts it there."""
    timings = _write(tmp_path, "t.json", {SIBLING: 1})
    out = tmp_path / "out.json"
    proc = _pytest("-q", "-p", "no:xdist", SIBLING, "-k", "spec_parses", "--shard=1/2",
                   f"--shard-timings={timings}", f"--shard-timings-out={out}")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert (doc["shard"], doc["fingerprint"]["shards"]) == (1, 2)


def test_serial_and_xdist_record_the_same_fingerprint(tmp_path):
    assert (_shard_out(tmp_path / "a", ["-p", "no:xdist"])["fingerprint"]
            == _shard_out(tmp_path / "b", ["-n", "2"])["fingerprint"])


# ── fetch ────────────────────────────────────────────────────────────────────


def _zip(name: str, payload: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(name, payload)
    return buf.getvalue()


def _gh(routes: dict[str, tuple[int, bytes]]):
    calls: list[str] = []

    def run(args, timeout=None):
        assert timeout is not None and 0 < timeout <= pps.CALL_TIMEOUT_S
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


def test_fetch_stops_at_its_total_budget_and_falls_back(capsys):
    """Every call slow (each one advances the clock 100 s): with a 300 s
    budget the third call is not made, and the answer is still `{}`."""
    now = [0.0]
    calls = []

    def slow(args, timeout=None):
        calls.append(timeout)
        now[0] += 100
        return subprocess.CompletedProcess(args, 0, json.dumps({
            "workflow_runs": [{"id": i} for i in range(10)], "artifacts": []}).encode(), b"")
    assert pps.fetch_timings("o/r", "ci.yml", "main", runner=slow, budget_s=300,
                             clock=lambda: now[0]) == ({}, None)
    assert len(calls) == 3, calls
    assert calls[-1] == 100, "the last call must be capped at what is left of the budget"
    assert "budget" in capsys.readouterr().err


def test_the_fetch_budget_fits_the_plan_job_timeout():
    import yaml
    job = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))[
        "jobs"]["python-tests-plan"]
    assert pps.FETCH_BUDGET_S + pps.CALL_TIMEOUT_S < job["timeout-minutes"] * 60


def test_fetch_cli_prints_an_empty_object_and_exits_zero_when_everything_fails(
        monkeypatch, capsys):
    defaults = list(pps.fetch_timings.__defaults__)
    defaults[0] = lambda args, timeout=None: subprocess.CompletedProcess(args, 1, b"", b"no network")
    monkeypatch.setattr(pps.fetch_timings, "__defaults__", tuple(defaults))
    assert pps.main(["fetch-timings", "--repo", "o/r", "--workflow", "ci.yml"]) == 0
    assert json.loads(capsys.readouterr().out) == {}


# ── merge ────────────────────────────────────────────────────────────────────


FP = {"untimed_files_sha256": "a" * 64, "timings_sha256": "b" * 64, "shards": 2}


def _write(tmp_path: Path, name: str, doc) -> Path:
    p = tmp_path / name
    p.write_text(json.dumps(doc) if not isinstance(doc, str) else doc, encoding="utf-8")
    return p


def _shard_file(tmp_path: Path, name: str, seconds, fp=None, shard=1) -> Path:
    return _write(tmp_path, name, {"shard": shard, "fingerprint": FP if fp is None else fp, "seconds": seconds})


def test_merge_sums_a_file_split_across_shards(tmp_path, capsys):
    a = _shard_file(tmp_path, "a.json", {"x.py": 1.25, "y.py": 2})
    b = _shard_file(tmp_path, "b.json", {"x.py": 0.75}, shard=2)
    assert pps.main(["merge", str(a), str(b)]) == 0
    assert json.loads(capsys.readouterr().out) == {"x.py": 2.0, "y.py": 2.0}


@pytest.mark.parametrize("field", ["untimed_files_sha256", "timings_sha256", "shards"])
def test_merge_refuses_shards_that_split_differently(tmp_path, field, capsys):
    """One shard collected another file set, or split by other timings: its
    partition is not its siblings', and the run may have skipped tests."""
    odd = {**FP, field: "c" * 64 if field != "shards" else 3}
    files = [_shard_file(tmp_path, f"s{k}.json", {"x.py": 1}, shard=k) for k in (1, 2)]
    files.append(_shard_file(tmp_path, "s3.json", {"y.py": 1}, fp=odd, shard=3))
    assert pps.main(["merge", *map(str, files)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    err = captured.err
    assert "::error" in err and "s3.json" in err, err
    assert "s1.json" not in err and "s2.json" not in err, "named a shard that agreed"


@pytest.mark.parametrize("fp", [None, {}, {"inconsistent": ["a", "b"]}],
                         ids=["absent", "empty", "workers-disagreed"])
def test_merge_refuses_a_shard_without_one_fingerprint(tmp_path, fp, capsys):
    good = _shard_file(tmp_path, "g.json", {"x.py": 1})
    bad = _write(tmp_path, "bad.json", {"shard": 2, "fingerprint": fp, "seconds": {"x.py": 1}})
    assert pps.main(["merge", str(good), str(bad)]) == 1
    assert "bad.json" in capsys.readouterr().err


_NOT_EVERY_SHARD = "expected shards 1..2, each once"


@pytest.mark.parametrize("docs,why", [
    ([], "no shard timings files"),
    ([{}], _NOT_EVERY_SHARD),
    ([{}, {}], _NOT_EVERY_SHARD),
    ([{}, {"shard": 3}], _NOT_EVERY_SHARD),
    ([{}, {"shard": None}], "does not say which shard"),
    ([{}, "[]"], "is not a shard timings file"),
    ([{}, {"shard": 2, "seconds": {"x.py": -2}}], "`seconds` is not"),
    ([{}, None], "cannot read"),
    # the pre-fingerprint format: no way to check the partition
    ([{}, '{"x.py": 1}'], "is not a shard timings file"),
], ids=["none", "absent", "twice", "beyond", "unnumbered", "shape", "seconds", "missing", "plain"])
def test_merge_is_fail_closed(tmp_path, docs, why, capsys):
    """Each case is refused for its own reason, not for a neighbour's. A dict
    overrides a good shard 1 of 2; a str is the file's text; None, no file."""
    files = []
    for i, doc in enumerate(docs):
        files.append(tmp_path / f"{i}.json")
        if doc is not None:
            _write(tmp_path, f"{i}.json", doc if isinstance(doc, str) else
                   {"shard": 1, "fingerprint": FP, "seconds": {"x.py": 1}, **doc})
    assert pps.main(["merge", *map(str, files)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "::error" in captured.err and why in captured.err, captured.err
