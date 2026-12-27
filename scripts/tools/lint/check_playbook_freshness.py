#!/usr/bin/env python3
"""Playbook 知識退火檢查工具。

檢查 Playbook 的 verified-at-version 是否落後目前專案版本超過兩個
minor 版本，觸發「知識退火」review（固化 / 標記已自動化 / 歸檔）。

此工具實作 playbook-improvement-plan 方案 5 的版本驅動退火機制：
- 每個 Playbook frontmatter 含 `verified-at-version: vX.Y.Z`
- 若 current_version - verified_version >= 2 個 minor 版本 → 警告
- `--check` 模式：若有落後的 Playbook 則 exit 1

用法：
  python scripts/tools/lint/check_playbook_freshness.py           # 報告
  python scripts/tools/lint/check_playbook_freshness.py --check   # CI 模式
"""

import re
import sys
from pathlib import Path
from typing import Optional, Tuple
import os

# Pull `try_utf8_stdout` from the shared compat lib at scripts/tools/.
# Migrated in #489 Phase B (was missing encoding setup → would crash on
# legacy Windows cp950/cp936 consoles when printing emoji to stdout).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_compat import require_project_root  # noqa: E402  (#2852)
from _lib_versions import PLATFORM_VERSION_DOC, read_platform_version  # noqa: E402  (#5022)

# Playbook 檔案清單（相對於 repo root）
PLAYBOOK_PATHS = [
    "docs/internal/testing-playbook.md",
    "docs/internal/benchmark-playbook.md",
    "docs/internal/windows-mcp-playbook.md",
    "docs/internal/github-release-playbook.md",
]

# 允許的最大 minor 版本差距（超過此值觸發退火警告）
MAX_MINOR_DRIFT = 2


def find_repo_root() -> Path:
    """This tree's root (#2852): the tool's own tree, never the cwd's.

    It used to walk up from the cwd to the first `.git`, so a run from inside
    another checkout checked THAT checkout's playbooks.
    """
    return require_project_root(_THIS_DIR)


def parse_version(version_str: str) -> Optional[Tuple[int, int, int]]:
    """解析 vX.Y.Z 格式的版號，回傳 (major, minor, patch)。"""
    match = re.match(r"v?(\d+)\.(\d+)\.(\d+)", version_str.strip())
    if match:
        return int(match.group(1)), int(match.group(2)), int(match.group(3))
    return None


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


def get_project_version(repo_root: Path) -> Optional[str]:
    """從 CHANGELOG.md 或其他來源取得目前專案版號。"""
    changelog = repo_root / "CHANGELOG.md"
    if changelog.exists():
        text = changelog.read_text(encoding="utf-8")
        # 找第一個 ## vX.Y.Z 標題
        match = re.search(r"^## v?(\d+\.\d+\.\d+)", text, re.MULTILINE)
        if match:
            return match.group(1)

    # fallback: 平台版號（mkdocs.yml extra.platform_version，由共用讀取器讀；#5041）
    platform = read_platform_version(default="", doc=repo_root / PLATFORM_VERSION_DOC)
    if platform:
        match = re.fullmatch(r"v(\d+\.\d+\.\d+)", platform)
        if match:
            return match.group(1)

    return None


def minor_version_diff(current: Tuple[int, int, int],
                       verified: Tuple[int, int, int]) -> int:
    """計算兩個版號之間的 minor 版本差距。

    只在同 major 版本下比較 minor；跨 major 視為大幅落後。
    """
    if current[0] != verified[0]:
        # 跨 major → 一定超過閾值
        return MAX_MINOR_DRIFT + 1
    return current[1] - verified[1]


def scan_ll_entries(filepath: Path, current: Tuple[int, int, int]) -> list:
    """掃描 Playbook 內個別 LL 條目的版本標記。

    LL 條目的 heading 格式通常為：
      ## vX.Y.Z Lessons Learned — <topic>（YYYY-MM-DD）
      ## vX.Y.x Lessons Learned — <topic>（YYYY-MM-DD）

    回傳 list of (heading_text, version_str, drift) 即將到期或已過期的條目。
    """
    try:
        text = filepath.read_text(encoding="utf-8")
    except OSError:
        return []

    # Match LL section headings with version: ## vX.Y.Z ... Lessons Learned ...
    ll_pattern = re.compile(
        r"^##\s+v?(\d+\.\d+\.(?:\d+|x))\s+.*[Ll]essons?\s+[Ll]earned",
        re.MULTILINE,
    )

    results = []
    for match in ll_pattern.finditer(text):
        version_str = match.group(1)
        heading = match.group(0).strip()

        # Handle "x" patch version (e.g., v2.6.x → treat as v2.6.0)
        normalized = version_str.replace("x", "0")
        ver = parse_version(normalized)
        if not ver:
            continue

        drift = minor_version_diff(current, ver)
        if drift >= 1:  # Report anything 1+ minor behind
            results.append((heading, version_str, drift))

    return results


