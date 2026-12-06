"""Tests for check_frontmatter_versions.py — Frontmatter version global scan."""
import os
import sys

import pytest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "tools", "lint"))
import check_frontmatter_versions as cfv
from _lib_exitcodes import EXIT_CALLER_ERROR, emit_result  # (#3216: in-process main() → exit status)


# ============================================================
# Unit Tests — extract_frontmatter
# ============================================================

class TestExtractFrontmatter:
    """Tests for frontmatter parsing from markdown files."""

    def test_basic_frontmatter(self, tmp_path):
        """有 frontmatter 且含 version 欄位的標準情況"""
        f = tmp_path / "test.md"
        f.write_text("---\ntitle: Test\nversion: v2.0.0\n---\n# Hello\n",
                      encoding="utf-8")
        info = cfv.extract_frontmatter(f)
        assert info.has_frontmatter is True
        assert info.version == "2.0.0"
        assert info.version_line > 0

    def test_no_frontmatter(self, tmp_path):
        """沒有 frontmatter 的 markdown"""
        f = tmp_path / "test.md"
        f.write_text("# Hello\nSome content\n", encoding="utf-8")
        info = cfv.extract_frontmatter(f)
        assert info.has_frontmatter is False
        assert info.version is None

    def test_frontmatter_without_version(self, tmp_path):
        """有 frontmatter 但無 version 欄位"""
        f = tmp_path / "test.md"
        f.write_text("---\ntitle: Test\ntags: [a, b]\n---\n# Hello\n",
                      encoding="utf-8")
        info = cfv.extract_frontmatter(f)
        assert info.has_frontmatter is True
        assert info.version is None

    def test_version_with_v_prefix(self, tmp_path):
        """version 有 v 前綴 — 應自動去除"""
        f = tmp_path / "test.md"
        f.write_text('---\nversion: v1.5.0\n---\n', encoding="utf-8")
        info = cfv.extract_frontmatter(f)
        assert info.version == "1.5.0"

    def test_version_without_prefix(self, tmp_path):
        """version 無前綴的情況"""
        f = tmp_path / "test.md"
        f.write_text('---\nversion: 2.0.0\n---\n', encoding="utf-8")
        info = cfv.extract_frontmatter(f)
        assert info.version == "2.0.0"

    def test_version_quoted(self, tmp_path):
        """version 值被引號包覆"""
        f = tmp_path / "test.md"
        f.write_text('---\nversion: "v2.0.0"\n---\n', encoding="utf-8")
        info = cfv.extract_frontmatter(f)
        assert info.version == "2.0.0"

    def test_empty_file(self, tmp_path):
        """空檔案"""
        f = tmp_path / "test.md"
        f.write_text("", encoding="utf-8")
        info = cfv.extract_frontmatter(f)
        assert info.has_frontmatter is False

    def test_only_delimiters(self, tmp_path):
        """只有 frontmatter 分隔符沒有內容"""
        f = tmp_path / "test.md"
        f.write_text("---\n---\n", encoding="utf-8")
        info = cfv.extract_frontmatter(f)
        assert info.has_frontmatter is True
        assert info.version is None

    def test_version_line_number(self, tmp_path):
        """確認 version_line 指向正確行"""
        f = tmp_path / "test.md"
        f.write_text("---\ntitle: Test\nlang: zh\nversion: v2.0.0\n---\n",
                      encoding="utf-8")
        info = cfv.extract_frontmatter(f)
        assert info.version_line == 4


# ============================================================
# Unit Tests — detect_drift
# ============================================================

