"""Unit tests for detect_sed_damage.py (PR-portal-6).

Covers two layers:
  1. Detection logic (NUL bytes appearing, >50% shrink)
  2. The one-shot exemption: SED_DAMAGE_ALLOW_SHRINK names the paths whose
     shrink THIS commit allows (#5021; replaced the `.sed-damage-allowlist`
     file, whose entries outlived their refactors).

Implementation isolates check_file() from git: pass head_content via
monkeypatched get_head_content() so tests are hermetic.
"""
from __future__ import annotations

from pathlib import Path

import pytest


import detect_sed_damage  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def fake_head(monkeypatch):
    """Stub `get_head_content` to return a chosen byte string."""
    holder: dict[str, bytes | None] = {"value": b""}

    def _stub(_path):
        return holder["value"]

    monkeypatch.setattr(detect_sed_damage, "get_head_content", _stub)
    return holder


def _write(tmp_path, name, content_bytes):
    f = tmp_path / name
    f.write_bytes(content_bytes)
    return str(f)


# ---------------------------------------------------------------------------
# Existing behaviour — NUL bytes + truncation detection
# ---------------------------------------------------------------------------


class TestNulByteDetection:
    def test_new_nul_byte_flagged(self, tmp_path, fake_head):
        fake_head["value"] = b"clean content " * 20  # 280 bytes, no NULs
        path = _write(tmp_path, "f.txt", b"corrupted\x00content " * 20)
        issues = detect_sed_damage.check_file(path, allowlist=set())
        assert any("NUL bytes detected" in i for i in issues)

    def test_existing_nul_byte_not_flagged(self, tmp_path, fake_head):
        fake_head["value"] = b"binary\x00data " * 20
        path = _write(tmp_path, "f.bin", b"binary\x00more " * 20)
        issues = detect_sed_damage.check_file(path, allowlist=set())
        assert not any("NUL bytes detected" in i for i in issues)


class TestTruncationDetection:
    def test_50pct_shrink_flagged(self, tmp_path, fake_head):
        fake_head["value"] = b"a" * 1000
        path = _write(tmp_path, "f.txt", b"a" * 200)  # 20% of HEAD
        issues = detect_sed_damage.check_file(path, allowlist=set())
        assert any("truncated" in i for i in issues)

    def test_30pct_shrink_not_flagged(self, tmp_path, fake_head):
        fake_head["value"] = b"a" * 1000
        path = _write(tmp_path, "f.txt", b"a" * 700)  # 70% of HEAD
        issues = detect_sed_damage.check_file(path, allowlist=set())
        assert not any("truncated" in i for i in issues)

    def test_small_files_skipped(self, tmp_path, fake_head):
        """Files <100 bytes in HEAD don't trigger the shrink check."""
        fake_head["value"] = b"tiny"
        path = _write(tmp_path, "f.txt", b"x")  # 25% but <100B HEAD
        issues = detect_sed_damage.check_file(path, allowlist=set())
        assert not any("truncated" in i for i in issues)

    def test_new_file_no_head_no_check(self, tmp_path, fake_head):
        """File missing from HEAD → no truncation check (treated as new)."""
        fake_head["value"] = None
        path = _write(tmp_path, "f.txt", b"new content")
        issues = detect_sed_damage.check_file(path, allowlist=set())
        assert not any("truncated" in i for i in issues)


# ---------------------------------------------------------------------------
# Per-run exemption (check_file's allowlist argument)
# ---------------------------------------------------------------------------


class TestAllowlistExemption:
    def test_allowlisted_path_skips_truncation_check(self, tmp_path, fake_head):
        """The whole point of the allowlist: legitimate large refactor
        shrinks a file >50% without firing the heuristic.
        """
        fake_head["value"] = b"a" * 1000
        path_str = _write(tmp_path, "shim.jsx", b"a" * 100)  # 10% of HEAD
        # Allowlist uses path-string match (the way pre-commit passes
        # paths to the script — relative to repo root). Use the literal
        # path the test passed in.
        normalized = path_str.replace("\\", "/")
        issues = detect_sed_damage.check_file(
            path_str, allowlist={normalized}
        )
        assert not any("truncated" in i for i in issues)

    def test_allowlist_does_not_suppress_nul_bytes(self, tmp_path, fake_head):
        """NUL bytes are ALWAYS damage — allowlist must not silence
        them even if path is exempted from the truncation check.
        """
        fake_head["value"] = b"clean content " * 20  # no NULs
        path_str = _write(tmp_path, "shim.jsx", b"data\x00more " * 20)
        normalized = path_str.replace("\\", "/")
        issues = detect_sed_damage.check_file(
            path_str, allowlist={normalized}
        )
        assert any("NUL bytes" in i for i in issues)

    def test_non_allowlisted_path_still_flagged(self, tmp_path, fake_head):
        """Allowlist is per-path — adding `a.jsx` does not exempt `b.jsx`."""
        fake_head["value"] = b"a" * 1000
        path_str = _write(tmp_path, "other.jsx", b"a" * 100)  # 10%
        # Allowlist contains a different path.
        issues = detect_sed_damage.check_file(
            path_str, allowlist={"some/other/file.jsx"}
        )
        assert any("truncated" in i for i in issues)

    def test_empty_allowlist_default_behaviour(self, tmp_path, fake_head):
        fake_head["value"] = b"a" * 1000
        path_str = _write(tmp_path, "f.jsx", b"a" * 100)
        issues = detect_sed_damage.check_file(path_str, allowlist=set())
        assert any("truncated" in i for i in issues)


