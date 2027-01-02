#!/usr/bin/env python3
"""independent_review.py — does this change need an independent review, and has it had one?

An independent review is one by a reader who did not write the change and
starts without the author's conversation.
Two questions are answered here, and nowhere else:

* Does a change need one? By path, and by how many of its lines carry
  behaviour: AREAS below. Blank lines, comments and help text do not count;
  of an alert rule, everything but its annotations does. What a change needs is a default, not a verdict: a person may
  waive it with a reason, which is then shown on the PR.
* Has it had one? A PR comment says which commit was reviewed (or waived). It stands while
  what changed since then would not need a review by the same rule; merging
  main in does not change it, unless the PR this one was stacked on was
  squashed into main meanwhile.

The comment (one line of it, the rest is the review itself):
    <!-- independent-review: <full commit sha> -->
    <!-- independent-review-waived: <full commit sha> <reason> -->

Usage:
    python3 scripts/tools/dx/independent_review.py                    # this branch against origin/main
    python3 scripts/tools/dx/independent_review.py --since <sha>      # what a follow-up review must read
    python3 scripts/tools/dx/independent_review.py --pr 4439 --post   # the PR's status (CI)

The comment is the word of whoever wrote it. This keeps a review from being
forgotten; it does not prove that one took place.

Exit codes: 0 answered (also when a review is missing: the answer says so),
or posted that there is no answer; 1 no answer for the PR and nothing posted; 2 caller error (bad arguments, not a commit).
"""
from __future__ import annotations

import os
import re
import sys
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from typing import Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _github_repo import GITHUB_REPO  # noqa: E402
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser, encode_json  # noqa: E402
from _lib_i18n import detect_cli_lang  # noqa: E402
from _lib_input import DocumentError, decode_bytes  # noqa: E402
import pr_preflight  # noqa: E402
import squash_merge  # noqa: E402
import stale_overlap_status as pr_status  # noqa: E402

CONTEXT = squash_merge.REVIEW_CONTEXT


class Area(NamedTuple):
    name: str
    path: str       # regex on the repository path
    enough: int = 20  # that many changed lines with behaviour need a review


RULES = "alert rules"  # counted in rules, not lines

#: What needs an independent review. The first match decides.
AREAS = (
    Area(RULES, r"rule-packs/rule-pack-[^/]*\.ya?ml", 1),
    Area("release", r"\.github/workflows/[^/]*(release|publish)[^/]*\.ya?ml"
                    r"|scripts/(tools/dx|ops)/[^/]*release[^/]*\.(py|sh)"),
    Area("Go components", r"components/.*\.go"),
    Area("operator tools", r"scripts/tools/(ops/.*|_lib[^/]*)\.py"),
    Area("Helm", r"helm/[^/]+/(templates/.*|values[^/]*\.ya?ml)"),
    Area("portal", r"tools/portal/src/.*\.(jsx?|tsx?)"),
)
#: Tests and generated copies of something above.
_NOT = re.compile(r"(^|/)(tests?|testdata|fixtures|files)/|(^|/)test_[^/]*$|_test\.go$|\.test\.[jt]sx?$"
                  r"|_gen\.go$")
_COMMENT = re.compile(r"#|//|/\*|\*(\s|/|$)|\{\{-? ?/\*")
#: `help="…",`: a whole string given to a name that only people read.
_PROSE = re.compile(r"""["']?(help|description|summary|runbook_url)["']?\s*[=:]\s*"""
                    r"""[fr]?(["'])((?!\2).)*\2\s*[,)]*$""")

Lines = Dict[str, List[Tuple[str, str]]]   # area name -> its changed (path, line)s with behaviour, in order


def area_of(path: str) -> Optional[Area]:
    if _NOT.search(path):
        return None
    return next((a for a in AREAS if re.fullmatch(a.path, path)), None)


def has_behaviour(line: str) -> bool:
    """Whether *line*, without its +/- mark, can change what runs."""
    text = line.strip()
    return bool(text) and not _COMMENT.match(text) and not _PROSE.match(text)


