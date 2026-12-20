#!/usr/bin/env python3
"""check_makefile_targets.py — 自動化入口與 DX 工具聯動檢查

驗證每個 scripts/tools/dx/ 中的 generate_*.py 和 sync_*.py 工具
都被至少一個自動化入口引用（Makefile target 或 pre-commit hook）。
防止新增 DX 生成工具但忘記接入自動化的情況。

v2.4.0 新增：解決 v2.3.0 中 generate_tenant_metadata.py 新增但
Makefile platform-data target 沒有呼叫它，導致 Tenant Manager UI
config drift 偵測失效的問題。

Exemptions (lint-policy.md §5): a DX tool that genuinely cannot be reached
from Makefile / pre-commit (e.g. only imported by another tool) is excused by
an entry in lint-exemptions.toml with ``lint = "makefile-targets"`` and the
tool's path, without ``match`` (``whole_file=True``: the finding is the file).
The entry is consulted only when the tool IS unreferenced, so once the tool
becomes reachable again the entry covers nothing and main() reports it stale
(rc 1 with --ci). A dead entry would otherwise outlive the reference it was
written for, and nothing would catch the reference later being removed.

Exit: 0 ok / 1 (--ci) unreferenced tool or stale entry / 2 lint-exemptions.toml
unreadable or invalid, or make could not say which files the Makefile reads.

用法:
    python3 scripts/tools/lint/check_makefile_targets.py [--ci] [--json]
"""

import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Set
import os

# Pull `try_utf8_stdout` from the shared compat lib at scripts/tools/.
# Migrated in #489 Phase B (was missing encoding setup → would crash on
# legacy Windows cp950/cp936 consoles when printing emoji to stdout).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR, Report  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lint_exemptions import ExemptionFileError, LintExemptions  # noqa: E402
import _lib_makefile  # noqa: E402  (#5021: the Makefile and the files it includes)

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent

DX_DIR = REPO_ROOT / "scripts" / "tools" / "dx"

DX_REL = "scripts/tools/dx"


def _is_dx_generator(name: str) -> bool:
    return name.endswith(".py") and (
        name.startswith("generate_") or name.startswith("sync_"))


def in_exemption_scope(rel: str) -> bool:
    """A lint-exemptions.toml path this lint can report: a dx generate_/sync_ tool."""
    parent, _, name = rel.rpartition("/")
    return parent == DX_REL and _is_dx_generator(name)


def find_dx_generators(dx_dir: Path) -> Set[str]:
    """Find all generate_*.py and sync_*.py in dx/ directory.

    These are DX automation tools that should be reachable from a Makefile
    target or a pre-commit hook. Exemptions are applied to findings, not
    here: a tool is never dropped from the scanned set.
    """
    if not dx_dir.is_dir():
        return set()
    return {f.name for f in sorted(dx_dir.glob("*.py")) if _is_dx_generator(f.name)}


def parse_automation_references() -> Set[str]:
    """Extract DX script references from Makefile AND pre-commit config.

    A DX tool is considered "reachable" if referenced by either:
    - A Makefile target (direct invocation)
    - A pre-commit hook (auto-run on commit)

    Returns set of script basenames referenced in either file.
    """
    refs = set()

    # Makefile, with every file it includes
    content = _lib_makefile.text(REPO_ROOT, missing_ok=True)
    for m in re.finditer(r"scripts/tools/dx/([a-z_]+\.py)", content):
        refs.add(m.group(1))

    # Pre-commit config
    precommit = REPO_ROOT / ".pre-commit-config.yaml"
    if precommit.is_file():
        content = precommit.read_text(encoding="utf-8")
        for m in re.finditer(r"scripts/tools/dx/([a-z_]+\.py)", content):
            refs.add(m.group(1))

    return refs


def check_coverage(dx_tools: Set[str], automation_refs: Set[str],
                   exemptions: Optional[LintExemptions] = None) -> List[Dict]:
    """Check every DX generator/sync tool is referenced by Makefile or pre-commit.

    An unreferenced tool covered by a lint-exemptions.toml entry is skipped
    (and the entry recorded as used, see LintExemptions.unmatched).
    """
    issues = []

    unreferenced = dx_tools - automation_refs
    for tool in sorted(unreferenced):
        if exemptions is not None and exemptions.exempt(f"{DX_REL}/{tool}"):
            continue
        issues.append({
            "severity": "error",
            "tool": tool,
            "message": (
                f"dx/{tool} 不被任何 Makefile target 或 pre-commit hook 引用。"
                f" 新增 DX 工具後需在 Makefile 建立對應 target，"
                f"或把它接進 .pre-commit-config.yaml。"
            ),
        })

    # Info: automation references tools not in dx/generate_* or dx/sync_*
    # (these are fine — lint tools, ops tools, etc.)

    return issues


def check_stale_exemptions(dx_tools: Set[str],
                           exemptions: LintExemptions) -> List[Dict]:
    """Entries that covered no unreferenced tool: the tool is reachable again."""
    return [
        {
            "severity": "error",
            "tool": e.path.rpartition("/")[2],
            "message": (
                f"{e.path} 在 lint-exemptions.toml 有 makefile-targets 豁免，"
                f"但它其實已被 Makefile / pre-commit 引用。死豁免會讓日後引用被"
                f"移除時無人接住——請從 lint-exemptions.toml 刪掉這筆。"
            ),
        }
        for e in exemptions.unmatched(f"{DX_REL}/{t}" for t in dx_tools)
    ]


def main():
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description="自動化入口與 DX 工具聯動檢查")
    parser.add_argument("--ci", action="store_true",
                        help="CI 模式: 有 error 時 exit 1")
    parser.add_argument("--json", action="store_true",
                        help="JSON 格式輸出")
    args = parser.parse_args()

    try:
        exemptions = LintExemptions("makefile-targets", scope="full",
                                    whole_file=True, root=REPO_ROOT)
    except ExemptionFileError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    try:
        automation_refs = parse_automation_references()
    except _lib_makefile.MakefileReadError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)
    dx_tools = find_dx_generators(DX_DIR)
    issues = check_coverage(dx_tools, automation_refs, exemptions)
    issues.extend(check_stale_exemptions(dx_tools, exemptions))

    errors = [i for i in issues if i["severity"] == "error"]

    status = EXIT_VIOLATION if args.ci and errors else EXIT_OK
    if args.json:
        return Report({
            "check": "makefile-targets",
            "dx_tools_count": len(dx_tools),
            "automation_refs_count": len(automation_refs),
            "issues": issues,
            "pass": len(errors) == 0,
        }, status)  # #3216: run() encodes it
    else:
        print(f"DX generate/sync 工具: {len(dx_tools)} 個")
        print(f"Makefile / pre-commit 引用的 DX 工具: {len(automation_refs)} 個")
        print()

        if not issues:
            used = exemptions.used
            exempt_note = f"（{len(used)} 個豁免）" if used else ""
            print(f"✓ 所有 DX 生成/同步工具都接進了自動化入口。{exempt_note}")
        else:
            for issue in issues:
                print(f"  ✗ {issue['message']}")
            print()
            print(f"總計: {len(errors)} 個問題")

    sys.exit(status)


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)  # #3216: run() encodes the --json document
