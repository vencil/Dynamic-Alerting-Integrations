"""Self-test for check_rulepack_header_history.py.

The repository is clean, so a pattern that matched nothing would be
invisible: each delivery-history shape is fed a line it must flag, and the
lines a pack comment legitimately carries (a ticket that tracks an invariant, an
exporter version, a calibration-day step, an example timestamp) must pass.
"""

from __future__ import annotations

import pytest

import check_rulepack_header_history as lint  # noqa: E402
import _lint_exemptions  # noqa: E402


def _header(*lines: str) -> str:
    return "\n".join(("# ====", *lines, "# ====", "groups: []", "")) + "\n"


@pytest.mark.parametrize("line", [
    "# ⛔ 舊的那句已不適用：PR-C（#1314）讓宣告集生效",
    "# rewired in PR-2",
    "# landed in PR3-pre",
    "# lands in a later slice (S5)",
    "# compiled from since S3b",
    "# Wave 2 companion",
    "# Phase 3 rollout",
    "# (TRK-339 WS1a / #1200)",
    "# ✅ D-A PR-3 起本檔是手寫的唯一來源",
    "# source since #1595 D1a",
    "# 起始值的推導（#1196 D）",
    "# Scope 邊界 (#880 Day-3)",
    "# epic #1200 D2（2026-07-23 LOCKED）",
    "# v1.12.0: Heap memory 監控",
    "#   - da_config_event → Config lifecycle events (v1.7.0+)",
    "# #3924 起出貨的 chart values",
    "# === 修法 (#869 → #3771 → #4097) ===",
])
def test_each_history_shape_is_flagged(line):
    hits = lint.scan_text(_header(line))
    assert hits, f"not flagged: {line!r}"
    assert {no for no, *_ in hits} == {2}


def test_an_indented_version_heading_inside_groups_is_flagged():
    text = _header("# hdr") + "  - name: x\n      # v1.12.0: Heap memory monitoring\n"
    hits = lint.scan_text(text)
    assert [(label, line) for _, label, _, line in hits] == [
        ("release history", "      # v1.12.0: Heap memory monitoring"),
    ]


@pytest.mark.parametrize("line", [
    "# 本 pack 讀的每個原始指標選擇器，CI 都拿真實 exporter 核對（#3833）",
    "#   prometheus/mysqld_exporter v0.21.0",
    "#   Day 0：直接查該租戶的原始 metric 取正常水位分布。",
    "#   Day N：da-tools threshold-recommend",
    '#     expires: "2026-04-01T00:00:00Z"   # ISO 8601, optional',
    "# Rule Pack: Tenant Exporter Liveness (#869) — always-on",
    "# 相關：#1176（precision 校準）",
    "# ADR-105 §8 lifecycle",
    "# Micrometer JvmThreadMetrics.java 在 v1.0.0／v1.0.11／v1.1.0 各 tag 的內容",
    "#   PRE-EDIT rule, and the process stays Up.",
    "# PRE: the value before the edit",
    "# PRO tip: read the runbook first",
    "# pinned by promtool case S1-scrape-jitter-absorbed",
])
def test_present_tense_lines_pass(line):
    assert lint.scan_text(_header(line)) == []


def test_generated_blocks_are_not_read():
    text = (
        "# Rule Pack: demo\n"
        "# >>> GENERATED:threshold-registry:pack-demo — generated block\n"
        "#   key: 1   # renamed in PR-2 (#1196 C identity fix)\n"
        "# <<< GENERATED:threshold-registry:pack-demo\n"
        "groups: []\n"
    )
    assert lint.scan_text(text) == []


def test_comments_below_the_header_are_read():
    """A comment between groups, before a rule, or inside an ``expr`` block
    scalar is read like the header: the history narrative a reader meets
    beside a rule is the same problem as the one in the header."""
    text = (
        "# Rule Pack: demo\n"
        "groups:\n"
        "  # ── Replica collapse (#1595 D1b) ──\n"
        "  - name: demo\n"
        "    rules:\n"
        "      # Since #3483 every exporter pod is a scrape target\n"
        "      - alert: Demo\n"
        "        expr: |\n"
        "          # landed in PR-2\n"
        "          up == 0\n"
        "        labels: {severity: warning}  # Phase 3 rollout\n"
    )
    assert {no for no, *_ in lint.scan_text(text)} == {3, 6, 9}


def test_the_codename_catalog_is_imported_not_copied():
    import check_codename_leak
    for entry in check_codename_leak.PATTERNS:
        assert entry in lint.PATTERNS


def test_scope_reads_every_pack_registry_and_recipe():
    rels = {p.relative_to(lint.REPO_ROOT).as_posix() for p in lint.scope_files()}
    assert "rule-packs/threshold-registry.yaml" in rels
    assert any(r.startswith("rule-packs/rule-pack-") for r in rels)
    assert any(r.startswith("rule-packs/recipes/") for r in rels)
    for rel in rels:
        assert lint.in_exemption_scope(rel), rel


@pytest.mark.parametrize("rel", [
    "rule-packs/README.md",
    "rule-packs/recipes/examples/conf.d/shop.yaml",
    "rule-packs/exporters/db2.yaml",
    "k8s/03-monitoring/configmap-rules-mariadb.yaml",
])
def test_paths_outside_the_scope_are_not_exemptible(rel):
    assert not lint.in_exemption_scope(rel)


def test_the_repository_headers_are_clean(monkeypatch):
    """The shipped headers pass the lint as the hook runs it: through main()
    with --ci, so an entry in lint-exemptions.toml excuses its line here too
    (scanning with scan_text alone would turn a legitimate exemption red)."""
    monkeypatch.setattr("sys.argv", ["check_rulepack_header_history.py", "--ci"])
    assert lint.main() == 0


def _with_entries(monkeypatch, entries):
    real = _lint_exemptions.LintExemptions
    monkeypatch.setattr(lint, "LintExemptions",
                        lambda name, **kw: real(name, entries=entries, **kw))


def test_an_exemption_excuses_its_line_and_a_stale_one_fails(monkeypatch, tmp_path, capsys):
    pack = tmp_path / "rule-packs" / "rule-pack-demo.yaml"
    pack.parent.mkdir(parents=True)
    pack.write_text(_header("# rewired in PR-2"), encoding="utf-8")
    monkeypatch.setattr(lint, "REPO_ROOT", tmp_path)
    monkeypatch.setattr("sys.argv", ["check_rulepack_header_history.py", "--ci"])

    entry = _lint_exemptions.Exemption(
        lint="rulepack-header-history", path="rule-packs/rule-pack-demo.yaml",
        match="rewired in PR-2", reason="test")
    _with_entries(monkeypatch, [entry])
    assert lint.main() == 0

    _with_entries(monkeypatch, [])
    assert lint.main() == 1
    assert "rule-pack-demo.yaml:2:" in capsys.readouterr().err

    pack.write_text(_header("# present tense"), encoding="utf-8")
    _with_entries(monkeypatch, [entry])
    assert lint.main() == 1
    assert "no longer match" in capsys.readouterr().err


def test_no_file_in_scope_is_a_caller_error(monkeypatch, tmp_path):
    monkeypatch.setattr(lint, "REPO_ROOT", tmp_path)
    monkeypatch.setattr("sys.argv", ["check_rulepack_header_history.py", "--ci"])
    _with_entries(monkeypatch, [])
    assert lint.main() == 2
