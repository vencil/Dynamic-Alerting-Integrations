"""Tests for generate_changelog.py — Conventional commit parsing and CHANGELOG generation.

Merged from previous _extra split (PR test-refactor sweep): pure parser/regex/
constant/format coverage sits alongside git_cmd / get_latest_tag /
get_commits_since / load_ignored_commits / lint_changelog / main() classes
appended below.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

import _lint_helpers as lint_helpers
from _tree import repo_files
import generate_changelog as gc
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_VIOLATION
from _workflow_steps import load_precommit
import _lib_makefile  # noqa: E402  (#5021: the Makefile and the files it includes)

# A base ref that exists nowhere and is never resolved: the autouse fixture
# hands it to `main()` so a test that does not care about base resolution
# cannot accidentally depend on the runner's refs, and so any test that DOES
# care is visible — it names its own base or restores the real resolver.
_SENTINEL_BASE = "origin/tests-choose-their-own-base"

# The resolver the MODULE imported, captured before any fixture can patch it
# over. `_hermetic_diff_base` rebinds `gc.resolve_diff_base_ref`, so reading that
# attribute inside a test says what the fixture did, not what the tool does.
_GC_RESOLVER_AT_IMPORT = gc.resolve_diff_base_ref


@pytest.fixture(autouse=True)
def _hermetic_diff_base(monkeypatch):
    """Keep base resolution out of the runner's `.git`.

    GitHub sets GITHUB_BASE_REF for EVERY job of a pull_request run, the
    Python Tests job included, and the cap resolves its base through
    `_lint_helpers.resolve_diff_base_ref()` — which probes the RUNNER's refs
    ($LINT_DIFF_BASE, else origin/$GITHUB_BASE_REF, else origin/main) and
    exits 2 when none resolves. So without this fixture every in-process
    `main()` test would answer a question about the runner's checkout depth:
    ref present → the base_label in the message changes; absent → exit 2.
    Blind review, PR-C: three tests red on every PR.

    ⛔ The patched resolver is a SENTINEL, not `HEAD`. Handing back "HEAD"
    here would reinstate exactly the fail-open default this file's
    `TestTheGrowthCapHasOneBaseResolverAndItIsFailClosed` exists to forbid,
    and every cell of that matrix would still pass — it restores the real
    resolver against a real repo."""
    monkeypatch.delenv("GITHUB_BASE_REF", raising=False)
    monkeypatch.delenv("LINT_DIFF_BASE", raising=False)
    monkeypatch.setattr(gc, "resolve_diff_base_ref",
                        lambda *a, **k: (_SENTINEL_BASE, _SENTINEL_BASE))


def _cp(returncode: int = 0, stdout: str = "", stderr: str = ""):
    """subprocess.CompletedProcess fixture for monkeypatched git_cmd tests."""
    return subprocess.CompletedProcess(
        args=[], returncode=returncode, stdout=stdout, stderr=stderr,
    )


# ---------------------------------------------------------------------------
# parse_commit
# ---------------------------------------------------------------------------
class TestParseCommit:
    """Tests for parse_commit() — conventional commit parsing."""

    def test_simple_feat(self):
        result = gc.parse_commit("feat: add shadow monitoring support")
        assert result is not None
        assert result["type"] == "feat"
        assert result["scope"] == ""
        assert result["breaking"] is False
        assert result["desc"] == "add shadow monitoring support"

    def test_scoped_fix(self):
        result = gc.parse_commit("fix(exporter): resolve HA race condition")
        assert result is not None
        assert result["type"] == "fix"
        assert result["scope"] == "exporter"
        assert result["breaking"] is False

    def test_breaking_change(self):
        result = gc.parse_commit("feat!: remove deprecated v1 API")
        assert result is not None
        assert result["breaking"] is True
        assert result["type"] == "feat"

    def test_scoped_breaking(self):
        result = gc.parse_commit("refactor(config)!: rename _severity_dedup to inhibit-based")
        assert result is not None
        assert result["type"] == "refactor"
        assert result["scope"] == "config"
        assert result["breaking"] is True

    def test_docs_type(self):
        result = gc.parse_commit("docs: update architecture-and-design.md")
        assert result is not None
        assert result["type"] == "docs"

    def test_all_valid_types(self):
        for commit_type in gc.TYPE_SECTIONS:
            result = gc.parse_commit(f"{commit_type}: test message")
            assert result is not None, f"Failed to parse type: {commit_type}"
            assert result["type"] == commit_type

    def test_invalid_no_colon(self):
        result = gc.parse_commit("just a regular commit message")
        assert result is None

    def test_invalid_uppercase_type(self):
        result = gc.parse_commit("FEAT: uppercase type not conventional")
        assert result is None

    def test_empty_string(self):
        result = gc.parse_commit("")
        assert result is None


# ---------------------------------------------------------------------------
# COMMIT_RE regex
# ---------------------------------------------------------------------------
class TestCommitRegex:
    """Tests for the COMMIT_RE regex pattern."""

    def test_captures_all_groups(self):
        m = gc.COMMIT_RE.match("feat(scope)!: description")
        assert m is not None
        assert m.group("type") == "feat"
        assert m.group("scope") == "scope"
        assert m.group("breaking") == "!"
        assert m.group("desc") == "description"

    def test_scope_with_hyphen(self):
        m = gc.COMMIT_RE.match("fix(rule-pack): fix yaml parsing")
        assert m is not None
        assert m.group("scope") == "rule-pack"

    def test_scope_with_slash(self):
        m = gc.COMMIT_RE.match("feat(ops/diagnose): add profile lookup")
        assert m is not None
        assert m.group("scope") == "ops/diagnose"


# ---------------------------------------------------------------------------
# TYPE_SECTIONS / TYPE_EMOJI
# ---------------------------------------------------------------------------
class TestConstants:
    """Validate constant dictionaries."""

    def test_type_sections_covers_all_standard_types(self):
        standard = {"feat", "fix", "perf", "refactor", "docs", "test", "build", "ci", "chore", "style", "revert"}
        assert standard.issubset(set(gc.TYPE_SECTIONS.keys()))

    def test_type_emoji_subset_of_sections(self):
        for key in gc.TYPE_EMOJI:
            assert key in gc.TYPE_SECTIONS, f"Emoji key '{key}' not in TYPE_SECTIONS"


# ---------------------------------------------------------------------------
# format_changelog
# ---------------------------------------------------------------------------
class TestFormatChangelog:
    """Tests for format_changelog() — takes grouped dict + breaking list."""

    def test_basic_formatting(self):
        grouped = {
            "feat": [{"scope": "", "desc": "add feature A"}],
            "fix": [{"scope": "exporter", "desc": "fix bug B"}],
        }
        result = gc.format_changelog(grouped, version="v2.1.0", breaking=[])
        assert "v2.1.0" in result
        assert "Features" in result
        assert "add feature A" in result
        assert "fix bug B" in result

    def test_empty_commits(self):
        result = gc.format_changelog({}, version="v2.1.0", breaking=[])
        assert "v2.1.0" in result

    def test_breaking_changes_highlighted(self):
        grouped = {"feat": [{"scope": "", "desc": "remove old API"}]}
        breaking = [{"scope": "", "desc": "remove old API"}]
        result = gc.format_changelog(grouped, version="v2.1.0", breaking=breaking)
        assert "Breaking" in result
        assert "remove old API" in result

    def test_scoped_commits_grouped(self):
        grouped = {
            "fix": [
                {"scope": "exporter", "desc": "fix race condition"},
                {"scope": "exporter", "desc": "fix reload"},
                {"scope": "", "desc": "fix typo"},
            ],
        }
        result = gc.format_changelog(grouped, version="v2.1.0", breaking=[])
        assert "exporter" in result
        assert "fix race condition" in result


# ---------------------------------------------------------------------------
# Orchestrator + git/IO + lint coverage (was test_generate_changelog_extra.py)
#
# Audit flagged 28.5% coverage. The tests below fill the remaining surface:
#   - git_cmd (subprocess wrapper, success + error)
#   - get_latest_tag (git describe with optional fallback)
#   - get_commits_since (git log + parse)
#   - load_ignored_commits (file-based ignore list)
#   - lint_changelog (full markdown lint)
#   - main() (default / --check / --lint / --output / --since)
# ---------------------------------------------------------------------------


class TestGitCmd:
    def test_success_returns_stripped_stdout(self, monkeypatch):
        monkeypatch.setattr(gc.subprocess, "run",
                            lambda *a, **kw: _cp(0, "  hello\n", ""))
        assert gc.git_cmd(["log"]) == "hello"

    def test_failure_exits_caller_error(self, monkeypatch, capsys):
        monkeypatch.setattr(gc.subprocess, "run",
                            lambda *a, **kw: _cp(128, "", "fatal: not a repo"))
        with pytest.raises(SystemExit) as exc:
            gc.git_cmd(["log"])
        assert exc.value.code == EXIT_CALLER_ERROR
        err = capsys.readouterr().err
        assert "git log failed" in err
        assert "not a repo" in err


class TestGetLatestTag:
    def test_success_returns_tag(self, monkeypatch):
        monkeypatch.setattr(gc.subprocess, "run",
                            lambda *a, **kw: _cp(0, "v2.7.0\n", ""))
        assert gc.get_latest_tag() == "v2.7.0"

    def test_no_tags_returns_none(self, monkeypatch):
        # git describe exits non-zero when no tags exist.
        monkeypatch.setattr(gc.subprocess, "run",
                            lambda *a, **kw: _cp(128, "", "no tags"))
        assert gc.get_latest_tag() is None

    def test_oserror_returns_none(self, monkeypatch):
        def boom(*a, **kw):
            raise OSError("git not found")
        monkeypatch.setattr(gc.subprocess, "run", boom)
        assert gc.get_latest_tag() is None

    def test_subprocess_error_returns_none(self, monkeypatch):
        def boom(*a, **kw):
            raise subprocess.SubprocessError("oops")
        monkeypatch.setattr(gc.subprocess, "run", boom)
        assert gc.get_latest_tag() is None


class TestGetCommitsSince:
    def test_with_since_ref(self, monkeypatch):
        log = "abcdef123456|feat: add x\n0011223344ff|fix(ci): typo"
        monkeypatch.setattr(gc, "git_cmd", lambda args: log)
        commits = gc.get_commits_since("v2.0.0")
        assert commits == [
            ("abcdef123456", "feat: add x"),
            ("0011223344ff", "fix(ci): typo"),
        ]

    def test_without_since_ref_uses_head(self, monkeypatch):
        captured = {}

        def fake_git_cmd(args):
            captured["args"] = args
            return ""
        monkeypatch.setattr(gc, "git_cmd", fake_git_cmd)
        gc.get_commits_since(None)
        # No since → log_range "HEAD".
        assert "HEAD" in captured["args"]
        assert ".." not in " ".join(captured["args"])

    def test_empty_log_returns_empty_list(self, monkeypatch):
        monkeypatch.setattr(gc, "git_cmd", lambda args: "")
        assert gc.get_commits_since("v1") == []

    def test_truncates_hash_to_12_chars(self, monkeypatch):
        long_hash = "0123456789abcdef0123456789abcdef01234567"
        monkeypatch.setattr(gc, "git_cmd", lambda args: f"{long_hash}|feat: x")
        commits = gc.get_commits_since(None)
        assert commits == [("0123456789ab", "feat: x")]

    def test_lines_without_pipe_silently_skipped(self, monkeypatch):
        # Defensive parse: garbage lines without `|` separator are dropped.
        log = "abc123|feat: ok\nno-separator-line\ndef456|fix: also-ok"
        monkeypatch.setattr(gc, "git_cmd", lambda args: log)
        commits = gc.get_commits_since(None)
        assert len(commits) == 2
        assert commits[0][1] == "feat: ok"


class TestLoadIgnoredCommits:
    def _stub_repo_root(self, monkeypatch, root: str):
        monkeypatch.setattr(gc.subprocess, "run",
                            lambda *a, **kw: _cp(0, root + "\n", ""))

    def test_no_ignore_file_returns_empty(self, monkeypatch, tmp_path):
        self._stub_repo_root(monkeypatch, str(tmp_path))
        assert gc.load_ignored_commits() == []

    def test_repo_root_lookup_fails_returns_empty(self, monkeypatch):
        monkeypatch.setattr(gc.subprocess, "run",
                            lambda *a, **kw: _cp(128, "", "not a repo"))
        assert gc.load_ignored_commits() == []

    def test_oserror_returns_empty(self, monkeypatch):
        def boom(*a, **kw):
            raise OSError("denied")
        monkeypatch.setattr(gc.subprocess, "run", boom)
        assert gc.load_ignored_commits() == []

    def test_parses_prefixes_lowercased(self, monkeypatch, tmp_path):
        ignore = tmp_path / ".changelog-lint-ignore"
        ignore.write_text(
            "# leading comment line\n"
            "\n"  # blank line
            "ABCDEF123456 trailing comment is ok\n"
            "  # indented comment\n"
            "FFFF0000\n",
            encoding="utf-8",
        )
        self._stub_repo_root(monkeypatch, str(tmp_path))
        prefixes = gc.load_ignored_commits()
        assert prefixes == ["abcdef123456", "ffff0000"]

    def test_io_error_during_read_returns_empty(self, monkeypatch, tmp_path):
        # Create directory-as-file to trigger OSError on open.
        ignore = tmp_path / ".changelog-lint-ignore"
        ignore.mkdir()  # opens as file → IsADirectoryError (subclass of OSError)
        self._stub_repo_root(monkeypatch, str(tmp_path))
        assert gc.load_ignored_commits() == []


class TestLintChangelog:
    def _make(self, tmp_path: Path, content: str) -> Path:
        f = tmp_path / "CHANGELOG.md"
        f.write_text(content, encoding="utf-8")
        return f

    def test_missing_file_reports_issue(self, tmp_path):
        ghost = tmp_path / "GHOST.md"
        issues = gc.lint_changelog(str(ghost))
        assert len(issues) == 1
        assert "not found" in issues[0]

    def test_clean_changelog_returns_no_issues(self, tmp_path):
        f = self._make(tmp_path, (
            "## [v2.8.0] — Title (2026-05-07)\n"
            "\n"
            "### ✨ Features\n"
            "- something\n"
            "\n"
            "## [v2.7.0] — Earlier (2026-04-01)\n"
            "\n"
            "### 🐛 Bug Fixes\n"
            "- fixed it\n"
        ))
        assert gc.lint_changelog(str(f)) == []

    def test_missing_date_flagged(self, tmp_path):
        f = self._make(tmp_path, (
            "## [v2.8.0] — Title\n"
            "\n"
            "### Features\n"
            "- x\n"
        ))
        issues = gc.lint_changelog(str(f))
        assert any("missing date" in i for i in issues)

    def test_no_subsection_flagged(self, tmp_path):
        f = self._make(tmp_path, (
            "## [v2.8.0] — Title (2026-05-07)\n"
            "\n"
            "Just a paragraph, no ### section.\n"
        ))
        issues = gc.lint_changelog(str(f))
        assert any("no ### subsections" in i for i in issues)

    def test_duplicate_version_flagged(self, tmp_path):
        f = self._make(tmp_path, (
            "## [v2.8.0] — First (2026-05-07)\n\n### X\n- a\n\n"
            "## [v2.8.0] — Dup (2026-05-08)\n\n### Y\n- b\n"
        ))
        issues = gc.lint_changelog(str(f))
        assert any("duplicate version" in i for i in issues)

    def test_last_version_no_subsection_caught(self, tmp_path):
        # The "current_version + has_subsection check" runs once at the
        # next version header AND once at EOF — make sure the EOF case
        # catches the trailing version.
        f = self._make(tmp_path, (
            "## [v2.8.0] — Earlier (2026-05-01)\n\n### X\n- a\n\n"
            "## [v2.9.0] — Last (2026-05-07)\n"  # no ### below
        ))
        issues = gc.lint_changelog(str(f))
        assert any("[2.9.0]" in i and "no ### subsections" in i for i in issues)


class TestLintSeesTheUnreleasedSection:
    """#1765 — the one section every PR edits used to be invisible.

    The header pattern was semver-only and every check was gated on having
    seen a version, so nothing above the first released heading was linted.
    """

    def _make(self, tmp_path: Path, content: str) -> Path:
        f = tmp_path / "CHANGELOG.md"
        f.write_text(content, encoding="utf-8")
        return f

    _RELEASED = "## [v2.9.0] — Title (2026-06-06)\n\n### Fixed\n- a\n"

    def test_unreleased_without_subsections_is_flagged(self, tmp_path):
        f = self._make(tmp_path, "## [Unreleased]\n\nJust prose.\n\n" + self._RELEASED)
        issues = gc.lint_changelog(str(f))
        assert any("[Unreleased]" in i and "no ### subsections" in i for i in issues), issues

    def test_a_second_unreleased_heading_is_flagged(self, tmp_path):
        f = self._make(tmp_path,
                       "## [Unreleased]\n\n### Fixed\n- a\n\n"
                       "## [Unreleased]\n\n### Fixed\n- b\n\n" + self._RELEASED)
        issues = gc.lint_changelog(str(f))
        assert any("duplicate version [Unreleased]" in i for i in issues), issues

    def test_unreleased_needs_no_date(self, tmp_path):
        """⛔ Demanding one would make the common case permanently red, which
        is how a gate gets switched off."""
        f = self._make(tmp_path, "## [Unreleased]\n\n### Fixed\n- a\n\n" + self._RELEASED)
        assert gc.lint_changelog(str(f)) == []

    def test_a_repeated_subsection_name_is_not_an_issue(self, tmp_path):
        """Each PR prepends its own block, so a second `### Fixed` under
        Unreleased is the convention working, not a defect."""
        f = self._make(tmp_path,
                       "## [Unreleased]\n\n### Fixed\n- a\n\n### Fixed\n- b\n\n"
                       + self._RELEASED)
        assert gc.lint_changelog(str(f)) == []

    def test_released_sections_still_need_a_date(self, tmp_path):
        """必響對照組 for the exemption above: without it, the exemption could
        be implemented as 'never check dates' and nothing would notice."""
        f = self._make(tmp_path, "## [Unreleased]\n\n### Fixed\n- a\n\n"
                                 "## [v2.9.0] — Title\n\n### Fixed\n- b\n")
        issues = gc.lint_changelog(str(f))
        assert any("missing date" in i for i in issues), issues


class TestLintCannotBeSilencedByTheFileItself:
    """Blind review found three ways the file could switch the lint off."""

    def _make(self, tmp_path: Path, content: str) -> Path:
        f = tmp_path / "CHANGELOG.md"
        f.write_text(content, encoding="utf-8")
        return f

    @pytest.mark.parametrize("heading", [
        "## [Unrelesed]",   # typo — was silently ignored
        "## [2.10.0] — T (2026-09-08)",  # missing `v`; bump_docs requires it
    ], ids=["typo", "no-v-prefix"])
    def test_an_unrecognised_heading_is_named(self, tmp_path, heading):
        """Every check is gated on having entered a section, so an
        unrecognised heading does not fail — it makes its whole section
        invisible. That is the ticket's own defect, reachable by one typo."""
        f = self._make(tmp_path, heading + "\n\n- content, no subsection\n")
        issues = gc.lint_changelog(str(f))
        assert any("not a recognised section heading" in i for i in issues), issues

    def test_u2028_cannot_forge_structure_for_the_structural_lint(self, tmp_path):
        """`splitlines()` broke on U+2028, so one source line could satisfy
        the ###-subsection check (false negative) or fake a duplicate
        heading (false positive). Both directions pinned."""
        forged_sub = self._make(tmp_path, "## [Unreleased]\n- a\u2028### Fixed\n")
        assert any("has no ### subsections" in i for i in gc.lint_changelog(str(forged_sub)))
        forged_dup = self._make(tmp_path, "## [Unreleased]\n\n### Fixed\n- a\u2028## [Unreleased]\n")
        assert gc.lint_changelog(str(forged_dup)) == []

    def test_a_double_spaced_unreleased_heading_is_named(self, tmp_path):
        """`##  [Unreleased]` (two spaces) matched neither the semver pattern
        nor the old `## [` heading pattern, so the section vanished from this
        lint AND the entry cap with no output (blind review, PR-C)."""
        f = self._make(tmp_path, "##  [Unreleased]\n\n### Fixed\n- a\n")
        issues = gc.lint_changelog(str(f))
        assert any("not a recognised section heading" in i for i in issues), issues

    def test_a_fenced_heading_is_not_real_structure(self, tmp_path):
        """An entry that DOCUMENTS changelog markup must not be read as
        markup. Both directions: no phantom duplicate from the fence…"""
        f = self._make(tmp_path,
                       "## [Unreleased]\n\n### Fixed\n- a\n\n"
                       "```markdown\n## [Unreleased]\n### Fixed\n```\n")
        assert gc.lint_changelog(str(f)) == []

    def test_a_fenced_subsection_does_not_satisfy_a_section(self, tmp_path):
        """…and no phantom satisfaction either."""
        f = self._make(tmp_path,
                       "## [v2.9.0] — T (2026-06-06)\n\n- prose only\n\n"
                       "```markdown\n### Fixed\n```\n")
        issues = gc.lint_changelog(str(f))
        assert any("no ### subsections" in i for i in issues), issues

    def test_an_empty_unreleased_placeholder_is_allowed(self, tmp_path):
        """The shape release wrap-up leaves behind after cutting Unreleased
        into `## [vX.Y.Z]`. Flagging it would make the gate red on the release
        commit itself — which is how a gate gets switched off."""
        f = self._make(tmp_path,
                       "## [Unreleased]\n\n<!-- next release goes here -->\n\n"
                       "## [v2.9.0] — T (2026-06-06)\n\n### Fixed\n- a\n")
        assert gc.lint_changelog(str(f)) == []


