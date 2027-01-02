#!/usr/bin/env python3
"""pytest style tests for baseline_discovery.py — pure logic functions.

Covers:
- extract_scalar(): Prometheus result parsing
- percentile(): linear interpolation
- compute_stats(): statistical summary
- suggest_threshold(): threshold recommendation logic
- query_prometheus(): error handling (mocked)
- main(): CLI dry-run mode + observation loop + CSV output
"""

import csv
import math
import os
import sys

import pytest

# Make baseline_discovery importable

import _lib_tenant_read  # noqa: E402
import baseline_discovery  # noqa: E402


def _as_reader(query, namespaces=(("db-a", "db-a"),)):
    """A ``(results, err)`` fake as the raising reader the tool calls
    (#3133): an error is a ``QueryError``, never a value. The one question
    asked before sampling, whose namespace is whose, is answered with the
    ``(namespace, tenant)`` pairs of *namespaces* and never reaches *query*."""
    from _lib_prometheus import QueryError

    def reader(prom_url, promql, **kw):
        if promql == baseline_discovery.TENANT_NAMESPACES_QUERY:
            return [{"metric": {"namespace": ns, "tenant": t}, "value": [0, "1"]}
                    for ns, t in namespaces]
        results, err = query(prom_url, promql)
        if err:
            raise QueryError(err)
        return results
    return reader


# ── extract_scalar ─────────────────────────────────────────────────


class TestExtractScalar:
    """extract_scalar() extracts first numeric value from Prometheus results."""

    def test_valid_result(self):
        """Normal Prometheus vector result returns float."""
        results = [{"metric": {}, "value": [1234567890, "42.5"]}]
        assert abs(baseline_discovery.extract_scalar(results) - 42.5) < 1e-5

    def test_empty_results(self):
        """Empty result list returns None."""
        assert baseline_discovery.extract_scalar([]) is None

    def test_none_results(self):
        """None input returns None."""
        assert baseline_discovery.extract_scalar(None) is None

    def test_nan_value(self):
        """NaN value returns None."""
        results = [{"metric": {}, "value": [0, "NaN"]}]
        assert baseline_discovery.extract_scalar(results) is None

    def test_inf_value(self):
        """Inf value returns None."""
        results = [{"metric": {}, "value": [0, "Inf"]}]
        assert baseline_discovery.extract_scalar(results) is None

    def test_non_numeric_value_never_gets_here(self):
        """#3133: an unreadable sample is refused by prometheus_instant (the
        whole answer); reaching extract_scalar it is a bug, not a None."""
        results = [{"metric": {}, "value": [0, "not-a-number"]}]
        with pytest.raises(ValueError):
            baseline_discovery.extract_scalar(results)

    def test_missing_value_key(self):
        """Result without 'value' key returns None."""
        results = [{"metric": {}}]
        assert baseline_discovery.extract_scalar(results) is None

    def test_zero_value(self):
        """Zero is a valid value, not None."""
        results = [{"metric": {}, "value": [0, "0"]}]
        assert baseline_discovery.extract_scalar(results) == 0.0


# ── percentile ─────────────────────────────────────────────────────


class TestPercentile:
    """percentile() computes percentile via linear interpolation."""

    @pytest.mark.parametrize("values,p,expected", [
        ([1, 2, 3, 4, 5], 50, 3.0),
        ([1, 2, 3, 4], 50, 2.5),
        ([10, 20, 30], 0, 10.0),
        ([10, 20, 30], 100, 30.0),
        ([42], 50, 42.0),
        ([42], 99, 42.0),
    ], ids=["p50-odd", "p50-even", "p0-min", "p100-max",
            "single-p50", "single-p99"])
    def test_percentile_values(self, values, p, expected):
        """各種百分位數正確計算。"""
        assert abs(baseline_discovery.percentile(values, p) - expected) < 1e-5

    def test_empty_list(self):
        """空清單回傳 None。"""
        assert baseline_discovery.percentile([], 50) is None

    def test_p95_interpolation(self):
        """p95 百元素序列正確內插。"""
        values = list(range(1, 101))  # 1..100
        result = baseline_discovery.percentile(values, 95)
        expected = 95 + 0.05 * (96 - 95)
        assert abs(result - expected) < 1e-5


# ── compute_stats ──────────────────────────────────────────────────


class TestComputeStats:
    """compute_stats() computes statistical summary from samples。"""

    def test_normal_samples(self):
        """10 valid samples produce correct stats。"""
        samples = [10, 20, 30, 40, 50, 60, 70, 80, 90, 100]
        stats = baseline_discovery.compute_stats(samples)
        assert stats["count"] == 10
        assert stats["min"] == 10
        assert stats["max"] == 100
        assert abs(stats["avg"] - 55.0) < 1e-5
        assert abs(stats["p50"] - 55.0) < 1e-5
        assert stats["p90"] is not None
        assert stats["p95"] is not None
        assert stats["p99"] is not None

    def test_with_none_values(self):
        """None values are filtered out before computation。"""
        samples = [10, None, 30, None, 50]
        stats = baseline_discovery.compute_stats(samples)
        assert stats["count"] == 3
        assert stats["min"] == 10
        assert stats["max"] == 50

    def test_all_none(self):
        """All None returns count=0 and None for all stats。"""
        stats = baseline_discovery.compute_stats([None, None, None])
        assert stats["count"] == 0
        assert stats["min"] is None
        assert stats["max"] is None
        assert stats["avg"] is None

    def test_empty_list(self):
        """Empty list returns count=0。"""
        stats = baseline_discovery.compute_stats([])
        assert stats["count"] == 0

    def test_single_sample(self):
        """Single valid sample: min == max == avg == all percentiles。"""
        stats = baseline_discovery.compute_stats([42])
        assert stats["count"] == 1
        assert stats["min"] == 42
        assert stats["max"] == 42
        assert abs(stats["avg"] - 42.0) < 1e-5
        assert abs(stats["p50"] - 42.0) < 1e-5


# ── suggest_threshold ──────────────────────────────────────────────


