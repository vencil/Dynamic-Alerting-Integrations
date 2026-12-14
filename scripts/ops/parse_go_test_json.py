#!/usr/bin/env python3
"""parse_go_test_json.py — turn one module's `go test -json` stream into a fragment.

Why this exists
===============
`.github/workflows/nightly-race.yaml` used to file an issue whose body said only
"go test -race -count=10 failed for <module>" plus a run URL. It never named the
failing test, so four consecutive nights of the SAME deterministic failure looked
like four unrelated reports (#1213 / #1230 / #1258 / #1263) and nobody noticed.
This script extracts the evidence the body needs, once, in a structured form the
report job can dedup and compare against.

Why Python rather than Go
-------------------------
This parser is the ONLY thing standing between a red nightly and a silent one, so
it has to be tested. Python puts its unit tests in `tests/ops/`, which the existing
"Python Tests" required check already runs, on every PR. A Go parser would force
`setup-go` onto the report job purely to parse JSON. Stdlib only — no install step.

Contract notes measured against a real Go 1.26 run, not assumed
---------------------------------------------------------------
* `-count=10` emits the SAME failing test name once per repetition (measured: 10
  `fail` events for one test). The dedup here is load-bearing, not cosmetic.
* `cmd/go` feeds the test binary's stdout AND stderr through test2json, so the
  race detector's `WARNING: DATA RACE` banner arrives as an `{"Action":"output"}`
  event attributed to the triggering test. Measured: attributed correctly.
* A build failure emits `{"Action":"build-output"}` + `{"Action":"build-fail"}`
  (ImportPath, no Package) and a package-level `{"Action":"fail","FailedBuild":...}`
  with NO `Test` field at all. So a non-zero exit with an EMPTY failing-test list
  is a real, expected state — it must not read as "clean".
* Non-JSON lines do occur (toolchain download notices, stray preamble). They are
  counted, never fatal.
* A `-timeout` expiry (measured on the nightly that read as "test-isolation" in
  #2977, Go 1.26.8) emits NO per-test `fail` event at all. The test binary
  panics, and each line of the panic arrives as an `output` event — attributed
  to whichever test test2json saw last, so `Test` is present but meaningless:
      panic: test timed out after 30m0s
      \trunning tests:
      \t\tTestFoo/sub (11s)
      <blank line, then goroutine dumps>
  followed by the package-level `{"Action":"fail"}` (no `Test`). Without
  reading those lines the run reduces to "exit 1, nothing attributable", and
  the report used to guess a cause for it (#3177).
* Every repetition of a top-level test ends in its own `pass` or `fail` event
  (`Test` without a `/`). Counting them per name is what lets the report tell
  "failed in every repetition" (a plain failure: a regression or a missing
  binary) from "failed in k of n" (isolation-shaped). Without the counts every
  non-race failure got isolation vocabulary, and #3343 — a test that failed all
  ten repetitions because a binary was missing — was titled "repeat-run
  failure". Subtests are not counted: their parent's verdict already covers
  them, and the report keys test incidents by the top-level name.

Fail-closed direction
---------------------
Every ambiguity resolves toward "worse". A missing/unreadable raw file, an
unparseable stream, or a non-zero `go test` exit that yielded no attributable
cause all set `unattributed_failure`, which the report job treats exactly like a
named failure. The one thing this parser must never do is emit a clean fragment
for a run that actually failed.

Usage:
  parse_go_test_json.py --module NAME --input raw.jsonl --output frag-NAME.json \\
      --go-exit-code N [--run-url URL] [--workdir DIR] [--packages "./..."]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from pathlib import Path

# #3579: the run() exit (_lib_exitcodes, with _lib_compat) lives in scripts/tools/.
# Appended, so a copy beside this file (one directory holding all three) wins.
sys.path.append(os.path.join(os.path.dirname(os.path.realpath(__file__)), os.pardir, "tools"))
# #3981 (owner 2026-11-28): the fragment is an artifact — file_race_report
# loads it whole — so it is written by atomic replace. Standard library only.
from _lib_output import ensure_dir, exit_on_output_write_error, write_repo_artifact  # noqa: E402

# Precise race-detector banners. Deliberately NOT a bare "DATA RACE" substring:
# a test that merely PRINTS those words would flip the issue title to "DATA RACE",
# and mislabeling a deterministic failure as a race is the exact defect this
# rework exists to fix (#932 triage: "只在偵測到真 DATA RACE 時才標 race").
RACE_MARKERS = (
    "WARNING: DATA RACE",
    "race detected during execution of test",
)
RACE_SUMMARY_RE = re.compile(r"found \d+ data race")

# `testing` panics with exactly this line on a -timeout expiry. Anchored to the
# whole line (not a substring) for the same reason as RACE_MARKERS: a test that
# logs prose mentioning a timeout must not become a "package timeout" verdict.
# t.Log output is indented, so it cannot match a line-start anchor.
TIMEOUT_PANIC_RE = re.compile(r"^panic: test timed out after (\S+)\s*$")
RUNNING_TESTS_HEADER = "running tests:"
# One entry of the `running tests:` block: two tabs, the name, " (<elapsed>)".
# Go rewrites spaces in test names to underscores, so the LAST " (" is the
# separator even for names that contain parentheses.
RUNNING_TEST_RE = re.compile(r"^\t\t(\S.*) \([^()]*\)\s*$")

# The workflow's `go test -timeout` in seconds — a per-package-BINARY budget.
# Defined once, here, because this parser and plan_race_shards.py both need it
# and the planner already imports from this module (the reverse import would be
# circular). plan_race_shards re-exports it; tests/ops/test_plan_race_shards.py
# pins it to the `-timeout=` in nightly-race.yaml.
GO_TEST_TIMEOUT_S = 30 * 60
# A package whose package-level `Elapsed` exceeds this fraction of the -timeout
# is reported in `slow_packages` (#3541 PR-B). A package is one test binary, so
# sharding cannot split it; past this line it is closer to the next `timeout`
# incident than to being comfortably inside its budget. Warning-level only:
# it never makes the fragment `failed`.
SLOW_PACKAGE_RATIO = 0.5
# How many entries of a slow package's `heaviest_tests` ranking the fragment
# carries. The issue body renders them as a table; the rest are noise.
HEAVIEST_TESTS_MAX = 10


def leaf_cost_ranking(test_elapsed: dict[str, float],
                      limit: int = HEAVIEST_TESTS_MAX) -> list[dict]:
    """Rank one package's top-level tests by the summed Elapsed of their LEAVES.

    `test_elapsed` maps every test name of ONE package (top-level and subtests,
    `Parent/child/...`) to its Elapsed summed over all pass/fail events, i.e.
    over every `-count` repetition. A name is a leaf when no other name in the
    package has it as a `name + "/"` prefix; a top-level test without subtests
    is its own leaf. Each leaf's cost is credited to its top-level name.

    Why leaves and not the top-level event (#4384): a top-level test's Elapsed
    does NOT include its `t.Parallel()` subtests — they are released only after
    the parent function returns, so the parent's event closes first. Measured on
    cmd/da-guard: two tests whose cost lived in parallel subtests were 69% of
    the package but invisible in a top-level ranking. Summing only leaves also
    keeps a nested subtest from being counted once at every level.

    Under parallel execution a leaf's Elapsed is WALL-CLOCK, contention
    included, not CPU time: this is a ranking signal for "where to look first",
    and the sums of different tests may add up to more than the package's own
    Elapsed.
    """
    parents: set[str] = set()
    for name in test_elapsed:
        parts = name.split("/")
        for i in range(1, len(parts)):
            parents.add("/".join(parts[:i]))
    cost: dict[str, float] = {}
    for name, e in test_elapsed.items():
        if name in parents:
            continue
        root = name.split("/", 1)[0]
        cost[root] = cost.get(root, 0.0) + e
    ranked = sorted(cost.items(), key=lambda kv: (-kv[1], kv[0]))[:max(0, limit)]
    return [{"test": n, "cost_s": round(c, 1)} for n, c in ranked]


def package_verdict(ev: dict) -> tuple[str, float | None] | None:
    """(action, Elapsed seconds) of a PACKAGE-level pass/fail event, else None.

    The single definition of "a package's elapsed time" in a `go test -json`
    stream: plan_race_shards.stream_timings (tomorrow's shard plan) and
    `slow_packages` below both read it through here, so the timings artifact and
    the slow-package incident cannot disagree about a package. Elapsed is None
    when absent or not a finite non-negative number.
    """
    action = ev.get("Action")
    if action not in ("pass", "fail") or ev.get("Test") or not isinstance(ev.get("Package"), str):
        return None
    e = ev.get("Elapsed")
    if isinstance(e, (int, float)) and not isinstance(e, bool) and math.isfinite(e) and e >= 0:
        return action, float(e)
    return action, None


def parse_stream(lines, go_exit_code: int) -> dict:
    """Reduce test2json events to the fields the report job needs.

    `lines` is any iterable of str. Kept separate from file/CLI handling so the
    unit tests exercise the real reduction rather than a re-implementation.
    """
    failed: set[str] = set()
    # Top-level test name -> {"fail": n, "pass": m} across all repetitions.
    test_runs: dict[str, dict[str, int]] = {}
    race_tests: set[str] = set()
    had_data_race = False
    build_failed = False
    fail_events = 0
    non_json_lines = 0
    total_events = 0
    # Per package: the `-timeout` value from the panic line and the tests it
    # listed as running. Keyed by Package because one `go test ./...` stream
    # interleaves many packages, and a name alone does not say where it ran.
    timeout_after: dict[str, str] = {}
    timeout_running: dict[str, set[str]] = {}
    # Packages currently inside their `running tests:` block.
    # A state per package, not one global flag: another package's output may
    # interleave between two lines of the block.
    reading_block: set[str] = set()
    # Packages whose package-level (no `Test`) fail event arrived. A timeout is
    # only REPORTED for these: a panic line from a stream that never reached its
    # package verdict (job killed mid-dump) stays "unattributed", which is the
    # fail-closed direction.
    pkg_failed: set[str] = set()
    # Package -> Elapsed of its package-level pass/fail event (`slow_packages`).
    pkg_elapsed: dict[str, float] = {}
    # Package -> test name (any depth) -> Elapsed summed over its pass/fail
    # events (`slow_packages[].heaviest_tests`). One float per distinct name,
    # not per event: -count=10 adds into the same slot, so memory is bounded by
    # the number of distinct tests, never by the stream length. Collected for
    # every package because which package is slow is only known at its verdict.
    test_elapsed: dict[str, dict[str, float]] = {}

    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except (ValueError, TypeError):
            non_json_lines += 1
            continue
        if not isinstance(ev, dict):
            # Valid JSON that is not an event object (e.g. a bare string).
            non_json_lines += 1
            continue

        total_events += 1
        action = ev.get("Action")

        # `FailedBuild` is present on the package-level fail event of a build
        # break; `build-fail` is the build-scoped event. Either alone is proof.
        if action == "build-fail" or ev.get("FailedBuild"):
            build_failed = True

        verdict = package_verdict(ev)
        if verdict is not None and verdict[1] is not None:
            pkg_elapsed[ev["Package"]] = verdict[1]

        if action in ("pass", "fail"):
            name = ev.get("Test")
            pkg_name = ev.get("Package")
            e = ev.get("Elapsed")
            if (isinstance(name, str) and name.strip() and isinstance(pkg_name, str)
                    and isinstance(e, (int, float)) and not isinstance(e, bool)
                    and math.isfinite(e) and e >= 0):
                slot = test_elapsed.setdefault(pkg_name, {})
                slot[name.strip()] = slot.get(name.strip(), 0.0) + float(e)
            if isinstance(name, str) and name.strip() and "/" not in name.strip():
                counts = test_runs.setdefault(name.strip(), {"fail": 0, "pass": 0})
                counts[action] += 1

        if action == "fail":
            fail_events += 1
            test = ev.get("Test")
            # Test is absent/None on the PACKAGE-level fail event (measured).
            # Guard the type too: a malformed stream must not put a non-string
            # into the sorted list and blow up on comparison.
            if isinstance(test, str) and test.strip():
                failed.add(test.strip())
            elif isinstance(ev.get("Package"), str):
                pkg_failed.add(ev["Package"])

        elif action == "output":
            out = ev.get("Output")
            if not isinstance(out, str):
                continue
            pkg = ev.get("Package") if isinstance(ev.get("Package"), str) else ""
            line_text = out.rstrip("\n")
            tm = TIMEOUT_PANIC_RE.match(line_text)
            if tm:
                timeout_after[pkg] = tm.group(1)
                timeout_running.setdefault(pkg, set())
            elif pkg in timeout_after and line_text.strip() == RUNNING_TESTS_HEADER:
                reading_block.add(pkg)
            elif pkg in reading_block:
                rm = RUNNING_TEST_RE.match(line_text)
                if rm:
                    timeout_running[pkg].add(rm.group(1).strip())
                else:
                    # The block ends at the first line that is not an entry
                    # (measured: a blank line, then goroutine dumps).
                    reading_block.discard(pkg)
            if any(m in out for m in RACE_MARKERS) or RACE_SUMMARY_RE.search(out):
                had_data_race = True
                test = ev.get("Test")
                if isinstance(test, str) and test.strip():
                    race_tests.add(test.strip())

    timeout_pkgs = sorted(p for p in timeout_after if p in pkg_failed)
    timed_out = bool(timeout_pkgs)

    # Strictly over the line. A package that printed the timeout panic is its own
    # `timeout` incident already (its Elapsed is ~the whole budget), so it is
    # never ALSO slow — whether or not its package verdict arrived.
    slow_threshold = GO_TEST_TIMEOUT_S * SLOW_PACKAGE_RATIO
    slow_pkgs = sorted(p for p, e in pkg_elapsed.items()
                       if e > slow_threshold and p not in timeout_after)

    # A failing run we could not attribute to anything is the dangerous case:
    # the old workflow's body was exactly this state and it read as informative.
    unattributed = (bool(go_exit_code) and not failed and not build_failed
                    and not had_data_race and not timed_out)

    return {
        "failed_tests": sorted(failed),
        "timed_out": timed_out,
        # One entry per timed-out package, so the report can say WHERE.
        "timeout_packages": [
            {"package": p, "after": timeout_after[p],
             "running_tests": sorted(timeout_running.get(p, ()))}
            for p in timeout_pkgs
        ],
        # Flat union, durations stripped. Running at the deadline is NOT the
        # same as failing: these are the tests to time, not tests to fix.
        "timeout_running_tests": sorted(
            {t for p in timeout_pkgs for t in timeout_running.get(p, ())}
        ),
        # Packages over SLOW_PACKAGE_RATIO of the -timeout, heaviest first.
        # Warning-level: deliberately NOT part of `failed` below.
        # `heaviest_tests` (#4384): top-level tests ranked by the summed Elapsed
        # of their leaf subtests over every repetition (leaf_cost_ranking).
        "slow_packages": [
            {"package": p, "elapsed_s": round(pkg_elapsed[p], 3),
             "heaviest_tests": leaf_cost_ranking(test_elapsed.get(p, {}))}
            for p in sorted(slow_pkgs, key=lambda p: (-pkg_elapsed[p], p))
        ],
        "slow_package_threshold_s": slow_threshold,
        "go_test_timeout_s": GO_TEST_TIMEOUT_S,
        "race_tests": sorted(race_tests),
        # Per top-level test that FAILED at least once: its fail/pass counts
        # across the repetitions. Tests that only passed are left out so a
        # 900-test package does not bloat every fragment.
        "test_runs": {n: dict(c) for n, c in sorted(test_runs.items()) if c["fail"]},
        "had_data_race": had_data_race,
        "build_failed": build_failed,
        "unattributed_failure": unattributed,
        "go_exit_code": go_exit_code,
        "fail_events": fail_events,
        "non_json_lines": non_json_lines,
        "total_events": total_events,
    }


def build_fragment(
    module: str,
    input_path: Path,
    go_exit_code: int,
    run_url: str,
    workdir: str,
    packages: str,
) -> dict:
    raw_missing = False
    if input_path.is_file():
        # errors="replace": a truncated UTF-8 sequence (killed test binary) must
        # not turn the whole fragment into an exception — that would lose the
        # very run we are trying to report.
        with input_path.open("r", encoding="utf-8", errors="replace") as fh:
            result = parse_stream(fh, go_exit_code)
    else:
        raw_missing = True
        result = parse_stream([], go_exit_code)
        # No stream at all: we cannot prove the run was clean, so say so loudly
        # regardless of the exit code we were handed.
        result["unattributed_failure"] = True

    result.update(
        {
            # Still 1: the timeout fields (#3177), `test_runs` and the
            # `slow_packages` fields (#3541) and `slow_packages[].heaviest_tests`
            # (#4384) are additive,
            # and the only consumer (file_race_report) reads every field with
            # .get(), so a fragment without them reads as "did not time out" —
            # which is what an older parser that could not detect timeouts
            # actually measured. A fragment without `test_runs` makes the report
            # say the repetition count is unknown, never guess one; a slow
            # package without `heaviest_tests` renders without the ranking.
            "schema": 1,
            "module": module,
            "workdir": workdir,
            "packages": packages,
            "run_url": run_url,
            "raw_missing": raw_missing,
        }
    )
    # `failed` is the single field the report job branches on. Derive it here so
    # the definition of "this module is a problem" lives in exactly one place.
    result["failed"] = bool(
        result["failed_tests"]
        or result["had_data_race"]
        or result["build_failed"]
        or result["timed_out"]
        or result["unattributed_failure"]
        or result["go_exit_code"]
    )
    return result


@exit_on_output_write_error
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--module", required=True)
    ap.add_argument("--input", required=True, type=Path)
    ap.add_argument("--output", required=True, type=Path)
    ap.add_argument("--go-exit-code", required=True, type=int)
    ap.add_argument("--run-url", default="")
    ap.add_argument("--workdir", default="")
    ap.add_argument("--packages", default="")
    args = ap.parse_args(argv)

    frag = build_fragment(
        module=args.module,
        input_path=args.input,
        go_exit_code=args.go_exit_code,
        run_url=args.run_url,
        workdir=args.workdir,
        packages=args.packages,
    )
    # A path that cannot be written is rc 2, one line naming --output (the
    # decorator) — the one exception to "always exit 0" below: there is no
    # fragment to report, and file_race_report turns the missing one into a
    # failing module anyway.
    ensure_dir(args.output.parent, flag="--output")
    write_repo_artifact(args.output, json.dumps(frag, indent=2, sort_keys=True) + "\n",
                        flag="--output")

    print(f"[parse_go_test_json] {args.module}: {json.dumps(frag, sort_keys=True)}")
    # Always exit 0: the fragment IS the product. The workflow fails the matrix
    # leg separately off the recorded go exit code, so a parse that "succeeds at
    # reporting a failure" must not itself go red and mask the upload step.
    return 0


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
