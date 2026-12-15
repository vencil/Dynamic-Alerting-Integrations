"""Tests for scan_component_health.py — Tier scoring & A-5b archived handling.

Covers:
  - _is_archive_candidate: pure-function threshold semantics.
  - scan(): archived tools produce tier="Archived", status="ARCHIVED" and are
    excluded from tier_distribution / token_group_distribution / playwright
    coverage / hex|px offenders / i18n aggregates.
  - scan(): non-archived tools behave identically to pre-A-5b (smoke test).
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

_TOOLS_DIR = os.path.join(
    os.path.dirname(__file__), "..", "..", "scripts", "tools", "dx"
)
sys.path.insert(0, _TOOLS_DIR)

import scan_component_health as sch  # noqa: E402


# ---------------------------------------------------------------------------
# _is_archive_candidate — pure function
# ---------------------------------------------------------------------------
def _base_candidate_entry() -> dict:
    """An entry that meets every archive-candidate criterion."""
    return {
        "tier": "Tier 3 (deprecation_candidate)",
        "loc": 30,
        "tier_breakdown": {"recency": -1, "writer": 0},
        "playwright_spec": False,
        "first_commit": "2024-01-01 10:00:00 +0000",
    }


class TestIsArchiveCandidate:
    TODAY = datetime(2026, 4, 19, tzinfo=timezone.utc)

    def test_meets_all_criteria(self):
        ok, reason = sch._is_archive_candidate(_base_candidate_entry(), self.TODAY)
        assert ok is True
        assert "LOC=30" in reason
        assert "writer=0" in reason
        assert "no-spec" in reason

    def test_wrong_tier_is_rejected(self):
        entry = _base_candidate_entry()
        entry["tier"] = "Tier 3"  # plain Tier 3, not deprecation_candidate
        ok, _ = sch._is_archive_candidate(entry, self.TODAY)
        assert ok is False

    def test_loc_too_large_is_rejected(self):
        entry = _base_candidate_entry()
        entry["loc"] = 100
        ok, _ = sch._is_archive_candidate(entry, self.TODAY)
        assert ok is False

    def test_not_stale_is_rejected(self):
        entry = _base_candidate_entry()
        entry["tier_breakdown"] = {"recency": 0, "writer": 0}
        ok, _ = sch._is_archive_candidate(entry, self.TODAY)
        assert ok is False

    def test_has_write_surface_is_rejected(self):
        entry = _base_candidate_entry()
        entry["tier_breakdown"] = {"recency": -1, "writer": 2}
        ok, _ = sch._is_archive_candidate(entry, self.TODAY)
        assert ok is False

    def test_has_spec_is_rejected(self):
        entry = _base_candidate_entry()
        entry["playwright_spec"] = True
        ok, _ = sch._is_archive_candidate(entry, self.TODAY)
        assert ok is False

    def test_young_file_is_rejected(self):
        entry = _base_candidate_entry()
        # first_commit <= 365 days → still a WIP / recently introduced
        recent = self.TODAY - timedelta(days=200)
        entry["first_commit"] = recent.strftime("%Y-%m-%d %H:%M:%S %z")
        ok, _ = sch._is_archive_candidate(entry, self.TODAY)
        assert ok is False

    def test_missing_first_commit_is_rejected(self):
        entry = _base_candidate_entry()
        entry["first_commit"] = ""
        ok, _ = sch._is_archive_candidate(entry, self.TODAY)
        assert ok is False


# ---------------------------------------------------------------------------
# scan() integration — with tmp fixtures
# ---------------------------------------------------------------------------
@pytest.fixture
def scan_env(tmp_path, monkeypatch):
    """Construct a minimal repo-like environment for scan()."""
    docs = tmp_path / "docs"
    assets = docs / "assets"
    assets.mkdir(parents=True)
    jsx_root = docs  # where scan() looks for unregistered JSX; `file:` is repo-relative
    e2e = tmp_path / "tests" / "e2e"
    e2e.mkdir(parents=True)

    # Two JSX files under docs/interactive/tools/
    jsx_dir = docs / "interactive" / "tools"
    jsx_dir.mkdir(parents=True)
    active_jsx = jsx_dir / "ActiveTool.jsx"
    active_jsx.write_text(
        "const t = window.__t;\n"
        "export default function ActiveTool() {\n"
        "  return <div>hello {t('greet')}</div>;\n"
        "}\n",
        encoding="utf-8",
    )
    archived_jsx = jsx_dir / "LegacyTool.jsx"
    archived_jsx.write_text(
        "export default function LegacyTool() {\n"
        "  return <div style={{color:'#ff0000'}}>legacy</div>;\n"
        "}\n",
        encoding="utf-8",
    )

    registry = {
        "tools": [
            {
                "key": "active-tool",
                "file": "docs/interactive/tools/ActiveTool.jsx",
                "title": {"en": "Active Tool"},
                "audience": ["maintainer", "tenant"],
                "journey_phase": "configure",
                "appears_in": ["portal/index.md"],
            },
            {
                "key": "legacy-tool",
                "file": "docs/interactive/tools/LegacyTool.jsx",
                "title": {"en": "Legacy Tool"},
                "audience": ["tenant"],
                "journey_phase": "monitor",
                "appears_in": ["portal/index.md"],
                "status": "archived",
                "archived_reason": "superseded by active-tool",
            },
        ]
    }
    registry_path = assets / "tool-registry.yaml"
    registry_path.write_text(
        yaml.safe_dump(registry, sort_keys=False), encoding="utf-8"
    )

    # Palette counts come from ESLint's bulk suppressions (#4292); keys are
    # relative to tools/portal, so none of these fixture files is listed.
    portal = tmp_path / "tools" / "portal"
    portal.mkdir(parents=True)
    (portal / "eslint-suppressions.json").write_text("{}", encoding="utf-8")

    # Point module globals at tmp_path fixtures.
    monkeypatch.setattr(sch, "REPO", tmp_path)
    monkeypatch.setattr(sch, "REGISTRY", registry_path)
    monkeypatch.setattr(sch, "JSX_ROOT", jsx_root)
    monkeypatch.setattr(sch, "E2E_DIR", e2e)

    # Bypass git: deterministic mtime map.
    monkeypatch.setattr(
        sch, "build_git_mtime_cache",
        lambda paths: (
            {p.relative_to(tmp_path).as_posix(): "2026-03-01 12:00:00 +0000"
             for p in paths},
            {p.relative_to(tmp_path).as_posix(): "2025-01-01 12:00:00 +0000"
             for p in paths},
        ),
    )

    return tmp_path


class TestScanArchivedHandling:
    TODAY = datetime(2026, 4, 19, tzinfo=timezone.utc)

    def test_archived_tool_reports_archived_tier(self, scan_env):
        data = sch.scan(today=self.TODAY)
        archived = [r for r in data["tools"] if r["key"] == "legacy-tool"]
        assert len(archived) == 1
        entry = archived[0]
        assert entry["status"] == "ARCHIVED"
        assert entry["tier"] == "Archived"
        # Archived entries should retain visibility metrics (LOC / i18n / tokens).
        assert entry["loc"] > 0
        assert "archived_reason" in entry
        assert entry["archived_reason"] == "superseded by active-tool"
        # Archived entries must NOT contribute tier_score / tier_breakdown /
        # token_group (policy-level exclusion).
        assert "tier_score" not in entry
        assert "tier_breakdown" not in entry
        assert "token_group" not in entry

    def test_archived_tool_excluded_from_tier_distribution(self, scan_env, monkeypatch):
        # The archived file's hex (its `#ff0000`) as ESLint's suppressions hold it.
        monkeypatch.setattr(sch, "load_hex_counts", lambda: {
            "docs/interactive/tools/LegacyTool.jsx": 1})
        data = sch.scan(today=self.TODAY)
        legacy = next(r for r in data["tools"] if r["key"] == "legacy-tool")
        assert legacy["hex_colors_hardcoded"] == 1
        summary = data["summary"]
        # Tier distribution only counts active tools.
        assert sum(summary["tier_distribution"].values()) == 1
        assert "Archived" not in summary["tier_distribution"]
        # New summary fields populated.
        assert summary["archived_count"] == 1
        assert summary["archived_tools"] == ["legacy-tool"]
        assert summary["total_active_tools"] == 1
        assert summary["total_registered_tools"] == 2
        # Playwright coverage denominator uses active count, not registered.
        assert summary["playwright_coverage"].endswith("/1")
        # hex_hardcoded came from the archived file — must NOT pollute the offender count.
        assert summary["tools_with_hardcoded_hex"] == 0
        # token_group distribution also excludes archived.
        assert sum(summary["token_group_distribution"].values()) == 1

    def test_archive_candidates_detected_when_stricter_threshold_met(
        self, scan_env, monkeypatch
    ):
        # Rewrite the registry so `active-tool` degrades into a Tier-3
        # deprecation candidate (narrow audience, tiny LOC, stale recency)
        # and verify scan() auto-suggests it.
        jsx = scan_env / "docs" / "interactive" / "tools" / "ActiveTool.jsx"
        jsx.write_text("// tiny\n", encoding="utf-8")  # 2 LOC, no write surface

        reg_path = scan_env / "docs" / "assets" / "tool-registry.yaml"
        registry = yaml.safe_load(reg_path.read_text(encoding="utf-8"))
        # Strip the audience/phase signals that would keep it out of Tier 3.
        registry["tools"][0]["audience"] = []
        registry["tools"][0]["journey_phase"] = ""
        reg_path.write_text(
            yaml.safe_dump(registry, sort_keys=False), encoding="utf-8"
        )

        # Force last_modified well in the past so recency == -1.
        monkeypatch.setattr(
            sch, "build_git_mtime_cache",
            lambda paths: (
                {p.relative_to(scan_env).as_posix(): "2024-01-01 12:00:00 +0000"
                 for p in paths},
                {p.relative_to(scan_env).as_posix(): "2023-06-01 12:00:00 +0000"
                 for p in paths},
            ),
        )

        data = sch.scan(today=self.TODAY)
        suggestions = data["summary"]["archive_candidates"]
        keys = [c["key"] for c in suggestions]
        assert "active-tool" in keys
        # Reason string includes the key diagnostic markers.
        reason = next(c["reason"] for c in suggestions if c["key"] == "active-tool")
        assert "LOC=" in reason
        assert "first_commit>365d" in reason

    def test_non_archived_behavior_unchanged(self, scan_env):
        """Active tool pathway retains pre-A-5b field set."""
        data = sch.scan(today=self.TODAY)
        active = [r for r in data["tools"] if r["key"] == "active-tool"][0]
        assert active["status"] == "OK"
        # Every pre-A-5b field must still be present.
        for key in (
            "tier", "tier_score", "tier_breakdown",
            "i18n_enabled", "i18n_calls",
            "cjk_strings_total", "cjk_hardcoded_strings", "i18n_coverage_ratio",
            "hex_colors_hardcoded", "px_hardcoded",
            "design_tokens", "tailwind_palette", "token_density_per_100_loc",
            "token_group", "playwright_spec",
            "last_modified", "first_commit",
        ):
            assert key in active, f"missing field on active entry: {key}"


# ---------------------------------------------------------------------------
# Default-path drift guard (#444 Phase 0)
# ---------------------------------------------------------------------------
# The integration tests above monkeypatch JSX_ROOT onto a tmp fixture, so they
# never exercise the *production default*. That blind spot let JSX_ROOT sit
# stale at REPO/"docs" after portal source moved to tools/portal/src/ (the gate
# silently reported 0 active tools). These tests assert the module default
# resolves to a real directory that actually contains .jsx, closing that class.
class TestDefaultJsxRoot:
    def test_jsx_root_default_exists_and_is_dir(self):
        assert sch.JSX_ROOT.is_dir(), (
            f"JSX_ROOT default does not resolve to a directory: {sch.JSX_ROOT}. "
            f"If portal source moved, update the module default (#444 drift)."
        )

    def test_jsx_root_default_contains_jsx(self):
        jsx = list(sch.JSX_ROOT.rglob("*.jsx"))
        assert jsx, (
            f"JSX_ROOT default resolves but holds no .jsx: {sch.JSX_ROOT}. "
            f"scan() would report 0 active tools — the #444 failure mode."
        )

    def test_registry_entries_resolve_under_default_root(self):
        import yaml as _yaml
        reg = _yaml.safe_load(sch.REGISTRY.read_text(encoding="utf-8"))
        missing = [
            t["file"] for t in reg["tools"]
            if not (sch.REPO / t["file"]).is_relative_to(sch.JSX_ROOT)
            or not (sch.REPO / t["file"]).exists()
        ]
        assert not missing, (
            f"{len(missing)} registry file: entries do not resolve under "
            f"JSX_ROOT default {sch.JSX_ROOT}: {missing[:5]}"
        )


# ---------------------------------------------------------------------------
# Palette counts (#4292): one definition, ESLint's. The scanner reads the
# per-file counts from ESLint's bulk suppressions and defines no pattern.
# ---------------------------------------------------------------------------
class TestPaletteCountsFromSuppressions:
    def test_scanner_defines_no_palette_pattern(self):
        assert not hasattr(sch, "_TAILWIND_PALETTE_RE")
        assert not hasattr(sch, "count_tailwind_palette")

    def test_reads_rule_counts_with_repo_relative_keys(self, tmp_path):
        p = tmp_path / "s.json"
        p.write_text(
            '{"src/a.jsx": {"da/no-tailwind-palette": {"count": 3}},'
            ' "src/b.js": {"da/no-tailwind-palette": {"count": 2}},'
            ' "src/c.js": {"other/rule": {"count": 9}}}', encoding="utf-8")
        assert sch.load_palette_counts(p) == {
            "tools/portal/src/a.jsx": 3, "tools/portal/src/b.js": 2}

    @pytest.mark.parametrize("text", ["", "[]", '{"a": {"da/no-tailwind-palette": {}}}',
                                      '{"a": {"da/no-tailwind-palette": {"count": true}}}'])
    def test_unreadable_or_malformed_is_no_verdict(self, tmp_path, text):
        p = tmp_path / "s.json"
        p.write_text(text, encoding="utf-8")
        with pytest.raises(sch.PaletteCountsUnavailable):
            sch.load_palette_counts(p)
        with pytest.raises(sch.PaletteCountsUnavailable):
            sch.load_palette_counts(tmp_path / "missing.json")

    def test_scan_uses_the_suppressions_count(self, scan_env, monkeypatch):
        monkeypatch.setattr(sch, "load_palette_counts", lambda: {
            "docs/interactive/tools/ActiveTool.jsx": 4})
        data = sch.scan(today=datetime(2026, 4, 19, tzinfo=timezone.utc))
        by_key = {r["key"]: r for r in data["tools"]}
        assert by_key["active-tool"]["tailwind_palette"] == 4
        assert by_key["legacy-tool"]["tailwind_palette"] == 0
        assert data["summary"]["palette_suppressions"] == {"files": 1, "total": 4}

    def test_repo_counts_cover_registered_tools(self):
        counts = sch.load_palette_counts()
        assert sum(counts.values()) > 0
        reg = yaml.safe_load(sch.REGISTRY.read_text(encoding="utf-8"))
        registered = {(sch.REPO / t["file"]).relative_to(sch.REPO).as_posix()
                      for t in reg["tools"]}
        assert registered & set(counts), "no registered tool has a palette count"


# ---------------------------------------------------------------------------
# Hex counts (#4476): one definition, ESLint's da/no-hardcoded-hex. The
# scanner used to match `#[0-9a-fA-F]{3,8}` itself, so an issue number such as
# `(#3778)` was a color here whatever the rule decided.
# ---------------------------------------------------------------------------
class TestHexCountsFromSuppressions:
    def test_scanner_defines_no_hex_pattern(self):
        assert not hasattr(sch, "_HEX_RE")
        assert not hasattr(sch, "count_hex_colors")
        source = Path(sch.__file__).read_text(encoding="utf-8")
        assert "0-9a-fA-F" not in source and "0-9a-f]" not in source, (
            "scan_component_health.py defines a hex pattern again; read "
            "da/no-hardcoded-hex's counts (load_hex_counts) instead")

    def test_reads_the_hex_rule_only(self, tmp_path):
        p = tmp_path / "s.json"
        p.write_text(
            '{"src/a.jsx": {"da/no-hardcoded-hex": {"count": 2},'
            ' "da/no-tailwind-palette": {"count": 7}},'
            ' "src/b.js": {"da/no-tailwind-palette": {"count": 1}}}', encoding="utf-8")
        assert sch.load_hex_counts(p) == {"tools/portal/src/a.jsx": 2}
        assert sch.load_palette_counts(p) == {
            "tools/portal/src/a.jsx": 7, "tools/portal/src/b.js": 1}

    def test_scan_uses_the_suppressions_count(self, scan_env, monkeypatch):
        # ActiveTool.jsx holds no hex at all: the number is the rule's, not a
        # second count of the file's text.
        monkeypatch.setattr(sch, "load_hex_counts", lambda: {
            "docs/interactive/tools/ActiveTool.jsx": 3})
        data = sch.scan(today=datetime(2026, 4, 19, tzinfo=timezone.utc))
        by_key = {r["key"]: r for r in data["tools"]}
        assert by_key["active-tool"]["hex_colors_hardcoded"] == 3
        assert "hex_colors_total" not in by_key["active-tool"]
        assert data["summary"]["tools_with_hardcoded_hex"] == 1

    def test_the_rule_is_ratcheted(self):
        rules = json.loads((sch.REPO / "tools/portal/eslint-rules/ratchet-rules.json")
                           .read_text(encoding="utf-8"))["rules"]
        assert sch.HEX_RULE in rules and sch.PALETTE_RULE in rules


# ---------------------------------------------------------------------------
# px counts (#4867 L3): one definition, ESLint's da/no-hardcoded-px. The
# scanner matched `<digits>px` in the file text itself, which counted the
# `1px solid` borders the rule allows and missed `fontSize: 12` and `px(12)`.
# ---------------------------------------------------------------------------
class TestPxCountsFromSuppressions:
    def test_scanner_defines_no_px_pattern(self):
        assert not hasattr(sch, "_PX_RE")
        source = Path(sch.__file__).read_text(encoding="utf-8")
        assert "px\\b" not in source and "\\d*px" not in source, (
            "scan_component_health.py defines a px pattern again; read "
            "da/no-hardcoded-px's counts (load_px_counts) instead")

    def test_reads_the_px_rule_only(self, tmp_path):
        p = tmp_path / "s.json"
        p.write_text(
            '{"src/a.jsx": {"da/no-hardcoded-px": {"count": 4},'
            ' "da/no-hardcoded-hex": {"count": 2}}}', encoding="utf-8")
        assert sch.load_px_counts(p) == {"tools/portal/src/a.jsx": 4}

    def test_scan_uses_the_suppressions_count(self, scan_env, monkeypatch):
        monkeypatch.setattr(sch, "load_px_counts", lambda: {
            "docs/interactive/tools/ActiveTool.jsx": 5})
        data = sch.scan(today=datetime(2026, 4, 19, tzinfo=timezone.utc))
        by_key = {r["key"]: r for r in data["tools"]}
        assert by_key["active-tool"]["px_hardcoded"] == 5

    def test_the_rule_is_ratcheted(self):
        rules = json.loads((sch.REPO / "tools/portal/eslint-rules/ratchet-rules.json")
                           .read_text(encoding="utf-8"))["rules"]
        assert sch.PX_RULE in rules