class TestSuggestThreshold:
    """suggest_threshold() recommends warning/critical thresholds。"""

    def test_sufficient_samples(self):
        """With >=10 samples, warning = p95*1.2, critical = p99*1.5。"""
        stats = {
            "count": 100, "min": 10, "max": 100, "avg": 50,
            "p50": 50, "p90": 80, "p95": 90, "p99": 95,
        }
        result = baseline_discovery.suggest_threshold(stats, "cpu")
        assert abs(result["warning"] - round(90 * 1.2, 2)) < 1e-5
        assert abs(result["critical"] - round(95 * 1.5, 2)) < 1e-5

    def test_insufficient_samples(self):
        """With <10 samples, returns None thresholds。"""
        stats = {"count": 5, "p95": 90, "p99": 95}
        result = baseline_discovery.suggest_threshold(stats, "cpu")
        assert result["warning"] is None
        assert result["critical"] is None
        assert "樣本不足" in result["note"]

    def test_no_metric_is_rounded_specially(self):
        """#3778：connections 改成佔 max_connections 的 %，不再是要取整的連線數；
        建議值公式對每個指標都一樣（有上界的指標根本不走這條，見 bounded）。"""
        stats = {
            "count": 100, "min": 10, "max": 100, "avg": 50,
            "p50": 50, "p90": 80, "p95": 83.3, "p99": 91.7,
        }
        assert (baseline_discovery.suggest_threshold(stats, "connections")
                == baseline_discovery.suggest_threshold(stats, "disk_io"))

    def test_a_small_rate_is_never_rounded_to_a_zero_threshold(self):
        """0 的門檻等於只要有一次就響。"""
        stats = {"count": 100, "min": 0, "max": 0.004, "avg": 0.001,
                 "p50": 0, "p90": 0.002, "p95": 0.003, "p99": 0.003}
        result = baseline_discovery.suggest_threshold(stats, "slow_queries")
        assert result["warning"] == 0.01

    def test_zero_p95_returns_none(self):
        """p95 == 0 means metric not active, warning should be None。"""
        stats = {
            "count": 100, "min": 0, "max": 0, "avg": 0,
            "p50": 0, "p90": 0, "p95": 0, "p99": 0,
        }
        result = baseline_discovery.suggest_threshold(stats, "cpu")
        assert result["warning"] is None

    def test_note_present(self):
        """Result always includes a note field。"""
        stats = {
            "count": 100, "min": 10, "max": 100, "avg": 50,
            "p50": 50, "p90": 80, "p95": 90, "p99": 95,
        }
        result = baseline_discovery.suggest_threshold(stats, "cpu")
        assert "note" in result
        assert len(result["note"]) > 0


# ── DEFAULT_METRICS ────────────────────────────────────────────────


class TestDefaultMetrics:
    """DEFAULT_METRICS structure and format-string safety。"""

    def test_all_metrics_have_required_keys(self):
        """Every metric must have query, unit, description。"""
        for key, info in baseline_discovery.DEFAULT_METRICS.items():
            assert "query" in info, f"{key} missing 'query'"
            assert "unit" in info, f"{key} missing 'unit'"
            assert "description" in info, f"{key} missing 'description'"

    def test_queries_have_tenant_placeholder(self):
        """Every query must have {tenant} placeholder。"""
        for key, info in baseline_discovery.DEFAULT_METRICS.items():
            # format should work without error
            try:
                formatted = info["query"].format(tenant="test-tenant")
            except KeyError as e:
                raise AssertionError(f"{key} query has unexpected placeholder: {e}")
            assert "test-tenant" in formatted, \
                f"{key} query doesn't embed tenant after format"

    def test_known_metric_keys(self):
        """Expected metric keys are present。"""
        expected = {"connections", "cpu", "slow_queries", "memory", "disk_io"}
        actual = set(baseline_discovery.DEFAULT_METRICS.keys())
        assert expected == actual


# ── main() CLI ────────────────────────────────────────────────────


class TestMainCLI:
    """main() CLI 整合測試。"""

    def test_dry_run(self, capsys, monkeypatch, cli_argv):
        """--dry-run 模式列出指標但不實際查詢。"""
        cli_argv('baseline_discovery', '--tenant', 'db-a', '--dry-run')
        baseline_discovery.main()
        out = capsys.readouterr().out
        assert "Dry Run" in out
        assert "db-a" in out
        assert "connections" in out

    def test_dry_run_with_specific_metrics(self, capsys, monkeypatch, cli_argv):
        """--dry-run + --metrics 只顯示指定指標。"""
        cli_argv('baseline_discovery', '--tenant', 'db-a', '--metrics', 'cpu,memory', '--dry-run')
        baseline_discovery.main()
        out = capsys.readouterr().out
        assert "cpu" in out
        assert "memory" in out

    def test_unknown_metric_warning(self, capsys, monkeypatch, cli_argv):
        """未知指標顯示警告到 stderr。"""
        cli_argv('baseline_discovery', '--tenant', 'db-a', '--metrics', 'cpu,nonexistent', '--dry-run')
        baseline_discovery.main()
        err = capsys.readouterr().err
        assert "未知指標" in err
        assert "nonexistent" in err

    def test_all_unknown_metrics_exits(self, capsys, monkeypatch, cli_argv):
        """全部指標未知時 exit 2 (caller error: no usable input, #452)。"""
        cli_argv('baseline_discovery', '--tenant', 'db-a', '--metrics', 'bogus1,bogus2', '--dry-run')
        with pytest.raises(SystemExit) as exc_info:
            baseline_discovery.main()
        assert exc_info.value.code == 2  # EXIT_CALLER_ERROR (#452: no valid metrics)


# ── main() Observation Loop (v2.1.0 coverage boost) ──────────────


