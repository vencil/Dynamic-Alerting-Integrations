"""check_datools_version_literals: no hardcoded vX.Y.Z in what da-tools ships."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "tools" / "lint" / "check_datools_version_literals.py"
sys.path.insert(0, str(SCRIPT.parent))

import check_datools_version_literals as lint  # noqa: E402

#: The allowlist only shrinks. Lower this when an entry goes; raising it is
#: the edit a reviewer has to agree to.
ALLOWLIST_CEILING = 6


def test_the_allowlist_never_grows():
    assert len(lint.ALLOWLIST) <= ALLOWLIST_CEILING, (
        "ALLOWLIST grew: read the version from where it is kept instead of "
        "spelling it, or raise ALLOWLIST_CEILING here with the reason")


def test_every_entry_names_a_shipped_file():
    files = set(lint.scope())
    assert {p for p, _ in lint.ALLOWLIST} <= files


@pytest.mark.parametrize("source, expected", [
    ('X = "v2.3.0"\n', ["v2.3.0"]),
    ('def f(v):\n    return f"look for {v} when v2.8.0 ships"\n', ["v2.8.0"]),
    ('f(platform_version="v1.2.3-rc1")\n', ["v1.2.3"]),
    ('"""Since v2.8.0 the module docstring is history."""\n', []),
    ('def f():\n    """Added in v2.1.0."""\n', []),
    ('# v2.8.0 in a comment\nX = 1\n', []),
    ('X = "2.3.0"  # a bare semver is not the v-prefixed form\n', []),
])
def test_scan_source(source, expected):
    assert [f.literal for f in lint.scan_source(source, "x.py")] == expected


def test_a_finding_the_allowlist_does_not_name_is_loose():
    f = lint.Finding("a.py", 3, "v2.3.0")
    loose, problems = lint.judge([f], {})
    assert loose == [f] and problems == []


def test_a_file_entry_covers_every_literal_in_it():
    fs = [lint.Finding("a.py", 1, "v1.0.0"), lint.Finding("a.py", 2, "v9.9.9")]
    assert lint.judge(fs, {("a.py", "*"): "data"}) == ([], [])


def test_a_stale_or_unexplained_entry_is_a_problem():
    _loose, problems = lint.judge([], {("a.py", "v1.0.0"): "why", ("b.py", "*"): " "})
    assert any("a.py" in p and "no longer found" in p for p in problems)
    assert any("b.py" in p and "no reason" in p for p in problems)


def test_the_shipped_tree_is_clean():
    proc = subprocess.run([sys.executable, str(SCRIPT), "--ci"], cwd=REPO_ROOT,
                          capture_output=True, text=True, encoding="utf-8",
                          timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr
