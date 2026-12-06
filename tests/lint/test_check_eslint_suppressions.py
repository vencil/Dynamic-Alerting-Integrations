"""Tests for check_eslint_suppressions.py (#4292, #4404, ADR-013).

The ESLint bulk suppressions may not rise against the diff base, each
ratcheted rule (tools/portal/eslint-rules/ratchet-rules.json) on its own: a
rise, a new file with suppressions, and a rename that also adds reports
fail; a pure rename and a drop pass; a git or JSON failure is no verdict
(2). More reports of a rule suppressed by `eslint-disable-next-line
da/<rule> -- <reason>` directives than the base (from ESLint's
suppressedMessages), or a new reason, are listed and fail (1) unless the PR
body carries that rule's `bypass-lint:` name with a reason (lint-policy §4).
A rule not ratcheted at the base is introduced by the change: its
suppressions and exemptions are the baseline, listed and not compared.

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
from _bypass_shapes import issue_table  # noqa: E402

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
    # introduces remove or rewrite it.
    (r / cps.RATCHET_REL).parent.mkdir(parents=True, exist_ok=True)
    (r / cps.RATCHET_REL).write_bytes(cps.RATCHET_JSON.read_bytes())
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


@needs_eslint
def test_new_directive_fails(repo, capsys):
    before = 'export const a = "p-2";\nexport const b = "bg-white";\n'
    after = ('export const a = "p-2";\n'
             "// eslint-disable-next-line da/no-tailwind-palette -- dark code preview\n"
             'export const b = "bg-white";\n')
    base = _base(repo, {"src/a.jsx": 1}, {"tools/portal/src/a.jsx": before})
    _write(repo, "tools/portal/src/a.jsx", after)
    _write(repo, cps.SUPPRESSIONS_REL, _supp({}))
    rc, out = _run(base, capsys)
    assert rc == 1, out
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


def test_repo_suppressions_hold_only_ratcheted_rules():
    data = cps.read_head(Path(__file__).resolve().parents[2] / cps.SUPPRESSIONS_REL)
    assert data, "tools/portal/eslint-suppressions.json is empty"
    assert {r for rules in data.values() for r in rules} <= set(cps.load_ratchet())


# Exemptions are compared by how many palette reports a directive
# suppresses, not by reason alone: each case keeps the reason and the
# suppressions file unchanged, so only the count can show it.
DIRECTIVE = "// eslint-disable-next-line da/no-tailwind-palette -- dark code preview\n"


@needs_eslint
def test_more_classes_on_an_exempted_line_fail(repo, capsys):
    base = _base(repo, {}, {"tools/portal/src/a.jsx": DIRECTIVE + 'export const b = "bg-white";\n'})
    _write(repo, "tools/portal/src/a.jsx",
           DIRECTIVE + 'export const b = "bg-white text-red-500 bg-black text-blue-700";\n')
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "tools/portal/src/a.jsx: 1 -> 4 suppressed" in out
    assert "tools/portal/src/a.jsx:2  -- dark code preview (4 個)" in out


@needs_eslint
def test_directive_moved_to_a_line_with_more_classes_fails(repo, capsys):
    base = _base(repo, {}, {"tools/portal/src/a.jsx":
                            DIRECTIVE + 'export const b = "bg-white";\nexport const c = "p-2";\n'})
    _write(repo, "tools/portal/src/a.jsx",
           'export const b = "p-2";\n' + DIRECTIVE
           + 'export const c = "text-red-500 bg-black text-white";\n')
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "tools/portal/src/a.jsx: 1 -> 3 suppressed" in out
    assert "tools/portal/src/a.jsx:3  -- dark code preview (3 個)" in out


@needs_eslint
def test_one_directive_over_a_multiline_template_fails(repo, capsys):
    base = _base(repo, {}, {"tools/portal/src/a.jsx": DIRECTIVE + 'export const b = "bg-white";\n'})
    classes = " ".join(f"text-red-{s}" for s in (100, 200, 300, 400, 500, 600, 700, 800, 900))
    _write(repo, "tools/portal/src/a.jsx",
           DIRECTIVE + "export const b = `\n" + classes.replace(" ", "\n") + "\n`;\n")
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "tools/portal/src/a.jsx: 1 -> 9 suppressed" in out
    assert "(9 個)" in out


@needs_eslint
def test_new_exemption_in_an_mjs_outside_src_fails(repo, capsys):
    """Which files count is ESLint's answer (the Node lister), not a suffix
    list in Python: an .mjs outside src/ is linted, so its new exemption is
    listed and fails."""
    rel = "tools/portal/shared/theme.mjs"
    base = _base(repo, {}, {rel: 'export const a = "p-2";\n'})
    _write(repo, rel, 'export const a = "p-2";\n' + DIRECTIVE + 'export const b = "bg-white";\n')
    rc, out = _run(base, capsys)
    assert rc == 1, out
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


# --- PR-body bypass (lint-policy §4): `bypass-lint: palette-exemption` ---

BYPASS = ("Summary\n\nbypass-lint: palette-exemption\n"
          "reason: the code preview is dark in both themes on purpose\n")


def _grown(repo: Path, kind: str) -> str:
    """Commit a base and write a head whose exemptions grew: (a) more classes
    on an already exempted line, (b) a new directive, (c) one directive over a
    multi-line template literal. Returns the base sha."""
    one = DIRECTIVE + 'export const b = "bg-white";\n'
    if kind == "b":
        base = _base(repo, {"src/a.jsx": 1},
                     {"tools/portal/src/a.jsx": 'export const b = "bg-white";\n'})
        _write(repo, cps.SUPPRESSIONS_REL, _supp({}))
        _write(repo, "tools/portal/src/a.jsx", one)
        return base
    base = _base(repo, {}, {"tools/portal/src/a.jsx": one})
    if kind == "a":
        _write(repo, "tools/portal/src/a.jsx",
               DIRECTIVE + 'export const b = "bg-white text-red-500";\n')
    else:
        _write(repo, "tools/portal/src/a.jsx",
               DIRECTIVE + "export const b = `\nbg-white\ntext-red-500\n`;\n")
    return base


@needs_eslint
@pytest.mark.parametrize("kind", ["a", "b", "c"])
def test_exemption_growth_fails_without_bypass(repo, capsys, kind):
    base = _grown(repo, kind)
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "tools/portal/src/a.jsx:2  -- dark code preview" in out
    assert "bypass-lint: palette-exemption" in out  # the way out is named
    assert "BYPASSED" not in out


@needs_eslint
@pytest.mark.parametrize("kind", ["a", "b", "c"])
def test_exemption_growth_passes_with_bypass_and_prints_reason(repo, capsys, monkeypatch, kind):
    base = _grown(repo, kind)
    monkeypatch.setenv("PR_BODY", BYPASS)
    rc, out = _run(base, capsys)
    assert rc == 0, out
    assert "BYPASSED" in out
    assert "the code preview is dark in both themes on purpose" in out
    assert "tools/portal/src/a.jsx:2  -- dark code preview" in out  # still listed


@needs_eslint
def test_bypass_is_read_from_pr_body_file(repo, capsys, tmp_path):
    base = _grown(repo, "a")
    body = tmp_path / "body.md"
    body.write_text(BYPASS, encoding="utf-8")
    rc, out = _run(base, capsys, "--pr-body-file", str(body))
    assert rc == 0, out
    assert "the code preview is dark in both themes on purpose" in out


@needs_eslint
@pytest.mark.parametrize("body", [
    "Summary\n\nNo bypass here.\n",
    # one line: the §4 parser wants `reason:` on the next line
    "bypass-lint: palette-exemption — the code preview is dark on purpose\n",
    "bypass-lint: palette-exemption\n",
    "bypass-lint: codename-leak\nreason: an ADR cites a codename as history\n",
    *issue_table("palette-exemption").values(),  # #4442
], ids=["no-tag", "one-line", "no-reason", "other-lint", *issue_table("x")])
def test_missing_or_malformed_bypass_does_not_pass(repo, capsys, monkeypatch, body):
    base = _grown(repo, "a")
    monkeypatch.setenv("PR_BODY", body)
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "BYPASSED" not in out


@needs_eslint
def test_bypass_does_not_cover_a_suppressions_rise(repo, capsys, monkeypatch):
    """The bypass is for exemptions only: a rise in the bulk suppressions
    still fails with it in the PR body."""
    base = _grown(repo, "a")
    _write(repo, cps.SUPPRESSIONS_REL, _supp({"src/a.jsx": 1}))
    monkeypatch.setenv("PR_BODY", BYPASS)
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "src/a.jsx: da/no-tailwind-palette count rose 0 -> 1" in out


@needs_eslint
def test_exemption_growth_fails_when_base_has_no_suppressions_file(repo, capsys):
    _write(repo, "tools/portal/src/a.jsx", 'export const b = "p-2";\n')
    base = _commit(repo)
    _write(repo, "tools/portal/src/a.jsx", DIRECTIVE + 'export const b = "bg-white";\n')
    _write(repo, cps.SUPPRESSIONS_REL, _supp({}))
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "does not exist at" in out


# --- renames: the base text is linted under its OLD path ---

SMUGGLE = (DIRECTIVE + 'export const b = "bg-white text-red-500 bg-black text-blue-700";\n'
           + BODY)


@needs_eslint
@pytest.mark.parametrize("old", ["tools/portal/tests/fixtures-x/Smuggle.jsx",
                                 "tools/portal/src/Smuggle.jsx.bak"],
                         ids=["from-tests", "from-non-js-suffix"])
def test_exemptions_renamed_into_scope_fail(repo, capsys, old):
    """At the base the old path was not linted, so its directive suppressed
    nothing there: a pure rename (R100) into src/ adds 4 exemptions."""
    base = _base(repo, {}, {old: SMUGGLE})
    _git(repo, "mv", old, "tools/portal/src/Smuggle.jsx")
    status = _git(repo, "diff", "--name-status", "-M", base, "--", "tools/portal")
    assert status.startswith("R100"), status
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "tools/portal/src/Smuggle.jsx: 0 -> 4 suppressed" in out


@needs_eslint
def test_rename_within_scope_keeps_exemptions(repo, capsys):
    base = _base(repo, {}, {"tools/portal/src/Old.jsx": SMUGGLE})
    _git(repo, "mv", "tools/portal/src/Old.jsx", "tools/portal/src/New.jsx")
    rc, out = _run(base, capsys)
    assert rc == 0, out
    assert "suppressed by" not in out


# --- several rules (#4404): each counted and bypassed on its own ---

#: One offending line per ratcheted rule, and the lint-name that bypasses it.
OFFENDERS = {
    "da/no-tailwind-palette": ('export const b = "bg-white";\n', "palette-exemption"),
    "da/no-hardcoded-hex": ('export const c = "#abcdef";\n', "hex-exemption"),
    "da/no-hardcoded-px": ("export const el = <div style={{ padding: '12px' }} />;\n", "px-exemption"),
    "da/no-saturated-text-token": ("export const s = { color: 'var(--da-color-error)' };\n",
                                   "text-token-exemption"),
}


def test_offenders_cover_every_ratcheted_rule():
    assert {r: b for r, (_, b) in OFFENDERS.items()} == cps.load_ratchet()


def _directive(rule: str) -> str:
    return f"// eslint-disable-next-line {rule} -- deliberate on purpose\n"


def _bypass(name: str) -> str:
    return f"Summary\n\nbypass-lint: {name}\nreason: deliberate on purpose, reviewed\n"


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
def test_each_rule_new_exemption_fails_then_its_bypass_passes(repo, capsys, monkeypatch, rule):
    line, name = OFFENDERS[rule]
    base = _base(repo, {}, {"tools/portal/src/a.jsx": 'export const a = "p-2";\n'})
    _write(repo, "tools/portal/src/a.jsx", 'export const a = "p-2";\n' + _directive(rule) + line)
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert f"{rule} reports suppressed by directives grew" in out
    assert "tools/portal/src/a.jsx:3  -- deliberate on purpose (1 個)" in out
    assert f"bypass-lint: {name}" in out
    monkeypatch.setenv("PR_BODY", _bypass(name))
    rc, out = _run(base, capsys)
    assert rc == 0, out
    assert f"BYPASSED via PR body (bypass-lint: {name})" in out


@needs_eslint
@pytest.mark.parametrize("rule", sorted(r for r in OFFENDERS if r != RULE))
def test_another_rules_bypass_does_not_pass(repo, capsys, monkeypatch, rule):
    """`palette-exemption` vouches for palette exemptions only."""
    line, _ = OFFENDERS[rule]
    base = _base(repo, {}, {"tools/portal/src/a.jsx": 'export const a = "p-2";\n'})
    _write(repo, "tools/portal/src/a.jsx", 'export const a = "p-2";\n' + _directive(rule) + line)
    monkeypatch.setenv("PR_BODY", _bypass("palette-exemption"))
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "BYPASSED" not in out


@needs_eslint
def test_two_rules_grown_need_both_bypasses(repo, capsys, monkeypatch):
    hex_line, hex_name = OFFENDERS["da/no-hardcoded-hex"]
    px_line, px_name = OFFENDERS["da/no-hardcoded-px"]
    base = _base(repo, {}, {"tools/portal/src/a.jsx": 'export const a = "p-2";\n'})
    _write(repo, "tools/portal/src/a.jsx", 'export const a = "p-2";\n'
           + _directive("da/no-hardcoded-hex") + hex_line
           + _directive("da/no-hardcoded-px") + px_line)
    monkeypatch.setenv("PR_BODY", _bypass(hex_name))
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "BYPASSED via PR body (bypass-lint: hex-exemption)" in out
    assert "bypass-lint: px-exemption" in out
    monkeypatch.setenv("PR_BODY", _bypass(hex_name) + "\n" + _bypass(px_name))
    rc, out = _run(base, capsys)
    assert rc == 0, out


@needs_eslint
@pytest.mark.parametrize("rule", sorted(r for r in OFFENDERS if r != RULE))
@pytest.mark.parametrize("old", ["tools/portal/tests/fixtures-x/Smuggle.jsx",
                                 "tools/portal/src/Smuggle.jsx.bak"],
                         ids=["from-tests", "from-non-js-suffix"])
def test_each_rule_exemptions_renamed_into_scope_fail(repo, capsys, rule, old):
    """The #4435 shape for every rule: a pure rename (R100) of a file whose
    directive suppressed nothing at the base adds its exemptions."""
    line, _ = OFFENDERS[rule]
    base = _base(repo, {}, {old: _directive(rule) + line + BODY})
    _git(repo, "mv", old, "tools/portal/src/Smuggle.jsx")
    status = _git(repo, "diff", "--name-status", "-M", base, "--", "tools/portal")
    assert status.startswith("R100"), status
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert f"{rule} reports suppressed by directives grew" in out
    assert "tools/portal/src/Smuggle.jsx: 0 -> 1 suppressed" in out


# --- a rule the change introduces (not ratcheted at the base) ---

def _base_ratchet(repo: Path, rules: list[str] | None) -> None:
    """Rewrite (or, with None, delete) the base's ratchet-rules.json."""
    p = repo / cps.RATCHET_REL
    if rules is None:
        p.unlink()
        return
    full = json.loads(cps.RATCHET_JSON.read_text(encoding="utf-8"))
    full["rules"] = {r: full["rules"][r] for r in rules}
    p.write_text(json.dumps(full), encoding="utf-8")


