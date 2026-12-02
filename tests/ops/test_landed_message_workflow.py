"""The `Landed commit message` workflow judges each landed commit on its own
(#4224 A6): its own range and the head ref of the PR GitHub links to it.

The step's real bash is lifted out of the YAML and run against a throwaway
repository, with a fake `gh` that answers `commits/<sha>/pulls` from a table.
One push of several commits must neither lend a Renovate exemption to the
others nor lose it, in either order.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/main-commit-message.yaml"
GIT_ENV = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}


def _step_script() -> str:
    doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    (step,) = [s for s in doc["jobs"]["check"]["steps"]
               if s.get("name") == "Self-Review-Pass-2 trailer"]
    return step["run"]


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


def _run_step(tmp_path: Path, commits: list[tuple[str, str, str]]) -> subprocess.CompletedProcess:
    """`commits`: (path changed, message, head ref of its PR), oldest first."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    before = _commit(repo, "README.md", "base")
    refs = {}
    for rel, msg, head_ref in commits:
        refs[_commit(repo, rel, msg)] = head_ref
    after = _git(repo, "rev-parse", "HEAD")
    # The step runs the engine by its repo-relative path.
    (repo / "scripts").symlink_to(ROOT / "scripts", target_is_directory=True)
    _git(repo, "update-index", "--assume-unchanged", "README.md")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    table = "\n".join(f'  *"/commits/{sha}/pulls"*) echo "{ref}" ;;' for sha, ref in refs.items())
    (bin_dir / "gh").write_text(
        f'#!/bin/sh\ncase "$2" in\n{table}\n  *) echo "" ;;\nesac\n', encoding="utf-8")
    (bin_dir / "gh").chmod(0o755)
    env = {**os.environ, **GIT_ENV, "BEFORE": before, "SHA": after,
           "GITHUB_REPOSITORY": "o/r", "GH_TOKEN": "x",
           "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    return subprocess.run(["bash", "-c", _step_script()], cwd=repo, env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=120)


RENOVATE_CODE = ("deploy/image.txt", "chore: bump image", "renovate/image")
DOCS_ONLY = ("docs/page.md", "docs: page", "feature/docs")
HUMAN_CODE = ("scripts_x/tool.py", "feat: change", "feature/code")


@pytest.mark.parametrize("commits", [
    [RENOVATE_CODE, DOCS_ONLY],
    [DOCS_ONLY, RENOVATE_CODE],
], ids=["renovate-then-docs", "docs-then-renovate"])
def test_each_commit_keeps_its_own_exemption(tmp_path, commits):
    proc = _run_step(tmp_path, commits)
    assert proc.returncode == 0, proc.stdout + proc.stderr


@pytest.mark.parametrize("commits", [
    [HUMAN_CODE, RENOVATE_CODE],
    [RENOVATE_CODE, HUMAN_CODE],
], ids=["human-then-renovate", "renovate-then-human"])
def test_a_renovate_exemption_is_not_lent_to_another_commit(tmp_path, commits):
    proc = _run_step(tmp_path, commits)
    assert proc.returncode != 0, proc.stdout + proc.stderr
