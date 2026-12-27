"""This repository's owner/name has one source: mkdocs.yml `repo_name` (#5079).

`_github_repo.GITHUB_REPO` is the copy tools import; no other Python under
scripts/ has it as a string of its own (a URL containing it is not caught), and every `gh release` write names it —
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
PUBLISHER = REPO_ROOT / "scripts" / "tools" / "dx" / "release_publish.py"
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


def test_every_release_write_names_the_repo() -> None:
    """In the publisher, which makes them, and in the playbook, should it show one."""
    calls = [[ast.unparse(e) for e in n.elts] for n in ast.walk(parse_py_cached(PUBLISHER))
             if isinstance(n, ast.List)]
    writes = [c for c in calls if c[:2] == ["'gh'", "'release'"]]
    assert {c[2] for c in writes} == {"'create'", "'edit'"}, writes
    assert [c for c in writes if c[4:6] != ["'-R'", "GITHUB_REPO"]] == []
    text = PLAYBOOK.read_text(encoding="utf-8").replace("\\\n", " ")
    shown = re.findall(r"gh release (?:create|edit|upload|delete-asset|delete) [^`\n]+", text)
    assert [w for w in shown if f" -R {GITHUB_REPO}" not in w] == []
