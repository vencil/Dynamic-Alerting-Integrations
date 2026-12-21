"""scripts/ops/vscode_git_toggle.py：只改三個 git key，其餘設定原樣保留。

session-init 每個 session 起手都以 `off` 跑它一次，所以一份它讀不懂的
settings.json（VS Code 允許註解與尾逗號）若被當成空物件寫回，使用者的其他
設定每個 session 都會被抹掉一次（#5052 PR-6 CodeRabbit 審查）。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ops" / "vscode_git_toggle.py"


def _run(repo: Path, action: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), action], cwd=str(repo),
                          capture_output=True, text=True, encoding="utf-8", timeout=30)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / ".git").mkdir()
    (tmp_path / ".vscode").mkdir()
    return tmp_path


@pytest.mark.parametrize("action", ["off", "on"])
def test_an_unparseable_settings_file_is_left_alone(repo, action):
    settings = repo / ".vscode" / "settings.json"
    text = '{\n    // a JSONC comment\n    "editor.fontSize": 14,\n}\n'
    settings.write_text(text, encoding="utf-8")
    res = _run(repo, action)
    assert res.returncode == 1
    assert "未做任何變更" in res.stderr
    assert settings.read_text(encoding="utf-8") == text


def test_status_still_answers_on_an_unparseable_file(repo):
    (repo / ".vscode" / "settings.json").write_text("{ // x\n}", encoding="utf-8")
    res = _run(repo, "status")
    assert res.returncode == 0
    assert "目前狀態" in res.stdout


def test_off_keeps_every_other_setting(repo):
    settings = repo / ".vscode" / "settings.json"
    settings.write_text(json.dumps({"editor.fontSize": 14}), encoding="utf-8")
    assert _run(repo, "off").returncode == 0
    got = json.loads(settings.read_text(encoding="utf-8"))
    assert got == {"editor.fontSize": 14, "git.enabled": False,
                   "git.autoRepositoryDetection": False, "git.autofetch": False}


def test_a_missing_file_is_created(repo):
    assert _run(repo, "on").returncode == 0
    got = json.loads((repo / ".vscode" / "settings.json").read_text(encoding="utf-8"))
    assert got["git.enabled"] is True
