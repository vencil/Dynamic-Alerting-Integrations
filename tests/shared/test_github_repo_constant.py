"""This repository's owner/name has one source: mkdocs.yml `repo_name` (#5079).

`_github_repo.GITHUB_REPO` is the copy tools import; no other Python under
scripts/ has it as a string of its own (a URL containing it is not caught), and the release playbook's `gh release` writes name it —
without -R, gh picks a repository from GH_REPO, `gh repo set-default` or the
remotes.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from _github_repo import GITHUB_REPO
from _pysource import parse_py_cached

REPO_ROOT = Path(__file__).resolve().parents[2]
PLAYBOOK = REPO_ROOT / "docs" / "internal" / "github-release-playbook.md"


def test_the_constant_is_mkdocs_repo_name() -> None:
    text = (REPO_ROOT / "mkdocs.yml").read_text(encoding="utf-8")
    assert re.findall(r"^repo_name: (\S+)$", text, re.M) == [GITHUB_REPO]
    assert re.findall(r"^repo_url: (\S+)$", text, re.M) == [f"https://github.com/{GITHUB_REPO}"]


def test_no_other_script_spells_the_repo() -> None:
    source = REPO_ROOT / "scripts" / "tools" / "dx" / "_github_repo.py"
    files = sorted((REPO_ROOT / "scripts").rglob("*.py"))
    assert source in files
    spelled = [f"{p.relative_to(REPO_ROOT)}:{n.lineno}" for p in files if p != source
               for n in ast.walk(parse_py_cached(p))
               if isinstance(n, ast.Constant) and n.value == GITHUB_REPO]
    assert not spelled, f"import _github_repo.GITHUB_REPO instead: {spelled}"


def test_the_playbook_release_writes_name_the_repo_and_the_tag() -> None:
    text = PLAYBOOK.read_text(encoding="utf-8").replace("\\\n", " ")
    # A command with its argument, in a code block or inline; a bare mention
    # (`gh release create`) tells nobody what to run.
    writes = re.findall(r"gh release (?:create|edit|upload|delete-asset|delete) [^`\n]+", text)
    assert {w.split()[2] for w in writes} >= {"create", "edit", "upload"}, writes
    assert [w for w in writes if f" -R {GITHUB_REPO}" not in w] == []
    assert [w for w in writes if w.split()[2] == "create" and " --verify-tag" not in w] == []
