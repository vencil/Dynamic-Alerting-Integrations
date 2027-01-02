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
            says("try `@coderabbitai review`", ago(2), "someone", "OWNER"),
            says("/gemini review", ago(1), "github-actions[bot]")]
    assert cq.read_comments(asks) == {"asks": (ago(5), ago(4)), "gemini": True}


# ---- the order ----

def test_important_ones_go_first_then_the_longest_waiting():
    prs = [pr(1, waited=90), pr(2, True, 10), pr(3, True, 20), pr(4, waited=99)]
    assert [p.number for p in cq.queue(prs)] == [3, 2, 4, 1]


def test_who_is_not_asked_for():
    asked = tuple(ago(60) for _ in range(cq.MAX_ASKS))
    prs = [pr(1, reviewed=True), pr(2, skip=True), pr(3, running=ago(1)), pr(4, asks=asked), pr(5, asks=asked[1:])]
    assert [p.number for p in cq.queue(prs)] == [5]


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

@pytest.mark.parametrize("p, place, state", [
    (pr(1, True), 1, "pending"),
    (pr(1), 1, "success"),
    (pr(1, True, waited=181), 1, "success"),
    (pr(1, True, asks=(ago(90), ago(60), ago(30))), 0, "success"),
    (pr(1, True, asks=(ago(90), ago(60), ago(3))), 0, "pending"),
    (pr(1, True, running=ago(3)), 0, "pending"),
    (pr(1, running=ago(3)), 0, "success"),
    (pr(1, True, reviewed=True), 0, "success"),
    (pr(1, True, skip=True), 0, "success"),
], ids=["important", "not-important", "waited-enough", "asked-enough", "last-request-open", "being-reviewed",
        "being-reviewed-not-important", "reviewed", "skipped"])
def test_only_an_important_pr_waits_and_not_for_ever(p, place, state):
    assert cq.standing(p, place, None, NOW)[0] == state


def test_the_status_fits_and_says_whether_it_was_reviewed():
    state, text = cq.standing(pr(1, True, asks=(ago(60),)), 12, ago(-50), NOW)
    assert state == "pending" and "Number 12" in text and "12:50 UTC" in text and "asked 1 of 3" in text
    assert len(text) <= cq.pr_status._MAX_DESCRIPTION
    assert "Not reviewed by CodeRabbit" in cq.standing(pr(1), 1, None, NOW)[1]


# ---- a run ----

class _Gh:
    """GitHub with these PRs: {number: its comments}."""

    def __init__(self, prs: dict, **more):
        self.prs, self.more, self.asked, self.posted = prs, more, [], {}

    def __call__(self, args, stdin=None):
        path = args[2] if args[0] == "-X" else args[0]
        number = int(path.split("/")[4]) if path.split("/")[3] in ("issues", "pulls") and "?state" not in path else 0
        if args[0] == "-X":
            body = json.loads(stdin)
            if "/statuses/" in path:
                self.posted[int(path.rsplit("/", 1)[1])] = body["state"], body["description"]
            else:
                self.asked.append((number, body["body"]))
            return 0, "{}", ""
        if "/status?" in path:
            sha = int(path.split("/")[4])
            return 0, json.dumps({"statuses": [
                {"context": cq.CONTEXT, "state": s, "description": d}
                for n, (s, d) in self.more.get("shown", {}).items() if n == sha]}), ""
        if "/comments?" in path:
            return 0, json.dumps(self.prs[number]), ""
        if "/events?" in path:
            return 0, json.dumps([{"event": "ready_for_review", "created_at": _stamp(ago(20))}]), ""
        if "/reviews?" in path:
            return 0, json.dumps([{"user": {"login": "coderabbitai[bot]"}}] if number in self.more.get("reviewed", ())
                                 else []), ""
        return 0, json.dumps([{
            "number": n, "draft": n in self.more.get("drafts", ()), "labels": [
                {"name": x} for x in self.more.get("labels", {}).get(n, ())],
            "created_at": _stamp(ago(999)), "head": {"sha": f"{n:040}", "repo": {"full_name": "o/r"}},
            "user": {"type": "Bot" if n in self.more.get("bots", ()) else "User"}} for n in self.prs]), ""


@pytest.fixture
def run(monkeypatch):
    """run(gh, important=…, act=…) -> the fake GitHub after one run."""
    def go(gh, important=(), act=True):
        monkeypatch.setattr(cq.squash_merge, "_gh", gh)
        monkeypatch.setattr(cq.squash_merge, "fetch_pr_and_base", lambda _r, _n, number, *_a: str(number))
        monkeypatch.setattr(cq.independent_review, "changed_lines", lambda _r, base, _h: base)
        monkeypatch.setattr(cq.independent_review, "needing", lambda n: [("x", 9)] if int(n) in important else [])
        assert cq.run(ROOT, "o/r", NOW, act, "")
        return gh
    return go


def test_one_review_is_asked_for_and_the_others_are_told(run):
    gh = run(_Gh({1: [], 2: [], 3: []}), important=(2, 3))
    assert [a for a in gh.asked if a[1] == cq.ASK] == [(2, cq.ASK)]
    assert [n for n, body in gh.asked if body == cq.ASK_GEMINI] == [1]
    assert {n: s for n, (s, _) in gh.posted.items()} == {1: "success", 2: "pending", 3: "pending"}


def test_nothing_is_asked_while_the_allowance_is_used_up(run):
    gh = run(_Gh({1: [says(LIMITED.format("31 minutes"), ago(5))]}), important=(1,))
    assert gh.asked == [] and "12:26 UTC" in gh.posted[1][1]


def test_gemini_is_asked_once_and_not_for_a_reviewed_pr(run):
    limited = says(LIMITED.format("31 minutes"), ago(5))
    gh = run(_Gh({1: [limited], 2: [limited, says("/gemini review", ago(9), "x", "OWNER")], 3: [limited]},
                 reviewed=(3,)))
    assert gh.asked == [(1, cq.ASK_GEMINI)]


def test_labels_and_who_is_left_out(run):
    gh = run(_Gh({1: [], 2: [], 3: [], 4: []}, drafts=(3,), bots=(4,),
                 labels={1: [cq.LABEL_SKIP], 2: [cq.LABEL_FIRST]}), important=(1,))
    assert gh.asked == [(2, cq.ASK)]
    assert {n: s for n, (s, _) in gh.posted.items()} == {1: "success", 2: "pending"}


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
