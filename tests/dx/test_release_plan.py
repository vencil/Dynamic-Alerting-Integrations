"""release_plan.py: whether main may be released, and the next number (ADR-505)."""
from __future__ import annotations

import datetime
import json
import subprocess
from pathlib import Path

import pytest
import yaml

import release_plan as plan
import release_publish as rp

ROOT = Path(__file__).resolve().parents[2]
SHA = "a" * 40
ENV = {"protection_rules": [{"type": "required_reviewers", "reviewers": [{"type": "User"}]},
                            {"type": "branch_policy"}],
       "deployment_branch_policy": {"protected_branches": False, "custom_branch_policies": True}}


class GitHub:
    """`gh api` and `git ls-remote`, answered from what each test sets."""

    def __init__(self):
        self.env: "dict | None" = json.loads(json.dumps(ENV))
        self.branches = ["main"]
        self.runs = [{"name": n, "app": {"slug": "github-actions"}, "status": "completed",
                      "conclusion": "success"} for n in plan.required_on_main()]
        self.tags: "list[str]" = []
        self.down = False
        self.head = SHA

    def __call__(self, argv, **kw):
        path, out = argv[-1], None
        if self.down:
            return subprocess.CompletedProcess(argv, 1, "", "HTTP 503")
        if argv[-1] == rp.RELEASE_REF:
            return subprocess.CompletedProcess(argv, 0, f"{self.head}\t{rp.RELEASE_REF}\n", "")
        if argv[0] == "git":
            return subprocess.CompletedProcess(
                argv, 0, "".join(f"{SHA}\trefs/tags/{t}\n" for t in self.tags), "")
        if path.endswith("/environments/release"):
            if self.env is None:
                return subprocess.CompletedProcess(argv, 1, "", "gh: Not Found (HTTP 404)")
            out = self.env
        elif path.endswith("/deployment-branch-policies"):
            out = {"branch_policies": [{"name": b} for b in self.branches]}
        elif "/check-runs?" in path:
            page = int(path.rsplit("=", 1)[1])
            out = {"check_runs": self.runs[(page - 1) * 100:page * 100]}
        assert out is not None, argv
        return subprocess.CompletedProcess(argv, 0, json.dumps(out), "")


@pytest.fixture
def gh(monkeypatch, tmp_path):
    fake = GitHub()
    monkeypatch.setattr(rp, "RUN", fake)
    fake.held = set()
    monkeypatch.setattr(rp, "manifest_at", lambda ref, timeout: ref in fake.held or None)
    monkeypatch.setattr(plan, "iter_markers", lambda root: iter(()))
    monkeypatch.setenv("GITHUB_SHA", SHA)
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    fake.output = tmp_path / "out"
    return fake


def _month() -> str:
    now = datetime.datetime.now(datetime.timezone.utc)
    return f"{now.year}.{now.month}"


def test_a_releasable_main_gets_the_months_first_number(gh, capsys):
    assert plan.main([]) == 0, capsys.readouterr()
    assert gh.output.read_text(encoding="utf-8") == f"version={_month()}.0\n"


@pytest.mark.parametrize("break_it, says", [
    (lambda gh, mp: setattr(gh, "env", None), "does not exist"),
    (lambda gh, mp: gh.env.update(protection_rules=[]), "no required reviewer"),
    (lambda gh, mp: gh.env["protection_rules"][0].update(reviewers=[]), "no required reviewer"),
    (lambda gh, mp: gh.env.update(deployment_branch_policy=None), "admits every branch"),
    (lambda gh, mp: gh.branches.append("release/*"), "not only main"),
    (lambda gh, mp: gh.env.update(deployment_branch_policy={"protected_branches": True,
                                                            "custom_branch_policies": False}),
     "not only main"),
    (lambda gh, mp: gh.runs.pop(), "no finished run"),
    (lambda gh, mp: gh.runs[0].update(conclusion="failure"), "failure"),
    (lambda gh, mp: gh.runs[0].update(conclusion=None, status="in_progress"), "in_progress"),
    (lambda gh, mp: gh.runs[0].update(app={"slug": "someone-else"}), "no finished run"),
    (lambda gh, mp: mp.setattr(plan, "iter_markers", lambda root: iter([("docs/x.md", 3)])),
     "docs/x.md"),
    (lambda gh, mp: setattr(gh, "head", "f" * 40), "main has moved on"),
], ids=["no-environment", "no-rule", "no-reviewer", "any-branch", "more-branches",
        "protected-branches", "missing", "failed", "running", "other-app", "caveat", "old-commit"])
