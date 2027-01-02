"""coderabbit_queue.py: who is asked for next, who waits, and what a PR shows."""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, os.path.join(ROOT, "scripts", "tools", "dx"))
import coderabbit_queue as cq  # noqa: E402

NOW = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)


def ago(minutes: float) -> datetime:
    return NOW - timedelta(minutes=minutes)


def pr(number: int, important: bool = False, waited: float = 30, **more) -> cq.Pr:
    return cq.Pr(number, f"{number:040}", important, more.pop("skip", False), ago(waited), **more)


def _stamp(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


def says(body: str, at: datetime, who: str = "coderabbitai[bot]", role: str = "NONE") -> dict:
    return {"body": body, "user": {"login": who}, "author_association": role,
            "created_at": _stamp(at), "updated_at": _stamp(at)}


LIMITED = ("<!-- This is an auto-generated comment: rate limited by coderabbit.ai -->\n\n### Review limit reached\n\n"
           "**Next included review available in {}.**")


# ---- reading ----

@pytest.mark.parametrize("words, minutes", [
    ("31 minutes", 31), ("1 minute", 1), ("2 hours", 120), ("1 hour and 5 minutes", 65), ("a while", 60)])
def test_the_wait_coderabbit_names_is_read(words, minutes):
    assert cq.read_comments([says(LIMITED.format(words), NOW)])["limited"] == (NOW, ago(-minutes))


def test_what_its_comment_holds_is_read():
    marker = "<!-- This is an auto-generated comment: {} by coderabbit.ai -->"
    assert cq.read_comments([says(marker.format("review in progress"), NOW)])["running"] == NOW
    done = cq.read_comments([says(marker.format("skip review") + "<!-- walkthrough_start -->", NOW)])
    assert done["reviewed"] and "running" not in done


def test_requests_count_whoever_has_a_role_here_makes_them():
    asks = [says("@coderabbitai review\n\n---\nfooter", ago(5), "someone", "OWNER"),
            says("@coderabbitai review", ago(4), "github-actions[bot]"),
            says("@coderabbitai review", ago(3), "stranger"),
            says("@coderabbitai review 說的第 2 點不成立", ago(2), "someone", "OWNER"),
            says("/gemini review", ago(1), "github-actions[bot]")]
    assert cq.read_comments(asks) == {"asks": (ago(5), ago(4)), "gemini": True}


# ---- the order ----

def test_important_ones_go_first_then_the_longest_waiting():
    prs = [pr(1, waited=90), pr(2, True, 10), pr(3, True, 20), pr(4, waited=99)]
    assert [p.number for p in cq.queue(prs, NOW)] == [3, 2, 4, 1]


def test_who_is_not_asked_for():
    asked = tuple(ago(60) for _ in range(cq.MAX_ASKS))
    prs = [pr(1, reviewed=True), pr(2, skip=True), pr(3, running=ago(1)), pr(4, asks=asked), pr(5, asks=asked[1:])]
    assert [p.number for p in cq.queue(prs, NOW)] == [5]


# ---- when ----

@pytest.mark.parametrize("prs, free", [
    ([pr(1)], None),
    ([pr(1, limited=(ago(10), ago(-20)))], ago(-20)),
    ([pr(1, limited=(ago(30), ago(-20))), pr(2, limited=(ago(10), ago(2)))], None),
    ([pr(1, running=ago(5))], ago(5) + cq.REVIEW),
    ([pr(1, running=ago(60))], None),
    ([pr(1, asks=(ago(3),))], ago(3) + cq.ANSWER),
    ([pr(1, asks=(ago(3),), limited=(ago(2), ago(-50)))], ago(-50)),
    ([pr(1, asks=(ago(30),))], None),
    ([pr(1, asks=(ago(3),), reviewed=True)], None),
], ids=["nothing-known", "limited", "the-last-word-counts", "a-review-runs", "one-that-hangs", "asked",
        "asked-and-refused", "asked-in-vain", "asked-and-reviewed"])
def test_when_the_next_request_makes_sense(prs, free):
    assert cq.busy_until(prs, NOW) == free


# ---- who waits ----

LATE = 60 * 3 + 1


@pytest.mark.parametrize("p, state, gemini", [
    (pr(1, True), "pending", False),
    (pr(1), "success", True),
    (pr(1, waited=29), "success", False),
    (pr(1, waited=LATE, asks=(ago(3),)), "success", False),
    (pr(1, waited=LATE, gemini=True), "success", False),
    (pr(1, True, LATE), "success", True),
    (pr(1, True, 100, asks=(ago(90), ago(60), ago(30))), "success", True),
    (pr(1, True, 100, asks=(ago(90), ago(60), ago(3))), "pending", False),
    (pr(1, True, 100, asks=(ago(90), ago(60), ago(30)), running=ago(20)), "pending", False),
    (pr(1, True, LATE, running=ago(60)), "success", True),
    (pr(1, waited=99, running=ago(3)), "success", False),
    (pr(1, True, reviewed=True), "success", False),
    (pr(1, True, skip=True), "success", False),
], ids=["important", "not-important", "not-important-and-new", "just-asked", "gemini-was-asked", "waited-enough",
        "asked-enough", "last-request-open", "being-reviewed", "the-review-hangs", "being-reviewed-not-important",
        "reviewed", "skipped"])
def test_only_an_important_pr_waits_and_not_for_ever(p, state, gemini):
    assert cq.standing(p, NOW)[0] == state
    assert cq.wants_gemini(p, NOW) is gemini


def test_a_review_that_hangs_is_asked_for_again():
    hangs = pr(1, True, asks=(ago(90),), running=ago(60))
    assert cq.queue([hangs], NOW) == [hangs] and cq.busy_until([hangs], NOW) is None


def test_the_status_fits_and_says_until_when_and_whether_it_was_reviewed():
    state, text = cq.standing(pr(1, True, asks=(ago(20),)), NOW)
    assert state == "pending" and "until 01-02 14:30 UTC" in text and "asked 1 of 3" in text
    assert len(text) <= cq.pr_status._MAX_DESCRIPTION
    assert "Not reviewed by CodeRabbit" in cq.standing(pr(1), NOW)[1]


# ---- a run ----

class _Gh:
    """GitHub with these PRs: {number: its comments}."""

    def __init__(self, prs: dict, **more):
        self.prs, self.more, self.asked, self.posted = prs, more, [], {}

    def _pr(self, n: int) -> dict:
        return {"number": n, "draft": n in self.more.get("drafts", ()), "state": "open", "base": {"ref": "main"},
                "labels": [{"name": x} for x in self.more.get("labels", {}).get(n, ())],
                "created_at": _stamp(ago(999)), "head": {"sha": f"{n:040}", "repo": None},
                "user": {"type": "Bot" if n in self.more.get("bots", ()) else "User"}}

    def __call__(self, args, stdin=None):
        path = args[2] if args[0] == "-X" else args[0]
        parts = path.split("?")[0].split("/")
        kind, number, what = parts[3], parts[4] if len(parts) > 4 else "", parts[5] if len(parts) > 5 else ""
        if args[0] == "-X":
            body = json.loads(stdin)
            if kind == "statuses":
                self.posted[int(number)] = body["state"], body["description"]
            elif int(number) in self.more.get("locked", ()):
                return 1, "", "HTTP 403: locked"
            else:
                self.asked.append((int(number), body["body"]))
            return 0, "{}", ""
        if kind == "commits":
            return 0, json.dumps({"statuses": [
                {"context": cq.CONTEXT, "state": s, "description": d}
                for n, (s, d) in self.more.get("shown", {}).items() if n == int(number)]}), ""
        if what == "comments":
            return 0, json.dumps(self.prs[int(number)]), ""
        if what == "events":
            return 0, json.dumps([{"event": "closed", "created_at": _stamp(ago(1))},
                                  *self.more.get("events", {}).get(int(number), [_event("ready_for_review", 40)])]), ""
        if what == "reviews":
            return 0, json.dumps([{"user": {"login": "coderabbitai[bot]"}}]
                                 if int(number) in self.more.get("reviewed", ()) else []), ""
        return 0, json.dumps(self._pr(int(number)) if number else [self._pr(n) for n in self.prs]), ""


def _event(kind: str, minutes: float, **more) -> dict:
    return {"event": kind, "created_at": _stamp(ago(minutes)), **more}


@pytest.fixture
def run(monkeypatch):
    """run(gh, important=…, unreadable=…) -> the fake GitHub after one run that must return *ok*."""
    def go(gh, important=(), unreadable=(), ok=True, **args):
        def base_of(_root, _repo, number, *_rest):
            if number in unreadable:
                raise cq.squash_merge.StaleCheckError("the PR head moved since it was read")
            return str(number)
        monkeypatch.setattr(cq.squash_merge, "_gh", gh)
        monkeypatch.setattr(cq.squash_merge, "fetch_pr_and_base", base_of)
        monkeypatch.setattr(cq.independent_review, "changed_lines", lambda _r, base, _h: base)
        monkeypatch.setattr(cq.independent_review, "needing", lambda n: [("x", 9)] if int(n) in important else [])
        assert cq.run(ROOT, "o/r", NOW, args.pop("act", True), "", **args) is ok
        return gh
    return go


def _states(gh) -> dict:
    return {n: s for n, (s, _) in gh.posted.items()}


def test_one_review_is_asked_for_and_the_others_are_told(run):
    gh = run(_Gh({1: [], 2: [], 3: []}), important=(2, 3))
    assert gh.asked == [(2, cq.ASK), (1, cq.ASK_GEMINI)]
    assert _states(gh) == {1: "success", 2: "pending", 3: "pending"}


def test_nothing_is_asked_while_the_allowance_is_used_up(run):
    gh = run(_Gh({1: [says(LIMITED.format("31 minutes"), ago(5))]}), important=(1,))
    assert gh.asked == [] and _states(gh) == {1: "pending"}


def test_a_pr_that_takes_no_comment_does_not_hold_up_the_others(run):
    gh = run(_Gh({1: [], 2: [], 3: []}, locked=(1,)), important=(1, 2), ok=False)
    assert (2, cq.ASK) in gh.asked and _states(gh) == {1: "pending", 2: "pending", 3: "success"}


def test_a_pr_that_cannot_be_judged_says_so_and_fails_nothing_else(run):
    gh = run(_Gh({1: [], 2: []}), important=(1, 2), unreadable=(1,))
    assert gh.asked == [(2, cq.ASK)] and _states(gh) == {1: "error", 2: "pending"}


def test_a_prs_own_event_posts_its_status_and_asks_for_nothing(run):
    gh = run(_Gh({1: [], 2: []}), unreadable=(2,), only=1)
    assert gh.asked == [] and _states(gh) == {1: "success"}


@pytest.mark.parametrize("event", [
    _event("base_ref_changed", 9), _event("reopened", 9), _event("ready_for_review", 9),
    _event("labeled", 9, label={"name": cq.LABEL_FIRST})], ids=lambda e: e["event"])
def test_what_makes_it_reviewable_starts_the_wait(run, event):
    assert _states(run(_Gh({1: []}, events={1: [event]}), important=(1,))) == {1: "pending"}
    other = _event("labeled", 9, label={"name": "x"})
    assert _states(run(_Gh({1: []}, events={1: [other]}), important=(1,))) == {1: "success"}


def test_labels_and_who_is_left_out(run):
    gh = run(_Gh({1: [], 2: [], 3: [], 4: []}, drafts=(3,), bots=(4,),
                 labels={1: [cq.LABEL_SKIP], 2: [cq.LABEL_FIRST]}), important=(1,))
    assert gh.asked == [(2, cq.ASK)] and _states(gh) == {1: "success", 2: "pending"}


def test_a_status_it_shows_already_is_not_posted_again(run):
    first = run(_Gh({1: []}, reviewed=(1,)))
    assert not run(_Gh({1: []}, reviewed=(1,), shown=first.posted)).posted


def test_without_act_nothing_is_written(run):
    gh = run(_Gh({1: [], 2: []}), act=False)
    assert not gh.asked and not gh.posted


# ---- what it rests on ----

def test_coderabbit_does_not_start_by_itself():
    config = yaml.safe_load((ROOT / ".coderabbit.yaml").read_text(encoding="utf-8"))
    assert config["reviews"]["auto_review"]["enabled"] is False


def test_it_is_not_a_required_check():
    required = yaml.safe_load((ROOT / ".github/required-checks.yaml").read_text(encoding="utf-8"))
    assert cq.CONTEXT not in {c["name"] for c in required["required"]}


def test_what_starts_it_exists_and_only_one_run_asks():
    flow = yaml.load((ROOT / ".github/workflows/coderabbit-queue.yaml").read_text(encoding="utf-8"), yaml.BaseLoader)
    names = {yaml.load(f.read_text(encoding="utf-8"), yaml.BaseLoader)["name"]
             for f in (ROOT / ".github/workflows").glob("*.y*ml")}
    assert set(flow["on"]["workflow_run"]["workflows"]) <= names
    assert flow["concurrency"]["group"].endswith("${{ github.event.pull_request.number || 'ask' }}")
    assert '${PR:+--pr "$PR"}' in flow["jobs"]["queue"]["steps"][-1]["run"]
