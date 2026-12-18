#!/usr/bin/env python3
"""test_drift_detect.py — drift_detect.py pytest 測試。

驗證:
  1. compute_dir_manifest() — SHA-256 計算
  2. compare_manifests() — added/removed/modified 分類
  3. classify expected vs unexpected drift
  4. analyze_drift() — 全管線 pairwise 比較
  5. suggest_reconcile() — 修復建議
  6. 輸出格式 (text/JSON/markdown)
  7. CLI (argparse + main)
"""

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

import drift_detect as dd  # noqa: E402
from _lib_exitcodes import (  # noqa: E402  (#3216)
    EXIT_CALLER_ERROR, CallerError, emit_result, encode_json)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write_yaml(dir_path: Path, filename: str, content: str):
    """Write a YAML file to a directory."""
    (dir_path / filename).write_text(content, encoding="utf-8")


@pytest.fixture
def two_dirs(tmp_path):
    """Create two config directories with overlapping content."""
    dir_a = tmp_path / "cluster-a"
    dir_b = tmp_path / "cluster-b"
    dir_a.mkdir()
    dir_b.mkdir()

    # Identical file
    _write_yaml(dir_a, "db-shared.yaml", "tenants: {shared: {v: true}}")
    _write_yaml(dir_b, "db-shared.yaml", "tenants: {shared: {v: true}}")

    # Modified file
    _write_yaml(dir_a, "db-prod.yaml", "tenants: {timeout: {v: 30}}")
    _write_yaml(dir_b, "db-prod.yaml", "tenants: {timeout: {v: 60}}")

    # Only in A
    _write_yaml(dir_a, "db-legacy.yaml", "tenants: {legacy: {v: true}}")

    # Only in B
    _write_yaml(dir_b, "db-new.yaml", "tenants: {new: {v: true}}")

    # Expected drift (cluster-specific)
    _write_yaml(dir_a, "_cluster_override.yaml", "cluster: a")
    _write_yaml(dir_b, "_cluster_override.yaml", "cluster: b")

    return dir_a, dir_b


@pytest.fixture
def three_dirs(tmp_path):
    """Three dirs for pairwise testing."""
    dirs = []
    for name in ("alpha", "beta", "gamma"):
        d = tmp_path / name
        d.mkdir()
        _write_yaml(d, "db-common.yaml", f"env: {name}")
        dirs.append(d)
    # alpha and beta share an extra file
    _write_yaml(dirs[0], "db-extra.yaml", "extra: true")
    _write_yaml(dirs[1], "db-extra.yaml", "extra: true")
    return dirs


# ---------------------------------------------------------------------------
# TestComputeManifest
# ---------------------------------------------------------------------------