class TestLintCliSeparatesCallerErrorFromFinding:
    """`_lib_exitcodes`: a bad path or an unreadable file is rc 2, not rc 1.

    An uncaught traceback also exits 1, so without this a caller cannot tell
    "your changelog has one issue" from "I could not read it".
    """

    def test_a_missing_path_is_a_caller_error(self, tmp_path, cli_argv, capsys):
        cli_argv("generate_changelog.py", "--lint", str(tmp_path / "nope.md"))
        assert gc.main() == EXIT_CALLER_ERROR
        assert "not a readable file" in capsys.readouterr().err

    def test_a_directory_is_a_caller_error(self, tmp_path, cli_argv, capsys):
        cli_argv("generate_changelog.py", "--lint", str(tmp_path))
        assert gc.main() == EXIT_CALLER_ERROR
        capsys.readouterr()

    def test_an_undecodable_file_is_a_caller_error(self, tmp_path, cli_argv, capsys):
        f = tmp_path / "CHANGELOG.md"
        f.write_bytes("## [v1.0.0] — 標題 (2026-01-01)\n".encode("cp950"))
        cli_argv("generate_changelog.py", "--lint", str(f))
        assert gc.main() == EXIT_CALLER_ERROR
        assert "could not read" in capsys.readouterr().err

    def test_a_real_finding_is_still_a_violation_not_a_caller_error(
            self, tmp_path, cli_argv, capsys):
        """必響對照組: without it, "always return 2" would pass the three above."""
        f = tmp_path / "CHANGELOG.md"
        f.write_text("## [v1.0.0] — T\n\n### Fixed\n- a\n", encoding="utf-8")
        cli_argv("generate_changelog.py", "--lint", str(f))
        rc = gc.main()
        assert rc == 1, capsys.readouterr()

    def test_repeated_paths_are_not_counted_twice(self, tmp_path, cli_argv, capsys):
        f = tmp_path / "CHANGELOG.md"
        f.write_text("## [Unreleased]\n\n- content, no subsection\n", encoding="utf-8")
        cli_argv("generate_changelog.py", "--lint", str(f), str(f))
        assert gc.main() == 1
        out = capsys.readouterr().out
        assert "1 changelog format issue(s)" in out, out