class TestDetectDrift:
    """Tests for version drift detection."""

    def test_no_drift(self, tmp_path):
        """所有版號一致 — 無漂移"""
        infos = [
            cfv.FrontmatterInfo(
                file_path=tmp_path / "a.md",
                relative_path="docs/a.md",
                version="2.0.0",
                version_line=3,
                has_frontmatter=True,
            ),
        ]
        items = cfv.detect_drift(infos, "2.0.0")
        assert len(items) == 0

    def test_version_mismatch(self, tmp_path):
        """版號不匹配 — 回報 error"""
        infos = [
            cfv.FrontmatterInfo(
                file_path=tmp_path / "a.md",
                relative_path="docs/a.md",
                version="1.9.0",
                version_line=3,
                has_frontmatter=True,
            ),
        ]
        items = cfv.detect_drift(infos, "2.0.0")
        assert len(items) == 1
        assert items[0].severity == "error"
        assert items[0].current_version == "1.9.0"

    def test_missing_version_field(self, tmp_path):
        """有 frontmatter 但無 version — 回報 warning"""
        infos = [
            cfv.FrontmatterInfo(
                file_path=tmp_path / "a.md",
                relative_path="docs/a.md",
                version=None,
                has_frontmatter=True,
            ),
        ]
        items = cfv.detect_drift(infos, "2.0.0")
        assert len(items) == 1
        assert items[0].severity == "warn"

    def test_no_frontmatter_skipped(self, tmp_path):
        """無 frontmatter 的文件應被跳過"""
        infos = [
            cfv.FrontmatterInfo(
                file_path=tmp_path / "a.md",
                relative_path="docs/a.md",
                has_frontmatter=False,
            ),
        ]
        items = cfv.detect_drift(infos, "2.0.0")
        assert len(items) == 0

    def test_mixed_results(self, tmp_path):
        """混合情況"""
        infos = [
            cfv.FrontmatterInfo(file_path=tmp_path / "ok.md",
                                relative_path="docs/ok.md",
                                version="2.0.0", version_line=3,
                                has_frontmatter=True),
            cfv.FrontmatterInfo(file_path=tmp_path / "old.md",
                                relative_path="docs/old.md",
                                version="1.0.0", version_line=3,
                                has_frontmatter=True),
            cfv.FrontmatterInfo(file_path=tmp_path / "missing.md",
                                relative_path="docs/missing.md",
                                version=None,
                                has_frontmatter=True),
            cfv.FrontmatterInfo(file_path=tmp_path / "nofm.md",
                                relative_path="docs/nofm.md",
                                has_frontmatter=False),
        ]
        items = cfv.detect_drift(infos, "2.0.0")
        assert len(items) == 2  # old + missing


# ============================================================
# Unit Tests — scan_docs
# ============================================================

class TestScanDocs:
    """Tests for directory scanning."""

    def test_scan_finds_md_files(self, tmp_path):
        """掃描目錄下的 .md 文件"""
        (tmp_path / "a.md").write_text("---\nversion: v1.0.0\n---\n",
                                        encoding="utf-8")
        (tmp_path / "b.md").write_text("# No frontmatter\n",
                                        encoding="utf-8")
        results = cfv.scan_docs(tmp_path)
        assert len(results) == 2

    def test_scan_recursive(self, tmp_path):
        """遞迴掃描子目錄"""
        sub = tmp_path / "sub"
        sub.mkdir()
        (sub / "deep.md").write_text("---\nversion: v2.0.0\n---\n",
                                      encoding="utf-8")
        results = cfv.scan_docs(tmp_path)
        assert len(results) == 1

    def test_scan_skips_hidden(self, tmp_path):
        """跳過隱藏目錄"""
        hidden = tmp_path / ".hidden"
        hidden.mkdir()
        (hidden / "secret.md").write_text("---\nversion: v1.0.0\n---\n",
                                           encoding="utf-8")
        results = cfv.scan_docs(tmp_path)
        assert len(results) == 0

    def test_scan_empty_dir(self, tmp_path):
        """空目錄返回空列表"""
        results = cfv.scan_docs(tmp_path)
        assert len(results) == 0


