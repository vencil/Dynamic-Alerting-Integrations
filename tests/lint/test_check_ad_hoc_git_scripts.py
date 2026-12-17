"""check_ad_hoc_git_scripts.py: exemptions and their scope (#4887).

The finding is the file, so the lint declares ``whole_file=True`` and an
entry without ``match`` excuses one script. ``in_exemption_scope`` is the
predicate both scans select with; ``check_lint_exemptions.py`` refuses an
entry it answers False for, which is what makes an entry for a deleted,
moved or renamed script go away.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "tools", "lint"))

import _lint_exemptions  # noqa: E402
import check_ad_hoc_git_scripts as adhoc  # noqa: E402

FILES = ["_commit.ps1", "docs/x.BAT", "scripts/ops/ok.bat", "tools/y.cmd",
         "build/z.bat", "node_modules/a/b.ps1", "notes.md", "w.bat.txt"]


def _tree(root: Path) -> None:
    (root / ".git").mkdir()
    for rel in FILES:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("@echo off\r\n", encoding="utf-8")


def _drive(monkeypatch, tmp_path, toml="", argv=("--full-scan",)):
    _tree(tmp_path)
    monkeypatch.setattr(adhoc, "find_repo_root", lambda: tmp_path)
    monkeypatch.setattr(_lint_exemptions, "load_exemptions",
                        lambda root: _lint_exemptions.parse_exemptions(toml))
    monkeypatch.setattr(sys, "argv", ["prog", *argv])
    return adhoc.main()


def _entry(path):
    return (f'[[exemption]]\nlint = "ad-hoc-git-scripts"\npath = "{path}"\n'
            'reason = "vendored installer, run by hand"\n')


def test_the_exemption_scope_is_what_both_scans_report(tmp_path, monkeypatch):
    _tree(tmp_path)
    full = sorted(p.as_posix() for p in adhoc.scan_full(tmp_path))
    monkeypatch.setattr(adhoc, "diff_changed_paths", lambda base, repo: FILES)
    diff = sorted(p.as_posix() for p in adhoc.scan_diff(tmp_path, "origin/main"))
    scoped = sorted(rel for rel in FILES if adhoc.in_exemption_scope(rel))
    assert full == diff == scoped == ["_commit.ps1", "docs/x.BAT"]


def test_a_whole_file_entry_excuses_that_script_only(monkeypatch, tmp_path, capsys):
    assert _drive(monkeypatch, tmp_path, _entry("docs/x.BAT")) == 1
    captured = capsys.readouterr()
    assert "EXEMPT docs/x.BAT — vendored installer, run by hand" in captured.out
    assert "_commit.ps1" in captured.err and "docs/x.BAT" not in captured.err


def test_every_script_exempted_is_ok(monkeypatch, tmp_path):
    toml = _entry("_commit.ps1") + "\n" + _entry("docs/x.BAT")
    assert _drive(monkeypatch, tmp_path, toml) == 0


def test_an_invalid_exemption_file_is_rc2(monkeypatch, tmp_path, capsys):
    assert _drive(monkeypatch, tmp_path, '[[exemption]]\nlint = "ad-hoc-git-scripts"\n') == 2
    assert "missing required" in capsys.readouterr().err


def test_the_exemption_file_of_the_linted_tree_is_read(monkeypatch, tmp_path):
    """The lint checks the cwd's tree (#2852), so it reads that tree's file."""
    _tree(tmp_path)
    (tmp_path / "lint-exemptions.toml").write_text(
        _entry("_commit.ps1") + "\n" + _entry("docs/x.BAT"), encoding="utf-8")
    monkeypatch.setattr(adhoc, "find_repo_root", lambda: tmp_path)
    monkeypatch.setattr(sys, "argv", ["prog", "--full-scan"])
    assert adhoc.main() == 0


def test_a_pr_body_bypass_no_longer_excuses(monkeypatch, tmp_path):
    """#4887: the PR-description bypass is gone."""
    monkeypatch.setenv("PR_BODY", "bypass-lint: ad-hoc-git-scripts\nreason: vendored\n")
    assert _drive(monkeypatch, tmp_path) == 1


def test_the_pr_body_file_flag_is_gone(monkeypatch, tmp_path):
    with pytest.raises(SystemExit) as exc:
        _drive(monkeypatch, tmp_path, argv=("--full-scan", "--pr-body-file", "x"))
    assert exc.value.code == 2
