"""Tests for check_repo_name.py — Prevent wrong repository name in source files."""
from __future__ import annotations

import os
from unittest.mock import patch

import pytest


import check_repo_name as crn  # noqa: E402
import _lint_exemptions  # noqa: E402


# ---------------------------------------------------------------------------
# scan_file
# ---------------------------------------------------------------------------
class TestScanFile:
    def test_no_violations(self, tmp_path):
        f = tmp_path / "clean.md"
        f.write_text("See https://github.com/vencil/Dynamic-Alerting-Integrations\n",
                      encoding="utf-8")
        violations = crn.scan_file(str(f))
        assert violations == []

    def test_detects_wrong_name(self, tmp_path):
        f = tmp_path / "bad.md"
        f.write_text("Clone https://github.com/vencil/vibe-k8s-lab\n",
                      encoding="utf-8")
        violations = crn.scan_file(str(f))
        assert len(violations) == 1
        assert violations[0][0] == 1  # line number

    def test_allows_docker_path(self, tmp_path):
        f = tmp_path / "docker.md"
        f.write_text("docker exec -w /workspaces/vibe-k8s-lab container cmd\n",
                      encoding="utf-8")
        violations = crn.scan_file(str(f))
        assert violations == []

    def test_allows_cluster_name(self, tmp_path):
        f = tmp_path / "kind.md"
        f.write_text("kind: vibe-k8s-lab-cluster\n", encoding="utf-8")
        violations = crn.scan_file(str(f))
        assert violations == []

    def test_fix_mode(self, tmp_path):
        f = tmp_path / "fixme.md"
        f.write_text("See https://github.com/vencil/vibe-k8s-lab/tree/main\n",
                      encoding="utf-8")
        violations = crn.scan_file(str(f), fix=True)
        assert len(violations) == 1
        content = f.read_text(encoding="utf-8")
        assert "Dynamic-Alerting-Integrations" in content
        assert "vibe-k8s-lab" not in content

    def test_multiple_violations(self, tmp_path):
        f = tmp_path / "multi.md"
        f.write_text(
            "Line 1: https://github.com/vencil/vibe-k8s-lab\n"
            "Line 2: clean\n"
            "Line 3: https://github.com/vencil/vibe-k8s-lab/issues\n",
            encoding="utf-8",
        )
        violations = crn.scan_file(str(f))
        assert len(violations) == 2
        assert violations[0][0] == 1
        assert violations[1][0] == 3

    def test_unicode_decode_error(self, tmp_path):
        f = tmp_path / "binary.bin"
        f.write_bytes(b"\x80\x81\x82\x83")
        violations = crn.scan_file(str(f))
        assert violations == []

    def test_no_fix_when_clean(self, tmp_path):
        f = tmp_path / "clean.md"
        content = "Everything is fine\n"
        f.write_text(content, encoding="utf-8")
        violations = crn.scan_file(str(f), fix=True)
        assert violations == []
        assert f.read_text(encoding="utf-8") == content


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
class TestConstants:
    def test_correct_repo_name(self):
        assert crn.CORRECT_REPO == "Dynamic-Alerting-Integrations"

    def test_wrong_pattern_matches(self):
        assert crn.WRONG_PATTERN.search("github.com/vencil/vibe-k8s-lab")

    def test_wrong_pattern_no_match(self):
        assert not crn.WRONG_PATTERN.search("github.com/vencil/Dynamic-Alerting-Integrations")

    def test_scan_extensions(self):
        assert ".md" in crn.SCAN_EXTENSIONS
        assert ".py" in crn.SCAN_EXTENSIONS
        assert ".yaml" in crn.SCAN_EXTENSIONS