class TestLintWiring:
    """⛔ The halves are tested above; this pins that they are CONNECTED.

    A file-format linter with no caller is what #1765 was about, so the
    wiring is the part that must not be silently removable.
    """

    @staticmethod
    def _lint_hooks():
        repo = Path(__file__).resolve().parents[2]
        cfg = load_precommit(repo / ".pre-commit-config.yaml")
        hooks = [h for r in cfg["repos"] for h in r.get("hooks", [])]
        return repo, [h for h in hooks
                      if "generate_changelog.py --lint" in h.get("entry", "")]

    def test_the_precommit_hook_runs_lint_on_changelog_files(self):
        """⛔ Every assertion here is on BEHAVIOUR, not on substrings.

        Blind review broke the real wiring three ways while a substring-based
        version of this test stayed green: a `files:` pattern that matches
        nothing but still contains the word CHANGELOG, `stages: [manual]`, and
        an entry that still contains `--lint` but can never fail.
        """
        repo, lint = self._lint_hooks()
        assert lint, "no pre-commit hook runs the changelog file linter"
        for h in lint:
            pattern = h.get("files", "")
            # The pattern must actually select the files, and must not be a
            # catch-all that would merely look selective.
            assert re.search(pattern, "CHANGELOG.md"), pattern
            assert re.search(pattern, "CHANGELOG-archive.md"), pattern
            assert not re.search(pattern, "docs/internal/dev-rules.md"), pattern
            # ⛔ It must receive the files it matched. `pass_filenames: false`
            # would make the `files:` pattern decorative — the hook would fire
            # for CHANGELOG-archive.md and lint CHANGELOG.md instead.
            assert h.get("pass_filenames", True) is True, h
            # A hook moved to the manual stage never runs on a commit.
            stages = h.get("stages")
            assert stages is None or any(
                s in ("pre-commit", "commit") for s in stages), h

    def test_the_configured_entry_actually_fails_on_a_broken_file(self, tmp_path):
        """Run the entry AS CONFIGURED. An entry that still reads `--lint` can
        be inert: appending `--help` makes argparse stop consuming paths and
        exit 0 before the linter is ever called."""
        repo, lint = self._lint_hooks()
        broken = tmp_path / "CHANGELOG.md"
        broken.write_text("## [Unreleased]\n\n- a bullet, but no ### heading\n",
                          encoding="utf-8")
        for h in lint:
            argv = h["entry"].split()
            if Path(argv[0]).stem in ("python3", "python", "py"):
                argv[0] = sys.executable
            r = subprocess.run(argv + [str(broken)], cwd=repo, timeout=120,
                               capture_output=True, text=True,
                               encoding="utf-8", errors="replace")
            assert r.returncode != 0, (
                f"the hook as configured accepted a broken changelog\n"
                f"entry: {h['entry']}\nstdout: {r.stdout}\nstderr: {r.stderr}")

    def test_lint_actually_reads_the_paths_it_is_given(self, tmp_path, capsys, cli_argv):
        """⛔ The other half of `pass_filenames`. A hook that hands the tool a
        path it then ignores is the same shape as this whole ticket: bound to
        a file it never opens. Two files, only the SECOND one is broken."""
        good = tmp_path / "CHANGELOG.md"
        good.write_text("## [v2.9.0] — T (2026-06-06)\n\n### Fixed\n- a\n",
                        encoding="utf-8")
        bad = tmp_path / "CHANGELOG-archive.md"
        bad.write_text("## [v1.0.0] — T (2026-03-01)\n\nno subsections here\n",
                       encoding="utf-8")
        cli_argv("generate_changelog.py", "--lint", str(good), str(bad))
        rc = gc.main()
        out = capsys.readouterr().out
        assert rc != 0, out
        assert "CHANGELOG-archive.md" in out, out

    def test_validate_all_registers_it_and_maps_changelog_to_it(self):
        repo = Path(__file__).resolve().parents[2]
        sys.path.insert(0, str(repo / "scripts" / "tools"))
        import validate_all as va
        row = [t for t in va.TOOLS if t[0] == "changelog_format"]
        assert row, "changelog_format is not registered"
        _, script, args, _ = row[0]
        assert script == "dx/generate_changelog.py"
        # ⛔ Paths are explicit. A bare `--lint` defaults to CHANGELOG.md, so
        # this row would lint that file even when selected because
        # CHANGELOG-archive.md changed.
        assert args[0] == "--lint"
        # ⛔ NOT an exact set: that would contradict the invariant below the
        # moment it fires — adding `CHANGELOG.en.md` to the targets is exactly
        # what the invariant demands, and an `==` assertion would call it a
        # regression. What actually matters is stated directly instead:
        # the default target is there, and no target is a file that does not
        # exist (a phantom target makes every run exit 2).
        assert "CHANGELOG.md" in args[1:], args
        for target in args[1:]:
            assert (repo / target).is_file(), (
                f"{target} is a lint target but does not exist; the check "
                f"would exit 2 on every run")
        # ⛔ Selected-but-not-linted is claimed coverage that does not exist:
        # `--smart` would select this check because that file changed, and the
        # check would not look at it. The selection is the changelog-format
        # hook's `files:` (validate_all._check_inputs); scoped to files that
        # EXIST, since naming a missing one as a target makes every run exit 2.
        # This fires the moment another root CHANGELOG*.md appears -- which is
        # exactly when the target list must grow.
        inputs = va._check_inputs()
        assert inputs and inputs["changelog_format"], "no hook selects it"
        # The files git shows (tests/_tree.py), as --smart and --watch see
        # them: a file git ignores is never selected.
        selected = {p.relative_to(repo).as_posix() for p in repo_files(root=repo)
                    if p.parent == repo and any(
                        f.selects(p.name) for f in inputs["changelog_format"])}
        assert {"CHANGELOG.md", "CHANGELOG-archive.md"} <= selected, selected
        for f in sorted(selected):
            assert f in args[1:], (
                f"{f} selects changelog_format but the check never lints "
                f"it; targets are {args[1:]}")

    def test_ci_actually_reaches_it(self):
        """⛔ Registered is not the same as reachable — blind review measured
        that gap on this very change.

        The `Lint` job names each hook it runs, and the automated
        `validate_all.py` caller (`make lint-docs`; docs-ci's `drift-checks`
        was a second one until #4224) passes an explicit `--only` allow-list. A hook
        or a registry row absent from those lists never executes in CI, exits
        0, and reports nothing: the defect class this ticket is about.
        """
        repo = Path(__file__).resolve().parents[2]
        # Since #5052 CI reaches it through `make lint-docs` in the Lint job
        # (the changelog-format hook is ledgered to that step, so
        # ci_lint_hooks.py no longer runs it a second time).
        import yaml  # noqa: PLC0415
        from _ci_lint_wiring import CI_WORKFLOW, LINT_JOB  # noqa: PLC0415
        from test_ci_path_filter_coverage import _logical_shell_lines  # noqa: PLC0415
        job = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))["jobs"][LINT_JOB]
        assert "continue-on-error" not in job and "if" not in job, job.keys()
        steps = [s for s in job.get("steps") or []
                 if any(ln.split() == ["make", "lint-docs"]
                        for ln in _logical_shell_lines(str(s.get("run") or "")))]
        assert steps, (f"{CI_WORKFLOW.name}::{LINT_JOB} no longer runs `make lint-docs` "
                       "as a bare line: the CHANGELOG structure check has no CI entry point")
        assert all("continue-on-error" not in s and "shell" not in s for s in steps), steps

        for rel in ("Makefile",):
            # every file make reads for the Makefile (#5021)
            text = _lib_makefile.text(repo)
            only = [ln for ln in text.splitlines() if "--only " in ln]
            assert only, f"no --only line in {rel}"
            assert any("changelog_format" in ln for ln in only), (
                f"{rel} runs validate_all with an --only list that omits "
                f"changelog_format, so the check never runs there")


