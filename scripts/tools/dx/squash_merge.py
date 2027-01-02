#!/usr/bin/env python3
"""squash_merge.py — squash-merge a PR from the shell, unless its checks are stale.

What GitHub's merge button does, plus one refusal the button cannot make: a
PR that is behind main when a file changed on both sides since they split,
because its checks ran on an older main (#4930; see `stale_overlap`). For the
button, `.github/workflows/stale-overlap.yaml` shows the same verdict on the
PR.

The commit on main is `<PR title> (#N)`, whose rules the PR's required
`commitlint` check applied, and the body the repository's squash setting
gives (the PR description): this script does not compose a second one.

Usage:
    python3 scripts/tools/dx/squash_merge.py 4439            # check, do not merge
    python3 scripts/tools/dx/squash_merge.py 4439 --merge    # merge
    make squash-merge PR=4439 [MERGE=1]

Exit codes: 0 checked / merged; 1 refused (the title breaks a rule, the PR is
not mergeable, its checks are stale, or GitHub refused the merge); 2 caller
error (bad arguments, `gh` missing or failing).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _github_repo import GITHUB_REPO  # noqa: E402
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_i18n import detect_cli_lang  # noqa: E402
from _lib_input import DocumentError, decode_bytes  # noqa: E402
import pr_preflight  # noqa: E402

# GitHub's `mergeable_state` values a merge may proceed from. `clean`: every
# required check passed and nothing blocks. Anything else — `blocked`,
# `behind`, `dirty`, `unstable` (a non-required check is red), `unknown`
# (not computed yet) — is refused; re-run once it settles. One exception:
# `unstable` whose only red is the review status (`only_review_is_red`).
MERGEABLE_STATES = frozenset({"clean"})

#: The status of independent_review.py. It informs whoever merges and blocks
#: nothing, here as at the button, until the owner lists it as required.
REVIEW_CONTEXT = "Independent review"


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


class StaleCheckError(RuntimeError):
    """The stale-overlap check could not reach a verdict (git failed, no
    merge base). The merge is refused: no verdict is not a pass."""


def only_review_is_red(repo: str, head: str) -> Optional[str]:
    """What REVIEW_CONTEXT says when it is the only thing on *head* that did
    not pass; None when something else did not, or that could not be read."""
    review, ok, bad = None, ("success", "skipped", "neutral"), []
    passed = {}     # check name -> start of its newest run that passed
    for path, key in (("status", "statuses"), ("check-runs", "check_runs")):
        page, seen = 1, 0
        while True:
            rc, stdout, _ = _gh([f"repos/{repo}/commits/{head}/{path}?per_page=100&page={page}"])
            if rc != 0:
                return None
            try:
                answer = decode_bytes(stdout.encode("utf-8"), fmt="json", name=path)
            except DocumentError:
                return None
            items = answer.get(key) or []
            for item in items:
                if item.get("context") == REVIEW_CONTEXT:
                    review = None if item.get("state") in ok else item.get("description") or ""
                elif (result := item.get("state") or item.get("conclusion")) in ok:
                    name, start = item.get("name"), item.get("started_at") or ""
                    passed[name] = max(start, passed.get(name, ""))
                elif result == "cancelled":
                    bad.append(item)
                else:
                    return None
            seen += len(items)
            if seen >= answer.get("total_count", 0):
                break
            if not items:       # fewer than it says there are
                return None
            page += 1
    # A run its workflow cancelled for a newer one stays listed beside it.
    return None if any((c.get("started_at") or "") >= passed.get(c["name"], "") for c in bad) else review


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
        "從命令列 squash 合併 PR；檢查結果是在舊的 main 上跑的就拒絕（#4930）"
        if zh else __doc__.split("\n\n")[0]))
    ap.add_argument("pr", type=int, help="PR 號碼" if zh else "pull request number")
    ap.add_argument("--repo", default=GITHUB_REPO,
                    help=("owner/name（預設：%(default)s）" if zh
                          else "owner/name (default: %(default)s)"))
    ap.add_argument("--merge", action="store_true",
                    help=("驗過後真的合併（預設只檢查）" if zh
                          else "merge after the checks pass (default: check only)"))
    args = ap.parse_args(argv)
    repo_root = pr_preflight.find_repo_root()

    pr, err = _read_pr(args.repo, args.pr)
    if pr is None:
        print(f"error: reading PR #{args.pr}: {err}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    print(pr_preflight.squash_header(pr["title"], args.pr))
    if pr_preflight.check_pr_title(pr["title"], repo_root, args.pr) != EXIT_OK:
        return EXIT_VIOLATION
    base_branch = (pr.get("base") or {}).get("ref") or "main"
    if not args.merge:
        why = stale_refusal(repo_root, args.repo, args.pr, base_branch,
                            pr["head"]["sha"])
        if why:
            print(f"\n⚠️ --merge would refuse: {why}", file=sys.stderr)
        print("(checked only; add --merge to merge)", file=sys.stderr)
        return EXIT_OK

    state = pr.get("mergeable_state")
    if state == "unstable":
        review = only_review_is_red(args.repo, pr["head"]["sha"])
        if review is not None:
            print(f"⚠️ {REVIEW_CONTEXT}: {review} (shown, not blocking)", file=sys.stderr)
            state = "clean"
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
    # The title is sent, so what lands is what was checked (a one-commit PR
    # may otherwise take that commit's). No body: the repository's setting
    # gives the one the button gives.
    payload = json.dumps({"sha": pr["head"]["sha"], "merge_method": "squash",
                          "commit_title": pr_preflight.squash_header(pr["title"], args.pr)})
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
