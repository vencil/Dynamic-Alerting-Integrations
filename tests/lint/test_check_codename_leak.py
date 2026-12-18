"""Tests for check_codename_leak.py — diff-aware refactor (lint-policy.md compliance).

Pinned contracts
----------------
1. **Pattern detection** (negative regex):
   - "Phase .a/.b/.c" lowercase dot-prefixed → flagged
   - "Phase A/B/C" plain (no dot) → NOT flagged (legitimate user-facing playbook structure)
   - "Track [A-E]" → flagged
   - "TD-NN" / "S#NN" / "HA-NN" / "REG-NN" / "PR-N" / "Wave N" / "[A-E]-NNN" → flagged

2. **False-positive escape** (ALLOW_LINE_SUBSTRINGS):
   - Lines containing SHA-256 / RFC-XXX / ISO-XXXX / CVE-XXXX → entire line skipped

3. **Code-comment skip**:
   - Python `#` line / shell `#` line / Go|JS|TS `//` line → skipped (not user-visible)
   - Markdown HTML comments NOT skipped (visible in raw .md view)

4. **Diff parsing** (_parse_unified_zero_diff in _lint_helpers):
   - `@@ -X,Y +A,B @@` headers parse correctly
   - Only `+` lines returned with correct line numbers
   - `-` lines do NOT advance counter; `+` lines do

5. **Exemptions** (lint-exemptions.toml, #4887): an entry excuses its
   finding through main(); one that excuses nothing in a file read whole
   fails; the PR body no longer waives anything.

These tests exercise the lint's individual stages without invoking subprocess
git commands (covered in integration tests when CI runs the full lint).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

_TOOLS_DIR = os.path.join(
    os.path.dirname(__file__), "..", "..", "scripts", "tools", "lint"
)
sys.path.insert(0, _TOOLS_DIR)

import check_codename_leak as ccl  # noqa: E402
import _lint_exemptions  # noqa: E402
from _lint_helpers import _parse_unified_zero_diff  # noqa: E402


# ---------------------------------------------------------------------------
# Pattern detection
# ---------------------------------------------------------------------------
class TestPatternDetection:
    @pytest.mark.parametrize(
        "line,expected_label_substr",
        [
            ("Some text mentioning Phase .a feature", "Phase .a/.b/.c letter"),
            ("Working in Phase .b track", "Phase .a/.b/.c letter"),
            ("Plan involves Phase .c work", "Phase .a/.b/.c letter"),
            ("Track A items only", "Track A/B/C letter"),
            ("See Wave 3 backlog", "Wave N"),
            ("Issue TD-030 follow-up", "TD-NNN ticket"),
            ("S#74 closure", "S#NN sprint id"),
            ("HA-11 hardening", "HA-NN sprint id"),
            ("Done in PR-2d", "PR-N internal id"),
            ("Item C-12 done", "Letter-prefix planning id"),
            ("Item B-4 status", "Letter-prefix planning id"),
            # v2.8.0 #462: extended patterns
            ("Tracking via DEC-B decision", "DEC-X decision tag"),
            ("Tracked under DEC-F resolution", "DEC-X decision tag"),
            ("Baseline taken on v2.7.0-final", "version -final/-rc/-preview suffix"),
            ("Cut from v2.8.0-rc1 build", "version -final/-rc/-preview suffix"),
            ("Pre-release v3.0.0-alpha noted", "version -final/-rc/-preview suffix"),
            # v2.0.0-preview series existed in this repo; both bare and
            # dotted suffix variants must flag (regex stops at the word
            # boundary after "preview", which is sufficient for line-level
            # leak detection).
            ("Baseline tagged at v2.0.0-preview.4", "version -final/-rc/-preview suffix"),
            ("Try v3.0.0-preview2 candidate", "version -final/-rc/-preview suffix"),
            # B-1 Phase 2 case: B-1 alone is enough to catch the leak.
            ("v2.8.0 B-1 Phase 2 landed", "Letter-prefix planning id"),
        ],
    )
    def test_codename_patterns_flagged(self, line, expected_label_substr):
        hits = ccl.scan_line(line)
        assert hits, f"expected match for: {line!r}"
        assert any(expected_label_substr in label for label, _ in hits)

    @pytest.mark.parametrize(
        "line",
        [
            # User-facing playbook style — must NOT flag
            "Phase A: Triage",
            "Phase B: Convert + Shadow",
            "Phase C: Cutover",
            # Plain text, no codename signature
            "This is normal text without internal markers.",
            "Use the v2.8.0 release notes for details.",
            # Code identifier with letter-digit but not in 1-3 digit range
            "version 2-1-0 release",
            # v2.8.0 #462: plain semver without -final/-rc suffix must NOT flag
            "Released as v2.8.0 on 2026-05-12.",
            "Run tools/v2.7.0 for the prior contract.",
            # "DEC" alone (no -<letter>) must NOT flag (used in DECision prose)
            "DECoration is fine on the wall.",
            # Legit algorithm-phase prose with digit must NOT flag (we dropped
            # the Phase N digit pattern due to high FP rate on these uses).
            "Phase 1: Mtime Guard — Quick Filtering",
            "Journey Phase 0-2 (onboarding=2, operate=1, explore=0)",
            "Phase 2: Per-File Hash Diff",
        ],
    )
    def test_clean_lines_not_flagged(self, line):
        hits = ccl.scan_line(line)
        assert hits == [], f"unexpected match in: {line!r}"


class TestAllowlistEscape:
    @pytest.mark.parametrize(
        "line",
        [
            "computed via SHA-256 hash",
            "described in RFC-7234",
            "compliant with ISO-8601 timestamps",
            "tracking CVE-2024-12345",
            "GHSA-abcd-1234 advisory",
            "encoded UTF-8 / UTF-16 strings",
            "uses HTTP/2 multiplexing",
        ],
    )
    def test_known_technical_acronyms_skip_line(self, line):
        # Even if the line contains a codename-pattern hit, ALLOW_LINE_SUBSTRINGS
        # should suppress the entire line.
        assert ccl.scan_line(line) == []

    def test_allowlist_does_not_swallow_genuine_leak(self):
        # Allowlist applies per-line; another line with a real codename still flagged.
        line = "TD-030 still pending"  # no allowed substring
        assert ccl.scan_line(line) != []


class TestCodeCommentSkip:
    @pytest.mark.parametrize(
        "line,suffix,should_skip",
        [
            ("# TD-030 comment", ".py", True),
            ("    # nested # TD-030", ".py", True),
            ("// TD-030 in JS", ".js", True),
            ("// TD-030 in Go", ".go", True),
            ("# shell comment HA-11", ".sh", True),
            # Not a comment — just contains # in middle
            ("var = 'TD-030'  # noqa", ".py", False),
            # Markdown — HTML comments visible to GitHub raw viewer, NOT skipped
            ("<!-- TD-030 hidden in markdown -->", ".md", False),
            # Plain text — not a recognized comment syntax
            ("TD-030 in plain text", ".md", False),
        ],
    )
    def test_code_comment_detection(self, line, suffix, should_skip):
        assert ccl._is_code_comment(line, suffix) is should_skip


# ---------------------------------------------------------------------------
# Diff parsing (in _lint_helpers)
# ---------------------------------------------------------------------------
class TestDiffParsing:
    def test_simple_added_line(self):
        diff = (
            "diff --git a/foo.md b/foo.md\n"
            "--- a/foo.md\n"
            "+++ b/foo.md\n"
            "@@ -10,0 +11 @@\n"
            "+New line content\n"
        )
        added = _parse_unified_zero_diff(diff)
        assert added == [(11, "New line content")]

    def test_multiple_added_lines_in_one_hunk(self):
        diff = (
            "@@ -5,0 +6,3 @@\n"
            "+line a\n"
            "+line b\n"
            "+line c\n"
        )
        added = _parse_unified_zero_diff(diff)
        assert added == [(6, "line a"), (7, "line b"), (8, "line c")]

    def test_deletion_only_no_added(self):
        diff = (
            "@@ -10,2 +9,0 @@\n"
            "-removed a\n"
            "-removed b\n"
        )
        assert _parse_unified_zero_diff(diff) == []

    def test_mixed_hunks_distinct_line_numbers(self):
        diff = (
            "@@ -1,1 +1,1 @@\n"
            "-old line 1\n"
            "+new line 1\n"
            "@@ -10,0 +11 @@\n"
            "+later addition\n"
        )
        added = _parse_unified_zero_diff(diff)
        assert added == [(1, "new line 1"), (11, "later addition")]

    def test_empty_diff_returns_empty(self):
        assert _parse_unified_zero_diff("") == []


# ---------------------------------------------------------------------------
# Exemptions (lint-exemptions.toml, #4887) through main()
# ---------------------------------------------------------------------------
class TestExemptions:
    REL = "docs/x.md"
    ENTRY = ('[[exemption]]\nlint = "codename-leak"\npath = "docs/x.md"\n'
             'match = "TD-42 here"\nreason = "quoted as history"\n')

    def _drive(self, monkeypatch, *, exemptions="", hits=((1, "TD", "TD-42", "TD-42 here"),),
               argv=("--ci", "--full-scan")):
        doc = ccl.REPO_ROOT / self.REL
        monkeypatch.setattr(ccl, "iter_files", lambda paths: [doc])
        monkeypatch.setattr(ccl, "extract_visible_text", lambda paths: {})
        monkeypatch.setattr(ccl, "scan_file_full", lambda fp: list(hits))
        monkeypatch.setattr(ccl, "scan_file_diff", lambda fp, base: list(hits))
        monkeypatch.setattr(ccl, "resolve_diff_base_labeled", lambda _b: ("base", "base"))
        monkeypatch.setattr(_lint_exemptions, "load_exemptions",
                            lambda root: _lint_exemptions.parse_exemptions(exemptions))
        monkeypatch.setattr(sys, "argv", ["prog", *argv])
        return ccl.main()

    def test_a_finding_without_an_entry_fails(self, monkeypatch):
        assert self._drive(monkeypatch) == 1

    def test_an_entry_excuses_its_finding(self, monkeypatch, capsys):
        assert self._drive(monkeypatch, exemptions=self.ENTRY) == 0
        assert "EXEMPTED docs/x.md:1: 'TD-42' — quoted as history" in capsys.readouterr().out

    def test_the_pr_body_no_longer_waives(self, monkeypatch):
        monkeypatch.setenv("PR_BODY", "bypass-lint: codename-leak\nreason: legacy block\n")
        assert self._drive(monkeypatch) == 1

    def test_an_entry_that_excuses_nothing_in_a_whole_read_file_fails(self, monkeypatch, capsys):
        assert self._drive(monkeypatch, exemptions=self.ENTRY, hits=()) == 1
        assert "no longer match any finding" in capsys.readouterr().out

    def test_in_diff_mode_a_markdown_entry_is_not_judged_stale(self, monkeypatch):
        """Diff mode never read the Markdown file whole; the exactly-once rule of
        lint-exemptions-check is what keeps such an entry honest."""
        assert self._drive(monkeypatch, exemptions=self.ENTRY, hits=(), argv=("--ci",)) == 0

    def test_an_invalid_exemption_file_is_rc_2(self, monkeypatch):
        assert self._drive(monkeypatch, exemptions='[[exemption]]\nlint = "x"\n') == 2

    def test_in_diff_mode_a_help_file_entry_is_still_judged_stale(self, monkeypatch, capsys):
        """Help files (and portal files) are read whole in every mode, so an
        entry on one that excuses nothing fails even in diff mode."""
        monkeypatch.setattr(ccl, "is_help_file", lambda fp: True)
        monkeypatch.setattr(ccl, "help_lines", lambda fp: [(1, "clean help text")])
        assert self._drive(monkeypatch, exemptions=self.ENTRY, hits=(), argv=("--ci",)) == 1
        assert "no longer match any finding" in capsys.readouterr().out

    def test_an_entry_matches_the_finding_segment_not_the_file(self, monkeypatch):
        """The help file holds the entry's text on another segment: the leak on
        segment 2 is not excused by it."""
        monkeypatch.setattr(ccl, "is_help_file", lambda fp: True)
        monkeypatch.setattr(ccl, "help_lines",
                            lambda fp: [(1, "TD-42 here is fine"), (2, "but TD-43 leaks")])
        entry = self.ENTRY.replace('match = "TD-42 here"', 'match = "TD-42 here is fine"')
        assert self._drive(monkeypatch, exemptions=entry, argv=("--ci",)) == 1


# ---------------------------------------------------------------------------
# Markdown scope (#4457): every tracked .md but the excluded categories
# ---------------------------------------------------------------------------
import subprocess  # noqa: E402


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, timeout=60)


def _repo(tmp_path: Path, tracked: dict[str, str],
          untracked: dict[str, str] | None = None) -> Path:
    root = tmp_path / "repo"
    for rel, text in {**tracked, **(untracked or {})}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "--", *tracked)
    return root


class TestMarkdownScope:
    def test_every_exclusion_is_a_category_with_a_reason(self):
        for kind, pattern, reason in ccl.MARKDOWN_EXCLUDES:
            assert kind in ("dir", "segment", "name"), kind
            assert kind != "dir" or pattern.endswith("/"), pattern
            assert len(reason) >= 20, (pattern, reason)

    @pytest.mark.parametrize("rel", [
        "docs/internal/dev-rules.md", "docs/internal/a/b.en.md", "changelog.d/1-x.md",
        "CHANGELOG.md", "CHANGELOG-archive.md", "docs/CHANGELOG.md",
        ".github/PULL_REQUEST_TEMPLATE.md", ".agents/skills/x/SKILL.md",
        ".claude/skills/x/SKILL.md", ".cursor/rules/x.md", "CLAUDE.md",
        "tools/portal/CLAUDE.md", "AGENTS.md", "x/AGENTS.md", "tests/README.md",
        "tests/e2e/QUICKSTART.md", "components/x/app/third_party/y/README.md",
        "CHANGELOG.MD", "tools/portal/CLAUDE.Md", "docs/internal/a.markdown", "x/AGENTS.mkd",
    ])
    def test_excluded(self, rel):
        assert ccl.md_exclusion(rel)

    @pytest.mark.parametrize("rel", [
        "README.md", "README.en.md", "SECURITY.md", "docs/index.en.md",
        "docs/README-root.md", "tools/portal/README.md",
        "tools/portal/src/interactive/tools/_common/README.md", "helm/vector/README.md",
        "try-local/README.md", "components/recipe-preview/README.md",
        "components/x/QUICKSTART.md", "docs/internalx/a.md", "testsx/a.md",
        "third_party.md", "docs/CHANGELOG-guide/x.md", "docs/new-page.md",
        "docs/adr/UPPER.MD", "docs/getting-started/Mixed.Md", "docs/x.markdown",
        "CLAUDE-notes.md", "docs/claude.md",
    ])
    def test_scanned(self, rel):
        assert ccl.md_exclusion(rel) is None

    def test_a_new_tracked_md_is_in_scope_without_a_list_entry(self, tmp_path, monkeypatch):
        root = _repo(tmp_path, tracked={
            "README.md": "x\n", "docs/brand-new.md": "x\n", "docs/brand-new.en.md": "x\n",
            "docs/internal/a.md": "x\n", "changelog.d/1-a.md": "x\n",
            "tools/portal/README.md": "x\n", "tools/portal/CLAUDE.md": "x\n",
            "docs/CHANGELOG.md": "x\n", "docs/adr/UPPER.MD": "x\n",
            "docs/getting-started/Mixed.Md": "x\n", "docs/n.markdown": "x\n",
            "docs/n.MKDN": "x\n", "docs/n.txt": "x\n", "CLAUDE.MD": "x\n",
        }, untracked={"docs/untracked.md": "x\n"})
        monkeypatch.setattr(ccl, "REPO_ROOT", root)
        got = {p.relative_to(root).as_posix() for p in ccl.iter_files([ccl.MARKDOWN_ROOT])}
        assert got == {"README.md", "docs/brand-new.md", "docs/brand-new.en.md",
                       "tools/portal/README.md", "docs/adr/UPPER.MD",
                       "docs/getting-started/Mixed.Md", "docs/n.markdown", "docs/n.MKDN"}

    def test_the_markdown_suffixes_are_mkdocs_own(self):
        """MARKDOWN_SUFFIXES is mkdocs' list (the site's renderer decides
        what a Markdown file is), compared without case by is_markdown."""
        import mkdocs.utils
        assert set(ccl.MARKDOWN_SUFFIXES) == set(mkdocs.utils.markdown_extensions)
        for suffix in mkdocs.utils.markdown_extensions:
            assert ccl.is_markdown("a" + suffix) and ccl.is_markdown("a" + suffix.upper())
        assert not ccl.is_markdown("a.txt") and not ccl.is_markdown("a.md.txt")

    def test_a_walked_directory_does_not_bring_back_an_excluded_md(self, tmp_path, monkeypatch):
        root = _repo(tmp_path, tracked={
            "docs/integration/a.md": "x\n", "docs/integration/CLAUDE.md": "x\n",
            "docs/integration/ex.yaml": "x: 1\n", "docs/integration/AGENTS.MD": "x\n",
        })
        monkeypatch.setattr(ccl, "REPO_ROOT", root)
        got = [p.relative_to(root).as_posix()
               for p in ccl.iter_files([ccl.MARKDOWN_ROOT, "docs/integration"])]
        assert sorted(got) == ["docs/integration/a.md", "docs/integration/ex.yaml"]

    def test_the_per_file_allowlist_still_holds(self, tmp_path, monkeypatch):
        root = _repo(tmp_path, tracked={"docs/glossary.md": "x\n", "docs/a.md": "x\n"})
        monkeypatch.setattr(ccl, "REPO_ROOT", root)
        got = [p.relative_to(root).as_posix() for p in ccl.iter_files([ccl.MARKDOWN_ROOT])]
        assert got == ["docs/a.md"]

    @staticmethod
    def _main(monkeypatch, capsys, root: Path) -> tuple[int, str]:
        monkeypatch.setattr(ccl, "REPO_ROOT", root)
        monkeypatch.setattr(ccl, "DEFAULT_SCAN_PATHS", [ccl.MARKDOWN_ROOT])
        monkeypatch.setattr(sys, "argv", ["check_codename_leak.py", "--full-scan", "--ci"])
        monkeypatch.delenv("PR_BODY", raising=False)
        rc = ccl.main()
        out = capsys.readouterr()
        return rc, out.out + out.err

    def test_a_codename_in_a_new_md_fails(self, tmp_path, monkeypatch, capsys):
        root = _repo(tmp_path, tracked={"helm/new/README.md": "# chart\n\nsince Wave 3\n",
                                        "docs/internal/a.md": "Wave 3 notes\n"})
        rc, out = self._main(monkeypatch, capsys, root)
        assert rc == 1, out
        assert "helm/new/README.md:3: [Wave N] 'Wave 3'" in out, out
        assert "docs/internal/a.md" not in out, out

    @pytest.mark.parametrize("break_it", ["not-a-repo", "no-md"])
    def test_markdown_that_cannot_be_listed_is_exit_2(self, tmp_path, monkeypatch, capsys,
                                                      break_it):
        if break_it == "not-a-repo":
            root = tmp_path / "plain"
            root.mkdir()
            (root / "README.md").write_text("Wave 3\n", encoding="utf-8")
            monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
        else:
            root = _repo(tmp_path, tracked={"a.txt": "x\n"})
        rc, out = self._main(monkeypatch, capsys, root)
        assert rc == 2, out
        assert "the Markdown was not scanned" in out, out


# ---------------------------------------------------------------------------
# da-tools help text (DATOOLS_HELP_ROOT): the shipped tools, through ast
# ---------------------------------------------------------------------------
class TestDatoolsHelp:
    def test_the_shipped_tools_help_is_in_the_default_scan(self):
        assert ccl.DATOOLS_HELP_ROOT in ccl.DEFAULT_SCAN_PATHS

    @pytest.mark.parametrize("source, text", [
        ('p.add_argument("--x", help="useful for B-4 rollback")\n', "useful for B-4 rollback"),
        ('ArgumentParser(description="d", epilog="since PR-3a")\n', "since PR-3a"),
        ('ArgumentParser(usage="Wave 3")\n', "Wave 3"),
        ('_USAGE_EN = (\n    "a\\n"\n    "Track A b\\n"\n)\n', "Track A b\n"),
        ('_TEXT = {"title": {"zh": "標題", "en": "Phase .c title"}}\n', "Phase .c title"),
        ('MSG = "Wave 7"\np.add_argument("--x", help=MSG)\n', "Wave 7"),
        ('"""Doc Wave 2."""\nArgumentParser(epilog=__doc__)\n', "Doc Wave 2."),
        ('p.add_argument("--x", help=_t("中 C-12", "en C-12"))\n', "en C-12"),
        # Help passed positionally to a shared helper (add_json_arg).
        ('add_json_arg(parser, "Emit JSON (Phase .c snapshot format).")\n',
         "Emit JSON (Phase .c snapshot format)."),
        # A function-local variable later passed as help=.
        ('def main():\n    hint = "Expected hash (B-4 rollback)."\n'
         '    p.add_argument("--x", help=hint)\n', "Expected hash (B-4 rollback)."),
        # A flat {"zh": …, "en": …} table (a remedy line).
        ('_REMEDY = {"zh": "中", "en": "Wave 3: run it again."}\n', "Wave 3: run it again."),
        # Any other string a tool can print: an error message, a plain table.
        ('raise ValueError("internal PR-2 message")\n', "internal PR-2 message"),
        ('TABLE = {"a": "Wave 3"}\n', "Wave 3"),
        # A docstring read back through <obj>.__doc__.
        ('def main():\n    """Tool doc PR-3a."""\n'
         'P(description=main.__doc__)\n', "Tool doc PR-3a."),
    ])
    def test_shipped_text_is_read(self, source, text):
        assert any(text in t for _s, _e, t in ccl.shipped_text_nodes(source))

    @pytest.mark.parametrize("source", [
        '"""Module doc Wave 2 nobody prints."""\nArgumentParser(description="d")\n',
        'def f():\n    """Function doc PR-3a."""\n',
        '"""Module doc."""\ndef f():\n    """Function doc PR-3a."""\nP(epilog=__doc__)\n',
        '# comment Track A\nX = 1\n',
    ])
    def test_comments_and_unread_docstrings_are_not_read(self, source):
        texts = [t for _s, _e, t in ccl.shipped_text_nodes(source)]
        assert not any(ccl.scan_line(t) for t in texts), texts

    def test_a_hit_is_reported_at_its_line(self, tmp_path):
        f = tmp_path / "t.py"
        f.write_text('import argparse\nP = argparse.ArgumentParser(\n'
                     '    epilog="first\\nsee Wave 3")\n', encoding="utf-8")
        assert (4, "see Wave 3") in ccl.help_lines(f)

    @staticmethod
    def _main(monkeypatch, capsys, root: Path, tools: list[Path],
              argv=("--ci",)) -> tuple[int, str]:
        monkeypatch.setattr(ccl, "REPO_ROOT", root)
        monkeypatch.setattr(ccl, "DEFAULT_SCAN_PATHS", [ccl.DATOOLS_HELP_ROOT])
        monkeypatch.setattr(ccl, "datools_shipped_python", lambda: tools)
        monkeypatch.setattr(sys, "argv", ["check_codename_leak.py", *argv])
        monkeypatch.delenv("PR_BODY", raising=False)
        rc = ccl.main()
        out = capsys.readouterr()
        return rc, out.out + out.err

    def test_a_codename_in_help_fails_in_diff_mode_too(self, tmp_path, monkeypatch, capsys):
        """Help is read whole: the commit touching another line of the file
        still sees it."""
        root = _repo(tmp_path, tracked={
            "scripts/tools/ops/t.py": 'p.add_argument("--x", help="for B-4 checklist")\n',
            "scripts/tools/ops/u.py": 'p.add_argument("--x", help="Wave 3")\n'})
        tools = [root / "scripts/tools/ops/t.py"]
        monkeypatch.setattr(ccl, "resolve_diff_base_labeled", lambda _b: ("HEAD", "HEAD"))
        rc, out = self._main(monkeypatch, capsys, root, tools)
        assert rc == 1, out
        assert "scripts/tools/ops/t.py:1: [Letter-prefix planning id] 'B-4'" in out, out
        assert "u.py" not in out, out  # not shipped: not in the scope

    def test_a_comment_or_docstring_codename_passes(self, tmp_path, monkeypatch, capsys):
        root = _repo(tmp_path, tracked={"scripts/tools/ops/t.py":
            '"""Added in PR-3a."""\n# Wave 3\np.add_argument("--x", help="clean")\n'})
        rc, out = self._main(monkeypatch, capsys, root, [root / "scripts/tools/ops/t.py"],
                             argv=("--full-scan", "--ci"))
        assert rc == 0, out

    def test_a_shipped_set_that_does_not_compute_is_exit_2(self, tmp_path, monkeypatch, capsys):
        root = _repo(tmp_path, tracked={"a.txt": "x\n"})

        def broken():
            raise ccl.ScopeUnavailable("the da-tools shipped set could not be computed")
        monkeypatch.setattr(ccl, "REPO_ROOT", root)
        monkeypatch.setattr(ccl, "DEFAULT_SCAN_PATHS", [ccl.DATOOLS_HELP_ROOT])
        monkeypatch.setattr(ccl, "datools_shipped_python", broken)
        monkeypatch.setattr(sys, "argv", ["check_codename_leak.py", "--full-scan", "--ci"])
        assert ccl.main() == 2

    def test_a_tool_that_does_not_parse_is_exit_2(self, tmp_path, monkeypatch, capsys):
        root = _repo(tmp_path, tracked={"scripts/tools/ops/t.py": "def (\n"})
        rc, out = self._main(monkeypatch, capsys, root, [root / "scripts/tools/ops/t.py"],
                             argv=("--full-scan", "--ci"))
        assert rc == 2, out


class TestSymlinkedFileInDiffMode:
    """#4570 (CodeRabbit round 7): a file reached both as itself and through
    a symlink is read once — and diff mode then asked git for the LINK's
    added lines, which are the link's target string, never the lines added
    to the file it points at."""

    def test_a_line_added_to_a_symlinked_file_is_seen(self, tmp_path, monkeypatch, capsys):
        import _lint_helpers
        sys.path.insert(0, str(Path(__file__).parent.parent))
        from _platform_fs import symlink_or_skip
        root = _repo(tmp_path, tracked={"docs/x/b-target.yaml": "k: clean\n"})
        symlink_or_skip(Path("b-target.yaml"), root / "docs/x/a-link.yaml")
        _git(root, "add", "--", "docs/x/a-link.yaml")
        _git(root, "-c", "user.name=t", "-c", "user.email=t@e", "commit", "-qm", "base")
        (root / "docs/x/b-target.yaml").write_text("k: clean\nj: see Wave 3\n", encoding="utf-8")
        monkeypatch.setattr(ccl, "REPO_ROOT", root)
        monkeypatch.setattr(_lint_helpers, "REPO_ROOT", root)
        monkeypatch.setattr(ccl, "DEFAULT_SCAN_PATHS", ["docs/x"])
        monkeypatch.setattr(ccl, "resolve_diff_base_labeled", lambda _b: ("HEAD", "HEAD"))
        monkeypatch.setattr(sys, "argv", ["check_codename_leak.py", "--ci"])
        monkeypatch.delenv("PR_BODY", raising=False)
        rc = ccl.main()
        out = capsys.readouterr()
        text = out.out + out.err
        assert rc == 1, text
        assert "b-target.yaml:2:" in text, text


def test_the_exemption_scope_is_what_the_widest_scan_reads(monkeypatch):
    """#4887: an entry is in scope only for a file --scope full reads."""
    doc = ccl.REPO_ROOT / "docs" / "x.md"
    asked = []
    monkeypatch.setattr(ccl, "iter_files", lambda paths: asked.append(paths) or [doc])
    ccl._exemption_scope.cache_clear()
    try:
        assert ccl.in_exemption_scope("docs/x.md")
        assert not ccl.in_exemption_scope("docs/y.md")
        assert asked == [ccl.FULL_SCAN_PATHS]
    finally:
        ccl._exemption_scope.cache_clear()


# ---------------------------------------------------------------------------
# CODENAME_SUBJECT_FILES: a scope rule with a reason per file (#4941)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("rel", sorted(ccl.CODENAME_SUBJECT_FILES))
def test_each_codename_subject_file_is_tracked_and_has_a_reason(rel):
    """A name that matches no tracked file excludes nothing and only reads as
    if it did; an entry without a reason cannot be reviewed."""
    tracked = subprocess.run(
        ["git", "-C", str(ccl.REPO_ROOT), "ls-files", "--error-unmatch", "--", rel],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert tracked.returncode == 0, f"{rel} is not a tracked file"
    assert ccl.CODENAME_SUBJECT_FILES[rel].strip(), f"{rel} has no reason"


def test_codename_subject_files_are_left_out_of_the_scan():
    scanned = {p.relative_to(ccl.REPO_ROOT.resolve()).as_posix()
               for p in ccl.iter_files(ccl.FULL_SCAN_PATHS)}
    assert not scanned & set(ccl.CODENAME_SUBJECT_FILES)
