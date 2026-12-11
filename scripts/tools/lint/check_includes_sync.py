#!/usr/bin/env python3
"""Check that Chinese and English include snippets stay in sync.

Compares docs/includes/X.md with docs/includes/X.en.md and reports
structural mismatches: code block count, table row count, URL count,
version string divergence.

Usage:
    check_includes_sync.py              # interactive report
    check_includes_sync.py --check      # CI mode (exit 1 on mismatch)
    check_includes_sync.py --verbose     # show per-file details
    check_includes_sync.py --fix         # create missing .en.md stubs
"""

import os
import re
import sys
from pathlib import Path

# Pull `try_utf8_stdout` from the shared compat lib at scripts/tools/.
# Migrated in #489 Phase B (was missing encoding setup → would crash on
# legacy Windows cp950/cp936 consoles when printing emoji to stdout).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_output import (  # noqa: E402  (#3981: the artifact entry)
    OutputWriteError, exit_on_output_write_error, is_special_file, write_repo_artifact,
    write_repo_artifacts)

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent.parent
INCLUDES_DIR = REPO_ROOT / "docs" / "includes"

# ── Structural metrics ───────────────────────────────────────────────

def count_code_blocks(content: str) -> int:
    """Count fenced code blocks (``` ... ```)."""
    return len(re.findall(r"^```", content, re.MULTILINE))


def count_table_rows(content: str) -> int:
    """Count markdown table rows (lines starting with |)."""
    return len(re.findall(r"^\|", content, re.MULTILINE))


def count_urls(content: str) -> list:
    """Extract URLs from content."""
    return re.findall(r"https?://[^\s)>\"]+", content)


def extract_versions(content: str) -> list:
    """Extract semver-like version strings."""
    return re.findall(r"v?\d+\.\d+\.\d+", content)


def count_list_items(content: str) -> int:
    """Count markdown list items (- or * or numbered)."""
    return len(re.findall(r"^[\s]*[-*]\s|\d+\.\s", content, re.MULTILINE))


# ── Comparison ───────────────────────────────────────────────────────

def _read(path: Path) -> str:
    """The include's text; a FIFO (or other non-regular file) named like an
    include would block the read, and an unreadable (or non-UTF-8) one would
    end in the crash handler: both are one line at rc 2 (#3981). Every
    non-regular file is refused, a device such as /dev/null included."""
    if is_special_file(path):
        raise OutputWriteError(path, OSError(None, "not a regular file"), action="read")
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise OutputWriteError(path, exc, action="read") from exc
    except UnicodeDecodeError as exc:  # a ValueError: the crash handler's, before
        raise OutputWriteError(path, OSError(None, f"not UTF-8 ({exc.reason})"),
                               action="read") from exc


def compare_pair(zh_path: Path, en_path: Path) -> list:
    """Compare a zh/en include pair. Returns list of issue strings."""
    issues = []

    if not en_path.exists():
        issues.append(f"English version missing: {en_path.name}")
        return issues

    zh = _read(zh_path)
    en = _read(en_path)

    # Code blocks
    zh_cb = count_code_blocks(zh)
    en_cb = count_code_blocks(en)
    if zh_cb != en_cb:
        issues.append(f"code blocks: ZH={zh_cb} vs EN={en_cb}")

    # Table rows
    zh_tr = count_table_rows(zh)
    en_tr = count_table_rows(en)
    if zh_tr != en_tr:
        issues.append(f"table rows: ZH={zh_tr} vs EN={en_tr}")

    # List items
    zh_li = count_list_items(zh)
    en_li = count_list_items(en)
    if zh_li != en_li:
        issues.append(f"list items: ZH={zh_li} vs EN={en_li}")

    # Version strings
    zh_ver = extract_versions(zh)
    en_ver = extract_versions(en)
    if zh_ver != en_ver:
        issues.append(f"versions: ZH={zh_ver} vs EN={en_ver}")

    # URLs
    zh_urls = count_urls(zh)
    en_urls = count_urls(en)
    if len(zh_urls) != len(en_urls):
        issues.append(f"URLs: ZH={len(zh_urls)} vs EN={len(en_urls)}")

    return issues


