#!/usr/bin/env python3
"""check_orphan_docs.py — 孤兒文件偵測

掃描 docs/、components/、rule-packs/ 下 git 追蹤的 .md 文件（加上根目錄入口文件），
確認每個文件至少被一個其他文件以連結引用。指向本 repo GitHub blob/tree 網址的連結
視為 repo 內連結；指向目錄的連結視為指向該目錄的 README.md。
自動排除工具消費的文件（tags.md、includes/*.md 等）與 .docorphan-ignore 所列。

用法:
  python3 scripts/tools/lint/check_orphan_docs.py              # 顯示報告
  python3 scripts/tools/lint/check_orphan_docs.py --ci          # CI 模式（exit 1 if orphans）
  python3 scripts/tools/lint/check_orphan_docs.py --verbose     # 顯示所有連結追蹤
"""

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, Set

# Pull `try_utf8_stdout` from the shared compat lib at scripts/tools/.
# Migrated in #489 Phase B (was missing encoding setup → would crash on
# legacy Windows cp950/cp936 consoles when printing emoji to stdout).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)


# A link to this repo's own tree on GitHub is a link to the file: docs/ pages
# must use it for anything outside docs/ (mkdocs strict rejects a relative
# path that leaves the site root), so skipping it as "external" reported
# every component / rule-pack README those pages link as an orphan.
_REPO_URL_RE = re.compile(
    r"^https://github\.com/vencil/Dynamic-Alerting-Integrations/(?:blob|tree)/main/(.+)$")


