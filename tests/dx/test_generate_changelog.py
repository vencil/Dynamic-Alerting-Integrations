"""Tests for generate_changelog.py: conventional commit subjects (--check).

The fragments are test_changelog_fragments.py's, CHANGELOG.md itself is
test_release_notes.py's."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import generate_changelog as gc
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_VIOLATION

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
        for commit_type in ("feat", "fix", "docs", "refactor", "perf", "test", "chore", "ci", "style", "build"):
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
# ---------------------------------------------------------------------------
# format_changelog
# ---------------------------------------------------------------------------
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


class TestMain:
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
        cli_argv('generate_changelog.py', '--check')
        assert gc.main() == 0
        err = capsys.readouterr().err
        assert "No commits" in err

    def test_since_flag_overrides_latest_tag(self, monkeypatch, capsys, cli_argv):
        captured = {}

        def fake_get_commits(since_ref):
            captured["since"] = since_ref
            return []

        monkeypatch.setattr(gc, "get_commits_since", fake_get_commits)
        monkeypatch.setattr(gc, "get_latest_tag", lambda: "v2.7.0")
        monkeypatch.setattr(gc, "load_ignored_commits", lambda: [])
        cli_argv('generate_changelog.py', '--check', '--since', 'v2.5.0')
        assert gc.main() == 0
        assert captured["since"] == "v2.5.0"

    @pytest.mark.parametrize("argv", [[], ["--since", "v1"], ["--check", "--assemble"]])
    def test_exactly_one_job(self, cli_argv, capsys, argv):
        cli_argv("generate_changelog.py", *argv)
        with pytest.raises(SystemExit) as stop:
            gc.main()
        assert stop.value.code == EXIT_CALLER_ERROR and "--check" in capsys.readouterr().err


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
        Path(".changelog-lint-ignore").write_text(f"{repo['old']}  # reason\n",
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
