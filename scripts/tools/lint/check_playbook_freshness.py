#!/usr/bin/env python3
"""Playbook 知識退火檢查工具。

每份 Playbook 的 frontmatter 用 `verified-at: YYYY-MM-DD` 記最後一次整份對照
現況的日期。超過 MAX_AGE_DAYS 天就提醒 review（固化 / 標記已自動化 / 歸檔）。

用法：
  python scripts/tools/lint/check_playbook_freshness.py           # 報告
  python scripts/tools/lint/check_playbook_freshness.py --check   # 過期或缺欄位時 exit 1
"""

import datetime
import sys
from pathlib import Path
from typing import Optional
import os

# Pull `try_utf8_stdout` from the shared compat lib at scripts/tools/.
# Migrated in #489 Phase B (was missing encoding setup → would crash on
# legacy Windows cp950/cp936 consoles when printing emoji to stdout).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_compat import require_project_root  # noqa: E402  (#2852)

# Playbook 檔案清單（相對於 repo root）
PLAYBOOK_PATHS = [
    "docs/internal/testing-playbook.md",
    "docs/internal/benchmark-playbook.md",
    "docs/internal/windows-mcp-playbook.md",
    "docs/internal/github-release-playbook.md",
]

# 驗證日期超過這個天數就要 review
MAX_AGE_DAYS = 180


def find_repo_root() -> Path:
    """This tree's root (#2852): the tool's own tree, never the cwd's.

    It used to walk up from the cwd to the first `.git`, so a run from inside
    another checkout checked THAT checkout's playbooks.
    """
    return require_project_root(_THIS_DIR)


def extract_frontmatter_field(filepath: Path, field: str) -> Optional[str]:
    """從 YAML frontmatter 提取指定欄位值。"""
    try:
        text = filepath.read_text(encoding="utf-8")
    except OSError:
        return None

    # 找 YAML frontmatter 區塊
    if not text.startswith("---"):
        return None
    end = text.find("---", 3)
    if end == -1:
        return None
    frontmatter = text[3:end]

    for line in frontmatter.splitlines():
        if line.strip().startswith(f"{field}:"):
            value = line.split(":", 1)[1].strip().strip('"').strip("'")
            return value
    return None


def check_playbooks(repo_root: Path, today: datetime.date) -> "tuple[int, int]":
    """印出每份 Playbook 的狀態，回傳（過期數、讀不到日期數）。"""
    stale = missing = 0
    for rel_path in PLAYBOOK_PATHS:
        filepath = repo_root / rel_path
        name = Path(rel_path).stem
        if not filepath.exists():
            print(f"  ⚠️  {name}: 檔案不存在")
            missing += 1
            continue
        value = extract_frontmatter_field(filepath, "verified-at")
        try:
            age = (today - datetime.date.fromisoformat(value or "")).days
        except ValueError:
            print(f"  ⚠️  {name}: verified-at 不是 YYYY-MM-DD（{value!r}）")
            missing += 1
            continue
        if age > MAX_AGE_DAYS:
            print(f"  🔴 {name}: 驗證於 {value}，已過 {age} 天 → 需要退火 review")
            stale += 1
        else:
            print(f"  ✅ {name}: 驗證於 {value}（{age} 天前）")
    return stale, missing


def main() -> None:
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description="檢查 Playbook 的 verified-at 日期是否需要知識退火"
    )
    parser.add_argument(
        "--check", action="store_true",
        help="有過期或讀不到日期的 Playbook 時 exit 1"
    )
    args = parser.parse_args()

    print(f"退火閾值: {MAX_AGE_DAYS} 天")
    stale, missing = check_playbooks(find_repo_root(), datetime.date.today())
    print()
    if stale:
        print(f"⛔ {stale} 份 Playbook 需要知識退火 review")
        print("   退火三選一：固化為正式規範 / 標記 🛡️ 已自動化 / 歸檔至 archive/")
    if missing:
        print(f"⚠️  {missing} 份 Playbook 讀不到 verified-at")
    if not stale and not missing:
        print("✅ 所有 Playbook 知識退火狀態正常")
    if args.check and (stale or missing):
        sys.exit(EXIT_VIOLATION)


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