def _rules(repo_root: Path, commit: str, path: str) -> Counter:
    """The rules of *path* at *commit* without their annotations, and what
    each group sets for all of its rules (`interval`)."""
    shown = squash_merge._run_git(repo_root, "show", f"{commit}:{path}")
    if shown.returncode != 0:      # not in this commit
        return Counter()
    try:
        document = decode_bytes(shown.stdout.encode("utf-8"), fmt="yaml", name=path)
        out: Counter = Counter()
        for group in (document or {}).get("groups") or []:
            rules = group.get("rules") or []
            out[path, encode_json({k: v for k, v in group.items() if k != "rules"})] += 1
            for rule in rules:
                out[path, encode_json([group.get("name"), {
                    k: v for k, v in rule.items() if k != "annotations"}])] += 1
        return out
    except (DocumentError, AttributeError, TypeError) as exc:   # not a rule file
        raise squash_merge.StaleCheckError(f"{path} at {commit[:10]}: {exc}") from exc


def changed_lines(repo_root: Path, base: str, head: str) -> Lines:
    """What *head* changes since it left *base*, per area."""
    fork = squash_merge._git(repo_root, "merge-base", base, head).strip()
    diff = squash_merge._git(repo_root, "-c", "core.quotePath=false", "diff", "-U0", "--no-color",
                             "--no-ext-diff", "--no-renames", "--src-prefix=a/", "--dst-prefix=b/",
                             fork, head)
    out: Lines = {}
    area, path, left = None, "", 0
    for line in diff.split("\n"):
        if left == 0:
            hunk = re.match(r"@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@", line)
            if hunk:
                left = sum(1 if n is None else int(n) for n in hunk.groups())
            elif line.startswith("diff --git a/"):
                path = line[len("diff --git a/"):].rpartition(" b/")[2]
                area = area_of(path)
                if area and area.name == RULES:
                    area = None
                    old, new = _rules(repo_root, fork, path), _rules(repo_root, head, path)
                    out.setdefault(RULES, []).extend(
                        (p, mark + rule) for mark, rules in (("-", old - new), ("+", new - old))
                        for p, rule in sorted(rules.elements()))
        elif line[:1] in "+-":
            left -= 1
            if area and has_behaviour(line[1:]):
                out.setdefault(area.name, []).append((path, line))
    return out


def difference(now: Lines, then: Lines) -> Lines:
    """The lines only one of two changes has; one that moved counts as such."""
    out: Lines = {}
    for name in {*now, *then}:
        a, b = now.get(name, []), then.get(name, [])
        out[name] = [x for op, i, j, k, m in SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
                     if op != "equal" for x in a[i:j] + b[k:m]]
    return out


def needing(lines: Lines) -> List[Tuple[str, int]]:
    """[(area, its lines)] of the areas with enough lines for a review."""
    return [(a.name, n) for a in AREAS if (n := len(lines.get(a.name, []))) >= a.enough]


def said(areas: Iterable[Tuple[str, int]]) -> str:
    return ", ".join(f"{name} ({n}{'' if name == RULES else ' lines'})" for name, n in areas)


# ---- the PR ----

_MARK = re.compile(r"^<!-- independent-review(?:: ([0-9a-f]{40})|-waived: ([0-9a-f]{40}) (\S.*?)) -->\s*$", re.M)
#: The output of this script, quoted in a comment, is no review.
_QUOTED = re.compile(r"^(```+|~~~+).*?(?:^\1|\Z)", re.M | re.S)
#: Anyone may comment on a public PR; only these may say it was reviewed.
_TRUSTED = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})


def _comments(repo: str, number: int) -> List[dict]:
    out: List[dict] = []
    while True:
        batch = pr_status._read(f"repos/{repo}/issues/{number}/comments?per_page=100"
                                f"&page={len(out) // 100 + 1}")
        out += batch
        if len(batch) < 100:
            return out


def marks(comments: Iterable[dict]) -> List[Tuple[str, str]]:
    """[(commit, "" when it was reviewed, the reason when that was waived)], oldest first."""
    out = []
    for c in comments:
        if c.get("author_association") in _TRUSTED:
            for reviewed, waived, reason in _MARK.findall(
                    _QUOTED.sub("", (c.get("body") or "").replace("\r\n", "\n"))):
                out.append((reviewed or waived, reason))
    return out


def _have(repo_root: Path, repo: str, sha: str) -> bool:
    """*sha* is here, fetched when need be: a commit a force-push left behind."""
    if squash_merge._run_git(repo_root, "cat-file", "-e", f"{sha}^{{commit}}").returncode == 0:
        return True
    remote = squash_merge.remote_for(repo_root, repo)
    return squash_merge._run_git(repo_root, "fetch", "--no-tags", "-q", remote, sha).returncode == 0