@needs_eslint
def test_a_rule_new_in_this_change_is_its_baseline(repo, capsys):
    _base_ratchet(repo, [RULE])
    line, _ = OFFENDERS["da/no-hardcoded-hex"]
    base = _base(repo, {"src/a.jsx": 2}, {"tools/portal/src/a.jsx": 'export const a = "p-2";\n'})
    _write(repo, cps.RATCHET_REL, cps.RATCHET_JSON.read_text(encoding="utf-8"))
    _write(repo, cps.SUPPRESSIONS_REL, _supp({"src/a.jsx": {RULE: {"count": 2},
                                                             "da/no-hardcoded-hex": {"count": 5}}}))
    _write(repo, "tools/portal/src/a.jsx",
           'export const a = "p-2";\n' + _directive("da/no-hardcoded-hex") + line)
    rc, out = _run(base, capsys)
    assert rc == 0, out
    assert "note: da/no-hardcoded-hex is not ratcheted at" in out
    assert "its 5 suppression(s) are the baseline" in out
    assert "the exemptions above are its baseline" in out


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


@pytest.mark.parametrize("text", ["{", "[]", '{"rules": {}}', '{"rules": {"no-x": {"bypass": "x"}}}',
                                  '{"rules": {"da/a": {"bypass": "x"}, "da/b": {"bypass": "x"}}}',
                                  '{"rules": {"da/a": {}}}'])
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


