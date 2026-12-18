"""The commit-message rules have one engine (#4224 A6).

scripts/tools/dx/pr_preflight.py judges commit messages for the CI
`commitlint` job (a required check), the local commit-msg hook and
preflight's `Commit scope`. Node commitlint used to run in CI, unpinned and
with its own defaults; measured over the last 1000 main commits it and the
local engine disagreed on 476. These tests keep it that way: the required
job calls the engine's three modes, and no second engine comes back.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from _workflow_steps import load_workflow

REPO = Path(__file__).resolve().parents[2]
WORKFLOW = REPO / ".github/workflows/commitlint.yaml"
# Re-checks what landed on main (merges can rewrite the message): same
# engine, over the pushed range.
LANDED = REPO / ".github/workflows/main-commit-message.yaml"
LANDED_MODES = ("--check-commit-range", "--check-pass2-trailer-strict")
HOOK = REPO / "scripts/hooks/commit-msg"
ENGINE = "scripts/tools/dx/pr_preflight.py"

# The modes the required job must run, each against the engine.
REQUIRED_MODES = ("--check-pr-title", "--check-commit-range",
                  "--check-pass2-trailer-strict")

# Anything that would bring a second engine back.
SECOND_ENGINE = re.compile(r"\b(npx|npm|commitlint-cli|@commitlint/)", re.I)


def _job_runs(text: str, job: str = "commitlint") -> list[str]:
    doc = yaml.safe_load(text)
    steps = doc["jobs"][job]["steps"]
    return [s["run"] for s in steps if "run" in s]


def engine_violations(workflow_text: str, job: str = "commitlint",
                      modes: tuple = REQUIRED_MODES) -> list[str]:
    """What is wrong with a job's shape, as readable findings."""
    runs = _job_runs(workflow_text, job)
    found: list[str] = []
    for mode in modes:
        if not any(ENGINE in r and mode in r for r in runs):
            found.append(f"no step runs {ENGINE} {mode}")
    for r in runs:
        if SECOND_ENGINE.search(r):
            found.append(f"a step runs a second engine: {r.strip()[:80]}")
    return found


def test_the_required_job_runs_the_one_engine():
    assert engine_violations(WORKFLOW.read_text(encoding="utf-8")) == []


def test_the_landed_message_check_runs_the_same_engine():
    text = LANDED.read_text(encoding="utf-8")
    assert engine_violations(text, job="check", modes=LANDED_MODES) == []
    doc = yaml.safe_load(text)
    assert not any(s.get("continue-on-error") for s in doc["jobs"]["check"]["steps"])


@pytest.mark.parametrize("path", [WORKFLOW, LANDED], ids=["commitlint", "landed"])
def test_who_may_omit_pass2_is_decided_by_the_engine(path):
    """The Renovate exemption is PASS2_EXEMPT_HEAD_PREFIXES in the engine; a
    workflow hands it the head ref and does not restate the prefix."""
    text = path.read_text(encoding="utf-8")
    assert "renovate/" not in text
    job = "commitlint" if path == WORKFLOW else "check"
    assert any("--check-pass2-trailer-strict" in r and "--head-ref" in r
               for r in _job_runs(text, job))


def test_the_commit_msg_hook_runs_the_same_engine():
    text = HOOK.read_text(encoding="utf-8")
    assert "pr_preflight.py" in text and "--check-commit-msg" in text


def test_the_pass2_check_is_not_soft():
    """Blocking since #4224 A6: no continue-on-error anywhere in the job."""
    doc = load_workflow(WORKFLOW)
    job = doc["jobs"]["commitlint"]
    assert not job.get("continue-on-error")
    assert not any(s.get("continue-on-error") for s in job["steps"])


@pytest.mark.parametrize("bad, expect", [
    # node commitlint back in a step
    ("      - run: npx commitlint --from a --to b\n", "second engine"),
    # a required mode dropped
    (None, "--check-commit-range"),
])
def test_the_reading_can_fail(bad, expect):
    text = WORKFLOW.read_text(encoding="utf-8")
    if bad is None:
        text = text.replace("--check-commit-range", "--check-something-else")
    else:
        text = text.rstrip("\n") + "\n" + bad
    assert any(expect in f for f in engine_violations(text))
