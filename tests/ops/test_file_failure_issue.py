"""scripts/ops/file_failure_issue.py — the one "open or comment on the failure
issue" for scheduled workflows (#5021 PR-4), driven offline through its `gh`
runner seam, plus the wiring: every workflow that files such an issue does it
through the script, none through an inline github-script copy.
"""
from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace

import yaml

REPO = Path(__file__).resolve().parents[2]
ENV = {"GITHUB_REPOSITORY": "o/r", "GITHUB_RUN_ID": "42", "GITHUB_SERVER_URL": "https://github.com",
       "GITHUB_WORKFLOW_REF": "o/r/.github/workflows/nightly-x.yaml@refs/heads/main"}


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
    assert get[get.index("-f") + 1:] == ["state=open", "-f", "labels=bug,ci,P2", "-f", "per_page=100", "-f", "page=1"]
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


def test_no_workflow_files_issues_through_an_inline_copy():
    """github-script steps that create issues are the duplicated shape this
    replaced; a scheduled-failure issue goes through the script."""
    copies, users = [], []
    for path in sorted((REPO / ".github" / "workflows").glob("*.y*ml")):
        wf = yaml.safe_load(path.read_text(encoding="utf-8"))
        for job in (wf.get("jobs") or {}).values():
            for step in job.get("steps") or []:
                text = str((step.get("with") or {}).get("script", ""))
                if "issues.create(" in text and "Still failing on" in text:
                    copies.append(f"{path.name}: {step.get('name')}")
                if "scripts/ops/file_failure_issue.py" in str(step.get("run", "")):
                    users.append(path.name)
    assert not copies, f"inline copies of the failure-issue script: {copies}"
    assert {"generator-supported-scale.yaml", "nightly-vm-replay.yaml"} <= set(users), users
