#!/usr/bin/env python3
"""check_jsx_i18n.py — JSX 工具 i18n 完整性 lint

掃描 jsx-loader.html 與它載入的 page script（`tools/portal/src/pages/loader*.js`，
由 `_lib_portal_pages` 從它的 `<script src>` 讀出；#4984 起 loader 的程式碼
不再 inline）確認:
  (a) window.__t 呼叫的兩參數不相同（防止 copy-paste bug）
  (b) 語言切換函式的兩分支回傳不同值

起因是 jsx-loader.html 語言切換按鈕的兩個分支曾回傳相同字串。

不在這裡的檢查：
1. 工具清單一致性 — loader 不再帶工具清單；portal build 由
   tool-registry.yaml 產生 bundle，flow step 的 `tool` 是否為 registry
   key 由 `tool-consistency-check`（`lint_tool_consistency.py`）把關。
2. portal `.jsx` 的 dup-param 掃描 — corpus 內 `.jsx` 對
   `window.__t(` 的呼叫為 0（工具都用 local `t()` helper），且
   tool 級 finding 是 warning severity，在 --ci hook 通過時不可見，
   等於從未構成 gate。`window.__t` 只活在 jsx-loader.html。

用法:
    python3 scripts/tools/lint/check_jsx_i18n.py [--ci] [--json]
"""

import re
import sys
from pathlib import Path
from typing import Dict, List, Tuple
import os

# Pull `try_utf8_stdout` from the shared compat lib at scripts/tools/.
# Migrated in #489 Phase B (was missing encoding setup → would crash on
# legacy Windows cp950/cp936 consoles when printing emoji to stdout).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, Report  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_portal_pages import page_scripts  # noqa: E402  (#4984)

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
JSX_LOADER = REPO_ROOT / "docs" / "assets" / "jsx-loader.html"
_REAL_LOADER = JSX_LOADER


# ---------------------------------------------------------------------------
# Parsers
# ---------------------------------------------------------------------------

def find_duplicate_t_params(content: str) -> List[Dict]:
    """Find window.__t() calls where zh and en params are identical.

    Matches: window.__t("same", "same") — copy-paste bug.
    """
    issues = []
    # Match window.__t("...", "...") or window.__t('...', '...')
    t_pattern = re.compile(
        r'window\.__t\(\s*(["\'])(.+?)\1\s*,\s*(["\'])(.+?)\3\s*\)'
    )

    for i, line in enumerate(content.splitlines(), 1):
        for m in t_pattern.finditer(line):
            zh_text = m.group(2)
            en_text = m.group(4)
            if zh_text == en_text:
                issues.append({
                    "line": i,
                    "zh": zh_text,
                    "en": en_text,
                    "context": line.strip()[:100],
                })

    return issues


def check_language_toggle(content: str) -> List[Dict]:
    """Check language toggle function returns different values for each branch.

    Detects: both branches returning the same string (e.g., '中文 / EN' in both).
    """
    issues = []
    # Look for ternary or if/else patterns in language toggle
    # Pattern: condition ? 'A' : 'B' where A === B
    ternary_pattern = re.compile(
        r"""(['"](.*?)['"])\s*:\s*(['"](.*?)['"]) """
    )

    # Also check updateLbl or setLanguage functions
    in_toggle_fn = False
    return_values = []

    for i, line in enumerate(content.splitlines(), 1):
        stripped = line.strip()

        # Detect toggle-related functions
        if re.search(r"function\s+(setLanguage|updateLbl|toggleLang)", stripped):
            in_toggle_fn = True
            return_values = []
            continue

        if in_toggle_fn:
            # Detect end of function
            if stripped.startswith("function ") and not stripped.startswith("function ("):
                in_toggle_fn = False
                continue

            # Check ternary: lang === 'zh' ? 'EN' : '中文'
            m = re.search(
                r"""=\s*.*\?\s*['"](.*?)['"]\s*:\s*['"](.*?)['"]""",
                stripped,
            )
            if m:
                val_a = m.group(1)
                val_b = m.group(2)
                if val_a == val_b:
                    issues.append({
                        "line": i,
                        "message": (
                            f"語言切換三元運算子兩分支回傳相同值 '{val_a}'"
                        ),
                        "context": stripped[:100],
                    })

    return issues