class TestComputeManifest:
    """compute_dir_manifest() SHA-256 計算測試。"""

    def test_empty_dir(self, tmp_path):
        """空目錄回傳空 manifest。"""
        d = tmp_path / "empty"
        d.mkdir()
        m = dd.compute_dir_manifest(str(d), label="test")
        assert m.label == "test"
        assert m.files == {}

    def test_single_file(self, tmp_path):
        """單一 YAML 檔案正確計算 SHA-256。"""
        d = tmp_path / "single"
        d.mkdir()
        _write_yaml(d, "db-a.yaml", "tenants: {}")
        m = dd.compute_dir_manifest(str(d))
        assert "db-a.yaml" in m.files
        assert len(m.files["db-a.yaml"]) == 64  # sha256 hex length

    def test_multiple_files(self, tmp_path):
        """多檔案 manifest 包含所有 YAML。"""
        d = tmp_path / "multi"
        d.mkdir()
        for name in ("db-a.yaml", "db-b.yaml", "db-c.yaml"):
            _write_yaml(d, name, f"name: {name}")
        m = dd.compute_dir_manifest(str(d))
        assert len(m.files) == 3

    def test_hidden_files_skipped(self, tmp_path):
        """隱藏檔案 (.) 被忽略。"""
        d = tmp_path / "hidden"
        d.mkdir()
        _write_yaml(d, ".hidden.yaml", "secret: true")
        _write_yaml(d, "db-a.yaml", "visible: true")
        m = dd.compute_dir_manifest(str(d))
        assert ".hidden.yaml" not in m.files
        assert "db-a.yaml" in m.files

    def test_nonexistent_dir(self, tmp_path):
        """#3751：不存在的目錄不再回傳空 manifest（那會把另一邊的每個檔都報成 drift）——
        da-guard 列不到，fail closed。"""
        with pytest.raises(dd._lib_parse_cache.ParseTreeError):
            dd.compute_dir_manifest(str(tmp_path / "nope"))

    @pytest.mark.parametrize("carrier", ["alpha.yml", "Alpha.YAML"])
    def test_sees_yml_and_upper_case_the_same_as_yaml(self, tmp_path, carrier):
        """#1603 — a `.yml` / `.YAML` carrier must enter the manifest like `.yaml`.

        WHY: the exporter reads both spellings in any case, so two clusters
        that differ only in a `.yml` tenant DO drift. Measured before the fix
        with byte-identical bodies: `alpha.yaml` → 2 entries, `alpha.yml` and
        `Alpha.YAML` → 1 entry — the same answer as a tree with NO tenant, so
        the drift was reported as "drift-free". The `notenants` arm is the
        sensitivity control: if it ever equals the `yaml` arm the comparison
        has no discriminating power and this test proves nothing.
        """
        body = "tenants:\n  alpha:\n    pg_connections: 90\n"
        seen = {}
        for arm, name in (("yaml", "alpha.yaml"), ("other", carrier),
                          ("notenants", None)):
            d = tmp_path / arm
            d.mkdir()
            _write_yaml(d, "_defaults.yaml", "defaults: {}\n")
            if name:
                _write_yaml(d, name, body)
            seen[arm] = dd.compute_dir_manifest(str(d)).files
        assert seen["yaml"] != seen["notenants"], (
            "fixture is vacuous — removing the tenant changed nothing")
        assert carrier in seen["other"], (
            f"{carrier} is invisible to the manifest: {sorted(seen['other'])}")
        # Same bodies ⇒ same hash multiset; only the NAMES differ.
        assert sorted(seen["other"].values()) == sorted(seen["yaml"].values())

    def test_same_content_same_hash(self, tmp_path):
        """相同內容產生相同 SHA-256。"""
        d1 = tmp_path / "d1"
        d2 = tmp_path / "d2"
        d1.mkdir()
        d2.mkdir()
        _write_yaml(d1, "db-a.yaml", "identical: true")
        _write_yaml(d2, "db-a.yaml", "identical: true")
        m1 = dd.compute_dir_manifest(str(d1))
        m2 = dd.compute_dir_manifest(str(d2))
        assert m1.files["db-a.yaml"] == m2.files["db-a.yaml"]

    def test_label_defaults_to_dirname(self, tmp_path):
        """未指定 label 時使用目錄名稱。"""
        d = tmp_path / "my-cluster"
        d.mkdir()
        m = dd.compute_dir_manifest(str(d))
        assert m.label == "my-cluster"


# ---------------------------------------------------------------------------
# TestCompareManifests
# ---------------------------------------------------------------------------


class TestCompareManifests:
    """compare_manifests() 差異分類測試。"""

    def test_identical(self, tmp_path):
        """完全相同的目錄無 drift。"""
        d = tmp_path / "same"
        d.mkdir()
        _write_yaml(d, "db-a.yaml", "same: true")
        m = dd.compute_dir_manifest(str(d))
        report = dd.compare_manifests(m, m)
        assert len(report.items) == 0

    def test_added_file(self, two_dirs):
        """target 多出的檔案標記為 added。"""
        dir_a, dir_b = two_dirs
        m_a = dd.compute_dir_manifest(str(dir_a), "A")
        m_b = dd.compute_dir_manifest(str(dir_b), "B")
        report = dd.compare_manifests(m_a, m_b)
        added = [i for i in report.items if i.drift_type == "added"]
        assert any(i.filename == "db-new.yaml" for i in added)

    def test_removed_file(self, two_dirs):
        """source 獨有的檔案標記為 removed。"""
        dir_a, dir_b = two_dirs
        m_a = dd.compute_dir_manifest(str(dir_a), "A")
        m_b = dd.compute_dir_manifest(str(dir_b), "B")
        report = dd.compare_manifests(m_a, m_b)
        removed = [i for i in report.items if i.drift_type == "removed"]
        assert any(i.filename == "db-legacy.yaml" for i in removed)

    def test_modified_file(self, two_dirs):
        """內容不同的檔案標記為 modified。"""
        dir_a, dir_b = two_dirs
        m_a = dd.compute_dir_manifest(str(dir_a), "A")
        m_b = dd.compute_dir_manifest(str(dir_b), "B")
        report = dd.compare_manifests(m_a, m_b)
        modified = [i for i in report.items if i.drift_type == "modified"]
        assert any(i.filename == "db-prod.yaml" for i in modified)

    def test_expected_drift(self, two_dirs):
        """_cluster_ 前綴的檔案標記為 expected。"""
        dir_a, dir_b = two_dirs
        m_a = dd.compute_dir_manifest(str(dir_a), "A")
        m_b = dd.compute_dir_manifest(str(dir_b), "B")
        report = dd.compare_manifests(m_a, m_b)
        cluster_items = [
            i for i in report.items
            if i.filename == "_cluster_override.yaml"
        ]
        assert len(cluster_items) == 1
        assert cluster_items[0].expected is True

    def test_unexpected_count(self, two_dirs):
        """unexpected_count 正確計算。"""
        dir_a, dir_b = two_dirs
        m_a = dd.compute_dir_manifest(str(dir_a), "A")
        m_b = dd.compute_dir_manifest(str(dir_b), "B")
        report = dd.compare_manifests(m_a, m_b)
        # db-prod (modified), db-legacy (removed), db-new (added) = 3 unexpected
        assert report.unexpected_count == 3


