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
  merge           sum the shards' {file: seconds} files into one; fails if
                  a file is unusable or the count is not --expect

Fail-open vs fail-closed
------------------------
Only SCHEDULING is fail-open: no artifact, an expired one, a token without
`actions: read` (a fork's pull request may get none), a gh or network error
or an unusable file all print `{}` with a `::warning::`, and every shard
then splits by the hash — a correct partition, only a less even one. The
plan job runs this ONCE and hands every shard the same file, so the shards
can never disagree on which function splits them.
`merge` is fail-closed: it runs after every shard succeeded and uploaded,
so a missing or broken file there is a broken pipeline, as in the coverage
combine beside it.

Stdlib only, like plan_race_shards.py: the plan job has no install step.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import zipfile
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


def warn(msg: str) -> None:
    workflow_command("warning", msg, title="Python Tests shard plan", file=sys.stderr)


def _run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, timeout=120, check=False)


def _gh_json(runner, path: str):
    cp = runner(["gh", "api", path])
    if cp.returncode != 0:
        err = cp.stderr.decode("utf-8", "replace") if isinstance(cp.stderr, bytes) else str(cp.stderr)
        raise RuntimeError(f"gh api {path} exited {cp.returncode}: {err.strip()[:300]}")
    return json.loads(cp.stdout)


def fetch_timings(repo: str, workflow: str, branch: str,
                  runner=_run) -> tuple[dict[str, float], str | None]:
    """({file: seconds}, source run id) — ({}, None) when nothing is usable.

    Never raises for gh, network or artifact trouble: each is a warning and
    the caller falls back to the hash split.
    """
    try:
        runs = _gh_json(runner, f"repos/{repo}/actions/workflows/{workflow}/runs"
                                f"?branch={branch}&event=push&status=success"
                                f"&per_page={LOOKBACK_RUNS}")
        run_list = [r for r in (runs.get("workflow_runs") or []) if isinstance(r, dict)]
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError, AttributeError) as exc:
        warn(f"could not list earlier runs ({exc}); every shard splits by the nodeid hash")
        return {}, None
    for run in run_list:  # the API lists newest first
        run_id = run.get("id")
        try:
            arts = _gh_json(runner, f"repos/{repo}/actions/runs/{run_id}/artifacts"
                                    f"?name={TIMINGS_ARTIFACT}&per_page=10")
            art_list = [a for a in (arts.get("artifacts") or []) if isinstance(a, dict)]
        except (RuntimeError, ValueError, OSError, subprocess.SubprocessError, AttributeError) as exc:
            warn(f"could not list artifacts of run {run_id} ({exc})")
            continue
        for art in art_list:
            if art.get("name") != TIMINGS_ARTIFACT or art.get("expired"):
                continue
            try:
                cp = runner(["gh", "api", f"repos/{repo}/actions/artifacts/{art.get('id')}/zip"])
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


def merge(paths: list[Path], expect: int) -> dict[str, float]:
    """Sum the shards' timings; ValueError if any is unusable or the count is off."""
    if len(paths) != expect:
        raise ValueError(f"expected {expect} shard timings files, found {len(paths)}")
    total: dict[str, float] = {}
    for p in paths:
        try:
            if p.stat().st_size > MAX_TIMINGS_BYTES:
                raise ValueError(f"{p} exceeds {MAX_TIMINGS_BYTES} bytes")
            doc = validate_timings(json.loads(p.read_text(encoding="utf-8")))
        except OSError as exc:
            raise ValueError(f"cannot read {p}: {exc}") from None
        if doc is None:
            raise ValueError(f"{p} is not a {{file: seconds}} object")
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
    m.add_argument("--expect", type=int, required=True, help="number of shard files")
    m.add_argument("files", nargs="*", type=Path)
    args = ap.parse_args(argv)

    if args.cmd == "fetch-timings":
        timings, run_id = fetch_timings(args.repo, args.workflow, args.branch)
        if run_id is not None:
            print(f"timings for {len(timings)} file(s) from run {run_id}", file=sys.stderr)
        _dump(timings)
        return 0
    try:
        doc = merge(args.files, args.expect)
    except ValueError as exc:
        workflow_command("error", str(exc), title="Python Tests timings", file=sys.stderr)
        return 1
    _dump(doc)
    return 0


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
