"""bandit 掃整棵樹，不掃的只有 `.bandit` 的 `exclude_dirs`（#3981）。

`security-audit.yaml` 原本以 `-r scripts/tools components/da-tools` 列目錄：
`scripts/ops`、`scripts/session-guards`、`helm/` 裡寫死的 `/tmp` 與 `chmod`
從沒被掃到，而 job 照樣是綠的。範圍由一份清單決定才不會漂：掃描目標是
`.`，排除項只寫在 `.bandit`。

這裡解析 workflow 的步驟（不是比對字串），所以把 `-r .` 搬進註解、或在別的
步驟裡寫一份，都會紅。
"""
from __future__ import annotations

import shlex
from pathlib import Path

import yaml

_REPO = Path(__file__).resolve().parents[2]
_WORKFLOW = _REPO / ".github" / "workflows" / "security-audit.yaml"


def _bandit_invocations():
    doc = yaml.safe_load(_WORKFLOW.read_text(encoding="utf-8"))
    out = []
    for job in doc["jobs"].values():
        for step in job.get("steps", []):
            run = step.get("run") or ""
            words = shlex.split(run.replace("\\\n", " "), comments=True)
            for i, word in enumerate(words):
                if word == "bandit" and "--version" not in words[i + 1:i + 2]:
                    out.append(words[i + 1:])
    return out


def _targets(args):
    """The paths after `-r` up to the next option."""
    i = args.index("-r")
    targets = []
    for word in args[i + 1:]:
        if word.startswith("-") or word in ("&&", ";", "|"):
            break
        targets.append(word)
    return targets


def test_the_scan_is_the_whole_tree_with_the_bandit_config():
    calls = [args for args in _bandit_invocations() if "-r" in args]
    assert calls, f"no `bandit -r` step found in {_WORKFLOW.name}"
    for args in calls:
        assert _targets(args) == ["."], args
        assert args[args.index("-c") + 1] == ".bandit", args
