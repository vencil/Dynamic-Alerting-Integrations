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

import _lint_exemptions  # noqa: E402

LINT = "datools-version-literals"

#: The entries in lint-exemptions.toml only shrink. Pinned exactly: deleting
#: one must lower this too (else the freed slot is a silent licence for a new
#: entry); raising it is the edit a reviewer has to agree to.
EXEMPTION_CEILING = 11


def _live():
    return [e for e in _lint_exemptions.load_exemptions(REPO_ROOT) if e.lint == LINT]


def _ex(*entries):
    return _lint_exemptions.LintExemptions(LINT, scope="full", entries=[
        _lint_exemptions.Exemption(lint=LINT, path=p, match=m, reason="why")
        for p, m in entries])


def test_the_exemption_count_is_pinned():
    assert len(_live()) == EXEMPTION_CEILING, (
        "lint-exemptions.toml changed its datools-version-literals entries: when "
        "one went, lower EXEMPTION_CEILING to match; when one was added, read the "
        "version from where it is kept instead, or raise EXEMPTION_CEILING here "
        "with the reason")


def test_every_entry_names_a_scanned_file():
    files = set(lint.scope())
    assert {e.path for e in _live()} <= files


def test_a_generated_file_is_out_of_scope_and_named_with_a_reason():
    for rel, why in lint.GENERATED_FILES.items():
        assert rel not in lint.scope() and not lint.in_exemption_scope(rel)
        assert (REPO_ROOT / rel).is_file() and len(why) >= 40, rel


@pytest.mark.parametrize("source, expected", [
    ('X = "v2.3.0"\n', ["v2.3.0"]),
    ('def f(v):\n    return f"look for {v} when v2.8.0 ships"\n', ["v2.8.0"]),
    ('f(platform_version="v1.2.3-rc1")\n', ["v1.2.3"]),
    ('"""Since v2.8.0 the module docstring is history."""\n', []),
    # A module docstring the module prints (``epilog=__doc__``) is read.
    ('"""Available since v2.8.0."""\nArgumentParser(epilog=__doc__)\n', ["v2.8.0"]),
    ('"""Since v2.8.0."""\nP(description=__doc__.split("\\n\\n")[0])\n', ["v2.8.0"]),
    # The same literal twice is two occurrences.
    ('X = "v1.0.0 to v1.0.0"\n', ["v1.0.0", "v1.0.0"]),
    ('def f():\n    """Added in v2.1.0."""\n', []),
    ('# v2.8.0 in a comment\nX = 1\n', []),
    ('X = "2.3.0"  # a bare semver is not the v-prefixed form\n', []),
])
def test_scan_source(source, expected):
    assert [f.literal for f in lint.scan_source(source, "x.py")] == expected


def test_each_occurrence_carries_its_own_source_line():
    src = 'X = ("a v1.0.0 b\\n"\n     "c v1.0.0 d")\n'
    assert {f.text for f in lint.scan_source(src, "a.py")} == {
        'X = ("a v1.0.0 b\\n"', '"c v1.0.0 d")'}


def test_an_occurrence_spelled_across_an_escape_is_unplaced():
    # \x76 is "v": the value has the version, no source line spells it.
    src = 'X = "\\x761.0.0"\n'
    (f,) = lint.scan_source(src, "a.py")
    assert f.literal == "v1.0.0" and f.text == ""
    assert _ex(("a.py", "x76")).exempt(f.path, f.text) is None


def test_two_occurrences_on_one_line_are_unplaced():
    """An entry names a line, so a line with two versions cannot be excused:
    one entry would otherwise let the second through."""
    src = 'A = ("keep v2.9.0 " "v2.9.0")\n'
    fs = lint.scan_source(src, "a.py")
    assert [f.text for f in fs] == ["", ""]
    ex = _ex(("a.py", "keep v2.9.0"))
    assert not any(ex.exempt(f.path, f.text) for f in fs)


def test_main_a_second_occurrence_on_the_excused_line_is_reported(tmp_path, monkeypatch):
    assert _main(tmp_path, monkeypatch, {"a.py": 'A = ("keep v2.9.0 " "v2.9.0")\n'},
                 _entry("keep v2.9.0")) == 1


def test_an_entry_excuses_its_line_only():
    src = 'A = "keep v2.9.0 here"\nB = "new v2.9.0 there"\n'
    keep, new = lint.scan_source(src, "a.py")
    ex = _ex(("a.py", "keep v2.9.0"))
    assert ex.exempt(keep.path, keep.text) and not ex.exempt(new.path, new.text)


def _main(tmp_path, monkeypatch, files, toml):
    for rel, body in files.items():
        (tmp_path / rel).write_text(body, encoding="utf-8")
    (tmp_path / "lint-exemptions.toml").write_text(toml, encoding="utf-8")
    monkeypatch.setattr(lint, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(lint, "scope", lambda: sorted(files))
    monkeypatch.setattr(sys, "argv", ["check_datools_version_literals", "--ci"])
    return lint.main()


def _entry(match):
    return (f'[[exemption]]\nlint = "{LINT}"\npath = "a.py"\n'
            f'match = "{match}"\nreason = "a reviewed reason"\n')


def test_main_an_excused_literal_passes(tmp_path, monkeypatch):
    assert _main(tmp_path, monkeypatch, {"a.py": 'A = "keep v2.9.0"\n'},
                 _entry("keep v2.9.0")) == 0


def test_main_a_second_occurrence_is_reported(tmp_path, monkeypatch, capsys):
    rc = _main(tmp_path, monkeypatch,
               {"a.py": 'A = "keep v2.9.0"\nB = "also v2.9.0"\n'}, _entry("keep v2.9.0"))
    assert rc == 1 and "a.py:2" in capsys.readouterr().out


def test_main_an_entry_whose_line_has_no_finding_is_stale(tmp_path, monkeypatch, capsys):
    # The line is still there, but as a comment: nothing a tool prints.
    rc = _main(tmp_path, monkeypatch, {"a.py": '# keep v2.9.0\nA = 1\n'},
               _entry("keep v2.9.0"))
    assert rc == 1 and "no longer match any finding" in capsys.readouterr().out


def test_main_a_broken_exemption_file_is_rc_2(tmp_path, monkeypatch):
    assert _main(tmp_path, monkeypatch, {"a.py": "A = 1\n"}, "not = [toml") == 2


def test_the_shipped_tree_is_clean():
    proc = subprocess.run([sys.executable, str(SCRIPT), "--ci"], cwd=REPO_ROOT,
                          capture_output=True, text=True, encoding="utf-8",
                          timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr
