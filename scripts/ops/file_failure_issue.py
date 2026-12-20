#!/usr/bin/env python3
"""Open, or comment on, the one tracking issue for a workflow that failed.

Used by the `Open issue on failure` step of generator-supported-scale.yaml,
nightly-vm-replay.yaml and main-commit-message.yaml (one issue per landed
commit: its title prefix carries the SHA). Each used to carry
its own copy of the same inline github-script (#5021 PR-4); the per-workflow
part is only the title prefix and the triage text, which the step passes in.

  an open issue labelled LABELS whose title starts with --title-prefix
      -> comment "Still failing on <date> — run: <url>" on it
  none -> open "<prefix> (<date>)" with the body read from stdin, followed by
          the run URL and which workflow opened it, labelled LABELS

The labels are part of the match: an outsider cannot label an issue on this
repo, so an issue they open with the same title is not picked up.

Reads GITHUB_REPOSITORY, GITHUB_SERVER_URL, GITHUB_RUN_ID and GITHUB_WORKFLOW_REF
(set by Actions) and calls `gh api` (GH_TOKEN). Exit 0 written, 2 when the
environment is incomplete or GitHub refused.

  file_failure_issue.py --title-prefix "Nightly X failed" <body.md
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

LABELS = ("bug", "ci", "P2")
EXIT_ERROR = 2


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


def file_issue(api: Api, *, title_prefix: str, body: str, run_url: str,
               workflow_file: str, server: str = "https://github.com",
               today: str | None = None) -> str:
    """Comment on the open tracking issue or open one. Returns what was done."""
    today = today or _today()
    existing = None
    # Every page: a per-commit prefix can sit behind 100 newer open issues of
    # the same labels, and a missed match opens a duplicate.
    for page in range(1, _MAX_PAGES + 1):
        open_issues = api.get("issues", state="open", labels=",".join(LABELS),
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
        api.write("POST", f"issues/{existing['number']}/comments",
                  {"body": f"Still failing on {today} — run: {run_url}"})
        return f"commented on #{existing['number']}"
    full = "\n".join([
        body.rstrip("\n"), "",
        f"Run: {run_url}", "",
        f"Auto-opened by [{workflow_file}]({server}/{api.repo}/blob/main/{workflow_file}).",
    ])
    api.write("POST", "issues", {"title": f"{title_prefix} ({today})", "body": full,
                                 "labels": list(LABELS)})
    return "opened a new issue"


def main(argv: list[str] | None = None, env=None, stdin=None, runner=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--title-prefix", required=True)
    args = ap.parse_args(argv)
    env = os.environ if env is None else env
    body = (stdin or sys.stdin).read()
    if not body.strip():
        print("file_failure_issue: empty body on stdin", file=sys.stderr)
        return EXIT_ERROR
    try:
        repo, run_url, wf = run_context(env)
        api = Api(repo, runner=runner)
        print(file_issue(api, title_prefix=args.title_prefix, body=body, run_url=run_url,
                         workflow_file=wf,
                         server=env.get("GITHUB_SERVER_URL") or "https://github.com"))
    except ApiError as err:
        print(f"file_failure_issue: {err}", file=sys.stderr)
        return EXIT_ERROR
    return 0


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
