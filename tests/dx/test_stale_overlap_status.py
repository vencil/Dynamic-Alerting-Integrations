"""stale_overlap_status.py — the stale-overlap verdict as a commit status.

The rule itself (`squash_merge.stale_overlap`) is tested in
test_squash_merge.py. Here: what is posted for which verdict, that no verdict
is never a pass, that a verdict reached on an older main is judged again, and
that the workflow runs on both sides that can change it.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

import stale_overlap_status as sos  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/stale-overlap.yaml"
HEAD = "a" * 40
OLD, NEW = "b" * 40, "c" * 40


def _pr(number=7, head=HEAD, base="main", state="open") -> dict:
    return {"number": number, "state": state, "head": {"sha": head}, "base": {"ref": base}}


class _Gh:
    """Answers the reads from tables and records every status posted."""

    def __init__(self, prs, tips=(NEW,), post_rc=0):
        self.prs, self.tips, self.post_rc = prs, list(tips), post_rc
        self.posted: list[tuple[str, dict]] = []

    def __call__(self, args, stdin=None):
        if args[0] == "-X":
            assert args[1] == "POST" and "/statuses/" in args[2], args
            if self.post_rc:
                return self.post_rc, "", "HTTP 403"
            self.posted.append((args[2].rsplit("/", 1)[1], json.loads(stdin)))
            return 0, "{}", ""
        path = args[0]
        if "/git/ref/heads/main" in path:
            tip = self.tips.pop(0) if len(self.tips) > 1 else self.tips[0]
            return 0, json.dumps({"object": {"sha": tip}}), ""
        if "/pulls?" in path:
            page = int(path.rsplit("page=", 1)[1])
            return 0, json.dumps(self.prs[(page - 1) * 100:page * 100]), ""
        number = int(path.rsplit("/", 1)[1])
        return 0, json.dumps(next(p for p in self.prs if p["number"] == number)), ""


def _wire(monkeypatch, gh, *, bases=(NEW,), overlap=(0, [])):
    left = list(bases)

    def fetch(*_a):
        base = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(base, Exception):
            raise base
        return base

    monkeypatch.setattr(sos.squash_merge, "_gh", gh)
    monkeypatch.setattr(sos.squash_merge, "fetch_pr_and_base", fetch)
    monkeypatch.setattr(sos.squash_merge, "stale_overlap",
                        overlap if callable(overlap) else lambda *a: overlap)


@pytest.mark.parametrize("overlap, state", [
    ((0, []), "success"), ((9, []), "success"), ((2, ["x.md"]), "failure"),
], ids=["not-behind", "behind-no-shared-file", "behind-and-shared"])
def test_the_status_follows_the_rule(monkeypatch, overlap, state):
    gh = _Gh([_pr()])
    _wire(monkeypatch, gh, overlap=overlap)
    assert sos.main(["--pr", "7", "--target-url", "https://example.invalid/run"]) == 0
    [(sha, body)] = gh.posted
    assert (sha, body["state"], body["context"]) == (HEAD, state, sos.CONTEXT)
    assert body["target_url"] == "https://example.invalid/run"


def test_a_stale_status_names_files_within_githubs_limit(monkeypatch):
    gh = _Gh([_pr()])
    _wire(monkeypatch, gh, overlap=(3, [f"docs/some/long/path/{i}.md" for i in range(30)]))
    assert sos.main(["--pr", "7"]) == 0
    text = gh.posted[-1][1]["description"]
    assert len(text) <= 140 and "docs/some/long/path/0.md" in text


def test_no_verdict_is_posted_as_error_and_fails_the_run(monkeypatch):
    gh = _Gh([_pr()])
    _wire(monkeypatch, gh, bases=[sos.squash_merge.StaleCheckError("fetch failed")])
    assert sos.main(["--pr", "7"]) == 1
    assert [b["state"] for _, b in gh.posted] == ["error"]


def test_a_main_that_moved_meanwhile_is_judged_again(monkeypatch):
    """A run that started on the older main must not leave its green behind."""
    gh = _Gh([_pr()], tips=[NEW, NEW])
    _wire(monkeypatch, gh, bases=[OLD, NEW],
          overlap=lambda _root, base, _head: (1, ["x.md"]) if base == NEW else (0, []))
    assert sos.main(["--pr", "7"]) == 0
    assert [b["state"] for _, b in gh.posted] == ["success", "failure"]


def test_a_main_that_never_settles_ends_in_error(monkeypatch):
    gh = _Gh([_pr()], tips=[NEW])
    _wire(monkeypatch, gh, bases=[OLD])
    assert sos.main(["--pr", "7"]) == 1
    assert gh.posted[-1][1]["state"] == "error"


def test_all_covers_every_page_and_one_failure_does_not_stop_the_rest(monkeypatch):
    prs = [_pr(n, head=f"{n:040x}") for n in range(1, 131)]
    gh = _Gh(prs)
    _wire(monkeypatch, gh)

    def fetch(_root, _repo, number, *_a):
        if number == 1:
            raise sos.squash_merge.StaleCheckError("no merge base")
        return NEW
    monkeypatch.setattr(sos.squash_merge, "fetch_pr_and_base", fetch)
    assert sos.main(["--all"]) == 1
    states = {sha: b["state"] for sha, b in gh.posted}
    assert len(states) == 130
    assert [s for s, v in states.items() if v != "success"] == [f"{1:040x}"]


@pytest.mark.parametrize("pr", [_pr(base="release"), _pr(state="closed")],
                         ids=["not-into-main", "closed"])
def test_a_pr_the_rule_does_not_apply_to_gets_no_status(monkeypatch, pr):
    gh = _Gh([pr])
    _wire(monkeypatch, gh)
    assert sos.main(["--pr", "7"]) == 0
    assert gh.posted == []


def test_a_refused_post_fails_the_run(monkeypatch):
    gh = _Gh([_pr()], post_rc=1)
    _wire(monkeypatch, gh)
    assert sos.main(["--pr", "7"]) == 1


def test_the_workflow_runs_when_either_side_moves():
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    on = wf[True]   # YAML 1.1 reads the key `on` as a boolean
    assert on["push"] == {"branches": ["main"]}
    assert on["pull_request"]["branches"] == ["main"]
    assert "paths" not in on["pull_request"], "every PR needs the status"
    assert {"opened", "synchronize", "reopened", "edited"} <= set(on["pull_request"]["types"])
    job = wf["jobs"]["report"]
    assert job["permissions"]["statuses"] == "write"
    assert job["name"] != sos.CONTEXT, "a check run of the same name would shadow the status"
    doc = (ROOT / "docs/internal/commit-convention.md").read_text(encoding="utf-8")
    assert sos.CONTEXT in doc, "the doc tells the merger which status to look at"