# ---------------------------------------------------------------------------
# TestClassifyDrift
# ---------------------------------------------------------------------------


class TestClassifyDrift:
    """expected vs unexpected 分類邏輯。"""

    def test_local_prefix_expected(self, tmp_path):
        """_local_ 前綴也標記為 expected。"""
        d1 = tmp_path / "d1"
        d2 = tmp_path / "d2"
        d1.mkdir()
        d2.mkdir()
        _write_yaml(d1, "_local_tuning.yaml", "local: d1")
        _write_yaml(d2, "_local_tuning.yaml", "local: d2")
        m1 = dd.compute_dir_manifest(str(d1), "D1")
        m2 = dd.compute_dir_manifest(str(d2), "D2")
        report = dd.compare_manifests(m1, m2)
        assert report.items[0].expected is True

    def test_custom_ignore_prefix(self, tmp_path):
        """自定義 ignore_prefixes。"""
        d1 = tmp_path / "d1"
        d2 = tmp_path / "d2"
        d1.mkdir()
        d2.mkdir()
        _write_yaml(d1, "env_override.yaml", "env: d1")
        _write_yaml(d2, "env_override.yaml", "env: d2")
        m1 = dd.compute_dir_manifest(str(d1), "D1")
        m2 = dd.compute_dir_manifest(str(d2), "D2")
        report = dd.compare_manifests(m1, m2,
                                       ignore_prefixes=("env_",))
        assert report.items[0].expected is True

    def test_no_ignore_prefix(self, tmp_path):
        """空 ignore_prefixes → 全部 unexpected。"""
        d1 = tmp_path / "d1"
        d2 = tmp_path / "d2"
        d1.mkdir()
        d2.mkdir()
        _write_yaml(d1, "_cluster_x.yaml", "x: 1")
        _write_yaml(d2, "_cluster_x.yaml", "x: 2")
        m1 = dd.compute_dir_manifest(str(d1), "D1")
        m2 = dd.compute_dir_manifest(str(d2), "D2")
        report = dd.compare_manifests(m1, m2, ignore_prefixes=())
        assert report.items[0].expected is False


# ---------------------------------------------------------------------------
# TestAnalyzeDrift
# ---------------------------------------------------------------------------


class TestAnalyzeDrift:
    """analyze_drift() 全管線 pairwise 比較。"""

    def test_two_dirs(self, two_dirs):
        """兩個目錄產生 1 個 DriftReport。"""
        dir_a, dir_b = two_dirs
        reports = dd.analyze_drift(
            [str(dir_a), str(dir_b)],
            labels=["A", "B"],
        )
        assert len(reports) == 1
        assert reports[0].source_label == "A"
        assert reports[0].target_label == "B"

    def test_three_dirs(self, three_dirs):
        """三個目錄產生 3 個 pairwise DriftReport。"""
        reports = dd.analyze_drift(
            [str(d) for d in three_dirs],
            labels=["alpha", "beta", "gamma"],
        )
        assert len(reports) == 3

    def test_auto_labels(self, two_dirs):
        """不指定 labels 時自動產生 dir-1, dir-2。"""
        dir_a, dir_b = two_dirs
        reports = dd.analyze_drift([str(dir_a), str(dir_b)])
        assert reports[0].source_label == "dir-1"
        assert reports[0].target_label == "dir-2"

    def test_identical_dirs(self, tmp_path):
        """完全相同的目錄 → drift_free。"""
        d1 = tmp_path / "d1"
        d2 = tmp_path / "d2"
        d1.mkdir()
        d2.mkdir()
        _write_yaml(d1, "db-a.yaml", "same: true")
        _write_yaml(d2, "db-a.yaml", "same: true")
        reports = dd.analyze_drift([str(d1), str(d2)])
        assert len(reports[0].items) == 0


# ---------------------------------------------------------------------------
# TestSuggestReconcile
# ---------------------------------------------------------------------------


