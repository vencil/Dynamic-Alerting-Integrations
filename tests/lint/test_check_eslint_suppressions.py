"""Tests for check_eslint_suppressions.py (#4292, #4404, #4887, ADR-013).

The ESLint bulk suppressions may not rise against the diff base, each
ratcheted rule (tools/portal/eslint-rules/ratchet-rules.json) on its own: a
rise, a new file with suppressions, and a rename that also adds reports
fail; a pure rename and a drop pass; a git or JSON failure is no verdict
(2). Every report an `eslint-disable-next-line da/<rule> -- <reason>`
directive suppresses (ESLint's suppressedMessages) must match the directive
baseline (tools/portal/eslint-directive-baseline.json) by file, rule and
message: one it does not record, or an entry no directive suppresses, fails
(1) until `--write-baseline` (make eslint-suppressions) rewrites it. The PR
description lets nothing through. A rule not ratcheted at the base is
introduced by the change: its suppressions are the baseline, listed and not
compared; one ratcheted at the base only is a note.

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

import check_eslint_suppressions as cps  # noqa: E402

RULE = "da/no-tailwind-palette"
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
    monkeypatch.delenv("PR_BODY", raising=False)
    # The base carries today's ratchet-rules.json (committed with the first
    # _commit): every rule is compared. Cases about a rule the change
    # introduces remove or rewrite it. The directive baseline starts empty.
    (r / cps.RATCHET_REL).parent.mkdir(parents=True, exist_ok=True)
    (r / cps.RATCHET_REL).write_bytes(cps.RATCHET_JSON.read_bytes())
    (r / cps.BASELINE_REL).write_text("{}\n", encoding="utf-8")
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


def _run(base: str, capsys, *extra: str) -> tuple[int, str]:
    rc = cps.main(["--diff-base", base, *extra])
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


def test_repo_suppressions_hold_only_ratcheted_rules():
    data = cps.read_head(Path(__file__).resolve().parents[2] / cps.SUPPRESSIONS_REL)
    assert data, "tools/portal/eslint-suppressions.json is empty"
    assert {r for rules in data.values() for r in rules} <= set(cps.load_ratchet())


def test_repo_baseline_holds_only_ratcheted_rules():
    data = cps.read_baseline(Path(__file__).resolve().parents[2] / cps.BASELINE_REL)
    assert {r for rules in data.values() for r in rules} <= set(cps.load_ratchet())


# --- directive exemptions vs the baseline (#4887) ---

DIRECTIVE = "// eslint-disable-next-line da/no-tailwind-palette -- dark code preview\n"


def _sync(repo: Path, capsys) -> None:
    """`make eslint-suppressions`' baseline step on the working tree."""
    assert cps.main(["--write-baseline"]) == 0
    capsys.readouterr()


def _baseline(repo: Path) -> dict:
    return json.loads((repo / cps.BASELINE_REL).read_text(encoding="utf-8"))


@needs_eslint
def test_new_directive_fails_until_the_baseline_records_it(repo, capsys):
    before = 'export const a = "p-2";\nexport const b = "bg-white";\n'
    after = 'export const a = "p-2";\n' + DIRECTIVE + 'export const b = "bg-white";\n'
    base = _base(repo, {"src/a.jsx": 1}, {"tools/portal/src/a.jsx": before})
    _write(repo, "tools/portal/src/a.jsx", after)
    _write(repo, cps.SUPPRESSIONS_REL, _supp({}))
    rc, out = _run(base, capsys)
    assert rc == 1, out
    line = next(l for l in out.splitlines() if "not in the baseline" in l)
    assert line.strip().startswith("src/a.jsx: da/no-tailwind-palette exempted by a directive")
    assert "'bg-white'" in line  # the message names the value
    assert "make eslint-suppressions" in out
    _sync(repo, capsys)
    assert list(_baseline(repo)) == ["src/a.jsx"]
    rc, out = _run(base, capsys)
    assert rc == 0, out