def test_a_reason_not_to_release_stops_a_release_and_is_listed_in_a_rehearsal(
        gh, monkeypatch, capsys, break_it, says):
    break_it(gh, monkeypatch)
    assert plan.main([]) == 1
    out = capsys.readouterr().out
    assert "::error::" in out and says in out and not gh.output.exists()
    assert plan.main(["--rehearsal"]) == 0
    assert "::warning::" in capsys.readouterr().out and gh.output.exists()


@pytest.mark.parametrize("args", [[], ["--rehearsal"]])
def test_no_answer_is_rc_2_even_in_a_rehearsal(gh, capsys, args):
    gh.down = True
    assert plan.main(args) == 2 and not gh.output.exists()
    capsys.readouterr()


def test_an_unwritable_github_output_is_rc2_one_line(gh, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "absent" / "out"))
    with pytest.raises(SystemExit) as stopped:
        plan.main([])
    err = capsys.readouterr().err
    assert stopped.value.code == 2 and "Traceback" not in err and err.count("\n") == 1


@pytest.mark.parametrize("args", [[], ["--rehearsal"]])
def test_only_main_is_released(gh, monkeypatch, capsys, args):
    monkeypatch.setenv("GITHUB_REF", "refs/heads/feature")
    assert plan.main(args) == 1
    capsys.readouterr()


@pytest.mark.parametrize("tags, held, version", [
    ([], [], "2027.2.0"),
    (["v2027.1.9", "v2.9.0"], [], "2027.2.0"),
    (["v2027.2.0", "v2027.2.9", "v2027.2.10"], [], "2027.2.11"),
    (["v2027.2.0"], ["ghcr.io/vencil/recipe-preview:v2027.2.1"], "2027.2.2"),
    ([], ["ghcr.io/vencil/charts/da-portal:2027.2.0"], "2027.2.1"),
    (["v2027.20.3"], [], "2027.2.0"),
], ids=["first", "new-month", "tenth", "burnt-image", "burnt-chart", "other-month-prefix"])
def test_the_next_number(gh, capsys, tags, held, version):
    """Past every git tag of the month, and past every number a run that
    stopped half way left behind in the registry."""
    gh.tags, gh.held = tags, set(held)
    assert plan.next_version(datetime.date(2027, 2, 28), 5) == version
    capsys.readouterr()


def test_pr_only_checks_are_exactly_the_required_ones_no_push_to_main_runs() -> None:
    """Otherwise a release waits for a check that never comes, or skips one that does."""
    on_main, names = set(), {}
    for path in (ROOT / ".github" / "workflows").glob("*.y*ml"):
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        trigger = doc.get(True, doc.get("on"))
        push = trigger.get("push") if isinstance(trigger, dict) else None
        runs = isinstance(trigger, dict) and "push" in trigger and (
            not push or "main" in (push.get("branches") or ["main"]) and not push.get("paths"))
        for key, job in (doc.get("jobs") or {}).items():
            name = job.get("name", key)
            names.setdefault(name, []).append(path.name)
            if runs:
                on_main.add(name)
    required = [r["name"] for r in yaml.safe_load(
        plan.REQUIRED_CHECKS.read_text(encoding="utf-8"))["required"] if not r.get("pending")]
    assert required and not [n for n in required if n not in names]
    assert {n for n in required if n not in on_main} == plan.PR_ONLY_CHECKS