class TestSuggestReconcile:
    """suggest_reconcile() 修復建議。"""

    def test_added(self):
        """added 建議 copy 或 remove。"""
        item = dd.DriftItem(
            filename="db-new.yaml",
            drift_type="added",
            source_label="A",
            target_label="B",
        )
        suggestion = dd.suggest_reconcile(item)
        assert "Copy" in suggestion
        assert "db-new.yaml" in suggestion

    def test_removed(self):
        """removed 建議 copy 或 remove。"""
        item = dd.DriftItem(
            filename="db-old.yaml",
            drift_type="removed",
            source_label="A",
            target_label="B",
        )
        suggestion = dd.suggest_reconcile(item)
        assert "Copy" in suggestion
        assert "db-old.yaml" in suggestion

    def test_modified(self):
        """modified 建議 review diff。"""
        item = dd.DriftItem(
            filename="db-prod.yaml",
            drift_type="modified",
            source_label="A",
            target_label="B",
        )
        suggestion = dd.suggest_reconcile(item)
        assert "diff" in suggestion.lower()
        assert "db-prod.yaml" in suggestion


# ---------------------------------------------------------------------------
# TestBuildSummary
# ---------------------------------------------------------------------------


class TestBuildSummary:
    """build_summary() 結構化摘要。"""

    def test_structure(self, two_dirs):
        """摘要包含必要欄位。"""
        dir_a, dir_b = two_dirs
        reports = dd.analyze_drift(
            [str(dir_a), str(dir_b)], labels=["A", "B"],
        )
        summary = dd.build_summary(reports)
        assert "timestamp" in summary
        assert "pair_count" in summary
        assert "total_drift" in summary
        assert "unexpected_drift" in summary
        assert "drift_free" in summary
        assert "pairs" in summary

    def test_drift_free_when_identical(self, tmp_path):
        """完全相同 → drift_free = True。"""
        d1 = tmp_path / "d1"
        d2 = tmp_path / "d2"
        d1.mkdir()
        d2.mkdir()
        _write_yaml(d1, "db-a.yaml", "same: true")
        _write_yaml(d2, "db-a.yaml", "same: true")
        reports = dd.analyze_drift([str(d1), str(d2)])
        summary = dd.build_summary(reports)
        assert summary["drift_free"] is True

    def test_not_drift_free(self, two_dirs):
        """有差異 → drift_free = False。"""
        dir_a, dir_b = two_dirs
        reports = dd.analyze_drift(
            [str(dir_a), str(dir_b)], labels=["A", "B"],
        )
        summary = dd.build_summary(reports)
        assert summary["drift_free"] is False


# ---------------------------------------------------------------------------
# TestOutputFormatting
# ---------------------------------------------------------------------------


class TestOutputFormatting:
    """輸出格式測試。"""

    def test_text_drift_free(self, tmp_path):
        """無 drift 的 text 報告。"""
        d1 = tmp_path / "d1"
        d2 = tmp_path / "d2"
        d1.mkdir()
        d2.mkdir()
        _write_yaml(d1, "db-a.yaml", "same: true")
        _write_yaml(d2, "db-a.yaml", "same: true")
        reports = dd.analyze_drift([str(d1), str(d2)])
        summary = dd.build_summary(reports)
        text = dd.format_text_report(summary)
        assert "No unexpected drift" in text

    def test_text_with_drift(self, two_dirs):
        """有 drift 的 text 報告包含檔名和類型。"""
        dir_a, dir_b = two_dirs
        reports = dd.analyze_drift(
            [str(dir_a), str(dir_b)], labels=["A", "B"],
        )
        summary = dd.build_summary(reports)
        text = dd.format_text_report(summary)
        assert "db-prod.yaml" in text
        assert "modified" in text

    def test_json_format(self, two_dirs):
        """JSON 報告可解析。"""
        dir_a, dir_b = two_dirs
        reports = dd.analyze_drift(
            [str(dir_a), str(dir_b)], labels=["A", "B"],
        )
        summary = dd.build_summary(reports)
        output = encode_json(summary)
        data = json.loads(output)
        assert data["pair_count"] == 1
        assert data["unexpected_drift"] > 0

    def test_markdown_format(self, two_dirs):
        """Markdown 報告包含表格。"""
        dir_a, dir_b = two_dirs
        reports = dd.analyze_drift(
            [str(dir_a), str(dir_b)], labels=["A", "B"],
        )
        summary = dd.build_summary(reports)
        md = dd.format_markdown_report(summary)
        assert "# Cross-Cluster" in md
        assert "| File |" in md
        assert "Reconciliation" in md

    def test_markdown_drift_free(self, tmp_path):
        """無 drift 的 Markdown 報告。"""
        d1 = tmp_path / "d1"
        d2 = tmp_path / "d2"
        d1.mkdir()
        d2.mkdir()
        _write_yaml(d1, "db-a.yaml", "same: true")
        _write_yaml(d2, "db-a.yaml", "same: true")
        reports = dd.analyze_drift([str(d1), str(d2)])
        summary = dd.build_summary(reports)
        md = dd.format_markdown_report(summary)
        assert "No unexpected drift" in md