# ── Fix: generate missing English stubs ──────────────────────────────

# Common zh→en header translations for auto-generated includes
_ZH_EN_HEADERS = {
    "規則包": "Rule Pack",
    "合計": "Total",
    "運營模式": "operational mode",
    "自監控": "self-monitoring",
}


def _en_stub_text(zh_path: Path) -> str:
    """An English stub from a Chinese include snippet: the zh text with
    known Chinese headers/keywords replaced by English equivalents."""
    content = _read(zh_path)
    for zh_str, en_str in _ZH_EN_HEADERS.items():
        content = content.replace(zh_str, en_str)
    return content


def _create_en_stub(zh_path: Path, en_path: Path) -> None:
    """Create *en_path* from *zh_path*, through the artifact entry (#3981):
    atomic, with the mode a checkout gives (0644)."""
    write_repo_artifact(en_path, _en_stub_text(zh_path))


# ── Main ─────────────────────────────────────────────────────────────

@exit_on_output_write_error
def main() -> int:
    """CLI entry point: Check that Chinese and English include snippets stay in sync."""
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description="Check Chinese/English include snippet sync"
    )
    parser.add_argument(
        "--check", action="store_true",
        help="CI mode: exit 1 if mismatches found",
    )
    parser.add_argument(
        "--verbose", action="store_true",
        help="Show details for each file pair",
    )
    parser.add_argument(
        "--fix", action="store_true",
        help="Create missing .en.md stubs from Chinese versions",
    )
    args = parser.parse_args()

    if not INCLUDES_DIR.exists():
        print(f"Includes directory not found: {INCLUDES_DIR}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    # Find Chinese includes (*.md but not *.en.md)
    zh_files = sorted(
        f for f in INCLUDES_DIR.glob("*.md")
        if not f.name.endswith(".en.md")
    )

    if not zh_files:
        print("No include snippets found.", file=sys.stderr)
        return EXIT_OK

    total_pairs = 0
    total_issues = 0
    missing_en = 0
    fixed = 0
    # #3981: every stub is computed before the first is written, so an
    # include that cannot be read leaves the others unwritten. #4250: and
    # every one judged writable first — a stub is made only where
    # `en_path.exists()` is False, but a dangling link there, or a directory
    # that takes no new file, would refuse a later stub after the earlier
    # ones were written.
    stubs: list[tuple[Path, Path, str]] = []

    for zh_path in zh_files:
        en_name = zh_path.stem + ".en.md"
        en_path = INCLUDES_DIR / en_name
        total_pairs += 1

        issues = compare_pair(zh_path, en_path)

        if not en_path.exists():
            missing_en += 1
            if args.fix:
                stubs.append((en_path, zh_path, _en_stub_text(zh_path)))
                fixed += 1
                continue

        if issues:
            total_issues += len(issues)
            print(f"❌ {zh_path.name} ↔ {en_name}:")
            for issue in issues:
                print(f"   {issue}")
        elif args.verbose:
            print(f"✅ {zh_path.name} ↔ {en_name}: in sync")

    write_repo_artifacts([(en_path, text) for en_path, _zh_path, text in stubs])
    for en_path, zh_path, _text in stubs:
        print(f"  🔧 Created {en_path.name} from {zh_path.name}")

    # Summary
    print(f"\n{'─' * 40}")
    print(f"Pairs checked: {total_pairs}")
    print(f"Missing English: {missing_en}")
    print(f"Structural issues: {total_issues}")
    if fixed:
        print(f"Fixed (stubs created): {fixed}")

    if args.fix and fixed:
        print(f"\n🔧 Created {fixed} English stub(s). Review and refine.")
        return EXIT_OK

    if total_issues > 0 or missing_en > 0:
        print(f"\n❌ {total_issues} issue(s) found across {total_pairs} pairs")
        return EXIT_VIOLATION if args.check else EXIT_OK
    else:
        print(f"\n✅ All {total_pairs} include pairs are in sync")
        return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
