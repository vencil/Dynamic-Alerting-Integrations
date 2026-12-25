#!/usr/bin/env python3
"""check_orphan_docs.py — 孤兒文件偵測

掃描 docs/、components/、rule-packs/ 下 git 追蹤的 .md 文件（加上根目錄入口文件），
確認每個文件至少被一個其他文件以連結引用。指向本 repo GitHub blob/tree 網址的連結
視為 repo 內連結；指向目錄的連結視為指向該目錄的 README.md。

docs/includes/ 的片段以 `--8<-- "路徑"` 嵌入他頁，只有嵌入才算有人用（連結不算）；
沒有任何頁嵌入的片段就是孤兒。

不看的檔是規則，寫在碼內（`_is_out_of_scope`，各附理由）：入口文件、工具消費的
類別（tags.md）、已歸檔文件、vendored 上游原始碼，以及指向另一個被掃描
文件的 symlink（站上的副本，內容就是目標本身）。其餘「這個檔沒人連是合法的」寫進
repo 根目錄的 lint-exemptions.toml：lint 名稱 `orphan-docs`、整檔條目（不帶
`match`，發現就是那個檔）；已有人連過去的條目算過期（rc 1）。豁免檔讀不了是 rc 2。

用法:
  python3 scripts/tools/lint/check_orphan_docs.py              # 顯示報告
  python3 scripts/tools/lint/check_orphan_docs.py --ci          # CI 模式（exit 1 if orphans）
  python3 scripts/tools/lint/check_orphan_docs.py --verbose     # 顯示所有連結追蹤
"""

import os
import posixpath
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, Optional, Set

# Pull `try_utf8_stdout` from the shared compat lib at scripts/tools/.
# Migrated in #489 Phase B (was missing encoding setup → would crash on
# legacy Windows cp950/cp936 consoles when printing emoji to stdout).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lint_exemptions import (  # noqa: E402  (#5021)
    REPO_ROOT, ExemptionFileError, LintExemptions, stale_message)


# A link to this repo's own tree on GitHub is a link to the file: docs/ pages
# must use it for anything outside docs/ (mkdocs strict rejects a relative
# path that leaves the site root), so skipping it as "external" reported
# every component / rule-pack README those pages link as an orphan.
_REPO_URL_RE = re.compile(
    r"^https://github\.com/vencil/Dynamic-Alerting-Integrations/(?:blob|tree)/main/(.+)$")


# Fragments pymdownx.snippets embeds in a page; only an embed uses one.
SNIPPETS_PREFIX = "docs/includes/"
# pymdownx.snippets' one-line form, path relative to the repo root (mkdocs.yml
# sets no base_path); like pymdownx, nothing may follow the closing quote. Its
# block form is not read: a fragment used only that way is reported.
_SNIPPET_RE = re.compile(r"""^[ \t]*-+8<-+[ \t]+(["'])([^"'\n]+)\1\r?$""", re.M)

SCAN_DIRS = ("docs", "components", "rule-packs")
# ⛔ No agent file here (#5041): product docs must not depend on AGENTS.md /
# CLAUDE.md, so a page only an agent file links to is an orphan of the
# product tree. Pages written for agents alone live in docs/internal/agents/,
# out of scope below.
ROOT_MDS = ("README.md", "README.en.md", "CHANGELOG.md")

# 入口點：讀者從這裡進來，不需要被其他文件引用。
ENTRY_POINTS = frozenset({
    "README.md",
    "README.en.md",
    "CHANGELOG.md",
    "docs/index.md",            # 文件站首頁
})

# 範圍規則（#5021 裁決 3：指名檔案的範圍排除歸為規則、留在碼內）。每一項說的是
# 「這類檔不是給人連的」，不是「這個檔恰好沒人連」——後者寫進 lint-exemptions.toml。
OUT_OF_SCOPE_FILES = frozenset({
    "docs/tags.md",             # MkDocs Material tags 外掛產生標籤索引頁
})
# Docs written for agents alone (#5041): neither judged as orphans nor read as
# link sources, so a product page that only they link to is still an orphan.
AGENT_DOCS_PREFIX = "docs/internal/agents/"

OUT_OF_SCOPE_PREFIXES = (
    "docs/internal/archive/",   # 已歸檔：刻意不再從現行文件連過去
    AGENT_DOCS_PREFIX,          # 只寫給 agent 的文件：由 AI 檔連過去，本 lint 不讀 AI 檔（#5041）
    # vendored 上游原始碼：README 是上游的，不是本 repo 的文件
    "components/threshold-exporter/app/third_party/yaml.v3/",
)


def _is_out_of_scope(rel: str, repo_root: Path,
                     scanned: Optional[Set[str]] = None) -> bool:
    """True when the orphan rule does not apply to *rel* (see the constants).

    A symlink to another scanned .md (docs/README-root.md -> ../README.md,
    docs/CHANGELOG.md -> ../CHANGELOG.md) is the site's copy of that page:
    the content is the target's, judged under the target's own name. With
    *scanned* (the files this run collected) the target must be one of
    them: a symlink to an untracked file would otherwise judge neither."""
    if rel in ENTRY_POINTS or rel in OUT_OF_SCOPE_FILES:
        return True
    if rel.startswith(OUT_OF_SCOPE_PREFIXES):
        return True
    path = repo_root / rel
    if path.is_symlink():
        try:
            target = path.resolve().relative_to(repo_root).as_posix()
        except (OSError, ValueError):
            return False  # dangling or leaves the repo: judge it like a file
        return target in scanned if scanned is not None else _is_scanned(target)
    return False


