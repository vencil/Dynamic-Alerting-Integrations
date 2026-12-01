"""Tests for check_palette_suppressions.py (#4292, ADR-013).

The ESLint bulk suppressions may not rise against the diff base: a rise,
a new file with suppressions, and a rename that also adds classes fail; a
pure rename and a drop pass; a git or JSON failure is no verdict (2). New
`eslint-disable-next-line da/no-tailwind-palette -- <reason>` directives
are listed (from ESLint's suppressedMessages) without changing the exit.

Each case builds a throwaway git repo and points the module at it. Any
change under tools/portal goes to the Node lister, which asks ESLint which
files it lints, so those cases need node and the portal's eslint.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_LINT_DIR = Path(__file__).resolve().parents[2] / "scripts" / "tools" / "lint"
sys.path.insert(0, str(_LINT_DIR))

import check_palette_suppressions as cps  # noqa: E402

RULE = cps.RULE
_PORTAL = Path(__file__).resolve().parents[2] / "tools" / "portal"


def _eslint_missing() -> str | None:
    if not shutil.which("node"):
        return "node is not on PATH"
    if not (_PORTAL / "node_modules" / "eslint" / "package.json").is_file():
        return "eslint is not installed under tools/portal (make portal-deps)"
    return None


needs_eslint = pytest.mark.skipif(_eslint_missing() is not None, reason=_eslint_missing() or "")


def test_portal_eslint_present_when_required():
    """CI sets VIBE_REQUIRE_PORTAL_ESLINT: a broken portal install must fail
    here, not skip every directive-listing case below."""
    if os.environ.get("VIBE_REQUIRE_PORTAL_ESLINT") != "1":
        pytest.skip("VIBE_REQUIRE_PORTAL_ESLINT is not set")
    assert _eslint_missing() is None, _eslint_missing()


# A body long enough for git's rename detection to pair old and new paths.
BODY = "".join(f"export const v{i} = {i};\n" for i in range(30))


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True,
                          text=True, encoding="utf-8", timeout=30).stdout


def _supp(counts: dict) -> str:
    return json.dumps({k: (v if isinstance(v, dict) else {RULE: {"count": v}})
                       for k, v in counts.items()}, indent=2)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    r = tmp_path / "repo"
    (r / "tools" / "portal" / "src").mkdir(parents=True)
    _git(r, "init", "-q", "-b", "main")
    _git(r, "config", "user.email", "t@example.invalid")
    _git(r, "config", "user.name", "t")
    _git(r, "config", "commit.gpgsign", "false")
    monkeypatch.setattr(cps, "REPO_ROOT", r)
    monkeypatch.delenv("LINT_DIFF_BASE", raising=False)
    return r


def _write(repo: Path, rel: str, text: str) -> None:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _commit(repo: Path) -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "c")
    return _git(repo, "rev-parse", "HEAD").strip()


def _base(repo: Path, counts: dict, files: dict | None = None) -> str:
    _write(repo, cps.SUPPRESSIONS_REL, _supp(counts))
    for rel, text in (files or {}).items():
        _write(repo, rel, text)
    return _commit(repo)


def _run(base: str, capsys) -> tuple[int, str]:
    rc = cps.main(["--diff-base", base])
    out = capsys.readouterr()
    return rc, out.out + out.err


@needs_eslint
def test_rise_fails(repo, capsys):
    base = _base(repo, {"src/a.jsx": 2})
    _write(repo, cps.SUPPRESSIONS_REL, _supp({"src/a.jsx": 3}))
    rc, out = _run(base, capsys)
    assert rc == 1
    assert "src/a.jsx: da/no-tailwind-palette count rose 2 -> 3" in out


@needs_eslint
def test_drop_and_unchanged_pass(repo, capsys):
    base = _base(repo, {"src/a.jsx": 2, "src/b.jsx": 5})
    _write(repo, cps.SUPPRESSIONS_REL, _supp({"src/b.jsx": 4}))
    rc, out = _run(base, capsys)
    assert rc == 0, out


@needs_eslint
def test_new_file_counts_from_zero(repo, capsys):
    base = _base(repo, {"src/a.jsx": 2})
    _write(repo, cps.SUPPRESSIONS_REL, _supp({"src/a.jsx": 2, "src/new.jsx": 1}))
    rc, out = _run(base, capsys)
    assert rc == 1
    assert "src/new.jsx: da/no-tailwind-palette count rose 0 -> 1" in out


@needs_eslint
def test_other_rule_suppressed_fails(repo, capsys):
    base = _base(repo, {"src/a.jsx": 2})
    _write(repo, cps.SUPPRESSIONS_REL, _supp({"src/a.jsx": {RULE: {"count": 2},
                                                             "no-undef": {"count": 1}}}))
    rc, out = _run(base, capsys)
    assert rc == 1
    assert "no-undef is bulk-suppressed" in out


@needs_eslint
@pytest.mark.parametrize("mnemonic", [False, True])
def test_rename_maps_to_old_key(repo, capsys, mnemonic):
    if mnemonic:
        _git(repo, "config", "diff.mnemonicPrefix", "true")
        _git(repo, "config", "diff.noprefix", "true")
    base = _base(repo, {"src/old.jsx": 2}, {"tools/portal/src/old.jsx": BODY})
    _git(repo, "mv", "tools/portal/src/old.jsx", "tools/portal/src/renamed.jsx")
    _write(repo, cps.SUPPRESSIONS_REL, _supp({"src/renamed.jsx": 2}))
    _commit(repo)
    rc, out = _run(base, capsys)
    assert rc == 0, out


@needs_eslint
@pytest.mark.parametrize("mnemonic", [False, True])
def test_rename_with_more_classes_fails(repo, capsys, mnemonic):
    if mnemonic:
        _git(repo, "config", "diff.mnemonicPrefix", "true")
    base = _base(repo, {"src/old.jsx": 2}, {"tools/portal/src/old.jsx": BODY})
    _git(repo, "mv", "tools/portal/src/old.jsx", "tools/portal/src/renamed.jsx")
    _write(repo, cps.SUPPRESSIONS_REL, _supp({"src/renamed.jsx": 3}))
    _commit(repo)
    rc, out = _run(base, capsys)
    assert rc == 1
    assert "src/renamed.jsx (renamed from src/old.jsx): da/no-tailwind-palette count rose 2 -> 3" in out


@needs_eslint
def test_no_suppressions_at_base_is_a_note(repo, capsys):
    _write(repo, "README", "x")
    base = _commit(repo)
    _write(repo, cps.SUPPRESSIONS_REL, _supp({"src/a.jsx": 9}))
    rc, out = _run(base, capsys)
    assert rc == 0
    assert "does not exist at" in out


def test_git_failure_is_no_verdict(repo, capsys):
    _base(repo, {"src/a.jsx": 2})
    rc, out = _run("no-such-ref-4292", capsys)
    assert rc == 2
    assert "ERROR:" in out


@pytest.mark.parametrize("text", ["{", "[]", '{"src/a.jsx": {"%s": {}}}' % RULE,
                                  '{"src/a.jsx": {"%s": {"count": -1}}}' % RULE])
def test_bad_head_json_is_no_verdict(repo, capsys, text):
    base = _base(repo, {"src/a.jsx": 2})
    _write(repo, cps.SUPPRESSIONS_REL, text)
    rc, out = _run(base, capsys)
    assert rc == 2
    assert "ERROR:" in out


def test_bad_base_json_is_no_verdict(repo, capsys):
    _write(repo, cps.SUPPRESSIONS_REL, "not json")
    base = _commit(repo)
    _write(repo, cps.SUPPRESSIONS_REL, _supp({}))
    rc, out = _run(base, capsys)
    assert rc == 2


@needs_eslint
def test_new_directive_is_listed_without_changing_rc(repo, capsys):
    before = 'export const a = "p-2";\nexport const b = "bg-white";\n'
    after = ('export const a = "p-2";\n'
             "// eslint-disable-next-line da/no-tailwind-palette -- dark code preview\n"
             'export const b = "bg-white";\n')
    base = _base(repo, {"src/a.jsx": 1}, {"tools/portal/src/a.jsx": before})
    _write(repo, "tools/portal/src/a.jsx", after)
    _write(repo, cps.SUPPRESSIONS_REL, _supp({}))
    rc, out = _run(base, capsys)
    assert rc == 0, out
    assert "tools/portal/src/a.jsx: 0 -> 1 suppressed" in out
    assert "tools/portal/src/a.jsx:3  -- dark code preview (1 個)" in out


@needs_eslint
def test_unchanged_directive_is_not_listed(repo, capsys):
    text = ("// eslint-disable-next-line da/no-tailwind-palette -- dark code preview\n"
            'export const b = "bg-white";\n')
    base = _base(repo, {}, {"tools/portal/src/a.jsx": text})
    _write(repo, "tools/portal/src/a.jsx", text + "export const c = 1;\n")
    rc, out = _run(base, capsys)
    assert rc == 0, out
    assert "dark code preview" not in out


def test_repo_suppressions_hold_only_the_palette_rule():
    data = cps.read_head(Path(__file__).resolve().parents[2] / cps.SUPPRESSIONS_REL)
    assert data, "tools/portal/eslint-suppressions.json is empty"
    assert {r for rules in data.values() for r in rules} == {RULE}


# Exemptions are compared by how many palette reports a directive
# suppresses, not by reason alone: each case keeps the reason and the
# suppressions file unchanged, so only the count can show it.
DIRECTIVE = "// eslint-disable-next-line da/no-tailwind-palette -- dark code preview\n"


@needs_eslint
def test_more_classes_on_an_exempted_line_are_listed(repo, capsys):
    base = _base(repo, {}, {"tools/portal/src/a.jsx": DIRECTIVE + 'export const b = "bg-white";\n'})
    _write(repo, "tools/portal/src/a.jsx",
           DIRECTIVE + 'export const b = "bg-white text-red-500 bg-black text-blue-700";\n')
    rc, out = _run(base, capsys)
    assert rc == 0, out
    assert "tools/portal/src/a.jsx: 1 -> 4 suppressed" in out
    assert "tools/portal/src/a.jsx:2  -- dark code preview (4 個)" in out


@needs_eslint
def test_directive_moved_to_a_line_with_more_classes_is_listed(repo, capsys):
    base = _base(repo, {}, {"tools/portal/src/a.jsx":
                            DIRECTIVE + 'export const b = "bg-white";\nexport const c = "p-2";\n'})
    _write(repo, "tools/portal/src/a.jsx",
           'export const b = "p-2";\n' + DIRECTIVE
           + 'export const c = "text-red-500 bg-black text-white";\n')
    rc, out = _run(base, capsys)
    assert rc == 0, out
    assert "tools/portal/src/a.jsx: 1 -> 3 suppressed" in out
    assert "tools/portal/src/a.jsx:3  -- dark code preview (3 個)" in out


@needs_eslint
def test_one_directive_over_a_multiline_template_is_counted(repo, capsys):
    base = _base(repo, {}, {"tools/portal/src/a.jsx": DIRECTIVE + 'export const b = "bg-white";\n'})
    classes = " ".join(f"text-red-{s}" for s in (100, 200, 300, 400, 500, 600, 700, 800, 900))
    _write(repo, "tools/portal/src/a.jsx",
           DIRECTIVE + "export const b = `\n" + classes.replace(" ", "\n") + "\n`;\n")
    rc, out = _run(base, capsys)
    assert rc == 0, out
    assert "tools/portal/src/a.jsx: 1 -> 9 suppressed" in out
    assert "(9 個)" in out


@needs_eslint
def test_new_exemption_in_an_mjs_outside_src_is_listed(repo, capsys):
    """Which files count is ESLint's answer (the Node lister), not a suffix
    list in Python: an .mjs outside src/ is linted, so its new exemption is
    listed."""
    rel = "tools/portal/shared/theme.mjs"
    base = _base(repo, {}, {rel: 'export const a = "p-2";\n'})
    _write(repo, rel, 'export const a = "p-2";\n' + DIRECTIVE + 'export const b = "bg-white";\n')
    rc, out = _run(base, capsys)
    assert rc == 0, out
    assert "tools/portal/shared/theme.mjs: 0 -> 1 suppressed" in out
    assert "tools/portal/shared/theme.mjs:3  -- dark code preview (1 個)" in out


@needs_eslint
def test_files_eslint_does_not_lint_are_skipped(repo, capsys):
    """tests/ is not linted and a binary file is not JS: neither is listed,
    and neither is a reason for no verdict."""
    base = _base(repo, {}, {"tools/portal/tests/x.test.ts": "export const a = 1;\n"})
    _write(repo, "tools/portal/tests/x.test.ts",
           "export const a = 1;\n" + DIRECTIVE + 'export const b = "bg-white";\n')
    p = repo / "tools" / "portal" / "logo.png"
    p.write_bytes(b"\x89PNG\r\n\x1a\n\xff\xfe")
    rc, out = _run(base, capsys)
    assert rc == 0, out
    assert "note:" not in out