class TestMainObservationLoop:
    """main() 觀測迴圈（需 mock time.sleep + query_prometheus）。"""

    def _mock_query(self, value=42.0):
        """建立一個回傳固定值的 mock query 函式。"""
        def _query(prometheus_url, expr):
            results = [{"metric": {}, "value": [0, str(value)]}]
            return results, None
        return _query

    def _mock_query_with_errors(self):
        """每隔一次回傳 error 的 mock。"""
        self._call_count = 0
        def _query(prometheus_url, expr):
            self._call_count += 1
            if self._call_count % 2 == 0:
                return None, "connection refused"
            return [{"metric": {}, "value": [0, "50.0"]}], None
        return _query

    def test_observation_basic(self, capsys, monkeypatch, tmp_path, cli_argv):
        """基本觀測迴圈：3 個採樣、1 個指標、產出 CSV。"""
        cli_argv("baseline_discovery", "--tenant", "db-a", "--prometheus", "http://mock:9090", "--duration", "6", "--interval", "2", "--metrics", "cpu", "-o", str(tmp_path / "out"))
        monkeypatch.setattr(baseline_discovery, "query_prometheus",
                            _as_reader(self._mock_query(75.0)))
        monkeypatch.setattr(baseline_discovery.time, "sleep", lambda s: None)

        baseline_discovery.main()

        out = capsys.readouterr().out
        assert "觀測完成" in out
        assert "cpu" in out

        # Check CSV files were created
        ts_csv = tmp_path / "out" / "baseline-db-a-timeseries.csv"
        summary_csv = tmp_path / "out" / "baseline-db-a-summary.csv"
        assert ts_csv.exists()
        assert summary_csv.exists()

    def test_observation_creates_output_dir(self, monkeypatch, tmp_path, cli_argv):
        """觀測自動建立輸出目錄。"""
        out_dir = tmp_path / "new" / "nested" / "dir"
        cli_argv("baseline_discovery", "--tenant", "db-a", "--prometheus", "http://mock:9090", "--duration", "2", "--interval", "2", "--metrics", "cpu", "-o", str(out_dir))
        monkeypatch.setattr(baseline_discovery, "query_prometheus",
                            _as_reader(self._mock_query(50.0)))
        monkeypatch.setattr(baseline_discovery.time, "sleep", lambda s: None)

        baseline_discovery.main()
        assert out_dir.exists()

    def test_observation_with_query_errors(self, capsys, monkeypatch, tmp_path, cli_argv):
        """#3133：查詢失敗的點記 None、迴圈不中斷、CSV 照寫；但那些點沒量到，
        報告是 partial，rc 2（以前 rc 0）。"""
        out_dir = tmp_path / "out"
        cli_argv("baseline_discovery", "--tenant", "db-a", "--prometheus", "http://mock:9090", "--duration", "6", "--interval", "2", "--metrics", "cpu", "-o", str(out_dir))
        monkeypatch.setattr(baseline_discovery, "query_prometheus",
                            _as_reader(self._mock_query_with_errors()))
        monkeypatch.setattr(baseline_discovery.time, "sleep", lambda s: None)

        with pytest.raises(SystemExit) as exc:
            baseline_discovery.main()
        assert exc.value.code == 2
        out, err = capsys.readouterr()
        assert "觀測完成" in out
        assert "ERROR: Prometheus query failed for 1 sample(s)" in err, err
        assert "connection refused" in err
        assert (out_dir / "baseline-db-a-timeseries.csv").exists()

    @pytest.mark.parametrize("metric", ["slow_queries", "cpu", "connections"],
                             ids=["unbounded", "bounded", "bounded-connections"])
    def test_a_point_not_measured_is_named_not_too_few_samples(
            self, capsys, monkeypatch, tmp_path, cli_argv, metric):
        """#3133：沒量成的指標在 stdout 與摘要 CSV 都寫成查詢失敗，
        不寫「樣本不足」，cpu 也不把原因推給沒設 limit。"""
        import csv
        out_dir = tmp_path / "out"
        cli_argv("baseline_discovery", "--tenant", "db-a", "--prometheus", "http://mock:9090", "--duration", "6", "--interval", "2", "--metrics", metric, "-o", str(out_dir))
        monkeypatch.setattr(baseline_discovery, "query_prometheus",
                            _as_reader(lambda url, q: (None, "connection refused")))
        monkeypatch.setattr(baseline_discovery.time, "sleep", lambda s: None)

        with pytest.raises(SystemExit) as exc:
            baseline_discovery.main()
        assert exc.value.code == 2
        out = capsys.readouterr().out
        with open(out_dir / "baseline-db-a-summary.csv", encoding="utf-8-sig") as fh:
            note = list(csv.DictReader(fh))[0]["note"]
        assert note == "查詢失敗 3/3 次，本列不完整", note
        assert "查詢失敗 3/3 次" in out
        for wrong in ("樣本不足", "無有效資料", baseline_discovery.NO_LIMIT_NOTE,
                      baseline_discovery.DEFAULT_METRICS["connections"]["no_data_note"]):
            assert wrong not in out

    def test_observation_sleep_called(self, monkeypatch, tmp_path, cli_argv):
        """sleep 應被呼叫 (total_samples - 1) 次。"""
        sleep_calls = []
        cli_argv("baseline_discovery", "--tenant", "db-a", "--prometheus", "http://mock:9090", "--duration", "6", "--interval", "2", "--metrics", "cpu", "-o", str(tmp_path / "out"))
        monkeypatch.setattr(baseline_discovery, "query_prometheus",
                            _as_reader(self._mock_query(50.0)))
        monkeypatch.setattr(baseline_discovery.time, "sleep",
                            lambda s: sleep_calls.append(s))

        baseline_discovery.main()
        # 3 samples total, sleep called N-1 = 2 times
        assert len(sleep_calls) == 2
        assert all(s == 2 for s in sleep_calls)

    @pytest.mark.parametrize("extra", [[], ["--dry-run"]], ids=["run", "dry-run"])
    def test_duration_below_interval_exits_2(self, capsys, monkeypatch, tmp_path,
                                             cli_argv, extra):
        """--duration < --interval 一次都採不到 → rc 2，不查詢、不寫檔（#3001）。"""
        queried = []

        def _query(prometheus_url, expr):
            queried.append(expr)
            return [{"metric": {}, "value": [0, "50.0"]}], None
        out_dir = tmp_path / "out"
        cli_argv("baseline_discovery", "--tenant", "db-a", "--prometheus", "http://mock:9090", "--duration", "10", "--interval", "15", "--metrics", "cpu", "-o", str(out_dir), *extra)
        monkeypatch.setattr(baseline_discovery, "query_prometheus", _as_reader(_query))
        monkeypatch.setattr(baseline_discovery.time, "sleep", lambda s: None)

        with pytest.raises(SystemExit) as exc_info:
            baseline_discovery.main()
        assert exc_info.value.code == 2
        assert "--duration (10s)" in capsys.readouterr().err
        assert queried == []
        assert not out_dir.exists()

    def test_duration_equal_interval_samples_once(self, monkeypatch, tmp_path, cli_argv):
        """邊界：--duration == --interval 採樣一次，照常執行（#3001）。"""
        queried = []

        def _query(prometheus_url, expr):
            queried.append(expr)
            return [{"metric": {}, "value": [0, "50.0"]}], None
        cli_argv("baseline_discovery", "--tenant", "db-a", "--prometheus", "http://mock:9090", "--duration", "15", "--interval", "15", "--metrics", "cpu", "-o", str(tmp_path / "out"))
        monkeypatch.setattr(baseline_discovery, "query_prometheus", _as_reader(_query))
        monkeypatch.setattr(baseline_discovery.time, "sleep", lambda s: None)

        baseline_discovery.main()
        assert len(queried) == 1

    @pytest.mark.parametrize("rows, want", [
        ([("db-a", "db-a")], 'namespace="db-a"'),
        ([("shop-prod", "db-a"), ("pay", "pay")], 'namespace="shop-prod"'),
        ([("web", "db-a"), ("shop-prod", "db-a")], 'namespace=~"shop-prod|web"'),
        ([("pay", "pay")], 'namespace="db-a"'),
        ([], 'namespace="db-a"'),
    ], ids=["same name", "declared", "several", "not in the set", "no exporter"])
    def test_container_queries_read_the_tenants_namespaces(
            self, capsys, monkeypatch, tmp_path, cli_argv, rows, want):
        queried = self._run_with_namespaces(monkeypatch, tmp_path, cli_argv, rows, "cpu,connections")
        cpu, connections = queried
        assert cpu.count(want) == 3 and cpu.count("namespace=") == 3
        assert connections.count('job="tenant-exporters", tenant="db-a"') == 2
        assert connections.count(f'tenant="", {want}') == 2
        assert ("假設與租戶 ID 同名" in capsys.readouterr().err) is ("db-a" not in dict(rows).values())

    def test_another_tenants_namespace_is_not_measured(
            self, capsys, monkeypatch, tmp_path, cli_argv):
        """與租戶同名的 namespace 宣告給別人：不能把別人的負載當成這個租戶的。"""
        queried = self._run_with_namespaces(
            monkeypatch, tmp_path, cli_argv, [("db-a", "pay")], "cpu,connections")
        (connections,) = queried   # 容器指標不觀測；exporter 指標只剩平台 job 抓的那一半
        assert connections.count('job="tenant-exporters", tenant="db-a"') == 2
        assert connections.count('tenant="", namespace=~".^"') == 2
        assert "屬於租戶 pay" in capsys.readouterr().err
        with pytest.raises(SystemExit) as exc:
            self._run_with_namespaces(monkeypatch, tmp_path, cli_argv, [("db-a", "pay")], "cpu")
        assert exc.value.code == 2

    def _run_with_namespaces(self, monkeypatch, tmp_path, cli_argv, rows, metrics):
        queried = []

        def _query(prometheus_url, expr):
            queried.append(expr)
            return [{"metric": {}, "value": [0, "50.0"]}], None
        cli_argv("baseline_discovery", "--tenant", "db-a", "--prometheus", "http://mock:9090",
                 "--duration", "15", "--interval", "15", "--metrics", metrics,
                 "-o", str(tmp_path / "out"))
        monkeypatch.setattr(baseline_discovery, "query_prometheus", _as_reader(_query, rows))
        monkeypatch.setattr(baseline_discovery.time, "sleep", lambda s: None)
        baseline_discovery.main()
        return queried

    def test_a_failed_namespace_query_ends_partial(self, capsys, monkeypatch, tmp_path, cli_argv):
        """問不到租戶的 namespace 就照同名量，但這次執行算不完整（#3133）。"""
        def _query(_url, expr):
            if expr == baseline_discovery.TENANT_NAMESPACES_QUERY:
                raise baseline_discovery.QueryError("connection refused")
            return [{"metric": {}, "value": [0, "50.0"]}]
        cli_argv("baseline_discovery", "--tenant", "db-a", "--prometheus", "http://mock:9090",
                 "--duration", "15", "--interval", "15", "--metrics", "cpu",
                 "-o", str(tmp_path / "out"))
        monkeypatch.setattr(baseline_discovery, "query_prometheus", _query)
        monkeypatch.setattr(baseline_discovery.time, "sleep", lambda s: None)
        with pytest.raises(SystemExit) as exc:
            baseline_discovery.main()
        assert exc.value.code == 2
        assert "namespace 失敗" in capsys.readouterr().err


