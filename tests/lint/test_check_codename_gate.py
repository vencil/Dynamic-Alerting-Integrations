"""Tests for scripts/tools/lint/check_codename_gate.py.

Layer 2 glossary-driven codename gate (#469). The lint replaces Layer 1's
hard-coded regex catalog with a glossary-sourced SSOT: internal codename
templates + approved customer-facing terms are parsed from docs/glossary.md,
and customer-facing files are scanned for (a) confirmed internal leaks and
(b) unregistered shape tokens to seed the glossary during the warn-mode soak.

Coverage:
  - compile_template: placeholder→regex, left look-behind (AB-1 ≠ {AE}-{N}),
    A–E bound, literal-escape of '.', '#'
  - load_glossary: **Term** approved extraction incl. FULLWIDTH （）parens,
    parenthetical abbreviation, Internal-table template parse, header/sep skip
  - _is_safe_token: ADR/TRK/CVE/SHA/UTF/semver pass; codenames don't
  - scan_line: internal hit (hard), approved pass, safe pass, unregistered
    discovery, internal span not double-counted as unregistered
  - real repo glossary: parses to a non-empty internal set (guards against a
    section rename silently disarming the gate)
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = REPO_ROOT / "scripts" / "tools" / "lint" / "check_codename_gate.py"

_spec = importlib.util.spec_from_file_location("check_codename_gate", _SCRIPT)
mod = importlib.util.module_from_spec(_spec)
sys.modules["check_codename_gate"] = mod
_spec.loader.exec_module(mod)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _lint_exemptions  # noqa: E402


# ============================================================
# compile_template
# ============================================================

@pytest.mark.parametrize("template,should_match,should_not", [
    ("TRK-{N}", ["TRK-1", "TRK-301"], ["TRK-", "ATRK-1", "TRKX-1"]),
    ("DEC-{X}", ["DEC-B", "DEC-f"], ["DEC-12", "DEC-"]),
    ("{AE}-{N}", ["B-1", "C-12", "E-9"], ["F-1", "Z-1", "AB-1", "1-1"]),
    ("S#{N}", ["S#74", "S#101"], ["S#", "XS#1"]),
    ("Phase .{x}", ["Phase .a", "Phase .c"], ["Phase .A", "Phase a", "Phase 1"]),
    ("Track {X}", ["Track A", "Track b"], ["Track 1", "Tracking A"]),
    ("Wave {N}", ["Wave 3", "Wave 12"], ["Wave A", "Wavelet 3"]),
    ("v{N}.{N}.{N}-final", ["v2.8.0-final"], ["v2.8.0", "v2.8.0-rc1"]),
])
def test_compile_template(template, should_match, should_not):
    rx = mod.compile_template(template)
    for s in should_match:
        assert rx.search(s), f"{template!r} should match {s!r}"
    for s in should_not:
        assert not rx.search(s), f"{template!r} should NOT match {s!r}"


def test_compile_template_left_boundary_blocks_embedded():
    # The look-behind must prevent matching inside a longer alnum run.
    rx = mod.compile_template("{AE}-{N}")
    assert not rx.search("FOOB-1")  # B preceded by word char → no match


@pytest.mark.parametrize("template,literal_text,negative", [
    # Regex metachars in the literal segments MUST be escaped, not interpreted.
    # Guards against re-injection / compilation panic (Gemini 💣3).
    ("Legacy-(OLD)-{N}", "Legacy-(OLD)-12", "Legacy-XOLDX-12"),
    ("Legacy-[OLD-{N}", "Legacy-[OLD-7", "Legacy-O-7"),
    ("A.B-{N}", "A.B-3", "AXB-3"),
])
def test_compile_template_escapes_regex_metachars(template, literal_text, negative):
    rx = mod.compile_template(template)  # must not raise
    assert rx.search(literal_text), f"{template!r} should match its literal form"
    assert not rx.search(negative), f"{template!r} metachars must be literal, not regex ops"


# ============================================================
# load_glossary
# ============================================================

_GLOSSARY_FIXTURE = """\
# 術語表

## A

**Alertmanager**
:   routing component.

**AST 遷移引擎 (AST Migration Engine)**
:   migrate core.

## M

**Maintenance Mode（維護模式）**
:   one of three states.

