"""check_bat_ascii_purity.py has no exemption channel (#4887).

A byte cmd.exe misparses breaks the script whoever approved it, so the
PR-description bypass was removed without moving to lint-exemptions.toml.
"""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "tools", "lint"))

import check_bat_ascii_purity as bat  # noqa: E402


def _drive(monkeypatch, tmp_path, *extra):
    script = tmp_path / "scripts" / "ops" / "x.bat"
    script.parent.mkdir(parents=True)
    script.write_bytes("@echo off\r\nREM — em dash\r\n".encode("utf-8"))
    monkeypatch.setattr(bat, "find_repo_root", lambda: tmp_path)
    monkeypatch.setattr(sys, "argv", ["prog", *extra, str(script)])
    return bat.main()


def test_a_pr_body_bypass_no_longer_excuses(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("PR_BODY", "bypass-lint: bat-ascii-purity\nreason: legacy file\n")
    assert _drive(monkeypatch, tmp_path) == 1
    assert "BYPASSED" not in capsys.readouterr().err


def test_the_pr_body_file_flag_is_gone(monkeypatch, tmp_path):
    with pytest.raises(SystemExit) as exc:
        _drive(monkeypatch, tmp_path, "--pr-body-file", "x")
    assert exc.value.code == 2