# ---------------------------------------------------------------------------
# TestCLI
# ---------------------------------------------------------------------------


class TestCLI:
    """CLI argparse + main() 測試。"""

    def test_parser_defaults(self):
        """Parser 預設值正確。"""
        parser = dd.build_parser()
        args = parser.parse_args(["--dirs", "a,b"])
        assert args.dirs == "a,b"
        assert args.json is False
        assert args.ci is False

    @pytest.mark.parametrize("dirs", ["{a},,{b}", "{a},{b},"])
    def test_an_empty_item_is_refused(self, two_dirs, capsys, cli_argv, dirs):
        """#3751：空項不是「略過」——`a,,b` 以前被讀成 `a,b`。"""
        dir_a, dir_b = two_dirs
        value = dirs.format(a=dir_a, b=dir_b)
        cli_argv("drift_detect", "--dirs", value)
        with pytest.raises(SystemExit) as e:
            dd.main()
        assert e.value.code == 2
        assert f"an empty item in {value!r}" in capsys.readouterr().err

    def test_labels_follow_the_rule_of_dirs(self, two_dirs, capsys, cli_argv):
        """#3751 review：`--labels` 與 `--dirs` 依位置配對，同一條規則。"""
        dir_a, dir_b = two_dirs
        cli_argv("drift_detect", "--dirs", f"{dir_a},{dir_b}", "--labels", "A,")
        with pytest.raises(SystemExit) as e:
            dd.main()
        assert e.value.code == 2
        assert "argument --labels: an empty item in 'A,'" in capsys.readouterr().err
        cli_argv("drift_detect", "--dirs", f"{dir_a},{dir_b}", "--labels", "")
        with pytest.raises(SystemExit) as e:
            dd.main()
        assert e.value.code == 2, "`--labels ''` is an empty item, not none given"
        cli_argv("drift_detect", "--dirs", f"{dir_a},{dir_b}", "--labels", "A, B", "--json")
        doc = dd.main().document
        assert doc["pairs"][0]["target"] == " B", doc

    def test_an_item_is_not_stripped(self, two_dirs, cli_argv):
        """#3751：`a, b` 的空白是路徑的一部分，不被去掉成另一個目錄。"""
        dir_a, dir_b = two_dirs
        cli_argv("drift_detect", "--dirs", f"{dir_a}, {dir_b}")
        with pytest.raises(CallerError) as e:
            dd.main()
        assert f"--dirs  {dir_b}" in str(e.value)

    def test_every_item_is_judged_before_any_is_read(self, two_dirs, tmp_path, cli_argv):
        """#3751：第二個目錄不存在時點名它，第一個目錄沒被讀（不會因為少一邊而報 drift）。"""
        dir_a, _ = two_dirs
        gone = tmp_path / "gone"
        cli_argv("drift_detect", "--dirs", f"{dir_a},{gone}", "--json")
        with pytest.raises(CallerError) as e:
            dd.main()
        assert e.value.reason == "dir_not_found"
        assert f"--dirs {gone}" in str(e.value)

    def test_main_text_output(self, two_dirs, monkeypatch, capsys, cli_argv):
        """預設 text 輸出。"""
        dir_a, dir_b = two_dirs
        cli_argv("drift_detect", "--dirs", f"{dir_a},{dir_b}", "--labels", "A,B")
        emit_result(dd.main())
        out = capsys.readouterr().out
        assert "Cross-Cluster" in out
        assert "Unexpected" in out

    def test_main_json_output(self, two_dirs, monkeypatch, capsys, cli_argv):
        """--json 輸出 JSON。"""
        dir_a, dir_b = two_dirs
        cli_argv("drift_detect", "--dirs", f"{dir_a},{dir_b}", "--json")
        emit_result(dd.main())
        out = capsys.readouterr().out
        data = json.loads(out)
        assert "pair_count" in data

    def test_main_markdown_output(self, two_dirs, monkeypatch, capsys, cli_argv):
        """--markdown 輸出 Markdown。"""
        dir_a, dir_b = two_dirs
        cli_argv("drift_detect", "--dirs", f"{dir_a},{dir_b}", "--markdown")
        emit_result(dd.main())
        out = capsys.readouterr().out
        assert "# Cross-Cluster" in out

    def test_main_ci_exits_on_drift(self, two_dirs, monkeypatch, capsys, cli_argv):
        """--ci 有 unexpected drift 時 exit 1。"""
        dir_a, dir_b = two_dirs
        cli_argv("drift_detect", "--dirs", f"{dir_a},{dir_b}", "--ci")
        assert emit_result(dd.main()) == 1  # #3216: returned, as run() exits with it

    def test_main_ci_success(self, tmp_path, monkeypatch, capsys, cli_argv):
        """--ci 無 drift 時 exit 0。"""
        d1 = tmp_path / "d1"
        d2 = tmp_path / "d2"
        d1.mkdir()
        d2.mkdir()
        _write_yaml(d1, "db-a.yaml", "same: true")
        _write_yaml(d2, "db-a.yaml", "same: true")
        cli_argv("drift_detect", "--dirs", f"{d1},{d2}", "--ci")
        # Should not raise
        emit_result(dd.main())

    def test_main_insufficient_dirs(self, tmp_path, monkeypatch, cli_argv):
        """只給 1 個目錄 → caller error (bad args)。"""
        d = tmp_path / "only"
        d.mkdir()
        cli_argv("drift_detect", "--dirs", str(d))
        with pytest.raises(SystemExit) as exc_info:
            emit_result(dd.main())
        assert exc_info.value.code == EXIT_CALLER_ERROR

    def test_main_missing_dir(self, tmp_path, monkeypatch, cli_argv):
        """不存在的目錄 → caller error (missing path)。"""
        d = tmp_path / "exists"
        d.mkdir()
        cli_argv("drift_detect", "--dirs", f"{d},{tmp_path / 'nope'}")
        from _lib_exitcodes import CallerError  # rc 2 at run()'s exit (#3276)
        with pytest.raises(CallerError) as exc_info:
            emit_result(dd.main())
        assert exc_info.value.reason == "dir_not_found"
        assert str(tmp_path / "nope") in str(exc_info.value)
        assert f"{d}:" not in str(exc_info.value)

    def test_main_label_mismatch(self, two_dirs, monkeypatch, cli_argv):
        """--labels 數量不符 → caller error (bad args)。"""
        dir_a, dir_b = two_dirs
        cli_argv("drift_detect", "--dirs", f"{dir_a},{dir_b}", "--labels", "A,B,C")
        with pytest.raises(SystemExit) as exc_info:
            emit_result(dd.main())
        assert exc_info.value.code == EXIT_CALLER_ERROR


