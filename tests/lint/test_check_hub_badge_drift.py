"""Unit tests for check_hub_badge_drift.py.

The lint refuses counts written into the Hub (`docs/interactive/index.html`)
instead of computed from the data they count.

Tests cover:
  - Live repo passes
  - `N Tools` / `N 個工具` badges and hero-desc (HTML body + i18n EN + ZH)
  - Any digit in a hero stat value, hero badge or static hero-desc
  - {N} placeholder and "—" are the legitimate forms (NOT flagged)
  - Ignore marker suppresses on the next 3 lines
  - Counts in unrelated strings, elements and comments are NOT flagged
"""
from __future__ import annotations

import os
import sys

import pytest

_TOOLS_DIR = os.path.join(
    os.path.dirname(__file__), "..", "..", "scripts", "tools", "lint"
)
sys.path.insert(0, _TOOLS_DIR)

import check_hub_badge_drift  # noqa: E402


def _scan(tmp_path, content):
    """Write a synthetic Hub HTML and scan it."""
    f = tmp_path / "index.html"
    f.write_text(content, encoding="utf-8")
    return check_hub_badge_drift.scan_hub(f)


# ---------------------------------------------------------------------------
# Live repo state
# ---------------------------------------------------------------------------


class TestLiveRepoIsClean:
    def test_real_hub_passes(self):
        """The shipped index.html must have no hardcoded counts."""
        violations = check_hub_badge_drift.scan_hub()
        assert violations == [], (
            "Hub regressed to hardcoded counts:\n  "
            + "\n  ".join(violations)
        )


# ---------------------------------------------------------------------------
# Violation detection — synthetic inputs
# ---------------------------------------------------------------------------


class TestStaticHtmlBadgeFlagged:
    def test_en_badge_flagged(self, tmp_path):
        violations = _scan(tmp_path, '<span id="reference-badge">2 Tools</span>\n')
        assert any("static HTML *-badge" in v for v in violations)

    def test_zh_badge_flagged(self, tmp_path):
        violations = _scan(tmp_path, '<span id="reference-badge">2 個工具</span>\n')
        assert any("static HTML *-badge" in v for v in violations)

    def test_with_extra_attributes(self, tmp_path):
        """Real HTML often has extra attributes — class etc. Lint must
        match across the attribute string."""
        violations = _scan(
            tmp_path,
            '<span class="journey-phase-badge reference" id="reference-badge">3 Tools</span>\n',
        )
        assert any("static HTML *-badge" in v for v in violations)


class TestI18nBadgeFlagged:
    def test_en_i18n_value_flagged(self, tmp_path):
        violations = _scan(tmp_path, "      'reference-badge': '2 Tools',\n")
        assert any("i18n *-badge value" in v for v in violations)

    def test_zh_i18n_value_flagged(self, tmp_path):
        violations = _scan(tmp_path, "      'reference-badge': '2 個工具',\n")
        assert any("i18n *-badge value" in v for v in violations)


class TestHeroDescFlagged:
    def test_en_hero_desc_flagged(self, tmp_path):
        violations = _scan(
            tmp_path, "      'hero-desc': 'Explore 32 tools across 5 phases',\n"
        )
        assert any("hero-desc" in v for v in violations)

    def test_zh_hero_desc_flagged(self, tmp_path):
        violations = _scan(
            tmp_path, "      'hero-desc': '探索 32 個按用戶旅程組織的工具',\n"
        )
        assert any("hero-desc" in v for v in violations)


# ---------------------------------------------------------------------------
# Legitimate forms NOT flagged
# ---------------------------------------------------------------------------


class TestPlaceholderForm:
    def test_n_placeholder_html_not_flagged(self, tmp_path):
        violations = _scan(tmp_path, '<span id="reference-badge">{N} Tools</span>\n')
        assert violations == []

    def test_n_placeholder_i18n_not_flagged(self, tmp_path):
        violations = _scan(tmp_path, "      'reference-badge': '{N} Tools',\n")
        assert violations == []

    def test_n_placeholder_hero_not_flagged(self, tmp_path):
        violations = _scan(
            tmp_path, "      'hero-desc': 'Explore {N} tools',\n"
        )
        assert violations == []


class TestUnrelatedCountsNotFlagged:
    def test_count_in_other_i18n_string(self, tmp_path):
        """Counts in non-badge i18n strings (e.g. someone's footnote)
        are NOT this lint's concern."""
        violations = _scan(
            tmp_path, "      'random-key': 'See 5 examples',\n"
        )
        assert violations == []

    def test_count_in_html_body_outside_badge(self, tmp_path):
        violations = _scan(tmp_path, "<p>You have 7 unread messages.</p>\n")
        assert violations == []


# ---------------------------------------------------------------------------
# Ignore marker
# ---------------------------------------------------------------------------


class TestIgnoreMarker:
    def test_marker_on_same_line_block(self, tmp_path):
        """Marker within 3 lines above suppresses the violation."""
        content = (
            "<!-- hub-badge-drift: ignore -->\n"
            '<span id="reference-badge">5 Tools</span>\n'
        )
        violations = _scan(tmp_path, content)
        assert violations == []

    def test_marker_4_lines_above_does_NOT_suppress(self, tmp_path):
        content = (
            "<!-- hub-badge-drift: ignore -->\n"
            "line 2\n"
            "line 3\n"
            "line 4\n"
            '<span id="reference-badge">5 Tools</span>\n'
        )
        violations = _scan(tmp_path, content)
        assert len(violations) == 1


# ---------------------------------------------------------------------------
# Hero elements whose value the script computes
# ---------------------------------------------------------------------------


class TestHeroDataElements:
    @pytest.mark.parametrize("markup", [
        '<div class="stat-value" data-stat="tools">32</div>\n',
        '<div data-stat="packs" class="stat stat-value">15</div>\n',
        '<div class="hero-badge" id="hub-badge">INTERACTIVE TOOLS HUB v2.6</div>\n',
        '<p class="hero-desc" id="hero-desc">\n  Explore 32 tools by journey.\n</p>\n',
    ])
    def test_number_flagged(self, tmp_path, markup):
        violations = _scan(tmp_path, markup)
        assert len(violations) == 1, violations

    def test_line_number_is_the_digit_line(self, tmp_path):
        """hero-desc prose sits after its opening tag: report that line."""
        violations = _scan(
            tmp_path,
            '<p class="hero-desc" id="hero-desc">\n  Explore 32 tools.\n</p>\n',
        )
        assert violations and ":2 " in violations[0]

    @pytest.mark.parametrize("markup", [
        '<div class="stat-value" data-stat="tools">\u2014</div>\n',
        '<div class="hero-badge" id="hub-badge">INTERACTIVE TOOLS HUB</div>\n',
        '<p class="hero-desc" id="hero-desc">\n  Explore the tools.\n</p>\n',
        '<div class="stat-label">Top 10 Packs</div>\n',
        '<!-- <div class="stat-value">32</div> -->\n',
    ])
    def test_placeholder_and_unrelated_not_flagged(self, tmp_path, markup):
        assert _scan(tmp_path, markup) == []

    def test_ignore_marker_applies(self, tmp_path):
        content = (
            "<!-- hub-badge-drift: ignore -->\n"
            '<div class="stat-value">32</div>\n'
        )
        assert _scan(tmp_path, content) == []