@needs_eslint
def test_a_baseline_write_that_cannot_land_is_rc_2(repo, capsys):
    target = repo / cps.BASELINE_REL
    target.unlink()
    target.mkdir()  # not a regular file: the artifact entry refuses it
    assert cps.main(["--write-baseline"]) == 2
    out = capsys.readouterr()
    assert "ERROR:" in out.err and cps.BASELINE_REL in out.err
    assert target.is_dir()


@needs_eslint
def test_the_baseline_records_file_rule_and_message(repo, capsys):
    _write(repo, "tools/portal/src/a.jsx",
           DIRECTIVE + 'export const b = "bg-white text-red-500";\n')
    _sync(repo, capsys)
    data = _baseline(repo)
    assert list(data) == ["src/a.jsx"] and list(data["src/a.jsx"]) == [RULE]
    msgs = data["src/a.jsx"][RULE]
    assert len(msgs) == 2 and msgs == sorted(msgs)
    assert any("'bg-white'" in m for m in msgs) and any("'text-red-500'" in m for m in msgs)
    text = (repo / cps.BASELINE_REL).read_text(encoding="utf-8")
    assert text == cps.render_baseline(data)  # canonical: sorted, one shape


@needs_eslint
def test_unchanged_directive_recorded_in_the_baseline_passes(repo, capsys):
    text = DIRECTIVE + 'export const b = "bg-white";\n'
    _write(repo, "tools/portal/src/a.jsx", text)
    _sync(repo, capsys)
    base = _base(repo, {})
    _write(repo, "tools/portal/src/a.jsx", text + "export const c = 1;\n")
    rc, out = _run(base, capsys)
    assert rc == 0, out
    assert "baseline" not in out


@needs_eslint
def test_a_baseline_entry_no_directive_exempts_fails(repo, capsys):
    _write(repo, "tools/portal/src/a.jsx", DIRECTIVE + 'export const b = "bg-white";\n')
    _sync(repo, capsys)
    base = _base(repo, {})
    _write(repo, "tools/portal/src/a.jsx", 'export const b = "p-2";\n')
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "src/a.jsx: da/no-tailwind-palette in the baseline, no directive exempts it:" in out


def _recorded(repo: Path, capsys, text: str) -> str:
    """Commit a base whose src/a.jsx is ``text`` with its baseline in step."""
    _write(repo, "tools/portal/src/a.jsx", text)
    _sync(repo, capsys)
    return _base(repo, {})


@needs_eslint
def test_more_classes_on_an_exempted_line_fail(repo, capsys):
    base = _recorded(repo, capsys, DIRECTIVE + 'export const b = "bg-white";\n')
    _write(repo, "tools/portal/src/a.jsx",
           DIRECTIVE + 'export const b = "bg-white text-red-500 bg-black text-blue-700";\n')
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert out.count("not in the baseline") == 3


@needs_eslint
def test_directive_moved_to_a_line_with_more_classes_fails(repo, capsys):
    base = _recorded(repo, capsys,
                     DIRECTIVE + 'export const b = "bg-white";\nexport const c = "p-2";\n')
    _write(repo, "tools/portal/src/a.jsx",
           'export const b = "p-2";\n' + DIRECTIVE
           + 'export const c = "text-red-500 bg-black text-white";\n')
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "not in the baseline" in out


@needs_eslint
def test_a_second_exemption_of_the_same_value_fails(repo, capsys):
    # The baseline is a multiset: one recorded 'bg-white' does not cover two.
    line = DIRECTIVE + 'export const b = "bg-white";\n'
    base = _recorded(repo, capsys, line)
    _write(repo, "tools/portal/src/a.jsx", line + line.replace("const b", "const c"))
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert out.count("not in the baseline") == 1 and "'bg-white'" in out
    _sync(repo, capsys)
    assert len(_baseline(repo)["src/a.jsx"][RULE]) == 2