# ---------------------------------------------------------------------------
# compute_dir_manifest — conf.d spelling parity, and the flat-scan guard
# ---------------------------------------------------------------------------
class TestManifestAcceptsBothSpellings:
    """#1603 — a carrier outside the manifest cannot produce drift.

    This tool's entire job is answering "do these two trees differ".
    `glob("*.yaml")` kept `db-b.yml` out of BOTH manifests, so two clusters
    that genuinely disagree about that tenant compared equal and the report
    said no drift — the one answer this tool must never give wrongly.

    Three-sided: LOWER (`.yml` hashed), CONTROL (`.yaml` unchanged), UPPER
    (names the exporter never loads stay out).

    ⚠️ Only the spelling axis; case (#1588) and `is_file` (#1607) were
    measured unchanged by the commit that added this class.
    """

    def _manifest(self, tmp_path, names):
        d = tmp_path / "conf.d"
        d.mkdir()
        for n in names:
            (d / n).write_text("tenants: {x: {v: true}}", encoding="utf-8")
        return set(dd.compute_dir_manifest(str(d)).files)

    def test_yml_carrier_is_hashed(self, tmp_path):
        """LOWER + CONTROL."""
        assert self._manifest(tmp_path, ["db-a.yaml", "db-b.yml"]) == {
            "db-a.yaml", "db-b.yml"}

    def test_non_config_extensions_stay_out(self, tmp_path):
        """UPPER."""
        assert self._manifest(
            tmp_path,
            ["db-a.yaml", "db-c.json", "db-d.yang", "plain.y", "notes.txt"],
        ) == {"db-a.yaml"}

    def test_hidden_carriers_still_skipped(self, tmp_path):
        """既有的 `.` 前綴排除未被本次改動碰到。"""
        assert self._manifest(
            tmp_path, ["db-a.yaml", ".hidden.yaml", ".hidden.yml"]) == {"db-a.yaml"}

    def test_a_yml_only_difference_is_now_reported_as_drift(self, tmp_path):
        """端到端：兩棵樹只在一個 `.yml` 載體上不同，必須報 drift。

        這是票面症狀本身——不是「manifest 少一個鍵」，是**這支工具對它唯一
        要回答的那個問題給了錯的答案**。
        """
        a, b = tmp_path / "a", tmp_path / "b"
        for d in (a, b):
            d.mkdir()
            (d / "db-a.yaml").write_text("tenants: {shared: {v: true}}", encoding="utf-8")
        (a / "db-b.yml").write_text("tenants: {x: {v: 1}}", encoding="utf-8")
        (b / "db-b.yml").write_text("tenants: {x: {v: 2}}", encoding="utf-8")

        report = dd.compare_manifests(
            dd.compute_dir_manifest(str(a), label="a"),
            dd.compute_dir_manifest(str(b), label="b"),
        )
        assert [(i.filename, i.drift_type) for i in report.items] == [
            ("db-b.yml", "modified")], (
            "before #1603 this list was EMPTY and the tool reported no drift; "
            "db-a.yaml is identical in both trees and is the CONTROL that "
            "proves the comparison is running at all"
        )