class TestBridgedSitePages:
    """#4251: the rule-pack pages the mkdocs bridge serves are site pages,
    judged at their source; its transient docs/rule-packs/ copy is not."""

    def _tree(self, tmp_path, source_version, copy_version=None):
        docs = tmp_path / "docs"
        docs.mkdir()
        (docs / "a.md").write_text("---\nversion: v2.9.0\n---\n", encoding="utf-8")
        (tmp_path / "rule-packs").mkdir()
        for name in ("README.md", "ALERT-REFERENCE.md", "ALERT-REFERENCE.en.md"):
            (tmp_path / "rule-packs" / name).write_text(
                f"---\nversion: {source_version}\n---\n", encoding="utf-8")
        if copy_version:
            (docs / "rule-packs").mkdir()
            (docs / "rule-packs" / "README.md").write_text(
                f"---\nversion: {copy_version}\n---\n", encoding="utf-8")
        return docs

    def test_a_stale_bridged_page_is_an_error(self, tmp_path):
        docs = self._tree(tmp_path, "v1.12.0")
        items = cfv.detect_drift(cfv.scan_site_pages(docs), "2.9.0")
        assert sorted(Path(i.file).name for i in items if i.severity == "error") == [
            "ALERT-REFERENCE.en.md", "ALERT-REFERENCE.md", "README.md"]

    def test_the_transient_copy_is_not_judged(self, tmp_path):
        """A copy a failed build left behind is gitignored and not the page."""
        docs = self._tree(tmp_path, "v2.9.0", copy_version="v1.12.0")
        scanned = cfv.scan_site_pages(docs)
        assert not [s for s in scanned if "docs/rule-packs" in Path(s.file_path).as_posix()]
        assert not [i for i in cfv.detect_drift(scanned, "2.9.0") if i.severity == "error"]

    def test_the_repository_judges_its_bridged_pages(self):
        names = {Path(s.relative_path).as_posix() for s in cfv.scan_site_pages(cfv.DOCS_DIR)}
        assert {"rule-packs/README.md", "rule-packs/ALERT-REFERENCE.md",
                "rule-packs/ALERT-REFERENCE.en.md"} <= names

    def test_scan_nonexistent_dir(self, tmp_path):
        """不存在的目錄返回空列表"""
        results = cfv.scan_docs(tmp_path / "nonexistent")
        assert len(results) == 0


# ============================================================
# Unit Tests — fix_drift
# ============================================================

class TestFixDrift:
    """Tests for in-place version fix."""

    def test_fix_updates_version(self, tmp_path, monkeypatch):
        """修復版號漂移 — 原地更新"""
        monkeypatch.setattr(cfv, "REPO_ROOT", tmp_path)
        doc = tmp_path / "docs" / "test.md"
        doc.parent.mkdir(parents=True)
        doc.write_text("---\ntitle: Test\nversion: v1.0.0\n---\n# Hello\n",
                        encoding="utf-8")

        items = [cfv.DriftItem(
            file="docs/test.md", line=3,
            current_version="1.0.0", expected_version="2.0.0",
            severity="error",
        )]
        fixed = cfv.fix_drift(items, "2.0.0")
        assert fixed == 1
        content = doc.read_text(encoding="utf-8")
        assert "version: v2.0.0" in content

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
    @pytest.mark.parametrize("mode", [0o644, 0o755], ids=oct)
    def test_fix_leaves_the_doc_with_the_mode_it_was_checked_out_with(
            self, tmp_path, monkeypatch, mode):
        """#3107: a doc is a tracked file. `--fix` used to leave every doc it
        touched 0600, which `git status` does not show."""
        monkeypatch.setattr(cfv, "REPO_ROOT", tmp_path)
        doc = tmp_path / "docs" / "test.md"
        doc.parent.mkdir(parents=True)
        doc.write_text("---\ntitle: Test\nversion: v1.0.0\n---\n# Hello\n",
                       encoding="utf-8")
        doc.chmod(mode)
        items = [cfv.DriftItem(
            file="docs/test.md", line=3,
            current_version="1.0.0", expected_version="2.0.0",
            severity="error",
        )]
        assert cfv.fix_drift(items, "2.0.0") == 1
        assert "version: v2.0.0" in doc.read_text(encoding="utf-8")
        assert os.stat(doc).st_mode & 0o7777 == mode

    def test_fix_skips_warnings(self, tmp_path, monkeypatch):
        """只修復 error，跳過 warning（missing version）"""
        monkeypatch.setattr(cfv, "REPO_ROOT", tmp_path)
        items = [cfv.DriftItem(
            file="docs/test.md", line=1,
            current_version="(missing)", expected_version="2.0.0",
            severity="warn",
        )]
        fixed = cfv.fix_drift(items, "2.0.0")
        assert fixed == 0


# ============================================================
# Unit Tests — read_platform_version
# ============================================================