def _head_ratchet(monkeypatch, tmp_path, drop: str, add: dict | None = None) -> None:
    """Point the head's ratchet-rules.json at a copy without ``drop`` (plus ``add``)."""
    full = json.loads(cps.RATCHET_JSON.read_text(encoding="utf-8"))
    del full["rules"][drop]
    full["rules"].update(add or {})
    p = tmp_path / "head-ratchet-rules.json"
    p.write_text(json.dumps(full), encoding="utf-8")
    monkeypatch.setattr(cps, "RATCHET_JSON", p)


def _remove_or_rename(repo, monkeypatch, tmp_path, kind: str) -> str:
    """Base ratchets px with 3 suppressed reports; the head drops px from the
    ratchet and its suppressions (remove), or moves both to a `-v2` key with
    its own bypass name (rename). Returns the base sha."""
    base = _base(repo, {"src/a.jsx": {RULE: {"count": 2}, PX: {"count": 3}}})
    if kind == "remove":
        _head_ratchet(monkeypatch, tmp_path, PX)
        _write(repo, cps.SUPPRESSIONS_REL, _supp({"src/a.jsx": {RULE: {"count": 2}}}))
    else:
        _head_ratchet(monkeypatch, tmp_path, PX, {f"{PX}-v2": {"bypass": "px-v2-exemption"}})
        _write(repo, cps.SUPPRESSIONS_REL, _supp({"src/a.jsx": {RULE: {"count": 2},
                                                                 f"{PX}-v2": {"count": 9}}}))
    return base