# ── CSV Output Tests (v2.1.0) ────────────────────────────────────


class TestCSVOutput:
    """CSV 檔案輸出測試。"""

    def _run_observation(self, monkeypatch, tmp_path, value=42.0, samples=4):
        """共用的觀測執行 helper.

        Uses raw `monkeypatch.setattr(sys, "argv", ...)` rather than the
        `cli_argv` fixture: helper methods can't receive fixtures directly,
        and threading `cli_argv` through every caller's signature is not
        worth the indirection here.
        """
        out_dir = tmp_path / "csv_out"
        interval = 2
        duration = samples * interval
        monkeypatch.setattr(sys, "argv", [
            "baseline_discovery", "--tenant", "test-t",
            "--prometheus", "http://mock:9090",
            "--duration", str(duration), "--interval", str(interval),
            "--metrics", "cpu,memory", "-o", str(out_dir),
        ])

        def mock_query(prometheus_url, expr):
            return [{"metric": {}, "value": [0, str(value)]}], None

        monkeypatch.setattr(baseline_discovery, "query_prometheus", _as_reader(mock_query))
        monkeypatch.setattr(baseline_discovery.time, "sleep", lambda s: None)

        baseline_discovery.main()
        return out_dir

    def test_timeseries_csv_structure(self, monkeypatch, tmp_path):
        """時間序列 CSV 結構正確：header + N rows。"""
        out_dir = self._run_observation(monkeypatch, tmp_path,
                                         value=60.0, samples=4)
        ts_csv = out_dir / "baseline-test-t-timeseries.csv"
        with open(ts_csv, encoding="utf-8-sig") as f:
            reader = csv.reader(f)
            rows = list(reader)
        # Header + 4 data rows
        assert len(rows) == 5
        assert rows[0][0] == "timestamp"
        assert "cpu" in rows[0]
        assert "memory" in rows[0]

    def test_summary_csv_structure(self, monkeypatch, tmp_path):
        """統計摘要 CSV 結構正確。"""
        out_dir = self._run_observation(monkeypatch, tmp_path,
                                         value=60.0, samples=12)
        summary_csv = out_dir / "baseline-test-t-summary.csv"
        with open(summary_csv, encoding="utf-8-sig") as f:
            reader = csv.reader(f)
            rows = list(reader)
        # Header + 2 metrics
        assert len(rows) == 3
        assert rows[0][0] == "metric"
        assert "suggested_warning" in rows[0]
        assert "suggested_critical" in rows[0]

    @pytest.mark.skipif(
        sys.platform == "win32",
        reason="Windows file ACL semantics don't honor Unix mode bits "
               "(0o600 → 0o666 on NTFS). The production chmod is a no-op "
               "on Windows; this test pins Unix-specific semantics.",
    )
    def test_csv_file_permissions(self, monkeypatch, tmp_path):
        """CSV 檔案權限為 0o600。"""
        out_dir = self._run_observation(monkeypatch, tmp_path, value=50.0)
        csvs = [name for name in os.listdir(out_dir) if name.endswith(".csv")]
        assert csvs, f"no CSV written to {out_dir}: the mode check checked nothing"
        for name in csvs:
            mode = oct(os.stat(out_dir / name).st_mode)[-3:]
            assert mode == "600", f"{name} has mode {mode}, expected 600"

    def test_csv_data_values(self, monkeypatch, tmp_path):
        """CSV 數據值正確反映查詢結果。"""
        out_dir = self._run_observation(monkeypatch, tmp_path,
                                         value=42.5, samples=3)
        ts_csv = out_dir / "baseline-test-t-timeseries.csv"
        with open(ts_csv, encoding="utf-8-sig") as f:
            reader = csv.reader(f)
            rows = list(reader)
        # Data rows should have value 42.5 for each metric
        for row in rows[1:]:
            assert row[1] == "42.5"  # cpu column
            assert row[2] == "42.5"  # memory column