class TestTheWholeTreeIsCompared:
    """ADR-016 allows a conf.d in sub-directories and the exporter walks it
    recursively, so the manifest is the whole tree, keyed by the path
    relative to the directory. Before, only the top level was hashed: two
    trees differing only below the root compared equal ("no drift"), and
    the only signal was a line on stderr."""

    @staticmethod
    def _tree(root, files):
        for rel, text in files.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        return str(root)

    def test_a_change_below_the_root_is_drift(self, tmp_path, capsys):
        a = self._tree(tmp_path / "a", {"db-a.yaml": "tenants: {a: {v: 1}}",
                                        "region-eu/db-n.yaml": "tenants: {n: {v: 1}}"})
        b = self._tree(tmp_path / "b", {"db-a.yaml": "tenants: {a: {v: 1}}",
                                        "region-eu/db-n.yaml": "tenants: {n: {v: 2}}"})
        [report] = dd.analyze_drift([a, b])
        assert [(i.filename, i.drift_type) for i in report.items] == [
            ("region-eu/db-n.yaml", "modified")], (
            "db-a.yaml is identical on both sides: the control that the "
            "comparison runs at all")
        assert capsys.readouterr().err == ""   # nothing is left out to name

    def test_the_same_name_in_two_sub_directories_is_two_files(self, tmp_path):
        a = self._tree(tmp_path / "a", {"eu/t.yaml": "tenants: {e: {v: 1}}",
                                        "us/t.yaml": "tenants: {u: {v: 1}}"})
        b = self._tree(tmp_path / "b", {"eu/t.yaml": "tenants: {e: {v: 1}}",
                                        "us/t.yaml": "tenants: {u: {v: 9}}"})
        assert sorted(dd.compute_dir_manifest(a).files) == ["eu/t.yaml", "us/t.yaml"]
        [report] = dd.analyze_drift([a, b])
        assert [(i.filename, i.drift_type) for i in report.items] == [
            ("us/t.yaml", "modified")]

    def test_a_file_moved_between_sub_directories_is_removed_and_added(self, tmp_path):
        a = self._tree(tmp_path / "a", {"eu/t.yaml": "tenants: {t: {v: 1}}"})
        b = self._tree(tmp_path / "b", {"us/t.yaml": "tenants: {t: {v: 1}}"})
        [report] = dd.analyze_drift([a, b])
        assert sorted((i.filename, i.drift_type) for i in report.items) == [
            ("eu/t.yaml", "removed"), ("us/t.yaml", "added")]

    def test_an_ignored_prefix_names_the_file_in_any_sub_directory(self, tmp_path):
        a = self._tree(tmp_path / "a", {"eu/_cluster_x.yaml": "tenants: {x: {v: 1}}"})
        b = self._tree(tmp_path / "b", {"eu/_cluster_x.yaml": "tenants: {x: {v: 2}}"})
        [report] = dd.analyze_drift([a, b])
        assert [(i.filename, i.expected) for i in report.items] == [
            ("eu/_cluster_x.yaml", True)]

    def test_the_copy_suggestion_makes_the_sub_directory_first(self):
        item = dd.DriftItem(filename="eu/t.yaml", drift_type="removed",
                            source_label="a", target_label="b")
        assert dd.suggest_reconcile(item).endswith(
            "mkdir -p b/eu && cp a/eu/t.yaml b/eu/t.yaml")
        top = dd.DriftItem(filename="t.yaml", drift_type="added",
                           source_label="a", target_label="b")
        assert dd.suggest_reconcile(top).endswith(": cp b/t.yaml a/t.yaml")


# ---------------------------------------------------------------------------
# compute_crd_manifest — the cluster read, through _lib_kubectl (#3539)
# ---------------------------------------------------------------------------