@needs_eslint
@pytest.mark.parametrize("kind", ["remove", "rename"])
def test_removing_or_renaming_a_ratcheted_rule_fails(repo, capsys, monkeypatch, tmp_path, kind):
    base = _remove_or_rename(repo, monkeypatch, tmp_path, kind)
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert f"{PX} is ratcheted at" in out
    assert "bypass-lint: px-exemption" in out  # the base's name, the only way out


@needs_eslint
@pytest.mark.parametrize("kind", ["remove", "rename"])
def test_removal_passes_only_with_the_base_rules_own_bypass(repo, capsys, monkeypatch, tmp_path, kind):
    base = _remove_or_rename(repo, monkeypatch, tmp_path, kind)
    monkeypatch.setenv("PR_BODY", _bypass("px-exemption"))
    rc, out = _run(base, capsys)
    assert rc == 0, out
    assert "BYPASSED via PR body (bypass-lint: px-exemption)" in out


@needs_eslint
@pytest.mark.parametrize("kind", ["remove", "rename"])
@pytest.mark.parametrize("name", ["palette-exemption", "hex-exemption", "px-v2-exemption"])
def test_another_bypass_does_not_pass_a_removal(repo, capsys, monkeypatch, tmp_path, kind, name):
    """Another rule's name, or the name the rename gives itself at the head,
    is not the base's px-exemption."""
    base = _remove_or_rename(repo, monkeypatch, tmp_path, kind)
    monkeypatch.setenv("PR_BODY", _bypass(name))
    rc, out = _run(base, capsys)
    assert rc == 1, out