## 內部代號 — 禁止用於對外文件

> warning prose, template syntax explained here.

| 代號模式 | 說明 | 對外應改用 |
|---|---|---|
| `TD-{N}` | legacy ticket | feature name |
| `DEC-{X}` | decision tag | outcome |
| `{AE}-{N}` | letter-prefix id | feature name |

<!-- comment row should be ignored -->

## 相關資源

| 資源 | 用途 |
|------|------|
| x | y |
"""


@pytest.fixture()
def glossary(tmp_path):
    p = tmp_path / "glossary.md"
    p.write_text(_GLOSSARY_FIXTURE, encoding="utf-8")
    return p


def test_load_glossary_approved_terms(glossary):
    approved, _internal = mod.load_glossary(glossary)
    # ASCII-paren abbreviation + main term
    assert "alertmanager" in approved
    assert "ast migration engine" in approved  # parenthetical
    # FULLWIDTH-paren ZH term → clean English token registered
    assert "maintenance mode" in approved


def test_load_glossary_internal_templates(glossary):
    _approved, internal = mod.load_glossary(glossary)
    templates = {t for t, _rx in internal}
    assert templates == {"TD-{N}", "DEC-{X}", "{AE}-{N}"}
    # The "## 相關資源" table rows must NOT leak in as templates.
    assert all("|" not in t for t in templates)


def test_load_glossary_internal_regex_works(glossary):
    _approved, internal = mod.load_glossary(glossary)
    by_tmpl = {t: rx for t, rx in internal}
    assert by_tmpl["TD-{N}"].search("see TD-30 here")
    assert by_tmpl["{AE}-{N}"].search("B-4 leaked")


# ============================================================
# _is_safe_token
# ============================================================

@pytest.mark.parametrize("token,safe", [
    ("ADR-105", True),
    ("TRK-301", True),
    ("CVE-2024-1234", True),
    ("SHA-256", True),
    ("UTF-8", True),
    ("v2.8.0", True),
    ("DEC-B", False),
    ("B-1", False),
    ("Migration Toolkit", False),
])
def test_is_safe_token(token, safe):
    assert mod._is_safe_token(token) is safe


# ============================================================
# scan_line
# ============================================================

def _internal(templates):
    return [(t, mod.compile_template(t)) for t in templates]


def test_scan_line_internal_hit_is_hard():
    internal = _internal(["TD-{N}", "{AE}-{N}"])
    hits, unreg = mod.scan_line("regression in TD-30 and B-4", internal, set())
    matched = {m for _t, m in hits}
    assert matched == {"TD-30", "B-4"}
    # Internal spans must not double-report as unregistered.
    assert "TD-30" not in unreg and "B-4" not in unreg


def test_scan_line_approved_passes():
    internal = _internal(["TD-{N}"])
    approved = {"rule pack", "tenant manager"}
    hits, unreg = mod.scan_line("the Rule Pack and Tenant Manager", internal, approved)
    assert hits == []
    assert unreg == []  # both two-word-cap tokens are approved


def test_scan_line_safe_token_not_unregistered():
    internal = _internal(["TD-{N}"])
    hits, unreg = mod.scan_line("see ADR-501 and TRK-301 and CVE-2024-1", internal, set())
    assert hits == []
    assert unreg == []  # all three are built-in safe identifiers


def test_scan_line_unregistered_discovery():
    internal = _internal(["TD-{N}"])
    hits, unreg = mod.scan_line("the Quantum Sync feature", internal, set())
    assert hits == []
    assert "Quantum Sync" in unreg


def test_scan_line_enumeration_label_skipped():
    # "<Word> <single-letter>" is a doc enumeration label (Tier A, Option B,
    # Path A), not a codename (#710 soak noise reduction). Deterministic.
    internal = _internal(["TD-{N}"])
    _h, unreg = mod.scan_line("see Tier A, Option B and Path A here", internal, set())
    assert unreg == []
    # A real two-word term (both words >1 char) is still discovered.
    _h2, unreg2 = mod.scan_line("the Quantum Sync rollout", internal, set())
    assert "Quantum Sync" in unreg2


def test_scan_line_enumeration_skip_does_not_swallow_internal_codename():
    # "Track A" is a registered internal codename — it must still be reported
    # as a leak (caught by the internal-pattern scan), NOT silently dropped by
    # the single-letter enumeration filter.
    internal = _internal(["Track {X}"])
    hits, unreg = mod.scan_line("uses Track A internally", internal, set())
    assert {m for _t, m in hits} == {"Track A"}
    assert "Track A" not in unreg


def test_scan_line_http_header_fragment_safe():
    internal = _internal(["TD-{N}"])
    _h, unreg = mod.scan_line("forwards X-Forwarded and X-Request headers", internal, set())
    assert unreg == []  # HTTP header fragments are built-in safe


def test_scan_line_http_header_fragment_with_digits_safe():
    # Header fragments may contain digits/caps (X-B3-TraceId -> token "X-B3";
    # X-Amzn-... -> "X-Amzn"). The safe pattern must not be limited to
    # [A-Z][a-z]+ (external review on #712).
    internal = _internal(["TD-{N}"])
    for line in ["X-B3-TraceId propagation", "set X-Amzn-Trace-Id header"]:
        _h, unreg = mod.scan_line(line, internal, set())
        assert "X-B3" not in unreg and "X-Amzn" not in unreg, f"escaped on {line!r}: {unreg}"


@pytest.mark.parametrize("line", [
    "見 Option B，或是後續",   # fullwidth comma adhesion
    "(Option B) 方案",        # parenthesis adhesion
    "use Tier A. Next",       # period adhesion
    "Path A; then",           # semicolon adhesion
])
def test_scan_line_enumeration_skip_robust_to_adjacent_punctuation(line):
    # The shape regex's trailing \b excludes adhering punctuation, so the
    # enumeration token stays "<Word> <single-letter>" and is skipped — it must
    # NOT leak as e.g. "Option B，" (external review on #712).
    internal = _internal(["TD-{N}"])
    _h, unreg = mod.scan_line(line, internal, set())
    assert unreg == []


def test_scan_line_discover_false_skips_shape_but_keeps_internal():
    # --ci fast path: discover=False must skip the shape scan (no unregistered)
    # while the internal-pattern teeth still fire. A line with both a registered
    # leak and an unregistered shape token: only the leak is returned.
    internal = _internal(["TD-{N}"])
    hits, unreg = mod.scan_line("TD-9 and the Quantum Sync feature", internal, set(), discover=False)
    assert {m for _t, m in hits} == {"TD-9"}
    assert unreg == []
    # Contrast: with discover=True the shape token surfaces.
    _h2, unreg2 = mod.scan_line("the Quantum Sync feature", internal, set(), discover=True)
    assert "Quantum Sync" in unreg2


def test_scan_line_adjacent_family_extension_surfaces():
    # Regression for the substring-suppression FN: a registered internal
    # codename (DEC-B) must NOT hide a distinct adjacent shape token that
    # merely shares its prefix (DEC-Beta) — that family-extension is exactly
    # what discovery exists to catch.
    internal = _internal(["DEC-{X}"])
    hits, unreg = mod.scan_line("DEC-B and DEC-Beta ship", internal, set())
    assert {m for _t, m in hits} == {"DEC-B"}
    assert "DEC-Beta" in unreg


def test_scan_line_plural_fold():
    # "Rule Packs" (plural) should pass when "Rule Pack" (singular) is approved.
    internal = _internal(["TD-{N}"])
    _hits, unreg = mod.scan_line("the Rule Packs section", internal, {"rule pack"})
    assert unreg == []


def test_scan_line_internal_not_double_reported():
    internal = _internal(["TD-{N}"])
    hits, unreg = mod.scan_line("regression in TD-30", internal, set())
    assert {m for _t, m in hits} == {"TD-30"}
    assert "TD-30" not in unreg  # exact-match de-dup, not surfaced as unregistered


def test_scan_line_leading_determiner_skipped():
    # "The Migration" is sentence prose, not a codename (Gemini 💣2). The real
    # term ("Migration Toolkit") would be approved anyway; the determiner-led
    # bigram must not pollute the soak's distinct-token count.
    internal = _internal(["TD-{N}"])
    _h, unreg = mod.scan_line("The Migration Toolkit helps a lot", internal, set())
    assert "The Migration" not in unreg
    # But a non-determiner two-word term is still discovered.
    _h2, unreg2 = mod.scan_line("the Quantum Sync rollout", internal, set())
    assert "Quantum Sync" in unreg2


def test_scan_line_possessive_not_flagged():
    # Word boundary stops before the apostrophe, so "Manager's" yields the
    # approved token "Tenant Manager", not a spurious unregistered token.
    internal = _internal(["TD-{N}"])
    _h, unreg = mod.scan_line("the Tenant Manager's new UI", internal, {"tenant manager"})
    assert unreg == []


# ============================================================
# Real repo glossary smoke test
# ============================================================

def test_real_glossary_has_internal_templates():
    """If the Internal section is renamed/removed, the gate silently disarms.

    main() returns exit 2 on an empty internal set; this asserts the live
    glossary still parses, so a heading rename can't pass CI unnoticed.
    """
    approved, internal = mod.load_glossary()
    assert internal, "live docs/glossary.md must yield internal codename templates"
    assert len(approved) > 20


def test_zh_en_internal_table_parity():
    """ZH↔EN internal-codename table parity guard (review M3).

    The gate parses only the ZH SSOT; a maintainer editing only the EN table
    would silently diverge (check_bilingual_structure diffs headings, not table
    rows). Assert both editions register the identical template set so the EN
    mirror can't drift out of sync unnoticed.
    """
    import re as _re
    en_path = REPO_ROOT / "docs" / "glossary.en.md"
    en_section_re = _re.compile(r"^##\s+Explicitly Internal")
    _zh_appr, zh_int = mod.load_glossary()
    _en_appr, en_int = mod.load_glossary(en_path, internal_section_re=en_section_re)
    zh_templates = {t for t, _rx in zh_int}
    en_templates = {t for t, _rx in en_int}
    assert zh_templates == en_templates, (
        f"ZH/EN internal codename tables diverged: "
        f"ZH-only={zh_templates - en_templates}, EN-only={en_templates - zh_templates}"
    )


# ============================================================
# main() exit-code contract — the BLOCKING behavior (negative controls)
# ============================================================
#
# Phase B (#710/#713) makes the gate a blocking --ci hook. The tests above
# exercise scan_line() directly; these drive main() end-to-end so the wiring
# hit -> hard-count -> `return 1 if args.ci` and the bypass branch are guarded.
# A blocking gate with no negative-control test for its block could regress to
# always-exit-0 and ship green. main() hard-codes repo paths, so we monkeypatch
# REPO_ROOT + load_glossary + iter_files to inject a controlled fixture.

def _drive_main(monkeypatch, tmp_path, doc_text, *, argv, internal, approved=frozenset(),
                exemptions=""):
    doc = tmp_path / "doc.md"
    doc.write_text(doc_text, encoding="utf-8")
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(
        mod, "load_glossary",
        lambda *a, **k: (set(approved), [(t, mod.compile_template(t)) for t in internal]),
    )
    monkeypatch.setattr(mod, "iter_files", lambda _paths: [doc])
    monkeypatch.setattr(sys, "argv", ["check_codename_gate.py", *argv])
    monkeypatch.setattr(_lint_exemptions, "load_exemptions",
                        lambda root: _lint_exemptions.parse_exemptions(exemptions))
    return mod.main()


def _exemption(match: str, path: str = "doc.md") -> str:
    return (f'[[exemption]]\nlint = "codename-gate"\npath = "{path}"\n'
            f'match = "{match}"\nreason = "quoted as history"\n')


def test_main_ci_blocks_on_internal_leak(tmp_path, monkeypatch):
    rc = _drive_main(monkeypatch, tmp_path, "regression caused by TD-42 here",
                     argv=["--ci"], internal=["TD-{N}"])
    assert rc == 1  # confirmed internal leak under --ci must hard-fail


def test_main_ci_passes_on_clean_tree(tmp_path, monkeypatch):
    rc = _drive_main(monkeypatch, tmp_path, "a perfectly clean customer doc line",
                     argv=["--ci"], internal=["TD-{N}"])
    assert rc == 0


def test_main_ci_an_exemption_excuses_the_leak(tmp_path, monkeypatch, capsys):
    rc = _drive_main(monkeypatch, tmp_path, "mentions TD-42 intentionally",
                     argv=["--ci"], internal=["TD-{N}"], exemptions=_exemption("TD-42"))
    assert rc == 0
    assert "doc.md:1: 'TD-42' — quoted as history" in capsys.readouterr().out


def test_main_ci_an_exemption_for_another_file_keeps_the_leak_red(tmp_path, monkeypatch):
    rc = _drive_main(monkeypatch, tmp_path, "mentions TD-42 intentionally",
                     argv=["--ci"], internal=["TD-{N}"],
                     exemptions=_exemption("TD-42 intentionally", path="other.md"))
    assert rc == 1


def test_main_ci_an_exemption_covers_its_own_line_only(tmp_path, monkeypatch):
    # The entry's text is on line 1; the leak on line 2 is not excused by it.
    rc = _drive_main(monkeypatch, tmp_path, "mentions TD-42 intentionally\nand TD-43 too",
                     argv=["--ci"], internal=["TD-{N}"],
                     exemptions=_exemption("TD-42 intentionally"))
    assert rc == 1


def test_main_ci_an_exemption_that_excuses_nothing_is_stale(tmp_path, monkeypatch, capsys):
    """The gate reads every file whole: an entry with no finding left fails."""
    rc = _drive_main(monkeypatch, tmp_path, "a clean line; TD was renamed",
                     argv=["--ci"], internal=["TD-{N}"], exemptions=_exemption("TD was"))
    assert rc == 1
    assert "no longer match any finding" in capsys.readouterr().out


def test_main_an_invalid_exemption_file_is_rc2(tmp_path, monkeypatch, capsys):
    rc = _drive_main(monkeypatch, tmp_path, "clean", argv=["--ci"], internal=["TD-{N}"],
                     exemptions='[[exemption]]\nlint = "codename-gate"\n')
    assert rc == 2
    assert "missing required" in capsys.readouterr().err


def test_main_ci_ignores_a_pr_body_bypass(tmp_path, monkeypatch):
    """#4887: the PR-description bypass is gone; only the exemption file excuses."""
    monkeypatch.setenv("PR_BODY", "bypass-lint: codename-gate\nreason: legacy block\n")
    rc = _drive_main(monkeypatch, tmp_path, "mentions TD-42 intentionally",
                     argv=["--ci"], internal=["TD-{N}"])
    assert rc == 1


