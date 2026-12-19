#!/usr/bin/env python3
"""check_doc_links.py — 文件間交叉引用一致性檢查

掃描 repo 中的 Markdown 文件，驗證所有相對路徑連結和 §X.Y 引用的目標存在。

用法:
  python3 scripts/tools/lint/check_doc_links.py              # 顯示報告
  python3 scripts/tools/lint/check_doc_links.py --ci          # CI 模式（exit 1 if broken）
  python3 scripts/tools/lint/check_doc_links.py --verbose     # 顯示所有掃描的連結

例外：合法但在 repo 檔案系統上解析不到的連結（例如指向本機才會產生、不進 git 的
檔案）寫進 repo 根目錄的 lint-exemptions.toml，lint 名稱 ``doc-links``，``path`` 是
連結所在的 Markdown 檔、``match`` 是連結目標（``[text](<這段>)`` 括號內的原文）。
掃描每次都整檔讀，沒比對到任何壞連結的條目算過期（rc 1）。豁免檔讀不了是 rc 2。

由 mkdocs 在建置時搬進站內的頁面（``scripts/mkdocs/rule_packs_bridge.py`` 的
``RULE_PACK_DOCS``）以它們在站上的位置（``docs/rule-packs/<name>``）解析相對連結：
那是它們被讀的地方，``../index.md`` 在那裡指向 ``docs/index.md``。這是規則，不是例外。
"""

import os
import re
import sys
import unicodedata
from pathlib import Path
from collections import defaultdict
from typing import List, Tuple, Dict, Optional, Set

# Pull `try_utf8_stdout` from the shared compat lib at scripts/tools/.
# Migrated in #489 Phase B (was missing encoding setup → would crash on
# legacy Windows cp950/cp936 consoles when printing emoji to stdout).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_site_pages import BRIDGED_DOCS_SUBDIR, bridged_pages  # noqa: E402  (#5021)
from _lint_exemptions import (  # noqa: E402  (#5021)
    ExemptionFileError, LintExemptions, stale_message)

# 掃描範圍。`.agents/` is the neutral agent-instruction SSOT (TRK-361).
# Scanned here rather than its generated `.claude/**` mirror: the mirror is a
# byte-copy at the same depth, so the two carry identical links, and scanning
# both would double-report every break. Measured before this line existed: a
# deliberately broken link in AGENTS.md left all four doc gates green.
SCAN_DIRS = ("docs", "rule-packs", ".agents")
ROOT_MD_FILES = ("README.md", "README.en.md", "CHANGELOG.md", "CLAUDE.md", "AGENTS.md")


def in_exemption_scope(rel: str) -> bool:
    """A lint-exemptions.toml path this lint scans: a Markdown file under
    ``SCAN_DIRS`` or one of ``ROOT_MD_FILES`` (the selection
    ``DocLinkChecker._get_all_md_files`` makes, before dropping gitignored
    files, which the exemption checker refuses anyway as untracked)."""
    if rel in ROOT_MD_FILES:
        return True
    return rel.endswith(".md") and rel.split("/", 1)[0] in SCAN_DIRS


# ---------------------------------------------------------------------------
# GFM anchor generation — github.com heading-id semantics
# ---------------------------------------------------------------------------
# Authoritative rule (html-pipeline's TocFilter, which github.com runs, and
# which `github-slugger` reproduces character-for-character):
#
#     id = text.downcase
#     id.gsub!(/[^<word>\- ]/u, '')   # DELETE, never substitute
#     id.tr!(' ', '-')                # per-character, runs NOT collapsed
#
# `<word>` == Alphabetic | Mark | Decimal_Number | Connector_Punctuation, so:
#   * `_` (Pc) and ASCII `-` survive  →  `_defaults.yaml` → `_defaultsyaml`
#   * CJK (Lo) survives
#   * emoji (So), `*`, backtick, `:`, `（）` are deleted with NO `-` inserted
#     →  `:ok_hand: Single` → `ok_hand-single`
#   * tab / NBSP are NOT U+0020, so they are deleted rather than hyphenated
#   * leading/trailing `-` are NOT stripped — `## 🚀 Deploy` is `#-deploy`
# Repeated headings on one page get `-1`, `-2`, … (see `_GfmSlugger`).
#
# Alphabetic == L* | Nl | Other_Alphabetic.  stdlib `unicodedata` exposes
# general categories only, so `Nl` is listed explicitly and Other_Alphabetic
# is the one accepted gap — it costs the enclosed-letter symbols (`ⓐ`, `🅰`,
# category So, which github.com keeps).  Documented in the fixture-parity
# test; adding a dependency to close it is not worth it (see
# tests/lint/test_check_doc_links.py::TestGithubSluggerFixtures).
_GFM_KEEP_CATEGORIES = frozenset({"Nd", "Nl", "Pc"})

# One blockquote marker: ≤3 spaces of indent, `>`, and one optional space
# (CommonMark §5.1). Applied repeatedly for nested quotes.
_BLOCKQUOTE_MARKER = re.compile(r" {0,3}> ?")


