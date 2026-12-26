"""「已自動化於 hook: X」這類宣稱，X 必須是真的 pre-commit hook id（#2223）。

WHY: checklist 會在某一步旁邊標 `[已自動化於 hook: X]`，讀者看到就不再自己檢查。
#2223 量到一處標的是 `check_frontmatter_versions`，而 `.pre-commit-config.yaml`
裡根本沒有這個 hook——它其實由 `make lint-docs` 執行。標籤錯了，讀者就會漏跑。

WHAT IS CHECKED: 全 repo 的 Markdown 裡，每個 `已自動化於 hook: a, b + c` 標籤列出的
名稱，都要在 `.pre-commit-config.yaml` 的 hook id 裡找得到；每個
`已自動化於 test: x, y 等` 標籤列出的名稱，都要是 `tests/**/x.py` 這樣一支真的測試檔
（#2423）。不檢查那支 hook／測試是否真的涵蓋了該步驟所說的內容——那需要讀懂散文，
不是字串比對能回答的。
"""
from __future__ import annotations

import re
from pathlib import Path


from _tree import REPO_ROOT, repo_files
from _workflow_steps import load_precommit

_CLAIM = re.compile(r"已自動化於 hook[:：]\s*([^\]`\n]+)")
_TEST_CLAIM = re.compile(r"已自動化於 test[:：]\s*([^\]`\n]+)")
_SPLIT = re.compile(r"\s*[,，、+/]\s*")
_TRAILING_ETC = re.compile(r"\s*等$")


def _hook_ids() -> set[str]:
    cfg = load_precommit(REPO_ROOT / ".pre-commit-config.yaml")
    return {hook["id"] for repo in cfg["repos"] for hook in repo["hooks"]}


def _names(line: str, pattern: re.Pattern[str]) -> list[str]:
    return [
        name
        for m in pattern.finditer(line)
        for name in _SPLIT.split(_TRAILING_ETC.sub("", m.group(1).strip()))
        if name
    ]


def _claims(pattern: re.Pattern[str] = _CLAIM) -> list[tuple[Path, int, str]]:
    return [
        (path, lineno, name)
        for path in repo_files(".md")
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        for name in _names(line, pattern)
    ]


def _test_modules() -> set[str]:
    return {p.stem for p in repo_files(".py") if p.relative_to(REPO_ROOT).parts[0] == "tests"}


# The repo may hold no label at all (the docs that carried them were rewritten), so
# the patterns are pinned on samples: one that stopped matching would let the two
# "exists" tests below pass on nothing.
def test_the_hook_pattern_reads_a_label():
    line = "- 版號 `[已自動化於 hook: version-consistency, doc-map-check + tool-map-check]`"
    assert _names(line, _CLAIM) == ["version-consistency", "doc-map-check", "tool-map-check"]
    assert _names(line, _TEST_CLAIM) == []


def test_the_scan_reads_the_markdown_tree():
    assert "AGENTS.md" in {p.relative_to(REPO_ROOT).as_posix() for p in repo_files(".md")}


def test_every_claimed_hook_exists():
    ids = _hook_ids()
    missing = [
        f"{p.relative_to(REPO_ROOT).as_posix()}:{n}: {name}"
        for p, n, name in _claims()
        if name not in ids
    ]
    assert not missing, (
        "these '已自動化於 hook' labels name no hook id in .pre-commit-config.yaml "
        "(fix the label, or say which make target runs it instead):\n  " + "\n  ".join(missing)
    )


def test_the_test_pattern_reads_a_label():
    line = "🛡️ 已自動化於 test：test_a、test_b 等"
    assert _names(line, _TEST_CLAIM) == ["test_a", "test_b"]
    assert _names(line, _CLAIM) == []


def test_every_claimed_test_exists():
    modules = _test_modules()
    missing = [
        f"{p.relative_to(REPO_ROOT).as_posix()}:{n}: {name}"
        for p, n, name in _claims(_TEST_CLAIM)
        if name not in modules
    ]
    assert not missing, (
        "these '已自動化於 test' labels name no tests/**/<name>.py file "
        "(fix the label to the test that covers it, or drop the 🛡️ claim):\n  "
        + "\n  ".join(missing)
    )