@needs_eslint
def test_one_directive_over_a_multiline_template_fails(repo, capsys):
    base = _recorded(repo, capsys, DIRECTIVE + 'export const b = "bg-white";\n')
    classes = " ".join(f"text-red-{s}" for s in (100, 200, 300, 400, 500, 600, 700, 800, 900))
    _write(repo, "tools/portal/src/a.jsx",
           DIRECTIVE + "export const b = `\n" + classes.replace(" ", "\n") + "\n`;\n")
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert out.count("not in the baseline") == 9


@needs_eslint
def test_a_value_swapped_on_an_exempted_line_fails(repo, capsys):
    base = _recorded(repo, capsys, DIRECTIVE + 'export const b = "bg-white";\n')
    _write(repo, "tools/portal/src/a.jsx", DIRECTIVE + 'export const b = "bg-black";\n')
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "not in the baseline" in out and "'bg-black'" in out
    assert "no directive exempts it" in out and "'bg-white'" in out


@needs_eslint
def test_new_exemption_in_an_mjs_outside_src_fails(repo, capsys):
    """Which files count is ESLint's answer (the Node lister), not a suffix
    list in Python: an .mjs outside src/ is linted."""
    rel = "tools/portal/shared/theme.mjs"
    base = _base(repo, {}, {rel: 'export const a = "p-2";\n'})
    _write(repo, rel, 'export const a = "p-2";\n' + DIRECTIVE + 'export const b = "bg-white";\n')
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "shared/theme.mjs: da/no-tailwind-palette exempted by a directive" in out


@needs_eslint
def test_an_untracked_file_counts(repo, capsys):
    """The tree is what a commit could carry: an untracked, not ignored file."""
    base = _base(repo, {})
    _write(repo, "tools/portal/src/new.jsx", DIRECTIVE + 'export const b = "bg-white";\n')
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "src/new.jsx: da/no-tailwind-palette exempted by a directive" in out
    assert "Untracked files that git" in out


@needs_eslint
def test_an_ignored_untracked_file_does_not_count(repo, capsys):
    _write(repo, ".gitignore", "tools/portal/src/scratch.jsx\n")
    base = _base(repo, {})
    _write(repo, "tools/portal/src/scratch.jsx", DIRECTIVE + 'export const b = "bg-white";\n')
    rc, out = _run(base, capsys)
    assert rc == 0, out
    _sync(repo, capsys)
    assert _baseline(repo) == {}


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


@needs_eslint
def test_exemption_drift_fails_when_base_has_no_suppressions_file(repo, capsys):
    _write(repo, "tools/portal/src/a.jsx", 'export const b = "p-2";\n')
    base = _commit(repo)
    _write(repo, "tools/portal/src/a.jsx", DIRECTIVE + 'export const b = "bg-white";\n')
    _write(repo, cps.SUPPRESSIONS_REL, _supp({}))
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "does not exist at" in out


@needs_eslint
def test_a_missing_baseline_is_no_verdict(repo, capsys):
    base = _base(repo, {})
    (repo / cps.BASELINE_REL).unlink()
    rc, out = _run(base, capsys)
    assert rc == 2, out
    assert "make eslint-suppressions" in out


@pytest.mark.parametrize("text", ["{", "[]", '{"src/a.jsx": []}', '{"src/a.jsx": {}}',
                                  '{"src/a.jsx": {"%s": []}}' % RULE,
                                  '{"src/a.jsx": {"%s": "m"}}' % RULE,
                                  '{"src/a.jsx": {"%s": [1]}}' % RULE,
                                  # a path twice: JSON readers keep the last one silently
                                  '{"src/a.jsx": {"%s": ["m"]}, "src/a.jsx": {"%s": ["n"]}}'
                                  % (RULE, RULE)])
@needs_eslint
def test_a_malformed_baseline_is_no_verdict(repo, capsys, text):
    base = _base(repo, {})
    _write(repo, cps.BASELINE_REL, text)
    rc, out = _run(base, capsys)
    assert rc == 2, out
    assert f"cannot read {cps.BASELINE_REL}" in out or f"{cps.BASELINE_REL}: not an object" in out