def _gfm_slug(text: str) -> str:
    """Lowercase → drop non-word chars → each U+0020 becomes one `-`."""
    out: List[str] = []
    for ch in text.lower():
        if ch == " ":
            out.append("-")
        elif ch == "-":
            out.append(ch)
        else:
            category = unicodedata.category(ch)
            if category[0] in ("L", "M") or category in _GFM_KEEP_CATEGORIES:
                out.append(ch)
    return "".join(out)


def _gfm_anchor(heading_text: str) -> str:
    """Slug a raw Markdown heading the way github.com does.

    GitHub slugs the *rendered* text, so inline markup is reduced first.
    Emphasis / code markers (`*`, backtick, `~`) need no special-casing —
    they are non-`\\p{Word}` and get dropped by `_gfm_slug` anyway, which is
    exactly why `_` must NOT be pre-stripped alongside them.
    """
    text = heading_text.strip()
    # ATX closing sequence (CommonMark §4.2): a run of `#` at end-of-line is
    # part of the SYNTAX, not the text — but only when whitespace separates it
    # from the content. `## Foo ##` and `## Foo #` are both `foo`; `## Foo##`
    # keeps the hashes as text (they then vanish as punctuation, also `foo`).
    # Without this the trailing space becomes a dash and the anchor is `foo-`,
    # which is both a false red on the correct link and a false green on the
    # 404 one. The pre-rewrite slugger got this right only by accident, via a
    # `.strip("-")` that was itself wrong for leading dashes.
    text = re.sub(r"\s+#+[ \t]*$", "", text)
    text = re.sub(r"!\[([^\]]*)\]\([^\)]+\)", r"\1", text)  # image → alt text
    text = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", text)   # link → label
    return _gfm_slug(text)


class _GfmSlugger:
    """Page-scoped slugger: appends `-1`, `-2`, … to duplicate headings.

    Mirrors `github-slugger`'s counter, including its collision loop — the
    suffix keeps climbing until the result is unused, so a page holding both
    `Echo 1` and a later `Echo 1` yields `echo-1` then `echo-1-1`, and an
    `echo-1` heading after those becomes `echo-1-2` rather than stealing an
    id that is already taken.
    """

    def __init__(self) -> None:
        self._occurrences: Dict[str, int] = {}

    def dedup(self, base: str) -> str:
        """Apply the page-scoped duplicate suffix to an already-built slug."""
        result = base
        while result in self._occurrences:
            self._occurrences[base] += 1
            result = f"{base}-{self._occurrences[base]}"
        self._occurrences[result] = 0
        return result

    def slug(self, heading_text: str) -> str:
        return self.dedup(_gfm_anchor(heading_text))


