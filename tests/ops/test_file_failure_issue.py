"""scripts/ops/file_failure_issue.py — the one "open or comment on the failure
issue" for workflows (#5021 PR-4; streak and priority #5052 PR-3), driven
offline through its `gh` runner seam, plus the wiring: the composite action
.github/actions/report-scheduled-failure is the one caller, it fetches every
file the script needs to start, and no workflow files such an issue through an
inline copy.
"""
from __future__ import annotations

import importlib.util
import io
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
ENV = {"GITHUB_REPOSITORY": "o/r", "GITHUB_RUN_ID": "42", "GITHUB_SERVER_URL": "https://github.com",
       "GITHUB_WORKFLOW_REF": "o/r/.github/workflows/nightly-x.yaml@refs/heads/main",
       "GITHUB_REF_NAME": "main"}
ACTION = REPO / ".github" / "actions" / "report-scheduled-failure" / "action.yml"


def _load():
    spec = importlib.util.spec_from_file_location(
        "file_failure_issue", REPO / "scripts" / "ops" / "file_failure_issue.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _runner(open_issues, calls):
    def run(args, stdin):
        calls.append((args, json.loads(stdin) if stdin else None))
        if args[2] == "GET":
            return SimpleNamespace(returncode=0, stdout=json.dumps(open_issues), stderr="")
        return SimpleNamespace(returncode=0, stdout="{}", stderr="")
    return run


def test_opens_one_when_none_is_open():
    mod, calls = _load(), []
    rc = mod.main(["--title-prefix", "Nightly X failed"], env=ENV, stdin=io.StringIO("Triage.\n"),
                  runner=_runner([{"number": 1, "title": "Nightly X failed", "pull_request": {}}], calls))
    assert rc == 0
    (get, _), (post, body) = calls
    assert get[get.index("-f") + 1:] == ["state=open", "-f", "labels=bug,ci", "-f", "per_page=100", "-f", "page=1"]
    assert post[:4] == ["api", "-X", "POST", "repos/o/r/issues"]
    assert body["title"].startswith("Nightly X failed (") and body["labels"] == ["bug", "ci", "P2"]
    assert "Run: https://github.com/o/r/actions/runs/42" in body["body"]
    assert "Auto-opened by [.github/workflows/nightly-x.yaml]" in body["body"]
    assert body["body"].startswith("Triage.")


def test_comments_on_the_open_one():
    mod, calls = _load(), []
    rc = mod.main(["--title-prefix", "Nightly X failed"], env=ENV, stdin=io.StringIO("t\n"),
                  runner=_runner([{"number": 7, "title": "Nightly X failed (2026-12-01)"}], calls))
    assert rc == 0 and len(calls) == 2
    assert calls[1][0][3] == "repos/o/r/issues/7/comments"
    assert calls[1][1]["body"].startswith("Still failing on ")
    assert calls[1][1]["body"].endswith("\n\nt"), "this run's report goes into the comment"


def test_finds_the_open_one_past_the_first_page():
    """A per-commit prefix behind 100 newer open issues is still found: no duplicate."""
    mod, calls = _load(), []
    pages = {"1": [{"number": n, "title": f"other {n}"} for n in range(100, 200)],
             "2": [{"number": 7, "title": "Nightly X failed (2026-12-01)"}]}

    def run(args, stdin):
        calls.append((args, json.loads(stdin) if stdin else None))
        if args[2] == "GET":
            page = next(a for a in args if a.startswith("page=")).split("=", 1)[1]
            return SimpleNamespace(returncode=0, stdout=json.dumps(pages[page]), stderr="")
        return SimpleNamespace(returncode=0, stdout="{}", stderr="")

    assert mod.main(["--title-prefix", "Nightly X failed"], env=ENV, stdin=io.StringIO("t\n"), runner=run) == 0
    gets = [a for a, _ in calls if a[2] == "GET"]
    assert len(gets) == 2 and calls[-1][0][3] == "repos/o/r/issues/7/comments"


def test_missing_environment_or_body_is_exit_2():
    mod = _load()
    assert mod.main(["--title-prefix", "x"], env={}, stdin=io.StringIO("t"), runner=_runner([], [])) == 2
    assert mod.main(["--title-prefix", "x"], env=ENV, stdin=io.StringIO("  \n"), runner=_runner([], [])) == 2


def test_a_refusal_is_exit_2():
    mod = _load()
    refuse = lambda args, stdin: SimpleNamespace(returncode=1, stdout="", stderr="HTTP 403")  # noqa: E731
    assert mod.main(["--title-prefix", "x"], env=ENV, stdin=io.StringIO("t"), runner=refuse) == 2


def test_priority_labels_the_new_issue_but_is_not_matched():
    """A person who re-prioritises the issue must not make the next failure
    open a sibling: the match is bug + ci and the prefix, never the priority."""
    mod, calls = _load(), []
    assert mod.main(["--title-prefix", "X", "--priority", "P1"], env=ENV, stdin=io.StringIO("t\n"),
                    runner=_runner([], calls)) == 0
    assert "labels=bug,ci" in calls[0][0] and calls[1][1]["labels"] == ["bug", "ci", "P1"]
    with pytest.raises(SystemExit) as exc:
        mod.main(["--title-prefix", "X", "--priority", "P9"], env=ENV,
                 stdin=io.StringIO("t"), runner=_runner([], []))
    assert exc.value.code == 2


def _streak_runner(previous, open_issues, calls):
    """`previous`: conclusions of the completed runs before this one, newest
    first; the API also lists this run (id 42) when it is a re-run."""
    runs = [{"id": 42, "conclusion": "failure", "created_at": "now", "html_url": "u42"}]
    runs += [{"id": i, "conclusion": c, "created_at": f"t{i}", "html_url": f"u{i}"}
             for i, c in enumerate(previous)]

    def run(args, stdin):
        calls.append((args, json.loads(stdin) if stdin else None))
        if args[2] == "GET" and "/actions/workflows/" in args[3]:
            per_page = int(next(a for a in args if a.startswith("per_page=")).split("=")[1])
            return SimpleNamespace(returncode=0, stdout=json.dumps({"workflow_runs": runs[:per_page]}),
                                   stderr="")
        if args[2] == "GET":
            return SimpleNamespace(returncode=0, stdout=json.dumps(open_issues), stderr="")
        return SimpleNamespace(returncode=0, stdout="{}", stderr="")
    return run


@pytest.mark.parametrize("previous, files", [
    (["failure", "failure"], True),
    (["failure", "failure", "success"], True),
    (["failure", "success"], False),
    (["success", "failure"], False),
    (["cancelled", "failure"], True),
    (["skipped", "failure"], False),
    (["failure"], False),
    ([], False),
], ids=["3-in-a-row", "3-in-a-row-after-green", "broken-by-green", "newest-green",
        "timed-out-counts", "skipped-breaks-it", "too-few-runs", "first-run"])
def test_streak_files_only_after_n_failed_runs_in_a_row(previous, files):
    """try-local-smoke's rule: this run and the 2 completed before it, on the
    same branch, all `failure` (or `cancelled`: a job timeout, #5142)."""
    mod, calls = _load(), []
    rc = mod.main(["--title-prefix", "X", "--streak", "3"], env=ENV, stdin=io.StringIO("t\n"),
                  runner=_streak_runner(previous, [], calls))
    assert rc == 0
    runs_get = calls[0][0]
    assert runs_get[3] == "repos/o/r/actions/workflows/nightly-x.yaml/runs"
    assert {"branch=main", "status=completed"} <= set(runs_get)
    posts = [c for c in calls if c[0][2] == "POST"]
    assert bool(posts) is files, calls
    if files:
        body = posts[0][1]["body"]
        assert "No pass in 3 completed runs in a row" in body
        assert all(f"- t{i} {previous[i]} u{i}" in body for i in (0, 1)), body


def test_streak_needs_the_branch():
    mod = _load()
    env = {k: v for k, v in ENV.items() if k != "GITHUB_REF_NAME"}
    assert mod.main(["--title-prefix", "X", "--streak", "2"], env=env, stdin=io.StringIO("t"),
                    runner=_streak_runner(["failure"], [], [])) == 2
    assert mod.main(["--title-prefix", "X", "--streak", "0"], env=ENV, stdin=io.StringIO("t"),
                    runner=_runner([], [])) == 2


def test_the_action_fetches_every_file_the_script_needs_to_start(tmp_path):
    """The action's sparse checkout is all the script has: run it from a copy
    holding exactly those files. ⛔ main-commit-message's fallback once fetched
    the script alone, and its `import _lib_exitcodes` would have died."""
    action = yaml.safe_load(ACTION.read_text(encoding="utf-8"))
    fetch = [s for s in action["runs"]["steps"] if str(s.get("uses", "")).startswith("actions/checkout@")]
    assert len(fetch) == 1, fetch
    files = fetch[0]["with"]["sparse-checkout"].split()
    assert fetch[0]["with"]["sparse-checkout-cone-mode"] is False
    assert fetch[0]["with"]["persist-credentials"] is False
    for rel in files:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / rel, tmp_path / rel)
    script = fetch[0]["with"]["path"] + "/scripts/ops/file_failure_issue.py"
    run = [s for s in action["runs"]["steps"] if "run" in s]
    assert len(run) == 1 and script in run[0]["run"]
    proc = subprocess.run([sys.executable, "-I", "-X", "utf8",
                           str(tmp_path / "scripts/ops/file_failure_issue.py"), "--help"],
                          capture_output=True, text=True, encoding="utf-8", timeout=60,
                          check=False, cwd=tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert "--streak" in proc.stdout and "--priority" in proc.stdout


def test_no_workflow_files_issues_through_an_inline_copy():
    """Inline copies (a github-script `issues.create`, a `gh issue create`, a
    direct call of the script) are the duplicated shapes this replaced; a
    failure issue goes through the action. Workflows whose own issue writer is
    the point (a CVE or race report, a readiness or attribution issue) are
    named here."""
    own_writers = {"bench-attrib-main.yaml", "blocker-tracking-open.yaml", "nightly-dep-scan.yaml",
                   "nightly-image-scan.yaml", "nightly-race.yaml",
                   "python-next-minor-probe.yaml"}
    copies, users = [], []
    for path in sorted((REPO / ".github" / "workflows").glob("*.y*ml")):
        wf = yaml.safe_load(path.read_text(encoding="utf-8"))
        for job in (wf.get("jobs") or {}).values():
            for step in job.get("steps") or []:
                text = str((step.get("with") or {}).get("script", "")) + str(step.get("run", ""))
                if path.name not in own_writers and (
                        "issues.create(" in text or "gh issue create" in text
                        or "file_failure_issue.py" in text):
                    copies.append(f"{path.name}: {step.get('name')}")
                if step.get("uses") == "./.github/actions/report-scheduled-failure":
                    users.append(path.name)
    assert not copies, f"inline copies of the failure-issue reporter: {copies}"
    assert {"generator-supported-scale.yaml", "nightly-vm-replay.yaml", "try-local-smoke.yaml",
            "required-checks-drift.yml", "main-commit-message.yaml"} <= set(users), users