# --- the PR description lets nothing through (#4887) ---

BYPASS = ("Summary\n\nbypass-lint: palette-exemption\n"
          "reason: the code preview is dark in both themes on purpose\n")


@needs_eslint
def test_a_pr_body_bypass_no_longer_lets_an_exemption_through(repo, capsys, monkeypatch):
    base = _base(repo, {}, {"tools/portal/src/a.jsx": 'export const b = "p-2";\n'})
    _write(repo, "tools/portal/src/a.jsx", DIRECTIVE + 'export const b = "bg-white";\n')
    monkeypatch.setenv("PR_BODY", BYPASS)
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "BYPASSED" not in out


def test_the_pr_body_file_flag_is_gone(repo, capsys, tmp_path):
    base = _base(repo, {})
    body = tmp_path / "body.md"
    body.write_text(BYPASS, encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        cps.main(["--diff-base", base, "--pr-body-file", str(body)])
    assert exc.value.code == 2


# --- renames ---

SMUGGLE = (DIRECTIVE + 'export const b = "bg-white text-red-500 bg-black text-blue-700";\n'
           + BODY)


@needs_eslint
@pytest.mark.parametrize("old", ["tools/portal/tests/fixtures-x/Smuggle.jsx",
                                 "tools/portal/src/Smuggle.jsx.bak"],
                         ids=["from-tests", "from-non-js-suffix"])
def test_exemptions_renamed_into_scope_fail(repo, capsys, old):
    """At the base the old path was not linted, so its directive suppressed
    nothing there and the baseline has nothing for it: a pure rename (R100)
    into src/ adds 4 exemptions."""
    _write(repo, old, SMUGGLE)
    _sync(repo, capsys)
    assert _baseline(repo) == {}
    base = _base(repo, {})
    _git(repo, "mv", old, "tools/portal/src/Smuggle.jsx")
    status = _git(repo, "diff", "--name-status", "-M", base, "--", "tools/portal")
    assert status.startswith("R100"), status
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert out.count("src/Smuggle.jsx: da/no-tailwind-palette exempted by a directive") == 4


@needs_eslint
def test_a_rename_within_scope_moves_the_baseline_key(repo, capsys):
    base = _recorded(repo, capsys, SMUGGLE)
    _git(repo, "mv", "tools/portal/src/a.jsx", "tools/portal/src/New.jsx")
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "src/New.jsx: da/no-tailwind-palette exempted by a directive" in out
    assert "src/a.jsx: da/no-tailwind-palette in the baseline, no directive exempts it" in out
    _sync(repo, capsys)
    rc, out = _run(base, capsys)
    assert rc == 0, out


# --- several rules (#4404): each counted on its own ---

#: One offending line per ratcheted rule.
OFFENDERS = {
    "da/no-tailwind-palette": 'export const b = "bg-white";\n',
    "da/no-hardcoded-hex": 'export const c = "#abcdef";\n',
    "da/no-hardcoded-px": "export const el = <div style={{ padding: '12px' }} />;\n",
    "da/no-saturated-text-token": "export const s = { color: 'var(--da-color-error)' };\n",
}


def test_offenders_cover_every_ratcheted_rule():
    assert set(OFFENDERS) == cps.load_ratchet()


def _directive(rule: str) -> str:
    return f"// eslint-disable-next-line {rule} -- deliberate on purpose\n"


@needs_eslint
@pytest.mark.parametrize("rule", sorted(OFFENDERS))
def test_each_rule_rise_fails(repo, capsys, rule):
    base = _base(repo, {"src/a.jsx": {rule: {"count": 2}}})
    _write(repo, cps.SUPPRESSIONS_REL, _supp({"src/a.jsx": {rule: {"count": 3}}}))
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert f"src/a.jsx: {rule} count rose 2 -> 3" in out


@needs_eslint
def test_a_drop_in_one_rule_does_not_pay_for_a_rise_in_another(repo, capsys):
    base = _base(repo, {"src/a.jsx": {RULE: {"count": 3}}})
    _write(repo, cps.SUPPRESSIONS_REL, _supp({"src/a.jsx": {RULE: {"count": 2},
                                                             "da/no-hardcoded-hex": {"count": 1}}}))
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "src/a.jsx: da/no-hardcoded-hex count rose 0 -> 1" in out


@needs_eslint
@pytest.mark.parametrize("rule", sorted(OFFENDERS))
def test_each_rule_new_exemption_fails_then_its_baseline_passes(repo, capsys, rule):
    base = _base(repo, {}, {"tools/portal/src/a.jsx": 'export const a = "p-2";\n'})
    _write(repo, "tools/portal/src/a.jsx",
           'export const a = "p-2";\n' + _directive(rule) + OFFENDERS[rule])
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert f"src/a.jsx: {rule} exempted by a directive, not in the baseline" in out
    _sync(repo, capsys)
    assert list(_baseline(repo)["src/a.jsx"]) == [rule]
    rc, out = _run(base, capsys)
    assert rc == 0, out


# --- a rule the change introduces (not ratcheted at the base) ---

def _base_ratchet(repo: Path, rules: list[str] | None, *, legacy: bool = False) -> None:
    """Rewrite (or, with None, delete) the base's ratchet-rules.json; legacy
    writes the shape from before #4887 (``{rule: {"bypass": name}}``)."""
    p = repo / cps.RATCHET_REL
    if rules is None:
        p.unlink()
        return
    body = {r: {"bypass": r.split("/")[1] + "-exemption"} for r in rules} if legacy else rules
    p.write_text(json.dumps({"rules": body}), encoding="utf-8")


@needs_eslint
@pytest.mark.parametrize("legacy", [False, True], ids=["list", "pre-4887-dict"])
def test_a_rule_new_in_this_change_is_its_baseline(repo, capsys, legacy):
    _base_ratchet(repo, [RULE], legacy=legacy)
    base = _base(repo, {"src/a.jsx": 2}, {"tools/portal/src/a.jsx": 'export const a = "p-2";\n'})
    _write(repo, cps.RATCHET_REL, cps.RATCHET_JSON.read_text(encoding="utf-8"))
    _write(repo, cps.SUPPRESSIONS_REL, _supp({"src/a.jsx": {RULE: {"count": 2},
                                                             "da/no-hardcoded-hex": {"count": 5}}}))
    rc, out = _run(base, capsys)
    assert rc == 0, out
    assert "note: da/no-hardcoded-hex is not ratcheted at" in out
    assert "its 5 suppression(s) are the baseline" in out


@needs_eslint
def test_a_pre_4887_base_still_compares_its_rules(repo, capsys):
    _base_ratchet(repo, sorted(OFFENDERS), legacy=True)
    base = _base(repo, {"src/a.jsx": {"da/no-hardcoded-px": {"count": 1}}})
    _write(repo, cps.RATCHET_REL, cps.RATCHET_JSON.read_text(encoding="utf-8"))
    _write(repo, cps.SUPPRESSIONS_REL, _supp({"src/a.jsx": {"da/no-hardcoded-px": {"count": 2}}}))
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "src/a.jsx: da/no-hardcoded-px count rose 1 -> 2" in out


@needs_eslint
def test_a_base_without_ratchet_rules_still_compares_the_palette_rule(repo, capsys):
    """A base from before #4404 has no ratchet-rules.json: the palette rule
    was the only one, and it stays compared."""
    _base_ratchet(repo, None)
    base = _base(repo, {"src/a.jsx": 2})
    _write(repo, cps.RATCHET_REL, cps.RATCHET_JSON.read_text(encoding="utf-8"))
    _write(repo, cps.SUPPRESSIONS_REL, _supp({"src/a.jsx": {RULE: {"count": 3},
                                                             "da/no-hardcoded-px": {"count": 4}}}))
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert f"src/a.jsx: {RULE} count rose 2 -> 3" in out
    assert "da/no-hardcoded-px count rose" not in out


@pytest.mark.parametrize("text", ["{", "[]", '{"rules": []}', '{"rules": ["no-x"]}',
                                  '{"rules": ["da/a", "da/a"]}', '{"rules": [1]}',
                                  '{"rules": {"da/a": {"bypass": "x"}}}'],
                         ids=["truncated", "list", "empty", "not-da", "twice", "not-str",
                              "pre-4887-dict-at-the-head"])
def test_bad_ratchet_rules_is_no_verdict(repo, capsys, monkeypatch, tmp_path, text):
    base = _base(repo, {"src/a.jsx": 2})
    bad = tmp_path / "ratchet-rules.json"
    bad.write_text(text, encoding="utf-8")
    monkeypatch.setattr(cps, "RATCHET_JSON", bad)
    rc, out = _run(base, capsys)
    assert rc == 2, out
    assert "ERROR:" in out


# --- a rule the change removes or renames (ratcheted at the base only) ---

PX = "da/no-hardcoded-px"


def _head_ratchet(monkeypatch, tmp_path, drop: str, add: list | None = None) -> None:
    """Point the head's ratchet-rules.json at a copy without ``drop`` (plus ``add``)."""
    full = json.loads(cps.RATCHET_JSON.read_text(encoding="utf-8"))
    full["rules"] = [r for r in full["rules"] if r != drop] + (add or [])
    p = tmp_path / "head-ratchet-rules.json"
    p.write_text(json.dumps(full), encoding="utf-8")
    monkeypatch.setattr(cps, "RATCHET_JSON", p)


@needs_eslint
@pytest.mark.parametrize("kind", ["remove", "rename"])
def test_removing_or_renaming_a_ratcheted_rule_is_a_note(repo, capsys, monkeypatch, tmp_path, kind):
    """The ratchet-rules.json diff is what a reviewer approves (#4887)."""
    base = _base(repo, {"src/a.jsx": {RULE: {"count": 2}, PX: {"count": 3}}})
    if kind == "remove":
        _head_ratchet(monkeypatch, tmp_path, PX)
        _write(repo, cps.SUPPRESSIONS_REL, _supp({"src/a.jsx": {RULE: {"count": 2}}}))
    else:
        _head_ratchet(monkeypatch, tmp_path, PX, [f"{PX}-v2"])
        _write(repo, cps.SUPPRESSIONS_REL, _supp({"src/a.jsx": {RULE: {"count": 2},
                                                                 f"{PX}-v2": {"count": 9}}}))
    rc, out = _run(base, capsys)
    assert rc == 0, out
    assert f"note: {PX} is ratcheted at" in out


# --- per report, not per count (#4476): a swap within a file and rule ---

#: Per rule, a second offending value of the same rule (OFFENDERS has the first).
SWAPS = {
    "da/no-tailwind-palette": 'export const b = "bg-black";\n',
    "da/no-hardcoded-hex": 'export const c = "#123abc";\n',
    "da/no-hardcoded-px": "export const el = <div style={{ padding: '14px' }} />;\n",
    "da/no-saturated-text-token": "export const s = { color: 'var(--da-color-warning)' };\n",
}


def test_swaps_cover_every_ratcheted_rule():
    assert set(SWAPS) == set(cps.load_ratchet())


@needs_eslint
@pytest.mark.parametrize("rule", sorted(SWAPS))
def test_a_report_swapped_for_another_fails_at_the_same_count(repo, capsys, rule):
    """One report removed, a different one of the same rule added in the same
    file: the suppressions count does not move, the report does."""
    line = OFFENDERS[rule]
    base = _base(repo, {"src/a.jsx": {rule: {"count": 1}}},
                 {"tools/portal/src/a.jsx": BODY + line})
    _write(repo, "tools/portal/src/a.jsx", SWAPS[rule] + BODY)
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert f"tools/portal/src/a.jsx: new {rule} report not in the diff base:" in out
    assert "count rose" not in out


@needs_eslint
def test_the_message_names_the_new_value(repo, capsys):
    base = _base(repo, {"src/a.jsx": 1}, {"tools/portal/src/a.jsx": 'export const b = "bg-white";\n'})
    _write(repo, "tools/portal/src/a.jsx", 'export const b = "bg-black";\n')
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "'bg-black'" in out and "'bg-white'" not in out


@needs_eslint
def test_the_same_value_moved_within_the_file_passes(repo, capsys):
    """Known limit (ADR-013): a report keeps its message when it moves."""
    line = OFFENDERS["da/no-hardcoded-hex"]
    base = _base(repo, {"src/a.jsx": {"da/no-hardcoded-hex": {"count": 1}}},
                 {"tools/portal/src/a.jsx": line + BODY})
    _write(repo, "tools/portal/src/a.jsx", BODY + line)
    rc, out = _run(base, capsys)
    assert rc == 0, out


# --- a rule widened by the change (#4476): its new reports in old code ---

WIDENED = "const styles = { td: { padding: '12px' } };\n"


@needs_eslint
def test_a_rise_the_base_text_already_has_under_the_new_rules_is_a_note(repo, capsys):
    """The base suppressions predate the wider rule (count 0); the file did not
    change; under this change's rules its base text has the report."""
    base = _base(repo, {}, {"tools/portal/src/a.jsx": WIDENED + BODY})
    _write(repo, cps.SUPPRESSIONS_REL,
           _supp({"src/a.jsx": {"da/no-hardcoded-px": {"count": 1}}}))
    rc, out = _run(base, capsys)
    assert rc == 0, out
    assert ("src/a.jsx: da/no-hardcoded-px count rose 0 -> 1; the file did not change and "
            "its text already has 1") in out


@needs_eslint
def test_a_widened_rise_in_a_changed_file_does_not_claim_old_code(repo, capsys):
    """The same value moved within a changed file looks exactly like the
    widening: the note must not call it old code, and asks for the diff."""
    base = _base(repo, {}, {"tools/portal/src/a.jsx": WIDENED + BODY})
    _write(repo, "tools/portal/src/a.jsx", BODY + WIDENED)
    _write(repo, cps.SUPPRESSIONS_REL,
           _supp({"src/a.jsx": {"da/no-hardcoded-px": {"count": 1}}}))
    rc, out = _run(base, capsys)
    assert rc == 0, out
    assert "src/a.jsx: da/no-hardcoded-px count rose 0 -> 1, no more than the base text" in out
    assert "cannot be told apart: check its diff" in out
    assert "not new code" not in out


@needs_eslint
def test_a_rise_above_what_the_base_text_has_still_fails(repo, capsys):
    base = _base(repo, {}, {"tools/portal/src/a.jsx": WIDENED + BODY})
    _write(repo, cps.SUPPRESSIONS_REL,
           _supp({"src/a.jsx": {"da/no-hardcoded-px": {"count": 2}}}))
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "src/a.jsx: da/no-hardcoded-px count rose 0 -> 2 against the diff base" in out


@needs_eslint
def test_a_widened_rule_does_not_excuse_new_code_in_the_same_file(repo, capsys):
    base = _base(repo, {}, {"tools/portal/src/a.jsx": WIDENED + BODY})
    _write(repo, "tools/portal/src/a.jsx",
           WIDENED + "const fooStyle = { margin: 8 };\n" + BODY)
    _write(repo, cps.SUPPRESSIONS_REL,
           _supp({"src/a.jsx": {"da/no-hardcoded-px": {"count": 2}}}))
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "new da/no-hardcoded-px report not in the diff base: hardcoded px '8px' in margin" in out