# ── Report Output Tests (v2.1.0) ────────────────────────────────


class TestReportOutput:
    """觀測報告輸出測試。"""

    def test_report_contains_stats(self, capsys, monkeypatch, tmp_path, cli_argv):
        """觀測報告包含統計數據。"""
        cli_argv("baseline_discovery", "--tenant", "db-a", "--prometheus", "http://mock:9090", "--duration", "24", "--interval", "2", "--metrics", "cpu", "-o", str(tmp_path / "out"))

        def mock_query(prometheus_url, expr):
            return [{"metric": {}, "value": [0, "65.0"]}], None

        monkeypatch.setattr(baseline_discovery, "query_prometheus", _as_reader(mock_query))
        monkeypatch.setattr(baseline_discovery.time, "sleep", lambda s: None)

        baseline_discovery.main()
        out = capsys.readouterr().out

        assert "Baseline Discovery Report" in out
        assert "Range:" in out
        assert "Average:" in out
        assert "Percentiles:" in out
        assert "建議" in out

    def test_report_no_valid_data(self, capsys, monkeypatch, tmp_path, cli_argv):
        """所有查詢都返回 error 時的報告。"""
        cli_argv("baseline_discovery", "--tenant", "db-a", "--prometheus", "http://mock:9090", "--duration", "4", "--interval", "2", "--metrics", "cpu", "-o", str(tmp_path / "out"))

        def mock_query(prometheus_url, expr):
            return None, "connection refused"

        monkeypatch.setattr(baseline_discovery, "query_prometheus", _as_reader(mock_query))
        monkeypatch.setattr(baseline_discovery.time, "sleep", lambda s: None)

        # #3133: not measured is rc 2 (was 0), the report still printed
        with pytest.raises(SystemExit) as exc:
            baseline_discovery.main()
        assert exc.value.code == 2
        out, err = capsys.readouterr()
        assert "查詢失敗 2/2 次，本列不完整" in out
        assert "無有效資料" not in out
        assert "ERROR: Prometheus query failed for 2 sample(s)" in err, err

    def test_report_answered_but_empty_is_no_valid_data(self, capsys, monkeypatch,
                                                         tmp_path, cli_argv):
        """有回答但沒有樣本才是「無有效資料」，rc 0（#3133 對照組）。"""
        cli_argv("baseline_discovery", "--tenant", "db-a", "--prometheus", "http://mock:9090", "--duration", "4", "--interval", "2", "--metrics", "cpu", "-o", str(tmp_path / "out"))
        monkeypatch.setattr(baseline_discovery, "query_prometheus",
                            _as_reader(lambda url, q: ([], None)))
        monkeypatch.setattr(baseline_discovery.time, "sleep", lambda s: None)

        baseline_discovery.main()
        out = capsys.readouterr().out
        assert "無有效資料" in out
        assert "查詢失敗" not in out

    @pytest.mark.parametrize("metric", ["slow_queries", "cpu", "connections"],
                             ids=["unbounded", "bounded", "bounded-connections"])
    @pytest.mark.parametrize("spelled", ["NaN", "+Inf", "-Inf"])
    def test_report_non_finite_only_is_named_not_no_data(
            self, capsys, monkeypatch, tmp_path, cli_argv, metric, spelled):
        """#4618：序列有回應、值全是 NaN／±Inf，不寫成「無有效資料」，
        bounded 指標也不把原因推給沒設 limit；stdout 與摘要 CSV 都點名，rc 0。"""
        import csv
        out_dir = tmp_path / "out"
        cli_argv("baseline_discovery", "--tenant", "db-a", "--prometheus", "http://mock:9090", "--duration", "6", "--interval", "2", "--metrics", metric, "-o", str(out_dir))
        monkeypatch.setattr(baseline_discovery, "query_prometheus", _as_reader(
            lambda url, q: ([{"metric": {}, "value": [0, spelled]}], None)))
        monkeypatch.setattr(baseline_discovery.time, "sleep", lambda s: None)

        baseline_discovery.main()
        out = capsys.readouterr().out
        with open(out_dir / "baseline-db-a-summary.csv", encoding="utf-8-sig") as fh:
            note = list(csv.DictReader(fh))[0]["note"]
        named = "3/3 個採樣點的值是 NaN／±Inf（序列有回應、但值不是數字），未計入統計"
        assert note == named, note
        assert named in out
        for wrong in ("無有效資料", baseline_discovery.NO_LIMIT_NOTE,
                      baseline_discovery.DEFAULT_METRICS["connections"]["no_data_note"]):
            assert wrong not in out

    @pytest.mark.parametrize("first", [("NaN", None), (None, "connection refused")],
                             ids=["non-finite", "failed"])
    def test_points_with_no_row_are_still_named_beside_a_caveat(
            self, capsys, monkeypatch, tmp_path, cli_argv, first):
        """審查 #4618：一點非有限（或查詢失敗）、其餘兩點沒有序列——那兩點的
        「無有效資料」與 bounded 指標「沒設 limit」的說明不能被前者的說明蓋掉。"""
        import csv
        out_dir = tmp_path / "out"
        cli_argv("baseline_discovery", "--tenant", "db-a", "--prometheus", "http://mock:9090", "--duration", "6", "--interval", "2", "--metrics", "cpu", "-o", str(out_dir))
        value, error = first
        answers = iter([(None, error) if error else ([{"metric": {}, "value": [0, value]}], None),
                        ([], None), ([], None)])
        monkeypatch.setattr(baseline_discovery, "query_prometheus",
                            _as_reader(lambda url, q: next(answers)))
        monkeypatch.setattr(baseline_discovery.time, "sleep", lambda s: None)

        if error:
            with pytest.raises(SystemExit):
                baseline_discovery.main()
        else:
            baseline_discovery.main()
        out = capsys.readouterr().out
        with open(out_dir / "baseline-db-a-summary.csv", encoding="utf-8-sig") as fh:
            note = list(csv.DictReader(fh))[0]["note"]
        caveat = "查詢失敗 1/3 次" if error else "1/3 個採樣點的值是 NaN／±Inf"
        assert caveat in out and note.startswith(caveat), note
        assert "無有效資料" in out and baseline_discovery.NO_LIMIT_NOTE in out
        assert note.endswith(baseline_discovery.NO_LIMIT_NOTE), note

    def test_report_some_non_finite_points_are_counted_apart(
            self, capsys, monkeypatch, tmp_path, cli_argv):
        """#4618：部分點非有限時照常統計有限值，另註明幾點被排除。"""
        import csv
        out_dir = tmp_path / "out"
        cli_argv("baseline_discovery", "--tenant", "db-a", "--prometheus", "http://mock:9090", "--duration", "24", "--interval", "2", "--metrics", "slow_queries", "-o", str(out_dir))
        values = iter(["NaN", "NaN"] + ["5.0"] * 10)
        monkeypatch.setattr(baseline_discovery, "query_prometheus", _as_reader(
            lambda url, q: ([{"metric": {}, "value": [0, next(values)]}], None)))
        monkeypatch.setattr(baseline_discovery.time, "sleep", lambda s: None)

        baseline_discovery.main()
        out = capsys.readouterr().out
        with open(out_dir / "baseline-db-a-summary.csv", encoding="utf-8-sig") as fh:
            row = list(csv.DictReader(fh))[0]
        assert row["samples"] == "10", row
        assert row["note"].startswith("2/12 個採樣點的值是 NaN／±Inf"), row["note"]
        assert "Samples: 10" in out

    def test_report_patch_suggestions(self, capsys, monkeypatch, tmp_path, cli_argv):
        """報告包含 patch 建議指令。

        內建的指標不是有上界的百分比，就是只有 warning 的 slow_queries；這裡塞一個
        沒有上界、critical 也有 key 的指標，走印兩行的那條路。
        """
        monkeypatch.setitem(baseline_discovery.DEFAULT_METRICS, "unbounded_probe", {
            "query": 'probe{{tenant="{tenant}"}}', "unit": "count",
            "description": "unbounded probe", "config_key": "mysql_replication_lag"})
        cli_argv("baseline_discovery", "--tenant", "db-a", "--prometheus", "http://mock:9090", "--duration", "24", "--interval", "2", "--metrics", "unbounded_probe", "-o", str(tmp_path / "out"))

        def mock_query(prometheus_url, expr):
            return [{"metric": {}, "value": [0, "70.0"]}], None

        monkeypatch.setattr(baseline_discovery, "query_prometheus", _as_reader(mock_query))
        monkeypatch.setattr(baseline_discovery.time, "sleep", lambda s: None)

        baseline_discovery.main()
        out = capsys.readouterr().out
        # #1447: this asserted `patch_config.py`, i.e. the suggestion named
        # `scripts/tools/patch_config.py` — a path that exists in neither the
        # reader's repository nor (since the tools moved under `ops/`) this
        # one. The subcommand form is what the reader actually has.
        assert "da-tools patch-config" in out
        assert "patch_config.py" not in out, (
            "the repo-relative form is unreachable for this output's reader")


