"""The commit-message rules have one engine (#4224 A6).

scripts/tools/dx/pr_preflight.py judges the PR title for the CI `commitlint`
job (a required check) and each message for the local commit-msg hook. Node
commitlint used to run in CI, unpinned and with its own defaults; measured
over the last 1000 main commits it and the local engine disagreed on 476.
These tests keep it that way: the required job calls the engine, and no
second engine comes back.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from _workflow_steps import load_workflow

REPO = Path(__file__).resolve().parents[2]
WORKFLOW = REPO / ".github/workflows/commitlint.yaml"
HOOK = REPO / "scripts/hooks/commit-msg"
ENGINE = "scripts/tools/dx/pr_preflight.py"

# Anything that would bring a second engine back.
SECOND_ENGINE = re.compile(r"\b(npx|npm|commitlint-cli|@commitlint/)", re.I)


def engine_violations(workflow_text: str) -> list[str]:
    """What is wrong with the job's shape, as readable findings."""
    steps = yaml.safe_load(workflow_text)["jobs"]["commitlint"]["steps"]
    runs = [s["run"] for s in steps if "run" in s]
    found: list[str] = []
    if not any(ENGINE in r and "--check-pr-title" in r for r in runs):
        found.append(f"no step runs {ENGINE} --check-pr-title")
    for r in runs:
        if SECOND_ENGINE.search(r):
            found.append(f"a step runs a second engine: {r.strip()[:80]}")
    return found


def test_the_required_job_runs_the_one_engine():
    assert engine_violations(WORKFLOW.read_text(encoding="utf-8")) == []


def test_the_required_job_is_not_soft():
    job = load_workflow(WORKFLOW)["jobs"]["commitlint"]
    assert not job.get("continue-on-error")
    assert not any(s.get("continue-on-error") for s in job["steps"])


def test_the_commit_msg_hook_runs_the_same_engine():
    text = HOOK.read_text(encoding="utf-8")
    assert "pr_preflight.py" in text and "--check-commit-msg" in text


@pytest.mark.parametrize("change, expect", [
    # node commitlint back in a step
    (lambda t: t.rstrip("\n") + "\n      - run: npx commitlint --from a --to b\n",
     "second engine"),
    # the required mode dropped
    (lambda t: t.replace("--check-pr-title", "--check-something-else"), "--check-pr-title"),
], ids=["second-engine", "mode-dropped"])
def test_the_reading_can_fail(change, expect):
    text = change(WORKFLOW.read_text(encoding="utf-8"))
    assert any(expect in f for f in engine_violations(text))
