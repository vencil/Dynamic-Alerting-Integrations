"""Pin "the CI Lint job runs this pre-commit hook by name, and a failure fails it".

The Lint job in `.github/workflows/ci.yml` runs hooks BY NAME
(`pre-commit run <id> --all-files`, one per hook — since #5021 PR-4 through
scripts/ops/ci_lint_hooks.py, read back here by expand_lint_runner()). A hook
that is not run there has no CI entry point at all: it runs only where a contributor's local
hook happens to. Its own unit tests stay green either way, because they call
the script's functions and never read the workflow.

Extracted from `tests/dx/test_line_ending_policy.py` (#2539, the
`open-encoding-audit` line) so `subprocess-timeout-audit` (#2643) is pinned by
the same reading instead of a second copy.

⛔ Parses the YAML, never greps: `ci.yml` comments already name hook ids. The
`run:` script is compared per logical line (`_logical_shell_lines` drops
comment lines and joins continuations), and the line must be EXACTLY the
command — so `|| true`, `; true` and similar rc-swallowing tails do not match.
Neither the step nor the job may carry `if:` / `continue-on-error`, the step
must not override `shell:`, no `defaults.run.shell` may replace GitHub's
`bash -e`, and the script must not `set +e`.

⚠️ Shapes this does not measure: calling the line from a shell function or an
`if` block, a `trap`, or an earlier step rewriting `pre-commit` itself. None of
them is an idiomatic way to swallow an rc; they are not modelled.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
LINT_JOB = "lint"

# The shared workflow loader and `run:` line splitter. ⛔ Imported, not
# reimplemented: the splitter already knows that a `#` comment is not continued
# by a trailing backslash, which a second copy would have to relearn.
sys.path.insert(0, str(REPO_ROOT / "tests" / "ops"))
from test_ci_path_filter_coverage import (  # noqa: E402
    _load_workflow,
    _logical_shell_lines,
)


# #5021 PR-4: the Lint job no longer names each hook. One line runs
# scripts/ops/ci_lint_hooks.py, which runs every gated hook the ledger does not
# account for, each as `pre-commit run <id> [--hook-stage manual] --all-files`.
# Readers that ask "does CI run hook X by id" read the workflow through
# expand_lint_runner(), which puts those per-hook lines back where the runner
# line is — so every rule they apply to a by-id line (bare, no `|| true`, the
# manual flag) is applied to what the runner actually executes.
LINT_RUNNER = ["python3", "scripts/ops/ci_lint_hooks.py"]


def lint_runner_lines() -> list[str]:
    """The commands ci_lint_hooks.py runs, as shell lines, from the real files."""
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "ops"))
    import ci_lint_hooks  # noqa: PLC0415

    selected = ci_lint_hooks.select(ci_lint_hooks._yaml(ci_lint_hooks.CONFIG),
                                    ci_lint_hooks._yaml(ci_lint_hooks.LEDGER),
                                    ci_lint_hooks.called_by_id(ci_lint_hooks._workflows()))
    return [" ".join(ci_lint_hooks.command(h, manual)) for h, manual in selected]


def expand_lint_runner(workflows: dict, lines: list[str] | None = None) -> dict:
    """Copies of `workflows` ({name: parsed}) with each step whose `run:` has the
    bare runner line carrying the runner's per-hook lines in its place. Only a
    line that is EXACTLY the runner command is expanded, so `… || true` stays
    unexpanded and its hooks stay uncalled."""
    lines = lint_runner_lines() if lines is None else lines
    out = {}
    for name, wf in workflows.items():
        if not isinstance(wf, dict) or not isinstance(wf.get("jobs"), dict):
            out[name] = wf
            continue
        wf = {**wf, "jobs": dict(wf["jobs"])}
        for job_id, job in wf["jobs"].items():
            if not isinstance(job, dict):
                continue
            steps = []
            for step in job.get("steps") or []:
                run = step.get("run") if isinstance(step, dict) else None
                if isinstance(run, str) and any(
                        ln.split() == LINT_RUNNER for ln in _logical_shell_lines(run)):
                    kept = [ln for ln in run.splitlines() if ln.split() != LINT_RUNNER]
                    step = {**step, "run": "\n".join([*kept, *lines]) + "\n"}
                steps.append(step)
            wf["jobs"][job_id] = {**job, "steps": steps}
        out[name] = wf
    return out


def assert_ci_lint_job_runs_hook(hook_id: str, guards: str) -> None:
    """Fail unless the Lint job runs `pre-commit run <hook_id> --all-files` as a gate.

    `guards` names what the hook enforces; it only goes into the failure
    message ("without it <guards> only run where a local hook happens to").
    """
    workflow = expand_lint_runner({CI_WORKFLOW.name: _load_workflow(CI_WORKFLOW)})[CI_WORKFLOW.name]
    assert LINT_JOB in workflow.get("jobs", {}), (
        f"job {LINT_JOB!r} is gone from {CI_WORKFLOW.name}; if it was renamed, "
        f"update this pin — do not drop it.")
    job = workflow["jobs"][LINT_JOB]
    for key in ("if", "continue-on-error"):
        assert key not in job, (
            f"{CI_WORKFLOW.name}::{LINT_JOB} has job-level `{key}:` — the "
            f"{hook_id} line would no longer be an unconditional gate.")
    for scope in (workflow, job):
        shell = ((scope.get("defaults") or {}).get("run") or {}).get("shell")
        assert shell is None, (
            f"`defaults.run.shell: {shell}` overrides GitHub's `bash -e`; "
            f"a failing {hook_id} line might no longer fail its step.")

    wanted = ["pre-commit", "run", hook_id, "--all-files"]
    hits = []
    for step in job.get("steps") or []:
        lines = _logical_shell_lines(str(step.get("run") or ""))
        if any(line.split() == wanted for line in lines):
            hits.append((step, lines))
    assert hits, (
        f"{CI_WORKFLOW.name}::{LINT_JOB} no longer runs `{' '.join(wanted)}` as "
        f"a bare, uncommented line. That line is the ONLY CI entry point "
        f"for {guards}; without it they only run where a contributor's local "
        f"hook happens to.")
    for step, lines in hits:
        label = step.get("name") or "<unnamed step>"
        for key in ("if", "continue-on-error", "shell"):
            assert key not in step, (
                f"step {label!r} running {hook_id} sets `{key}:` — it can "
                f"be skipped or its failure swallowed.")
        disarmed = [ln for ln in lines
                    if ln.split()[:1] == ["set"]
                    and any(t.startswith("+") and "e" in t
                            for t in ln.split()[1:])]
        assert not disarmed, (
            f"step {label!r} turns off errexit ({disarmed}); a failing "
            f"{hook_id} line would no longer fail the step.")
