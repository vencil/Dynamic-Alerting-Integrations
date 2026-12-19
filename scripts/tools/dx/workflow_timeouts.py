#!/usr/bin/env python3
"""workflow_timeouts.py — Compare each CI job's timeout-minutes with how long it really runs.

Purpose
-------
Every job in ``.github/workflows/`` carries a job-level ``timeout-minutes``
(guarded offline by ``tests/ops/test_workflow_job_timeouts.py``). Whether a
given number is still a sensible one is a question about run history, which
lives in the GitHub Actions API and not in the repository. This tool reads
that history on demand and prints, per job, the current cap next to the cap
the formula below would give.

The formula is defined here and nowhere else::

    cap = ceil5(max(2 × p95, p95 + 15))     # minutes

``2 × p95`` scales with long jobs; ``p95 + 15`` is an additive margin for the
jitter that does not scale with the job (a slow ``Set up Go``, a cold runner),
which dominates short jobs. ``ceil5`` rounds up to a multiple of 5.

It reports, it does not write: no file is changed and no snapshot is stored.
A cap above the formula is not flagged — several caps are deliberately coupled
to a budget inside the job (the guard above checks those couplings).

Method
------
For each workflow: the latest ``--limit`` runs that concluded ``success``
(``GET /actions/workflows/{file}/runs?status=success``), and for each run its
jobs (latest attempt). A job's duration is ``completed_at - started_at`` and
only jobs whose own conclusion is ``success`` count (a skipped job takes no
time and would drag the percentile down).

Run-time job names are matched to the YAML job by its ``name:`` (the job id
when there is none), with every ``${{ ... }}`` expression in it standing for
any text — so the legs of a matrix all map to their job. A matrix job's p95 is
that of its WORST leg; ``max`` is the longest single execution of any leg.

p95 is nearest-rank: the ``ceil(0.95 × n)``-th smallest sample.

Flags
-----
- ``TOO_TIGHT``  — the current cap is below the formula, or below the longest
  successful execution seen.
- ``NO_SAMPLES`` — no successful execution was found in the window (a job that
  only runs on dispatch, on a tag, or when an earlier job fails).
- ``REUSABLE``   — a reusable-workflow call (job-level ``uses:``); its timeout
  lives in the called workflow, so it is listed and not judged.

Usage
-----
::

    make workflow-timeouts                       # all workflows, last 30 successful runs
    make workflow-timeouts ARGS="--limit 50"
    python3 scripts/tools/dx/workflow_timeouts.py --workflow ci.yml --strict

Exit codes
----------
- ``0`` — report printed (TOO_TIGHT rows do not fail the run unless ``--strict``)
- ``1`` — ``--strict`` and at least one TOO_TIGHT row
- ``2`` — could not measure: ``gh`` missing or failing, a workflow file that
  cannot be read, or a ``--workflow`` that does not exist

Dependencies: the ``gh`` CLI, authenticated, with network access.
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

import yaml

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_yaml_strict import strict_safe_load  # noqa: E402

_REPO_ROOT = Path(__file__).resolve().parents[3]
WORKFLOW_DIR = _REPO_ROOT / ".github" / "workflows"
DEFAULT_REPO = "vencil/Dynamic-Alerting-Integrations"
DEFAULT_LIMIT = 30
GH_TIMEOUT_S = 90
FETCH_WORKERS = 8

# ⛔ The one definition of the formula. Nothing else in the repository holds it.
CAP_MULTIPLIER = 2
CAP_ADDITIVE_MIN = 15
CAP_ROUND_TO = 5

FLAG_TOO_TIGHT = "TOO_TIGHT"
FLAG_NO_SAMPLES = "NO_SAMPLES"
FLAG_REUSABLE = "REUSABLE"

_EXPR = re.compile(r"\$\{\{.*?\}\}")


class GhError(RuntimeError):
    """``gh`` failed, timed out, or printed something that is not JSON."""


# ─── pure functions ──────────────────────────────────────────────────────


def ceil_to(value: float, step: int = CAP_ROUND_TO) -> int:
    """Round ``value`` up to a multiple of ``step``."""
    return int(math.ceil(round(value, 6) / step) * step)


def formula_cap(p95_min: float) -> int:
    """``ceil5(max(2 × p95, p95 + 15))`` in minutes."""
    return ceil_to(max(CAP_MULTIPLIER * p95_min, p95_min + CAP_ADDITIVE_MIN))


def p95(samples: Iterable[float]) -> Optional[float]:
    """Nearest-rank 95th percentile; ``None`` for no samples."""
    ordered = sorted(samples)
    if not ordered:
        return None
    return ordered[math.ceil(0.95 * len(ordered)) - 1]


def job_name_pattern(job_id: str, job: dict) -> "re.Pattern[str]":
    """The run-time names a YAML job can show up under.

    With ``name:``, every ``${{ ... }}`` in it matches any text. Without one,
    GitHub shows the job id, followed by `` (values)`` for a matrix leg.
    """
    name = job.get("name")
    if isinstance(name, str) and name.strip():
        parts = _EXPR.split(name)
        return re.compile("^" + ".*?".join(re.escape(p) for p in parts) + "$", re.S)
    return re.compile("^" + re.escape(job_id) + r"(?: \(.*\))?$", re.S)


def classify(cap: Optional[int], formula: Optional[int],
             longest: Optional[float]) -> list[str]:
    """Flags for one row; ``formula is None`` means no samples."""
    if formula is None:
        return [FLAG_NO_SAMPLES]
    flags = []
    if cap is None or cap < formula or (longest is not None and cap < longest):
        flags.append(FLAG_TOO_TIGHT)
    return flags


def duration_min(started_at: Optional[str], completed_at: Optional[str]) -> Optional[float]:
    if not started_at or not completed_at:
        return None
    start = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
    end = datetime.fromisoformat(completed_at.replace("Z", "+00:00"))
    secs = (end - start).total_seconds()
    return secs / 60 if secs >= 0 else None


@dataclass
class JobSpec:
    file: str
    job_id: str
    cap: Optional[int]
    pattern: "re.Pattern[str]"
    reusable: bool = False
    legs: dict = field(default_factory=dict)  # run-time name -> [minutes]


@dataclass
class Row:
    file: str
    job_id: str
    cap: Optional[int]
    samples: int
    p95: Optional[float]
    longest: Optional[float]
    formula: Optional[int]
    flags: list


def assign_samples(specs: list, jobs: Iterable[dict]) -> list:
    """Attach each successful run-time job to the first spec whose pattern matches.

    Returns the names that matched no spec (reported, not dropped silently).
    """
    unmatched = []
    for j in jobs:
        if j.get("conclusion") != "success":
            continue
        name = j.get("name") or ""
        minutes = duration_min(j.get("started_at"), j.get("completed_at"))
        if minutes is None:
            continue
        for spec in specs:
            if spec.pattern.match(name):
                spec.legs.setdefault(name, []).append(minutes)
                break
        else:
            unmatched.append(name)
    return unmatched


def summarise(spec: JobSpec) -> Row:
    if spec.reusable:
        return Row(spec.file, spec.job_id, spec.cap, 0, None, None, None, [FLAG_REUSABLE])
    leg_p95 = [p95(v) for v in spec.legs.values() if v]
    samples = sum(len(v) for v in spec.legs.values())
    worst = max(leg_p95) if leg_p95 else None
    longest = max((max(v) for v in spec.legs.values() if v), default=None)
    formula = formula_cap(worst) if worst is not None else None
    return Row(spec.file, spec.job_id, spec.cap, samples, worst, longest, formula,
               classify(spec.cap, formula, longest))


def load_specs(path: Path) -> list:
    doc = strict_safe_load(path.read_text(encoding="utf-8"))
    jobs = (doc or {}).get("jobs") or {}
    specs = []
    for job_id, job in jobs.items():
        job = job or {}
        cap = job.get("timeout-minutes")
        cap = cap if isinstance(cap, int) and not isinstance(cap, bool) else None
        specs.append(JobSpec(path.name, str(job_id), cap,
                             job_name_pattern(str(job_id), job),
                             reusable="uses" in job))
    return specs


def format_rows(rows: list) -> str:
    def num(v):
        return "-" if v is None else (f"{v:.1f}" if isinstance(v, float) else str(v))
    header = ("file", "job", "cap", "n", "p95", "max", "formula", "flags")
    table = [header] + [
        (r.file, r.job_id, num(r.cap), str(r.samples), num(r.p95), num(r.longest),
         num(r.formula), ",".join(r.flags)) for r in rows
    ]
    widths = [max(len(row[i]) for row in table) for i in range(len(header))]
    return "\n".join(
        "  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip()
        for row in table
    )


# ─── gh ─────────────────────────────────────────────────────────────────


def gh_lines(path: str, jq: str) -> list:
    """``gh api --paginate <path> --jq <jq>``, one JSON value per output line."""
    cmd = ["gh", "api", "--paginate", path, "--jq", jq]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=GH_TIMEOUT_S, check=False)
    except FileNotFoundError as exc:
        raise GhError("`gh` CLI not found on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise GhError(f"gh api {path} timed out after {GH_TIMEOUT_S}s") from exc
    if proc.returncode != 0:
        raise GhError(f"gh api {path} failed (rc={proc.returncode}): {proc.stderr.strip()}")
    out = []
    for line in proc.stdout.splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise GhError(f"gh api {path} printed non-JSON: {line[:200]}") from exc
    return out


def successful_run_ids(repo: str, workflow_file: str, limit: int) -> list:
    # No --paginate past the first page: per_page bounds the window.
    path = (f"repos/{repo}/actions/workflows/{workflow_file}/runs"
            f"?status=success&per_page={min(limit, 100)}")
    cmd = ["gh", "api", path, "--jq", ".workflow_runs[].id"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=GH_TIMEOUT_S, check=False)
    except FileNotFoundError as exc:
        raise GhError("`gh` CLI not found on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise GhError(f"gh api {path} timed out after {GH_TIMEOUT_S}s") from exc
    if proc.returncode != 0:
        # A workflow that never ran on the default branch is 404: no samples.
        if "HTTP 404" in proc.stderr:
            return []
        raise GhError(f"gh api {path} failed (rc={proc.returncode}): {proc.stderr.strip()}")
    return [int(x) for x in proc.stdout.split()][:limit]


def run_jobs(repo: str, run_id: int) -> list:
    return gh_lines(
        f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100",
        ".jobs[] | {name, conclusion, started_at, completed_at}",
    )


# ─── main ───────────────────────────────────────────────────────────────


def main(argv: Optional[list] = None) -> int:
    try_utf8_stdout()
    parser = ToolArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT,
                        help=f"successful runs per workflow (default {DEFAULT_LIMIT}, max 100)")
    parser.add_argument("--workflow", action="append", default=[],
                        help="workflow file name under .github/workflows/ (repeatable; default all)")
    parser.add_argument("--repo", default=DEFAULT_REPO, help=f"owner/name (default {DEFAULT_REPO})")
    parser.add_argument("--workflow-dir", type=Path, default=WORKFLOW_DIR,
                        help="directory holding the workflow files")
    parser.add_argument("--strict", action="store_true",
                        help="exit 1 when any row is TOO_TIGHT")
    args = parser.parse_args(argv)
    if not 1 <= args.limit <= 100:
        parser.error("--limit must be 1..100")

    files = sorted(p for p in args.workflow_dir.glob("*.y*ml") if p.is_file())
    if args.workflow:
        by_name = {p.name: p for p in files}
        missing = [w for w in args.workflow if w not in by_name]
        if missing:
            print(f"error: no such workflow under {args.workflow_dir}: {', '.join(missing)}",
                  file=sys.stderr)
            return EXIT_CALLER_ERROR
        files = [by_name[w] for w in args.workflow]
    if not files:
        print(f"error: no workflow files under {args.workflow_dir}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    rows, unmatched = [], []
    try:
        with ThreadPoolExecutor(max_workers=FETCH_WORKERS) as pool:
            for path in files:
                try:
                    specs = load_specs(path)
                except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
                    print(f"error: cannot read {path}: {exc}", file=sys.stderr)
                    return EXIT_CALLER_ERROR
                run_ids = successful_run_ids(args.repo, path.name, args.limit)
                for jobs in pool.map(lambda rid: run_jobs(args.repo, rid), run_ids):
                    unmatched += [f"{path.name}: {n}"
                                  for n in assign_samples([s for s in specs if not s.reusable], jobs)]
                rows += [summarise(s) for s in specs]
    except GhError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    print(format_rows(rows))
    tight = [r for r in rows if FLAG_TOO_TIGHT in r.flags]
    empty = [r for r in rows if FLAG_NO_SAMPLES in r.flags]
    print()
    print(f"formula: cap = ceil{CAP_ROUND_TO}(max({CAP_MULTIPLIER} x p95, "
          f"p95 + {CAP_ADDITIVE_MIN})); window: last {args.limit} successful runs per workflow")
    print(f"jobs: {len(rows)}  {FLAG_TOO_TIGHT}: {len(tight)}  {FLAG_NO_SAMPLES}: {len(empty)}")
    for r in tight:
        print(f"  {FLAG_TOO_TIGHT}: {r.file} {r.job_id} (cap {r.cap if r.cap is not None else 'none'}, "
              f"formula {r.formula}, max {r.longest:.1f})")
    for r in empty:
        print(f"  {FLAG_NO_SAMPLES}: {r.file} {r.job_id}")
    if unmatched:
        print(f"run-time job names matched to no YAML job ({len(unmatched)}; renamed or "
              f"removed since those runs):")
        for n in sorted(set(unmatched)):
            print(f"  {n}")
    if args.strict and tight:
        return EXIT_VIOLATION
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
