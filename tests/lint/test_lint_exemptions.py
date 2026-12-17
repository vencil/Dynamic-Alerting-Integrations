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
    (_one(match='"a\\u2028b"'), "match must be"),
    (_one(match='"a\\u000bb"'), "match must be"),
    (_one(match='"abc\\u2028"'), "match must be"),
    (_one(match='"abc\\u0085"'), "match must be"),
    (_one(reason='"why\\u2029"'), "visible text"),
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
    ex = lx.LintExemptions("codename-gate", scope="full", whole_file=True, entries=ENTRIES)
    assert ex.exempt("docs/a.md", "see TD-42 for the history").match == "TD-42"
    assert ex.exempt("docs/a.md", "see TD-43") is None
    assert ex.exempt("docs/a.md.bak", "TD-42") is None
    assert ex.exempt("other/docs/a.md", "TD-42") is None


def test_no_match_covers_every_finding_in_the_file():
    ex = lx.LintExemptions("codename-gate", scope="full", whole_file=True, entries=ENTRIES)
    assert ex.exempt("docs/b.md", "anything").path == "docs/b.md"


def test_another_lints_entries_cover_nothing():
    ex = lx.LintExemptions("codename-leak", scope="diff", entries=ENTRIES)
    assert ex.exempt("docs/a.md", "TD-42") is None
    assert ex.exempt("docs/b.md", "x") is None


def test_unmatched_reports_only_files_the_run_read_whole():
    ex = lx.LintExemptions("codename-gate", scope="full", whole_file=True, entries=ENTRIES)
    ex.exempt("docs/b.md", "x")
    assert ex.unmatched(["docs/a.md", "docs/b.md"]) == [ENTRIES[0]]
    # A diff-only run never read docs/a.md whole: no verdict on its entry.
    assert ex.unmatched(["docs/b.md"]) == []
    assert ex.used == [ENTRIES[1]]


def test_the_default_entries_are_the_committed_file(monkeypatch):
    monkeypatch.setattr(lx, "load_exemptions", lambda root: ENTRIES)
    assert lx.LintExemptions("codename-gate", scope="full", whole_file=True).exempt(
        "docs/a.md", "TD-42")


def test_a_whole_file_entry_for_a_lint_with_in_file_findings_is_refused():
    with pytest.raises(lx.ExemptionFileError, match="needs match"):
        lx.LintExemptions("codename-gate", scope="full", entries=ENTRIES)


def test_scope_is_required_and_checked():
    with pytest.raises(TypeError):
        lx.LintExemptions("codename-gate", entries=())
    with pytest.raises(ValueError, match="scope"):
        lx.LintExemptions("codename-gate", scope="tree", entries=())


def test_a_match_entry_shadowed_by_a_whole_file_entry_is_refused():
    with pytest.raises(lx.ExemptionFileError, match="can never apply"):
        lx.parse_exemptions(_one(match=None) + _one(match='"m"'))


# --- check_lint_exemptions: entries against the tree ----------------------

def _read(files):
    def read(rel):
        if rel not in files:
            raise OSError(rel)
        return files[rel]
    return read


FULL = {"codename-gate": chk.Consumer(scope="full", whole_file=True, files=("x.py",))}
DIFF = {"codename-gate": chk.Consumer(scope="diff", whole_file=False, files=("x.py",))}
MATCH_ONLY = ENTRIES[:1]


def _ALL(module, path):
    return True


def test_an_entry_for_a_lint_nobody_consumes_is_a_violation():
    other = {"codename-leak": FULL["codename-gate"]}
    found = chk.problems(ENTRIES, other, {"docs/a.md", "docs/b.md"},
                         _read({"docs/a.md": "TD-42"}), _ALL)
    assert len(found) == 2 and all("no lint reads exemptions" in f for f in found)


def test_an_untracked_path_is_a_violation():
    found = chk.problems(ENTRIES, FULL, {"docs/a.md"}, _read({"docs/a.md": "TD-42"}), _ALL)
    assert found == [f"{ENTRIES[1].describe()}: path is not a tracked file — delete the "
                     "entry or point it at the file's new path"]


def test_a_match_no_longer_in_the_file_is_a_violation():
    found = chk.problems(ENTRIES, FULL, {"docs/a.md", "docs/b.md"},
                         _read({"docs/a.md": "TD-43 only"}), _ALL)
    assert len(found) == 1 and "match no longer occurs" in found[0]


def test_live_entries_pass():
    assert chk.problems(ENTRIES, FULL, {"docs/a.md", "docs/b.md"},
                        _read({"docs/a.md": "x TD-42 y"}), _ALL) == []