class TestMain:
    def test_lint_mode_clean_returns_zero(self, monkeypatch, tmp_path, capsys, cli_argv):
        cl = tmp_path / "CHANGELOG.md"
        cl.write_text(
            "## [v2.8.0] — T (2026-05-07)\n\n### X\n- a\n",
            encoding="utf-8",
        )
        monkeypatch.chdir(tmp_path)
        cli_argv('generate_changelog.py', '--lint')
        assert gc.main() == 0
        out = capsys.readouterr().out
        assert "clean" in out.lower()

    def test_lint_mode_with_issues_returns_one(self, monkeypatch, tmp_path, capsys, cli_argv):
        cl = tmp_path / "CHANGELOG.md"
        # No subsection → lint will flag.
        cl.write_text("## [v2.8.0] — T (2026-05-07)\n\nplain text\n",
                      encoding="utf-8")
        monkeypatch.chdir(tmp_path)
        cli_argv('generate_changelog.py', '--lint')
        assert gc.main() == 1
        out = capsys.readouterr().out
        assert "format issue" in out

    def test_check_mode_all_conventional_returns_zero(self, monkeypatch, capsys, cli_argv):
        monkeypatch.setattr(gc, "get_latest_tag", lambda: None)
        monkeypatch.setattr(gc, "get_commits_since", lambda since: [
            ("abc1", "feat: a"),
            ("abc2", "fix(ci): b"),
        ])
        cli_argv('generate_changelog.py', '--check')
        assert gc.main() == 0
        err = capsys.readouterr().err
        assert "follow conventional" in err

    def test_check_mode_with_non_conventional_returns_one(self, monkeypatch, capsys, cli_argv):
        monkeypatch.setattr(gc, "get_latest_tag", lambda: "v2.7.0")
        monkeypatch.setattr(gc, "get_commits_since", lambda since: [
            ("abc1", "feat: ok"),
            ("ffff", "broken commit subject"),
        ])
        monkeypatch.setattr(gc, "load_ignored_commits", lambda: [])
        cli_argv('generate_changelog.py', '--check')
        assert gc.main() == 1
        err = capsys.readouterr().err
        assert "non-conventional" in err
        assert "broken commit subject" in err

    def test_check_mode_ignored_commit_skipped(self, monkeypatch, capsys, cli_argv):
        # Non-conventional commit but its SHA prefix is in ignore list.
        monkeypatch.setattr(gc, "get_latest_tag", lambda: None)
        monkeypatch.setattr(gc, "get_commits_since", lambda since: [
            ("abc123def456", "broken legacy subject"),
        ])
        monkeypatch.setattr(gc, "load_ignored_commits", lambda: ["abc123def456"])
        monkeypatch.setattr(gc, "stale_ignored_commits", lambda prefixes, tag: [])
        cli_argv('generate_changelog.py', '--check')
        assert gc.main() == 0
        err = capsys.readouterr().err
        assert "skipped via .changelog-lint-ignore" in err

    def test_no_commits_returns_zero(self, monkeypatch, capsys, cli_argv):
        monkeypatch.setattr(gc, "get_latest_tag", lambda: "v2.7.0")
        monkeypatch.setattr(gc, "get_commits_since", lambda since: [])
        cli_argv('generate_changelog.py')
        assert gc.main() == 0
        err = capsys.readouterr().err
        assert "No commits" in err

    def test_default_run_prints_to_stdout(self, monkeypatch, capsys, cli_argv):
        monkeypatch.setattr(gc, "get_latest_tag", lambda: "v2.7.0")
        monkeypatch.setattr(gc, "get_commits_since", lambda since: [
            ("abc1", "feat(api): add endpoint"),
        ])
        cli_argv('generate_changelog.py')
        assert gc.main() == 0
        out = capsys.readouterr().out
        assert "## [UNRELEASED]" in out
        assert "add endpoint" in out
        # Stats footer present.
        assert "<!-- Stats:" in out

    def test_output_flag_writes_file(self, monkeypatch, tmp_path, cli_argv):
        out_path = tmp_path / "draft.md"
        monkeypatch.setattr(gc, "get_latest_tag", lambda: None)
        monkeypatch.setattr(gc, "get_commits_since", lambda since: [
            ("abc1", "feat: x"),
        ])
        cli_argv("generate_changelog.py", "-o", str(out_path))
        assert gc.main() == 0
        assert out_path.exists()
        content = out_path.read_text(encoding="utf-8")
        assert "## [UNRELEASED]" in content

    def test_since_flag_overrides_latest_tag(self, monkeypatch, capsys, cli_argv):
        captured = {}

        def fake_get_commits(since_ref):
            captured["since"] = since_ref
            return []

        monkeypatch.setattr(gc, "get_commits_since", fake_get_commits)
        # get_latest_tag should NOT be called when --since is provided.
        monkeypatch.setattr(gc, "get_latest_tag",
                            lambda: pytest.fail("get_latest_tag should be skipped"))
        cli_argv('generate_changelog.py', '--since', 'v2.5.0')
        assert gc.main() == 0
        assert captured["since"] == "v2.5.0"