class TestReadPlatformVersion:
    """Tests for read_platform_version supporting both CLAUDE.md header formats."""

    def test_inline_format(self, tmp_path, monkeypatch):
        """Inline format: ``## 專案概覽 (v2.0.0)`` — the early format."""
        claude = tmp_path / "CLAUDE.md"
        claude.write_text("## 專案概覽 (v2.0.0)\n", encoding="utf-8")
        monkeypatch.setattr(cfv, "CLAUDE_MD", claude)
        assert cfv.read_platform_version() == "2.0.0"

    def test_body_format(self, tmp_path, monkeypatch):
        """Body format: ``## 專案概覽`` + bold tagline with version on next line.

        This mirrors the current CLAUDE.md (v2.6.0+) layout where the
        heading is separated from the version-bearing tagline by a blank
        line, e.g.::

            ## 專案概覽

            **Multi-Tenant Dynamic Alerting 平台 (v2.6.0)** — ...
        """
        claude = tmp_path / "CLAUDE.md"
        claude.write_text(
            "## 專案概覽\n\n"
            "**Multi-Tenant Dynamic Alerting 平台 (v2.6.0)** — Config-driven.\n",
            encoding="utf-8",
        )
        monkeypatch.setattr(cfv, "CLAUDE_MD", claude)
        assert cfv.read_platform_version() == "2.6.0"

    def test_missing_file(self, tmp_path, monkeypatch):
        """Missing CLAUDE.md returns None (caller decides how to error)."""
        monkeypatch.setattr(cfv, "CLAUDE_MD", tmp_path / "nonexistent.md")
        assert cfv.read_platform_version() is None

    def test_no_anchor(self, tmp_path, monkeypatch):
        """File exists but has no 專案概覽 anchor → None."""
        claude = tmp_path / "CLAUDE.md"
        claude.write_text("# Some other content\n(v9.9.9)\n", encoding="utf-8")
        monkeypatch.setattr(cfv, "CLAUDE_MD", claude)
        # Must not match the stray (v9.9.9) — anchor-less.
        assert cfv.read_platform_version() is None

    def test_a_bare_version_near_the_heading_is_not_the_platform_version(
            self, tmp_path, monkeypatch):
        """A stray version-shaped token under the anchor must not be read.

        The reader requires a precise phrase, so distance to the heading is
        irrelevant — which is the point: the previous implementation scanned
        six lines past the anchor and would have taken this one.
        """
        claude = tmp_path / "CLAUDE.md"
        claude.write_text(
            "## 專案概覽\n"
            + ("\n" * 10)
            + "(v9.9.9)\n",
            encoding="utf-8",
        )
        monkeypatch.setattr(cfv, "CLAUDE_MD", claude)
        assert cfv.read_platform_version() is None


# ============================================================
# Unit Tests — format_text_report / json_document
# ============================================================

class TestReportFormatting:
    """Tests for report formatting."""

    def test_text_report_no_drift(self):
        """無漂移的文字報告"""
        text = cfv.format_text_report([], "2.0.0", 10, 8)
        assert "✅" in text
        assert "8 frontmatter versions match" in text

    def test_text_report_with_drift(self):
        """有漂移的文字報告"""
        items = [cfv.DriftItem(
            file="docs/old.md", line=3,
            current_version="1.0.0", expected_version="2.0.0",
            severity="error",
        )]
        text = cfv.format_text_report(items, "2.0.0", 10, 8)
        assert "❌" in text
        assert "1 error" in text

    def test_json_report_structure(self):
        """JSON 報告結構"""
        items = [cfv.DriftItem(
            file="docs/old.md", line=3,
            current_version="1.0.0", expected_version="2.0.0",
        )]
        data = cfv.json_document(items, "2.0.0", 10, 8)
        assert data["expected_version"] == "2.0.0"
        assert data["total_scanned"] == 10
        assert len(data["items"]) == 1
        assert data["summary"]["errors"] == 1


# ============================================================
# CLI Tests
# ============================================================