def test_a_match_must_name_one_place():
    tracked = {"docs/a.md"}
    assert chk.problems(MATCH_ONLY, DIFF, tracked, _read({"docs/a.md": "TD-42"}), _ALL) == []
    found = chk.problems(MATCH_ONLY, DIFF, tracked, _read({"docs/a.md": "TD-42\nTD-42"}), _ALL)
    assert len(found) == 1 and "occurs 2 times" in found[0]
    # Not relaxed for scope="full": a lint with both modes runs diff-only in
    # pre-commit, where unmatched() never sees the file.
    found = chk.problems(MATCH_ONLY, FULL, tracked, _read({"docs/a.md": "TD-42 TD-42"}), _ALL)
    assert len(found) == 1 and "occurs 2 times" in found[0]


def test_a_path_the_lint_does_not_scan_is_a_violation():
    asked = []

    def in_scope(module, path):
        asked.append((module, path))
        return path != "docs/b.md"

    found = chk.problems(ENTRIES, FULL, {"docs/a.md", "docs/b.md"},
                         _read({"docs/a.md": "TD-42"}), in_scope)
    assert found == [f"{ENTRIES[1].describe()}: codename-gate does not scan this path "
                     "(in_exemption_scope in x.py), so the entry can never cover a "
                     "finding — delete it"]
    # The lint's own module is asked, for each entry's path.
    assert asked == [("x.py", "docs/a.md"), ("x.py", "docs/b.md")]


def test_a_path_any_declaring_module_scans_is_in_scope():
    two = {"codename-gate": chk.Consumer(scope="diff", whole_file=False,
                                         files=("x.py", "y.py"))}
    found = chk.problems(MATCH_ONLY, two, {"docs/a.md"}, _read({"docs/a.md": "TD-42"}),
                         lambda module, path: module == "y.py")
    assert found == []


def test_a_whole_file_entry_needs_a_whole_file_lint():
    found = chk.problems(ENTRIES, DIFF, {"docs/a.md", "docs/b.md"},
                         _read({"docs/a.md": "TD-42"}), _ALL)
    assert len(found) == 1 and "needs match" in found[0]


CONSUMER_SRC = '''
from _lint_exemptions import LintExemptions
from _lint_exemptions import LintExemptions as LE
import _lint_exemptions as lx
a = LintExemptions("codename-gate", scope="full", whole_file=True)
b = lx.LintExemptions("iac-vibe-rules", scope="full")
c = LE(lint="repo-name", scope="diff")
def f(ex: LintExemptions) -> LE:
    return ex.unmatched([])
def in_exemption_scope(rel):
    return True
'''
SCOPE_DEF = "def in_exemption_scope(rel):\n    return True\n"


def test_consumers_and_their_declarations_are_read():
    found, errors = chk.scan_consumers({"s.py": CONSUMER_SRC})
    assert errors == []
    assert found == {
        "codename-gate": chk.Consumer("full", True, ("s.py",)),
        "iac-vibe-rules": chk.Consumer("full", False, ("s.py",)),
        "repo-name": chk.Consumer("diff", False, ("s.py",)),
    }


@pytest.mark.parametrize("src,why", [
    ("NAME = 'x'\nLintExemptions(NAME, scope='diff')\n", "must be literals"),
    ("LintExemptions(3, scope='diff')\n", "string literal"),
    ("LintExemptions('x')\n", "scope must be"),
    ("LintExemptions('x', scope=S)\n", "must be literals"),
    ("LintExemptions('x', scope='diff', whole_file=1)\n", "True or False"),
    ("LintExemptions('x', scope='full')\n", "never calls .unmatched"),
    ("f = LintExemptions\nf('x', scope='diff')\n", "other than as a direct call"),
    ("import m\ng = m.LintExemptions\n", "other than as a direct call"),
    ("from m import LintExemptions as LE\nh = LE\n", "other than as a direct call"),
    ("LintExemptions('x', scope='diff')\nLintExemptions('x', scope='diff', whole_file=True)\n",
     "declared differently"),
], ids=["name-var", "name-int", "no-scope", "scope-var", "whole-int", "full-no-unmatched",
        "alias-name", "alias-attr", "alias-import-as", "two-declarations"])
def test_a_call_site_that_cannot_be_read_is_an_error(src, why):
    _, errors = chk.scan_consumers({"s.py": src + SCOPE_DEF})
    assert errors and why in errors[0]


