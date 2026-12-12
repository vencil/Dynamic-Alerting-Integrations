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

#: The allowlist only shrinks. Pinned exactly: deleting an entry must lower
#: this too (else the freed slot is a silent licence for a new entry);
#: raising it is the edit a reviewer has to agree to.
ALLOWLIST_CEILING = 6


def test_the_allowlist_size_is_pinned():
    assert len(lint.ALLOWLIST) == ALLOWLIST_CEILING, (
        "ALLOWLIST changed size: when an entry went, lower ALLOWLIST_CEILING to "
        "match; when one was added, read the version from where it is kept "
        "instead, or raise ALLOWLIST_CEILING here with the reason")


def test_every_entry_names_a_shipped_file():
    files = set(lint.scope())
    assert {p for p, _ in lint.ALLOWLIST} <= files


@pytest.mark.parametrize("source, expected", [
    ('X = "v2.3.0"\n', ["v2.3.0"]),
    ('def f(v):\n    return f"look for {v} when v2.8.0 ships"\n', ["v2.8.0"]),
    ('f(platform_version="v1.2.3-rc1")\n', ["v1.2.3"]),
    ('"""Since v2.8.0 the module docstring is history."""\n', []),
    # A module docstring the module prints (``epilog=__doc__``) is read.
    ('"""Available since v2.8.0."""\nArgumentParser(epilog=__doc__)\n', ["v2.8.0"]),
    ('"""Since v2.8.0."""\nP(description=__doc__.split("\\n\\n")[0])\n', ["v2.8.0"]),
    # The same literal twice is two occurrences (the count pins both).
    ('X = "v1.0.0 to v1.0.0"\n', ["v1.0.0", "v1.0.0"]),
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
    assert lint.judge(fs, {("a.py", "*"): (None, "data")}) == ([], [])


def test_an_entry_covers_exactly_its_count():
    one = [lint.Finding("a.py", 1, "v2.9.0")]
    assert lint.judge(one, {("a.py", "v2.9.0"): (1, "why")}) == ([], [])


def test_one_more_occurrence_than_the_count_is_loose():
    """A new line spelling an allowlisted literal is not covered by it."""
    fs = [lint.Finding("a.py", 1, "v2.9.0"), lint.Finding("a.py", 40, "v2.9.0")]
    loose, problems = lint.judge(fs, {("a.py", "v2.9.0"): (1, "why")})
    assert loose == fs and problems == []


def test_fewer_occurrences_than_the_count_is_a_problem():
    fs = [lint.Finding("a.py", 1, "v2.9.0")]
    loose, problems = lint.judge(fs, {("a.py", "v2.9.0"): (2, "why")})
    assert loose == []
    assert any("lower the count" in p for p in problems), problems


@pytest.mark.parametrize("entry, fragment", [
    ((None, "why"), "needs its occurrence count"),
    ((1, " "), "no reason"),
])
def test_a_malformed_literal_entry_is_a_problem(entry, fragment):
    _loose, problems = lint.judge([lint.Finding("a.py", 1, "v1.0.0")],
                                  {("a.py", "v1.0.0"): entry})
    assert any(fragment in p for p in problems), problems


def test_a_file_entry_with_a_count_is_a_problem():
    _loose, problems = lint.judge([lint.Finding("a.py", 1, "v1.0.0")],
                                  {("a.py", "*"): (1, "data")})
    assert any("takes no count" in p for p in problems), problems


def test_a_stale_or_unexplained_entry_is_a_problem():
    _loose, problems = lint.judge([], {("a.py", "v1.0.0"): (1, "why"),
                                       ("b.py", "*"): (None, " ")})
    assert any("a.py" in p and "no longer found" in p for p in problems)
    assert any("b.py" in p and "no reason" in p for p in problems)


def test_the_shipped_tree_is_clean():
    proc = subprocess.run([sys.executable, str(SCRIPT), "--ci"], cwd=REPO_ROOT,
                          capture_output=True, text=True, encoding="utf-8",
                          timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr
