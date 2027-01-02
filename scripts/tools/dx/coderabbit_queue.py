#!/usr/bin/env python3
"""coderabbit_queue.py — one queue for CodeRabbit's reviews, the PRs that matter most first.

CodeRabbit's free plan gives a few reviews an hour, to whoever asks first; a
PR that is refused has to ask again. So its automatic review is off
(`.coderabbit.yaml`) and this asks for every PR, one at a time, once the wait
CodeRabbit itself named is over:

* The order: a PR that needs an independent review (independent_review.py)
  first, then the one that has waited longest.
* Who waits: only such a PR, and no longer than MAX_WAIT or MAX_ASKS. Any other
  is reviewed when there is room and may be merged meanwhile.
* A PR that is not waiting and has no review gets one `/gemini review` instead.

A label changes that for one PR: LABEL_FIRST puts it with the important ones,
LABEL_SKIP takes it out of the queue.

Each open PR shows where it stands as a commit status (CONTEXT): `pending`
while it should wait, else `success`, which says whether it was reviewed.

Usage (from .github/workflows/coderabbit-queue.yaml):
    python3 scripts/tools/dx/coderabbit_queue.py          # print the queue
    python3 scripts/tools/dx/coderabbit_queue.py --act    # also ask, and post the statuses

Exit codes: 0 done; 1 some PR could not be judged or posted to; 2 caller error
(bad arguments, the PRs could not be read).
"""
from __future__ import annotations

import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, NamedTuple, Optional, Sequence, Tuple

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _github_repo import GITHUB_REPO  # noqa: E402
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser, encode_json  # noqa: E402
from _lib_i18n import detect_cli_lang  # noqa: E402
import independent_review  # noqa: E402
import pr_preflight  # noqa: E402
import squash_merge  # noqa: E402
import stale_overlap_status as pr_status  # noqa: E402

CONTEXT = "CodeRabbit queue"
LABEL_FIRST, LABEL_SKIP = "coderabbit: first", "coderabbit: skip"
MAX_WAIT = timedelta(hours=3)
MAX_ASKS = 3
#: How long a request may go unanswered, and a review may run, before the next is asked for.
ANSWER, REVIEW = timedelta(minutes=10), timedelta(minutes=45)

ASK, ASK_GEMINI = "@coderabbitai review", "/gemini review"
_BOT, _SELF = "coderabbitai[bot]", "github-actions[bot]"
# CodeRabbit keeps one comment per PR and rewrites it; these say what it holds.
_DONE = "<!-- walkthrough_start -->"
_RUNNING = "review in progress by coderabbit.ai -->"
_LIMITED = "rate limited by coderabbit.ai -->"
_FREE_IN = re.compile(r"available in (?:(\d+) hours?)?(?: and )?\s*(?:(\d+) minutes?)?")


class Pr(NamedTuple):
    number: int
    head: str
    important: bool
    skip: bool
    since: datetime                     # open for review since
    reviewed: bool = False
    running: Optional[datetime] = None  # since when CodeRabbit has been at it
    limited: Optional[Tuple[datetime, datetime]] = None   # (said at, free again at)
    asks: Tuple[datetime, ...] = ()
    gemini: bool = False                # asked, by anyone


