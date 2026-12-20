"""The `Landed commit message` workflow (#4224 A6) on a push to main.

main takes one squash commit per push; the job fails loudly on anything else
and judges that one commit with the head ref of the PR GitHub links to it.

The job's real bash steps are lifted out of the YAML and run in order, as
Actions runs them (the first failing step ends the job), against a throwaway
repository with a fake `gh` answering `commits/<sha>/pulls` from a table.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from _platform_fs import symlink_or_skip
from _workflow_steps import load_workflow

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/main-commit-message.yaml"
GIT_ENV = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}


def _step_scripts() -> list[str]:
    """The checking steps; the `if: failure()` issue step is pinned apart."""
    doc = load_workflow(WORKFLOW)
    return [s["run"] for s in doc["jobs"]["check"]["steps"]
            if "run" in s and "if" not in s]


def test_a_failure_files_its_own_issue_per_commit() -> None:
    """Sticky (#5052 B8): the landed commit stays on main, so its report must
    not be cleared by the next green push the way main-red-detector's
    newest-run verdict is. The workflow files one issue per commit through
    .github/actions/report-scheduled-failure (file_failure_issue.py, which
    never closes one) and is not watched by main-red-detector."""
    job = load_workflow(WORKFLOW)["jobs"]["check"]
    last = job["steps"][-1]
    assert last.get("if") == "failure()", last
    assert last["uses"] == "./.github/actions/report-scheduled-failure"
    assert last["with"]["title-prefix"].endswith("${{ github.sha }}"), "the issue is keyed by commit"
    assert job["permissions"].get("issues") == "write"
    conditional = [s for s in job["steps"] if "if" in s]
    assert conditional == job["steps"][-2:], "only the two failure steps are conditional"
    fetch = job["steps"][-2]
    # A checkout that failed leaves no action: the step before fetches its
    # directory alone (the action fetches the script and its libraries).
    assert fetch["if"] == ("failure() && "
                           "hashFiles('.github/actions/report-scheduled-failure/action.yml') == ''")
    assert fetch["uses"].startswith("actions/checkout@")
    assert fetch["with"]["sparse-checkout"] == ".github/actions/report-scheduled-failure"
    assert fetch["with"]["persist-credentials"] is False
    detector = load_workflow(ROOT / ".github/workflows/main-red-detector.yml")
    name = load_workflow(WORKFLOW)["name"]
    assert name not in detector["on"]["workflow_run"]["workflows"]


# How Actions runs a `run:` step with the default bash shell: its own process,
# `-e` and `pipefail` on. ⛔ Not `( step ) || exit $?` in one script — bash
# ignores `set -e` inside a subshell on the left of `||`, so a failure in the
# middle of a step would read as success.
_BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(_BASH is None, reason="bash not on PATH")
ACTIONS_BASH = [_BASH or "bash", "--noprofile", "--norc", "-eo", "pipefail", "-c"]


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True,
                          text=True, encoding="utf-8", timeout=30,
                          env={**os.environ, **GIT_ENV}).stdout.strip()


def _commit(repo: Path, rel: str, msg: str) -> str:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"{msg}\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", msg)
    return _git(repo, "rev-parse", "HEAD")


def _run_job(tmp_path: Path, commits: list[tuple[str, str, str]],
             before: str | None = None, gh_fails: bool = False) -> subprocess.CompletedProcess:
    """`commits`: (path changed, message, head ref of its PR), oldest first."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    before_ref = _commit(repo, "README.md", "base")
    refs = {}
    for rel, msg, head_ref in commits:
        refs[_commit(repo, rel, msg)] = head_ref
    after = _git(repo, "rev-parse", "HEAD")
    # The step runs the engine by its repo-relative path.
    symlink_or_skip(ROOT / "scripts", repo / "scripts", target_is_directory=True)
    _git(repo, "update-index", "--assume-unchanged", "README.md")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # The real endpoint lists every PR whose head contains the commit, open
    # ones included: an open Renovate PR comes FIRST here, the PR the commit
    # was merged from second. The fake applies the step's own `--jq` filter,
    # so the selection is exercised, not assumed.
    responses = tmp_path / "pulls"
    responses.mkdir()
    for sha, ref in refs.items():
        (responses / sha).write_text(json.dumps([
            {"number": 1, "state": "open", "merge_commit_sha": "f" * 40,
             "head": {"ref": "renovate/decoy"}},
            {"number": 2, "state": "closed", "merge_commit_sha": sha,
             "head": {"ref": ref}},
        ]), encoding="utf-8")
    gh = ('#!/bin/sh\necho "HTTP 502" >&2\nexit 1\n' if gh_fails else
          f'#!/bin/sh\n# gh api <path> --jq <filter>\n'
          f'sha=$(echo "$2" | sed -n "s#.*/commits/\\([0-9a-f]*\\)/pulls#\\1#p")\n'
          f'f="{responses}/$sha"\n[ -f "$f" ] || {{ echo "[]" | jq -r "$4"; exit 0; }}\n'
          f'jq -r "$4" "$f"\n')
    (bin_dir / "gh").write_text(gh, encoding="utf-8")
    (bin_dir / "gh").chmod(0o755)
    env = {**os.environ, **GIT_ENV, "BEFORE": before_ref if before is None else before,
           "SHA": after,
           "GITHUB_REPOSITORY": "o/r", "GH_TOKEN": "x",
           "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    out, proc = "", None
    for script in _step_scripts():   # the first failing step ends the job
        proc = subprocess.run([*ACTIONS_BASH, script], cwd=repo, env=env,
                              capture_output=True, text=True, encoding="utf-8",
                              timeout=120)
        out += proc.stdout + proc.stderr
        if proc.returncode != 0:
            break
    return subprocess.CompletedProcess(proc.args, proc.returncode, out, "")


PASS2 = "\n\nSelf-Review-Pass-2: mutant turned red"
RENOVATE_CODE = ("deploy/image.txt", "chore: bump image", "renovate/image")
DOCS_ONLY = ("docs/page.md", "docs: page", "feature/docs")
HUMAN_CODE = ("scripts_x/tool.py", "feat: change", "feature/code")
HUMAN_CODE_REVIEWED = ("scripts_x/tool.py", "feat: change" + PASS2, "feature/code")


@pytest.mark.parametrize("commit, ok", [
    (RENOVATE_CODE, True),         # exempt by its PR's head ref
    (DOCS_ONLY, True),             # exempt as documentation
    (HUMAN_CODE_REVIEWED, True),
    (HUMAN_CODE, False),           # code, no trailer, not Renovate
], ids=["renovate", "docs-only", "reviewed", "unreviewed"])
def test_one_landed_commit_is_judged_with_its_prs_head_ref(tmp_path, commit, ok):
    proc = _run_job(tmp_path, [commit])
    assert (proc.returncode == 0) is ok, proc.stdout + proc.stderr


@pytest.mark.parametrize("commits", [
    [RENOVATE_CODE, DOCS_ONLY],
    [HUMAN_CODE_REVIEWED, ("scripts_x/other.py",) + HUMAN_CODE_REVIEWED[1:]],
], ids=["renovate-and-docs", "two-reviewed"])
def test_more_than_one_commit_per_push_fails_loudly(tmp_path, commits):
    """Squash-only: two commits in one push is itself the violation."""
    proc = _run_job(tmp_path, commits)
    assert proc.returncode != 0
    assert "one squash commit per push" in proc.stdout + proc.stderr


@pytest.mark.parametrize("before", ["deadbeef" * 5, "0" * 40], ids=["gone", "all-zero"])
def test_a_range_that_cannot_be_listed_fails_closed(tmp_path, before):
    """`git rev-list` fails; the step stops there under `-e` — it does not
    reach the count comparison with an empty count."""
    proc = _run_job(tmp_path, [HUMAN_CODE_REVIEWED], before=before)
    assert proc.returncode != 0, proc.stdout
    assert "Invalid revision range" in proc.stdout or "bad revision" in proc.stdout, proc.stdout
    assert "commit(s); main takes" not in proc.stdout


def test_a_failing_pr_lookup_fails_the_job(tmp_path):
    """No answer about the PR is not an answer that grants no exemption — and
    not a pass either."""
    proc = _run_job(tmp_path, [HUMAN_CODE_REVIEWED], gh_fails=True)
    assert proc.returncode != 0, proc.stdout
    assert "HTTP 502" in proc.stdout
