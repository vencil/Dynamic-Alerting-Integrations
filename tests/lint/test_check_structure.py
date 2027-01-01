"""Tests for check_structure.py — project directory structure enforcement."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest


import check_structure as cs  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _fake_tracked(*paths: str) -> list[str]:
    """Build a list of tracked file paths for testing."""
    return list(paths)


# ---------------------------------------------------------------------------
# check_tools_root
# ---------------------------------------------------------------------------
class TestCheckToolsRoot:
    """Validate scripts/tools/ root cleanliness enforcement."""

    def test_allowed_files_pass(self, tmp_path):
        tracked = _fake_tracked(
            "scripts/tools/_lib_io.py",
            "scripts/tools/validate_all.py",
        )
        assert cs.check_tools_root(tmp_path, tracked) == []

    def test_subdir_files_pass(self, tmp_path):
        tracked = _fake_tracked(
            "scripts/tools/ops/scaffold_tenant.py",
            "scripts/tools/dx/sync_counts.py",
            "scripts/tools/lint/check_structure.py",
        )
        assert cs.check_tools_root(tmp_path, tracked) == []

    def test_stray_file_detected(self, tmp_path):
        tracked = _fake_tracked(
            "scripts/tools/_lib_io.py",
            "scripts/tools/stray_script.py",
        )
        violations = cs.check_tools_root(tmp_path, tracked)
        assert len(violations) == 1
        assert "STRAY" in violations[0]
        assert "stray_script.py" in violations[0]

    def test_non_tools_files_ignored(self, tmp_path):
        tracked = _fake_tracked(
            "src/main.py",
            "README.md",
        )
        assert cs.check_tools_root(tmp_path, tracked) == []

    def test_multiple_stray_files(self, tmp_path):
        tracked = _fake_tracked(
            "scripts/tools/rogue_a.py",
            "scripts/tools/rogue_b.sh",
        )
        violations = cs.check_tools_root(tmp_path, tracked)
        assert len(violations) == 2


# ---------------------------------------------------------------------------
# check_test_placement
# ---------------------------------------------------------------------------
class TestCheckTestPlacement:
    """Validate test file placement rules."""

    def test_tests_dir_ok(self, tmp_path):
        tracked = _fake_tracked(
            "tests/test_scaffold_tenant.py",
            "tests/test_integration.py",
        )
        assert cs.check_test_placement(tmp_path, tracked) == []

    def test_misplaced_test_detected(self, tmp_path):
        tracked = _fake_tracked(
            "scripts/test_something.py",
            "tests/test_ok.py",
        )
        violations = cs.check_test_placement(tmp_path, tracked)
        assert len(violations) == 1
        assert "test_something.py" in violations[0]

    def test_non_test_files_ignored(self, tmp_path):
        tracked = _fake_tracked(
            "scripts/tools/ops/scaffold_tenant.py",
            "conftest.py",
        )
        assert cs.check_test_placement(tmp_path, tracked) == []

    def test_test_in_root_detected(self, tmp_path):
        tracked = _fake_tracked("test_root_level.py")
        violations = cs.check_test_placement(tmp_path, tracked)
        assert len(violations) == 1


# ---------------------------------------------------------------------------
# check_banned_dirs
# ---------------------------------------------------------------------------
class TestCheckBannedDirs:
    """Validate banned tracked directory detection."""

    def test_clean_repo(self, tmp_path):
        tracked = _fake_tracked(
            "tests/test_scaffold_tenant.py",
            "scripts/tools/ops/scaffold_tenant.py",
        )
        assert cs.check_banned_dirs(tmp_path, tracked) == []

    def test_test_output_tracked(self, tmp_path):
        tracked = _fake_tracked(
            "tests/_test_output/result.json",
            "tests/_test_output/log.txt",
        )
        violations = cs.check_banned_dirs(tmp_path, tracked)
        assert len(violations) == 2
        assert all("TRACKED" in v for v in violations)

    def test_multidb_output_tracked(self, tmp_path):
        tracked = _fake_tracked("tests/_test_multidb_output/data.json")
        violations = cs.check_banned_dirs(tmp_path, tracked)
        assert len(violations) == 1


# ---------------------------------------------------------------------------
# check_ops_placement (#5021 rule a)
# ---------------------------------------------------------------------------
class TestCheckOpsPlacement:
    """scripts/ops/ holds runners, never a shared Python library."""

    def test_runners_pass(self, tmp_path):
        tracked = _fake_tracked(
            "scripts/ops/_da_binaries.sh",
            "scripts/ops/check_image_refs_resolve.py",
            "scripts/ops/exporter_capture/run.sh",
        )
        assert cs.check_ops_placement(tmp_path, tracked) == []

    def test_shared_library_in_ops_detected(self, tmp_path):
        tracked = _fake_tracked("scripts/ops/_lib_foo.py", "scripts/tools/_lib_io.py")
        violations = cs.check_ops_placement(tmp_path, tracked)
        assert len(violations) == 1
        assert "scripts/ops/_lib_foo.py" in violations[0]


# ---------------------------------------------------------------------------
# check_lint_hooks_run_lints (#5021 rule b)
# ---------------------------------------------------------------------------
def _write_config(root: Path, text: str) -> None:
    (root / cs.PRECOMMIT_CONFIG).write_text(text, encoding="utf-8")


class TestCheckLintHooksRunLints:
    """A pre-commit hook that runs a check_* runs it from scripts/tools/lint/."""

    def test_lint_home_passes(self, tmp_path):
        _write_config(tmp_path, (
            "      - id: a\n"
            "        entry: bash scripts/ops/with_da_binaries.sh python3 scripts/tools/lint/check_a.py\n"
            "        files: ^(scripts/ops/check_b\\.sh|scripts/tools/dx/check_c\\.py)$\n"
            "        # was scripts/ops/check_d.py before it moved\n"
        ))
        assert cs.check_lint_hooks_run_lints(tmp_path, []) == []

    @pytest.mark.parametrize("entry", [
        "python3 scripts/tools/lint/check_a.py # was scripts/ops/check_d.py",
        "python3 scripts/tools/lint/check_a.py\t# scripts/tools/dx/check_e.sh moved",
    ])
    def test_trailing_comment_is_not_what_the_hook_runs(self, tmp_path, entry):
        _write_config(tmp_path, f"      - id: a\n        entry: {entry}\n")
        assert cs.check_lint_hooks_run_lints(tmp_path, []) == []

    @pytest.mark.parametrize("entry", [
        """'python3 -W "ignore: # note" scripts/ops/check_x.py'""",
        '"bash -c \'echo # x\' && bash scripts/ops/check_x.sh"',
        """'it''s # still quoted scripts/ops/check_x.py'""",
    ])
    def test_hash_inside_quotes_does_not_start_a_comment(self, tmp_path, entry):
        _write_config(tmp_path, f"      - id: x\n        entry: {entry}\n")
        assert len(cs.check_lint_hooks_run_lints(tmp_path, [])) == 1

    def test_hash_inside_a_word_does_not_start_a_comment(self, tmp_path):
        _write_config(tmp_path, "      - id: x\n        entry: bash x#y scripts/ops/check_x.sh\n")
        assert len(cs.check_lint_hooks_run_lints(tmp_path, [])) == 1

    @pytest.mark.parametrize("entry", [
        "python3 scripts/ops/check_x.py",
        "bash scripts/ops/check_x.sh --ci",
        "python3 -X utf8 ./scripts/tools/dx/check_x.py",
        "bash $PWD/scripts/ops/check_x.sh",
        "bash scripts/ops/check-x.sh",
        "bash scripts/tools/lint/../../ops/check_x.sh",
    ])
    def test_check_outside_lint_detected(self, tmp_path, entry):
        _write_config(tmp_path, f"      - id: x\n        entry: {entry}\n")
        violations = cs.check_lint_hooks_run_lints(tmp_path, [])
        assert len(violations) == 1
        assert "check" in violations[0] and ":2 " in violations[0]

    def test_unreadable_config_fails_closed(self, tmp_path):
        violations = cs.check_lint_hooks_run_lints(tmp_path, [])
        assert len(violations) == 1
        assert "UNREADABLE" in violations[0]

    def test_this_repo_is_clean(self):
        root = Path(__file__).resolve().parents[2]
        assert cs.check_lint_hooks_run_lints(root, []) == []


# ---------------------------------------------------------------------------
# check_bench_placement (#5197 rule c)
# ---------------------------------------------------------------------------
class TestCheckBenchPlacement:
    """scripts/tools/ops/ holds the da-tools CLIs, no benchmark."""

    def test_benchmark_homes_pass(self, tmp_path):
        tracked = _fake_tracked(
            "scripts/bench/bench_wrapper.sh",
            "scripts/bench/bench-canary/canary_test.go",
            "scripts/ops/bench_rule_scale.py",
            "scripts/tools/dx/bench_verdict.py",
            "scripts/tools/ops/alert_quality.py",
        )
        assert cs.check_bench_placement(tmp_path, tracked) == []

    @pytest.mark.parametrize("path", [
        "scripts/tools/ops/bench_wrapper.sh",
        "scripts/tools/ops/bench-canary/canary_test.go",
        "scripts/tools/ops/sub/bench_filter.go",
    ])
    def test_benchmark_among_the_da_tools_clis_detected(self, tmp_path, path):
        violations = cs.check_bench_placement(tmp_path, _fake_tracked(path))
        assert len(violations) == 1
        assert path in violations[0]


# ---------------------------------------------------------------------------
# main() integration
# ---------------------------------------------------------------------------
class TestMain:
    """Integration tests for main() entry point."""

    def test_clean_repo_returns_zero(self, tmp_path):
        _write_config(tmp_path, "repos: []\n")
        with patch.object(cs, '_git_tracked', return_value=[
            "scripts/tools/_lib_io.py",
            "tests/test_ok.py",
        ]):
            with patch('check_structure.Path') as mock_path_cls:
                # Make Path(__file__).resolve().parent.parent.parent.parent
                # return tmp_path
                mock_resolve = mock_path_cls.return_value.resolve.return_value
                mock_resolve.parent.parent.parent.parent = tmp_path

                with patch('sys.argv', ['check_structure.py']):
                    result = cs.main()
        assert result == 0

    @pytest.mark.parametrize("misplaced", [
        "scripts/tools/stray.py",
        "scripts/tools/ops/bench_wrapper.sh",
    ])
    def test_violations_ci_returns_one(self, tmp_path, misplaced):
        _write_config(tmp_path, "repos: []\n")
        with patch.object(cs, '_git_tracked', return_value=[misplaced]):
            with patch('check_structure.Path') as mock_path_cls:
                mock_resolve = mock_path_cls.return_value.resolve.return_value
                mock_resolve.parent.parent.parent.parent = tmp_path

                with patch('sys.argv', ['check_structure.py', '--ci']):
                    result = cs.main()
        assert result == 1
