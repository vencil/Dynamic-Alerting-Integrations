#!/usr/bin/env python3
"""Tests for check_design_token_usage.py — Design token usage lint."""

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Path setup (mirror conftest pattern)
# ---------------------------------------------------------------------------
TESTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(TESTS_DIR)
sys.path.insert(0, os.path.join(REPO_ROOT, "scripts", "tools", "lint"))

import check_design_token_usage as dtu  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def jsx_file_clean(tmp_path):
    """JSX file using only design tokens (no violations)."""
    content = textwrap.dedent("""\
        export function Button({ label }) {
          return (
            <button
              style={{
                color: 'var(--da-color-text-primary)',
                backgroundColor: 'var(--da-color-bg-secondary)',
                padding: 'var(--da-space-2)',
                fontSize: 'var(--da-font-size-body)',
              }}
            >
              {label}
            </button>
          );
        }
    """)
    p = tmp_path / "clean.jsx"
    p.write_text(content, encoding="utf-8")
    return p


@pytest.fixture
def jsx_file_hex_violation(tmp_path):
    """JSX file with hardcoded hex color."""
    content = textwrap.dedent("""\
        export function Card() {
          return (
            <div style={{ backgroundColor: '#64748b' }}>
              Card content
            </div>
          );
        }
    """)
    p = tmp_path / "hex_violation.jsx"
    p.write_text(content, encoding="utf-8")
    return p


@pytest.fixture
def jsx_file_hex_exempt(tmp_path):
    """JSX file with hardcoded hex but marked with token-exempt."""
    content = textwrap.dedent("""\
        export function Gradient() {
          return (
            <div style={{ color: '#a0aec0' }}> /* token-exempt */
              Special gradient
            </div>
          );
        }
    """)
    p = tmp_path / "hex_exempt.jsx"
    p.write_text(content, encoding="utf-8")
    return p


@pytest.fixture
def jsx_file_hex_in_comment(tmp_path):
    """JSX file with hex color in comment (should be ignored)."""
    content = textwrap.dedent("""\
        export function Demo() {
          // Use #64748b for neutral shades
          return (
            <div>
              Demo
            </div>
          );
        }
    """)
    p = tmp_path / "hex_in_comment.jsx"
    p.write_text(content, encoding="utf-8")
    return p


@pytest.fixture
def jsx_file_px_violation(tmp_path):
    """JSX file with hardcoded px value in style."""
    content = textwrap.dedent("""\
        export function Text() {
          return (
            <span style={{ fontSize: '14px', lineHeight: '20px' }}>
              Body text
            </span>
          );
        }
    """)
    p = tmp_path / "px_violation.jsx"
    p.write_text(content, encoding="utf-8")
    return p