def _time(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def read_comments(comments: Sequence[dict]) -> dict:
    """What *comments* say of a PR, as fields of Pr."""
    out: dict = {"asks": ()}
    for c in comments:
        body, who = c.get("body") or "", c["user"]["login"]
        if who == _BOT:
            at = _time(c["updated_at"])
            if _DONE in body:
                out["reviewed"] = True
            elif _RUNNING in body:
                out["running"] = at
            elif _LIMITED in body:
                # Wording this does not know: an hour, the longest it has named.
                hours, minutes = (_FREE_IN.search(body) or re.match("()()", "")).groups()
                wait = timedelta(hours=int(hours or 0), minutes=int(minutes or 0)) or timedelta(hours=1)
                out["limited"] = at, at + wait
        elif who == _SELF or c.get("author_association") in independent_review.TRUSTED:
            if body.startswith(ASK):
                out["asks"] += (_time(c["created_at"]),)
            elif body.startswith(ASK_GEMINI):
                out["gemini"] = True
    return out


def read_pr(repo_root: Path, repo: str, pr: dict) -> Pr:
    number, head = pr["number"], pr["head"]["sha"]
    labels = {label["name"] for label in pr.get("labels") or []}
    base = squash_merge.fetch_pr_and_base(repo_root, repo, number, pr_status.BASE, head)
    important = LABEL_FIRST in labels or bool(
        independent_review.needing(independent_review.changed_lines(repo_root, base, head)))
    ready = [e["created_at"] for e in independent_review.pages(f"repos/{repo}/issues/{number}/events")
             if e["event"] == "ready_for_review"]
    said = read_comments(independent_review.pages(f"repos/{repo}/issues/{number}/comments"))
    said["reviewed"] = said.get("reviewed", False) or any(
        r["user"]["login"] == _BOT for r in independent_review.pages(f"repos/{repo}/pulls/{number}/reviews"))
    return Pr(number, head, important, LABEL_SKIP in labels, _time(max([pr["created_at"], *ready])), **said)


def queue(prs: Sequence[Pr]) -> List[Pr]:
    """The PRs still to be asked for, in order."""
    return sorted((p for p in prs if not (p.reviewed or p.skip or p.running) and len(p.asks) < MAX_ASKS),
                  key=lambda p: (not p.important, p.since))


def busy_until(prs: Sequence[Pr], now: datetime) -> Optional[datetime]:
    """When the next request makes sense; None: now."""
    until = [p.running + REVIEW for p in prs if p.running]
    # Only the last word on the allowance counts: an older one was before a review used it.
    limits = [p.limited for p in prs if p.limited]
    until += [max(limits)[1]] if limits else []
    for p in prs:
        answered = max([t for t in (p.running, p.limited and p.limited[0]) if t], default=None)
        if p.asks and not p.reviewed and (answered is None or answered < p.asks[-1]):
            until.append(p.asks[-1] + ANSWER)
    return max((t for t in until if t > now), default=None)


def standing(p: Pr, place: int, free: Optional[datetime], now: datetime) -> Tuple[str, str]:
    """(status state, description). *place*: 1 is next, 0 is not in the queue."""
    if p.reviewed:
        return "success", "Reviewed by CodeRabbit"
    if p.skip:
        return "success", f"Not reviewed: label '{LABEL_SKIP}'"
    asked = f"asked {len(p.asks)} of {MAX_ASKS} times"
    if p.important and now < p.since + MAX_WAIT and (place or p.running or now < p.asks[-1] + ANSWER):
        if p.running or not place:
            return "pending", "CodeRabbit is reviewing it" if p.running else "Asked; no answer yet"
        when = f"{max(free, now):%H:%M} UTC" if free else "now"
        return "pending", (f"Number {place} in the queue, next review {when}; {asked}; "
                           f"waits until {p.since + MAX_WAIT:%H:%M} UTC")
    if p.running:
        return "success", "CodeRabbit is reviewing it; it need not wait"
    return "success", f"Not reviewed by CodeRabbit ({asked}); need not wait"


def _comment(repo: str, number: int, body: str) -> None:
    rc, _, stderr = squash_merge._gh(["-X", "POST", f"repos/{repo}/issues/{number}/comments", "--input", "-"],
                                     stdin=encode_json({"body": body}))
    if rc != 0:
        raise RuntimeError(stderr.strip() or f"gh api rc {rc}")


def _show(repo: str, p: Pr, state: str, text: str, url: str) -> None:
    """Post it unless the PR shows it already: a commit takes 1000 statuses."""
    for s in pr_status._read(f"repos/{repo}/commits/{p.head}/status?per_page=100")["statuses"]:
        if s["context"] == CONTEXT and (s["state"], s["description"]) == (state, text):
            return
    pr_status._post(repo, p.head, state, text, url, CONTEXT)


def run(repo_root: Path, repo: str, now: datetime, act: bool, url: str) -> bool:
    """Judge every open PR; True when each was."""
    prs, ok = [], True
    for pr in pr_status._open_prs(repo):
        # CodeRabbit does not review a bot's PR; a fork's is not asked for from here.
        if pr["draft"] or pr["user"]["type"] == "Bot" or (pr["head"]["repo"] or {}).get("full_name") != repo:
            continue
        try:
            prs.append(read_pr(repo_root, repo, pr))
        except (RuntimeError, ValueError, KeyError) as exc:
            print(f"#{pr['number']}: {exc}", file=sys.stderr)
            ok = False
    free, order = busy_until(prs, now), queue(prs)
    if order and free is None:
        first = order[0]
        print(f"#{first.number}: ask CodeRabbit")
        if act:
            _comment(repo, first.number, ASK)
        asked = first._replace(asks=(*first.asks, now))
        prs[prs.index(first)] = asked
        free, order = busy_until(prs, now), queue(prs)
    places = {p.number: i for i, p in enumerate(order, 1)}
    for p in prs:
        state, text = standing(p, places.get(p.number, 0), free, now)
        print(f"#{p.number}: {state}: {text}{' [important]' if p.important else ''}")
        just_asked = bool(p.asks) and now < p.asks[-1] + ANSWER
        try:
            if state == "success" and not (p.reviewed or p.skip or p.running or p.gemini or just_asked):
                print(f"#{p.number}: ask Gemini instead")
                if act:
                    _comment(repo, p.number, ASK_GEMINI)
            if act:
                _show(repo, p, state, text, url)
        except (RuntimeError, ValueError, KeyError) as exc:
            print(f"#{p.number}: {exc}", file=sys.stderr)
            ok = False
    return ok


def main(argv: Optional[Sequence[str]] = None) -> int:
    try_utf8_stdout()
    zh = detect_cli_lang() == "zh"
    ap = ToolArgumentParser(description=(
        "CodeRabbit 審查的排隊：重要的 PR 先" if zh else __doc__.split("\n\n")[0]))
    ap.add_argument("--act", action="store_true",
                    help=("真的去叫審查、寫 PR 狀態（預設只印出來）" if zh
                          else "ask for reviews and post the statuses (default: print only)"))
    ap.add_argument("--repo", default=GITHUB_REPO,
                    help=("owner/name（預設：%(default)s）" if zh else "owner/name (default: %(default)s)"))
    ap.add_argument("--target-url", default="",
                    help="狀態連到的網址" if zh else "what the status links to")
    args = ap.parse_args(argv)
    try:
        ok = run(pr_preflight.find_repo_root(), args.repo, datetime.now(timezone.utc), args.act, args.target_url)
    except (RuntimeError, ValueError, KeyError) as exc:
        print(f"error: reading the PRs: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    return EXIT_OK if ok else EXIT_VIOLATION


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