def main() -> None:
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description="檢查 Playbook verified-at-version 是否需要知識退火"
    )
    parser.add_argument(
        "--check", action="store_true",
        help="CI 模式：若有落後的 Playbook 則 exit 1"
    )
    parser.add_argument(
        "--scan-ll", action="store_true",
        help="同時掃描個別 LL 條目的版本（`make playbook-freshness-ll` 用）"
    )
    args = parser.parse_args()

    repo_root = find_repo_root()

    # 取得目前專案版號
    version_str = get_project_version(repo_root)
    if not version_str:
        print("⚠️  無法取得目前專案版號，跳過檢查")
        sys.exit(EXIT_OK)

    current = parse_version(version_str)
    if not current:
        print(f"⚠️  無法解析版號: {version_str}")
        sys.exit(EXIT_OK)

    print(f"專案版號: v{version_str}")
    print(f"退火閾值: minor 差距 >= {MAX_MINOR_DRIFT}")
    print()

    stale_count = 0
    missing_count = 0

    # --- Phase 1: Playbook 層級 verified-at-version 檢查 ---
    print("=== Playbook 版本檢查 ===")
    for rel_path in PLAYBOOK_PATHS:
        filepath = repo_root / rel_path
        name = Path(rel_path).stem

        if not filepath.exists():
            print(f"  ⚠️  {name}: 檔案不存在")
            missing_count += 1
            continue

        verified_str = extract_frontmatter_field(filepath, "verified-at-version")
        if not verified_str:
            print(f"  ⚠️  {name}: 缺少 verified-at-version 欄位")
            missing_count += 1
            continue

        verified = parse_version(verified_str)
        if not verified:
            print(f"  ⚠️  {name}: 無法解析 verified-at-version: {verified_str}")
            missing_count += 1
            continue

        drift = minor_version_diff(current, verified)

        if drift >= MAX_MINOR_DRIFT:
            print(f"  🔴 {name}: 驗證於 {verified_str}，"
                  f"落後 {drift} 個 minor 版本 → 需要退火 review")
            stale_count += 1
        elif drift >= 1:
            print(f"  🟡 {name}: 驗證於 {verified_str}，"
                  f"落後 {drift} 個 minor 版本")
        else:
            print(f"  ✅ {name}: 驗證於 {verified_str}（最新）")

    # --- Phase 2: 個別 LL 條目掃描（--scan-ll 時） ---
    ll_stale_count = 0
    if args.scan_ll:
        print()
        print("=== LL 條目退火掃描 ===")
        for rel_path in PLAYBOOK_PATHS:
            filepath = repo_root / rel_path
            if not filepath.exists():
                continue

            entries = scan_ll_entries(filepath, current)
            name = Path(rel_path).stem
            if entries:
                for heading, _ver, drift in entries:
                    icon = "🔴" if drift >= MAX_MINOR_DRIFT else "🟡"
                    action = " → 退火三選一" if drift >= MAX_MINOR_DRIFT else ""
                    print(f"  {icon} {name}: {heading} "
                          f"(落後 {drift} minor){action}")
                    if drift >= MAX_MINOR_DRIFT:
                        ll_stale_count += 1

    print()

    total_stale = stale_count + ll_stale_count
    if total_stale > 0:
        print(f"⛔ {total_stale} 項需要知識退火 review"
              f"（{stale_count} Playbook + {ll_stale_count} LL 條目）")
        print("   退火三選一：固化為正式規範 / 標記 🛡️ 已自動化 / 歸檔至 archive/")
        if args.check:
            sys.exit(EXIT_VIOLATION)
    elif missing_count > 0:
        print(f"⚠️  {missing_count} 個 Playbook 缺少 verified-at-version 欄位")
        if args.check:
            sys.exit(EXIT_VIOLATION)
    else:
        print("✅ 所有 Playbook 知識退火狀態正常")


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
