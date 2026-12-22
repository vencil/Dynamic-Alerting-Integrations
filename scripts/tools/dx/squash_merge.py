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

Before merging it also refuses a PR that is behind main when a file changed
on both sides since they split: its checks ran on an older main (#4930; see
`stale_overlap`).

Exit codes: 0 printed / merged; 1 refused (the message breaks a rule, the
PR is not mergeable, its checks are stale, or GitHub refused the merge); 2 caller error (bad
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
from _lib_constants import GITHUB_REPO  # noqa: E402
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_i18n import detect_cli_lang  # noqa: E402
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


def _read_pr(repo: str, number: int) -> Tuple[Optional[dict], str]:
    """(the PR as GitHub returns it, "") or (None, why it could not be read)."""
    rc, stdout, stderr = _gh([f"repos/{repo}/pulls/{number}"])
    if rc != 0:
        return None, stderr.strip() or f"gh api rc {rc}"
    return json.loads(stdout), ""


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


class StaleCheckError(RuntimeError):
    """The stale-overlap check could not reach a verdict (git failed, no
    merge base). The merge is refused: no verdict is not a pass."""


_LOCAL_ENV_VARS: List[str] = []


def _git_env() -> dict:
    """The inherited environment less what would point git at another
    repository (an inherited GIT_DIR / GIT_INDEX_FILE: a git hook sets them).
    Which variables those are is git's own answer, `git rev-parse
    --local-env-vars`, not a list kept here (as `_gsvc_child.git_env`)."""
    if not _LOCAL_ENV_VARS:
        try:
            proc = subprocess.run(["git", "rev-parse", "--local-env-vars"],
                                  capture_output=True, text=True, encoding="utf-8",
                                  timeout=60, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise StaleCheckError(f"git rev-parse --local-env-vars: {exc}") from exc
        names = proc.stdout.split()
        if proc.returncode != 0 or "GIT_DIR" not in names:
            raise StaleCheckError("`git rev-parse --local-env-vars` did not list the "
                                  f"repository variables (rc {proc.returncode})")
        _LOCAL_ENV_VARS.extend(n for n in names if not n.startswith("GIT_CONFIG"))
    env = {k: v for k, v in os.environ.items() if k not in _LOCAL_ENV_VARS}
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _run_git(repo_root: Path, *args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["git", *args], cwd=repo_root, capture_output=True,
                              text=True, encoding="utf-8", timeout=300, check=False,
                              env=_git_env())
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise StaleCheckError(f"git {args[0]}: {exc}") from exc


def _git(repo_root: Path, *args: str) -> str:
    proc = _run_git(repo_root, *args)
    if proc.returncode != 0:
        raise StaleCheckError(f"git {' '.join(args[:2])}: rc {proc.returncode}: "
                              f"{proc.stderr.strip()}")
    return proc.stdout


def changed_paths(repo_root: Path, old: str, new: str) -> set:
    """Every path `git diff old new` touches. A rename or copy counts both its
    old and its new path: one side renaming a file the other side edits is
    the same file."""
    # -C --find-copies-harder: a copy of an unchanged file is reported as a
    # copy too (plain -C only looks at files the diff modified).
    fields = _git(repo_root, "diff", "--name-status", "-M", "-C", "--find-copies-harder",
                  "-z", old, new).split("\0")
    out: set = set()
    i = 0
    while i < len(fields) and fields[i]:
        n_paths = 2 if fields[i][:1] in ("R", "C") else 1
        out.update(fields[i + 1:i + 1 + n_paths])
        i += 1 + n_paths
    return out


def stale_overlap(repo_root: Path, base: str, head: str) -> Tuple[int, List[str]]:
    """(commits `base` has that `head` lacks, files both sides changed since
    their merge base). Both commits must already be in `repo_root`.

    Why (#4930): main is not protected with `strict`, so a PR may merge while
    behind, and its green checks were computed on an older main. Two PRs can
    then each pass alone and collide: both bump one chart to the same version,
    both rewrite one generated file. The checks that catch that already exist
    (chart-version-bump, the generators' `--check` hooks) — they only need to
    run on the up-to-date merge. There is no list of collision-prone files:
    git's own record of what both sides touched is the list. A file both
    changed is where a textual auto-merge happened, so that is when the PR
    must be updated and re-checked.

    Not covered: a semantic collision that shares no file (one side renames a
    function, the other adds a caller), and a merge to main landing between
    this check and the merge request. Only `strict` or a merge queue close
    those.
    """
    try:
        mb = _git(repo_root, "merge-base", base, head).strip()
    except StaleCheckError as exc:
        raise StaleCheckError(f"no merge base of main and the PR head ({exc})") from exc
    behind = int(_git(repo_root, "rev-list", "--count", f"{mb}..{base}").strip())
    if not behind:
        return 0, []
    both = changed_paths(repo_root, mb, head) & changed_paths(repo_root, mb, base)
    return behind, sorted(both)


def remote_for(repo_root: Path, repo: str) -> str:
    """The local remote that fetches `repo` (owner/name), so the check reads
    the repository `--repo` merges into, not whatever `origin` is (a fork).
    None of them -> no verdict."""
    want = repo.lower().strip("/")
    for line in _git(repo_root, "remote", "-v").splitlines():
        name, _, rest = line.partition("\t")
        url, _, kind = rest.rpartition(" ")
        if kind != "(fetch)":
            continue
        tail = url.strip().rstrip("/").lower()
        tail = tail[:-4] if tail.endswith(".git") else tail
        if tail.endswith("/" + want) or tail.endswith(":" + want):
            return name
    raise StaleCheckError(f"no git remote fetches {repo}; add one (git remote add …)")


def fetch_pr_and_base(repo_root: Path, repo: str, number: int, base_branch: str,
                      head_sha: str) -> str:
    """Fetch the PR head and the current tip of its base branch from the
    remote of `repo`; return the base tip. A shallow clone is deepened until
    the two share a merge base (a few rounds), else the check has no verdict.

    The refs are this run's own (per process) and removed afterwards: two
    runs in one clone or its worktrees do not overwrite each other's."""
    remote = remote_for(repo_root, repo)
    base_ref = f"refs/squash-merge/{os.getpid()}/base"
    head_ref = f"refs/squash-merge/{os.getpid()}/head"
    refspecs = (f"+refs/heads/{base_branch}:{base_ref}", f"+refs/pull/{number}/head:{head_ref}")
    try:
        _git(repo_root, "fetch", "--no-tags", "-q", remote, *refspecs)
        if _git(repo_root, "rev-parse", head_ref).strip() != head_sha:
            raise StaleCheckError("the PR head moved since it was read; run again")
        for _ in range(5):
            if _run_git(repo_root, "merge-base", base_ref, head_ref).returncode == 0:
                break
            if _git(repo_root, "rev-parse", "--is-shallow-repository").strip() != "true":
                break
            _git(repo_root, "fetch", "--no-tags", "-q", "--deepen=500", remote, *refspecs)
        return _git(repo_root, "rev-parse", base_ref).strip()
    finally:
        for ref in (base_ref, head_ref):
            _run_git(repo_root, "update-ref", "-d", ref)


def stale_refusal(repo_root: Path, repo: str, number: int, base_branch: str,
                  head_sha: str) -> Optional[str]:
    """Why the merge must wait for an updated, re-checked branch; None when
    it need not. Any failure to decide is a refusal."""
    try:
        base = fetch_pr_and_base(repo_root, repo, number, base_branch, head_sha)
        behind, both = stale_overlap(repo_root, base, head_sha)
    except (StaleCheckError, ValueError) as exc:
        return f"cannot tell whether the PR's checks are stale: {exc}"
    if not both:
        return None
    shown = "\n".join(f"     {p}" for p in both[:20])
    more = f"\n     … and {len(both) - 20} more" if len(both) > 20 else ""
    return (f"the PR is {behind} commit(s) behind {base_branch}, and {len(both)} file(s) "
            f"changed on both sides since they split — its checks ran on an older "
            f"{base_branch} (#4930):\n{shown}{more}\n"
            f"   Update the branch (merge {base_branch} in), let CI re-run, then merge.")


def main(argv: Optional[Sequence[str]] = None) -> int:
    try_utf8_stdout()
    zh = detect_cli_lang() == "zh"
    ap = ToolArgumentParser(description=(
        "合併 PR 的唯一路徑：組出 squash 訊息、用 commit 規則引擎驗過，再釘 PR head 合併（#4224 A6）"
        if zh else __doc__.split("\n\n")[0]))
    ap.add_argument("pr", type=int, help="PR 號碼" if zh else "pull request number")
    ap.add_argument("--repo", default=GITHUB_REPO,
                    help=("owner/name（預設：%(default)s）" if zh
                          else "owner/name (default: %(default)s)"))
    ap.add_argument("--merge", action="store_true",
                    help=("驗過後真的合併（預設只印出訊息）" if zh
                          else "merge after the checks pass (default: print only)"))
    args = ap.parse_args(argv)
    repo_root = pr_preflight.find_repo_root()

    pr, err = _read_pr(args.repo, args.pr)
    if pr is None:
        print(f"error: reading PR #{args.pr}: {err}", file=sys.stderr)
        return EXIT_CALLER_ERROR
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
    base_branch = (pr.get("base") or {}).get("ref") or "main"
    if not args.merge:
        why = stale_refusal(repo_root, args.repo, args.pr, base_branch,
                            pr["head"]["sha"])
        if why:
            print(f"\n⚠️ --merge would refuse: {why}", file=sys.stderr)
        print("\n(printed only; add --merge to merge)", file=sys.stderr)
        return EXIT_OK

    state = pr.get("mergeable_state")
    if pr.get("state") != "open" or pr.get("draft") or state not in MERGEABLE_STATES:
        print(f"❌ not merging: state={pr.get('state')} draft={pr.get('draft')} "
              f"mergeable_state={state} (needs one of {sorted(MERGEABLE_STATES)})",
              file=sys.stderr)
        return EXIT_VIOLATION
    why = stale_refusal(repo_root, args.repo, args.pr, base_branch,
                        pr["head"]["sha"])
    if why:
        print(f"❌ not merging: {why}", file=sys.stderr)
        return EXIT_VIOLATION
    # The verdict is for this head INTO this base. The merge request can pin
    # the head but not the target, so read the PR once more: a PR retargeted
    # (or pushed to) since it was read is not the one that was checked.
    now, err = _read_pr(args.repo, args.pr)
    now = now or {}
    if ((now.get("base") or {}).get("ref") or "main") != base_branch \
            or (now.get("head") or {}).get("sha") != pr["head"]["sha"]:
        print("❌ not merging: the PR's head or target changed since it was checked "
              f"({err or 'read it again'}); run again", file=sys.stderr)
        return EXIT_VIOLATION
    title, _, body = message.partition("\n\n")
    payload = json.dumps({"sha": pr["head"]["sha"], "merge_method": "squash",
                          "commit_title": title, "commit_message": body})
    rc, stdout, stderr = _gh(["-X", "PUT", f"repos/{args.repo}/pulls/{args.pr}/merge",
                              "--input", "-"], stdin=payload)
    if rc == 124:
        # Our wait ran out; GitHub may still have merged. Ask instead of guessing.
        after, _ = _read_pr(args.repo, args.pr)
        if after and after.get("merged"):
            print(f"merged: {after.get('merge_commit_sha', '?')}")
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