class OrphanDocChecker:
    """掃描並偵測沒有被任何其他文件引用的 .md 文件。"""

    # 這些文件由自動化工具消費，不需要人工連結
    DEFAULT_IGNORE_PATTERNS = {
        "docs/tags.md",              # MkDocs Material tags plugin
        "docs/includes/",            # MkDocs snippets / 預處理器
        "docs/assets/",              # 靜態資源（JSON、HTML、CSS）
        "docs/internal/archive/",    # 已歸檔文件
    }

    # 這些文件是已知的入口點，不需要被其他文件引用
    ENTRY_POINTS = {
        "README.md",
        "README.en.md",
        "CHANGELOG.md",
        "CLAUDE.md",
        "docs/index.md",
    }

    def __init__(self, repo_root: str, verbose: bool = False):
        self.repo_root = Path(repo_root).resolve()
        self.verbose = verbose
        self.ignore_patterns: Set[str] = set(self.DEFAULT_IGNORE_PATTERNS)
        self._load_ignore_file()

    def _load_ignore_file(self):
        """Load .docorphan-ignore patterns if exists."""
        ignore_file = self.repo_root / ".docorphan-ignore"
        if ignore_file.exists():
            for line in ignore_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    self.ignore_patterns.add(line)

    def _should_ignore(self, rel_path: str) -> bool:
        """Check if a file should be excluded from orphan detection."""
        if rel_path in self.ENTRY_POINTS:
            return True
        for pattern in self.ignore_patterns:
            if pattern.endswith("/"):
                if rel_path.startswith(pattern):
                    return True
            elif rel_path == pattern:
                return True
        return False

    SCAN_DIRS = ("docs", "components", "rule-packs")
    ROOT_MDS = ("README.md", "README.en.md", "CHANGELOG.md", "CLAUDE.md")

    def _collect_md_files(self) -> Set[str]:
        """The tracked .md files under SCAN_DIRS, plus the root entry docs.

        ⛔ `git ls-files`, not a filesystem walk (#5021 B2): rglob also saw
        gitignored local files (`.pytest_cache/README.md`, local planning
        notes), which then needed ignore entries that mean nothing in CI.
        Not a git checkout, or git failing, is a caller error — an empty scan
        would report "no orphans" while checking nothing.
        """
        try:
            out = subprocess.run(
                ["git", "-C", str(self.repo_root), "ls-files", "-z", "--",
                 *self.SCAN_DIRS, *self.ROOT_MDS],
                capture_output=True, check=True, timeout=60,
            ).stdout
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError(f"git ls-files failed in {self.repo_root}: {exc}") from exc
        md_files = {
            rel for rel in out.decode("utf-8").split("\0")
            if rel.endswith(".md") and (self.repo_root / rel).is_file()
        }
        if not md_files:
            raise RuntimeError(f"git ls-files listed no .md file in {self.repo_root}")
        return md_files

    def _extract_links_from_file(self, filepath: Path) -> Set[str]:
        """Extract all relative .md link targets from a markdown file."""
        links: Set[str] = set()
        link_re = re.compile(r'\[([^\]]*)\]\(([^)]+)\)')

        try:
            content = filepath.read_text(encoding="utf-8", errors="replace")
        except (OSError, UnicodeDecodeError):
            return links

        file_dir = filepath.parent
        for match in link_re.finditer(content):
            target = match.group(2)
            # Remove anchor
            target = target.split("#")[0].strip()
            if not target:
                continue
            repo_url = _REPO_URL_RE.match(target)
            if repo_url:
                resolved = (self.repo_root / repo_url.group(1).split("?")[0]).resolve()
            # Skip external links
            elif target.startswith(("http://", "https://", "mailto:", "computer://", "/")):
                continue
            else:
                resolved = (file_dir / target).resolve()
            # A link to a directory is a link to its README (GitHub renders it).
            if resolved.is_dir():
                resolved = resolved / "README.md"
            try:
                rel = str(resolved.relative_to(self.repo_root)).replace("\\", "/")
                links.add(rel)
            except ValueError:
                pass  # Link points outside repo

        return links

    def run(self) -> int:
        """Execute orphan check. Return 0 if clean, 1 if orphans found."""
        all_md = self._collect_md_files()

        # Build reference graph: which files are referenced by others
        referenced: Set[str] = set()
        for md_rel in all_md:
            filepath = self.repo_root / md_rel
            links = self._extract_links_from_file(filepath)
            for link in links:
                if link in all_md:
                    referenced.add(link)
            if self.verbose:
                print(f"  {md_rel}: {len(links)} links extracted")

        # Find orphans
        orphans = []
        ignored = 0
        for md_rel in sorted(all_md):
            if self._should_ignore(md_rel):
                ignored += 1
                continue
            if md_rel not in referenced:
                orphans.append(md_rel)

        # Report
        print("=" * 60)
        print("ORPHAN DOCUMENT CHECK")
        print("=" * 60)
        print(f"Total .md files scanned:  {len(all_md)}")
        print(f"Ignored (entry/tool):     {ignored}")
        print(f"Referenced by others:     {len(referenced)}")
        print(f"Orphans found:            {len(orphans)}")
        print()

        if orphans:
            print("ORPHAN FILES (not linked from any other document):")
            for o in orphans:
                print(f"  ✗ {o}")
            print()
            print("Fix: Add a link to each orphan from at least one other document,")
            print("     or add the path to .docorphan-ignore if it's consumed by tooling.")
            return EXIT_VIOLATION
        else:
            print("✓ No orphan documents found.")
            return EXIT_OK


def main():
    """CLI entry point."""
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description="Detect orphan documents — .md files with no inbound links"
    )
    parser.add_argument("--ci", action="store_true", help="CI mode: exit 1 on orphans")
    parser.add_argument("--verbose", action="store_true", help="Show all link extraction details")
    parser.add_argument("--repo-root", default=".", help="Repository root (default: .)")
    args = parser.parse_args()

    repo_root = Path(args.repo_root).resolve()
    if not (repo_root / "docs").exists():
        print(f"ERROR: Cannot find docs/ in {repo_root}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    checker = OrphanDocChecker(str(repo_root), verbose=args.verbose)
    try:
        exit_code = checker.run()
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    if args.ci:
        return exit_code
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
