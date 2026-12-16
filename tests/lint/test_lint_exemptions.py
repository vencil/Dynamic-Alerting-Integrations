"""lint-exemptions.toml: its schema, how an entry covers a finding, and what
keeps the file from drifting (#4887).

`_lint_exemptions.py` is the reader every lint shares; `check_lint_exemptions.py`
is the hook that checks each entry against the tree.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "tools" / "lint"))
sys.path.insert(0, str(REPO_ROOT / "scripts" / "tools"))

import _lint_exemptions as lx  # noqa: E402
import check_lint_exemptions as chk  # noqa: E402

GOOD = '''
[[exemption]]
lint = "codename-gate"
path = "docs/a.md"
match = "TD-42"
reason = "quoted as history in the ADR"

[[exemption]]
lint = "codename-gate"
path = "docs/b.md"
reason = "whole file is the glossary of old names"
tracking = 4887
'''


def _one(**kw) -> str:
    fields = {"lint": '"x-lint"', "path": '"a/b.md"', "reason": '"because"'}
    fields.update(kw)
    body = "\n".join(f"{k} = {v}" for k, v in fields.items() if v is not None)
    return f"[[exemption]]\n{body}\n"


# --- schema ---------------------------------------------------------------

def test_a_valid_file_parses_in_order():
    got = lx.parse_exemptions(GOOD)
    assert [(e.path, e.match, e.tracking) for e in got] == [
        ("docs/a.md", "TD-42", None), ("docs/b.md", None, 4887)]


def test_an_empty_file_is_no_exemptions():
    assert lx.parse_exemptions("# nothing yet\n") == ()


@pytest.mark.parametrize("text,why", [
    ("[[exemption]\n", "not valid TOML"),
    ("title = 'x'\n", "only [[exemption]]"),
    ("[exemption]\nlint = 'a'\n", "use [[exemption]]"),
    (_one(owner='"me"'), "unknown key"),
    (_one(reason=None), "missing required"),
    (_one(lint="3"), "must be a string"),
    (_one(lint='"Codename_Gate"'), "kebab-case"),
    (_one(path='"/abs/a.md"'), "repo-relative"),
    (_one(path='"a\\\\b.md"'), "repo-relative"),
    (_one(path='"a/../b.md"'), "plain file path"),
    (_one(path='"./a.md"'), "plain file path"),
    (_one(path='"docs/*.md"'), "not a pattern"),
    (_one(path='" a.md"'), "surrounding spaces"),
    (_one(match='"  "'), "match must be"),
    (_one(match='"a\\nb"'), "match must be"),
    (_one(reason='""'), "visible text"),
    (_one(reason='"\\u200b\\u3164 "'), "visible text"),
    (_one(reason='"two\\nlines"'), "visible text"),
    (_one(reason='"<why this is legitimate>"'), "placeholder"),
    (_one(tracking="true"), "positive issue number"),
    (_one(tracking="0"), "positive issue number"),
    (_one(tracking='"4887"'), "positive issue number"),
], ids=lambda v: v if isinstance(v, str) and len(v) < 30 else None)
def test_the_schema_refuses(text, why):
    with pytest.raises(lx.ExemptionFileError, match=re.escape(why)):
        lx.parse_exemptions(text)


def test_duplicates_are_refused():
    with pytest.raises(lx.ExemptionFileError, match="duplicate"):
        lx.parse_exemptions(_one() + _one(reason='"other"'))


def test_entries_out_of_order_are_refused():
    with pytest.raises(lx.ExemptionFileError, match="sorted"):
        lx.parse_exemptions(_one(path='"b.md"') + _one(path='"a.md"'))


def test_a_missing_file_is_an_error_not_an_empty_list(tmp_path):
    with pytest.raises(lx.ExemptionFileError, match="cannot read"):
        lx.load_exemptions(tmp_path)


def test_the_committed_file_parses():
    lx.load_exemptions(REPO_ROOT)


# --- covering findings ----------------------------------------------------

ENTRIES = lx.parse_exemptions(GOOD)


def test_match_is_a_substring_of_the_finding_text_in_that_exact_file():
    ex = lx.LintExemptions("codename-gate", entries=ENTRIES)
    assert ex.exempt("docs/a.md", "see TD-42 for the history").match == "TD-42"
    assert ex.exempt("docs/a.md", "see TD-43") is None
    assert ex.exempt("docs/a.md.bak", "TD-42") is None
    assert ex.exempt("other/docs/a.md", "TD-42") is None


def test_no_match_covers_every_finding_in_the_file():
    ex = lx.LintExemptions("codename-gate", entries=ENTRIES)
    assert ex.exempt("docs/b.md", "anything").path == "docs/b.md"


def test_another_lints_entries_cover_nothing():
    ex = lx.LintExemptions("codename-leak", entries=ENTRIES)
    assert ex.exempt("docs/a.md", "TD-42") is None
    assert ex.exempt("docs/b.md", "x") is None


def test_unmatched_reports_only_files_the_run_read_whole():
    ex = lx.LintExemptions("codename-gate", entries=ENTRIES)
    ex.exempt("docs/b.md", "x")
    assert ex.unmatched(["docs/a.md", "docs/b.md"]) == [ENTRIES[0]]
    # A diff-only run never read docs/a.md whole: no verdict on its entry.
    assert ex.unmatched(["docs/b.md"]) == []
    assert ex.used == [ENTRIES[1]]


def test_the_default_entries_are_the_committed_file(monkeypatch):
    monkeypatch.setattr(lx, "load_exemptions", lambda root: ENTRIES)
    assert lx.LintExemptions("codename-gate").exempt("docs/a.md", "TD-42")


# --- check_lint_exemptions: entries against the tree ----------------------

def _read(files):
    def read(rel):
        if rel not in files:
            raise OSError(rel)
        return files[rel]
    return read


def test_an_entry_for_a_lint_nobody_consumes_is_a_violation():
    found = chk.problems(ENTRIES, {"codename-leak": ["x.py"]},
                         {"docs/a.md", "docs/b.md"}, _read({"docs/a.md": "TD-42"}))
    assert len(found) == 2 and all("no lint reads exemptions" in f for f in found)


def test_an_untracked_path_is_a_violation():
    found = chk.problems(ENTRIES, {"codename-gate": ["x.py"]}, {"docs/a.md"},
                         _read({"docs/a.md": "TD-42"}))
    assert found == [f"{ENTRIES[1].describe()}: path is not a tracked file — delete the "
                     "entry or point it at the file's new path"]


def test_a_match_no_longer_in_the_file_is_a_violation():
    found = chk.problems(ENTRIES, {"codename-gate": ["x.py"]}, {"docs/a.md", "docs/b.md"},
                         _read({"docs/a.md": "TD-43 only"}))
    assert len(found) == 1 and "match no longer occurs" in found[0]


def test_live_entries_pass():
    assert chk.problems(ENTRIES, {"codename-gate": ["x.py"]}, {"docs/a.md", "docs/b.md"},
                        _read({"docs/a.md": "x TD-42 y"})) == []


CONSUMER_SRC = '''
from _lint_exemptions import LintExemptions
import _lint_exemptions as lx
a = LintExemptions("codename-gate")
b = lx.LintExemptions("iac-vibe-rules", entries=())
'''


def test_consumers_are_found_by_their_literal_name():
    assert chk.consumer_names({"s.py": CONSUMER_SRC}) == {
        "codename-gate": ["s.py"], "iac-vibe-rules": ["s.py"]}


def test_a_non_literal_name_is_reported_so_no_consumer_hides():
    src = "NAME = 'x'\nLintExemptions(NAME)\n"
    assert chk.non_literal_consumers({"s.py": src}) == ["s.py:2"]
    assert chk.consumer_names({"s.py": src}) == {}


def _git_repo(tmp_path, toml: str, files: dict) -> Path:
    for rel, text in {**files, lx.EXEMPTIONS_FILE: toml}.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, timeout=30)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True, timeout=30)
    return tmp_path


def test_main_is_rc1_under_ci_for_a_stale_entry(tmp_path, capsys):
    root = _git_repo(tmp_path, GOOD, {
        "scripts/tools/lint/check_x.py": 'LintExemptions("codename-gate")\n',
        "docs/a.md": "nothing here\n", "docs/b.md": "x\n"})
    assert chk.main(["--ci", "--root", str(root)]) == 1
    assert "match no longer occurs" in capsys.readouterr().out
    assert chk.main(["--root", str(root)]) == 0


def test_main_is_rc0_when_every_entry_is_live(tmp_path):
    root = _git_repo(tmp_path, GOOD, {
        "scripts/tools/lint/check_x.py": 'LintExemptions("codename-gate")\n',
        "docs/a.md": "TD-42\n", "docs/b.md": "x\n"})
    assert chk.main(["--ci", "--root", str(root)]) == 0


def test_main_is_rc2_for_a_broken_file(tmp_path, capsys):
    root = _git_repo(tmp_path, _one(reason='""'), {})
    assert chk.main(["--ci", "--root", str(root)]) == 2
    assert "visible text" in capsys.readouterr().err


def test_main_is_rc2_for_a_hidden_consumer(tmp_path, capsys):
    root = _git_repo(tmp_path, "", {"scripts/tools/lint/check_x.py": "LintExemptions(N)\n"})
    assert chk.main(["--ci", "--root", str(root)]) == 2
    assert "string literal" in capsys.readouterr().err


def test_the_committed_file_is_live():
    assert chk.main(["--ci"]) == 0
