"""Tests for check_orphan_docs.py — .md files nothing links to (#5021).

Every case builds a real git repository: the scan set comes from
`git ls-files`, so a stubbed tree would not exercise what the lint reads.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

import check_orphan_docs as cod
from _platform_fs import symlink_or_skip

_ENTRY = """[[exemption]]
lint = "orphan-docs"
path = "docs/lonely.md"
reason = "reached from the site nav only"
"""


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, timeout=60)


def _repo(tmp_path: Path, files: dict, exemptions: str = "") -> Path:
    """A git repo holding *files* (path -> text, or ``("link", target)``),
    all tracked, plus ``lint-exemptions.toml``."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    (root / "lint-exemptions.toml").write_text(exemptions, encoding="utf-8")
    files = {"README.md": "[docs](docs/index.md)\n", "docs/index.md": "# home\n", **files}
    for rel, body in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(body, tuple):
            symlink_or_skip(body[1], path)
        else:
            path.write_text(body, encoding="utf-8")
    _git(root, "add", "-A")
    return root


def _run(root: Path, capsys=None) -> tuple:
    checker = cod.OrphanDocChecker(str(root))
    rc = checker.run()
    out = capsys.readouterr().out if capsys else ""
    return rc, out


def _main(root: Path) -> int:
    with patch.object(sys, "argv", ["check_orphan_docs.py", "--ci", "--repo-root", str(root)]):
        return cod.main()


class TestScanSet:
    def test_orphan_is_reported(self, tmp_path, capsys):
        root = _repo(tmp_path, {"docs/lonely.md": "# alone\n"})
        rc, out = _run(root, capsys)
        assert rc == cod.EXIT_VIOLATION
        assert "✗ docs/lonely.md" in out

    def test_linked_doc_is_not_an_orphan(self, tmp_path):
        root = _repo(tmp_path, {"docs/a.md": "# a\n",
                                "docs/index.md": "[a](a.md)\n"})
        assert _run(root)[0] == cod.EXIT_OK

    def test_gitignored_file_is_not_seen(self, tmp_path):
        root = _repo(tmp_path, {".gitignore": "docs/local/\n"})
        local = root / "docs" / "local" / "notes.md"
        local.parent.mkdir(parents=True)
        local.write_text("# untracked\n", encoding="utf-8")
        assert _run(root)[0] == cod.EXIT_OK

    def test_untracked_file_is_not_seen(self, tmp_path):
        root = _repo(tmp_path, {})
        (root / "docs" / "scratch.md").write_text("# new\n", encoding="utf-8")
        assert _run(root)[0] == cod.EXIT_OK



class TestAgentFiles:
    """#5041: agent files are not a product link source."""

    def test_agent_only_docs_are_not_judged(self, tmp_path):
        root = _repo(tmp_path, {"docs/internal/agents/rules.md": "# for agents\n"})
        assert _run(root)[0] == cod.EXIT_OK

    def test_a_page_only_agent_docs_link_to_is_an_orphan(self, tmp_path, capsys):
        root = _repo(tmp_path, {"docs/internal/agents/rules.md": "[p](../page.md)\n",
                                "docs/internal/page.md": "# p\n"})
        rc, out = _run(root, capsys)
        assert rc == cod.EXIT_VIOLATION
        assert "✗ docs/internal/page.md" in out

    def test_a_page_only_claude_md_links_to_is_an_orphan(self, tmp_path, capsys):
        root = _repo(tmp_path, {"CLAUDE.md": "[p](docs/page.md)\n",
                                "docs/page.md": "# p\n"})
        rc, out = _run(root, capsys)
        assert rc == cod.EXIT_VIOLATION
        assert "✗ docs/page.md" in out