# ---------------------------------------------------------------------------
# main (CLI)
# ---------------------------------------------------------------------------
class TestMain:
    """v2.8.0 lint-policy refactor (PR #382/#383): tests use --full-scan to
    exercise the os.walk-based path. Diff-only mode requires git rev-parse
    in a real repo, which TestMainDiffMode covers separately."""

    def test_ci_mode_no_violations(self, capsys):
        with patch.object(crn, "REPO_ROOT", crn.Path("/nonexistent")):
            with patch("os.walk", return_value=[]):
                with patch("sys.argv",
                           ["check_repo_name.py", "--full-scan", "--ci"]):
                    rc = crn.main()
        assert rc == 0
        captured = capsys.readouterr()
        assert "no wrong repo name found" in captured.out.lower()

    def test_ci_mode_with_violations(self, tmp_path, capsys):
        bad_file = tmp_path / "bad.md"
        bad_file.write_text("https://github.com/vencil/vibe-k8s-lab\n",
                            encoding="utf-8")

        with patch.object(crn, "REPO_ROOT", tmp_path):
            with patch("sys.argv",
                       ["check_repo_name.py", "--full-scan", "--ci"]):
                rc = crn.main()
        assert rc == 1

    def test_fix_mode_reports(self, tmp_path, capsys):
        bad_file = tmp_path / "fixme.md"
        bad_file.write_text("https://github.com/vencil/vibe-k8s-lab\n",
                            encoding="utf-8")

        with patch.object(crn, "REPO_ROOT", tmp_path):
            with patch("sys.argv",
                       ["check_repo_name.py", "--full-scan", "--fix"]):
                rc = crn.main()
        assert rc == 0
        captured = capsys.readouterr()
        assert "Fixed" in captured.out

    def test_fix_mode_requires_full_scan(self, tmp_path, capsys):
        """--fix without --full-scan must error (partial-line rewrites unsafe)."""
        with patch.object(crn, "REPO_ROOT", tmp_path):
            with patch("sys.argv", ["check_repo_name.py", "--fix"]):
                rc = crn.main()
        assert rc == 2  # error exit code

    def test_skips_excluded_dirs(self, tmp_path, capsys):
        git_dir = tmp_path / ".git"
        git_dir.mkdir()
        bad_file = git_dir / "config.md"
        bad_file.write_text("https://github.com/vencil/vibe-k8s-lab\n",
                            encoding="utf-8")

        with patch.object(crn, "REPO_ROOT", tmp_path):
            with patch("sys.argv",
                       ["check_repo_name.py", "--full-scan"]):
                rc = crn.main()
        assert rc == 0
        captured = capsys.readouterr()
        assert "no wrong repo name found" in captured.out.lower()


def _exemptions(monkeypatch, toml=""):
    monkeypatch.setattr(_lint_exemptions, "load_exemptions",
                        lambda root: _lint_exemptions.parse_exemptions(toml))


def _entry(match, path="bad.md"):
    return (f'[[exemption]]\nlint = "repo-name"\npath = "{path}"\n'
            f'match = "{match}"\nreason = "historical name, quoted on purpose"\n')