# ── Entry cap: new [Unreleased] entries only (agent 指引改善計畫 PR-C) ──


def _entry(head: str, chars: int) -> str:
    """A top-level entry padded to exactly ``chars`` characters."""
    body = f"- **{head}**: "
    return body + "x" * (chars - len(body))


def _unreleased(*entries: str) -> str:
    return "## [Unreleased]\n\n### Changed\n" + "\n".join(entries) + "\n"


class TestSectionGrowthCap:
    """The cap is on how much [Unreleased] GROWS over the base, per new
    entry. There is no entry matching: five review rounds showed every
    "which entry is new" exemption was a splitter. Growth of the whole block
    has none, so nothing hides from it."""

    @staticmethod
    def _growth(head: str, base: str) -> int:
        return gc._section_size(head, "Unreleased")[0] - gc._section_size(base, "Unreleased")[0]

    def test_new_oversize_entry_is_flagged_and_the_split_is_clean(self):
        base = _unreleased(_entry("old", 200))
        big = _unreleased(_entry("old", 200), _entry("new", 1500))
        issues = gc.lint_entry_caps(big, base)
        assert len(issues) == 1 and "with 1 new entry" in issues[0] and "allowed 1000" in issues[0], issues
        assert f"grew by {self._growth(big, base)} chars" in issues[0]
        split = _unreleased(_entry("old", 200), _entry("new-a", 700), _entry("new-b", 700))
        assert gc.lint_entry_caps(split, base) == []

    def test_boundary_is_exactly_the_cap_per_new_entry(self):
        base = _unreleased(_entry("old", 200))
        at = _unreleased(_entry("old", 200), _entry("n", 999))       # entry + its newline = 1000
        assert self._growth(at, base) == 1000 and gc.lint_entry_caps(at, base) == []
        over = _unreleased(_entry("old", 200), _entry("n", 1000))
        assert self._growth(over, base) == 1001 and len(gc.lint_entry_caps(over, base)) == 1

    def test_existing_oversize_entries_are_not_retroactive(self):
        text = _unreleased(_entry("legacy", 3000), _entry("legacy-2", 5000))
        assert gc.lint_entry_caps(text, text) == []

    def test_a_legacy_entry_may_be_corrected_but_not_fattened(self):
        legacy = _entry("legacy", 3000)
        base = _unreleased(legacy)
        corrected = legacy.replace("- **legacy**:", "- **legacy (typo fixed)**:", 1) + "\n  - one more sub-bullet"
        assert gc.lint_entry_caps(_unreleased(corrected), base) == []
        fattened = _unreleased(legacy + "\n  - " + "f" * 1200)
        issues = gc.lint_entry_caps(fattened, base)
        assert len(issues) == 1 and "with 0 new entries" in issues[0], issues

    def test_growth_in_a_legacy_entry_is_not_hidden_behind_a_new_one(self):
        """One new 700-char entry plus 900 chars of fattening: growth 1,600
        against one new entry — the fattening does not ride along."""
        legacy = _entry("legacy", 300)
        base = _unreleased(legacy)
        text = _unreleased(legacy + "\n  - " + "f" * 895, _entry("new", 700))
        issues = gc.lint_entry_caps(text, base)
        assert len(issues) == 1 and "with 1 new entry" in issues[0], issues

    def test_no_base_means_everything_is_new(self):
        assert gc.lint_entry_caps(_unreleased(_entry("a", 700), _entry("b", 700)), None) == []
        assert len(gc.lint_entry_caps(_unreleased(_entry("a", 1500)), None)) == 1

    def test_sub_bullets_and_evidence_count_toward_growth(self):
        base = _unreleased(_entry("old", 200))
        text = _unreleased(_entry("old", 200), "- **n**: x\n  - " + "y" * 1200)
        assert len(gc.lint_entry_caps(text, base)) == 1

    def test_text_outside_any_entry_still_counts(self):
        """The reason there is no gap rule: out-dented text, an indented
        bullet before any entry, a long heading — all are section characters."""
        base = _unreleased(_entry("old", 200))
        for shape in ("\n⇒ " + "z" * 1200, "\n### Fixed — " + "z" * 1200):
            text = "## [Unreleased]\n\n### Changed\n" + _entry("old", 200) + shape + "\n"
            assert len(gc.lint_entry_caps(text, base)) == 1, shape[:20]
        before_any_entry = "## [Unreleased]\n\n### Changed\n  - " + "z" * 1200 + "\n" + _entry("old", 200) + "\n"
        assert len(gc.lint_entry_caps(before_any_entry, base)) == 1

    def test_bullets_inside_a_column0_fence_are_not_new_entries(self):
        """The per-new-entry allowance cannot be inflated by fenced `- ` lines
        (iter_entries reads a column-0 fence as code)."""
        base = _unreleased(_entry("old", 200))
        fenced = "```\n" + "\n".join("- b" + str(i) for i in range(10)) + "\n```"
        text = _unreleased(_entry("old", 200), _entry("n", 1500), fenced)
        issues = gc.lint_entry_caps(text, base)
        assert len(issues) == 1 and "with 1 new entry" in issues[0], issues

    def test_text_on_the_heading_line_counts(self):
        base = _unreleased(_entry("old", 200))
        text = "## [Unreleased] " + "y" * 1200 + "\n\n### Changed\n" + _entry("old", 200) + "\n"
        assert len(gc.lint_entry_caps(text, base)) == 1

    def test_a_fenced_h2_line_does_not_end_the_section(self):
        """`section_lines` used to stop at any `## ` line, fenced or not, so a
        fenced changelog example ended the section and everything below it
        was invisible to the cap — and to the metrics — with no output."""
        base = _unreleased(_entry("old", 200))
        for fence in ("```md", "~~~"):
            closer = fence[:3]
            text = ("## [Unreleased]\n\n### Changed\n" + _entry("old", 200) + "\n" + fence +
                    "\n## [v0.0.0] (2020-01-01)\n" + closer + "\n" + _entry("hidden", 4000) + "\n")
            issues = gc.lint_entry_caps(text, base)
            assert len(issues) == 1 and "with 1 new entry" in issues[0], (fence, issues)

    def test_u2028_is_not_a_line_break(self):
        """`str.splitlines()` breaks on U+2028, which let one source line forge
        a `## [vX]` heading and end the section."""
        base = _unreleased(_entry("old", 200))
        forged = "- new\u2028## [v0.0.0] (2020-01-01)\u2028### Fixed\u2028" + _entry("hidden", 4000)
        text = _unreleased(_entry("old", 200), forged)
        assert len(gc.lint_entry_caps(text, base)) == 1

    def test_an_unclosed_fence_above_the_heading_does_not_hide_the_section(self):
        """Round 2 of the reset budget: fence tracking while LOOKING for the
        heading let one unclosed ``` above `## [Unreleased]` hide the section,
        and the cap exited clean. The heading is found regardless of fences."""
        base = _unreleased(_entry("old", 200))
        text = "```\n" + _unreleased(_entry("old", 200), _entry("new", 9000))
        issues = gc.lint_entry_caps(text, base)
        assert len(issues) == 1 and "with 1 new entry" in issues[0], issues

    def test_an_unclosed_fence_inside_the_section_runs_to_end_of_file_loudly(self):
        """Documented, not hidden: the section then swallows the released
        history below it and the cap goes RED, which is visible."""
        base = _unreleased(_entry("old", 200)) + "\n## [v1.0.0] (2026-01-01)\n\n### Fixed\n" + _entry("released", 3000) + "\n"
        text = _unreleased(_entry("old", 200), "```") + "\n## [v1.0.0] (2026-01-01)\n\n### Fixed\n" + _entry("released", 3000) + "\n"
        assert len(gc.lint_entry_caps(text, base)) == 1

    def test_a_base_without_the_section_is_not_zero(self):
        """A one-character heading fix (`Unrelesed` → `Unreleased`) reported
        'grew by 4577 chars with 3 new entries'. Base has the file but not
        the section: nothing to compare, so nothing to report (main() prints
        the notice)."""
        entries = [_entry(f"e{i}", 1500) for i in range(3)]
        base = _unreleased(*entries).replace("## [Unreleased]", "## [Unrelesed]", 1)
        assert gc.lint_entry_caps(_unreleased(*entries), base) == []

    def test_main_really_compares_against_the_base_it_resolved(self, tmp_path, monkeypatch, capsys):
        """Wiring test: `_git_show` and `lint_entry_caps` each have unit
        tests; this pins that main() hands the committed base to the cap.
        Judged against nothing (None), the legacy 3,000-char entry would be
        growth and the run would be red."""
        repo = tmp_path / "r"
        repo.mkdir()
        run = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True, timeout=60)
        run("init", "-q")
        run("config", "user.email", "t@t")
        run("config", "user.name", "t")
        f = repo / "history.md"
        legacy = _entry("legacy", 3000)
        f.write_text(_unreleased(legacy), encoding="utf-8")
        run("add", "history.md")
        run("commit", "-q", "-m", "c")
        f.write_text(_unreleased(legacy + "\n  - ten more"), encoding="utf-8")
        monkeypatch.chdir(repo)
        monkeypatch.setattr(sys, "argv", ["gc", "--base", "HEAD", "--lint", "history.md"])
        assert gc.main() == 0, capsys.readouterr().out
        # control: the same working file against an empty base section is red
        f2 = repo / "history.md"
        run("rm", "-q", "--cached", "history.md")
        (repo / "history.md").write_text("## [Unreleased]\n\n### Changed\n", encoding="utf-8")
        run("add", "history.md")
        run("commit", "-q", "-m", "empty")
        f2.write_text(_unreleased(legacy + "\n  - ten more"), encoding="utf-8")
        assert gc.main() == 1
        assert "grew by" in capsys.readouterr().out

    def test_deleting_old_text_credits_new_text_by_design(self):
        """Stated boundary: the section did not grow, and the deletion is in
        the diff for the reviewer."""
        base = _unreleased(_entry("legacy", 3000))
        assert gc.lint_entry_caps(_unreleased(_entry("brand-new", 2500)), base) == []

    def test_other_sections_are_not_capped(self):
        text = "## [v2.9.0] — T (2026-06-06)\n\n### Fixed\n" + _entry("released", 5000) + "\n"
        assert gc.lint_entry_caps(text, "") == []

    def test_cap_zero_disables_via_cli_and_says_so(self, tmp_path, monkeypatch, capsys):
        f = tmp_path / "history.md"
        f.write_text(_unreleased(_entry("n", 1500)), encoding="utf-8")
        monkeypatch.setattr(gc, "_git_show", lambda ref, path: _unreleased(_entry("old", 5)))
        monkeypatch.setattr(sys, "argv", ["gc", "--cap", "0", "--lint", str(f)])
        assert gc.main() == 0
        assert "cap is off" in capsys.readouterr().out
        monkeypatch.setattr(sys, "argv", ["gc", "--lint", str(f)])
        assert gc.main() == 1
        out = capsys.readouterr().out
        # ⛔ `over <the resolver's answer>`, which is what pins that main()
        # uses it: the sentinel can only appear here by way of
        # `resolve_diff_base_ref`. A reinstated local `HEAD` default fails here.
        assert "grew by" in out and f"over {_SENTINEL_BASE}" in out


