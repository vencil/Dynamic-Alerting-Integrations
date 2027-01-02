#!/usr/bin/env python3
"""stale_overlap_status.py — post squash_merge.py's stale-overlap verdict as a PR status.

A PR behind main whose files main also changed since they split has checks
that ran on an older main (#4930). `make squash-merge` refuses such a PR; the
button knows nothing about it. This posts the same verdict (the rule is
`squash_merge.stale_overlap`, not restated here) as a commit status on the PR
head. It changes when main moves, not only when the PR does, which is why it
is a status written from outside and not the result of a PR job.

Usage (from .github/workflows/stale-overlap.yaml):
    python3 scripts/tools/dx/stale_overlap_status.py --pr 4439   # one PR
    python3 scripts/tools/dx/stale_overlap_status.py --all       # every open PR into main

A verdict that cannot be reached is posted as `error`, never as a pass.

Exit codes: 0 every verdict posted (a stale PR included: the status says so);
1 some PR got no verdict; 2 caller error (bad arguments, the PRs could not be
read).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple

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

CONTEXT = "Up to date where main changed the same files"
BASE = "main"
_MAX_DESCRIPTION = 140   # GitHub's limit for a status description
_MAX_ROUNDS = 5


def _read(path: str) -> Any:
    """GitHub's answer to `GET path`; RuntimeError when there is none."""
    rc, stdout, stderr = squash_merge._gh([path])
    if rc != 0:
        raise RuntimeError(stderr.strip() or f"gh api rc {rc}")
    try:
        return decode_bytes(stdout.encode("utf-8"), fmt="json", name=path)
    except DocumentError as exc:
        raise RuntimeError(f"{path}: {exc}") from exc


def _open_prs(repo: str) -> List[dict]:
    out: List[dict] = []
    page = 1
    while True:
        batch = _read(f"repos/{repo}/pulls?state=open&base={BASE}&per_page=100&page={page}")
        out += batch
        if len(batch) < 100:
            return out
        page += 1


def _main_tip(repo: str) -> str:
    return _read(f"repos/{repo}/git/ref/heads/{BASE}")["object"]["sha"]


def verdict(repo_root: Path, repo: str, number: int, head: str) -> Tuple[str, str, str]:
    """(state, description, the main commit judged against; "" if none)."""
    try:
        base = squash_merge.fetch_pr_and_base(repo_root, repo, number, BASE, head)
        behind, both = squash_merge.stale_overlap(repo_root, base, head)
    except (squash_merge.StaleCheckError, ValueError) as exc:
        print(f"#{number}: no verdict: {exc}", file=sys.stderr)
        return "error", "No verdict; see the run log, then re-run it", ""
    if both:
        print(f"#{number}: {behind} behind {BASE}, both sides changed:")
        for path in both:
            print(f"     {path}")
        text = (f"Update the branch: {behind} commit(s) behind, "
                f"{len(both)} file(s) also changed on {BASE}: {', '.join(both)}")
        return "failure", text, base
    print(f"#{number}: ok ({behind} behind {BASE}, no shared file)")
    return "success", f"{behind} commit(s) behind {BASE}, no file changed on both sides", base


def _post(repo: str, head: str, state: str, description: str, url: str,
          context: str = CONTEXT) -> None:
    if len(description) > _MAX_DESCRIPTION:
        description = description[:_MAX_DESCRIPTION - 1] + "…"
    payload = {"state": state, "context": context, "description": description}
    if url:
        payload["target_url"] = url
    rc, _, stderr = squash_merge._gh(
        ["-X", "POST", f"repos/{repo}/statuses/{head}", "--input", "-"],
        stdin=encode_json(payload))
    if rc != 0:
        raise RuntimeError(stderr.strip() or f"gh api rc {rc}")


def report(repo_root: Path, repo: str, number: int, head: str, url: str) -> bool:
    """Post the verdict for one PR head; True when one was reached.

    The last status written wins, and a PR's run and main's run overlap. So
    after posting, look whether main is still the commit judged against; if
    it moved, judge again. Whoever writes last has then seen the newest main.
    """
    for _ in range(_MAX_ROUNDS):
        state, description, base = verdict(repo_root, repo, number, head)
        _post(repo, head, state, description, url)
        if not base:
            return False
        if _main_tip(repo) == base:
            return True
    _post(repo, head, "error", f"{BASE} kept moving while this was judged; re-run it", url)
    return False


def main(argv: Optional[Sequence[str]] = None) -> int:
    try_utf8_stdout()
    zh = detect_cli_lang() == "zh"
    ap = ToolArgumentParser(description=(
        "把 squash_merge.py 的「檢查結果過期」判定寫成 PR 上的 commit status"
        if zh else __doc__.split("\n\n")[0]))
    which = ap.add_mutually_exclusive_group(required=True)
    which.add_argument("--pr", type=int, help="PR 號碼" if zh else "pull request number")
    which.add_argument("--all", action="store_true",
                       help=(f"所有對 {BASE} 開著的 PR" if zh else f"every open PR into {BASE}"))
    ap.add_argument("--repo", default=GITHUB_REPO,
                    help=("owner/name（預設：%(default)s）" if zh
                          else "owner/name (default: %(default)s)"))
    ap.add_argument("--target-url", default="",
                    help=("status 連到的網址" if zh else "what the status links to"))
    args = ap.parse_args(argv)
    repo_root = pr_preflight.find_repo_root()

    try:
        if args.all:
            prs = _open_prs(args.repo)
        else:
            pr = _read(f"repos/{args.repo}/pulls/{args.pr}")
            # Closed or retargeted since the event: nothing to say about main.
            prs = [pr] if pr["state"] == "open" and pr["base"]["ref"] == BASE else []
    except (RuntimeError, ValueError, KeyError) as exc:
        print(f"error: reading the PRs: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    failed = False
    for pr in prs:
        try:
            ok = report(repo_root, args.repo, pr["number"], pr["head"]["sha"], args.target_url)
        except (RuntimeError, ValueError, KeyError) as exc:
            print(f"#{pr['number']}: {exc}", file=sys.stderr)
            ok = False
        failed = failed or not ok
    return EXIT_VIOLATION if failed else EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