def test_main_strict_blocks_on_unregistered(tmp_path, monkeypatch):
    # Phase C readiness: --strict promotes unregistered shape tokens to hard.
    # internal set is non-empty (else main() early-returns 2).
    rc = _drive_main(monkeypatch, tmp_path, "the Quantum Sync subsystem",
                     argv=["--ci", "--strict"], internal=["TD-{N}"])
    assert rc == 1


def test_main_ci_non_strict_ignores_unregistered(tmp_path, monkeypatch):
    # Without --strict, an unregistered token must NOT block (it's discovery).
    rc = _drive_main(monkeypatch, tmp_path, "the Quantum Sync subsystem",
                     argv=["--ci"], internal=["TD-{N}"])
    assert rc == 0


@pytest.mark.parametrize("argv", [["--ci", "--strict"], ["--ci"]])
def test_an_unregistered_token_is_not_exemptable(tmp_path, monkeypatch, argv):
    # The hook runs --ci without --strict and skips discovery, so an entry for
    # an unregistered token could never be consumed there: it is refused in
    # both modes (--strict still blocks, plain --ci calls the entry stale).
    rc = _drive_main(monkeypatch, tmp_path, "the Quantum Sync subsystem",
                     argv=argv, internal=["TD-{N}"],
                     exemptions=_exemption("Quantum Sync"))
    assert rc == 1