# ── 建議的 key 必須有 rule pack 讀它，單位也要對（issue 1196）──────
#
# 先前把每個觀測指標硬拼成 `mysql_<名稱>`：mysql_memory／mysql_disk_io／
# mysql_slow_queries 沒有任何 rule pack 讀；mysql_cpu 是 mysql_threads_running
# 的舊名（已退役），等於把容器 CPU% 寫成 threads_running 的閾值。
# 而 rule pack 的 container_cpu／container_memory 是「佔 limit 的 %」，
# 查詢的單位必須跟著一致（先前 cpu 是單核 %、memory 是 MiB）。

import re as _re  # noqa: E402
from pathlib import Path as _Path  # noqa: E402

import yaml  # noqa: E402

import _threshold_alerts  # noqa: E402

_REPO = _Path(__file__).resolve().parents[2]


def test_every_suggested_key_has_a_rule_pack_reader():
    keyed = {k: v["config_key"] for k, v in baseline_discovery.DEFAULT_METRICS.items()
             if v.get("config_key")}
    assert keyed == {"connections": "mysql_connection_usage_percent", "cpu": "container_cpu",
                     "memory": "container_memory",
                     "slow_queries": "mysql_slow_queries_rate"}
    for metric, key in keyed.items():
        assert _threshold_alerts.alerts_for_key(key), (metric, key)


def test_a_measurement_without_a_key_says_why():
    for metric, info in baseline_discovery.DEFAULT_METRICS.items():
        if not info.get("config_key"):
            assert len(info.get("no_key_reason", "")) > 20, metric


def _rule_ratio(record):
    text = (_REPO / "rule-packs" / "rule-pack-kubernetes.yaml").read_text(encoding="utf-8")
    body = text.split(f"- record: {record}", 1)[1]
    # 分子內有一層 rate(...)，分母沒有巢狀括號。
    # da_cluster 在分子分母的分組裡（ADR-401）：同名的 Pod 在兩個叢集各算各的。
    # 規則以 `and on(namespace) tenant:namespace_declared:info` 把分子限定在 conf.d
    # 宣告的租戶（#4990）；baseline 只量一個租戶，同一件事寫成兩個 selector 上的
    # namespace="{tenant}"（租戶就是它的 namespace，ADR-402）。
    m = _re.search(r"(sum by\(namespace, pod, container, da_cluster\) \(\s*(?:[^()]|\([^()]*\))*?\))"
                   r"\s*and on\(namespace\) tenant:namespace_declared:info\s*\)"
                   r'\s*/\s*sum by\(namespace, pod, container, da_cluster\) \(\s*'
                   r'namespace_pod:container_resource_limit:max\{resource="(\w+)"\}\s*\)', body)
    assert m, record
    num = m.group(1).replace('{container!=""', '{namespace="{tenant}", container!=""', 1)
    # 分母是上限的 recording rule；baseline 只取一種資源，所以分組裡不留 resource。
    limit = _re.search(r"(max by\([^()]*\) \()\s*\((.*?)\)\s*and on\(namespace\) "
                       r"tenant:namespace_declared:info\s*(\) > 0)\n",
                       text.split("- record: namespace_pod:container_resource_limit:max", 1)[1], _re.S)
    assert limit
    den = "(" + "".join(limit.groups()).replace(" resource,", "") + ")"
    den = den.replace('{resource=~"cpu|memory"}',
                      f'{{resource="{m.group(2)}", namespace="{{tenant}}"}}')
    return " ".join(f"{num} / {den}".split())


@pytest.mark.parametrize("metric,record", [
    ("cpu", "tenant:container_cpu_percent:by_container"),
    ("memory", "tenant:container_memory_percent:by_container"),
])
def test_percent_query_is_the_rule_packs_own_ratio(metric, record):
    """baseline 查原始指標（#719 的 Day 0 邊界），但分子分母與告警比的量逐字相同。"""
    # 空白不算差異（PromQL 不在意），其餘逐字比對。
    query = "".join(baseline_discovery.DEFAULT_METRICS[metric]["query"].split())
    query = query.replace("{{", "{").replace("}}", "}")
    assert "".join(_rule_ratio(record).split()) in query
    assert baseline_discovery.DEFAULT_METRICS[metric]["unit"] == "% of limit"