class TestCLI:
    """Tests for CLI entry point."""

    def test_cli_json_output(self, tmp_path, monkeypatch):
        """--json 輸出 JSON 格式"""
        docs = tmp_path / "docs"
        docs.mkdir()
        (docs / "test.md").write_text(
            "---\ntitle: Test\nversion: v2.0.0\n---\n", encoding="utf-8")
        monkeypatch.setattr(cfv, "DOCS_DIR", docs)
        monkeypatch.setattr(cfv, "REPO_ROOT", tmp_path)
        # Create CLAUDE.md for platform version
        claude = tmp_path / "CLAUDE.md"
        claude.write_text("## 專案概覽 (v2.0.0)\n", encoding="utf-8")
        monkeypatch.setattr(cfv, "CLAUDE_MD", claude)

        assert emit_result(cfv.main(["--json"])) == 0  # Should not exit

    def test_cli_fix_that_cannot_write_a_doc_is_exit_2(self, tmp_path, monkeypatch, capsys):
        """#1641／#3107：--fix 寫不進文件是 rc 2 加一行 ERROR，不是 traceback。"""
        import _lib_io
        import _lib_output
        docs = tmp_path / "docs"
        docs.mkdir()
        doc = docs / "old.md"
        doc.write_text("---\nversion: v1.0.0\n---\n", encoding="utf-8")
        monkeypatch.setattr(cfv, "DOCS_DIR", docs)
        monkeypatch.setattr(cfv, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(cfv, "read_platform_version", lambda: "2.0.0")

        def refused(path, content, **kw):
            raise _lib_io.OutputWriteError(path, OSError(13, "Permission denied"))

        # #4250: `fix_drift` writes through `write_repo_artifacts`, which
        # calls `_lib_output.write_repo_artifact` for each file.
        monkeypatch.setattr(_lib_output, "write_repo_artifact", refused)
        with pytest.raises(SystemExit) as exc_info:
            cfv.main(["--fix"])
        assert exc_info.value.code == EXIT_CALLER_ERROR
        captured = capsys.readouterr()
        lines = captured.err.splitlines()
        assert len(lines) == 1 and lines[0].startswith(f"ERROR: cannot write {doc}"), captured.err
        assert doc.read_text(encoding="utf-8") == "---\nversion: v1.0.0\n---\n"

    def test_cli_ci_exit_on_error(self, tmp_path, monkeypatch):
        """--ci 有 error 時 exit 1"""
        docs = tmp_path / "docs"
        docs.mkdir()
        (docs / "old.md").write_text(
            "---\nversion: v1.0.0\n---\n", encoding="utf-8")
        monkeypatch.setattr(cfv, "DOCS_DIR", docs)
        monkeypatch.setattr(cfv, "REPO_ROOT", tmp_path)
        claude = tmp_path / "CLAUDE.md"
        claude.write_text("## 專案概覽 (v2.0.0)\n", encoding="utf-8")
        monkeypatch.setattr(cfv, "CLAUDE_MD", claude)

        with pytest.raises(SystemExit) as exc_info:
            cfv.main(["--ci"])
        assert exc_info.value.code == 1

    def test_cli_ci_pass(self, tmp_path, monkeypatch):
        """--ci 全部通過時正常結束"""
        docs = tmp_path / "docs"
        docs.mkdir()
        (docs / "ok.md").write_text(
            "---\nversion: v2.0.0\n---\n", encoding="utf-8")
        monkeypatch.setattr(cfv, "DOCS_DIR", docs)
        monkeypatch.setattr(cfv, "REPO_ROOT", tmp_path)
        claude = tmp_path / "CLAUDE.md"
        claude.write_text("## 專案概覽 (v2.0.0)\n", encoding="utf-8")
        monkeypatch.setattr(cfv, "CLAUDE_MD", claude)

        cfv.main(["--ci"])  # Should not raise

    def test_cli_missing_claude_md(self, tmp_path, monkeypatch):
        """CLAUDE.md 不存在 → caller-error (exit 2, #452)"""
        monkeypatch.setattr(cfv, "CLAUDE_MD", tmp_path / "nonexistent.md")
        with pytest.raises(SystemExit) as exc_info:
            cfv.main([])
        assert exc_info.value.code == EXIT_CALLER_ERROR

    def test_cli_fix(self, tmp_path, monkeypatch):
        """--fix 修復漂移"""
        docs = tmp_path / "docs"
        docs.mkdir()
        doc = docs / "old.md"
        doc.write_text("---\ntitle: Test\nversion: v1.0.0\n---\n",
                        encoding="utf-8")
        monkeypatch.setattr(cfv, "DOCS_DIR", docs)
        monkeypatch.setattr(cfv, "REPO_ROOT", tmp_path)
        claude = tmp_path / "CLAUDE.md"
        claude.write_text("## 專案概覽 (v2.0.0)\n", encoding="utf-8")
        monkeypatch.setattr(cfv, "CLAUDE_MD", claude)

        cfv.main(["--fix"])
        content = doc.read_text(encoding="utf-8")
        assert "version: v2.0.0" in content


# ============================================================
# #1790 — hidden is judged below docs/, and an empty scan is refused
# ============================================================


def _claude_md(root, version="2.0.0"):
    claude = root / "CLAUDE.md"
    claude.write_text(f"## 專案概覽 (v{version})\n", encoding="utf-8")
    return claude


def _point(monkeypatch, root, docs):
    monkeypatch.setattr(cfv, "REPO_ROOT", root)
    monkeypatch.setattr(cfv, "DOCS_DIR", docs)
    monkeypatch.setattr(cfv, "CLAUDE_MD", _claude_md(root))


class TestHiddenIsJudgedBelowDocsDir:
    """#1790: ``.claude/worktrees/<name>/docs/…`` must be scanned.

    The old predicate looked at every component of the *absolute* path, so a
    dot-directory anywhere above the checkout hid the whole docs tree. The
    positive case here builds exactly that ancestor shape; the negative case
    pins that hidden entries *inside* docs/ are still skipped, so the fix is
    not "stop skipping hidden things".
    """

    def test_a_dot_ancestor_of_docs_dir_does_not_hide_the_tree(self, tmp_path):
        docs = tmp_path / ".claude" / "worktrees" / "x" / "docs"
        (docs / "sub").mkdir(parents=True)
        (docs / "page.md").write_text("---\nversion: v1.0.0\n---\n",
                                      encoding="utf-8")
        (docs / "sub" / "deep.md").write_text("# plain\n", encoding="utf-8")
        results = cfv.scan_docs(docs)
        assert sorted(r.file_path.name for r in results) == ["deep.md", "page.md"]

    def test_hidden_entries_inside_docs_dir_are_still_skipped(self, tmp_path):
        docs = tmp_path / ".claude" / "worktrees" / "x" / "docs"
        (docs / ".hidden").mkdir(parents=True)
        (docs / "sub" / ".git").mkdir(parents=True)
        (docs / ".hidden" / "a.md").write_text("---\nversion: v1.0.0\n---\n",
                                               encoding="utf-8")
        (docs / "sub" / ".git" / "b.md").write_text("---\nversion: v1.0.0\n---\n",
                                                    encoding="utf-8")
        (docs / ".dotfile.md").write_text("---\nversion: v1.0.0\n---\n",
                                          encoding="utf-8")
        (docs / "sub" / "ok.md").write_text("---\nversion: v1.0.0\n---\n",
                                            encoding="utf-8")
        results = cfv.scan_docs(docs)
        assert [r.file_path.name for r in results] == ["ok.md"]


class TestCLIUnderADotDirectoryAndOnAnEmptyTree:
    """#1790 end-to-end: drift under a dot ancestor is seen; 0 files is rc 2."""

    def test_ci_sees_drift_in_a_checkout_under_a_dot_directory(
            self, tmp_path, monkeypatch):
        """Before the fix this exited 0 with "All 0 frontmatter versions match"."""
        root = tmp_path / ".claude" / "worktrees" / "x"
        docs = root / "docs"
        docs.mkdir(parents=True)
        (docs / "old.md").write_text("---\nversion: v1.0.0\n---\n",
                                     encoding="utf-8")
        _point(monkeypatch, root, docs)
        with pytest.raises(SystemExit) as exc_info:
            cfv.main(["--ci"])
        assert exc_info.value.code == 1

    def _no_markdown(self, tmp_path, monkeypatch):
        docs = tmp_path / "docs"
        (docs / "images").mkdir(parents=True)
        (docs / "images" / "logo.png").write_bytes(b"\x89PNG")
        _point(monkeypatch, tmp_path, docs)

    def test_a_docs_tree_with_no_markdown_is_a_caller_error(
            self, tmp_path, monkeypatch, capsys):
        """Red if the floor is removed, or if the reason stops reaching stdout
        (validate_all quotes only the last meaningful stdout line)."""
        self._no_markdown(tmp_path, monkeypatch)
        with pytest.raises(SystemExit) as exc_info:
            cfv.main(["--ci"])
        assert exc_info.value.code == EXIT_CALLER_ERROR
        captured = capsys.readouterr()
        assert "no markdown files found" in captured.err
        assert "no markdown files found" in captured.out.strip().splitlines()[-1]

    def test_json_mode_refuses_with_one_json_document(
            self, tmp_path, monkeypatch, capsys):
        """#3617: under --json a caller error leaves stdout empty, the reason
        on stderr (it used to be one `caller_error` JSON document). Red if the
        refusal prints prose (or a document) to stdout."""
        self._no_markdown(tmp_path, monkeypatch)
        with pytest.raises(SystemExit) as exc_info:
            emit_result(cfv.main(["--json"]))
        assert exc_info.value.code == EXIT_CALLER_ERROR
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "no markdown files found" in captured.err

    def test_markdown_that_is_all_hidden_says_so(self, tmp_path, monkeypatch, capsys):
        """Blind-review F2: "no markdown files found" would be false here."""
        docs = tmp_path / "docs"
        (docs / ".archive").mkdir(parents=True)
        (docs / ".archive" / "x.md").write_text("---\nversion: v1.0.0\n---\n",
                                                 encoding="utf-8")
        _point(monkeypatch, tmp_path, docs)
        with pytest.raises(SystemExit) as exc_info:
            cfv.main(["--ci"])
        assert exc_info.value.code == EXIT_CALLER_ERROR
        err = capsys.readouterr().err
        assert "all 1 markdown file(s) hidden" in err
        assert "no markdown files found" not in err

    @pytest.mark.parametrize("shape", ["missing", "file"])
    def test_a_docs_path_that_is_not_a_directory_is_named_as_such(
            self, tmp_path, monkeypatch, capsys, shape):
        """Blind-review round 2: "no markdown files found" would send the
        operator to the wrong fix when docs/ is absent or is a plain file."""
        docs = tmp_path / "docs"
        if shape == "file":
            docs.write_text("not a dir\n", encoding="utf-8")
        _point(monkeypatch, tmp_path, docs)
        with pytest.raises(SystemExit) as exc_info:
            cfv.main(["--ci"])
        assert exc_info.value.code == EXIT_CALLER_ERROR
        err = capsys.readouterr().err
        assert "not a directory" in err
        assert "no markdown files found" not in err

    # `os.geteuid` does not exist on Windows; evaluated at class-body time it
    # turned every host `pytest tests/` into a collection error (no test in
    # the tree ran, not just this one). The premise of the skip is "this
    # platform/user does not enforce mode bits" — true for root on POSIX and
    # for Windows as a whole (`chmod(0)` there leaves the directory readable),
    # so both cases skip for the same reason.
    @pytest.mark.skipif(
        sys.platform == "win32" or os.geteuid() == 0,
        reason="mode bits are not enforced here (root / Windows)")
    def test_an_unreadable_docs_dir_is_named_as_such(
            self, tmp_path, monkeypatch, capsys):
        docs = tmp_path / "docs"
        docs.mkdir()
        (docs / "a.md").write_text("---\nversion: v1.0.0\n---\n", encoding="utf-8")
        docs.chmod(0)
        try:
            _point(monkeypatch, tmp_path, docs)
            with pytest.raises(SystemExit) as exc_info:
                cfv.main(["--ci"])
        finally:
            docs.chmod(0o700)
        assert exc_info.value.code == EXIT_CALLER_ERROR
        assert "not readable" in capsys.readouterr().err

    def test_the_report_says_how_many_were_skipped_as_hidden(
            self, tmp_path, monkeypatch, capsys):
        """The independent witness (every *.md, hidden or not) is printed on
        every run, so a scan that shrank without reaching zero is visible."""
        docs = tmp_path / "docs"
        (docs / ".staging").mkdir(parents=True)
        (docs / "a.md").write_text("---\nversion: v2.0.0\n---\n", encoding="utf-8")
        (docs / "b.md").write_text("---\nversion: v2.0.0\n---\n", encoding="utf-8")
        (docs / ".staging" / "c.md").write_text("---\nversion: v1.0.0\n---\n",
                                                 encoding="utf-8")
        _point(monkeypatch, tmp_path, docs)
        cfv.main(["--ci"])
        assert "Scanned: 2 of 3 markdown file(s) (1 hidden)" in capsys.readouterr().out

    def test_files_without_any_frontmatter_do_not_print_the_green_line(
            self, tmp_path, monkeypatch, capsys):
        """Blind-review F5: "✅ All 0 … match" must not be reachable at all."""
        docs = tmp_path / "docs"
        docs.mkdir()
        (docs / "a.md").write_text("# a\n", encoding="utf-8")
        (docs / "b.md").write_text("# b\n", encoding="utf-8")
        _point(monkeypatch, tmp_path, docs)
        cfv.main(["--ci"])  # rc 0 by design: frontmatter is per-file optional
        out = capsys.readouterr().out
        assert "0 of 2 files carry frontmatter" in out
        assert "✅" not in out
