#!/usr/bin/env python3
"""plan_pytest_shards.py — per-file timings for CI's sharded pytest leg (#5052).

ci.yml splits the required Python leg over N jobs (`--shard=K/N`,
tests/_shard.py). Splitting by a hash of the nodeid evens out the shards'
test COUNT, not their wall time; with the previous main run's per-file
seconds the split can put the heavy files apart (longest first). This
script moves those seconds between runs; the split itself lives in
tests/_shard.py, which the shards import through tests/conftest.py.

Subcommands (both print JSON on stdout, warnings on stderr)
-----------------------------------------------------------
  fetch-timings   the `pytest-timings` artifact of the newest successful
                  push run of this workflow on main, as {file: seconds};
                  `{}` when there is none — fail-open, see below
  merge           check that the N shards split by the same timings and the
                  same untimed files (their fingerprints agree), then sum their
                  seconds into one {file: seconds}; fails if a file is
                  unusable, a fingerprint differs, or the files are not
                  shards 1..N, each once (every file names its K and N)

Fail-open vs fail-closed
------------------------
Only SCHEDULING is fail-open: no artifact, an expired one, a token without
`actions: read` (a fork's pull request may get none), a gh or network error
or an unusable file all print `{}` with a `::warning::`, and every shard
then splits by the hash — a correct partition, only a less even one. The
plan job runs this ONCE and hands every shard the same file, so the shards
can never disagree on which function splits them.
`fetch-timings` also has a total deadline (FETCH_BUDGET_S): past it, the
remaining calls are not made and the answer is `{}` — a slow API must not
run the plan job into its timeout, which would skip every shard.
`merge` is fail-closed: it runs after every shard succeeded and uploaded,
so a missing or broken file there is a broken pipeline, as in the coverage
combine beside it. It is also where "every shard computed the same
partition" is verified rather than assumed: each shard's file carries the
sha256 of the timings it split by and of the collected files those do not
name (tests/conftest.py), and shards that disagree may have run a test twice or
not at all while each was green.

Stdlib only, like plan_race_shards.py: the plan job has no install step.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import time
import zipfile
from collections import Counter
from pathlib import Path

sys.path.append(os.path.join(os.path.dirname(os.path.realpath(__file__)), os.pardir, "tools"))
from _lib_compat import workflow_command  # noqa: E402

# The split and the validator the shards apply are tests/_shard.py's; the
# timings this script hands them are judged by the same function.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
from _shard import MAX_TIMINGS_BYTES, validate_timings  # noqa: E402

TIMINGS_ARTIFACT = "pytest-timings"
TIMINGS_FILE = "pytest-timings.json"
# How many earlier successful runs to look through for an unexpired artifact.
LOOKBACK_RUNS = 10
# Total wall-clock budget of fetch-timings, and the cap on any one gh call.
# Well inside the plan job's timeout-minutes (ci.yml): up to 2 + LOOKBACK_RUNS*2
# calls at 120 s each would not be.
FETCH_BUDGET_S = 300
CALL_TIMEOUT_S = 120


class _OutOfTime(Exception):
    pass


def warn(msg: str) -> None:
    workflow_command("warning", msg, title="Python Tests shard plan", file=sys.stderr)


def _run(args: list[str], timeout: float = CALL_TIMEOUT_S) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, timeout=timeout, check=False)


def _call(runner, args: list[str], deadline: float, clock):
    left = deadline - clock()
    if left <= 0:
        raise _OutOfTime
    return runner(args, timeout=min(CALL_TIMEOUT_S, left))


def _gh_json(runner, path: str, deadline: float, clock):
    cp = _call(runner, ["gh", "api", path], deadline, clock)
    if cp.returncode != 0:
        err = cp.stderr.decode("utf-8", "replace") if isinstance(cp.stderr, bytes) else str(cp.stderr)
        raise RuntimeError(f"gh api {path} exited {cp.returncode}: {err.strip()[:300]}")
    return json.loads(cp.stdout)


def fetch_timings(repo: str, workflow: str, branch: str, runner=_run,
                  budget_s: float = FETCH_BUDGET_S,
                  clock=time.monotonic) -> tuple[dict[str, float], str | None]:
    """({file: seconds}, source run id) — ({}, None) when nothing is usable.

    Never raises for gh, network or artifact trouble: each is a warning and
    the caller falls back to the hash split. Past *budget_s* no further call
    is made.
    """
    deadline = clock() + budget_s
    try:
        return _fetch(repo, workflow, branch, runner, deadline, clock)
    except _OutOfTime:
        warn(f"fetch-timings ran out of its {budget_s:g} s budget; "
             "every shard splits by the nodeid hash")
        return {}, None


def _fetch(repo, workflow, branch, runner, deadline, clock):
    try:
        runs = _gh_json(runner, f"repos/{repo}/actions/workflows/{workflow}/runs"
                                f"?branch={branch}&event=push&status=success"
                                f"&per_page={LOOKBACK_RUNS}", deadline, clock)
        run_list = [r for r in (runs.get("workflow_runs") or []) if isinstance(r, dict)]
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError, AttributeError) as exc:
        warn(f"could not list earlier runs ({exc}); every shard splits by the nodeid hash")
        return {}, None
    for run in run_list:  # the API lists newest first
        run_id = run.get("id")
        try:
            arts = _gh_json(runner, f"repos/{repo}/actions/runs/{run_id}/artifacts"
                                    f"?name={TIMINGS_ARTIFACT}&per_page=10", deadline, clock)
            art_list = [a for a in (arts.get("artifacts") or []) if isinstance(a, dict)]
        except (RuntimeError, ValueError, OSError, subprocess.SubprocessError, AttributeError) as exc:
            warn(f"could not list artifacts of run {run_id} ({exc})")
            continue
        for art in art_list:
            if art.get("name") != TIMINGS_ARTIFACT or art.get("expired"):
                continue
            try:
                cp = _call(runner, ["gh", "api", f"repos/{repo}/actions/artifacts/{art.get('id')}/zip"],
                           deadline, clock)
                if cp.returncode != 0:
                    raise RuntimeError(f"download exited {cp.returncode}")
                with zipfile.ZipFile(io.BytesIO(cp.stdout)) as zf:
                    info = zf.getinfo(TIMINGS_FILE)
                    if info.file_size > MAX_TIMINGS_BYTES:
                        raise RuntimeError(f"{TIMINGS_FILE} is {info.file_size} bytes")
                    timings = validate_timings(json.loads(zf.read(TIMINGS_FILE)))
                if timings is None:
                    raise RuntimeError("not a {file: seconds} object")
            except (RuntimeError, ValueError, KeyError, OSError, TypeError,
                    zipfile.BadZipFile, subprocess.SubprocessError) as exc:
                warn(f"timings artifact of run {run_id} unusable ({exc})")
                continue
            return timings, str(run_id)
    warn(f"no unexpired {TIMINGS_ARTIFACT} artifact in the last {len(run_list)} "
         f"successful push run(s) on {branch}; every shard splits by the nodeid hash")
    return {}, None


def _read_shard(p: Path) -> tuple[int, dict, dict[str, float]]:
    """(K, fingerprint, seconds) of one shard's --shard-timings-out file."""
    try:
        if p.stat().st_size > MAX_TIMINGS_BYTES:
            raise ValueError(f"{p} exceeds {MAX_TIMINGS_BYTES} bytes")
        doc = json.loads(p.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"cannot read {p}: {exc.strerror or exc}") from None
    except ValueError as exc:
        raise ValueError(f"{p} is not JSON: {exc}") from None
    if not isinstance(doc, dict) or set(doc) != {"shard", "fingerprint", "seconds"}:
        raise ValueError(f"{p} is not a shard timings file ({{shard, fingerprint, seconds}})")
    seconds = validate_timings(doc["seconds"])
    if seconds is None:
        raise ValueError(f"{p}: `seconds` is not a {{file: seconds}} object")
    fp = doc["fingerprint"]
    if not isinstance(fp, dict) or not fp or "inconsistent" in fp:
        raise ValueError(f"{p}: no single fingerprint (its xdist workers disagreed, "
                         f"or it ran without --shard): {fp!r}")
    if type(doc["shard"]) is not int or type(fp.get("shards")) is not int:
        raise ValueError(f"{p} does not say which shard of how many it is")
    return doc["shard"], fp, seconds