def _as_the_rule_reads(query):
    """*query*（樣板）換回規則包的讀法：規則包認所有租戶，baseline 只認一個，
    所以要自己先排除平台 job 已經讀到的 namespace（_lib_tenant_read.unshadowed）。"""
    query = query.replace("{{", "{").replace("}}", "}")
    for metric in set(_re.findall(r"mysql_global_\w+", query)):
        for wrap in (str, lambda s: f"rate({s}[5m])"):
            mine = f'{metric}{{tenant="", namespace="{{tenant}}"}}'
            query = query.replace(
                f"or {_lib_tenant_read.unshadowed(mine, metric, wrap)}",
                f'or on(namespace, da_cluster, instance) {wrap(_lib_tenant_read.unnamed_selector(metric))} '
                f"{_lib_tenant_read.NAMESPACE_JOIN}")
    return query.replace(', tenant="{tenant}"', ', tenant!=""')


def test_connections_query_is_the_rule_packs_own_ratio():
    """#3778：connections 查的是 tenant:mysql_connection_usage:percent 的逐 instance
    比值原文，只在兩個指標上加租戶篩選；外層同樣取最滿的 instance。"""
    text = (_REPO / "rule-packs" / "rule-pack-mariadb.yaml").read_text(encoding="utf-8")
    body = text.split("- record: tenant:mysql_connection_usage:percent", 1)[1]
    m = _re.search(r"max by\(tenant, da_cluster\) \((.*?)\n\s*\)\s*\n\s*(?:#|- )", body, _re.S)
    assert m, body[:300]
    rule = "".join(m.group(1).split())
    query = "".join(_as_the_rule_reads(baseline_discovery.DEFAULT_METRICS["connections"]["query"]).split())
    assert query == f"max({rule})", (query, rule)
    assert baseline_discovery.DEFAULT_METRICS["connections"]["unit"] == "% of max_connections"


def _run_report(monkeypatch, tmp_path, cli_argv, capsys, values):
    """values: metric -> 固定的觀測值（查詢依 DEFAULT_METRICS 的 query 對回 metric）。"""
    cli_argv("baseline_discovery", "--tenant", "db-a", "--prometheus", "http://mock:9090",
             "--duration", "24", "--interval", "2", "-o", str(tmp_path / "out"))
    by_query = {info["query"].format(tenant="db-a"): values.get(m)
                for m, info in baseline_discovery.DEFAULT_METRICS.items()}

    def fake(url, expr):
        v = by_query.get(expr)
        return ([], None) if v is None else ([{"metric": {}, "value": [0, str(v)]}], None)
    monkeypatch.setattr(baseline_discovery, "query_prometheus", _as_reader(fake))
    monkeypatch.setattr(baseline_discovery.time, "sleep", lambda s: None)
    baseline_discovery.main()
    return capsys.readouterr().out


def test_report_prints_only_keys_a_rule_pack_reads(capsys, monkeypatch, tmp_path, cli_argv):
    out = _run_report(monkeypatch, tmp_path, cli_argv, capsys,
                      {"connections": 50, "cpu": 50, "memory": 50,
                       "slow_queries": 1, "disk_io": 100})
    keys = set(_re.findall(r"da-tools patch-config db-a (\S+) ", out))
    # 有上界的百分比（#1196、#3778）只對照平台預設，不給門檻；慢查詢只有 warning
    assert keys == {"mysql_slow_queries_rate"}, keys
    assert "mysql_connection_usage_percent 平台預設" in out
    for gone in ("mysql_cpu", "mysql_memory", "mysql_disk_io", "mysql_slow_queries"):
        assert not _re.search(rf"{gone}\b", out), gone
    assert "# slow_queries:" in out and "# disk_io:" in out
    assert out.count("沒有租戶閾值 key，僅供參考") == 1


# ── 佔 limit 的 %：對照平台預設，不乘係數（issue 1196，owner 裁決）──
#
# 有上界的百分比，門檻由「多接近上限才危險」決定，是平台層的固定值
# （kubernetes-mixin、Datadog 的做法；scaffold 預設 container_cpu 80／
# container_memory 85）。舊公式 p95×1.2／p99×1.5 在 p99 ≥ 66.7 時就給出
# >100 的門檻，永遠不會響。基準線改用來判斷「預設對這個租戶是否太緊」。

def test_platform_default_comes_from_scaffold():
    import scaffold_tenant
    for key in ("container_cpu", "container_memory"):
        assert (baseline_discovery.platform_default(key)
                == scaffold_tenant.RULE_PACKS["kubernetes"]["thresholds"][key]["value"])


def test_a_key_without_a_platform_value_has_no_platform_default():
    """#4195: an `arming: operator` key carries a REFERENCE value in RULE_PACKS
    but no platform value (built in as off, #4163), so it has no platform
    default to compare against; an unknown key has none either."""
    from _rule_packs_generated import BUILTIN_DEFAULT_KEYS
    import scaffold_tenant
    operator = next(k for k in scaffold_tenant.RULE_PACKS["redis"]["thresholds"]
                    if k not in BUILTIN_DEFAULT_KEYS)
    assert baseline_discovery.platform_default(operator) is None
    assert baseline_discovery.platform_default("no_such_key") is None


@pytest.mark.parametrize("observed", [40, 70, 92])
def test_percent_of_limit_never_prints_a_threshold(capsys, monkeypatch, tmp_path, cli_argv,
                                                   observed):
    out = _run_report(monkeypatch, tmp_path, cli_argv, capsys,
                      {"cpu": observed, "memory": observed})
    assert "patch-config db-a container_" not in out
    for num in _re.findall(r"建議 warning: ([\d.]+)", out):
        assert float(num) < 100, out


def test_below_default_says_the_default_fits(capsys, monkeypatch, tmp_path, cli_argv):
    out = _run_report(monkeypatch, tmp_path, cli_argv, capsys, {"memory": 50})
    default = baseline_discovery.platform_default("container_memory")
    assert f"container_memory 平台預設 {default}%" in out and "不需覆寫" in out


def test_at_default_says_raise_the_limit(capsys, monkeypatch, tmp_path, cli_argv):
    default = baseline_discovery.platform_default("container_memory")
    out = _run_report(monkeypatch, tmp_path, cli_argv, capsys, {"memory": default + 5})
    assert "調高 limit" in out
    factor = (default + 5) / (default * 0.9)
    assert f"{factor:.2f}" in out


def test_connections_compare_against_the_default_not_a_multiplier(capsys, monkeypatch,
                                                                   tmp_path, cli_argv):
    """#3778：連線使用率是佔 max_connections 的 %，與 cpu／memory 同一類——
    頂到預設時建議放大 max_connections，不印 patch-config 門檻。"""
    default = baseline_discovery.platform_default("mysql_connection_usage_percent")
    assert default == 80
    out = _run_report(monkeypatch, tmp_path, cli_argv, capsys, {"connections": default + 5})
    assert "patch-config db-a mysql_connection_usage_percent" not in out
    assert "調高 max_connections" in out
    assert "調高 limit" not in out
    factor = (default + 5) / (default * 0.9)
    assert f"{factor:.2f}" in out