# ---------------------------------------------------------------------------
# Main check logic
# ---------------------------------------------------------------------------

def run_checks() -> Tuple[List[Dict], Dict]:
    """Run all JSX i18n checks.

    Returns (issues_list, stats_dict).
    """
    issues = []

    if not JSX_LOADER.is_file():
        issues.append({
            "severity": "error",
            "check": "file-missing",
            "message": f"jsx-loader.html 不存在: {JSX_LOADER}",
            "line": 0,
        })
        return issues, {}

    # The real loader with the page scripts it loads; a loader given
    # elsewhere (a test's) is read alone.
    real = JSX_LOADER.resolve() == _REAL_LOADER.resolve()
    files = [JSX_LOADER, *page_scripts(JSX_LOADER)] if real else [JSX_LOADER]
    stats: dict = {"files": [], "t_calls": 0}
    for path in files:
        content = path.read_text(encoding="utf-8")
        rel = path.relative_to(REPO_ROOT).as_posix() if path.resolve().is_relative_to(REPO_ROOT) else path.name
        stats["files"].append(rel)
        stats["t_calls"] += len(re.findall(r"window\.__t\(", content))

        # Check (a): window.__t duplicate params in the loader. (Portal
        # .jsx scanning was removed in the TRK-242 residue cleanup — zero
        # `window.__t(` call sites in tools/portal/src/interactive/ and the
        # findings were invisible warnings; see module docstring 歷史 #2.)
        for d in find_duplicate_t_params(content):
            issues.append({
                "severity": "error",
                "check": "t-duplicate-param",
                "message": (
                    f"window.__t() 兩參數相同 '{d['zh']}' — 可能是 copy-paste bug"
                ),
                "file": rel,
                "line": d["line"],
            })

        # Check (b): language toggle returns
        for t in check_language_toggle(content):
            issues.append({
                "severity": "error",
                "check": "toggle-same-value",
                "message": t["message"],
                "file": rel,
                "line": t["line"],
            })

    # Nothing to read is not "nothing wrong": the loader's code moved once
    # already (#4984), and a check over no call passes.
    if real and stats["t_calls"] == 0:
        issues.append({
            "severity": "error",
            "check": "no-t-calls",
            "message": "jsx-loader.html 與它載入的 page script 中找不到任何 window.__t( 呼叫：程式碼搬家了？",
            "file": stats["files"][0],
            "line": 0,
        })

    return issues, stats


def main():
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description="JSX 工具 i18n 完整性 lint")
    parser.add_argument("--ci", action="store_true",
                        help="CI 模式: 有 error 時 exit 1")
    parser.add_argument("--json", action="store_true",
                        help="JSON 格式輸出")
    args = parser.parse_args()

    issues, stats = run_checks()
    errors = [i for i in issues if i["severity"] == "error"]
    warnings = [i for i in issues if i["severity"] == "warning"]

    status = EXIT_VIOLATION if args.ci and errors else EXIT_OK
    if args.json:
        return Report({
            "check": "jsx-i18n",
            "stats": stats,
            "issues": issues,
            "summary": {"errors": len(errors), "warnings": len(warnings)},
        }, status)  # #3216: run() encodes it
    else:
        if not issues:
            print("✓ JSX i18n 一致性檢查通過。")
        else:
            for issue in issues:
                icon = "✗" if issue["severity"] == "error" else "⚠"
                print(f"  {icon} [{issue['check']}] {issue.get('file', '')}:{issue['line']}: "
                      f"{issue['message']}")
            print()
            print(f"總計: {len(errors)} 錯誤, {len(warnings)} 警告")

    sys.exit(status)


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)  # #3216: run() encodes the --json document
