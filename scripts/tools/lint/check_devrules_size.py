#!/usr/bin/env python3
"""Dev-rules 尺寸上限檢查。

docs/internal/dev-rules.md 是 L4 純文字規範的 SSOT。純文字規則無法
強制執行、無法版本化測試、只靠 agent 記性——因此本專案將文字規範
的累積量視為 **code-driven 遷移壓力的反向指標**。

本 hook 當文件超過 MAX_BYTES 時硬性 fail，強制作者三選一：

1. **Prune**: 將現有規則壓縮（搬例子到 playbook / 合併重複敘述）
2. **Promote**: 將一條規則升格為 hook（L4 → L1/L2），把文字移除
3. **Delete**: 刪掉過期規則（歷史在 git）

設計意圖：規範總量不隨版本線性膨脹。每次有人想加新規範時被迫回頭
看「舊的哪些該代碼化掉了？」。

用法：
  python scripts/tools/lint/check_devrules_size.py

Exit:
  0 = 通過
  1 = 超過上限
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_compat import require_project_root  # noqa: E402  (#2852)

# 上限，單位 bytes。量 bytes 而不是行數：行數上限會獎勵把規則塞進超長的一行
# （2026-12 重寫前：545 行以內，80 KB）。
# 要放寬，先試 prune／promote；真的要改，在 PR body 寫理由。
MAX_BYTES = 38_000

# 相對於 repo root
DEV_RULES_PATH = "docs/internal/dev-rules.md"


def find_repo_root() -> Path:
    """This tree's root (#2852): the tool's own tree, never the cwd's.

    It used to walk up from the cwd to the first `.git`, so a run from inside
    another checkout measured THAT checkout's dev-rules.md.
    """
    return require_project_root(_THIS_DIR)


def main() -> int:
    parser = ToolArgumentParser(
        description=f"Fail if {DEV_RULES_PATH} exceeds {MAX_BYTES} bytes."
    )
    parser.parse_args()  # no flags — just enforce unknown-arg rejection
    repo = find_repo_root()
    target = repo / DEV_RULES_PATH
    if not target.exists():
        print(f"[check_devrules_size] target not found: {target}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    # 跟 `wc -c` 一致
    size = len(target.read_bytes())

    if size <= MAX_BYTES:
        return EXIT_OK

    over = size - MAX_BYTES
    print(
        f"[check_devrules_size] FAIL: {DEV_RULES_PATH} is {size} bytes "
        f"(limit {MAX_BYTES}, over by {over}).",
        file=sys.stderr,
    )
    print(
        "\n  dev-rules.md is the SSOT for L4 plain-text rules (agent has to read + "
        "remember).\n  When the file grows this large, the system is drifting away "
        "from code-driven enforcement.\n\n"
        "  Pick one:\n"
        "    1. Prune       — compact examples, move samples to a Playbook\n"
        "    2. Promote     — turn a rule into a pre-commit / pre-push hook, remove text\n"
        "    3. Delete      — drop dead rules (git keeps the history)\n\n"
        "  Raising MAX_BYTES is a last resort and must be justified in the PR body.\n",
        file=sys.stderr,
    )
    return EXIT_VIOLATION


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