def _is_scanned(rel: str) -> bool:
    """A path the scan selects: an .md under SCAN_DIRS or a root entry doc
    (the pathspec `_collect_md_files` hands to `git ls-files`)."""
    if rel in ROOT_MDS:
        return True
    return rel.endswith(".md") and rel.split("/", 1)[0] in SCAN_DIRS


def in_exemption_scope(rel: str) -> bool:
    """A lint-exemptions.toml path this lint can report as an orphan."""
    return _is_scanned(rel) and not _is_out_of_scope(rel, REPO_ROOT)


class OrphanDocChecker:
    """掃描並偵測沒有被任何其他文件引用的 .md 文件。"""

    SCAN_DIRS = SCAN_DIRS
    ROOT_MDS = ROOT_MDS

    def __init__(self, repo_root: str, verbose: bool = False):
        self.repo_root = Path(repo_root).resolve()
        self.verbose = verbose
        # Raises ExemptionFileError (rc 2 in main): an unreadable file never
        # reads as "nothing exempted".
        self.exemptions = LintExemptions("orphan-docs", scope="full",
                                         whole_file=True, root=self.repo_root)
        self._scanned: Optional[Set[str]] = None  # set by run()

    def _should_ignore(self, rel_path: str) -> bool:
        """Out of the orphan rule's scope (a rule, not an exemption)."""
        return _is_out_of_scope(rel_path, self.repo_root, self._scanned)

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
        """The .md files a markdown file links to or embeds."""
        links: Set[str] = set()
        link_re = re.compile(r'\[([^\]]*)\]\(([^)]+)\)')

        try:
            content = filepath.read_text(encoding="utf-8", errors="replace")
        except (OSError, UnicodeDecodeError):
            return links

        for match in _SNIPPET_RE.finditer(content):
            links.add(posixpath.normpath(match.group(2).split(":")[0].strip()))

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
                if not rel.startswith(SNIPPETS_PREFIX):
                    links.add(rel)
            except ValueError:
                pass  # Link points outside repo

        return links

    def run(self) -> int:
        """Execute orphan check. Return 0 if clean, 1 if orphans found."""
        all_md = self._collect_md_files()
        self._scanned = all_md

        # Build reference graph: which files are referenced by others
        referenced: Set[str] = set()
        for md_rel in all_md:
            if md_rel.startswith(AGENT_DOCS_PREFIX):
                continue  # agent-only docs are not a product link source
            filepath = self.repo_root / md_rel
            links = self._extract_links_from_file(filepath)
            # The page's own identity: a symlink copy's links resolve to its
            # target, so its self-links name the target, not the copy.
            try:
                self_id = filepath.resolve().relative_to(self.repo_root).as_posix()
            except (OSError, ValueError):
                self_id = md_rel
            for link in links:
                # A page linking to itself (a ToC anchor written with its
                # own file name) does not make it reachable.
                if link in all_md and link not in (md_rel, self_id):
                    referenced.add(link)
            if self.verbose:
                print(f"  {md_rel}: {len(links)} links extracted")

        # Find orphans
        orphans = []
        ignored = 0
        exempted = 0
        judged = []
        for md_rel in sorted(all_md):
            if self._should_ignore(md_rel):
                ignored += 1
                continue
            judged.append(md_rel)
            if md_rel not in referenced:
                if self.exemptions.exempt(md_rel) is not None:
                    exempted += 1
                else:
                    orphans.append(md_rel)
        # Every judged file was read whole: an entry for a file that is
        # linked after all is stale.
        stale = self.exemptions.unmatched(judged)

        # Report
        print("=" * 60)
        print("ORPHAN DOCUMENT CHECK")
        print("=" * 60)
        print(f"Total .md files scanned:  {len(all_md)}")
        print(f"Ignored (entry/tool):     {ignored}")
        print(f"Exempted (toml):          {exempted}")
        print(f"Referenced by others:     {len(referenced)}")
        print(f"Orphans found:            {len(orphans)}")
        print()

        if stale:
            print(stale_message(stale))
            print()
        if orphans:
            print("ORPHAN FILES (not linked from, or embedded in, any other document):")
            for o in orphans:
                print(f"  ✗ {o}")
            print()
            print("Fix: Add a link to each orphan from at least one other document.")
            print("     A whole class of files not meant to be linked is a scope rule in")
            print("     check_orphan_docs.py; one file that legitimately has no inbound link")
            print("     is an `orphan-docs` entry (no match) in lint-exemptions.toml.")
        if orphans or stale:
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

    try:
        checker = OrphanDocChecker(str(repo_root), verbose=args.verbose)
        exit_code = checker.run()
    except (RuntimeError, ExemptionFileError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    if args.ci:
        return exit_code
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