class TestLinkForms:
    def test_repo_github_blob_url_counts_as_a_link(self, tmp_path):
        url = "https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/x/GUIDE.md"
        root = _repo(tmp_path, {"components/x/GUIDE.md": "# g\n",
                                "docs/index.md": f"[g]({url})\n"})
        assert _run(root)[0] == cod.EXIT_OK

    def test_repo_github_tree_url_to_a_dir_counts_for_its_readme(self, tmp_path):
        url = "https://github.com/vencil/Dynamic-Alerting-Integrations/tree/main/components/x"
        root = _repo(tmp_path, {"components/x/README.md": "# x\n",
                                "docs/index.md": f"[x]({url})\n"})
        assert _run(root)[0] == cod.EXIT_OK

    def test_other_github_urls_stay_external(self, tmp_path):
        url = "https://github.com/someone-else/repo/blob/main/docs/a.md"
        root = _repo(tmp_path, {"docs/a.md": "# a\n", "docs/index.md": f"[a]({url})\n"})
        assert _run(root)[0] == cod.EXIT_VIOLATION

    def test_relative_dir_link_counts_for_its_readme(self, tmp_path):
        root = _repo(tmp_path, {"docs/guide/README.md": "# g\n",
                                "docs/index.md": "[g](guide/)\n"})
        assert _run(root)[0] == cod.EXIT_OK

    def test_self_link_does_not_save_a_file(self, tmp_path):
        root = _repo(tmp_path, {"docs/lonely.md": "[me](lonely.md#top)\n"})
        assert _run(root)[0] == cod.EXIT_VIOLATION


class TestSnippets:
    """docs/includes/ fragments are embedded, not linked."""

    @pytest.mark.parametrize("line", ['--8<-- "docs/includes/s.md"',
                                      "--8<-- 'docs/includes/s.md'",
                                      '--8<-- "./docs/includes/s.md"',
                                      '--8<-- "docs/../docs/includes/s.md"'])
    def test_an_embedded_fragment_is_referenced(self, tmp_path, line):
        root = _repo(tmp_path, {"docs/includes/s.md": "text\n",
                                "docs/index.md": f"# h\n\n{line}\n"})
        assert _run(root)[0] == cod.EXIT_OK

    @pytest.mark.parametrize("text", [
        "about `docs/includes/s.md`",
        "see [s](includes/s.md)",                  # a link is not an embed
        ';--8<-- "docs/includes/s.md"',            # escaped
        '--8<-- "docs/includes/s.md" trailing',    # pymdownx leaves it as text
    ])
    def test_a_fragment_no_page_embeds_is_an_orphan(self, tmp_path, capsys, text):
        root = _repo(tmp_path, {"docs/includes/s.md": "text\n",
                                "docs/index.md": f"{text}\n"})
        rc, out = _run(root, capsys)
        assert rc == cod.EXIT_VIOLATION and "✗ docs/includes/s.md" in out


class TestScopeRules:
    @pytest.mark.parametrize("rel", [
        "docs/tags.md",
        "docs/internal/archive/old.md",
        "components/threshold-exporter/app/third_party/yaml.v3/README.md",
    ])
    def test_rule_excluded_class_is_never_an_orphan(self, tmp_path, rel):
        root = _repo(tmp_path, {rel: "# tool-consumed\n"})
        assert _run(root)[0] == cod.EXIT_OK
        assert not cod.in_exemption_scope(rel)

    def test_symlink_to_a_scanned_doc_is_an_alias(self, tmp_path):
        root = _repo(tmp_path, {"docs/README-root.md": ("link", "../README.md")})
        assert _run(root)[0] == cod.EXIT_OK

    def test_symlink_to_an_unscanned_file_is_judged(self, tmp_path):
        root = _repo(tmp_path, {"scripts/notes.md": "# n\n",
                                "docs/alias.md": ("link", "../scripts/notes.md")})
        assert _run(root)[0] == cod.EXIT_VIOLATION

    def test_symlink_to_an_untracked_doc_is_judged(self, tmp_path):
        """The target looks scanned (docs/, .md) but is not tracked, so the
        scan never reads it: the alias is the only copy judged, not neither."""
        root = _repo(tmp_path, {"docs/alias.md": ("link", "local.md")})
        (root / "docs" / "local.md").write_text("# local\n", encoding="utf-8")
        rc, out = _run(root, capsys=None)
        assert rc == cod.EXIT_VIOLATION

    def test_self_link_read_through_an_alias_does_not_count(self, tmp_path):
        """A page's own ToC link, read again through its symlink copy, is
        still a self-link: the page stays an orphan."""
        root = _repo(tmp_path, {"docs/lonely.md": "# Top\n[self](lonely.md#top)\n",
                                "docs/alias.md": ("link", "lonely.md")})
        assert _run(root)[0] == cod.EXIT_VIOLATION

    def test_scope_matches_the_scan_pathspec(self):
        assert cod.in_exemption_scope("docs/a.md")
        assert cod.in_exemption_scope("components/x/README.md")
        assert not cod.in_exemption_scope("README.md")       # entry point
        assert not cod.in_exemption_scope("scripts/x.md")    # not scanned
        assert not cod.in_exemption_scope("docs/a.json")