class TestExemptions:
    """lint-policy.md §5: the exemption file is the only way to excuse a line."""

    def _run(self, tmp_path, *argv):
        with patch.object(crn, "REPO_ROOT", tmp_path):
            with patch("sys.argv", ["check_repo_name.py", *argv]):
                return crn.main()

    def test_an_entry_excuses_its_line_only(self, tmp_path, capsys, monkeypatch):
        (tmp_path / "bad.md").write_text(
            "kept: https://github.com/vencil/vibe-k8s-lab (old)\n"
            "new: https://github.com/vencil/vibe-k8s-lab\n", encoding="utf-8")
        _exemptions(monkeypatch, _entry("(old)"))
        assert self._run(tmp_path, "--full-scan", "--ci") == 1
        out = capsys.readouterr().out
        assert "EXEMPT: bad.md:1" in out and "ERROR: bad.md:2" in out
        assert "ERROR: bad.md:1" not in out

    def test_every_line_exempted_is_ok(self, tmp_path, monkeypatch):
        (tmp_path / "bad.md").write_text(
            "kept: https://github.com/vencil/vibe-k8s-lab (old)\n", encoding="utf-8")
        _exemptions(monkeypatch, _entry("(old)"))
        assert self._run(tmp_path, "--full-scan", "--ci") == 0

    def test_an_entry_for_another_file_excuses_nothing(self, tmp_path, monkeypatch):
        (tmp_path / "bad.md").write_text(
            "kept: https://github.com/vencil/vibe-k8s-lab (old)\n", encoding="utf-8")
        _exemptions(monkeypatch, _entry("(old)", path="other.md"))
        assert self._run(tmp_path, "--full-scan", "--ci") == 1

    def test_an_invalid_exemption_file_is_rc2(self, tmp_path, capsys, monkeypatch):
        _exemptions(monkeypatch, '[[exemption]]\nlint = "repo-name"\n')
        assert self._run(tmp_path, "--full-scan", "--ci") == 2
        assert "missing required" in capsys.readouterr().err

    def test_a_pr_body_bypass_no_longer_excuses(self, tmp_path, monkeypatch):
        """#4887: the PR-description bypass is gone."""
        (tmp_path / "bad.md").write_text("https://github.com/vencil/vibe-k8s-lab\n",
                                         encoding="utf-8")
        _exemptions(monkeypatch)
        monkeypatch.setenv("PR_BODY", "bypass-lint: repo-name\nreason: migration docs quote it\n")
        assert self._run(tmp_path, "--full-scan", "--ci") == 1

    def test_the_pr_body_file_flag_is_gone(self, tmp_path):
        with pytest.raises(SystemExit) as exc:
            self._run(tmp_path, "--full-scan", "--pr-body-file", "x")
        assert exc.value.code == 2

    def test_the_exemption_scope_is_what_both_modes_scan(self, tmp_path):
        files = ["a.md", "docs/b.yaml", "c.txt", "tests/d.md", "node_modules/e.json",
                 "check_repo_name.py", "f.toml"]
        for rel in files:
            (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / rel).write_text("x", encoding="utf-8")
        with patch.object(crn, "REPO_ROOT", tmp_path):
            full = sorted(rel for _, rel in crn.iter_scan_targets(True, None))
            with patch.object(crn, "diff_changed_paths", return_value=files):
                diff = sorted(rel for _, rel in crn.iter_scan_targets(False, "origin/main"))
        scoped = sorted(rel for rel in files if crn.in_exemption_scope(rel))
        assert full == diff == scoped == ["a.md", "docs/b.yaml", "f.toml"]


class TestLineViolates:
    """Pure helper covers the negative-pattern + allowlist intersection."""

    def test_clean_line_does_not_violate(self):
        assert not crn._line_violates("github.com/vencil/Dynamic-Alerting-Integrations")

    def test_dirty_line_violates(self):
        assert crn._line_violates("https://github.com/vencil/vibe-k8s-lab/issues")

    def test_workspace_path_excused(self):
        assert not crn._line_violates(
            "WORKDIR /workspaces/vibe-k8s-lab "
            "and github.com/vencil/vibe-k8s-lab"
        )

    def test_kind_cluster_name_excused(self):
        assert not crn._line_violates("kind cluster: vibe-k8s-lab-cluster")


class TestDiffAware:
    """Diff-only mode tests (mock get_diff_added_lines to avoid real git)."""

    def test_scan_file_diff_only_flags_added_lines(self, tmp_path):
        """scan_file_diff should only return violations on lines from
        get_diff_added_lines, not full file scan."""
        f = tmp_path / "mixed.md"
        f.write_text(
            "Line 1: clean text\n"
            "Line 2: github.com/vencil/vibe-k8s-lab (preexisting)\n"
            "Line 3: github.com/vencil/vibe-k8s-lab (newly added)\n",
            encoding="utf-8",
        )
        # Only line 3 is in the diff
        with patch.object(
            crn, "get_diff_added_lines",
            return_value=[(3, "Line 3: github.com/vencil/vibe-k8s-lab (newly added)")],
        ):
            violations = crn.scan_file_diff(str(f), base="origin/main")
        assert len(violations) == 1
        assert violations[0][0] == 3  # line number in current file

    def test_scan_file_diff_falls_back_on_git_error(self, tmp_path):
        """If git diff subprocess fails, fall back to full-file scan."""
        import subprocess
        f = tmp_path / "any.md"
        f.write_text("github.com/vencil/vibe-k8s-lab\n", encoding="utf-8")

        def raise_called_process_error(*a, **kw):
            raise subprocess.CalledProcessError(1, "git")

        with patch.object(
            crn, "get_diff_added_lines",
            side_effect=raise_called_process_error,
        ):
            violations = crn.scan_file_diff(str(f), base="origin/main")
        # fallback finds the violation
        assert len(violations) == 1

    def test_iter_scan_targets_diff_mode_uses_git_diff(self, tmp_path):
        """Diff-only iter should list changed files via diff_changed_paths and
        yield matching files only. (git's output format is the helper's
        contract, tested in test_diff_scan_failure.py -- not mocked here.)"""
        # Create a few files in tmp
        (tmp_path / "a.md").write_text("test", encoding="utf-8")
        (tmp_path / "b.md").write_text("test", encoding="utf-8")
        (tmp_path / "c.txt").write_text("test", encoding="utf-8")  # not in scan exts

        # c.txt should be filtered out by extension
        with patch.object(crn, "REPO_ROOT", tmp_path):
            with patch.object(crn, "diff_changed_paths",
                              return_value=["a.md", "c.txt"]):
                targets = list(crn.iter_scan_targets(
                    full_scan=False, base="origin/main",
                ))
        assert len(targets) == 1
        assert targets[0][1] == "a.md"

    def test_diff_base_missing_returns_exit_2(self, capsys, monkeypatch):
        """When resolve_diff_base raises DiffBaseMissingError, main exits 2."""
        from _lint_helpers import DiffBaseMissingError
        monkeypatch.setenv("LINT_DIFF_BASE", "origin/nonexistent-branch")
        with patch.object(crn, "REPO_ROOT", crn.Path("/tmp")):
            # NOTE: actual git rev-parse will fail, no need to mock
            with patch("sys.argv", ["check_repo_name.py", "--ci"]):
                rc = crn.main()
        assert rc == 2