class TestComputeCrdManifest:
    """`--mode operator` reads the cluster's PrometheusRules with
    `_lib_kubectl.kubectl_list`: a read kubectl did not answer is
    KubectlError (rc 2), never an empty cluster and never a traceback."""

    @staticmethod
    def _kubectl(monkeypatch, answer):
        import subprocess
        from _kubectl_fake import install
        calls = []

        def fake(cmd, **kw):
            calls.append(cmd)
            TestComputeCrdManifest.kwargs = kw
            if isinstance(answer, BaseException):
                raise answer
            return subprocess.CompletedProcess(cmd, *answer)
        install(monkeypatch, fake)
        return calls

    def test_kubectl_gets_30_seconds_and_this_tools_stdin(self, monkeypatch):
        """As before #3539, when this tool started kubectl itself: 30 s, and
        stdin inherited (None — not /dev/null), so an exec credential plugin
        can prompt."""
        self._kubectl(monkeypatch, (0, '{"items": []}', ""))
        dd.compute_crd_manifest("ns")
        assert self.kwargs["timeout"] == 30
        assert self.kwargs.get("stdin") is None and "input" not in self.kwargs

    def test_a_non_zero_exit_prints_kubectls_whole_stderr(self, monkeypatch):
        """Review of #3539: the reason an apiserver is unreachable is in the
        lines client-go logs BEFORE kubectl's own last line; this tool
        printed all of stderr before and must not keep the last line only.
        Control characters are replaced."""
        from _lib_kubectl import KubectlError
        stderr = ("E1114 memcache.go:265] dial tcp 10.0.0.1:6443: i/o timeout\x1b[2J\n"
                  "Unable to connect to the server: net/http: TLS handshake timeout\n")
        self._kubectl(monkeypatch, (1, "", stderr))
        with pytest.raises(KubectlError) as exc:
            dd.compute_crd_manifest("ns")
        said = str(exc.value)
        assert "failed (exit 1): Unable to connect to the server" in said
        assert "dial tcp 10.0.0.1:6443: i/o timeout?[2J\n" in said
        assert "\x1b" not in said

    def test_one_long_stderr_line_is_printed_past_the_messages_300_characters(self, monkeypatch):
        """CodeRabbit on #3539: "one line: the message already holds it" was
        wrong for a line longer than the 300 characters the message keeps —
        the rest was dropped while the docs said the stderr is printed."""
        from _lib_kubectl import KubectlError
        line = "error: " + "x" * 600 + " the-end-of-the-line"
        self._kubectl(monkeypatch, (1, "", line + "\n"))
        with pytest.raises(KubectlError) as exc:
            dd.compute_crd_manifest("ns")
        assert "the-end-of-the-line" in str(exc.value)

    def test_a_short_one_line_stderr_is_not_printed_twice(self, monkeypatch):
        from _lib_kubectl import KubectlError
        self._kubectl(monkeypatch, (1, "", "error: You must be logged in\n"))
        with pytest.raises(KubectlError) as exc:
            dd.compute_crd_manifest("ns")
        assert str(exc.value).count("You must be logged in") == 1

    def test_each_rule_is_hashed_by_its_groups(self, monkeypatch):
        import hashlib
        groups = [{"name": "g", "rules": []}]
        calls = self._kubectl(monkeypatch, (0, json.dumps({"items": [
            {"metadata": {"name": "pack-a"}, "spec": {"groups": groups}}]}), ""))
        manifest = dd.compute_crd_manifest("ns", kubeconfig="/kc", context="ctx")
        assert calls == [["kubectl", "--kubeconfig", "/kc", "--context", "ctx", "get",
                          "prometheusrules", "-n", "ns", "-o", "json"]]
        want = hashlib.sha256(json.dumps(
            groups, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        assert manifest.files == {"pack-a.yaml": want}
        assert (manifest.label, manifest.path) == ("cluster-crd", "kubernetes:ns")

    @pytest.mark.parametrize("answer, why", [
        (PermissionError(13, "Permission denied", "kubectl"), "cannot run kubectl"),
        (OSError(8, "Exec format error", "kubectl"), "cannot run kubectl"),
        ((1, '{"items": []}', "Error from server (Forbidden): nope"), "Forbidden"),
        ((0, "not json", ""), "not JSON"),
        ((0, '{"items": {}}', ""), "not a list of objects"),
    ], ids=["eacces", "enoexec", "forbidden", "not-json", "items-not-a-list"])
    def test_a_read_without_an_answer_is_kubectl_error(self, monkeypatch, answer, why):
        from _lib_kubectl import KubectlError
        self._kubectl(monkeypatch, answer)
        with pytest.raises(KubectlError, match=why) as exc:
            dd.compute_crd_manifest("ns")
        assert isinstance(exc.value, CallerError)   # rc 2 at run()'s exit