@pytest.mark.parametrize("src", [
    "LintExemptions('x', scope='diff')\n",
    # Only a top-level function is the module's answer: one nested in a class
    # or another function is not what the checker imports.
    "LintExemptions('x', scope='diff')\nclass C:\n    def in_exemption_scope(rel):\n"
    "        return True\n",
    "LintExemptions('x', scope='diff')\ndef g():\n    def in_exemption_scope(rel):\n"
    "        return True\n",
    "LintExemptions('x', scope='diff')\nin_exemption_scope = len\n",
], ids=["none", "method", "nested", "assigned"])
def test_a_consumer_without_a_scope_function_is_an_error(src):
    _, errors = chk.scan_consumers({"s.py": src})
    assert errors and "defines no top-level in_exemption_scope" in errors[0]


def _git_repo(tmp_path, toml: str, files: dict) -> Path:
    for rel, text in {**files, lx.EXEMPTIONS_FILE: toml}.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, timeout=30)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True, timeout=30)
    return tmp_path


def _consumer(scope_body: str = "return True") -> str:
    """A lint module the checker can both read and import."""
    return ('def main():\n'
            '    LintExemptions("codename-gate", scope="full", whole_file=True).unmatched([])\n'
            f'def in_exemption_scope(rel):\n    {scope_body}\n')


def test_main_is_rc1_under_ci_for_a_stale_entry(tmp_path, capsys):
    root = _git_repo(tmp_path, GOOD, {
        "scripts/tools/lint/check_x.py": _consumer(),
        "docs/a.md": "nothing here\n", "docs/b.md": "x\n"})
    assert chk.main(["--ci", "--root", str(root)]) == 1
    assert "match no longer occurs" in capsys.readouterr().out
    assert chk.main(["--root", str(root)]) == 0


def test_main_is_rc0_when_every_entry_is_live(tmp_path):
    root = _git_repo(tmp_path, GOOD, {
        "scripts/tools/lint/check_x.py": _consumer(),
        "docs/a.md": "TD-42\n", "docs/b.md": "x\n"})
    assert chk.main(["--ci", "--root", str(root)]) == 0


def test_main_asks_the_lint_module_its_scope(tmp_path, capsys):
    root = _git_repo(tmp_path, GOOD, {
        "scripts/tools/lint/check_x.py": _consumer('return rel != "docs/b.md"'),
        "docs/a.md": "TD-42\n", "docs/b.md": "x\n"})
    assert chk.main(["--ci", "--root", str(root)]) == 1
    out = capsys.readouterr().out
    assert "[codename-gate] docs/b.md: codename-gate does not scan this path" in out
    assert "docs/a.md" not in out


@pytest.mark.parametrize("body,why", [
    ('raise RuntimeError("no node")', "failed: no node"),
    ("return 1", "not a bool"),
], ids=["raises", "not-bool"])
def test_main_is_rc2_when_a_scope_cannot_be_answered(tmp_path, capsys, body, why):
    root = _git_repo(tmp_path, GOOD, {
        "scripts/tools/lint/check_x.py": _consumer(body),
        "docs/a.md": "TD-42\n", "docs/b.md": "x\n"})
    assert chk.main(["--ci", "--root", str(root)]) == 2
    assert why in capsys.readouterr().err


def test_main_is_rc2_when_the_lint_module_does_not_import(tmp_path, capsys):
    root = _git_repo(tmp_path, GOOD, {
        "scripts/tools/lint/check_x.py": _consumer() + "import no_such_module_4887\n",
        "docs/a.md": "TD-42\n", "docs/b.md": "x\n"})
    assert chk.main(["--ci", "--root", str(root)]) == 2
    assert "cannot import" in capsys.readouterr().err


def test_main_imports_no_lint_without_entries(tmp_path):
    # codename-leak's scope needs node: a lint with no entries is not asked.
    root = _git_repo(tmp_path, "", {
        "scripts/tools/lint/check_x.py": _consumer("return True") + "import no_such_module_4887\n"})
    assert chk.main(["--ci", "--root", str(root)]) == 0


def test_main_is_rc2_for_a_broken_file(tmp_path, capsys):
    root = _git_repo(tmp_path, _one(reason='""'), {})
    assert chk.main(["--ci", "--root", str(root)]) == 2
    assert "visible text" in capsys.readouterr().err


def test_main_is_rc2_for_a_hidden_consumer(tmp_path, capsys):
    root = _git_repo(tmp_path, "", {"scripts/tools/lint/check_x.py": "LintExemptions(N)\n"})
    assert chk.main(["--ci", "--root", str(root)]) == 2
    assert "cannot be read" in capsys.readouterr().err


def test_the_committed_file_is_live():
    assert chk.main(["--ci"]) == 0