def test_main_returns_2_on_empty_internal(tmp_path, monkeypatch):
    # Disarm guard: empty internal template set => exit 2 (glossary section
    # renamed / removed), never a silent pass.
    rc = _drive_main(monkeypatch, tmp_path, "anything", argv=["--ci"], internal=[])
    assert rc == 2


def test_portal_is_read_with_layer_1s_scope_and_parser():
    """#4402: Layer 2 scans the portal too, with Layer 1's own functions — the
    bundle's shipped files (iter_files) read through the parser
    (extract_visible_text), never line by line. The end-to-end cases (comments
    not leaks, visible text and JSON strings leaks, no inputs exit 2) are in
    test_check_codename_leak_portal.py."""
    import check_codename_leak as ccl
    assert ccl.PORTAL_ROOT in mod.DEFAULT_SCAN_PATHS
    assert mod.iter_files is ccl.iter_files
    assert mod.extract_visible_text is ccl.extract_visible_text
    assert mod.is_portal_file is ccl.is_portal_file


def test_portal_lines_keep_the_file_line_numbers():
    nodes = [(3, 5, "`a\nWave 2\nc`", 1, 5), (9, 9, '"x"')]
    assert mod.portal_lines(nodes) == [(3, "`a"), (4, "Wave 2"), (5, "c`"), (9, '"x"')]


