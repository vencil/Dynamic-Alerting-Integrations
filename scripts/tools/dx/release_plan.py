#!/usr/bin/env python3
"""release_plan.py — may main be released now, and under which number (ADR-505).

The first job of release.yaml. It writes nothing but `version=` to
$GITHUB_OUTPUT. It answers, for the commit the run was started on:

  1. the run is on main;
  2. the `release` environment asks a person and admits only main. GitHub
     creates a missing environment on first use, with no protection at all, so
     without this check a deleted environment would publish unasked;
  3. every check of .github/required-checks.yaml that runs on a push to main
     succeeded on this commit. Still running is a failure too: start again
     when it is done;
  4. no `image-caveat` marker is left. Such a note says what the last released
     image lacks, and this release makes every one of them false;
  5. the version: this UTC month's first number that no git tag, image or
     chart holds. A run that stopped half way leaves its number behind in the
     registry, and that number is skipped, never finished by another build.

`--rehearsal` (the weekly run, which publishes nothing) prints what 2–4 found
and goes on; it still stops when it cannot ask.

Needs `gh` with $GH_TOKEN (actions: read, checks: read), $GITHUB_SHA,
$GITHUB_REF, $REGISTRY_USERNAME / $REGISTRY_PASSWORD.

Exit: 0 go; 1 not now, every reason listed; 2 could not ask.
"""
from __future__ import annotations

import datetime
import os
import sys
from pathlib import Path
from typing import Dict, List, Optional

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
import _lib_exitcodes  # noqa: E402
from _lib_exitcodes import (  # noqa: E402
    EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION, ToolArgumentParser)
from _lib_compat import try_utf8_stdout, workflow_command  # noqa: E402
from _lib_i18n import i18n_text  # noqa: E402
from _lib_output import exit_on_output_write_error, write_operator_output  # noqa: E402
from _lib_yaml_strict import strict_safe_load  # noqa: E402
from _github_repo import GITHUB_REPO  # noqa: E402
from lint.check_image_caveats import iter_markers  # noqa: E402
import release_publish as rp  # noqa: E402

REPO_ROOT = Path(_THIS_DIR).resolve().parents[2]
REQUIRED_CHECKS = REPO_ROOT / ".github" / "required-checks.yaml"
#: Required checks that no push to main runs, so no release can wait for them.
#: Held to the workflows by tests/dx/test_release_plan.py.
PR_ONLY_CHECKS = frozenset({"commitlint"})
ENVIRONMENT = "release"
#: More numbers than one month can burn; past it something is wrong.
MAX_N = 200


def _api(path: str):
    return rp._json(rp._run(["gh", "api", f"repos/{GITHUB_REPO}/{path}"], timeout=120),
                    f"gh api {path}")


def environment_problems() -> List[str]:
    try:
        env = _api(f"environments/{ENVIRONMENT}")
    except rp.CallerError as exc:
        if "HTTP 404" in str(exc):
            return [f"environment `{ENVIRONMENT}` does not exist: GitHub would create it without "
                    "protection. Create it under Settings → Environments"]
        raise
    rules = env.get("protection_rules") if isinstance(env, dict) else None
    if not isinstance(rules, list):
        raise rp.CallerError(f"environment `{ENVIRONMENT}` answered without protection_rules")
    problems = []
    if not any(r.get("type") == "required_reviewers" and r.get("reviewers") for r in rules):
        problems.append(f"environment `{ENVIRONMENT}` has no required reviewer")
    if not isinstance(env.get("deployment_branch_policy"), dict):
        problems.append(f"environment `{ENVIRONMENT}` admits every branch: limit it to main")
        return problems
    listed = _api(f"environments/{ENVIRONMENT}/deployment-branch-policies")
    names = [p.get("name") for p in listed.get("branch_policies", [])] \
        if env["deployment_branch_policy"].get("custom_branch_policies") else ["<protected branches>"]
    if names != ["main"]:
        problems.append(f"environment `{ENVIRONMENT}` admits {names}, not only main")
    return problems


