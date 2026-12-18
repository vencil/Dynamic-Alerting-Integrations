"""Tests for check_lint_toolchain_fit.py — the anti-wheel-reinvention meta-lint.

Covers the detector's two failure-prevention duties:
  - POSITIVE: a NEW lint that globs *.jsx/*.css content and is not allowlisted
    is flagged (this is the whole point — stop reinventing ESLint/stylelint).
  - NEGATIVE (no false positives, the meta-lint's own trap): a python/md/yaml
    lint that merely *mentions* a filename, or globs *.md / *.py, is NOT flagged.
  - Files grandfathered in lint-exemptions.toml pass; an entry that excuses
    nothing (the lint no longer globs JS) is reported stale.

Detector contract is verified against a synthetic tmp lint dir, not the live
tree (which TestLiveTreeClean pins separately).
"""
from __future__ import annotations

import sys
from pathlib import Path

_LINT_DIR = str(Path(__file__).resolve().parent.parent.parent / "scripts" / "tools" / "lint")
sys.path.insert(0, _LINT_DIR)

import check_lint_toolchain_fit as fit  # noqa: E402


def _write(d: Path, name: str, body: str) -> Path:
    p = d / name
    p.write_text(body, encoding="utf-8")
    return p


class TestDetector:
    def test_jsx_glob_is_detected(self, tmp_path):
        p = _write(tmp_path, "check_new_jsx.py",
                   "for f in root.rglob('**/*.jsx'):\n    scan(f)\n")
        assert fit.targets_js_toolchain(p) is True

    def test_css_glob_is_detected(self, tmp_path):
        p = _write(tmp_path, "check_new_css.py",
                   "list(d.glob('*.css'))\n")
        assert fit.targets_js_toolchain(p) is True

    def test_md_glob_not_detected(self, tmp_path):
        p = _write(tmp_path, "check_docs.py", "for f in d.glob('**/*.md'):\n    pass\n")
        assert fit.targets_js_toolchain(p) is False

    def test_python_glob_not_detected(self, tmp_path):
        p = _write(tmp_path, "check_py.py", "list(d.glob('*.py'))\n")
        assert fit.targets_js_toolchain(p) is False

    def test_bare_filename_mention_not_detected(self, tmp_path):
        # The classic false-positive trap: a tool that merely references a
        # .jsx path string (e.g. version bumper) must NOT be flagged.
        p = _write(tmp_path, "validate_versions.py",
                   "TARGET = 'docs/interactive/tools/cli-playground.jsx'\n"
                   "bump(TARGET)\n")
        assert fit.targets_js_toolchain(p) is False

    def test_dot_ts_not_detected(self, tmp_path):
        # .ts/.js are too ubiquitous → deliberately excluded from the signal.
        p = _write(tmp_path, "check_specs.py", "list(d.glob('*.spec.ts'))\n")
        assert fit.targets_js_toolchain(p) is False


class TestMainGate:
    """main() against a tmp lint dir and a tmp lint-exemptions.toml."""

    def _patch(self, monkeypatch, tmp_path, entries):
        lint_dir = tmp_path / "lint"
        lint_dir.mkdir(exist_ok=True)
        monkeypatch.setattr(fit, "LINT_DIR", lint_dir)
        monkeypatch.setattr(fit, "REPO_ROOT", tmp_path)
        body = "".join(
            f'[[exemption]]\nlint = "lint-toolchain-fit"\n'
            f'path = "scripts/tools/lint/{name}"\nreason = "{reason}"\n\n'
            for name, reason in entries.items())
        (tmp_path / "lint-exemptions.toml").write_text(body, encoding="utf-8")
        return lint_dir

    def test_new_unjustified_jsx_lint_fails(self, tmp_path, monkeypatch, capsys):
        d = self._patch(monkeypatch, tmp_path, {})
        _write(d, "check_reinvented.py", "root.rglob('*.jsx')\n")
        assert fit.main() == 1
        out = capsys.readouterr().out
        assert "check_reinvented.py" in out
        assert "lint-policy.md" in out and "lint-exemptions.toml" in out

    def test_grandfathered_jsx_lint_passes(self, tmp_path, monkeypatch):
        d = self._patch(monkeypatch, tmp_path,
                        {"check_reinvented.py": "justified: cross-file registry parity"})
        _write(d, "check_reinvented.py", "root.rglob('*.jsx')\n")
        assert fit.main() == 0

    def test_an_entry_for_another_lint_does_not_cover_it(self, tmp_path, monkeypatch):
        d = self._patch(monkeypatch, tmp_path, {"check_other.py": "a reviewed reason"})
        _write(d, "check_reinvented.py", "root.rglob('*.jsx')\n")
        _write(d, "check_other.py", "root.rglob('*.css')\n")
        assert fit.main() == 1

    def test_md_lint_never_gates(self, tmp_path, monkeypatch):
        d = self._patch(monkeypatch, tmp_path, {})
        _write(d, "check_docs.py", "d.glob('*.md')\n")
        assert fit.main() == 0

    def test_entry_for_a_lint_the_detector_no_longer_matches_is_stale(
            self, tmp_path, monkeypatch, capsys):
        # The file is still there but globs no JS any more: the entry excuses
        # nothing, so it must go (the old ALLOWLIST only caught a missing file).
        d = self._patch(monkeypatch, tmp_path, {"check_moved_on.py": "once parsed jsx"})
        _write(d, "check_moved_on.py", "d.glob('*.md')\n")
        assert fit.main() == 1
        assert "check_moved_on.py" in capsys.readouterr().out

    def test_a_broken_exemption_file_is_rc_2(self, tmp_path, monkeypatch):
        self._patch(monkeypatch, tmp_path, {})
        (tmp_path / "lint-exemptions.toml").write_text("not = [toml", encoding="utf-8")
        assert fit.main() == 2

    def test_scope_is_the_files_the_detector_reads(self):
        assert fit.in_exemption_scope("scripts/tools/lint/check_jsx_linecount.py")
        assert not fit.in_exemption_scope("scripts/tools/lint/check_lint_toolchain_fit.py")
        assert not fit.in_exemption_scope("scripts/tools/lint/_lint_helpers.py")
        assert not fit.in_exemption_scope("scripts/tools/dx/check_x.py")


class TestLiveTreeClean:
    """The real scripts/tools/lint/ tree must pass: every JS-globbing lint is
    allowlisted with a reason (grandfathered), no new un-justified ones."""

    def test_live_tree_passes(self):
        assert fit.main() == 0


class TestCommandLine:
    """#3579: the process enters through `_lib_exitcodes.run(_cli)`, which
    calls with no arguments — `_cli` must still hand `main` the command line
    (`main()` alone parses none, for the in-process tests above)."""

    def _run(self, *args):
        import subprocess
        return subprocess.run(
            [sys.executable, str(Path(_LINT_DIR) / "check_lint_toolchain_fit.py"), *args],
            capture_output=True, text=True, encoding="utf-8", timeout=60)

    def test_a_flag_on_the_command_line_is_read(self):
        proc = self._run("--list")
        assert proc.returncode == 0, proc.stderr
        assert "[allowlisted]" in proc.stdout and "OK:" not in proc.stdout, proc.stdout

    def test_an_unknown_flag_is_a_caller_error(self):
        proc = self._run("--no-such-flag")
        assert proc.returncode == 2, (proc.stdout, proc.stderr)
        assert "unrecognized arguments: --no-such-flag" in proc.stderr