# ---------------------------------------------------------------------------
# SED_DAMAGE_ALLOW_SHRINK parsing (#5021)
# ---------------------------------------------------------------------------


class TestAllowedShrinks:
    def test_unset_or_empty_allows_nothing(self):
        assert detect_sed_damage.allowed_shrinks({}) == set()
        assert detect_sed_damage.allowed_shrinks({"SED_DAMAGE_ALLOW_SHRINK": " , "}) == set()

    def test_comma_and_space_separated(self):
        env = {"SED_DAMAGE_ALLOW_SHRINK": "a/b.jsx, c/d.js  e.md"}
        assert detect_sed_damage.allowed_shrinks(env) == {"a/b.jsx", "c/d.js", "e.md"}

    def test_windows_separator_and_dot_slash_normalized(self):
        env = {"SED_DAMAGE_ALLOW_SHRINK": "docs\\foo\\bar.jsx,./x/y.py"}
        assert detect_sed_damage.allowed_shrinks(env) == {"docs/foo/bar.jsx", "x/y.py"}

    def test_default_reads_the_process_environment(self, monkeypatch):
        monkeypatch.setenv("SED_DAMAGE_ALLOW_SHRINK", "p/q.md")
        assert detect_sed_damage.allowed_shrinks() == {"p/q.md"}


class TestMainUsesTheEnvironment:
    """End to end through main(): the variable, and nothing on disk, decides."""

    def _shrunk(self, tmp_path, monkeypatch, fake_head, content=b"a" * 100):
        fake_head["value"] = b"a" * 1000
        monkeypatch.chdir(tmp_path)
        (tmp_path / "shim.jsx").write_bytes(content)
        return "shim.jsx"

    def test_shrink_blocked_without_the_variable(self, tmp_path, monkeypatch, fake_head,
                                                 capsys, cli_argv):
        monkeypatch.delenv("SED_DAMAGE_ALLOW_SHRINK", raising=False)
        rel = self._shrunk(tmp_path, monkeypatch, fake_head)
        cli_argv("detect_sed_damage.py", rel)
        assert detect_sed_damage.main() == 1
        out = capsys.readouterr().out
        assert "SED_DAMAGE_ALLOW_SHRINK=shim.jsx git commit" in out

    def test_shrink_allowed_for_the_named_path(self, tmp_path, monkeypatch, fake_head,
                                               cli_argv):
        monkeypatch.setenv("SED_DAMAGE_ALLOW_SHRINK", "shim.jsx")
        rel = self._shrunk(tmp_path, monkeypatch, fake_head)
        cli_argv("detect_sed_damage.py", rel)
        assert detect_sed_damage.main() == 0

    def test_nul_bytes_still_blocked_for_the_named_path(self, tmp_path, monkeypatch,
                                                        fake_head, cli_argv):
        monkeypatch.setenv("SED_DAMAGE_ALLOW_SHRINK", "shim.jsx")
        rel = self._shrunk(tmp_path, monkeypatch, fake_head, b"a\x00" * 50)
        cli_argv("detect_sed_damage.py", rel)
        assert detect_sed_damage.main() == 1


def test_no_file_based_allowlist_comes_back():
    """A file-based list outlives its refactor and then hides real truncation
    of the same file (#5021): the guard reads only the environment."""
    root = Path(detect_sed_damage.__file__).resolve().parents[3]
    assert not (root / ".sed-damage-allowlist").exists()
    assert not hasattr(detect_sed_damage, "load_allowlist")