class DocLinkChecker:
    """掃描並驗證 Markdown 文件中的交叉引用。"""

    def __init__(self, repo_root: str, verbose: bool = False):
        self.repo_root = Path(repo_root).resolve()
        self.verbose = verbose

        # 掃描範圍：見模組頂層的 SCAN_DIRS / ROOT_MD_FILES。
        self.scan_dirs = list(SCAN_DIRS)
        self.root_md_files = list(ROOT_MD_FILES)

        # Bilingual exemption list
        # Internal docs (docs/internal/) are exempt from bilingual requirements per project policy.
        # Only externally-facing docs need EN counterparts. Utility files also exempt.
        self.bilingual_exempt_paths = {
            "docs/internal/",
            # Agent instructions: ZH-primary SSOT policy (v2.8.0 S#101), same
            # class as docs/internal/ — read by tooling and maintainers.
            ".agents/",
            "AGENTS.md",
            "docs/CHANGELOG.md",
            "docs/includes/",
            "docs/tags.md",
            "docs/getting-started/README.md",
            # Navigation index pages (zh-only landing pages with Language switch banners)
            "docs/scenarios/README.md",
            # TODO(v2.7.0): translate vcs-integration-guide to .en.md
            "docs/vcs-integration-guide.md",
        }

        # lint-exemptions.toml (#5021). Raises ExemptionFileError (rc 2 in
        # _run): an unreadable file never reads as "nothing exempted".
        self.exemptions = LintExemptions("doc-links", scope="full",
                                         root=self.repo_root)
        self.stale_exemptions: list = []

        # Bridged site pages: their links resolve from where the site serves
        # them (docs/rule-packs/<name>), not from rule-packs/ on disk.
        self._bridged_site_dir = {
            page.resolve(): self.repo_root / "docs" / BRIDGED_DOCS_SUBDIR
            for page in bridged_pages(self.repo_root)
        }

        # 統計
        self.total_links_checked = 0
        self.broken_links = []
        self.broken_anchors = []
        self.section_refs_checked = 0
        self.broken_section_refs = []
        self.verbose_links = []

        # Cache: filepath -> set of anchor ids
        self._heading_cache: Dict[Path, Set[str]] = {}
        
        self.ignored_count = 0

        # Cross-language counterpart check results
        self.missing_counterparts = []

        # 已知的 section 參考格式：§X.Y (主章節.副章節)
        self.section_pattern = re.compile(r'§(\d+)\.(\d+)')
        
        # Cache md file list (rglob is expensive on mounted fs)
        self._md_files_cache: List[Path] = []
        self._gitignored: Optional[Set[str]] = None

        # 已知的 section 集合 (從 CLAUDE.md 和其他文件中解析)
        self.known_sections = self._extract_sections()

    def _gitignored_paths(self) -> Set[str]:
        """Untracked, git-ignored paths (mirrors generate_doc_map.py logic).

        Uses --directory so whole ignored subdirs show up as single entries;
        ``_is_gitignored`` walks the ancestor chain. Computed once per run."""
        if self._gitignored is None:
            import subprocess  # noqa: PLC0415
            found: Set[str] = set()
            try:
                out = subprocess.run(
                    ["git", "ls-files", "--others", "--ignored",
                     "--exclude-standard", "--directory"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    cwd=str(self.repo_root), timeout=10,
                )
                if out.returncode == 0:
                    for line in out.stdout.splitlines():
                        found.add(line.rstrip("/"))
            except (subprocess.SubprocessError, FileNotFoundError, OSError):
                pass  # git unavailable → no exclusion (safe default)
            self._gitignored = found
        return self._gitignored

    def _is_gitignored(self, p: Path) -> bool:
        # Lexical, not resolve(): a tracked symlink is judged by its own path.
        rel = os.path.relpath(os.path.normpath(str(p)), str(self.repo_root))
        if rel.startswith(os.pardir):
            return False  # outside the repository: not ours to judge
        rel = Path(rel).as_posix()
        ignored = self._gitignored_paths()
        if rel in ignored:
            return True
        ancestor = Path(rel).parent
        while ancestor.as_posix() not in {"", "."}:
            if ancestor.as_posix() in ignored:
                return True
            ancestor = ancestor.parent
        return False

    def _target_exists(self, target_path: Path) -> bool:
        """Exists in the tree CI checks out: a git-ignored file that only a
        reader's machine has (a generated snapshot) counts as missing, so a
        link to it reads the same on a workstation as on a clean checkout."""
        return target_path.exists() and not self._is_gitignored(target_path)

    def _is_ignored(self, source_file: Path, link_url: str) -> bool:
        """True when lint-exemptions.toml excuses this link (recording the use).

        The finding text an entry's ``match`` is compared against is the
        link target exactly as written between the parentheses."""
        rel = source_file.relative_to(self.repo_root).as_posix()
        return self.exemptions.exempt(rel, link_url, exact=True) is not None

    def _extract_sections(self) -> Set[str]:
        """從 Markdown 文件中提取已知的 section 編號。"""
        sections = set()
        
        # 掃描所有 Markdown 文件尋找 heading + section reference
        md_files = self._get_all_md_files()
        
        for md_file in md_files:
            try:
                with open(md_file, "r", encoding="utf-8") as f:
                    for line in f:
                        # 尋找 §X.Y 格式的 section reference
                        matches = self.section_pattern.findall(line)
                        for major, minor in matches:
                            sections.add(f"{major}.{minor}")
            except OSError:
                pass
        
        return sections

    def _get_all_md_files(self) -> List[Path]:
        """取得所有要掃描的 Markdown 文件（cached）。

        Excludes gitignored paths (via `git ls-files --others --ignored`).
        Internal time-bound docs like v2.*-planning.md live under
        docs/internal/ and are gitignored — skipping them here avoids
        scanning files that aren't part of the shipping docs corpus.
        """
        if self._md_files_cache:
            return self._md_files_cache

        _is_ignored = self._is_gitignored

        md_files = []

        # 掃描 docs/ 和 rule-packs/
        for scan_dir in self.scan_dirs:
            dir_path = self.repo_root / scan_dir
            if dir_path.exists():
                md_files.extend(
                    f for f in dir_path.rglob("*.md") if not _is_ignored(f)
                )

        # 掃描根目錄的 Markdown 文件
        for md_file in self.root_md_files:
            file_path = self.repo_root / md_file
            if file_path.exists() and not _is_ignored(file_path):
                md_files.append(file_path)

        self._md_files_cache = sorted(list(set(md_files)))
        return self._md_files_cache

    @staticmethod
    def _heading_to_anchor(heading_text: str) -> str:
        """Convert heading text to the anchor id github.com would emit.

        Thin wrapper over `_gfm_anchor` (see its module-level docstring for
        the rule and its provenance).  This returns the *base* slug; the
        `-1`/`-2` duplicate suffixes are page-scoped and therefore live in
        `_GfmSlugger`, which `_get_headings` drives.
        """
        return _gfm_anchor(heading_text)

    @staticmethod
    def _strip_html_comments(line: str) -> Tuple[str, bool]:
        """Remove HTML comments from one non-fenced line.

        Returns (remaining text, whether an unterminated comment BLOCK opened).

        Two CommonMark rules do the work here, and getting either wrong makes
        this swallow the rest of the file:

        * Only a `<!--` that STARTS a line (≤3 spaces of indent) begins an HTML
          block that can span lines. A `<!--` appearing mid-line — most often
          inside a code span, e.g. ``## the `<!--` marker`` — is inline text; if
          nothing closes it on that line it stays literal rather than opening a
          block. Treating it as a block opener silently deleted every heading
          below it.
        * `<!-->` and `<!--->` are NOT comments (a comment's text may not begin
          with `>` or `->`), so they must not open anything either.
        """
        out, i, opened = [], 0, False
        while True:
            start = line.find("<!--", i)
            if start == -1:
                out.append(line[i:])
                break
            if line[start + 4:start + 5] == ">" or line[start + 4:start + 6] == "->":
                out.append(line[i:start + 4])       # malformed → literal text
                i = start + 4
                continue
            end = line.find("-->", start + 4)
            if end != -1:
                out.append(line[i:start])
                i = end + 3
                continue
            # ⛔ ≤3 spaces, per CommonMark. A whitespace-only prefix is not
            # enough: at four spaces the line is an INDENTED CODE BLOCK and the
            # `<!--` is literal text, so opening a comment block there swallows
            # every heading below it — the same failure the mid-line case
            # already guards, arrived at by indentation instead.
            prefix = line[:start]
            if prefix.strip() or len(prefix) > 3:
                out.append(line[i:])                # mid-line / indented → literal
            else:
                out.append(line[i:start])
                opened = True
            break
        return "".join(out), opened

    def _get_headings(self, filepath: Path) -> Set[str]:
        """Extract all heading anchors from a Markdown file (cached)."""
        resolved = filepath.resolve()
        if resolved in self._heading_cache:
            return self._heading_cache[resolved]

        anchors: Set[str] = set()
        try:
            with open(resolved, "r", encoding="utf-8") as f:
                lines = f.readlines()

            # Fence state is (char, length): CommonMark closes a fence only with
            # the SAME character and at least the opening run length, so a ```
            # inside a ~~~~ block is content. A plain `startswith("```")` toggle
            # misses `~~~` blocks entirely — their `# comments` then register as
            # real headings and the anchor reads valid while GitHub 404s.
            fence: Optional[Tuple[str, int]] = None
            # `<!-- ... -->` may span lines; a heading inside one is not rendered,
            # so commenting a section out must rot its inbound links (that is the
            # whole point of this gate) rather than silently keep them green.
            in_html_comment = False
            # Page-scoped so repeated headings collect their GitHub `-1`/`-2`
            # variants (adds anchors, never removes any → cannot false-positive).
            slugger = _GfmSlugger()
            # Blockquote depth the open fence belongs to. GitHub mints ids for
            # headings inside `> ### x`, so markers are peeled before anything
            # else — but a fence lives only inside the quote that opened it: a
            # line with fewer `>` ends the quote and the fence with it, and at
            # depth 0 a `> ### x` inside a fence is literal content (#2273).
            fence_depth = 0
            for raw_line in lines:
                line = raw_line
                if not in_html_comment:
                    depth, rest = 0, line
                    while fence is None or depth < fence_depth:
                        m_quote = _BLOCKQUOTE_MARKER.match(rest)
                        if not m_quote:
                            break
                        depth, rest = depth + 1, rest[m_quote.end():]
                    if fence is not None and depth < fence_depth:
                        fence = None
                        # The quote closed; re-read the line at its own depth.
                        depth, rest = 0, line
                        while (m_quote := _BLOCKQUOTE_MARKER.match(rest)):
                            depth, rest = depth + 1, rest[m_quote.end():]
                    line = rest

                # ⛔ ORDER MATTERS, and the obvious order is wrong. Comments must
                # be resolved INSIDE the fence state, never before it: a fenced
                # block is literal content, so a stray `<!--` in a ```markdown
                # example is text, not a comment opener. Stripping first let one
                # such line swallow its own closing fence and then every heading
                # to EOF — one benign doc example turned 0 broken anchors into 30.
                if in_html_comment:
                    end = line.find("-->")
                    if end == -1:
                        continue
                    line = line[end + 3:]
                    in_html_comment = False
                else:
                    stripped = line.strip()
                    # ⛔ Same three-space limit as the comment opener above:
                    # CommonMark recognises a fence — opening OR closing — only
                    # at ≤3 spaces of indent. At four it is indented-code
                    # content, and letting it toggle `fence` here inverts the
                    # in-code/out-of-code state for the whole rest of the file.
                    indent = len(line) - len(line.lstrip(" "))
                    fence_m = (re.match(r"^(`{3,}|~{3,})", stripped)
                               if indent <= 3 else None)
                    if fence_m:
                        char, run = fence_m.group(1)[0], len(fence_m.group(1))
                        if fence is None:
                            # An opening fence's info string may not contain backticks.
                            if not (char == "`" and "`" in stripped[run:]):
                                fence = (char, run)
                                fence_depth = depth
                            continue
                        if (char == fence[0] and run >= fence[1]
                                and not stripped[run:].strip()):
                            fence = None
                        continue
                    if fence is not None:
                        continue

                line, in_html_comment = self._strip_html_comments(line)
                m = re.match(r"^(#{1,6})\s+(.+)", line)
                if m:
                    heading_text = m.group(2).strip()
                    anchor = slugger.slug(heading_text)
                    if anchor:
                        anchors.add(anchor)
        except OSError:
            pass

        self._heading_cache[resolved] = anchors
        return anchors

    @staticmethod
    def _fuzzy_best(needle: str, haystack: Set[str],
                    threshold: float = 0.5) -> str:
        """Find the best fuzzy match for needle in haystack.

        Uses a simple ratio based on longest common subsequence length.
        Returns the best match or '' if below threshold.
        """
        def _lcs_len(a: str, b: str) -> int:
            m, n = len(a), len(b)
            if m == 0 or n == 0:
                return 0
            prev = [0] * (n + 1)
            for i in range(1, m + 1):
                curr = [0] * (n + 1)
                for j in range(1, n + 1):
                    if a[i - 1] == b[j - 1]:
                        curr[j] = prev[j - 1] + 1
                    else:
                        curr[j] = max(prev[j], curr[j - 1])
                prev = curr
            return prev[n]

        best_score = 0.0
        best_match = ""
        for candidate in haystack:
            max_len = max(len(needle), len(candidate))
            if max_len == 0:
                continue
            score = _lcs_len(needle, candidate) / max_len
            if score > best_score:
                best_score = score
                best_match = candidate
        return best_match if best_score >= threshold else ""

    def _check_anchor(self, target_path: Path, anchor: str,
                      source_file: Path, line_num: int,
                      link_url: str) -> None:
        """Validate that an anchor exists in the target file's headings."""
        if not anchor:
            return
        if target_path.suffix.lower() not in (".md", ".markdown"):
            # GitHub renders non-Markdown blobs as source; the ONLY anchors it
            # offers are line refs (`#L42`). Slugging a .yaml's `#` comments as
            # if they were headings invents anchors that do not exist —
            # configmap-rules-platform.yaml alone yields 39 phantoms — so a
            # bogus link reads valid while the one real form (`#L42`) reads broken.
            # GitHub also mints column permalinks (`#L42C5-L48C10`) when a
            # selection does not span whole lines; rejecting those reports a
            # link that actually resolves.
            if not re.fullmatch(r"L\d+(C\d+)?(-L\d+(C\d+)?)?", anchor):
                if self._is_ignored(source_file, link_url):
                    self.ignored_count += 1
                    return
                self.broken_anchors.append({
                    "file": source_file.relative_to(self.repo_root),
                    "line": line_num,
                    "link": link_url,
                    "anchor": anchor,
                    "best_match": None,
                    "available": [f"(non-Markdown target; only #L<n> line refs "
                                  f"exist on {target_path.name})"],
                })
            return
        headings = self._get_headings(target_path)
        if not headings:
            # No headings extracted — skip (might be non-standard format)
            return
        if anchor not in headings:
            if self._is_ignored(source_file, link_url):
                self.ignored_count += 1
                return
            best = self._fuzzy_best(anchor, headings)
            self.broken_anchors.append({
                "file": source_file.relative_to(self.repo_root),
                "line": line_num,
                "link": link_url,
                "anchor": anchor,
                "best_match": best,
                "available": sorted(headings)[:5],
            })

    @staticmethod
    def _build_code_block_set(lines: List[str]) -> Set[int]:
        """Pre-compute the set of line numbers inside code blocks.

        Returns a set of 0-based line indices that are inside fenced
        code blocks.  O(n) instead of O(n²).
        """
        in_code: Set[int] = set()
        inside = False
        for i, line in enumerate(lines):
            if line.strip().startswith("```"):
                inside = not inside
                in_code.add(i)
                continue
            if inside:
                in_code.add(i)
        return in_code

    def _is_external_url(self, url: str) -> bool:
        """檢查是否為外部 URL。"""
        return url.startswith("http://") or url.startswith("https://")

    def _resolve_link_path(self, source_file: Path, link: str) -> Tuple[Path, bool]:
        """
        解析相對連結為絕對路徑。

        Returns:
            (resolved_path, is_valid) - resolved_path 可能不存在，is_valid 表示路徑是否有效
        """
        # 移除 anchor 和 query string (e.g. jsx-loader.html?component=...)
        file_part = link.split("#")[0].split("?")[0]

        if not file_part:
            # 純 anchor，指向同一檔案
            return source_file, True

        # 相對於來源檔案的目錄 — resolve() 讓 symlink (如 docs/README-root.md
        # → ../README.md) 產生的相對連結能正確指向 repo root。
        try:
            resolved_source = source_file.resolve()
            source_dir = resolved_source.parent
        except OSError:
            resolved_source, source_dir = source_file, source_file.parent
        # A bridged page is read on the site, at docs/rule-packs/<name>.
        source_dir = self._bridged_site_dir.get(resolved_source, source_dir)
        joined = source_dir / file_part

        # 用 lexical normpath 先做一次路徑計算（不 follow symlink），
        # 這樣才能偵測 docs/rule-packs/... 這種跨 symlink 的路徑。
        lexical = Path(os.path.normpath(str(joined)))
        lexical_rel = ""
        try:
            lexical_rel = lexical.relative_to(self.repo_root).as_posix()
        except ValueError:
            pass

        # rule-packs/ lives at the repo ROOT (real artifact dir); the docs site
        # surfaces its *.md via a mkdocs build-time hook (
        # scripts/mkdocs/rule_packs_bridge.py) — there is no docs/rule-packs symlink anymore.
        # In-content links use site-root form (e.g. `../rule-packs/README.md`)
        # that resolves lexically to docs/rule-packs/..., which does not exist on
        # disk at lint time. Rewrite that prefix to the real root rule-packs/...
        # so filesystem link validation still passes. (Also covers the legacy
        # symlink-as-text / FUSE-materialized cases for older checkouts.)
        if (lexical_rel.startswith("docs/rule-packs/")
                or lexical_rel == "docs/rule-packs"):
            alt_rel = lexical_rel.replace("docs/rule-packs", "rule-packs", 1)
            return self.repo_root / alt_rel, True

        try:
            target_path = joined.resolve()
        except OSError:
            target_path = lexical

        # 檢查是否在 repo 範圍內
        try:
            target_path.relative_to(self.repo_root)
        except ValueError:
            # 超出 repo 範圍
            return target_path, False

        return target_path, True

    def _find_suggestions(self, broken_link: str, source_file: Path) -> str:
        """建議可能的修正。"""
        suggestions = []
        
        # 1. 檢查是否為 typo（常見的檔名變更）
        all_md_files = self._get_all_md_files()
        broken_name = Path(broken_link.split("#")[0]).name
        
        for md_file in all_md_files:
            if md_file.name == broken_name:
                # 找到同名檔案，提示相對路徑
                try:
                    rel_path = md_file.relative_to(source_file.parent)
                    suggestions.append(f"Try: [{broken_name}]({rel_path})")
                except ValueError:
                    pass
        
        # 2. 檢查大小寫差異
        if broken_link.lower() != broken_link:
            suggestions.append(f"Check: case sensitivity (use lowercase)")
        
        # 3. 檢查是否應該在 docs/ 中
        if not broken_link.startswith("docs/"):
            docs_candidate = self.repo_root / "docs" / broken_link.split("#")[0]
            if docs_candidate.exists():
                suggestions.append(f"Try: [text](docs/{broken_link})")
        
        return " | ".join(suggestions) if suggestions else "(no suggestions)"

    def scan_file(self, md_file: Path) -> None:
        """掃描單一 Markdown 文件。"""
        try:
            with open(md_file, "r", encoding="utf-8") as f:
                lines = f.readlines()
        except OSError as e:
            print(f"ERROR: Cannot read {md_file}: {e}", file=sys.stderr)
            return
        
        # Markdown 連結模式：[text](path)
        link_pattern = re.compile(r'\[([^\]]+)\]\(([^\)]+)\)')
        code_lines = self._build_code_block_set(lines)

        for line_num, line in enumerate(lines, 1):
            # 跳過程式碼區塊
            if (line_num - 1) in code_lines:
                continue
            
            # 尋找所有連結
            for match in link_pattern.finditer(line):
                link_text = match.group(1)
                link_url = match.group(2)
                
                self.total_links_checked += 1
                
                # 跳過外部 URL
                if self._is_external_url(link_url):
                    if self.verbose:
                        self.verbose_links.append(
                            f"  {md_file.relative_to(self.repo_root)}:{line_num} "
                            f"[EXTERNAL] {link_url}"
                        )
                    continue
                
                # 解析路徑
                target_path, is_valid = self._resolve_link_path(md_file, link_url)
                
                if self.verbose:
                    status = "OK" if self._target_exists(target_path) else "BROKEN"
                    self.verbose_links.append(
                        f"  {md_file.relative_to(self.repo_root)}:{line_num} "
                        f"[{status}] {link_url} -> {target_path.relative_to(self.repo_root) if target_path.exists() else '(not found)'}"
                    )
                
                # 檢查目標是否存在
                if not self._target_exists(target_path):
                    if self._is_ignored(md_file, link_url):
                        self.ignored_count += 1
                        continue
                    suggestion = self._find_suggestions(link_url, md_file)
                    self.broken_links.append({
                        "file": md_file.relative_to(self.repo_root),
                        "line": line_num,
                        "link": link_url,
                        "target": target_path.relative_to(self.repo_root) if is_valid else link_url,
                        "suggestion": suggestion,
                        "source_line": line.strip()
                    })
                elif "#" in link_url:
                    # File exists — validate anchor (an exemption is applied,
                    # and recorded as used, only when the anchor is broken)
                    anchor = link_url.split("#", 1)[1]
                    self._check_anchor(
                        target_path, anchor, md_file, line_num, link_url)
            
            # 掃描 §X.Y section 參考
            section_matches = self.section_pattern.findall(line)
            for major, minor in section_matches:
                section_ref = f"{major}.{minor}"
                self.section_refs_checked += 1
                
                if section_ref not in self.known_sections:
                    self.broken_section_refs.append({
                        "file": md_file.relative_to(self.repo_root),
                        "line": line_num,
                        "ref": section_ref,
                        "source_line": line.strip()
                    })

    def _is_bilingual_exempt(self, doc_path: str) -> bool:
        """Check if a file is exempt from bilingual requirements.

        Internal docs (docs/internal/) are exempt per project policy.
        Utility/infrastructure files (CHANGELOG, includes, tags, etc.) are also exempt.
        Only externally-facing docs need EN counterparts.
        """
        for exempt_prefix in self.bilingual_exempt_paths:
            if doc_path.startswith(exempt_prefix):
                return True
        return False

    def check_cross_language_counterparts(self):
        """Check that zh docs have en counterparts and vice versa.

        For each .en.md file, verify the zh counterpart exists (without .en).
        For each zh .md file (not .en.md), check if an .en.md counterpart exists.
        Only checks docs/ directory (not root files like CHANGELOG.md).

        Files under docs/internal/ and utility files are exempt from bilingual
        requirements per project policy.
        """
        docs_path = self.repo_root / "docs"
        if not docs_path.is_dir():
            return

        # Collect all .en.md files
        en_files = set()
        zh_files = set()
        for f in docs_path.rglob("*.md"):
            rel = f.relative_to(docs_path)
            if f.name.endswith(".en.md"):
                en_files.add(str(rel))
            else:
                zh_files.add(str(rel))

        # Check each .en.md has a zh counterpart
        for en_rel in sorted(en_files):
            zh_rel = en_rel.replace(".en.md", ".md")
            if zh_rel not in zh_files:
                # Skip if exempt
                if self._is_bilingual_exempt(f"docs/{zh_rel}"):
                    continue
                self.missing_counterparts.append({
                    "file": f"docs/{en_rel}",
                    "missing": f"docs/{zh_rel}",
                    "direction": "en→zh",
                })

        # Check each zh .md has an .en.md counterpart (only for files
        # where at least one .en.md exists in the same directory)
        en_dirs = {str(Path(e).parent) for e in en_files}
        for zh_rel in sorted(zh_files):
            # Skip if exempt
            if self._is_bilingual_exempt(f"docs/{zh_rel}"):
                continue
            zh_dir = str(Path(zh_rel).parent)
            if zh_dir not in en_dirs:
                continue  # Skip dirs without any .en.md files
            en_rel = zh_rel.replace(".md", ".en.md")
            if en_rel not in en_files:
                self.missing_counterparts.append({
                    "file": f"docs/{zh_rel}",
                    "missing": f"docs/{en_rel}",
                    "direction": "zh→en",
                })

    def run(self) -> int:
        """執行掃描並返回 exit code。"""
        print("Scanning documentation files for broken links...\n")

        md_files = self._get_all_md_files()
        print(f"Found {len(md_files)} Markdown files to scan.\n")
        
        for md_file in md_files:
            self.scan_file(md_file)
        # Every scanned file was read whole: an entry for one of them that
        # excused no broken link is stale.
        self.stale_exemptions = self.exemptions.unmatched(
            f.relative_to(self.repo_root).as_posix() for f in md_files)

        # Cross-language counterpart check
        self.check_cross_language_counterparts()

        # 列印詳細連結（如果 --verbose）
        if self.verbose and self.verbose_links:
            print("=" * 70)
            print("DETAILED LINK SCAN RESULTS:")
            print("=" * 70)
            for line in self.verbose_links:
                print(line)
            print()
        
        # 列印統計摘要
        print("=" * 70)
        print("SCAN SUMMARY:")
        print("=" * 70)
        print(f"Total links checked: {self.total_links_checked}")
        print(f"Broken links found: {len(self.broken_links)}")
        print(f"Broken anchors found: {len(self.broken_anchors)}")
        if self.ignored_count:
            print(f"Ignored (via lint-exemptions.toml): {self.ignored_count}")
        print(f"Section references checked: {self.section_refs_checked}")
        print(f"Broken section references: {len(self.broken_section_refs)}")
        if self.missing_counterparts:
            print(f"Missing language counterparts: {len(self.missing_counterparts)}")
        print()
        
        # 列印破損的連結
        if self.broken_links:
            print("=" * 70)
            print("BROKEN LINKS:")
            print("=" * 70)
            for broken in self.broken_links:
                print(f"\nFile: {broken['file']}:{broken['line']}")
                print(f"  Link: [{broken['link']}]")
                print(f"  Target: {broken['target']}")
                print(f"  Suggestion: {broken['suggestion']}")
                print(f"  Source: {broken['source_line'][:80]}")
        
        # 列印破損的 anchor
        if self.broken_anchors:
            print("\n" + "=" * 70)
            print("BROKEN ANCHORS:")
            print("=" * 70)
            for broken in self.broken_anchors:
                print(f"\nFile: {broken['file']}:{broken['line']}")
                print(f"  Link: {broken['link']}")
                print(f"  Missing anchor: #{broken['anchor']}")
                best = broken.get("best_match", "")
                if best:
                    print(f"  Best match: #{best}")
                elif broken['available']:
                    print(f"  Similar: {', '.join(broken['available'][:5])}")

        # 列印破損的 section 參考
        if self.broken_section_refs:
            print("\n" + "=" * 70)
            print("BROKEN SECTION REFERENCES:")
            print("=" * 70)
            for broken in self.broken_section_refs:
                print(f"\nFile: {broken['file']}:{broken['line']}")
                print(f"  Reference: §{broken['ref']}")
                print(f"  Known sections: {', '.join(sorted(self.known_sections)[:10])}")
                if len(self.known_sections) > 10:
                    print(f"              ... and {len(self.known_sections) - 10} more")
                print(f"  Source: {broken['source_line'][:80]}")
        
        # 列印缺失的語言對應檔案
        if self.missing_counterparts:
            print("\n" + "=" * 70)
            print("MISSING LANGUAGE COUNTERPARTS:")
            print("=" * 70)
            for entry in self.missing_counterparts:
                print(f"\n  File: {entry['file']}")
                print(f"  Missing: {entry['missing']}")
                print(f"  Direction: {entry['direction']}")

        if self.stale_exemptions:
            print("\n" + "=" * 70)
            print(stale_message(self.stale_exemptions))

        print("\n" + "=" * 70)

        # 返回 exit code
        if (self.broken_links or self.broken_anchors or self.broken_section_refs
                or self.stale_exemptions):
            return EXIT_VIOLATION
        else:
            print("✓ All links and section references are valid!")
            return EXIT_OK


def _fix_broken_anchors(broken_anchors: list, repo_root: Path) -> int:
    """Fix broken anchor links in source files.

    For each broken anchor with a fuzzy best_match, replaces
    `#old_anchor` with `#best_match` in the source file.

    Returns number of fixes applied.
    """
    # Group fixes by file to batch I/O
    fixes_by_file: Dict[Path, List[tuple]] = defaultdict(list)
    for entry in broken_anchors:
        best = entry.get("best_match", "")
        if not best:
            continue
        src_file = repo_root / entry["file"]
        old_anchor = entry["anchor"]
        fixes_by_file[src_file].append((old_anchor, best, entry["link"]))

    fixed_count = 0
    lines: List[str] = []
    # #4250: one entry per file, not per name — two names of one file (a
    # hard link in another directory) are one `(st_dev, st_ino)`: read once,
    # and the second name's fixes apply to the text the first one left.
    pending: Dict[tuple, list] = {}
    for fpath, fixes in fixes_by_file.items():
        st = os.stat(fpath)
        key = (st.st_dev, st.st_ino)
        if key in pending:
            content = pending[key][1]
        else:
            content = fpath.read_text(encoding="utf-8")
            pending[key] = [fpath, content, content]
        new_content = content
        for old_anchor, new_anchor, link_url in fixes:
            # Replace the exact link reference
            old_link = f"#{old_anchor}"
            new_link = f"#{new_anchor}"
            if old_link in new_content:
                new_content = new_content.replace(old_link, new_link, 1)
                lines.append(f"  🔧 {fpath.relative_to(repo_root)}: "
                             f"#{old_anchor} → #{new_anchor}")
                fixed_count += 1

        pending[key][1] = new_content

    writes = [(path, text) for path, text, original in pending.values() if text != original]
    if writes:
        # #3981: atomic, through the artifact entry; a failure is rc 2,
        # named (`main` wraps the `--fix-anchors` run). Imported here, not at the top: `_lib_io` imports PyYAML,
        # and the read-only modes run where there is none (a `language: python`
        # hook with no additional_dependencies; docs-ci). #4250: every file
        # judged writable before the first is written; the fixes are named
        # once all are.
        from _lib_io import write_repo_artifacts  # noqa: E402, PLC0415
        write_repo_artifacts(writes)
    for line in lines:
        print(line)

    return fixed_count


def main():
    """CLI entry point: 文件間交叉引用一致性檢查."""
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description="Check markdown cross-references for consistency"
    )
    parser.add_argument(
        "--ci",
        action="store_true",
        help="CI mode: exit with code 1 if broken links found"
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Show detailed scan results for all links"
    )
    parser.add_argument(
        "--fix-anchors",
        action="store_true",
        help="Auto-fix broken #anchor links using fuzzy heading match"
    )
    parser.add_argument(
        "--repo-root",
        default=".",
        help="Repository root directory (default: current directory)"
    )
    
    args = parser.parse_args()
    if args.fix_anchors:
        # The one mode that writes; see `_fix_broken_anchors` for why the
        # import is here.
        from _lib_io import exit_on_output_write_error  # noqa: E402, PLC0415
        return exit_on_output_write_error(_run)(args)
    return _run(args)


def _run(args):
    # 確定 repo 根目錄
    repo_root = Path(args.repo_root).resolve()
    if not (repo_root / "docs").exists() and not (repo_root / "README.md").exists():
        print(f"ERROR: Cannot find documentation directory in {repo_root}", file=sys.stderr)
        print(f"       Expected to find 'docs/' or 'README.md' in repo root", file=sys.stderr)
        return EXIT_CALLER_ERROR
    
    try:
        checker = DocLinkChecker(str(repo_root), verbose=args.verbose)
    except ExemptionFileError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    exit_code = checker.run()

    # --fix-anchors: auto-fix broken anchors with fuzzy match
    if args.fix_anchors and checker.broken_anchors:
        fixed = _fix_broken_anchors(checker.broken_anchors, repo_root)
        if fixed > 0:
            print(f"\n🔧 Fixed {fixed} broken anchor(s). Re-run to verify.")

    if args.ci:
        return exit_code
    else:
        # 非 CI 模式下始終返回 0
        return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