@pytest.fixture
def jsx_file_px_small(tmp_path):
    """JSX file with small px values (borders/hairlines, should be exempt)."""
    content = textwrap.dedent("""\
        export function Border() {
          return (
            <div style={{ borderWidth: '1px', borderRadius: '2px' }}>
              Hairline border
            </div>
          );
        }
    """)
    p = tmp_path / "px_small.jsx"
    p.write_text(content, encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# Tests for check_hardcoded_hex_colors
# ---------------------------------------------------------------------------

class TestHexColors:
    def test_clean_file(self, jsx_file_clean):
        content = jsx_file_clean.read_text(encoding="utf-8")
        issues = dtu.check_hardcoded_hex_colors(content, jsx_file_clean.name)
        assert issues == []

    def test_hex_color_violation(self, jsx_file_hex_violation):
        content = jsx_file_hex_violation.read_text(encoding="utf-8")
        issues = dtu.check_hardcoded_hex_colors(content, jsx_file_hex_violation.name)
        assert len(issues) == 1
        assert issues[0]["hex"] == "#64748b"
        assert issues[0]["line"] == 3

    def test_hex_exempt_comment(self, jsx_file_hex_exempt):
        content = jsx_file_hex_exempt.read_text(encoding="utf-8")
        issues = dtu.check_hardcoded_hex_colors(content, jsx_file_hex_exempt.name)
        assert issues == []

    def test_hex_in_comment(self, jsx_file_hex_in_comment):
        content = jsx_file_hex_in_comment.read_text(encoding="utf-8")
        issues = dtu.check_hardcoded_hex_colors(content, jsx_file_hex_in_comment.name)
        assert issues == []

    def test_hex_reasoned_token_exempt_honored(self):
        """/* token-exempt: <reason> */ suppresses hex findings too (#444 B3).
        The old exact-string check only honored the bare /* token-exempt */."""
        issues = dtu.check_hardcoded_hex_colors(
            "<div style={{ color: '#ff0000' /* token-exempt: brand red */ }} />",
            "x.jsx",
        )
        assert issues == []

    def test_hex_in_block_comment_continuation_not_flagged(self):
        """#444 B4: a hex-shaped token inside a /* */ block comment — including
        a continuation line that does NOT start with '*' — must not be flagged.
        Real example: an issue ref like (extracted in PR #153)."""
        content = (
            "/* ErrorBoundary notes\n"
            "   extracted from foo.jsx in PR #153 (see also #160)\n"
            "*/\n"
            "const s = { color: '#abcdef' };\n"
        )
        issues = dtu.check_hardcoded_hex_colors(content, "x.jsx")
        # Only the real #abcdef survives; #153 / #160 in the comment are gone.
        assert [i["hex"] for i in issues] == ["#abcdef"]

    def test_hex_in_yaml_frontmatter_not_flagged(self):
        """#444 B4: jsx-loader frontmatter prose carries issue refs (PR #158)
        that are hex-shaped but not colors. The leading --- ... --- block is
        stripped before scanning."""
        content = (
            "---\n"
            "title: TenantCard\n"
            "purpose: |\n"
            "  Deferred in PR #158; scaffolded by tool (PR #160).\n"
            "---\n"
            "const s = { color: '#abcdef' };\n"
        )
        issues = dtu.check_hardcoded_hex_colors(content, "x.jsx")
        assert [i["hex"] for i in issues] == ["#abcdef"]

    def test_hex_trailing_block_comment_keeps_real_violation(self):
        """A real hex on the same line as a trailing /* */ comment is still
        caught (blanking, not whole-line skipping)."""
        issues = dtu.check_hardcoded_hex_colors(
            "const s = { color: '#abcdef' }; /* see #153 */", "x.jsx"
        )
        assert [i["hex"] for i in issues] == ["#abcdef"]

    def test_url_scheme_not_treated_as_line_comment(self):
        """#444 B4 self-review catch: the // in https:// must NOT be read as a
        line comment — doing so blanks the rest of the line and would hide a
        real violation after the URL. Found by adversarial self-review."""
        # URL followed by a real hex on the same line: hex must still report.
        issues = dtu.check_hardcoded_hex_colors(
            "const u = 'https://x.com'; const c = '#abcdef';", "x.jsx"
        )
        assert [i["hex"] for i in issues] == ["#abcdef"]
        # A genuine // comment AFTER a URL string still suppresses.
        issues2 = dtu.check_hardcoded_hex_colors(
            "const u = 'https://x.com'; // note #ff0000", "x.jsx"
        )
        assert issues2 == []

    def test_hex_white_and_black_exempt(self, tmp_path):
        """#fff and #000 should be exempt (too common)."""
        content = textwrap.dedent("""\
            <div style={{ color: '#fff', bg: '#000' }}>
              Test
            </div>
        """)
        p = tmp_path / "test.jsx"
        p.write_text(content, encoding="utf-8")
        issues = dtu.check_hardcoded_hex_colors(content, "test.jsx")
        assert issues == []


# ---------------------------------------------------------------------------
# Tests for check_hardcoded_px_values
# ---------------------------------------------------------------------------

class TestPxValues:
    def test_clean_file(self, jsx_file_clean):
        content = jsx_file_clean.read_text(encoding="utf-8")
        issues = dtu.check_hardcoded_px_values(content, jsx_file_clean.name)
        assert issues == []

    def test_px_violation(self, jsx_file_px_violation):
        content = jsx_file_px_violation.read_text(encoding="utf-8")
        issues = dtu.check_hardcoded_px_values(content, jsx_file_px_violation.name)
        assert len(issues) >= 1
        # At least one violation for 14px or 20px
        px_values = [issue["px"] for issue in issues]
        assert any(px in px_values for px in ["14px", "20px"])

    def test_px_small_exempt(self, jsx_file_px_small):
        """1px and 2px should be exempt (borders/hairlines)."""
        content = jsx_file_px_small.read_text(encoding="utf-8")
        issues = dtu.check_hardcoded_px_values(content, jsx_file_px_small.name)
        assert issues == []

    def test_no_style_attr(self, tmp_path):
        """Lines without style= or style =should be skipped."""
        content = textwrap.dedent("""\
            <div className="container">
              fontSize: '14px'
            </div>
        """)
        p = tmp_path / "test.jsx"
        p.write_text(content, encoding="utf-8")
        issues = dtu.check_hardcoded_px_values(content, "test.jsx")
        # Should not flag since no style= present
        assert issues == []

    # --- #444 Phase 1 B3: non-px units must not be misread as px ---
    def test_percent_not_flagged_as_px(self):
        """width: '100%' must NOT be reported as 100px (the regex used to drop
        the unit and treat the bare number as px)."""
        issues = dtu.check_hardcoded_px_values(
            "<div style={{ width: '100%', maxWidth: '60px' }} />", "x.jsx"
        )
        pxes = [i["px"] for i in issues]
        assert "100px" not in pxes
        assert pxes == ["60px"]

    def test_other_css_units_not_flagged(self):
        """vh/vw/em/rem/fr/ms are legitimate non-px units, never flagged."""
        for val in ("100vh", "50vw", "2em", "300ms", "1fr"):
            issues = dtu.check_hardcoded_px_values(
                f"<div style={{{{ x: '{val}' }}}} />", "x.jsx"
            )
            assert issues == [], f"{val} should not be flagged as px"

    def test_unitless_number_still_px(self):
        """React maps a unitless numeric style value to px, so it IS a finding."""
        issues = dtu.check_hardcoded_px_values(
            "<div style={{ fontSize: 24 }} />", "x.jsx"
        )
        assert any(i["px"] == "24px" for i in issues)

    def test_px_reasoned_token_exempt_honored(self):
        """/* token-exempt: <reason> */ suppresses px findings (#444 B3)."""
        issues = dtu.check_hardcoded_px_values(
            "<div style={{ maxWidth: '900px' /* token-exempt: page width */ }} />",
            "x.jsx",
        )
        assert issues == []

    def test_px_in_block_comment_not_flagged(self):
        """#444 B4: a px value mentioned inside a block comment is not a real
        style and must not be flagged."""
        content = (
            "/* layout note: was 48px before redesign */\n"
            "<div style={{ fontSize: '14px' }} />\n"
        )
        issues = dtu.check_hardcoded_px_values(content, "x.jsx")
        assert [i["px"] for i in issues] == ["14px"]


# ---------------------------------------------------------------------------
# Tests for check_saturated_token_as_text (#885/#904 stroke-as-text guard)
# ---------------------------------------------------------------------------

class TestSaturatedTokenAsText:
    def test_bare_error_token_as_text_flagged(self):
        issues = dtu.check_saturated_token_as_text(
            '<p className="text-xs text-[color:var(--da-color-error)]">bad</p>', "x.jsx"
        )
        assert len(issues) == 1
        assert issues[0]["token"] == "--da-color-error"
        assert issues[0]["suggestion"] == "--da-color-error-text"
        assert issues[0]["line"] == 1

    def test_warning_token_as_text_flagged(self):
        issues = dtu.check_saturated_token_as_text(
            '<p className="text-[color:var(--da-color-warning)]">bad</p>', "x.jsx"
        )
        assert [i["suggestion"] for i in issues] == ["--da-color-warning-text"]

    def test_text_variant_is_the_fix_not_flagged(self):
        """The AA -text variant is the FIX — must never be flagged (else the lint
        would reject its own remediation; the trailing \\) anchors the bare token)."""
        assert dtu.check_saturated_token_as_text(
            '<p className="text-[color:var(--da-color-error-text)]">ok</p>', "x.jsx"
        ) == []
        assert dtu.check_saturated_token_as_text(
            '<p className="text-[color:var(--da-color-warning-text)]">ok</p>', "x.jsx"
        ) == []

    def test_border_and_bg_not_flagged(self):
        """Saturated token is CORRECT for strokes/borders/backgrounds — only the
        text- utility is the violation."""
        assert dtu.check_saturated_token_as_text(
            '<p className="border-l-2 border-[color:var(--da-color-error)] '
            'bg-[color:var(--da-color-error-soft)]">ok</p>', "x.jsx"
        ) == []

    def test_info_and_success_not_flagged(self):
        """info (#2563eb ~5.2:1) / success (#047857 ~5.5:1) already pass AA as text
        on white and have NO -text variant — out of scope for this rule."""
        assert dtu.check_saturated_token_as_text(
            '<p className="text-[color:var(--da-color-info)] '
            'text-[color:var(--da-color-success)]">ok</p>', "x.jsx"
        ) == []

    def test_real_904_shape_border_kept_text_swapped(self):
        """The exact #904 line shape: border stays saturated, text uses -text →
        zero findings; the pre-fix form (bare text- token) → exactly one."""
        fixed = ('<p className="border-l-2 border-[color:var(--da-color-error)] '
                 'text-[color:var(--da-color-error-text)]">fixed</p>')
        assert dtu.check_saturated_token_as_text(fixed, "x.jsx") == []
        broken = ('<p className="border-l-2 border-[color:var(--da-color-error)] '
                  'text-[color:var(--da-color-error)]">broken</p>')
        assert len(dtu.check_saturated_token_as_text(broken, "x.jsx")) == 1

    def test_token_exempt_marker_honored(self):
        """A documented exemption (e.g. genuinely on a dark background where the
        saturated token passes) suppresses the finding, like the other checks."""
        assert dtu.check_saturated_token_as_text(
            '<p className="text-[color:var(--da-color-error)]"> '
            '/* token-exempt: rendered on dark hero bg */ </p>', "x.jsx"
        ) == []

    def test_pattern_inside_comment_not_flagged(self):
        """The bad pattern quoted in a // or /* */ comment is not real code."""
        assert dtu.check_saturated_token_as_text(
            '// avoid text-[color:var(--da-color-error)] here — use the -text variant',
            "x.jsx",
        ) == []

    # --- (c2) inline / style-object FOREGROUND form (className regex's blind spot) ---

    def test_inline_color_error_flagged(self):
        """A bare saturated token on the `color:` inline foreground key IS flagged —
        this is the className regex's blind spot the extension closes."""
        issues = dtu.check_saturated_token_as_text(
            "<span style={{ color: 'var(--da-color-error)' }}>bad</span>", "x.jsx"
        )
        assert len(issues) == 1
        assert issues[0]["token"] == "--da-color-error"
        assert issues[0]["suggestion"] == "--da-color-error-text"
        assert issues[0]["line"] == 1

    def test_colors_map_text_entry_warning_flagged(self):
        """The `text:` key of a colors-map (TIER_COLORS/GROUP_COLORS convention),
        applied downstream as `color: c.text`, IS flagged."""
        issues = dtu.check_saturated_token_as_text(
            "  B: { bg: 'var(--da-color-warning-soft)', "
            "text: 'var(--da-color-warning)', label: 'Partial' },",
            "x.jsx",
        )
        assert [i["suggestion"] for i in issues] == ["--da-color-warning-text"]

    def test_textcolor_alias_key_flagged(self):
        """`textColor:` (camelCase foreground alias) is in the allow-list."""
        issues = dtu.check_saturated_token_as_text(
            "const s = { textColor: 'var(--da-color-error)' };", "x.jsx"
        )
        assert [i["suggestion"] for i in issues] == ["--da-color-error-text"]

    def test_inline_background_border_stroke_not_flagged(self):
        """A saturated hue is CORRECT for backgrounds / borders / strokes / fills —
        these foreground-key look-alikes must NOT be flagged."""
        for prop in (
            "background", "backgroundColor", "bg",
            "border", "borderColor", "stroke", "fill",
        ):
            src = f"const s = {{ {prop}: 'var(--da-color-error)' }};"
            assert dtu.check_saturated_token_as_text(src, "x.jsx") == [], (
                f"{prop} must not be flagged (saturated is correct for it)"
            )

    def test_inline_text_and_soft_variants_not_flagged(self):
        """The `-text` variant (the fix) and the `-soft` background on a foreground
        key are both correct — never flagged (the trailing \\) anchors the bare token)."""
        assert dtu.check_saturated_token_as_text(
            "const s = { color: 'var(--da-color-error-text)' };", "x.jsx"
        ) == []
        assert dtu.check_saturated_token_as_text(
            "const s = { color: 'var(--da-color-warning-text)' };", "x.jsx"
        ) == []
        # A -soft token would be an odd choice for text but must still not match
        # the bare-token anchor (it is not the error/warning token this rule targets).
        assert dtu.check_saturated_token_as_text(
            "const s = { color: 'var(--da-color-error-soft)' };", "x.jsx"
        ) == []

    def test_inline_info_success_not_flagged(self):
        """info/success as an inline foreground already pass AA and have no -text
        variant — out of scope for this rule."""
        assert dtu.check_saturated_token_as_text(
            "const s = { color: 'var(--da-color-info)' };", "x.jsx"
        ) == []
        assert dtu.check_saturated_token_as_text(
            "const s = { color: 'var(--da-color-success)' };", "x.jsx"
        ) == []

    def test_inline_token_exempt_marker_honored(self):
        """`/* token-exempt */` suppresses the inline foreground finding too."""
        assert dtu.check_saturated_token_as_text(
            "const s = { color: 'var(--da-color-error)' }; "
            "/* token-exempt: rendered on dark hero bg */",
            "x.jsx",
        ) == []

    def test_inline_pattern_inside_comment_not_flagged(self):
        """The inline bad pattern quoted in a // or /* */ comment is not real code."""
        assert dtu.check_saturated_token_as_text(
            "// e.g. color: 'var(--da-color-error)' — use the -text variant instead",
            "x.jsx",
        ) == []
        assert dtu.check_saturated_token_as_text(
            "/* legacy: color: 'var(--da-color-warning)' */\nconst ok = true;",
            "x.jsx",
        ) == []

    def test_className_form_not_double_counted_by_inline(self):
        """A line carrying only the (c1) className form yields exactly ONE finding —
        the inline regex must not also match it (its `color:var` has no quote)."""
        issues = dtu.check_saturated_token_as_text(
            '<p className="text-[color:var(--da-color-error)]">bad</p>', "x.jsx"
        )
        assert len(issues) == 1
        assert issues[0]["suggestion"] == "--da-color-error-text"

    # --- (c2) TERNARY / CONDITIONAL foreground coverage (the #1074 widening) ---
    # The prior inline regex required a quote IMMEDIATELY after `color:`, so a bare
    # saturated token inside a ternary/conditional VALUE slipped through. The value
    # scan now catches a bare `var(--da-color-(error|warning))` anywhere in the
    # foreground property's value, bounded to that property (stops at the next
    # ,/;/}/newline) so a sibling non-foreground property is never mis-attributed.

    def test_ternary_foreground_bare_error_flagged(self):
        """Real #1074 regression shape (multi-tenant-comparison): a bare saturated
        token in a ternary foreground value IS flagged — the widening's core job."""
        issues = dtu.check_saturated_token_as_text(
            "  const s = { color: isOutlier ? 'var(--da-color-error)' "
            ": 'var(--da-color-tag-fg)' };",
            "x.jsx",
        )
        assert [i["suggestion"] for i in issues] == ["--da-color-error-text"]

    def test_nested_ternary_foreground_bare_flagged(self):
        """Real #1074 regression shape (notification nesting): the bare true-branch
        of a nested `over ? … : near ? … : …` foreground ternary is flagged."""
        issues = dtu.check_saturated_token_as_text(
            "  color: isOverLimit ? 'var(--da-color-error)' "
            ": isNearLimit ? 'var(--da-color-warning)' "
            ": 'var(--da-color-success)',",
            "x.jsx",
        )
        # First bare saturated branch flags the property (one finding per property).
        assert len(issues) == 1
        assert issues[0]["suggestion"] == "--da-color-error-text"

    def test_trap1_sibling_nonfg_property_not_misattributed(self):
        """TRAP 1 (the critical false-positive + anti-tautology test). A saturated
        token on a SIBLING non-foreground property on the SAME line must NOT be
        attributed to the foreground key. BOTH orderings must be clean; the
        `background`-AFTER-`color` case is load-bearing — it FALSE-POSITIVES the
        moment the value-bounding char class is relaxed to `.`, so this test fails
        if the bound is removed."""
        # background BEFORE color: error token precedes the foreground key.
        assert dtu.check_saturated_token_as_text(
            "{ background: 'var(--da-color-error)', color: 'var(--da-color-tag-fg)' }",
            "x.jsx",
        ) == []
        # background AFTER color: error token follows the key — only value-bounding
        # (stop at the comma) keeps `color:` from swallowing the sibling's token.
        assert dtu.check_saturated_token_as_text(
            "{ color: 'var(--da-color-tag-fg)', background: 'var(--da-color-error)' }",
            "x.jsx",
        ) == []

    def test_trap2_ternary_both_text_variants_not_flagged(self):
        """TRAP 2. A ternary whose BOTH branches are AA `-text` variants is the fix,
        not a violation — the trailing `\\)` bare-token anchor keeps `-text` out."""
        assert dtu.check_saturated_token_as_text(
            "color: cond ? 'var(--da-color-error-text)' "
            ": 'var(--da-color-warning-text)',",
            "x.jsx",
        ) == []

    def test_trap2_mixed_ternary_bare_true_branch_flagged(self):
        """TRAP 2 (other half). A MIXED ternary — bare saturated true-branch, AA
        `-text` false-branch — IS a real failure and must flag on the bare branch."""
        issues = dtu.check_saturated_token_as_text(
            "color: cond ? 'var(--da-color-error)' : 'var(--da-color-error-text)',",
            "x.jsx",
        )
        assert [i["suggestion"] for i in issues] == ["--da-color-error-text"]

    def test_trap3_classname_map_value_string_not_double_counted(self):
        """TRAP 3 (map-value variant). A colors-map entry whose VALUE is a Tailwind
        class STRING — `text: 'text-[color:var(--da-color-error)]'` or
        `color: 'text-[…] bg-[…]'` (config-lint SEVERITY_COLORS / summary chips) —
        is counted EXACTLY ONCE by (c1). The `(?<!color:)` guard stops the widened
        inline regex from re-matching the inner `color:var(` and double-flagging."""
        one = dtu.check_saturated_token_as_text(
            "    text: 'text-[color:var(--da-color-error)]',", "x.jsx"
        )
        assert len(one) == 1
        assert one[0]["suggestion"] == "--da-color-error-text"
        two = dtu.check_saturated_token_as_text(
            "color: 'text-[color:var(--da-color-error)] "
            "bg-[color:var(--da-color-error-soft)]',",
            "x.jsx",
        )
        assert len(two) == 1
        assert two[0]["suggestion"] == "--da-color-error-text"

    def test_trap4_nonfg_key_ternary_not_flagged(self):
        """TRAP 4. Non-foreground keys carrying a saturated token in a ternary are
        still correct (saturated hue belongs on paint/stroke/background) — widening
        the value scan must not break the case-sensitive / capital-C key exclusion."""
        assert dtu.check_saturated_token_as_text(
            "background: cond ? 'var(--da-color-error)' : 'var(--da-color-success)',",
            "x.jsx",
        ) == []
        assert dtu.check_saturated_token_as_text(
            "borderColor: cond ? 'var(--da-color-error)' : 'var(--da-color-warning)',",
            "x.jsx",
        ) == []

    def test_trap4_hyphenated_css_key_not_misattributed(self):
        """TRAP 4 (hyphenated variant). The `(?<![\\w-])` key prefix stops the
        `color` alternative from matching mid-identifier — a `-color` SUFFIX of a
        hyphenated CSS property (`background-color:` / `border-color:` / a custom
        `--brand-color:`), which the plain `\\b` anchor let through. These are NOT
        foreground text and must stay clean; a standalone `color:` at a real boundary
        still flags. Fails if the anchor regresses to `\\b`."""
        for hyphenated in (
            "background-color: 'var(--da-color-error)',",
            "border-color: cond ? 'var(--da-color-error)' : 'var(--da-color-tag-fg)',",
            "--brand-color: 'var(--da-color-warning)',",
        ):
            assert dtu.check_saturated_token_as_text(hyphenated, "x.jsx") == [], hyphenated
        # standalone foreground `color:` at a `{`/space/comma boundary still flags.
        assert [i["suggestion"] for i in dtu.check_saturated_token_as_text(
            "{ color: 'var(--da-color-error)' }", "x.jsx"
        )] == ["--da-color-error-text"]


# ---------------------------------------------------------------------------
# Tests for rule (d): raw Tailwind palette classes, per-file count ratchet
# ---------------------------------------------------------------------------

import shutil  # noqa: E402

import _lib_palette as palette  # noqa: E402

# Rule (d) locates comments with the portal lockfile's TypeScript (node).
# CI installs it (`npm ci --prefix tools/portal`); locally `make portal-deps`.
_lib_palette = palette


def _ts_missing():
    """What the palette count needs and this host lacks, or None."""
    if not shutil.which("node"):
        return "node is not on PATH (the palette count runs the portal's typescript in node)"
    if not (_lib_palette.PORTAL_DIR / "node_modules" / "typescript" / "package.json").is_file():
        return ("the portal's typescript is not installed under tools/portal/node_modules "
                "(make portal-deps)")
    return None


needs_ts = pytest.mark.skipif(_ts_missing() is not None, reason=_ts_missing() or "")


def _ts_required():
    """Why this run must have node + the portal's typescript, or None."""
    if os.environ.get("VIBE_REQUIRE_PORTAL_TS") == "1":
        return "VIBE_REQUIRE_PORTAL_TS=1 (the CI job runs npm ci --prefix tools/portal)"
    if os.environ.get("CLAUDE_CODE_REMOTE") == "true":
        return ("CLAUDE_CODE_REMOTE=true (.claude/hooks/session-start.sh installs the "
                "portal deps; check /tmp/vibe-session-start-hook.ran)")
    return None


def test_typescript_present_when_required():
    """Fail closed: without node + typescript every rule (d) test below
    skips, and a broken install step would turn them into a green no-op."""
    why = _ts_required()
    if why:
        assert _ts_missing() is None, f"{why}: but {_ts_missing()}"


def _classes(content):
    return [cls for _, cls in palette.find_palette_classes(content)]


@needs_ts
class TestPaletteClasses:
    """Which strings count as a raw palette class (shared _lib_palette)."""

    def test_every_default_family_and_white_black_counted(self):
        for fam in palette.TAILWIND_COLOR_FAMILIES:
            assert _classes(f'<p className="text-{fam}-600" />') == [f"text-{fam}-600"], fam
        assert _classes('<p className="bg-white text-black" />') == ["bg-white", "text-black"]

    def test_gray_is_no_longer_allowed(self):
        assert _classes('<p className="text-gray-500 border-gray-200" />') == [
            "text-gray-500", "border-gray-200"]

    def test_no_shade_waiver(self):
        # The old S1 shade waiver (slate-900 / slate-100) is gone.
        assert _classes('<pre className="bg-slate-900 text-slate-100" />') == [
            "bg-slate-900", "text-slate-100"]

    def test_responsive_state_and_opacity_forms(self):
        assert _classes('<p className="md:text-red-500 hover:bg-blue-50 bg-black/50" />') == [
            "text-red-500", "bg-blue-50", "bg-black"]

    def test_no_false_match(self):
        content = ('<div className="translate-x-4 text-[color:var(--da-color-fg)] '
                   'bg-[color:var(--da-color-surface)] text-sm text-red-5000 bg-whitesmoke" />')
        assert _classes(content) == []

    def test_comment_and_frontmatter_ignored(self):
        content = "---\ntitle: text-red-500\n---\n// text-slate-500\n/* bg-gray-50 */ const x = 1;"
        assert _classes(content) == []

    def test_per_line_waiver(self):
        content = ('<pre className="bg-slate-900">{/* palette-ok: dark code preview */}</pre>\n'
                   'const c = "text-red-600"; // palette-ok: brand logo\n'
                   '<p className="text-red-600" />\n')
        assert palette.find_palette_classes(content) == [(3, "text-red-600")]

    def test_waiver_needs_a_reason(self):
        assert palette.count_palette('<p className="text-red-600">{/* palette-ok: */}</p>') == 1

    def test_waiver_inside_a_string_is_not_a_waiver(self):
        assert palette.count_palette('<p title="palette-ok: x" className="text-red-600" />') == 1
        assert palette.count_palette("const s = 'palette-ok: brand'; const c = 'bg-white';") == 1

    def test_waiver_reason_needs_a_letter_or_digit(self):
        assert palette.count_palette('<p className="text-red-600">{/* palette-ok: - . */}</p>') == 1
        assert palette.count_palette('<p className="text-red-600">{/* palette-ok: 深色預覽 */}</p>') == 0
        assert palette.count_palette("const c = 'bg-white'; // palette-ok: logo 2\n") == 0

    def test_token_exempt_does_not_waive_palette(self):
        assert palette.count_palette('<p className="text-red-600">{/* token-exempt: x */}</p>') == 1


def _write(root, rel, content):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p.as_posix()


@needs_ts
class TestPaletteRatchet:
    """compare_palette_baseline: the four failure kinds and the pass case."""

    def _counts(self, tmp_path, files):
        for rel, content in files.items():
            _write(tmp_path, rel, content)
        return dtu.scan_palette_counts(tmp_path)

    def test_equal_counts_pass(self, tmp_path):
        counts = self._counts(tmp_path, {"a.jsx": '<p className="text-red-600" />'})
        baseline = {(tmp_path / "a.jsx").as_posix(): 1}
        assert dtu.compare_palette_baseline(counts, baseline) == []

    def test_increase_fails(self, tmp_path):
        counts = self._counts(tmp_path, {"a.jsx": '<p className="text-red-600 bg-gray-50" />'})
        path = (tmp_path / "a.jsx").as_posix()
        [f] = dtu.compare_palette_baseline(counts, {path: 1})
        assert (f["kind"], f["count"], f["baseline"]) == ("increased", 2, 1)

    def test_decrease_without_update_fails(self, tmp_path):
        counts = self._counts(tmp_path, {"a.jsx": '<p className="text-[color:var(--da-color-fg)]" />'})
        path = (tmp_path / "a.jsx").as_posix()
        [f] = dtu.compare_palette_baseline(counts, {path: 3})
        assert (f["kind"], f["count"], f["baseline"]) == ("stale", 0, 3)

    def test_zero_entry_is_stale(self, tmp_path):
        counts = self._counts(tmp_path, {"a.jsx": "const x = 1;"})
        [f] = dtu.compare_palette_baseline(counts, {(tmp_path / "a.jsx").as_posix(): 0})
        assert f["kind"] == "stale"

    def test_vanished_file_fails(self, tmp_path):
        counts = self._counts(tmp_path, {"a.jsx": "const x = 1;"})
        [f] = dtu.compare_palette_baseline(counts, {"gone/old.jsx": 4})
        assert (f["path"], f["kind"]) == ("gone/old.jsx", "gone")

    def test_new_file_with_palette_fails(self, tmp_path):
        counts = self._counts(tmp_path, {"new.jsx": '<p className="text-white" />'})
        [f] = dtu.compare_palette_baseline(counts, {})
        assert (f["kind"], f["count"]) == ("new", 1)

    def test_new_file_without_palette_passes(self, tmp_path):
        counts = self._counts(tmp_path, {"new.jsx": "const x = 1;"})
        assert dtu.compare_palette_baseline(counts, {}) == []

    def test_waived_line_not_counted(self, tmp_path):
        counts = self._counts(tmp_path, {
            "a.jsx": '<p className="text-red-600">{/* palette-ok: brand mark */}</p>\n'})
        assert dtu.compare_palette_baseline(counts, {}) == []

    def test_js_files_are_scanned(self, tmp_path):
        counts = self._counts(tmp_path, {
            "styles.js": "export const cls = 'bg-blue-50 text-blue-700';\n",
            "notes.md": "text-red-500\n",
        })
        assert {Path(k).name: len(v) for k, v in counts.items()} == {"styles.js": 2}

    def test_baseline_round_trip_is_sorted_and_skips_zero(self, tmp_path):
        counts = self._counts(tmp_path, {
            "b.jsx": '<p className="text-red-600" />',
            "a.js": "const cls = 'bg-white text-black';",
            "c.jsx": "const x = 1;",
        })
        text = dtu.render_palette_baseline(counts)
        assert text.endswith("\n")
        data = json.loads(text)
        assert list(data) == sorted(data)
        assert {Path(k).name: v for k, v in data.items()} == {"a.js": 2, "b.jsx": 1}
        p = tmp_path / "baseline.json"
        p.write_text(text, encoding="utf-8")
        assert dtu.compare_palette_baseline(counts, dtu.load_palette_baseline(p)) == []

    def test_malformed_baseline_is_caller_error(self, tmp_path):
        p = tmp_path / "baseline.json"
        p.write_text('{"a.jsx": "3"}', encoding="utf-8")
        with pytest.raises(dtu.BaselineError):
            dtu.load_palette_baseline(p)
        with pytest.raises(dtu.BaselineError):
            dtu.load_palette_baseline(tmp_path / "missing.json")

    def test_repo_baseline_matches_head(self):
        """The committed baseline equals the tree (what CI enforces)."""
        counts = dtu.scan_palette_counts()
        assert dtu.compare_palette_baseline(counts, dtu.load_palette_baseline()) == []

    def test_rules_abc_do_not_scan_js(self, tmp_path, monkeypatch):
        """(a)(b)(c) stay on .jsx: in .js their regexes read issue refs such
        as '#1302' inside strings as hex colors (all false positives)."""
        _write(tmp_path, "tools/x/calc.js", "const c = { color: '#abcdef' };\n")
        _write(tmp_path, "tools/x/view.jsx", "const c = { color: '#abcdef' };\n")
        monkeypatch.setattr(dtu, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(dtu, "JSX_TOOLS_DIR", tmp_path / "tools")
        monkeypatch.setattr(dtu, "WIZARD_DIR", tmp_path / "wizard")
        hex_issues, _, _ = dtu.scan_jsx_files()
        assert list(hex_issues) == [str(Path("tools/x/view.jsx"))]


@needs_ts
class TestPaletteCommentsByParser:
    """Comments are located by the TypeScript parser, not by hand."""

    def test_comment_opener_inside_string_is_code(self):
        # runbook-viewer.jsx shape: a shell glob in a string used to open a
        # fake block comment and hide every class after it.
        content = ("const cmd = 'du -sh /* | sort -h';\n"
                   '<p className="text-red-600" />\n'
                   "const tail = '*/';\n"
                   '<p className="bg-gray-50" />\n')
        assert _classes(content) == ["text-red-600", "bg-gray-50"]

    def test_line_comment_shape_in_jsx_text_and_template_is_code(self):
        content = ('<p>see // docs <span className="text-blue-700" /></p>;\n'
                   "const t = `// ${x} bg-white`;\n"
                   "const r = /\\/*/; const k = 'text-black';\n")
        assert _classes(content) == ["text-blue-700", "bg-white", "text-black"]

    def test_real_comments_still_ignored(self):
        content = ("// text-red-500\n"
                   "/* bg-gray-50\n   text-white */\n"
                   '<p>{/* text-slate-500 */}</p>; const a = 1; // text-black\n')
        assert _classes(content) == []

    def test_offsets_survive_astral_characters(self):
        content = "const a = '🚀'; /* text-red-500 */ const b = 'text-red-600';\n"
        assert _classes(content) == ["text-red-600"]

    def test_js_label_parses_as_js(self):
        assert palette.find_palette_classes(
            "export const c = 'bg-blue-50'; // text-white\n", "x.js") == [(1, "bg-blue-50")]

    def test_no_typescript_is_no_verdict(self, tmp_path, monkeypatch):
        (tmp_path / "package.json").write_text("{}", encoding="utf-8")
        monkeypatch.setattr(palette, "PORTAL_DIR", tmp_path)
        with pytest.raises(palette.CommentScanUnavailable):
            palette.find_palette_classes_many({"a.jsx": "const a = 1;\n"})


@needs_ts
class TestRiseAgainstBaseRecount:
    """Diff mode: a head count above the same file recounted at the diff
    base (by this counter; through a rename, the old path) is a rise."""

    BL = "tools/portal/palette-baseline.json"
    A = "tools/portal/src/a.jsx"
    BODY = ('export default function A() {\n'
            '  return <p className="text-red-600 bg-gray-50" />;\n'
            '}\n')

    @staticmethod
    def _git(root, *a):
        import subprocess as sp
        return sp.run(["git", *a], cwd=root, check=True, capture_output=True,
                      text=True, encoding="utf-8", timeout=30).stdout.strip()

    def _base(self, root, files):
        g = self._git
        g(root, "init", "-q")
        g(root, "config", "user.email", "t@example.invalid")
        g(root, "config", "user.name", "t")
        for rel, content in files.items():
            _write(root, rel, content)
        (root / self.BL).parent.mkdir(parents=True, exist_ok=True)
        (root / self.BL).write_text("{}", encoding="utf-8")
        g(root, "add", "-A")
        g(root, "commit", "-q", "-m", "base")
        return g(root, "rev-parse", "HEAD")

    def _main(self, monkeypatch, root, base, *, update=True, argv=("--ci",)):
        """Run --update-baseline (so rule (d)'s tree-vs-baseline half is
        satisfied, as a laundering author would), then the check."""
        import io
        monkeypatch.setattr(dtu, "REPO_ROOT", root)
        monkeypatch.setattr(dtu, "PORTAL_SRC", root / "tools" / "portal" / "src")
        monkeypatch.setattr(dtu, "PORTAL_ENTRIES", root / "tools" / "portal" / "entries")
        monkeypatch.setattr(dtu, "PALETTE_BASELINE", root / self.BL)
        monkeypatch.setattr(dtu, "scan_jsx_files", lambda diff_base=None: ({}, {}, {}))
        monkeypatch.setattr(dtu, "resolve_diff_base_labeled", lambda explicit=None: (base, "base"))
        monkeypatch.delenv("PR_BODY", raising=False)
        out = io.StringIO()
        monkeypatch.setattr(sys, "stdout", out)
        if update:
            monkeypatch.setattr(sys, "argv", ["x", "--update-baseline"])
            with pytest.raises(SystemExit):
                dtu.main()
        monkeypatch.setattr(sys, "argv", ["x", *argv])
        with pytest.raises(SystemExit) as exc:
            dtu.main()
        return exc.value.code, out.getvalue()

    def _append(self, root, rel, text):
        with open(root / rel, "a", encoding="utf-8") as fh:
            fh.write(text)

    def test_unchanged_tree_passes(self, monkeypatch, tmp_path):
        base = self._base(tmp_path, {self.A: self.BODY})
        assert self._main(monkeypatch, tmp_path, base)[0] == 0

    def test_new_palette_line_is_blocked_even_after_update_baseline(self, monkeypatch, tmp_path):
        base = self._base(tmp_path, {self.A: self.BODY})
        self._append(tmp_path, self.A, "export const DEMO = 'text-gray-500';\n")
        code, out = self._main(monkeypatch, tmp_path, base)
        assert code == 1, out
        assert "base_recount 2 -> head 3" in out
        assert "L4: text-gray-500  (not in the diff base)" in out

    def test_uncommenting_a_block_comment_is_blocked(self, monkeypatch, tmp_path):
        # Blind-review experiment 1: delete only `/*` and `*/` around existing classes.
        base = self._base(tmp_path, {self.A: self.BODY + "/*\nconst X = 'bg-blue-50 text-blue-700';\n*/\n"})
        p = tmp_path / self.A
        p.write_text(p.read_text(encoding="utf-8").replace("/*\n", "").replace("*/\n", ""),
                     encoding="utf-8")
        code, out = self._main(monkeypatch, tmp_path, base)
        assert code == 1 and "base_recount 2 -> head 4" in out, out

    def test_jsdoc_turned_template_literal_is_blocked(self, monkeypatch, tmp_path):
        # Blind-review experiment 2: `/**` ... `*/` becomes const DOC = ` ... `;
        base = self._base(tmp_path, {self.A: self.BODY + "/**\n * bg-blue-50 text-blue-700\n */\n"})
        p = tmp_path / self.A
        text = p.read_text(encoding="utf-8").replace("/**\n", "const DOC = `\n").replace(" */\n", "`;\n")
        p.write_text(text, encoding="utf-8")
        code, out = self._main(monkeypatch, tmp_path, base)
        assert code == 1 and "base_recount 2 -> head 4" in out, out

    def test_rename_is_allowed(self, monkeypatch, tmp_path):
        base = self._base(tmp_path, {self.A: self.BODY})
        (tmp_path / "tools/portal/src/moved").mkdir()
        self._git(tmp_path, "mv", self.A, "tools/portal/src/moved/b.jsx")
        code, out = self._main(monkeypatch, tmp_path, base)
        assert code == 0, out

    def test_counting_change_is_allowed(self, monkeypatch, tmp_path):
        # The base's committed baseline says 1 for a file this counter counts
        # 2 in both versions: what counts changed, nothing was written.
        base = self._base(tmp_path, {self.A: self.BODY})
        (tmp_path / self.BL).write_text(json.dumps({self.A: 1}), encoding="utf-8")
        self._git(tmp_path, "commit", "-q", "-am", "old baseline")
        base = self._git(tmp_path, "rev-parse", "HEAD")
        code, out = self._main(monkeypatch, tmp_path, base)
        assert code == 0, out

    def test_new_file_counts_zero_at_base(self, monkeypatch, tmp_path):
        base = self._base(tmp_path, {self.A: self.BODY})
        _write(tmp_path, "tools/portal/src/new.jsx", "const c = 'text-white';\n")
        self._git(tmp_path, "add", "-A")
        code, out = self._main(monkeypatch, tmp_path, base)
        assert code == 1 and "base_recount 0 -> head 1" in out, out

    def test_mnemonic_prefix_does_not_change_the_result(self, monkeypatch, tmp_path):
        base = self._base(tmp_path, {self.A: self.BODY})
        self._git(tmp_path, "config", "diff.mnemonicPrefix", "true")
        (tmp_path / "tools/portal/src/moved").mkdir()
        self._git(tmp_path, "mv", self.A, "tools/portal/src/moved/b.jsx")
        assert self._main(monkeypatch, tmp_path, base)[0] == 0
        self._append(tmp_path, "tools/portal/src/moved/b.jsx", "const d = 'text-black';\n")
        assert self._main(monkeypatch, tmp_path, base)[0] == 1

    def test_unreadable_base_is_caller_error(self, monkeypatch, tmp_path):
        self._base(tmp_path, {self.A: self.BODY})
        assert self._main(monkeypatch, tmp_path, "no-such-ref")[0] == 2

    def test_parse_error_is_caller_error(self, monkeypatch, tmp_path):
        base = self._base(tmp_path, {self.A: self.BODY})
        self._append(tmp_path, self.A, "const broken = <p className='text-white'>;\n")
        code, _ = self._main(monkeypatch, tmp_path, base, update=False)
        assert code == 2

    def test_new_waiver_that_frees_a_count_is_reported(self, monkeypatch, tmp_path):
        # F3: waive an old line and add an unwaived class elsewhere: the
        # count is unchanged, so it passes, but the new waiver is listed.
        body = ("export const A = 'text-red-600';\n"
                "export const B = 'bg-gray-50';\n")
        base = self._base(tmp_path, {self.A: body})
        p = tmp_path / self.A
        p.write_text(body.replace("'text-red-600';", "'text-red-600'; // palette-ok: legacy x")
                     + "export const C = 'text-white';\n", encoding="utf-8")
        code, out = self._main(monkeypatch, tmp_path, base)
        assert code == 0, out
        assert "palette-ok waivers rose against the diff base" in out
        assert f"{self.A}:1  legacy x" in out
        assert "L3 text-white" in out

    def test_extra_occurrences_first(self):
        head = [(3, "text-red-600"), (9, "bg-gray-50"), (12, "text-red-600")]
        base = [(3, "text-red-600"), (7, "bg-gray-50")]
        assert dtu.extra_occurrences(head, base) == [
            (12, "text-red-600", True), (3, "text-red-600", False), (9, "bg-gray-50", False)]


def _run_main(monkeypatch, tmp_path, argv, *, src, baseline, pr_body=None, raw=None):
    """Run main() on a tmp tree (no git); returns (exit code, stdout).
    ``raw`` maps a name to bytes written as is (an encoding test)."""
    import io
    root = tmp_path / "src"
    for rel, content in src.items():
        _write(root, rel, content)
    for rel, data in (raw or {}).items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    bl = tmp_path / "palette-baseline.json"
    bl.write_text(json.dumps(baseline), encoding="utf-8")
    monkeypatch.setattr(dtu, "PORTAL_SRC", root)
    monkeypatch.setattr(dtu, "PORTAL_ENTRIES", tmp_path / "no-entries")
    monkeypatch.setattr(dtu, "PALETTE_BASELINE", bl)
    monkeypatch.setattr(dtu, "scan_jsx_files", lambda diff_base=None: ({}, {}, {}))
    if pr_body is None:
        monkeypatch.delenv("PR_BODY", raising=False)
    else:
        monkeypatch.setenv("PR_BODY", pr_body)
    monkeypatch.setattr(sys, "argv", ["check_design_token_usage.py", *argv])
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    with pytest.raises(SystemExit) as exc:
        dtu.main()
    return exc.value.code, out.getvalue()


@needs_ts
class TestMainWiring:
    def test_bypass_does_not_cover_palette_rule(self, monkeypatch, tmp_path):
        src = {"a.jsx": '<p className="text-red-600 bg-gray-50" />\n'}
        rel = (tmp_path / "src" / "a.jsx").as_posix()
        body = ("bypass-lint: design-token-usage\nreason: " + "word " * 40 + "\n")
        code, out = _run_main(monkeypatch, tmp_path, ["--ci", "--full-scan"], src=src,
                              baseline={rel: 1}, pr_body=body)
        assert code == 1 and "does not cover rule (d)" in out

    def test_non_utf8_new_file_is_caller_error(self, monkeypatch, tmp_path, capsys):
        raw = {"latin.jsx": "const c = 'text-red-600'; // caf\xe9\n".encode("latin-1")}
        code, out = _run_main(monkeypatch, tmp_path, ["--ci", "--full-scan"], src={},
                              baseline={}, raw=raw)
        assert code == 2
        assert "latin.jsx: not UTF-8" in capsys.readouterr().err

    def test_baseline_file_saved_as_cp950_is_caller_error_not_gone(self, monkeypatch, tmp_path,
                                                                   capsys):
        text = "// 詞彙表\nconst c = 'text-red-600 bg-gray-50';\n"
        rel = (tmp_path / "src" / "glossary.jsx").as_posix()
        code, out = _run_main(monkeypatch, tmp_path, ["--ci", "--full-scan"], src={},
                              baseline={rel: 2}, raw={"glossary.jsx": text.encode("cp950")})
        assert code == 2
        assert "no longer exists" not in out
        assert "glossary.jsx: not UTF-8" in capsys.readouterr().err

    def test_update_baseline_refuses_unreadable_file(self, monkeypatch, tmp_path):
        bl_before = {"x": 1}
        code, _ = _run_main(monkeypatch, tmp_path, ["--update-baseline"], src={},
                            baseline=bl_before,
                            raw={"g.jsx": "const s = '詞';\n".encode("cp950")})
        assert code == 2
        assert json.loads((tmp_path / "palette-baseline.json").read_text(encoding="utf-8")) == bl_before


class TestScanScopeMatchesBuild:
    """Rule (d) counts exactly what the portal build bundles (F2)."""

    BUILD = Path(REPO_ROOT) / "tools" / "portal" / "build.mjs"

    def test_suffixes_are_the_build_onload_filter(self):
        import re as _re
        text = self.BUILD.read_text(encoding="utf-8")
        m = _re.search(r"onLoad\(\{ filter: /\\\.\(([a-z|]+)\)\$/ \}", text)
        assert m, "build.mjs onLoad filter not found — update this test with the build"
        assert {"." + x for x in m.group(1).split("|")} == set(palette.PALETTE_SUFFIXES)

    def test_roots_cover_the_entries_and_what_they_import(self):
        import re as _re
        text = self.BUILD.read_text(encoding="utf-8")
        assert "resolve(__dirname, 'entries')" in text
        roots = [Path(REPO_ROOT) / r for r in palette.PALETTE_ROOTS]
        assert Path(REPO_ROOT) / "tools" / "portal" / "entries" in roots
        assert [dtu._rel(r) for r in dtu.palette_roots()] == list(palette.PALETTE_ROOTS)
        entries = sorted((Path(REPO_ROOT) / "tools" / "portal" / "entries").glob("*.entry.*"))
        assert entries
        for e in entries:
            for spec in _re.findall(r"from\s+['\"](\.{1,2}/[^'\"]+)['\"]", e.read_text(encoding="utf-8")):
                target = (e.parent / spec).resolve()
                assert any(target.is_relative_to(r.resolve()) for r in roots), (e, spec)

    def test_hook_files_pattern_covers_every_root_and_suffix(self):
        import re as _re
        import yaml as _yaml
        cfg = _yaml.safe_load((Path(REPO_ROOT) / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
        hook = [h for r in cfg["repos"] for h in r.get("hooks", []) if h.get("id") == "design-token-usage"]
        assert len(hook) == 1
        pat = _re.compile(hook[0]["files"])
        for root in palette.PALETTE_ROOTS:
            for suf in palette.PALETTE_SUFFIXES:
                assert pat.search(f"{root}/x/y{suf}"), (root, suf)

    @needs_ts
    def test_ts_and_tsx_are_counted(self, tmp_path):
        _write(tmp_path, "a.ts", "export const c: string = 'bg-blue-50';\n")
        _write(tmp_path, "b.tsx", "export const B = (): JSX.Element => <p className='text-white' />;\n")
        counts = dtu.scan_palette_counts(tmp_path)
        assert {Path(k).name: len(v) for k, v in counts.items()} == {"a.ts": 1, "b.tsx": 1}


@needs_ts
class TestLineSplitting:
    def test_form_feed_and_unicode_breaks_in_comments_keep_lines_paired(self):
        # \x0c and \x85 do not end a JS line comment; U+2028/2029 do, so they
        # sit in a block comment here. str.splitlines() breaks on all four.
        content = ("// a\x0cb\x85c text-red-500\n"
                   "/* e\u2028f\u2029g text-black */ const k = 'text-blue-700';\n"
                   "const w = 'bg-white'; // palette-ok: logo\n"
                   "const z = 'text-black';\n")
        assert palette.find_palette_classes(content) == [(2, "text-blue-700"), (4, "text-black")]


# ---------------------------------------------------------------------------
# Tests for scan_jsx_files and exit logic
# ---------------------------------------------------------------------------

class TestScanResults:
    def test_scan_jsx_files_returns_tuple(self):
        """scan_jsx_files returns (hex, px, token) issue dicts; rule (d) is
        the separate palette ratchet."""
        hex_issues, px_issues, token_issues = dtu.scan_jsx_files()
        assert isinstance(hex_issues, dict)
        assert isinstance(px_issues, dict)
        assert isinstance(token_issues, dict)

    def test_direct_function_hex_detection(self, jsx_file_hex_violation):
        """Direct test of hex detection logic."""
        content = jsx_file_hex_violation.read_text(encoding="utf-8")
        issues = dtu.check_hardcoded_hex_colors(content, "test.jsx")
        assert len(issues) > 0
        assert any("#64748b" == i["hex"] for i in issues)

    def test_direct_function_px_detection(self, jsx_file_px_violation):
        """Direct test of px detection logic."""
        content = jsx_file_px_violation.read_text(encoding="utf-8")
        issues = dtu.check_hardcoded_px_values(content, "test.jsx")
        assert len(issues) > 0
        px_vals = [i["px"] for i in issues]
        assert any(v in ["14px", "20px"] for v in px_vals)


@needs_ts
class TestCLISubprocess:
    def test_cli_subprocess_with_ci_flag(self):
        """Test running the script via subprocess with --ci flag.

        v2.8.0 lint-policy refactor: --full-scan needed because default is
        now diff-only (lint-policy.md §3 (b) class), and the pytest CI
        environment may not have a resolvable origin/main ref → exit 2.
        """
        result = subprocess.run(  # subprocess-timeout: ignore
            [sys.executable, "-m", "scripts.tools.lint.check_design_token_usage",
             "--full-scan", "--ci"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        # The script will scan real project files. If there are violations,
        # exit code should be 1; otherwise 0.
        assert result.returncode in (0, 1)

    def test_cli_subprocess_without_ci_flag(self):
        """Test running the script via subprocess without --ci flag."""
        result = subprocess.run(  # subprocess-timeout: ignore
            [sys.executable, "-m", "scripts.tools.lint.check_design_token_usage",
             "--full-scan"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        # Without --ci, should always exit 0 (display-only mode)
        assert result.returncode == 0

    def test_cli_output_contains_violations_info(self):
        """Verify script outputs violation information when violations exist."""
        result = subprocess.run(  # subprocess-timeout: ignore
            [sys.executable, "-m", "scripts.tools.lint.check_design_token_usage",
             "--full-scan"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        # Output should contain helpful message or "TOTAL" summary
        assert "✓" in result.stdout or "TOTAL:" in result.stdout or "violation" in result.stdout.lower()


# ---------------------------------------------------------------------------
# Default-path drift guard (#444 Phase 0 keystone)
# ---------------------------------------------------------------------------
# The fixture-based tests above feed inline JSX content, so they never exercise
# the *production default* roots. That blind spot let JSX_TOOLS_DIR / WIZARD_DIR
# sit stale at the pre-TRK-242 docs/ layout after portal source moved to
# tools/portal/src/ — the gate scanned ZERO files and passed vacuously (PR #722
# fixed the paths). These assert the module defaults resolve to a real directory
# that actually contains .jsx, closing that drift class.
class TestDefaultRootsResolve:
    def test_jsx_tools_dir_default_exists_and_is_dir(self):
        assert dtu.JSX_TOOLS_DIR.is_dir(), (
            f"JSX_TOOLS_DIR default does not resolve to a directory: "
            f"{dtu.JSX_TOOLS_DIR}. If portal source moved, update the module "
            f"default (this is exactly the #444 drift the gate went blind on)."
        )

    def test_jsx_tools_dir_default_contains_jsx(self):
        jsx = list(dtu.JSX_TOOLS_DIR.rglob("*.jsx"))
        assert jsx, (
            f"JSX_TOOLS_DIR default resolves but holds no .jsx files: "
            f"{dtu.JSX_TOOLS_DIR}. A gate that scans an empty tree passes "
            f"vacuously — the #444 failure mode. Point it at the real source."
        )

    def test_wizard_dir_default_exists(self):
        assert dtu.WIZARD_DIR.is_dir(), (
            f"WIZARD_DIR default does not resolve: {dtu.WIZARD_DIR}"
        )

    def test_design_tokens_css_default_exists(self):
        assert dtu.DESIGN_TOKENS.is_file(), (
            f"DESIGN_TOKENS default does not resolve: {dtu.DESIGN_TOKENS}"
        )

    def test_default_root_holds_jsx_so_gate_is_not_vacuous(self):
        """Behavioural backstop without touching git: if the production default
        root is empty, the gate passes vacuously (the #444 failure). Assert the
        tree the scanner WOULD walk is non-empty. (The scan_jsx_files() return
        contract is already covered by TestScanResults; we deliberately do NOT
        call it here — it resolves a diff base and fails in shallow CI checkouts
        that lack origin/main.)"""
        assert list(dtu.JSX_TOOLS_DIR.rglob("*.jsx")), (
            f"scanner root {dtu.JSX_TOOLS_DIR} is empty — gate would pass "
            f"vacuously (the #444 drift)."
        )