class TestEveryCiCallerFetchesThePrBase:
    """The cap exits 2 without a resolvable base ref; a caller that runs the
    lint without the fetch step turns every PR red (round 3 found the third
    caller, `make lint-docs`, without it).

    Population = jobs that run the lint as a shell command. The fourth
    execution path — this test file itself, in-process, under the Python
    Tests job — is not a caller: the autouse `_no_pr_environment` fixture
    strips GITHUB_BASE_REF so it never consults the runner's refs."""

    # ⛔ `:-main`, and no `if [ -n "$GITHUB_BASE_REF" ]` around it. Off a PR
    # run the cap resolves origin/main (it no longer falls back to HEAD), so
    # a guard that skipped the fetch on a push to main would leave the ref
    # unfetched and the cap would exit 2 there.
    FETCH = 'git fetch --no-tags origin "${GITHUB_BASE_REF:-main}"'

    def test_each_workflow_job_that_runs_the_lint_fetches_the_base_first(self):
        import yaml
        repo = Path(__file__).resolve().parents[2]
        hits = []
        from _ci_lint_wiring import expand_lint_runner  # noqa: PLC0415  (#5021 PR-4)
        for rel in ((".github", "workflows", "ci.yml"), (".github", "workflows", "docs-ci.yaml")):
            wf = expand_lint_runner({"w": yaml.safe_load(
                repo.joinpath(*rel).read_text(encoding="utf-8"))})["w"]
            for job_name, job in wf.get("jobs", {}).items():
                runs = [s.get("run", "") for s in job.get("steps", []) if isinstance(s, dict)]
                if not any(("changelog-format" in r or "changelog_format" in r or re.search(r"make lint-docs(\s|$)", r)) for r in runs):
                    continue
                hits.append(job_name)
                assert any(self.FETCH in r for r in runs), (
                    f"{rel[-1]}::{job_name} runs the changelog lint without fetching "
                    f"origin/$GITHUB_BASE_REF; on a PR the cap exits 2 there")
        # One job since #5052 folded Lint Documentation into Lint.
        assert sorted(hits) == ["lint"], hits


def _pr_shaped_repo(tmp_path, monkeypatch, entry: str, *,
                    base_ref: str = "origin/main", fetch_base: bool = True):
    """A real git repo shaped like a PR: *entry* is COMMITTED on top of a base
    commit, and ``refs/remotes/<base_ref>`` points at that base commit.

    ⛔ That shape is the whole point. It is the only one that tells the two
    candidate answers apart: against ``origin/<base>`` the growth IS the new
    entry, against ``HEAD`` it is zero, because HEAD already contains it. A
    fixture that left the entry unstaged would be red under both and could not
    discriminate — which is how the fail-open default survived unnoticed.

    ``fetch_base=False`` omits the remote-tracking ref: that absence is what a
    shallow clone (or a ``fetch-depth: 1`` checkout) actually looks like to
    this code path, and the ONLY thing it looks at.

    Patches ``_lint_helpers.REPO_ROOT`` so the real resolver probes THIS repo,
    restores the real resolver over the autouse sentinel, and chdirs in so
    ``_git_show`` reads the same tree. No mocks past that line.
    """
    repo = tmp_path / "r"
    repo.mkdir()

    def run(*a):
        return subprocess.run(["git", *a], cwd=repo, check=True,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)

    run("init", "-q")
    run("config", "user.email", "t@t")
    run("config", "user.name", "t")
    f = repo / "history.md"
    f.write_text(_unreleased(_entry("legacy", 60)), encoding="utf-8")
    run("add", "history.md")
    run("commit", "-q", "-m", "the base commit")
    base_sha = run("rev-parse", "HEAD").stdout.strip()
    if fetch_base:
        run("update-ref", f"refs/remotes/{base_ref}", base_sha)
    f.write_text(_unreleased(_entry("legacy", 60), entry), encoding="utf-8")
    run("add", "history.md")
    run("commit", "-q", "-m", "the PR commit")

    monkeypatch.setattr(lint_helpers, "REPO_ROOT", repo)
    monkeypatch.setattr(gc, "resolve_diff_base_ref", lint_helpers.resolve_diff_base_ref)
    monkeypatch.chdir(repo)
    return repo