def test_no_connection_data_explains_the_two_collectors(capsys, monkeypatch, tmp_path, cli_argv):
    out = _run_report(monkeypatch, tmp_path, cli_argv, capsys, {"cpu": 10})
    assert out.count("global_status 與 global_variables") == 1
    assert "沒有設 limit" in out


def test_no_percent_data_explains_limits(capsys, monkeypatch, tmp_path, cli_argv):
    out = _run_report(monkeypatch, tmp_path, cli_argv, capsys, {"connections": 10})
    assert out.count("沒有設 limit") == 2


def test_unreadable_default_says_so_instead_of_judging(monkeypatch):
    """讀不到平台預設時不下判定：沒有對照值就不能說「夠用」或「太緊」。"""
    stats = {"p99": 99.0}
    monkeypatch.setitem(sys.modules, "scaffold_tenant", None)  # import 失敗
    assert baseline_discovery.platform_default("container_memory") is None
    assert baseline_discovery.percent_verdict(stats, "container_memory") == (
        "container_memory 的平台預設讀不到，無法對照", False, None)
    monkeypatch.undo()
    assert baseline_discovery.platform_default("no_such_key") is None


# ── #2966：--interval / --duration 須為正整數秒 ──────────────────────


class TestIntervalAndDurationRange:
    """`--interval 0` 曾在 `duration // interval` 丟 ZeroDivisionError（rc 1）；
    負數則靜默 rc 0、印出「Samples: ~-120」並寫出空 CSV。兩個旗標都在解析時
    拒絕（rc 2），且型別仍是 int：改成 float 會讓 `600 // 15.0` 得到 40.0，
    `range(40.0)` 丟 TypeError。"""

    @pytest.mark.parametrize("flag", ["--interval", "--duration"])
    @pytest.mark.parametrize("bad", ["0", "-5", "1.5", "nan", "inf", "abc",
                                     "9223372037"])
    def test_refused_before_any_query(self, capsys, monkeypatch, tmp_path,
                                      cli_argv, flag, bad):
        cli_argv("baseline_discovery", "--tenant", "db-a",
                 "--prometheus", "http://mock:9090", "--metrics", "cpu",
                 "-o", str(tmp_path / "out"), flag, bad)
        monkeypatch.setattr(baseline_discovery, "query_prometheus",
                            _as_reader(lambda *a: pytest.fail("queried Prometheus")))
        monkeypatch.setattr(baseline_discovery.time, "sleep",
                            lambda s: pytest.fail("slept"))
        with pytest.raises(SystemExit) as exc:
            baseline_discovery.main()
        assert exc.value.code == 2
        assert flag in capsys.readouterr().err
        assert not (tmp_path / "out").exists()

    @pytest.mark.parametrize("flag", ["--interval", "--duration"])
    @pytest.mark.parametrize("bad", ["0", "-5"])
    def test_dry_run_is_refused_too(self, capsys, cli_argv, flag, bad):
        """dry-run 也做 `duration // interval`：0 撞 ZeroDivisionError、負數印出負的採樣數。"""
        cli_argv("baseline_discovery", "--tenant", "db-a", "--dry-run", flag, bad)
        with pytest.raises(SystemExit) as exc:
            baseline_discovery.main()
        assert exc.value.code == 2

    def test_whole_seconds_still_drive_an_int_sample_count(self, capsys, monkeypatch,
                                                           tmp_path, cli_argv):
        """Must-fire 對照：合法值照常採樣，sleep 收到的是 int。"""
        cli_argv("baseline_discovery", "--tenant", "db-a",
                 "--prometheus", "http://mock:9090", "--metrics", "cpu",
                 "-o", str(tmp_path / "out"), "--duration", "45", "--interval", "15")
        monkeypatch.setattr(baseline_discovery, "query_prometheus",
                            _as_reader(lambda url, expr: ([{"metric": {}, "value": [0, "1"]}], None)))
        slept = []
        monkeypatch.setattr(baseline_discovery.time, "sleep", slept.append)
        baseline_discovery.main()
        assert "共 3 個採樣點" in capsys.readouterr().out
        assert slept == [15, 15] and all(type(s) is int for s in slept)


def test_an_empty_output_dir_writes_nothing_into_the_working_directory(tmp_path):
    """#3982 (independent review): `-o ""` (an unset variable) is rc 2 naming
    the flag, before anything is sampled — not the CSVs written into the
    working directory."""
    import subprocess
    import sys
    from pathlib import Path
    tool = Path(__file__).resolve().parents[2] / "scripts" / "tools" / "ops" / "baseline_discovery.py"
    r = subprocess.run([sys.executable, str(tool), "--tenant", "t1", "--prometheus",
                        "http://127.0.0.1:1", "--duration", "1", "--interval", "1", "-o", ""],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=120, cwd=tmp_path)
    assert r.returncode == 2, r.stderr
    assert "cannot create directory : No such file or directory" in r.stderr, r.stderr
    assert "check the value given to -o/--output-dir" in r.stderr
    assert list(tmp_path.iterdir()) == []


def test_slow_queries_is_measured_as_the_rule_pack_computes_it():
    """建議值要寫進 mysql_slow_queries_rate，單位與加總都要和 rule pack 相同。"""
    pack = yaml.safe_load((_REPO / "rule-packs/rule-pack-mariadb.yaml").read_text(encoding="utf-8"))
    expr = next(r["expr"] for g in pack["groups"] for r in g["rules"]
                if r.get("record") == "tenant:mysql_slow_queries:rate5m")
    query = _as_the_rule_reads(baseline_discovery.DEFAULT_METRICS["slow_queries"]["query"])
    assert query.replace("sum by(", "sum by(tenant, ") == f"max({expr.strip()})"


def test_slow_queries_gets_no_critical_suggestion(capsys, monkeypatch, tmp_path, cli_argv):
    """rule pack 沒有 critical 這一級：報告與 CSV 都不得建議一個沒人讀的值。"""
    out = _run_report(monkeypatch, tmp_path, cli_argv, capsys, {"slow_queries": 1})
    assert "_critical" not in out
    assert "建議 warning: 1.2  (" in out
    rows = [r for f in tmp_path.rglob("*summary.csv")
            for r in csv.DictReader(f.read_text(encoding="utf-8-sig").splitlines())]
    row = next(r for r in rows if r["metric"] == "slow_queries")
    assert (row["suggested_warning"], row["suggested_critical"]) == ("1.2", "")
