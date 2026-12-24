"""check_scheduled_failure_report.py — a scheduled workflow reports its red
through .github/actions/report-scheduled-failure, or is excused in
lint-exemptions.toml (#5052 PR-3).

Each rule is shown to go red on a planted violation; the real tree is shown
green, and an excuse for a workflow that reports is shown stale (the other
direction — an entry for a workflow without `schedule:` — is
check_lint_exemptions.py's, through in_exemption_scope, shown here too).
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
import yaml

import check_scheduled_failure_report as csfr  # noqa: E402
import _lint_exemptions  # noqa: E402

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = _REPO_ROOT / "scripts" / "tools" / "lint" / "check_scheduled_failure_report.py"

_GOOD = """
on:
  schedule:
    - cron: "0 1 * * *"
  workflow_dispatch:
permissions:
  contents: read
jobs:
  build:
    runs-on: ubuntu-24.04
    steps: [{run: "true"}]
  test:
    needs: [build]
    runs-on: ubuntu-24.04
    steps: [{run: "true"}]
  advisory:
    continue-on-error: true
    runs-on: ubuntu-24.04
    steps: [{run: "true"}]
  report-failure:
    needs: [build, test]
    if: github.event_name == 'schedule' && !cancelled() && (contains(needs.*.result, 'failure') || contains(needs.*.result, 'cancelled'))
    runs-on: ubuntu-24.04
    permissions:
      contents: read
      issues: write
    steps:
      - uses: actions/checkout@0000000000000000000000000000000000000000
      - uses: ./.github/actions/report-scheduled-failure
        with: {title-prefix: x, body: y}
"""

_IF = "if: " + csfr.REPORT_IF


def _doc(text: str = _GOOD) -> dict:
    return yaml.safe_load(text)


def _exemptions(*paths: str) -> _lint_exemptions.LintExemptions:
    entries = [_lint_exemptions.Exemption(lint=csfr.LINT, path=p, reason="its own reporter")
               for p in paths]
    return _lint_exemptions.LintExemptions(csfr.LINT, scope="full", whole_file=True,
                                           entries=entries)


def test_the_good_shape_has_no_finding() -> None:
    """The continue-on-error job need not be waited for."""
    assert csfr.check_workflow(_doc(), "x.yaml") == (True, [])


@pytest.mark.parametrize("old, new, says", [
    (_IF, "if: failure()", "`if:` must be exactly"),
    (_IF, "if: github.event_name == 'schedule'",
     "`if:` must be exactly"),
    (_IF, "if: always()", "`if:` must be exactly"),
    # `failure()` is false after a job that hit its own timeout (#5142).
    (_IF, "if: failure() && github.event_name == 'schedule'", "`if:` must be exactly"),
    # Each of these names a failure and the schedule, yet reports nothing
    # (or only for one of the jobs it waits on).
    (_IF,
     "if: \"!failure() && github.event_name == 'schedule'\"", "`if:` must be exactly"),
    (_IF,
     "if: failure() && github.event_name == 'schedule' && false", "`if:` must be exactly"),
    (_IF,
     "if: needs.test.result == 'failure' && github.event_name == 'schedule'",
     "`if:` must be exactly"),
    ("      - uses: ./.github/actions/report-scheduled-failure\n",
     "      - uses: ./.github/actions/report-scheduled-failure\n        if: false\n",
     "must not carry its own `if:`"),
    ("    needs: [build, test]\n    if:", "    needs: [build]\n    if:", "does not name test"),
    # Behind test: its timeout shows in needs.*.result only as test `skipped`.
    ("    needs: [build, test]\n    if:", "    needs: [test]\n    if:", "does not name build"),
    ("      contents: read\n      issues: write\n", "      contents: read\n",
     "must grant `issues: write`"),
    ("permissions:\n  contents: read\njobs:", "permissions:\n  contents: read\n  issues: write\njobs:",
     "workflow-level `permissions:` grants `issues: write`"),
    ("  advisory:\n    continue-on-error: true\n", "  advisory:\n",
     "does not name advisory"),
], ids=["no-schedule-in-if", "no-failure-in-if", "always", "misses-a-timeout", "not-failure", "and-false",
        "one-needs-result", "step-if", "needs-misses-a-job", "needs-through-another",
        "no-issues-write", "workflow-level-issues-write", "a-blocking-job-unreached"])
def test_each_rule_goes_red_on_a_planted_violation(old, new, says) -> None:
    assert _GOOD.count(old) == 1, old
    reports, found = csfr.check_workflow(_doc(_GOOD.replace(old, new)), "x.yaml")
    assert reports and len(found) == 1 and says in found[0], found


def test_the_condition_may_be_wrapped_in_an_expression() -> None:
    text = _GOOD.replace(_IF,
                         "if: ${{ " + csfr.REPORT_IF.replace(" && ", "  &&  ") + " }}")
    assert csfr.check_workflow(_doc(text), "x.yaml") == (True, [])


def test_no_reporting_job_is_a_finding_unless_excused(tmp_path) -> None:
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True)
    plain = _GOOD.split("  report-failure:")[0]
    (wf / "nightly-x.yaml").write_text(plain, encoding="utf-8")
    (wf / "push-only.yaml").write_text("on: push\njobs: {}\n", encoding="utf-8")
    found, scheduled, reporting = csfr.scan(tmp_path, _exemptions())
    assert scheduled == [".github/workflows/nightly-x.yaml"] and reporting == 0
    assert len(found) == 1 and "no job uses ./.github/actions/report-scheduled-failure" in found[0]
    excused = _exemptions(".github/workflows/nightly-x.yaml")
    assert csfr.scan(tmp_path, excused)[0] == []
    assert excused.unmatched(scheduled) == []


def test_an_excuse_for_a_workflow_that_reports_is_stale(tmp_path) -> None:
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "nightly-x.yaml").write_text(_GOOD, encoding="utf-8")
    excused = _exemptions(".github/workflows/nightly-x.yaml")
    found, scheduled, reporting = csfr.scan(tmp_path, excused)
    assert found == [] and reporting == 1
    assert [e.path for e in excused.unmatched(scheduled)] == [".github/workflows/nightly-x.yaml"]


def test_exemption_scope_is_a_tracked_scheduled_workflow() -> None:
    """check_lint_exemptions.py refuses an entry this answers False for: a
    workflow without `schedule:`, a file that is not a workflow, a missing one."""
    assert csfr.in_exemption_scope(".github/workflows/nightly-race.yaml")
    assert not csfr.in_exemption_scope(".github/workflows/main-commit-message.yaml")
    assert not csfr.in_exemption_scope(".github/workflows/no-such-workflow.yaml")
    assert not csfr.in_exemption_scope("scripts/ops/file_failure_issue.py")


def test_the_tree_is_green() -> None:
    proc = subprocess.run([sys.executable, "-X", "utf8", str(_SCRIPT), "--ci"],
                          capture_output=True, text=True, encoding="utf-8", timeout=120,
                          check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