def required_on_main() -> List[str]:
    doc = strict_safe_load(REQUIRED_CHECKS.read_text(encoding="utf-8"))
    return [r["name"] for r in doc["required"]
            if not r.get("pending") and r["name"] not in PR_ONLY_CHECKS]


def check_problems(sha: str) -> List[str]:
    runs: Dict[str, List[str]] = {}
    for page in range(1, 11):
        got = _api(f"commits/{sha}/check-runs?per_page=100&page={page}")
        batch = got.get("check_runs") if isinstance(got, dict) else None
        if not isinstance(batch, list):
            raise rp.CallerError("check-runs answered without check_runs")
        for run in batch:
            if (run.get("app") or {}).get("slug") == "github-actions":
                runs.setdefault(run["name"], []).append(run.get("conclusion") or run.get("status"))
        if len(batch) < 100:
            break
    return [f"check `{name}` on {sha[:9]}: {', '.join(runs.get(name, [])) or 'no finished run'}"
            for name in required_on_main()
            if not runs.get(name) or set(runs[name]) != {"success"}]


def head_problems(sha: str) -> List[str]:
    """`Re-run all jobs` on an old run starts here again with the OLD commit: it
    would get a new number and become `latest` over a release made after it."""
    head = rp.main_head()
    return [] if head == sha else [
        f"main has moved on: this run is on {sha[:9]}, main is on {head[:9]}; start a new run"]


def caveat_problems(root: Path) -> List[str]:
    where = sorted({str(path) for path, _line in iter_markers(root)})
    return [f"{len(where)} file(s) still carry an image-caveat marker, which this release makes "
            f"false: {', '.join(where[:5])}{' …' if len(where) > 5 else ''}"] if where else []


def next_version(today: datetime.date, timeout: float) -> str:
    done = rp.released_versions()
    month = f"{today.year}.{today.month}."
    taken = [rp.order(v)[2] for v in done if v.startswith(month)]
    for n in range(max(taken, default=-1) + 1, MAX_N):
        version = f"{month}{n}"
        held = [ref for ref in rp.published_names(version).values()
                if rp.manifest_at(ref, timeout) is not None]
        if not held:
            return version
        print(f"   {version} is skipped: an earlier run stopped after writing {', '.join(held)}")
    raise rp.CallerError(f"no free number under {month}{MAX_N}")


@exit_on_output_write_error
def main(argv: Optional[List[str]] = None) -> int:
    try_utf8_stdout()
    parser = ToolArgumentParser(description=i18n_text(
        "判斷 main 現在能不能發布，並算出版號。",
        "Decide whether main may be released now, and under which version."))
    parser.add_argument("--rehearsal", action="store_true",
                        help=i18n_text("演練：列出問題但不因此停止", "list the problems and go on"))
    parser.add_argument("--timeout", type=float, default=30.0,
                        help=i18n_text("每個 registry 請求的逾時秒數", "seconds per registry request"))
    args = parser.parse_args(argv)
    sha, ref = os.environ.get("GITHUB_SHA", ""), os.environ.get("GITHUB_REF", "")
    if not sha:
        workflow_command("error", "$GITHUB_SHA is not set", file=sys.stderr)
        return EXIT_CALLER_ERROR
    if ref != rp.RELEASE_REF:
        workflow_command("error", f"a release runs on {rp.RELEASE_REF}, not {ref!r}", file=sys.stderr)
        return EXIT_VIOLATION
    try:
        problems = environment_problems() + head_problems(sha) + check_problems(sha) + caveat_problems(REPO_ROOT)
        for problem in problems:
            workflow_command("warning" if args.rehearsal else "error", problem)
        if problems and not args.rehearsal:
            return EXIT_VIOLATION
        version = next_version(datetime.datetime.now(datetime.timezone.utc).date(), args.timeout)
    except (rp.CallerError, rp.registry.NoAnswer, OSError) as exc:
        workflow_command("error", exc, file=sys.stderr)
        return EXIT_CALLER_ERROR
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        write_operator_output(output, f"version={version}\n", flag=None, append=True)
    print(f"{version} from {sha}{' (rehearsal)' if args.rehearsal else ''}")
    return EXIT_OK


if __name__ == "__main__":
    _lib_exitcodes.run(main)
