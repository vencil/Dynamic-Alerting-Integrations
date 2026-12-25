"""scripts/ops/check_renovate_dashboard.py and the renovate.yaml step that runs it (#5170).

The message sequences are those of real runs of renovate.yaml, named by run id,
as the log file's JSON records.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "ops" / "check_renovate_dashboard.py"
WORKFLOW = REPO / ".github" / "workflows" / "renovate.yaml"

START = "Ensuring Dependency Dashboard"
ENSURE = "ensureIssue(Renovate Dashboard — #902 L3 third-party image digests)"
END = "Repository finished"


def _run(path):
    done = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), str(path)],
                          capture_output=True, text=True, encoding="utf-8", timeout=30)
    return done.returncode, done.stdout + done.stderr


@pytest.fixture
def check(tmp_path):
    def run(*messages):
        log = tmp_path / "log.ndjson"
        log.write_text("".join(
            json.dumps({"name": "renovate", "level": 20, "msg": m, "v": 0},
                       ensure_ascii=False) + "\n" for m in messages), encoding="utf-8")
        return _run(log)
    return run


@pytest.mark.parametrize("outcome", [
    pytest.param([ENSURE, "Issue created"], id="51786326313-created"),
    pytest.param([ENSURE, "Patching issue", "Issue updated"], id="51789978809-updated"),
    pytest.param([ENSURE, "Issue is open and up to date - nothing to do"],
                 id="51788802925-no-write-needed"),
    pytest.param(["No changes to dependency dashboard issue needed"], id="cached-body-is-equal"),
    pytest.param(["DRY-RUN: Would ensure Dependency Dashboard"], id="51785950495-dry-run"),
])
def test_an_up_to_date_dashboard_is_green(check, outcome):
    rc, out = check("Renovate started", START, *outcome, END)
    assert rc == 0, out


def test_the_refused_write_of_a_scheduled_run_is_red(check):
    """50834257206's shape: the PATCH got a 403, Renovate warned and exited 0."""
    rc, out = check("Renovate started", "Config needs migrating", START, ENSURE,
                    "Patching issue", "Could not ensure issue", END)
    assert rc == 1
    assert "Could not ensure issue" in out


@pytest.mark.parametrize("messages", [
    pytest.param(["Renovate started", END], id="never-reached-the-dashboard"),
    pytest.param([START, ENSURE, "Patching issue", END], id="outcome-worded-differently"),
    pytest.param(["Issue updated", START, END], id="another-issue-written-before-it"),
    pytest.param([START, "Issue updated", "Could not ensure issue"], id="any-refused-write"),
])
def test_a_log_that_does_not_prove_it_is_red(check, messages):
    assert check(*messages)[0] == 1


def test_no_log_is_an_error_not_a_pass(tmp_path):
    assert _run(tmp_path / "absent.ndjson")[0] == 2


@pytest.mark.parametrize("content", ["", "\n", " INFO: Renovate started\n", '{"level": 30}\n',
                                     '["msg"]\n'])
def test_a_log_that_is_not_records_is_an_error(tmp_path, content):
    log = tmp_path / "log"
    log.write_text(content, encoding="utf-8")
    assert _run(log)[0] == 2


def test_the_workflow_checks_the_log_renovate_writes():
    job = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["renovate"]
    log = job["env"]["LOG_FILE"]
    # The action's default volume is /tmp:/tmp; nothing else of the container
    # reaches the runner.
    assert log.startswith("/tmp/")
    steps = job["steps"]
    (renovate,) = [i for i, s in enumerate(steps)
                   if s.get("uses", "").startswith("renovatebot/github-action@")]
    assert "docker-volumes" not in steps[renovate]["with"]
    assert "LOG_FILE" in steps[renovate]["with"]["additional-env-list"].split()
    # A second definition here would send the log somewhere the check does not look,
    # or below the level the outcomes are logged at.
    assert not {"LOG_FILE", "LOG_FILE_LEVEL", "LOG_FILE_FORMAT"} & steps[renovate]["env"].keys()
    (check,) = [i for i, s in enumerate(steps) if SCRIPT.name in s.get("run", "")]
    assert check > renovate
    assert steps[check]["run"].strip().endswith(f'{SCRIPT.name} "$LOG_FILE"')
    assert not {"if", "continue-on-error", "env"} & steps[check].keys()