class TestTheGrowthCapHasOneBaseResolverAndItIsFailClosed:
    """The cap's base comes from ``_lint_helpers.resolve_diff_base_ref`` — the one
    fail-closed resolver every other diff-aware lint in this repo already used.

    ⛔ This file used to carry a SECOND resolver (``default_cap_base`` +
    ``_ref_exists``) that answered ``HEAD`` whenever ``GITHUB_BASE_REF`` was
    unset. Off a PR run — that is, inside ``make pr-preflight``, the one gate a
    contributor actually runs before pushing — the cap then measured the
    working tree against a commit that ALREADY CONTAINED the entry: growth 0,
    green forever. One repo, two base resolutions, one fail-closed and one
    fail-open; #1894 and #1903 both went green locally and turned three CI jobs
    red on that single asymmetry.

    Every cell drives ``main()`` over a real git repo through the real
    resolver and real ``git show``. The matrix:

    ==  ==========================================  ===========================
    id  repo / env                                  expected
    ==  ==========================================  ===========================
    A   3,000-char entry committed, origin/main     rc 1, "over origin/main"
    B   200-char entry committed, origin/main       no "grew by"; rc 1 only
                                                    from the #2102 freeze
    C   3,000-char entry, origin/main NOT fetched   rc 2 + fetch hint, both streams
    D   GITHUB_BASE_REF=rel-1, origin/rel-1 there   rc 1, "over origin/rel-1"
    E   GITHUB_BASE_REF=rel-1, ref NOT fetched      rc 2                (CI, unchanged)
    F   no new entry (a blank line), origin/main    rc 0                (control)
    ==  ==========================================  ===========================

    ⚠️ **B is the anti-vacuity cell.** Without it, an implementation that
    reported a finding for every input would pass A, C, D and E, and so would
    one that exited 2 unconditionally. A and B differ in ONE thing — the size
    of the committed entry — so between them they say the cap measures rather
    than merely fires.
    """

    def test_a_over_the_cap_on_a_branch_is_red_against_origin_main(
            self, tmp_path, monkeypatch, capsys):
        """⛔ The anti-vacuity half that the old default could not do at all:
        the entry is already committed, so a `HEAD` base sees zero growth."""
        _pr_shaped_repo(tmp_path, monkeypatch, _entry("fat", 3000))
        monkeypatch.setattr(sys, "argv", ["gc", "--lint", "history.md"])
        rc = gc.main()
        out = capsys.readouterr().out
        assert rc == EXIT_VIOLATION, out
        assert "grew by" in out and "over origin/main" in out, out

    def test_b_a_compliant_entry_on_the_same_branch_is_not_over_the_cap(
            self, tmp_path, monkeypatch, capsys):
        """Control cell. Same repo shape, same command, smaller entry: the cap
        measures it and stays quiet. Since #2102 any NEW [Unreleased] entry is
        refused by the freeze, so the command is red for that reason alone —
        cell F below is the fully green control."""
        _pr_shaped_repo(tmp_path, monkeypatch, _entry("slim", 200))
        monkeypatch.setattr(sys, "argv", ["gc", "--lint", "history.md"])
        rc = gc.main()
        out = capsys.readouterr().out
        assert rc == EXIT_VIOLATION, out
        assert "grew by" not in out, out
        assert "1 changelog format issue(s)" in out and "is frozen" in out, out

    def test_f_a_correction_without_a_new_entry_stays_green(
            self, tmp_path, monkeypatch, capsys):
        """The green control for the whole command: the PR commit changes
        [Unreleased] without adding an entry (one blank line), so neither the
        cap nor the freeze has anything to say."""
        _pr_shaped_repo(tmp_path, monkeypatch, "")
        monkeypatch.setattr(sys, "argv", ["gc", "--lint", "history.md"])
        rc = gc.main()
        out = capsys.readouterr().out
        assert rc == 0, out
        assert "grew by" not in out and "is frozen" not in out, out

    def test_c_an_unfetched_origin_main_is_rc2_on_both_streams_not_a_pass(
            self, tmp_path, monkeypatch, capsys):
        """⛔ "cannot measure" must stay distinguishable from "measured, fine".
        Off a PR run the old code answered HEAD here and printed a ✅."""
        _pr_shaped_repo(tmp_path, monkeypatch, _entry("fat", 3000),
                        fetch_base=False)
        monkeypatch.setattr(sys, "argv", ["gc", "--lint", "history.md"])
        assert gc.main() == EXIT_CALLER_ERROR
        captured = capsys.readouterr()
        # both streams: validate_all's runner shows stdout only, the hook shows both
        for stream in (captured.out, captured.err):
            assert "does not resolve" in stream, stream
            assert "git fetch --no-tags origin main" in stream, stream

    def test_d_a_pr_run_still_resolves_origin_github_base_ref(
            self, tmp_path, monkeypatch, capsys):
        """CI behaviour is unchanged: with GITHUB_BASE_REF set the answer is
        still `origin/<that ref>`, not the origin/main default."""
        _pr_shaped_repo(tmp_path, monkeypatch, _entry("fat", 3000),
                        base_ref="origin/rel-1")
        monkeypatch.setenv("GITHUB_BASE_REF", "rel-1")
        monkeypatch.setattr(sys, "argv", ["gc", "--lint", "history.md"])
        rc = gc.main()
        out = capsys.readouterr().out
        assert rc == EXIT_VIOLATION, out
        assert "over origin/rel-1" in out, out

    def test_e_a_pr_run_without_the_fetched_base_is_still_a_caller_error(
            self, tmp_path, monkeypatch, capsys):
        """The path the retired `default_cap_base` covered by returning None."""
        _pr_shaped_repo(tmp_path, monkeypatch, _entry("fat", 3000),
                        fetch_base=False)
        monkeypatch.setenv("GITHUB_BASE_REF", "rel-1")
        monkeypatch.setattr(sys, "argv", ["gc", "--lint", "history.md"])
        assert gc.main() == EXIT_CALLER_ERROR
        assert "git fetch --no-tags origin rel-1" in capsys.readouterr().err

    def test_the_tool_holds_no_second_base_resolver_of_its_own(self):
        """The name the tool resolves through IS the shared one. Weaker than
        the cells above (a new local resolver under a new name would still
        pass), which is why it is not the guard — it is the cheap statement of
        intent that survives a rename."""
        assert _GC_RESOLVER_AT_IMPORT is lint_helpers.resolve_diff_base_ref
        assert not hasattr(gc, "default_cap_base")