def verdict(repo_root: Path, repo: str, number: int, head: str) -> Tuple[str, str]:
    """(status state, description) of a PR."""
    base = squash_merge.fetch_pr_and_base(repo_root, repo, number, pr_status.BASE, head)
    now = changed_lines(repo_root, base, head)
    need = needing(now)
    if not need:
        return "success", "Not needed: too little changed in the areas that need one"
    since = None
    for sha, waived in reversed(marks(_comments(repo, number))):
        if not _have(repo_root, repo, sha):
            continue
        try:
            rest = needing(difference(now, changed_lines(repo_root, base, sha)))
        except squash_merge.StaleCheckError as exc:   # says nothing about this PR; an older one may
            print(f"#{number}: {sha[:10]} is left out: {exc}", file=sys.stderr)
            continue
        if not rest:
            return "success", f"Waived: {waived}" if waived else f"Reviewed at {sha[:10]}"
        since = since or (sha, rest)
    if since:
        return "failure", f"Changed since {since[0][:10]}: {said(since[1])}"
    return "failure", f"Not reviewed: {said(need)}"


def report(repo_root: Path, repo: str, number: int, url: str, post: bool) -> int:
    try:
        pr = pr_status._read(f"repos/{repo}/pulls/{number}")
        if pr["state"] != "open" or pr["base"]["ref"] != pr_status.BASE:
            return EXIT_OK
        head = pr["head"]["sha"]
        try:
            state, text = verdict(repo_root, repo, number, head)
        except (RuntimeError, ValueError, KeyError) as exc:
            print(f"#{number}: no verdict: {exc}", file=sys.stderr)
            state, text = "error", "No verdict; see the run log, then re-run it"
        print(f"#{number}: {state}: {text}")
        if post:
            pr_status._post(repo, head, state, text, url, CONTEXT)
    except (RuntimeError, ValueError, KeyError) as exc:
        print(f"#{number}: {exc}", file=sys.stderr)
        return EXIT_VIOLATION
    # Posted, it is red there; a red run beside it would hold up squash_merge.py.
    return EXIT_VIOLATION if state == "error" and not post else EXIT_OK


def main(argv: Optional[Sequence[str]] = None) -> int:
    try_utf8_stdout()
    zh = detect_cli_lang() == "zh"
    ap = ToolArgumentParser(description=(
        "這個改動要不要獨立審查、審過了沒有" if zh else __doc__.split("\n\n")[0]))
    ap.add_argument("--base", default="origin/main",
                    help=("要合併進去的分支（預設：%(default)s）" if zh
                          else "what the change goes into (default: %(default)s)"))
    ap.add_argument("--since", metavar="SHA",
                    help=("只看這個已審過的 commit 之後的改動" if zh
                          else "only what changed since this reviewed commit"))
    ap.add_argument("--pr", type=int, help="PR 號碼" if zh else "a pull request instead of this branch")
    ap.add_argument("--post", action="store_true",
                    help="把結果寫成 PR 的狀態" if zh else "with --pr: post the answer as its status")
    ap.add_argument("--repo", default=GITHUB_REPO,
                    help=("owner/name（預設：%(default)s）" if zh else "owner/name (default: %(default)s)"))
    ap.add_argument("--target-url", default="",
                    help="狀態連到的網址" if zh else "what the status links to")
    args = ap.parse_args(argv)
    repo_root = pr_preflight.find_repo_root()
    if args.pr is not None:
        return report(repo_root, args.repo, args.pr, args.target_url, args.post)

    try:
        head = squash_merge._git(repo_root, "rev-parse", "HEAD").strip()
        lines = changed_lines(repo_root, args.base, head)
        if args.since:
            lines = difference(lines, changed_lines(repo_root, args.base, args.since))
    except squash_merge.StaleCheckError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    need = needing(lines)
    print(f"{'needed' if need else 'not needed'}: {said(need) or 'too little changed in the areas that need one'}")
    if need:
        names = {name for name, _ in need}
        for path in sorted({p for name in names for p, _ in lines[name]}):
            print(f"  {path}")
        print(f"After the review, comment on the PR with this line in it:\n<!-- independent-review: {head} -->")
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