# ============================================================
# main() over a shipped da-tools tool: its help text only (8b9dafb2d)
# ============================================================
# A shipped tool is read through Layer 1's help_lines, not line by line: what
# the tool can print is scanned, a comment or a docstring nobody prints is not.

def _drive_main_on_tool(monkeypatch, tmp_path, source, capsys):
    tool = tmp_path / "some_tool.py"
    tool.write_text(source, encoding="utf-8")
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(
        mod, "load_glossary",
        lambda *a, **k: (set(), [("TD-{N}", mod.compile_template("TD-{N}"))]))
    monkeypatch.setattr(mod, "iter_files", lambda _paths: [tool])
    monkeypatch.setattr(mod, "is_help_file", lambda fp: fp == tool)
    monkeypatch.setattr(sys, "argv", ["check_codename_gate.py", "--ci"])
    monkeypatch.delenv("PR_BODY", raising=False)
    rc = mod.main()
    return rc, capsys.readouterr()


def test_main_flags_a_codename_in_a_shipped_tools_help(tmp_path, monkeypatch, capsys):
    rc, out = _drive_main_on_tool(monkeypatch, tmp_path, (
        "import argparse\n"
        "p = argparse.ArgumentParser(\n"
        "    description='fixes the TD-42 regression')\n"), capsys)
    assert rc == 1
    assert "some_tool.py:3: 'TD-42'" in out.out, out.out