class TestCapBase:
    def test_negative_cap_is_a_caller_error_not_a_silent_off_switch(self, tmp_path, monkeypatch):
        f = tmp_path / "history.md"
        f.write_text(_unreleased(_entry("n", 1500)), encoding="utf-8")
        monkeypatch.setattr(sys, "argv", ["gc", "--cap", "-1", "--lint", str(f)])
        with pytest.raises(SystemExit) as exc:
            gc.main()
        assert exc.value.code == 2

    def test_missing_base_file_skips_the_cap_with_a_notice(self, tmp_path, monkeypatch, capsys):
        """A first commit or a renamed file has no base; judging it against
        zero would make any real changelog of legacy-sized entries red."""
        f = tmp_path / "history.md"
        f.write_text(_unreleased(_entry("n", 1500)), encoding="utf-8")
        monkeypatch.setattr(gc, "_git_show", lambda ref, path: None)
        monkeypatch.setattr(sys, "argv", ["gc", "--base", "HEAD", "--lint", str(f)])
        assert gc.main() == 0
        out = capsys.readouterr().out
        assert "is skipped" in out and "grew by" not in out

    def test_a_file_without_the_section_gets_no_notice(self, tmp_path, monkeypatch, capsys):
        """CHANGELOG-archive.md has no [Unreleased] by design and is linted on
        every run; a notice blaming the base there would be noise."""
        f = tmp_path / "history.md"
        f.write_text("## [v1.0.0] (2026-01-01)\n\n### Fixed\n- a\n", encoding="utf-8")
        monkeypatch.setattr(gc, "_git_show", lambda ref, path: "## [v1.0.0] (2026-01-01)\n\n### Fixed\n- a\n")
        monkeypatch.setattr(sys, "argv", ["gc", "--base", "HEAD", "--lint", str(f)])
        assert gc.main() == 0
        assert "notice" not in capsys.readouterr().out

    def test_base_without_the_section_skips_the_cap_with_a_notice(self, tmp_path, monkeypatch, capsys):
        f = tmp_path / "history.md"
        f.write_text(_unreleased(_entry("n", 1500)), encoding="utf-8")
        monkeypatch.setattr(gc, "_git_show", lambda ref, path: "## [v1.0.0] (2026-01-01)\n\n### Fixed\n- a\n")
        monkeypatch.setattr(sys, "argv", ["gc", "--base", "HEAD", "--lint", str(f)])
        assert gc.main() == 0
        out = capsys.readouterr().out
        assert "has no [Unreleased] section" in out and "is skipped" in out

    def test_git_show_reads_the_committed_version(self, tmp_path, monkeypatch):
        """Real git, no mocks: the working tree may differ from HEAD."""
        repo = tmp_path / "r"
        repo.mkdir()
        run = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True, timeout=60)
        run("init", "-q")
        run("config", "user.email", "t@t")
        run("config", "user.name", "t")
        f = repo / "history.md"
        f.write_text("committed\n", encoding="utf-8")
        run("add", "history.md")
        run("commit", "-q", "-m", "c")
        f.write_text("working tree\n", encoding="utf-8")
        monkeypatch.chdir(repo)
        assert gc._git_show("HEAD", "history.md") == "committed\n"
        assert gc._git_show("HEAD", "MISSING.md") is None
        assert gc._git_show("nosuchref", "history.md") is None


class TestALateMainJobAfterAReleaseWrapUpIsNotRed:
    """docs-ci / ci.yml no longer cancel a push to main (#1269 follow-up), so a
    job of an older main commit can start after a release wrap-up emptied
    `[Unreleased]` and was pushed. That is the exact case the old
    `cancel-in-progress: true` existed for (#2040): with a two-way diff the cap
    read the older tree as having GROWN `[Unreleased]` against the newer
    origin/main. The resolver's merge base (#2217) is HEAD in that shape, so
    the cap measures zero growth. The explicit `--base origin/main` cell is the
    anti-vacuity half: the same repo, measured two-way, is red."""

    @staticmethod
    def _main_after_wrap_up(tmp_path, monkeypatch):
        repo = tmp_path / "r"
        repo.mkdir()

        def run(*a):
            return subprocess.run(["git", *a], cwd=repo, check=True,
                                  capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=60)

        run("init", "-q")
        run("config", "user.email", "t@t")
        run("config", "user.name", "t")
        f = repo / "history.md"
        f.write_text(_unreleased(_entry("legacy", 60), _entry("fat", 3000)), encoding="utf-8")
        run("add", "history.md")
        run("commit", "-q", "-m", "an older main commit, still carrying [Unreleased]")
        older = run("rev-parse", "HEAD").stdout.strip()
        f.write_text(_unreleased(), encoding="utf-8")
        run("add", "history.md")
        run("commit", "-q", "-m", "release wrap-up empties [Unreleased]")
        run("update-ref", "refs/remotes/origin/main", "HEAD")
        run("checkout", "-q", older)
        monkeypatch.setattr(lint_helpers, "REPO_ROOT", repo)
        monkeypatch.setattr(gc, "resolve_diff_base_ref", lint_helpers.resolve_diff_base_ref)
        monkeypatch.chdir(repo)

    def test_the_resolved_base_measures_no_growth(self, tmp_path, monkeypatch, capsys):
        self._main_after_wrap_up(tmp_path, monkeypatch)
        monkeypatch.setattr(sys, "argv", ["gc", "--lint", "history.md"])
        rc = gc.main()
        out = capsys.readouterr().out
        assert "grew by" not in out and "is frozen" not in out, out
        assert rc == 0, out

    def test_the_same_repo_measured_two_way_is_red(self, tmp_path, monkeypatch, capsys):
        self._main_after_wrap_up(tmp_path, monkeypatch)
        monkeypatch.setattr(sys, "argv", ["gc", "--lint", "history.md", "--base", "origin/main"])
        rc = gc.main()
        out = capsys.readouterr().out
        assert rc == EXIT_VIOLATION and "grew by" in out, out


_TOOL = Path(__file__).resolve().parents[2] / "scripts" / "tools" / "dx" / "generate_changelog.py"


@pytest.mark.parametrize("mode", [["--assemble"], ["--fragments"], ["--check-consumed"],
                                  ["--lint"], ["--check"]])
def test_a_mode_that_does_not_write_o_refuses_it(tmp_path, mode):
    """#4054: -o used to be taken and ignored outside the draft mode (rc 0,
    no file)."""
    out = tmp_path / "out.md"
    r = subprocess.run([sys.executable, str(_TOOL), *mode, "-o", str(out)],
                       capture_output=True, text=True, encoding="utf-8", timeout=120, check=False)
    assert r.returncode == EXIT_CALLER_ERROR, (r.returncode, r.stderr[-500:])
    assert "-o/--output is not read by" in r.stderr, r.stderr[-500:]
    assert not out.exists()


class TestStaleIgnoredCommits:
    """#5021: a `.changelog-lint-ignore` entry outside `<latest tag>..HEAD`
    excuses nothing and fails `--check` (real repository, no stubs)."""

    @pytest.fixture
    def repo(self, tmp_path, monkeypatch):
        repo = tmp_path / "r"
        repo.mkdir()

        def run(*a):
            return subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True,
                                  text=True, encoding="utf-8", timeout=60).stdout.strip()

        run("init", "-q")
        run("config", "user.email", "t@t")
        run("config", "user.name", "t")
        shas = {}
        for name in ("old", "tagged", "new"):
            (repo / name).write_text(name, encoding="utf-8")
            run("add", name)
            run("commit", "-q", "-m", f"{name} subject")
            shas[name] = run("rev-parse", "HEAD")[:12]
            if name == "tagged":
                run("tag", "exporter/v9.9.9")  # any tag line counts
        run("checkout", "-q", "-b", "side", shas["old"])
        (repo / "side").write_text("side", encoding="utf-8")
        run("add", "side")
        run("commit", "-q", "-m", "side subject")
        shas["side"] = run("rev-parse", "HEAD")[:12]
        run("checkout", "-q", "-")
        monkeypatch.chdir(repo)
        return shas

    def test_entry_in_window_is_live(self, repo):
        assert gc.stale_ignored_commits([repo["new"]], gc.get_latest_tag()) == []

    def test_entry_before_latest_tag_is_stale(self, repo):
        assert gc.get_latest_tag() == "exporter/v9.9.9"
        for name in ("old", "tagged"):
            [msg] = gc.stale_ignored_commits([repo[name]], gc.get_latest_tag())
            assert "outside the exporter/v9.9.9..HEAD window" in msg

    def test_entry_not_reachable_from_head_is_stale(self, repo):
        [msg] = gc.stale_ignored_commits([repo["side"]], gc.get_latest_tag())
        assert "not reachable from HEAD" in msg

    def test_unresolvable_entry_fails_rather_than_passing(self, repo):
        [msg] = gc.stale_ignored_commits(["0123456789ab"], gc.get_latest_tag())
        assert "does not resolve" in msg and "--unshallow" in msg

    def test_no_tag_judges_reachability_only(self, repo):
        assert gc.stale_ignored_commits([repo["old"]], None) == []

    def test_check_mode_fails_on_a_stale_entry(self, repo, capsys, cli_argv):
        Path(".changelog-lint-ignore").write_text(f"{repo['old']}  # pre-tag\n",
                                                  encoding="utf-8")
        cli_argv("generate_changelog.py", "--check")
        assert gc.main() == EXIT_VIOLATION
        err = capsys.readouterr().err
        assert "stale .changelog-lint-ignore entry" in err and repo["old"] in err

    def test_check_mode_passes_with_a_live_entry(self, repo, capsys, cli_argv):
        Path(".changelog-lint-ignore").write_text(f"{repo['new']}\n", encoding="utf-8")
        cli_argv("generate_changelog.py", "--check")
        assert gc.main() == 0, capsys.readouterr().err

    def test_shipped_ignore_file_has_no_stale_entry(self):
        """The repo's own file holds only entries inside the current window
        (an entry a shallow clone cannot resolve fails here too: deepen it)."""
        prefixes = gc.load_ignored_commits()
        assert gc.stale_ignored_commits(prefixes, gc.get_latest_tag()) == []
