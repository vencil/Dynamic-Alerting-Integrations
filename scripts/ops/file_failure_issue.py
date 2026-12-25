#!/usr/bin/env python3
"""Open, or comment on, the one tracking issue for a workflow that failed.

The one failure reporter of the repo's workflows (#5052 PR-3). Workflows do
not call it directly: they use the composite action
.github/actions/report-scheduled-failure, which fetches this file and the two
libraries it imports and runs it. Every workflow with a `schedule:` trigger
either has a job that uses that action or is excused in lint-exemptions.toml
(scripts/tools/lint/check_scheduled_failure_report.py).

  --streak N (default 1): file only when this run and the N-1 runs of the same
      workflow on the same branch that completed before it all concluded
      `failure` or `cancelled`; otherwise say so and write nothing. A run
      whose job hit its timeout-minutes concludes `cancelled`, and the listing
      does not tell it from one a person cancelled: neither showed a pass, so
      both count, and at worst the issue comes N-1 runs early (it lists each
      run's conclusion). The streak is read from the Actions API, never kept
      anywhere.
  an open issue labelled MATCH_LABELS whose title starts with --title-prefix
      -> comment "Still failing on <date> — run: <url>" on it
  none -> open "<prefix> (<date>)" with the body read from stdin, followed by
          the run URL (and, with a streak, the runs before it) and which workflow
          opened it, labelled MATCH_LABELS + --priority (default P2)

The labels are part of the match: an outsider cannot label an issue on this
repo, so an issue they open with the same title is not picked up. The
priority is not: a person who re-prioritises the issue must not make the next
failure open a sibling. Nothing here closes an issue — a person does, once
the cause is fixed: a green run proves the next run passed, not that the
failure is understood.

Reads GITHUB_REPOSITORY, GITHUB_SERVER_URL, GITHUB_RUN_ID, GITHUB_WORKFLOW_REF
and GITHUB_REF_NAME (set by Actions) and calls `gh api` (GH_TOKEN). Exit 0
written (or the streak not reached), 2 when the environment is incomplete or
GitHub refused.

  file_failure_issue.py --title-prefix "Nightly X failed" [--streak 3] <body.md
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import subprocess
import sys

# _lib_exitcodes lives in scripts/tools/ (#3579).
sys.path.append(os.path.join(os.path.dirname(os.path.realpath(__file__)), os.pardir, "tools"))

MATCH_LABELS = ("bug", "ci")
DEFAULT_PRIORITY = "P2"
PRIORITIES = ("P0", "P1", "P2")
EXIT_ERROR = 2
#: The conclusions of an earlier run that carry a streak on.
BROKEN = frozenset({"failure", "cancelled"})


_PER_PAGE = 100
_MAX_PAGES = 20


class ApiError(Exception):
    """GitHub could not be asked, or refused."""


def _gh(args: list[str], stdin: str | None) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], input=stdin, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120, check=False)


class Api:
    """`gh api` with an injectable runner (the shape of main_red_report.Api,
    which this does not import: that module needs pyyaml, these jobs' Python
    may not have it). Stdlib only."""

    def __init__(self, repo: str, *, runner=None) -> None:
        self.repo = repo
        self._runner = runner or _gh
        self.writes: list[tuple[str, str, dict]] = []

    def get(self, path: str, **params):
        args = ["api", "-X", "GET", f"repos/{self.repo}/{path}"]
        for key, value in params.items():
            args += ["-f", f"{key}={value}"]
        return self._call(args, None, f"GET {path}")

    def write(self, method: str, path: str, body: dict):
        self.writes.append((method, path, body))
        return self._call(["api", "-X", method, f"repos/{self.repo}/{path}", "--input", "-"],
                          json.dumps(body), f"{method} {path}")

    def _call(self, args: list[str], stdin: str | None, what: str):
        try:
            proc = self._runner(args, stdin)
        except (OSError, subprocess.SubprocessError) as err:
            raise ApiError(f"{what}: gh could not run — {err}") from err
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip().splitlines()
            raise ApiError(f"{what}: gh exited {proc.returncode}"
                           + (f" — {detail[-1][:200]}" if detail else ""))
        try:
            return json.loads(proc.stdout)
        except ValueError as err:
            raise ApiError(f"{what}: the answer is not JSON — {err}") from err


def _today() -> str:
    return _dt.datetime.now(_dt.timezone.utc).date().isoformat()


def run_context(env) -> tuple[str, str, str]:
    """(owner/repo, run URL, workflow file) from the Actions environment."""
    missing = [k for k in ("GITHUB_REPOSITORY", "GITHUB_RUN_ID", "GITHUB_WORKFLOW_REF")
               if not env.get(k)]
    if missing:
        raise ApiError(f"not set: {', '.join(missing)} (run this from a workflow)")
    repo = env["GITHUB_REPOSITORY"]
    server = env.get("GITHUB_SERVER_URL") or "https://github.com"
    # owner/repo/.github/workflows/x.yaml@refs/heads/main
    wf = env["GITHUB_WORKFLOW_REF"].split("@", 1)[0].split("/", 2)[-1]
    return repo, f"{server}/{repo}/actions/runs/{env['GITHUB_RUN_ID']}", wf


def failed_streak(api: Api, *, workflow_file: str, branch: str, run_id: str,
                  streak: int) -> list[dict] | None:
    """The streak-1 completed runs before this one, when all of them failed
    (or were cancelled: see the module docstring).

    None when any of them did not (or fewer exist): the streak is not reached.
    Runs of every event count, as a red dispatch is as red as a red night."""
    need = streak - 1
    if need <= 0:
        return []
    name = workflow_file.rsplit("/", 1)[-1]
    answer = api.get(f"actions/workflows/{name}/runs", branch=branch, status="completed",
                     per_page=need + 1)
    runs = answer.get("workflow_runs") if isinstance(answer, dict) else None
    if not isinstance(runs, list):
        raise ApiError(f"GET actions/workflows/{name}/runs: no workflow_runs list")
    before = [r for r in runs if str(r.get("id")) != str(run_id)][:need]
    if len(before) < need or any(r.get("conclusion") not in BROKEN for r in before):
        return None
    return before


def file_issue(api: Api, *, title_prefix: str, body: str, run_url: str,
               workflow_file: str, server: str = "https://github.com",
               today: str | None = None, priority: str = DEFAULT_PRIORITY,
               streak_runs: list[dict] | None = None) -> str:
    """Comment on the open tracking issue or open one. Returns what was done."""
    today = today or _today()
    existing = None
    # Every page: a per-commit prefix can sit behind 100 newer open issues of
    # the same labels, and a missed match opens a duplicate.
    for page in range(1, _MAX_PAGES + 1):
        open_issues = api.get("issues", state="open", labels=",".join(MATCH_LABELS),
                              per_page=_PER_PAGE, page=page)
        if not isinstance(open_issues, list):
            raise ApiError("GET issues: the answer is not a list")
        existing = next((i for i in open_issues
                         if "pull_request" not in i
                         and str(i.get("title", "")).startswith(title_prefix)), None)
        if existing or len(open_issues) < _PER_PAGE:
            break
    else:
        raise ApiError(f"GET issues: more than {_MAX_PAGES * _PER_PAGE} open issues; refusing to guess")
    if existing:
        # This run's own report goes along: the issue's opening text describes
        # the first failure, and a later one can fail differently.
        api.write("POST", f"issues/{existing['number']}/comments",
                  {"body": f"Still failing on {today} — run: {run_url}\n\n{body.rstrip()}"})
        return f"commented on #{existing['number']}"
    lines = [body.rstrip("\n"), "", f"Run: {run_url}", ""]
    if streak_runs:
        lines += [f"No pass in {len(streak_runs) + 1} completed runs in a row; the earlier ones:"]
        lines += [f"- {r.get('created_at', '?')} {r.get('conclusion', '?')} {r.get('html_url', '?')}"
                  for r in streak_runs]
        lines += [""]
    lines += [f"Auto-opened by [{workflow_file}]({server}/{api.repo}/blob/main/{workflow_file})."]
    api.write("POST", "issues", {"title": f"{title_prefix} ({today})", "body": "\n".join(lines),
                                 "labels": [*MATCH_LABELS, priority]})
    return "opened a new issue"


def main(argv: list[str] | None = None, env=None, stdin=None, runner=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--title-prefix", required=True)
    ap.add_argument("--streak", type=int, default=1,
                    help="file only after this many completed runs in a row failed or were cancelled (default 1)")
    ap.add_argument("--priority", choices=PRIORITIES, default=DEFAULT_PRIORITY,
                    help="priority label of a newly opened issue (default P2)")
    args = ap.parse_args(argv)
    if args.streak < 1:
        print("file_failure_issue: --streak must be at least 1", file=sys.stderr)
        return EXIT_ERROR
    env = os.environ if env is None else env
    body = (stdin or sys.stdin).read()
    if not body.strip():
        print("file_failure_issue: empty body on stdin", file=sys.stderr)
        return EXIT_ERROR
    try:
        repo, run_url, wf = run_context(env)
        api = Api(repo, runner=runner)
        streak_runs = None
        if args.streak > 1:
            if not env.get("GITHUB_REF_NAME"):
                raise ApiError("not set: GITHUB_REF_NAME (a streak is counted on one branch)")
            streak_runs = failed_streak(api, workflow_file=wf, branch=env["GITHUB_REF_NAME"],
                                        run_id=env["GITHUB_RUN_ID"], streak=args.streak)
            if streak_runs is None:
                print(f"streak of {args.streak} not reached: filed nothing")
                return 0
        print(file_issue(api, title_prefix=args.title_prefix, body=body, run_url=run_url,
                         workflow_file=wf, priority=args.priority, streak_runs=streak_runs,
                         server=env.get("GITHUB_SERVER_URL") or "https://github.com"))
    except ApiError as err:
        print(f"file_failure_issue: {err}", file=sys.stderr)
        return EXIT_ERROR
    return 0


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