def merge(paths: list[Path]) -> dict[str, float]:
    """Sum the shards' seconds; ValueError if any file is unusable, they are
    not shards 1..N, or the shards did not split by the same timings
    and untimed files (the message names the odd ones out)."""
    if not paths:
        raise ValueError("no shard timings files")
    read = [(p, *_read_shard(p)) for p in paths]
    keys = [json.dumps(fp, sort_keys=True) for _, _, fp, _ in read]
    if len(set(keys)) != 1:
        common, _ = Counter(keys).most_common(1)[0]
        odd = ", ".join(f"{p} {fp}" for (p, _, fp, _), k in zip(read, keys) if k != common)
        raise ValueError(
            "the shards did not split by the same timings and untimed files, so "
            "some tests may have run twice or nowhere while every shard was green; "
            f"most shards had {common}; different: {odd}")
    n, present = read[0][2]["shards"], sorted(k for _, k, _, _ in read)
    if present != list(range(1, n + 1)):
        raise ValueError(f"expected shards 1..{n}, each once, found {present}")
    total: dict[str, float] = {}
    for _, _, _, doc in read:
        for f, s in doc.items():
            total[f] = total.get(f, 0.0) + s
    return {f: round(s, 3) for f, s in sorted(total.items())}


def _dump(doc: dict) -> None:
    print(json.dumps(doc, indent=1, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch-timings", help="newest main timings artifact, or {}")
    f.add_argument("--repo", required=True)
    f.add_argument("--workflow", required=True, help="workflow file name, e.g. ci.yml")
    f.add_argument("--branch", default="main")
    m = sub.add_parser("merge", help="sum the shards' timings files")
    m.add_argument("files", nargs="*", type=Path)
    args = ap.parse_args(argv)

    if args.cmd == "fetch-timings":
        timings, run_id = fetch_timings(args.repo, args.workflow, args.branch)
        if run_id is not None:
            print(f"timings for {len(timings)} file(s) from run {run_id}", file=sys.stderr)
        _dump(timings)
        return 0
    try:
        doc = merge(args.files)
    except ValueError as exc:
        workflow_command("error", str(exc), title="Python Tests timings", file=sys.stderr)
        return 1
    _dump(doc)
    return 0


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