def test_main_ignores_a_codename_the_tool_never_prints(tmp_path, monkeypatch, capsys):
    rc, out = _drive_main_on_tool(monkeypatch, tmp_path, (
        "# TD-42: why this exists\n"
        "def helper():\n"
        "    \"\"\"Workaround for TD-43.\"\"\"\n"
        "    return 'clean output'\n"), capsys)
    assert rc == 0, out.out
    assert "Internal leaks:          0" in out.out, out.out


def test_main_a_shipped_tool_it_cannot_parse_is_no_verdict(tmp_path, monkeypatch, capsys):
    """Unparseable help is not clean help: exit 2, the file named."""
    rc, out = _drive_main_on_tool(monkeypatch, tmp_path, "def broken(:\n", capsys)
    assert rc == 2
    assert out.err.startswith("ERROR: ") and "some_tool.py" in out.err, out.err
    assert "help text was not read" in out.err, out.err


def test_the_exemption_scope_is_what_the_widest_scan_reads(tmp_path, monkeypatch):
    """#4887: an entry is in scope only for a file --scope full reads; binary
    files come back from Layer 1 but are skipped."""
    doc, png = tmp_path / "doc.md", tmp_path / "img.png"
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    asked = []
    monkeypatch.setattr(mod, "iter_files",
                        lambda paths: asked.append(paths) or [doc, png])
    mod._exemption_scope.cache_clear()
    try:
        assert [p.name for p in mod.gate_files(mod.FULL_SCAN_PATHS)] == ["doc.md"]
        assert mod.in_exemption_scope("doc.md")
        assert not mod.in_exemption_scope("img.png")
        assert asked[-1] == mod.FULL_SCAN_PATHS
    finally:
        mod._exemption_scope.cache_clear()


def test_the_glossary_editions_are_not_read_through_layer_1_alone():
    """#4941: the gate keeps no list of its own; the glossary editions stay out
    because Layer 1's iter_files leaves CODENAME_SUBJECT_FILES out."""
    read = {p.relative_to(mod.REPO_ROOT).as_posix()
            for p in mod.gate_files(mod.FULL_SCAN_PATHS)}
    assert "docs/glossary.md" not in read
    assert "docs/glossary.en.md" not in read