def test_fix_does_not_rewrite_a_file_with_nothing_to_fix(tmp_path):
    """Review: `if fix and changed` could lose `and changed` with every test
    green. Since #3981 a rewrite also resets the mode, so a needless one
    would show."""
    clean = tmp_path / "zclean.md"
    clean.write_text("nothing to fix here\n", encoding="utf-8")
    os.chmod(clean, 0o600)
    before = (os.stat(clean).st_ino, os.stat(clean).st_mtime_ns)
    assert crn.scan_file_full(str(clean), fix=True) == []
    assert (os.stat(clean).st_ino, os.stat(clean).st_mtime_ns) == before
    if os.name != "nt":
        assert os.stat(clean).st_mode & 0o777 == 0o600


def test_the_hook_runs_on_every_extension_the_lint_scans():
    """#4887: the hook's files: once lacked .toml/.cfg/.ini/.sh/.bash, so a
    commit touching only those never ran the lint it is scanned by."""
    import re

    import yaml
    root = os.path.join(os.path.dirname(__file__), "..", "..")
    with open(os.path.join(root, ".pre-commit-config.yaml"), encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    hooks = [h for repo in cfg["repos"] for h in repo["hooks"] if h["id"] == "repo-name-check"]
    assert len(hooks) == 1
    pattern = re.compile(hooks[0]["files"])
    assert sorted(e for e in crn.SCAN_EXTENSIONS if not pattern.search(f"a/b{e}")) == []
    assert sorted(n for n in crn.SCAN_FILENAMES if not pattern.search(f"a/{n}")) == []
    assert sorted(n for n in crn.SCAN_FILENAMES if not pattern.search(n)) == []


def test_go_files_and_dockerfiles_are_scanned():
    """#5000: the old name survived in a Go error response and in a
    Dockerfile's OCI source label because neither was scanned."""
    assert crn.in_exemption_scope("components/tenant-api/internal/rbac/middleware.go")
    assert crn.in_exemption_scope("components/tenant-api/Dockerfile")
    assert crn.in_exemption_scope("Dockerfile")
    assert not crn.in_exemption_scope("components/x/Dockerfile.dockerignore")


def test_a_wrong_url_in_a_dockerfile_is_found(tmp_path):
    """#5000: a full scan reports the old URL in a Dockerfile label."""
    df = tmp_path / "Dockerfile"
    df.write_text('LABEL org.opencontainers.image.source="https://github.com/vencil/vibe-k8s-lab"\n',
                  encoding="utf-8")
    assert [n for n, _ in crn.scan_file_full(str(df))] == [1]


def test_the_exemption_file_is_not_scanned():
    """#4887 blind review: an entry's match quotes the excused line, so the
    exemption file itself would become a finding."""
    assert not crn.in_exemption_scope("lint-exemptions.toml")