@needs_eslint
def test_removing_the_palette_rule_from_a_legacy_base_fails(repo, capsys, monkeypatch, tmp_path):
    """A base without ratchet-rules.json still ratchets the palette rule."""
    _base_ratchet(repo, None)
    base = _base(repo, {"src/a.jsx": 2})
    _head_ratchet(monkeypatch, tmp_path, RULE)
    _write(repo, cps.SUPPRESSIONS_REL, _supp({}))
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "bypass-lint: palette-exemption" in out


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
    line = OFFENDERS[rule][0]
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
    line = OFFENDERS["da/no-hardcoded-hex"][0]
    base = _base(repo, {"src/a.jsx": {"da/no-hardcoded-hex": {"count": 1}}},
                 {"tools/portal/src/a.jsx": line + BODY})
    _write(repo, "tools/portal/src/a.jsx", BODY + line)
    rc, out = _run(base, capsys)
    assert rc == 0, out


@needs_eslint
def test_a_value_swapped_on_an_exempted_line_is_exemption_growth(repo, capsys, monkeypatch):
    base = _base(repo, {}, {"tools/portal/src/a.jsx": DIRECTIVE + 'export const b = "bg-white";\n'})
    _write(repo, "tools/portal/src/a.jsx", DIRECTIVE + 'export const b = "bg-black";\n')
    rc, out = _run(base, capsys)
    assert rc == 1, out
    assert "tools/portal/src/a.jsx: 1 -> 1 suppressed" in out
    assert "not exempted at the base:" in out and "'bg-black'" in out
    monkeypatch.setenv("PR_BODY", BYPASS)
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
