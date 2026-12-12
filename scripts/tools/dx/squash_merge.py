#!/usr/bin/env python3
"""squash_merge.py — the one merge path: compose the squash message, check
it with the commit-message engine, then merge pinned to the PR head (#4224 A6).

Why a script: the PR's required `commitlint` check reads the title and the
commits, but the message that lands on main is written at merge time, and
nothing checked it. Over 1000 main commits 50 broke the rules their PR had
passed, and #4333 landed without the Self-Review-Pass-2 trailer 13 of its 17
commits carried — the merger typed a new message. Here the message is a
function of the PR, and the same engine (pr_preflight.py) judges it before
anything is sent. `.github/workflows/main-commit-message.yaml` re-checks what
landed, for merges that go around this script.

The message:
  header    `<PR title> (#N)` — what GitHub's own squash header looks like
  body      the body of each of the branch's own commits (the first-parent
            line from the head; see `branch_messages`), oldest first, merge
            commits skipped; with more than one, each is introduced by
            `* <its header>`
  trailers  every distinct trailer line of every commit, in first-seen
            order, as ONE contiguous block at the bottom (git keeps only the
            bottom paragraph as trailers; two blocks would drop the upper)

Usage:
    python3 scripts/tools/dx/squash_merge.py 4439            # print, do not merge
    python3 scripts/tools/dx/squash_merge.py 4439 --merge    # merge
    make squash-merge PR=4439 [MERGE=1]

Exit codes: 0 printed / merged; 1 refused (the message breaks a rule, the
PR is not mergeable, or GitHub refused the merge); 2 caller error (bad
arguments, `gh` missing or failing).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_validation import detect_cli_lang  # noqa: E402
import pr_preflight  # noqa: E402

# GitHub's `mergeable_state` values a merge may proceed from. `clean`: every
# required check passed and nothing blocks. Anything else — `blocked`,
# `behind`, `dirty`, `unstable` (a non-required check is red), `unknown`
# (not computed yet) — is refused; re-run once it settles.
MERGEABLE_STATES = frozenset({"clean"})

# (key, value) as git's trailer parser prints them: `Key: value`.
Trailer = Tuple[str, str]


def parse_trailers(message: str) -> List[Trailer]:
    """The trailers git recognises in `message` (its own parser, so the
    contiguous-bottom-paragraph rule is git's, not a regex's).

    `--no-divider`: read them as the gates do (`git log %(trailers)`), which
    does not treat a `---` body line as a patch divider. Without it a trailer
    below such a line is invisible here though the gate sees it.
    """
    proc = subprocess.run(
        ["git", "interpret-trailers", "--parse", "--no-divider"],
        input=message, capture_output=True, text=True, encoding="utf-8",
        timeout=10, check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git interpret-trailers failed: {proc.stderr.strip()}")
    out: List[Trailer] = []
    for line in proc.stdout.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            out.append((key.strip(), value.strip()))
    return out


def _split(message: str, trailers: Sequence[Trailer]) -> Tuple[str, str]:
    """(header, body without the trailer block) of one commit message."""
    lines = message.strip("\n").splitlines()
    header = lines[0] if lines else ""
    rest = lines[1:]
    if trailers:
        # The bottom paragraph holds the trailers git parsed. Git also accepts
        # a paragraph that mixes prose with known trailers, so drop only the
        # lines that ARE parsed trailers and keep any prose beside them.
        # Compare in git's normal form: `Key:value`, `Key:  value` and a value
        # folded onto whitespace-led lines all parse to `Key: value`.
        parsed = set(trailers)
        start = len(rest)
        while start and rest[start - 1].strip():
            start -= 1
        kept: List[str] = []
        i = start
        while i < len(rest):
            line, j = rest[i], i + 1
            while j < len(rest) and rest[j][:1] in (" ", "\t"):
                j += 1   # folded continuation of this line
            key, sep, value = line.partition(":")
            unfolded = " ".join([value.strip()] + [c.strip() for c in rest[i + 1:j]])
            if not (sep and (key.strip(), unfolded.strip()) in parsed):
                kept.extend(rest[i:j])
            i = j
        rest = rest[:start] + kept
    return header, "\n".join(rest).strip("\n")


def compose(title: str, number: int, messages: Sequence[str],
            trailers_of: Callable[[str], List[Trailer]] = parse_trailers) -> str:
    """PURE but for `trailers_of`. The full squash message for PR `number`.

    `messages` are the PR's commit messages, oldest first. A commit whose
    HEADER the engine skips (merge / revert / fixup) contributes no body — a
    `Merge branch 'main'` body is not part of the change — but its trailers
    still count: a `Self-Review-Pass-2` on a fixup commit satisfied the PR's
    gate and must reach main. The header alone decides, so a body line that
    happens to start with `Merge branch` does not drop an ordinary commit.
    """
    skipped = [pr_preflight.is_skipped_commit(pr_preflight._first_nonempty_line(m))
               for m in messages]
    n_kept = skipped.count(False)
    parts: List[str] = []
    seen: List[Trailer] = []
    for msg, skip in zip(messages, skipped):
        trailers = trailers_of(msg)
        for t in trailers:
            if t not in seen:
                seen.append(t)
        if skip:
            continue
        header, body = _split(msg, trailers)
        if n_kept > 1:
            parts.append(f"* {header}" + (f"\n\n{body}" if body else ""))
        elif body:
            parts.append(body)
    out = pr_preflight.squash_header(title, number)
    if parts:
        out += "\n\n" + "\n\n".join(parts)
    if seen:
        out += "\n\n" + "\n".join(f"{k}: {v}" for k, v in seen)
    return out + "\n"


def problems(message: str, repo_root: Path) -> List[str]:
    """What the engine says about `message`, plus whether git still reads
    every trailer line as a trailer once composed. Empty = fine."""
    found: List[str] = []
    with tempfile.NamedTemporaryFile("w", suffix=".txt", encoding="utf-8",
                                     newline="\n", delete=False) as fh:
        fh.write(message)
        path = fh.name
    try:
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", os.path.join(_THIS_DIR, "pr_preflight.py"),
             "--check-commit-msg", path],
            capture_output=True, text=True, encoding="utf-8", timeout=60,
            cwd=repo_root, check=False,
        )
    finally:
        os.unlink(path)
    if proc.returncode != 0:
        found.append((proc.stderr or proc.stdout).strip())
    return found


def _gh(args: Sequence[str], stdin: Optional[str] = None) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(["gh", "api", *args], input=stdin, capture_output=True,
                              text=True, encoding="utf-8", timeout=120, check=False)
    except FileNotFoundError:
        return 127, "", "gh not found on PATH"
    except subprocess.TimeoutExpired:
        return 124, "", "gh api timed out"
    return proc.returncode, proc.stdout, proc.stderr


def _pr_commits(repo: str, number: int) -> List[dict]:
    """Every commit GitHub lists for the PR (pages of 100; GitHub lists at
    most 250 commits per PR), as returned: `sha`, `parents`, `commit`."""
    out: List[dict] = []
    for page in range(1, 4):
        rc, stdout, stderr = _gh([f"repos/{repo}/pulls/{number}/commits?per_page=100&page={page}"])
        if rc != 0:
            raise RuntimeError(stderr.strip() or f"gh api rc {rc}")
        batch = json.loads(stdout)
        out += batch
        if len(batch) < 100:
            break
    return out


def branch_messages(commits: Sequence[dict], head_sha: str) -> List[str]:
    """PURE. The messages of the branch's own commits, oldest first: the
    first-parent line from `head_sha` back to where it leaves the PR's list.

    GitHub's PR list also holds whatever a merge's SECOND parent brought in,
    and that is never the branch's own work: a `git merge main` brings base
    (already excluded), and a merge that joins an old, already-squashed tip
    of the same branch brings commits whose squash is on main already — their
    bodies and trailers would land on main a second time under this PR.
    Measured on #4464: 3 of the 15 composed bullets were such commits.
    """
    by_sha = {c["sha"]: c for c in commits}
    line: List[str] = []
    sha: Optional[str] = head_sha
    while sha in by_sha:
        c = by_sha[sha]
        line.append(c["commit"]["message"])
        parents = c.get("parents") or []
        sha = parents[0]["sha"] if parents else None
    return list(reversed(line))


def main(argv: Optional[Sequence[str]] = None) -> int:
    try_utf8_stdout()
    zh = detect_cli_lang() == "zh"
    ap = ToolArgumentParser(description=(
        "合併 PR 的唯一路徑：組出 squash 訊息、用 commit 規則引擎驗過，再釘 PR head 合併（#4224 A6）"
        if zh else __doc__.split("\n\n")[0]))
    ap.add_argument("pr", type=int, help="PR 號碼" if zh else "pull request number")
    ap.add_argument("--repo", default="vencil/Dynamic-Alerting-Integrations",
                    help=("owner/name（預設：%(default)s）" if zh
                          else "owner/name (default: %(default)s)"))
    ap.add_argument("--merge", action="store_true",
                    help=("驗過後真的合併（預設只印出訊息）" if zh
                          else "merge after the checks pass (default: print only)"))
    args = ap.parse_args(argv)
    repo_root = pr_preflight.find_repo_root()

    rc, stdout, stderr = _gh([f"repos/{args.repo}/pulls/{args.pr}"])
    if rc != 0:
        print(f"error: reading PR #{args.pr}: {stderr.strip()}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    pr = json.loads(stdout)
    try:
        commits = _pr_commits(args.repo, args.pr)
    except (RuntimeError, ValueError, KeyError) as exc:
        print(f"error: reading the PR's commits: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    # GitHub lists at most 250 commits per PR and says nothing past that: a
    # message composed from a partial list would silently drop the rest, so
    # nothing is composed from one.
    if len(commits) != pr.get("commits"):
        print(f"❌ read {len(commits)} commit(s) of the PR's {pr.get('commits')}; "
              "the squash message would miss the rest — merge by hand", file=sys.stderr)
        return EXIT_VIOLATION
    messages = branch_messages(commits, pr["head"]["sha"])
    try:
        message = compose(pr["title"], args.pr, messages)
    except (RuntimeError, ValueError, KeyError) as exc:
        print(f"error: composing the message: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    print(message, end="")
    found = problems(message, repo_root)
    if found:
        print("\n❌ the composed message breaks the commit rules:", file=sys.stderr)
        for f in found:
            print(f"   {f}", file=sys.stderr)
        return EXIT_VIOLATION
    if not args.merge:
        print("\n(printed only; add --merge to merge)", file=sys.stderr)
        return EXIT_OK

    state = pr.get("mergeable_state")
    if pr.get("state") != "open" or pr.get("draft") or state not in MERGEABLE_STATES:
        print(f"❌ not merging: state={pr.get('state')} draft={pr.get('draft')} "
              f"mergeable_state={state} (needs one of {sorted(MERGEABLE_STATES)})",
              file=sys.stderr)
        return EXIT_VIOLATION
    title, _, body = message.partition("\n\n")
    payload = json.dumps({"sha": pr["head"]["sha"], "merge_method": "squash",
                          "commit_title": title, "commit_message": body})
    rc, stdout, stderr = _gh(["-X", "PUT", f"repos/{args.repo}/pulls/{args.pr}/merge",
                              "--input", "-"], stdin=payload)
    if rc == 124:
        # Our wait ran out; GitHub may still have merged. Ask instead of guessing.
        rc2, out2, _ = _gh([f"repos/{args.repo}/pulls/{args.pr}"])
        if rc2 == 0 and json.loads(out2).get("merged"):
            print(f"merged: {json.loads(out2).get('merge_commit_sha', '?')}")
            return EXIT_OK
        print(f"❌ the merge request timed out and the outcome is unknown; check with "
              f"`gh api repos/{args.repo}/pulls/{args.pr} --jq .merged`", file=sys.stderr)
        return EXIT_VIOLATION
    if rc != 0:
        # A head that moved since it was read lands here (409): nothing merged.
        print(f"❌ GitHub refused the merge: {stderr.strip()}", file=sys.stderr)
        return EXIT_VIOLATION
    print(f"merged: {json.loads(stdout).get('sha', '?')}")
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
