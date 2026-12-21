#!/usr/bin/env python3
"""check_scheduled_failure_report.py — a scheduled workflow that fails says so.

A workflow with a `schedule:` trigger runs with nobody watching: its red run
is seen only by someone who goes looking (#5052 PR-3). Every such workflow
under .github/workflows/ must therefore either

  * report its failure through .github/actions/report-scheduled-failure, from
    a job of this shape:
      - a step `uses: ./.github/actions/report-scheduled-failure`;
      - `if:` that names `github.event_name == 'schedule'` and a failure
        (`failure()` or a `needs.<job>.result == 'failure'`) — a dispatch is
        watched live, and a green run files nothing;
      - `needs` that reaches every other job of the workflow, directly or
        through another job's `needs`, except a job marked
        `continue-on-error: true` (its red does not fail the run, by design);
      - `issues: write` in its own `permissions:`, while the workflow-level
        `permissions:` grants no `issues: write` (only the reporting job
        holds it);
  * or be excused by a whole-file entry in lint-exemptions.toml
    (`lint = "scheduled-failure-report"`, the workflow's path, a reason) —
    for a workflow whose red is already reported by its own issue writer, or
    that has nothing to report.

Both directions are held: an entry for a workflow that reports through the
action is stale (rc 1), and check_lint_exemptions.py refuses an entry whose
path is not a tracked workflow with a `schedule:` trigger
(in_exemption_scope).

Exit: 0 ok / 1 (--ci) a finding or a stale entry / 2 a workflow or
lint-exemptions.toml that cannot be read.

Usage:
    python3 scripts/tools/lint/check_scheduled_failure_report.py [--ci]
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import (EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION,  # noqa: E402
                            ToolArgumentParser)
from _lint_exemptions import ExemptionFileError, LintExemptions, stale_message  # noqa: E402
from _lib_yaml_strict import strict_safe_load  # noqa: E402  (#4111: duplicate keys refused)

import yaml  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
WORKFLOWS_REL = ".github/workflows"
ACTION = "./.github/actions/report-scheduled-failure"
LINT = "scheduled-failure-report"

# The one condition a reporting job may carry. A fixed string, not a pattern:
# a pattern that only looks for `failure()` also accepts `!failure()`,
# `... && false`, or `needs.a.result == 'failure'` on a job that needs a and b
# (b red, nothing filed) — each of which reads as covered and reports nothing.
REPORT_IF = "failure() && github.event_name == 'schedule'"


class WorkflowError(Exception):
    """A workflow file that cannot be read as a workflow."""


def load_workflow(path: Path) -> dict:
    try:
        doc = strict_safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as err:
        raise WorkflowError(f"{path.name}: cannot read ({err})") from err
    if not isinstance(doc, dict):
        raise WorkflowError(f"{path.name}: not a mapping")
    return doc


def triggers(doc: dict) -> dict:
    """The `on:` block as a mapping (PyYAML reads the bare key `on` as True)."""
    on = doc.get("on", doc.get(True))
    if isinstance(on, str):
        return {on: None}
    if isinstance(on, list):
        return {str(t): None for t in on}
    return on if isinstance(on, dict) else {}


def is_scheduled(doc: dict) -> bool:
    return "schedule" in triggers(doc)


def in_exemption_scope(rel: str) -> bool:
    """A lint-exemptions.toml path this lint can report: a workflow with `schedule:`."""
    parent, _, name = rel.rpartition("/")
    if parent != WORKFLOWS_REL or not name.endswith((".yml", ".yaml")):
        return False
    try:
        return is_scheduled(load_workflow(REPO_ROOT / rel))
    except WorkflowError:
        return False


def _needs(job: dict) -> list[str]:
    needs = job.get("needs") or []
    return [needs] if isinstance(needs, str) else [str(n) for n in needs]


def _reaches(jobs: dict, start: str) -> set[str]:
    """Every job `start` waits on, directly or through another job's needs."""
    seen: set[str] = set()
    todo = list(_needs(jobs.get(start) or {}))
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        todo.extend(_needs(jobs.get(name) or {}))
    return seen


def _grants_issues_write(perms) -> bool:
    if perms in ("write-all",):
        return True
    return isinstance(perms, dict) and perms.get("issues") == "write"


