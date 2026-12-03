"""bandit 掃整棵樹，不掃的只有 `bandit.yaml` 的 `exclude_dirs`（#3981）。

`security-audit.yaml` 原本以 `-r scripts/tools components/da-tools` 列目錄：
`scripts/ops`、`scripts/session-guards`、`helm/` 裡寫死的 `/tmp` 與 `chmod`
從沒被掃到，而 job 照樣是綠的。範圍由一份清單決定才不會漂：掃描目標是
`.`，排除項只寫在 `bandit.yaml`——命令列上的 `-x`／`--exclude`／`--ini`
都是第二份清單。

這裡解析 workflow 的步驟（不是比對字串），而且只把命令位置上的 `bandit`
算成一次掃描：把 `-r .` 搬進註解、寫成 `echo bandit …`、或在別的步驟裡
寫一份，都會紅。

設定檔不叫 `.bandit`：bandit 會在每個掃描目標裡找這個名字的 INI 檔，找到
兩份（`-r .` 底下有一份巢狀 checkout 就夠）就在讀 `-c` 之前以 rc 2 結束。
"""
from __future__ import annotations

import re
import shlex
import subprocess
from pathlib import Path

from _lib_yaml_strict import strict_safe_load

_REPO = Path(__file__).resolve().parents[2]
_WORKFLOW = _REPO / ".github" / "workflows" / "security-audit.yaml"
_CONFIG = "bandit.yaml"

# Shell words that end one command and start the next (a newline does too).
_SEPARATORS = {"&&", "||", ";", "|"}
# Options that would carry a second exclusion list next to bandit.yaml's.
# argparse also takes `-xDIR` and any unambiguous prefix of a long option.
_EXCLUSION_LONG = ("--exclude", "--ini")
# A redirect ends the target list (`-r . >log 2>&1`).
_REDIRECT = re.compile(r"^\d*[<>]")


def _commands(run: str):
    """Split a step's script into commands, each a list of words."""
    for line in run.replace("\\\n", " ").splitlines():
        command: list[str] = []
        for word in shlex.split(line, comments=True):
            if word in _SEPARATORS:
                if command:
                    yield command
                command = []
            else:
                command.append(word)
        if command:
            yield command


def _bandit_invocations():
    with _WORKFLOW.open(encoding="utf-8") as fh:
        doc = strict_safe_load(fh)
    out = []
    for job in doc["jobs"].values():
        for step in job.get("steps", []):
            for command in _commands(step.get("run") or ""):
                if command[0] == "bandit" and command[1:2] != ["--version"]:
                    out.append(command[1:])
    return out


def _targets(args):
    """The paths after `-r` up to the next option."""
    i = args.index("-r")
    targets = []
    for word in args[i + 1:]:
        if word.startswith("-") or _REDIRECT.match(word):
            break
        targets.append(word)
    return targets


def _is_exclusion_option(word):
    if word.startswith("--"):
        name = word.split("=", 1)[0]
        return len(name) > 2 and any(o.startswith(name) for o in _EXCLUSION_LONG)
    return word.startswith("-x")


def test_the_scan_is_the_whole_tree_with_the_bandit_config():
    calls = [args for args in _bandit_invocations() if "-r" in args]
    assert calls, f"no `bandit -r` step found in {_WORKFLOW.name}"
    for args in calls:
        assert _targets(args) == ["."], args
        assert args[args.index("-c") + 1] == _CONFIG, args


def test_no_exclusion_list_is_given_on_the_command_line():
    calls = _bandit_invocations()
    assert calls, f"no bandit step found in {_WORKFLOW.name}"
    for args in calls:
        extra = [a for a in args if _is_exclusion_option(a)]
        assert not extra, (extra, args)


def test_no_tracked_file_is_named_dot_bandit():
    """bandit's own INI search would find it, and two of them stop the scan."""
    tracked = subprocess.run(
        ["git", "ls-files", "--", ".bandit", "**/.bandit"],
        cwd=_REPO, capture_output=True, text=True, encoding="utf-8",
        check=True, timeout=60,
    ).stdout.split()
    assert not tracked, tracked
    assert (_REPO / _CONFIG).is_file()