class TestExemptions:
    def test_whole_file_entry_excuses_the_orphan(self, tmp_path, capsys):
        root = _repo(tmp_path, {"docs/lonely.md": "# alone\n"}, exemptions=_ENTRY)
        rc, out = _run(root, capsys)
        assert rc == cod.EXIT_OK, out
        assert "Exempted (toml):          1" in out

    def test_entry_for_a_linked_file_is_stale(self, tmp_path, capsys):
        root = _repo(tmp_path, {"docs/lonely.md": "# alone\n",
                                "docs/index.md": "[l](lonely.md)\n"}, exemptions=_ENTRY)
        rc, out = _run(root, capsys)
        assert rc == cod.EXIT_VIOLATION
        assert "no longer match any finding" in out and "docs/lonely.md" in out

    def test_unreadable_exemption_file_is_rc2(self, tmp_path):
        root = _repo(tmp_path, {}, exemptions="[[exemption]]\nlint = 1\n")
        assert _main(root) == cod.EXIT_CALLER_ERROR

    def test_missing_exemption_file_is_rc2(self, tmp_path):
        root = _repo(tmp_path, {})
        (root / "lint-exemptions.toml").unlink()
        assert _main(root) == cod.EXIT_CALLER_ERROR


class TestCallerErrors:
    def test_non_git_dir_is_rc2(self, tmp_path):
        root = tmp_path / "plain"
        (root / "docs").mkdir(parents=True)
        (root / "docs" / "index.md").write_text("# h\n", encoding="utf-8")
        (root / "lint-exemptions.toml").write_text("", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env["GIT_CEILING_DIRECTORIES"] = str(tmp_path)
        with patch.dict(os.environ, env, clear=True):
            assert _main(root) == cod.EXIT_CALLER_ERROR

    def test_empty_scan_is_rc2(self, tmp_path):
        root = tmp_path / "repo"
        (root / "docs").mkdir(parents=True)
        _git(root, "init", "-q")
        (root / "lint-exemptions.toml").write_text("", encoding="utf-8")
        assert _main(root) == cod.EXIT_CALLER_ERROR

    def test_no_docs_dir_is_rc2(self, tmp_path):
        assert _main(tmp_path) == cod.EXIT_CALLER_ERROR

    def test_report_mode_returns_zero_on_orphans(self, tmp_path):
        root = _repo(tmp_path, {"docs/lonely.md": "# alone\n"})
        with patch.object(sys, "argv", ["check_orphan_docs.py", "--repo-root", str(root)]):
            assert cod.main() == cod.EXIT_OK


def test_shipped_tree_is_clean():
    """The repo itself: no orphan, no stale `orphan-docs` entry."""
    assert _main(Path(cod.REPO_ROOT)) == cod.EXIT_OK