def _uses_action(job: dict) -> bool:
    return any(isinstance(s, dict) and s.get("uses") == ACTION for s in job.get("steps") or [])


def job_problems(doc: dict, name: str) -> list[str]:
    """What is wrong with reporting job `name` (empty: it has the shape)."""
    jobs = doc.get("jobs") or {}
    job = jobs[name]
    out = []
    cond = " ".join(str(job.get("if", "")).split())
    if cond.startswith("${{") and cond.endswith("}}"):
        cond = cond[3:-2].strip()
    if cond != REPORT_IF:
        out.append(f"job {name}: `if:` must be exactly {REPORT_IF!r}, not {cond!r}")
    gated = [s.get("name") or ACTION for s in job.get("steps") or []
             if isinstance(s, dict) and s.get("uses") == ACTION and "if" in s]
    if gated:
        out.append(f"job {name}: the reporter step must not carry its own `if:` "
                   f"({', '.join(gated)}); the job's condition is the one gate")
    watched = {j for j, body in jobs.items()
               if j != name and not _uses_action(body or {})
               and (body or {}).get("continue-on-error") is not True}
    missing = sorted(watched - _reaches(jobs, name))
    if missing:
        out.append(f"job {name}: `needs` does not reach {', '.join(missing)} — a red there "
                   f"would go unreported")
    if not _grants_issues_write(job.get("permissions")):
        out.append(f"job {name}: its own `permissions:` must grant `issues: write`")
    return out


def check_workflow(doc: dict, wf_name: str) -> tuple[bool, list[str]]:
    """(reports through the action, findings) for one scheduled workflow."""
    jobs = doc.get("jobs") or {}
    reporters = [n for n, body in jobs.items() if isinstance(body, dict) and _uses_action(body)]
    if not reporters:
        return False, [f"{wf_name}: has a `schedule:` trigger but no job uses {ACTION} "
                       f"(add one, or excuse it in lint-exemptions.toml with "
                       f"lint = \"{LINT}\" and a reason)"]
    found = []
    for name in reporters:
        found += [f"{wf_name}: {p}" for p in job_problems(doc, name)]
    if _grants_issues_write(doc.get("permissions")):
        found.append(f"{wf_name}: the workflow-level `permissions:` grants `issues: write`; "
                     f"only the reporting job may hold it")
    return True, found


def scan(root: Path, exemptions: LintExemptions) -> tuple[list[str], list[str], int]:
    """(findings, scheduled workflow paths, workflows reporting through the action)."""
    findings: list[str] = []
    scheduled: list[str] = []
    reporting = 0
    for path in sorted((root / WORKFLOWS_REL).glob("*.y*ml")):
        rel = f"{WORKFLOWS_REL}/{path.name}"
        doc = load_workflow(path)
        if not is_scheduled(doc):
            continue
        scheduled.append(rel)
        reports, found = check_workflow(doc, path.name)
        reporting += reports
        if not reports and exemptions.exempt(rel):
            continue
        findings += found
    return findings, scheduled, reporting


def main():
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description="Every workflow with a schedule: trigger reports its failure "
                    "through .github/actions/report-scheduled-failure, or is excused "
                    "in lint-exemptions.toml.")
    parser.add_argument("--ci", action="store_true", help="exit 1 on a finding")
    args = parser.parse_args()

    try:
        exemptions = LintExemptions("scheduled-failure-report", scope="full",
                                    whole_file=True, root=REPO_ROOT)
        findings, scheduled, reporting = scan(REPO_ROOT, exemptions)
    except (ExemptionFileError, WorkflowError) as err:
        print(f"ERROR: {err}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)
    stale = exemptions.unmatched(scheduled)

    status = EXIT_VIOLATION if args.ci and (findings or stale) else EXIT_OK
    for line in findings:
        print(f"  ✗ {line}")
    if stale:
        print(stale_message(stale))
    if not (findings or stale):
        print(f"✓ {len(scheduled)} scheduled workflows: {reporting} report through "
              f"{ACTION}, {len(exemptions.used)} excused in lint-exemptions.toml")
    sys.exit(status)


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
