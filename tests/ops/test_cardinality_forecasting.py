"""
test_cardinality_forecasting.py — 基數預測工具測試。

覆蓋範圍：
- 線性回歸（純 Python 實作）
- 趨勢分類 / 風險分類
- 觸頂天數計算
- Tenant 分析
- 報告生成（text/JSON/Markdown）
- Prometheus 查詢 mock
- CLI 整合
"""
import json
import os
import sys
import time
import pytest
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "tools"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "tools", "ops"))

import cardinality_forecasting as cf
from _lib_exitcodes import emit_result  # noqa: E402  (#3216: in-process main() → exit status)


# ═══════════════════════════════════════════════════════════════════
# TestLinearRegression
# ═══════════════════════════════════════════════════════════════════

class TestLinearRegression:
    """純 Python 線性回歸測試。"""

    def test_perfect_positive_slope(self):
        """完美正斜率線性關係。"""
        xs = [0.0, 1.0, 2.0, 3.0, 4.0]
        ys = [10.0, 20.0, 30.0, 40.0, 50.0]
        slope, intercept, r_sq = cf.linear_regression(xs, ys)
        assert abs(slope - 10.0) < 0.01
        assert abs(intercept - 10.0) < 0.01
        assert abs(r_sq - 1.0) < 0.01

    def test_flat_line(self):
        """水平線（斜率 0）。"""
        xs = [0.0, 1.0, 2.0, 3.0]
        ys = [50.0, 50.0, 50.0, 50.0]
        slope, intercept, r_sq = cf.linear_regression(xs, ys)
        assert abs(slope) < 0.01
        assert abs(intercept - 50.0) < 0.01

    def test_negative_slope(self):
        """負斜率。"""
        xs = [0.0, 1.0, 2.0, 3.0]
        ys = [100.0, 90.0, 80.0, 70.0]
        slope, intercept, r_sq = cf.linear_regression(xs, ys)
        assert slope < 0
        assert abs(slope - (-10.0)) < 0.01

    def test_single_point(self):
        """單一資料點 → 斜率 0。"""
        xs = [5.0]
        ys = [42.0]
        slope, intercept, r_sq = cf.linear_regression(xs, ys)
        assert slope == 0.0
        assert intercept == 42.0

    def test_two_points(self):
        """兩個資料點 → 完美擬合。"""
        xs = [0.0, 10.0]
        ys = [100.0, 200.0]
        slope, intercept, r_sq = cf.linear_regression(xs, ys)
        assert abs(slope - 10.0) < 0.01
        assert abs(intercept - 100.0) < 0.01
        assert abs(r_sq - 1.0) < 0.01

    def test_noisy_data(self):
        """有雜訊的資料。"""
        xs = [0.0, 1.0, 2.0, 3.0, 4.0]
        ys = [10.0, 22.0, 28.0, 42.0, 48.0]
        slope, intercept, r_sq = cf.linear_regression(xs, ys)
        assert slope > 0
        assert 0.9 < r_sq <= 1.0

    def test_empty_lists(self):
        """空清單 → 安全處理。"""
        slope, intercept, r_sq = cf.linear_regression([], [])
        assert slope == 0.0


# ═══════════════════════════════════════════════════════════════════
# TestClassifyTrend
# ═══════════════════════════════════════════════════════════════════

class TestClassifyTrend:
    """趨勢分類測試。"""

    @pytest.mark.parametrize("slope,expected", [
        (5.0, "growing"),
        (1.0, "growing"),
        (0.5, "stable"),
        (0.3, "stable"),
        (0.0, "stable"),
        (-0.3, "stable"),
        (-0.5, "stable"),
        (-1.0, "declining"),
        (-5.0, "declining"),
    ], ids=[
        "fast-grow", "slow-grow", "edge-stable-pos", "near-zero-pos",
        "zero", "near-zero-neg", "edge-stable-neg",
        "slow-decline", "fast-decline",
    ])
    def test_trend(self, slope, expected):
        """正確分類成長趨勢。"""
        assert cf.classify_trend(slope) == expected


# ═══════════════════════════════════════════════════════════════════
# TestClassifyRisk
# ═══════════════════════════════════════════════════════════════════

class TestClassifyRisk:
    """風險分類測試。"""

    @pytest.mark.parametrize("current,dtl,warn,limit,expected", [
        (500, None, 7, 500, "critical"),     # At limit
        (600, None, 7, 500, "critical"),     # Over limit
        (400, 5.0, 7, 500, "critical"),      # Within warn_days
        (400, 7.0, 7, 500, "critical"),      # At warn_days boundary
        (300, 14.0, 7, 500, "warning"),      # Within 3x warn_days
        (410, None, 7, 500, "warning"),      # >80% capacity
        (200, 100.0, 7, 500, "safe"),        # Far from limit
        (200, None, 7, 500, "safe"),         # Not growing
        (100, None, 7, 500, "safe"),         # Low cardinality
    ], ids=[
        "at-limit", "over-limit", "within-warn", "at-warn-boundary",
        "within-3x-warn", "80pct-capacity",
        "far-from-limit", "not-growing", "low-cardinality",
    ])
    def test_risk(self, current, dtl, warn, limit, expected):
        """正確分類風險等級。"""
        assert cf.classify_risk(current, dtl, warn, limit) == expected


# ═══════════════════════════════════════════════════════════════════
# TestComputeDaysToLimit
# ═══════════════════════════════════════════════════════════════════

class TestComputeDaysToLimit:
    """觸頂天數計算測試。"""

    @pytest.mark.parametrize("current,slope,limit,expected", [
        (400.0, 10.0, 500, 10.0),
        (0.0, 50.0, 500, 10.0),
        (490.0, 1.0, 500, 10.0),
        (500.0, 10.0, 500, 0.0),     # Already at limit
        (600.0, 10.0, 500, 0.0),     # Over limit
        (200.0, 0.0, 500, None),     # Not growing
        (200.0, -5.0, 500, None),    # Declining
    ], ids=[
        "normal", "from-zero", "near-limit",
        "at-limit", "over-limit",
        "flat", "declining",
    ])
    def test_days_to_limit(self, current, slope, limit, expected):
        """正確計算觸頂天數。"""
        result = cf.compute_days_to_limit(current, slope, limit)
        assert result == expected


# ═══════════════════════════════════════════════════════════════════
# TestAnalyzeTenant
# ═══════════════════════════════════════════════════════════════════

class TestAnalyzeTenant:
    """單一 tenant 分析測試。"""

    def test_growing_tenant(self):
        """穩定增長的 tenant。"""
        now = time.time()
        day = cf.SECONDS_PER_DAY
        ts = [(now - 10 * day + i * day, 100.0 + i * 10.0) for i in range(11)]
        forecast = cf.analyze_tenant("db-a", ts, limit=500, warn_days=7)
        assert forecast.tenant == "db-a"
        assert forecast.current_cardinality == 200
        assert forecast.slope_per_day > 0
        assert forecast.trend == "growing"
        assert forecast.data_points == 11

    def test_stable_tenant(self):
        """穩定的 tenant（基數不變）。"""
        now = time.time()
        day = cf.SECONDS_PER_DAY
        ts = [(now - 10 * day + i * day, 100.0) for i in range(11)]
        forecast = cf.analyze_tenant("db-b", ts, limit=500, warn_days=7)
        assert forecast.trend == "stable"
        assert forecast.risk_level == "safe"
        assert forecast.days_to_limit is None

    def test_empty_time_series(self):
        """空時序 → safe 預設。"""
        forecast = cf.analyze_tenant("empty", [], limit=500, warn_days=7)
        assert forecast.current_cardinality == 0
        assert forecast.risk_level == "safe"
        assert forecast.data_points == 0

    def test_critical_tenant(self):
        """即將觸頂的 tenant。"""
        now = time.time()
        day = cf.SECONDS_PER_DAY
        # 480 at day 0, growing by ~5/day → 3-4 days to 500
        ts = [(now - 5 * day + i * day, 460.0 + i * 5.0) for i in range(6)]
        forecast = cf.analyze_tenant("db-crit", ts, limit=500, warn_days=7)
        assert forecast.current_cardinality == 485
        assert forecast.risk_level in ("critical", "warning")

    def test_declining_tenant(self):
        """基數下降的 tenant。"""
        now = time.time()
        day = cf.SECONDS_PER_DAY
        ts = [(now - 5 * day + i * day, 300.0 - i * 20.0) for i in range(6)]
        forecast = cf.analyze_tenant("db-dec", ts, limit=500, warn_days=7)
        assert forecast.trend == "declining"
        assert forecast.days_to_limit is None


# ═══════════════════════════════════════════════════════════════════
# TestGenerateForecast
# ═══════════════════════════════════════════════════════════════════

class TestGenerateForecast:
    """預測報告生成測試。"""

    def test_multi_tenant(self):
        """多 tenant 報告。"""
        now = time.time()
        day = cf.SECONDS_PER_DAY
        data = {
            "db-a": [(now - 5 * day + i * day, 100.0 + i * 10.0) for i in range(6)],
            "db-b": [(now - 5 * day + i * day, 50.0) for i in range(6)],
        }
        report = cf.generate_forecast(data, limit=500, warn_days=7)
        assert len(report.tenants) == 2
        assert report.cardinality_limit == 500

    def test_tenant_filter(self):
        """Tenant 過濾。"""
        now = time.time()
        day = cf.SECONDS_PER_DAY
        data = {
            "db-a": [(now - day + i * 3600, 100.0) for i in range(24)],
            "db-b": [(now - day + i * 3600, 200.0) for i in range(24)],
        }
        report = cf.generate_forecast(data, tenant_filter="db-a")
        assert len(report.tenants) == 1
        assert report.tenants[0].tenant == "db-a"

    def test_empty_data(self):
        """空資料。"""
        report = cf.generate_forecast({})
        assert len(report.tenants) == 0
        assert report.safe_count == 0


# ═══════════════════════════════════════════════════════════════════
# TestReports
# ═══════════════════════════════════════════════════════════════════

class TestReports:
    """報告格式測試。"""

    @pytest.fixture
    def sample_report(self):
        return cf.ForecastReport(
            tenants=[
                cf.TenantForecast(
                    tenant="db-a", current_cardinality=300,
                    cardinality_limit=500, slope_per_day=5.0,
                    intercept=250.0, r_squared=0.95,
                    days_to_limit=40.0, predicted_date="2026-04-23",
                    trend="growing", risk_level="safe", data_points=30,
                ),
                cf.TenantForecast(
                    tenant="db-b", current_cardinality=480,
                    cardinality_limit=500, slope_per_day=10.0,
                    intercept=450.0, r_squared=0.98,
                    days_to_limit=2.0, predicted_date="2026-03-16",
                    trend="growing", risk_level="critical", data_points=30,
                ),
            ],
            generated_at="2026-03-14 12:00:00",
            lookback_days=30,
            cardinality_limit=500,
            warn_days=7,
        )

    def test_text_report_en(self, sample_report):
        """英文文字報告。"""
        text = cf.generate_text_report(sample_report, "en")
        assert "Cardinality Forecast Report" in text
        assert "db-a" in text
        assert "db-b" in text
        assert "Critical: 1" in text
        assert "Safe: 1" in text

    def test_text_report_zh(self, sample_report):
        """中文文字報告。"""
        text = cf.generate_text_report(sample_report, "zh")
        assert "基數預測報告" in text
        assert "危急: 1" in text

    def test_text_report_empty(self):
        """空報告。"""
        report = cf.ForecastReport()
        text = cf.generate_text_report(report, "en")
        assert "No tenant data available" in text

    def test_json_report(self, sample_report):
        """JSON 報告結構。"""
        data = cf.generate_json_report(sample_report)
        assert data["cardinality_limit"] == 500
        assert data["summary"]["critical"] == 1
        assert data["summary"]["safe"] == 1
        assert len(data["tenants"]) == 2
        assert data["tenants"][0]["tenant"] == "db-a"

    def test_markdown_report(self, sample_report):
        """Markdown 報告。"""
        md = cf.generate_markdown(sample_report)
        assert "# Cardinality Forecast Report" in md
        assert "| db-a |" in md
        assert "| db-b |" in md
        assert "critical" in md

    def test_text_at_limit(self):
        """已觸頂的 tenant 報告。"""
        report = cf.ForecastReport(
            tenants=[cf.TenantForecast(
                tenant="full", current_cardinality=500,
                cardinality_limit=500, slope_per_day=5.0,
                intercept=480.0, r_squared=0.9,
                days_to_limit=0.0, predicted_date=None,
                trend="growing", risk_level="critical", data_points=10,
            )],
            generated_at="now",
        )
        text = cf.generate_text_report(report, "en")
        assert "Limit reached!" in text

    def test_text_not_projected(self):
        """不會觸頂的 tenant。"""
        report = cf.ForecastReport(
            tenants=[cf.TenantForecast(
                tenant="safe", current_cardinality=100,
                cardinality_limit=500, slope_per_day=-1.0,
                intercept=120.0, r_squared=0.8,
                days_to_limit=None, predicted_date=None,
                trend="declining", risk_level="safe", data_points=10,
            )],
            generated_at="now",
        )
        text = cf.generate_text_report(report, "en")
        assert "not projected to reach" in text


# ═══════════════════════════════════════════════════════════════════
# TestQueryPrometheus
# ═══════════════════════════════════════════════════════════════════

class TestQueryPrometheus:
    """Prometheus 查詢 mock 測試。

    W1: fetch core 收斂進 _lib_prometheus（query_prometheus_range /
    query_prometheus_instant），全檔 HTTP seam 一律 patch
    ``_lib_prometheus.http_get_json``。
    """

    @patch("_lib_prometheus.http_get_json")
    def test_query_range_success(self, mock_get):
        """正常查詢回傳 per-tenant 資料。"""
        mock_get.return_value = ({
            "status": "success",
            "data": {
                "resultType": "matrix",
                "result": [
                    {
                        "metric": {"tenant": "db-a"},
                        "values": [[1000, "100"], [2000, "110"], [3000, "120"]],
                    },
                    {
                        "metric": {"tenant": "db-b"},
                        "values": [[1000, "50"], [2000, "55"]],
                    },
                ]
            },
        }, None)
        result = cf.query_cardinality_range("http://prom:9090")
        assert "db-a" in result
        assert "db-b" in result
        assert len(result["db-a"]) == 3

    @patch("_lib_prometheus.http_get_json")
    def test_query_range_error_raises(self, mock_get):
        """查詢失敗往上拋、帶錯誤原文（#3065：以前收斂成空 dict）。"""
        mock_get.return_value = (None, "connection error")
        with pytest.raises(cf.QueryError, match="connection error"):
            cf.query_cardinality_range("http://prom:9090")

    @patch("_lib_prometheus.http_get_json")
    def test_query_range_empty(self, mock_get):
        """查詢成功但無 series → 空 dict。"""
        mock_get.return_value = ({"status": "success", "data": {"resultType": "matrix", "result": []}}, None)
        result = cf.query_cardinality_range("http://prom:9090")
        assert result == {}

    def test_query_range_unusable_lookback_raises(self):
        """#1625 class: 函式庫層對不能解析的 lookback 直接 ValueError，不代入 30d。"""
        with pytest.raises(ValueError) as exc:
            cf.query_cardinality_range("http://prom:9090", lookback="banana")
        assert "'banana'" in str(exc.value)

    @patch("_lib_prometheus.http_get_json")
    def test_query_range_error_status(self, mock_get):
        """查詢 status != success。"""
        mock_get.return_value = ({"status": "error", "error": "bad query"}, None)
        with pytest.raises(cf.QueryError, match="bad query"):
            cf.query_cardinality_range("http://prom:9090")



class TestCLI:
    """CLI 整合測試。"""

    def _make_mock_data(self):
        """產生 mock Prometheus 回應。"""
        now = time.time()
        day = cf.SECONDS_PER_DAY
        return ({
            "status": "success",
            "data": {
                "resultType": "matrix",
                "result": [
                    {
                        "metric": {"tenant": "db-a"},
                        "values": [
                            [now - 5 * day + i * day, str(100 + i * 10)]
                            for i in range(6)
                        ],
                    },
                ]
            },
        }, None)

    @patch("_lib_prometheus.http_get_json")
    def test_main_text_output(self, mock_get, capsys):
        """文字輸出。"""
        mock_get.return_value = self._make_mock_data()
        exit_code = emit_result(cf.main(["--prometheus", "http://prom:9090"]))
        assert exit_code == 0
        output = capsys.readouterr().out
        assert "db-a" in output

    @patch("_lib_prometheus.http_get_json")
    def test_main_json_output(self, mock_get, capsys):
        """JSON 輸出。"""
        mock_get.return_value = self._make_mock_data()
        exit_code = emit_result(cf.main(["--prometheus", "http://prom:9090", "--json"]))
        assert exit_code == 0
        data = json.loads(capsys.readouterr().out)
        assert "tenants" in data
        assert data["tenants"][0]["tenant"] == "db-a"

    @patch("_lib_prometheus.http_get_json")
    def test_main_markdown_output(self, mock_get, capsys):
        """Markdown 輸出。"""
        mock_get.return_value = self._make_mock_data()
        exit_code = emit_result(cf.main(["--prometheus", "http://prom:9090", "--markdown"]))
        assert exit_code == 0
        output = capsys.readouterr().out
        assert "# Cardinality Forecast Report" in output

    @patch("_lib_prometheus.http_get_json")
    def test_main_ci_safe(self, mock_get, capsys):
        """CI 模式 — 安全 → exit 0。"""
        mock_get.return_value = self._make_mock_data()
        exit_code = emit_result(cf.main(["--prometheus", "http://prom:9090", "--ci"]))
        assert exit_code == 0

    @patch("_lib_prometheus.http_get_json")
    def test_main_ci_critical(self, mock_get, capsys):
        """CI 模式 — critical → exit 1。"""
        now = time.time()
        day = cf.SECONDS_PER_DAY
        mock_get.return_value = ({
            "status": "success",
            "data": {
                "resultType": "matrix",
                "result": [
                    {
                        "metric": {"tenant": "db-crit"},
                        "values": [
                            [now - 5 * day + i * day, str(480 + i * 5)]
                            for i in range(6)
                        ],
                    },
                ]
            },
        }, None)
        exit_code = emit_result(cf.main(["--prometheus", "http://prom:9090", "--ci",
                            "--warn-days", "30"]))
        assert exit_code == 1
        # #3216: the --json Report carries the same status, with the document
        capsys.readouterr()
        exit_code = emit_result(cf.main(["--prometheus", "http://prom:9090", "--ci",
                                         "--warn-days", "30", "--json"]))
        assert exit_code == 1
        assert json.loads(capsys.readouterr().out)["summary"]["critical"] == 1

    @patch("_lib_prometheus.http_get_json")
    def test_main_no_data(self, mock_get, capsys):
        """連線失敗 → exit 2 (caller error, #452)。"""
        mock_get.return_value = (None, "connection error")
        exit_code = emit_result(cf.main(["--prometheus", "http://prom:9090"]))
        assert exit_code == 2  # EXIT_CALLER_ERROR (#452: cannot reach Prometheus)

    @pytest.mark.parametrize("bad", ["banana", "", "0s"], ids=["banana", "empty", "zero"])
    def test_main_unusable_lookback_exits_caller_error(self, capsys, bad):
        """#1625 class: `--lookback` 供了但不可用 → argparse 出口 exit 2，指名值與格式。

        對照 test_main_no_data_json_envelope（`--lookback 30d` 照常接受）：
        一個把所有 `--lookback` 都拒絕的修法會在那條 control 上紅。
        """
        with pytest.raises(SystemExit) as exc:
            cf.main(["--prometheus", "http://prom:9090", "--lookback", bad])
        assert exc.value.code == 2
        err = capsys.readouterr().err
        assert repr(bad) in err
        assert "5m / 4h / 30d" in err

    @patch("_lib_prometheus.http_get_json")
    def test_main_valid_lookback_still_accepted(self, mock_get, capsys):
        """control：`--lookback 30d` 通過 argparse（後續因無資料 exit 2，非 usage error）。
        #3617：無資料路徑 stdout 留空，由 stderr 的無資料訊息證明走到了那裡。"""
        mock_get.return_value = ({"status": "success", "data": {"resultType": "matrix", "result": []}}, None)
        exit_code = emit_result(cf.main(["--prometheus", "http://prom:9090", "--lookback", "30d", "--json"]))
        assert exit_code == 2
        captured = capsys.readouterr()
        assert captured.out == ""
        # 走到了無資料路徑，不是 usage error
        assert "No cardinality data retrieved" in captured.err or "未取得基數資料" in captured.err
        assert "usage:" not in captured.err

    @patch("_lib_prometheus.http_get_json")
    def test_main_no_data_json_envelope(self, mock_get, capsys):
        """#1112 → #3617: 無資料 + --json → exit 2、stdout 留空、原因只在 stderr。

        以前這裡逐鍵釘 no_data envelope 的形狀（discriminator、歸零的 summary、
        tenants 為 []）；#3617 起 rc 2 提早結束不印文件，改釘「stdout 是空的」
        與 stderr 指名的無資料原因。
        """
        mock_get.return_value = ({"status": "success", "data": {"resultType": "matrix", "result": []}}, None)
        exit_code = emit_result(cf.main(["--prometheus", "http://prom:9090", "--json",
                             "--limit", "1000", "--warn-days", "14",
                             "--lookback", "30d"]))

        assert exit_code == 2                    # EXIT_CALLER_ERROR
        captured = capsys.readouterr()
        assert captured.out == ""                # #3617: no document

        # 人類訊息在 stderr
        assert "No cardinality data retrieved" in captured.err or "未取得基數資料" in captured.err

    @patch("_lib_prometheus.http_get_json")
    def test_main_query_error_json_envelope(self, mock_get, capsys):
        """#3065: 查詢失敗 + --json → exit 2。#3617：stdout 留空（以前是
        caller_error envelope），查詢失敗的原因只在 stderr。"""
        mock_get.return_value = (None, "connection error")
        exit_code = emit_result(cf.main(["--prometheus", "http://prom:9090", "--json",
                             "--limit", "1000", "--warn-days", "14",
                             "--lookback", "30d"]))
        assert exit_code == 2
        captured = capsys.readouterr()
        assert captured.out == ""
        assert ("Prometheus query failed" in captured.err
                or "Prometheus 查詢失敗" in captured.err), captured.err
        assert "connection error" in captured.err

    @patch("_lib_prometheus.http_get_json")
    def test_main_tenant_filter(self, mock_get, capsys):
        """Tenant 過濾。"""
        now = time.time()
        day = cf.SECONDS_PER_DAY
        mock_get.return_value = ({
            "status": "success",
            "data": {
                "resultType": "matrix",
                "result": [
                    {
                        "metric": {"tenant": "db-a"},
                        "values": [[now - day + i * 3600, str(100)]
                                   for i in range(24)],
                    },
                    {
                        "metric": {"tenant": "db-b"},
                        "values": [[now - day + i * 3600, str(200)]
                                   for i in range(24)],
                    },
                ]
            },
        }, None)
        exit_code = emit_result(cf.main(["--prometheus", "http://prom:9090",
                            "--tenant", "db-a", "--json"]))
        assert exit_code == 0
        data = json.loads(capsys.readouterr().out)
        assert len(data["tenants"]) == 1
        assert data["tenants"][0]["tenant"] == "db-a"

    @patch("_lib_prometheus.http_get_json")
    def test_main_custom_limit(self, mock_get, capsys):
        """自訂基數上限。"""
        mock_get.return_value = self._make_mock_data()
        exit_code = emit_result(cf.main(["--prometheus", "http://prom:9090",
                            "--limit", "1000", "--json"]))
        assert exit_code == 0
        data = json.loads(capsys.readouterr().out)
        assert data["cardinality_limit"] == 1000


# ═══════════════════════════════════════════════════════════════════
# TestForecastReportProperties
# ═══════════════════════════════════════════════════════════════════

class TestForecastReportProperties:
    """ForecastReport 屬性測試。"""

    def test_counts(self):
        """risk level 計數正確。"""
        report = cf.ForecastReport(tenants=[
            cf.TenantForecast(
                tenant="a", current_cardinality=0, cardinality_limit=500,
                slope_per_day=0, intercept=0, r_squared=0,
                days_to_limit=None, predicted_date=None,
                trend="stable", risk_level="critical", data_points=0,
            ),
            cf.TenantForecast(
                tenant="b", current_cardinality=0, cardinality_limit=500,
                slope_per_day=0, intercept=0, r_squared=0,
                days_to_limit=None, predicted_date=None,
                trend="stable", risk_level="warning", data_points=0,
            ),
            cf.TenantForecast(
                tenant="c", current_cardinality=0, cardinality_limit=500,
                slope_per_day=0, intercept=0, r_squared=0,
                days_to_limit=None, predicted_date=None,
                trend="stable", risk_level="safe", data_points=0,
            ),
        ])
        assert report.critical_count == 1
        assert report.warning_count == 1
        assert report.safe_count == 1


# ═══════════════════════════════════════════════════════════════════
# #3065: 查詢錯誤與「沒有資料」在 --json 分得開
# ═══════════════════════════════════════════════════════════════════
import contextlib  # noqa: E402
import subprocess  # noqa: E402
import threading  # noqa: E402
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402

_CF_SCRIPT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..",
    "scripts", "tools", "ops", "cardinality_forecasting.py")


@contextlib.contextmanager
def _fake_prometheus(mode):
    """本機假 Prometheus：``mode="503"`` 時一律回 503 + error JSON；
    ``mode="empty"`` 時 query_range 回 success + 空結果。"""

    class _H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            if mode == "503":
                code, body = 503, {"status": "error", "errorType": "unavailable",
                                   "error": "query queue full"}
            else:
                code, body = 200, {"status": "success",
                                   "data": {"resultType": "matrix", "result": []}}
            raw = json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *a):  # noqa: D401
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


def _run_cf(url, *extra, lang="en"):
    env = {k: v for k, v in os.environ.items()
           if k.lower() not in ("http_proxy", "https_proxy", "all_proxy")}
    env["NO_PROXY"] = env["no_proxy"] = "*"
    env["DA_LANG"] = lang
    return subprocess.run(
        [sys.executable, _CF_SCRIPT, "--prometheus", url, *extra],
        capture_output=True, text=True, encoding="utf-8", timeout=60, env=env)


class TestQueryErrorVsNoData:
    """#3065：查詢失敗以前也回 reason `no_cardinality_data`，與真的沒資料分不開。"""

    def test_503_json_reason_is_prometheus_query_error(self):
        with _fake_prometheus("503") as url:
            proc = _run_cf(url, "--json")
        assert proc.returncode == 2, (proc.returncode, proc.stdout, proc.stderr)
        # #3617: an rc-2 early exit prints no document; the query error is on stderr.
        assert proc.stdout == "", proc.stdout
        assert "Prometheus query failed" in proc.stderr and "503" in proc.stderr, proc.stderr

    @pytest.mark.parametrize(
        "extra", [[], ["--ci"], ["--markdown"], ["--markdown", "--ci"]],
        ids=["plain", "ci", "markdown", "markdown-ci"])
    def test_503_text_names_the_error(self, extra):
        with _fake_prometheus("503") as url:
            proc = _run_cf(url, *extra)
        assert proc.returncode == 2, (proc.returncode, proc.stdout, proc.stderr)
        # 不出報告：stdout 不得有任何（空的、全 GOOD 的）報告
        assert proc.stdout == "", proc.stdout
        assert "503" in proc.stderr, proc.stderr
        assert "Traceback" not in proc.stderr, proc.stderr

    def test_503_text_zh_names_the_error(self):
        """DA_LANG=zh：錯誤訊息比照同檔 no-data 訊息走中文。"""
        with _fake_prometheus("503") as url:
            proc = _run_cf(url, lang="zh")
        assert proc.returncode == 2, (proc.returncode, proc.stdout, proc.stderr)
        assert "Prometheus 查詢失敗" in proc.stderr, proc.stderr
        assert "503" in proc.stderr, proc.stderr
        assert "Error: Prometheus query failed" not in proc.stderr, proc.stderr

    def test_empty_result_stays_no_cardinality_data(self):
        with _fake_prometheus("empty") as url:
            proc = _run_cf(url, "--json")
        assert proc.returncode == 2, (proc.returncode, proc.stdout, proc.stderr)
        # #3617: an rc-2 early exit prints no document; stderr says no data,
        # not a query error.
        assert proc.stdout == "", proc.stdout
        assert "No cardinality data retrieved" in proc.stderr, proc.stderr
        assert "Prometheus query failed" not in proc.stderr, proc.stderr


# ---------------------------------------------------------------------------
# #3159: non-finite samples are dropped before the regression
# ---------------------------------------------------------------------------
def _strict_json(text):
    """`json.loads` that refuses `NaN` / `Infinity` (not JSON)."""
    def refuse(token):
        raise ValueError(f"non-JSON token {token}")
    return json.loads(text, parse_constant=refuse)


class TestNonFiniteSamples:
    """#3159: a sample whose timestamp (a JSON number: Python's reader takes
    `Infinity` / `NaN` there) or value is not finite is dropped before the
    regression and counted in `non_finite_samples_dropped`. It used to make
    slope, R² and days-to-limit NaN: `nan` in the text report at rc 0, and a
    document JSON cannot carry under `--json` (rc 2 since #3216) — the two
    formats now agree, rc 0."""

    def test_finite_samples(self):
        inf, nan = float("inf"), float("nan")
        kept, dropped = cf.finite_samples([(1.0, 2.0), (inf, 3.0), (nan, 3.0),
                                           (4.0, inf), (5.0, nan), (6.0, 7.0)])
        assert (kept, dropped) == ([(1.0, 2.0), (6.0, 7.0)], 4)

    def test_analyze_tenant_drops_them_before_the_regression(self):
        day = cf.SECONDS_PER_DAY
        ts = [(i * day, 100.0 + i * 10) for i in range(6)]
        clean = cf.analyze_tenant("db-a", ts, limit=500, warn_days=7)
        dirty = cf.analyze_tenant("db-a", ts + [(float("inf"), 160.0), (7 * day, float("nan"))],
                                  limit=500, warn_days=7)
        assert dirty == clean
        assert dirty.data_points == 6

    def test_only_non_finite_is_no_data(self):
        f = cf.analyze_tenant("db-a", [(float("nan"), 1.0)], limit=500, warn_days=7)
        assert (f.data_points, f.slope_per_day, f.risk_level) == (0, 0, "safe")

    def _body(self, extra):
        now = time.time()
        day = cf.SECONDS_PER_DAY
        return ('{"status":"success","data":{"resultType":"matrix","result":[{"metric":'
                '{"tenant":"db-a"},"values":[%s]}]}}' % ",".join(
                    [f'[{now - 5 * day + i * day},"{100 + i * 10}"]' for i in range(6)] + extra))

    @pytest.mark.parametrize("token", ["Infinity", "NaN", "-Infinity"])
    @pytest.mark.parametrize("json_mode", [True, False])
    def test_a_non_finite_timestamp_is_dropped_and_counted(self, capsys, token, json_mode):
        body = json.loads(self._body([f'[{token},"170"]']))   # Python reads the token
        with patch("_lib_prometheus.http_get_json", return_value=(body, None)):
            rc = emit_result(cf.main(["--prometheus", "http://prom:9090",
                                      *(["--json"] if json_mode else [])]))
        out = capsys.readouterr().out
        assert rc == 0
        if json_mode:
            doc = _strict_json(out)
            t = doc["tenants"][0]
            assert doc["summary"]["non_finite_samples_dropped"] == 1
            assert t["data_points"] == 6 and t["slope_per_day"] == 10.0
        else:
            assert "nan/day" not in out and "R²: nan" not in out, out
            assert "Points: 6" in out and "left out of the regression" in out


class TestAllTimestampsNonFinite:
    """#3159 review: a tenant whose finite-valued samples all carry a
    non-finite timestamp stays in the report as an empty series
    (`data_points: 0`), counted in `non_finite_samples_dropped` — rc 0 in
    both formats, as before the filter. Dropping it made a lone such tenant
    `no_cardinality_data` (rc 2) and shrank `summary.total` beside others."""

    def _body(self, tenants):
        now = time.time()
        day = cf.SECONDS_PER_DAY
        rows = []
        for t, bad in tenants:
            vals = (",".join('[NaN,"100"]' for _ in range(4)) if bad else
                    ",".join(f'[{now - 5 * day + i * day},"{100 + i * 10}"]' for i in range(6)))
            rows.append('{"metric":{"tenant":"%s"},"values":[%s]}' % (t, vals))
        return json.loads('{"status":"success","data":{"resultType":"matrix","result":[%s]}}'
                          % ",".join(rows))   # Python reads the NaN token

    @pytest.mark.parametrize("tenants", [[("db-nan", True)],
                                         [("db-a", False), ("db-nan", True)]],
                             ids=["alone", "beside-another"])
    @pytest.mark.parametrize("json_mode", [True, False])
    def test_the_tenant_stays_listed_at_rc_0(self, capsys, tenants, json_mode):
        with patch("_lib_prometheus.http_get_json", return_value=(self._body(tenants), None)):
            rc = emit_result(cf.main(["--prometheus", "http://prom:9090",
                                      *(["--json"] if json_mode else [])]))
        out = capsys.readouterr().out
        assert rc == 0, out
        if json_mode:
            doc = _strict_json(out)
            assert doc["summary"]["total"] == len(tenants)
            assert doc["summary"]["non_finite_samples_dropped"] == 4
            got = {t["tenant"]: t["data_points"] for t in doc["tenants"]}
            assert got["db-nan"] == 0 and set(got) == {t for t, _ in tenants}
        else:
            assert "[db-nan]" in out and "Points: 0" in out, out
            assert "4 sample(s) with a non-finite value or timestamp" in out, out

    def test_all_values_non_finite_is_still_not_listed(self):
        """#3213 unchanged: every VALUE non-finite — the tenant is not listed."""
        body = {"status": "success", "data": {"resultType": "matrix", "result": [
            {"metric": {"tenant": "db-x"}, "values": [[1, "NaN"], [2, "+Inf"]]}]}}
        dropped = {}
        with patch("_lib_prometheus.http_get_json", return_value=(body, None)):
            got = cf.query_cardinality_range("http://prom:9090", non_finite_dropped=dropped)
        assert (got, dropped) == ({}, {"db-x": 2})


# ═══════════════════════════════════════════════════════════════════
# 重構 W2：查的是平台真的產出的指標；時間一律帶時區的 UTC
# ═══════════════════════════════════════════════════════════════════

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


class TestQueriesARealExporterMetric:
    """以前查 ``tenant_threshold_.*``——平台裡沒有任何東西產出這個名字，
    於是對真的 Prometheus 永遠是「沒有基數資料」。per-tenant 上限
    （max_metrics_per_tenant）截斷的是 user_threshold 列，所以數的是它。"""

    def _sent_query(self):
        from urllib.parse import parse_qs, urlsplit
        body = {"status": "success", "data": {"resultType": "matrix", "result": []}}
        with patch("_lib_prometheus.http_get_json", return_value=(body, None)) as m:
            cf.query_cardinality_range("http://prom:9090")
        url = m.call_args[0][0]
        return parse_qs(urlsplit(url).query)["query"][0]

    def test_the_query_counts_user_threshold_by_tenant(self):
        q = self._sent_query()
        assert "tenant_threshold" not in q, q
        assert q.startswith("count by (tenant)("), q
        assert "user_threshold" in q, q

    def test_exporter_replicas_are_counted_once(self):
        """chart 預設 2 個 replica、每個都被 scrape：不收斂就是兩倍列數，
        300 列的租戶被預測成 600、越過每 pod 上限 500。"""
        from _lib_prometheus import REPLICA_LABELS
        q = self._sent_query()
        for label in REPLICA_LABELS:
            assert label in q, q

    def test_the_metric_name_is_one_the_exporter_emits(self):
        """名字對到 exporter 原始碼裡的那個字面值，不是又一個憑空的名字。"""
        src = os.path.join(_REPO_ROOT, "components", "threshold-exporter", "app",
                           "internal", "thresholdmetric", "thresholdmetric.go")
        with open(src, encoding="utf-8") as fh:
            assert '"user_threshold"' in fh.read()
        assert "user_threshold" in self._sent_query()

    def test_the_no_data_hint_names_the_real_metric(self, capsys):
        body = {"status": "success", "data": {"resultType": "matrix", "result": []}}
        with patch("_lib_prometheus.http_get_json", return_value=(body, None)):
            emit_result(cf.main(["--prometheus", "http://prom:9090"]))
        err = capsys.readouterr().err
        assert "tenant_threshold" not in err and "user_threshold" in err, err


class TestTimesAreUtc:
    """以前 generated_at／predicted_date 用本機時區且不標時區（naive）。"""

    @pytest.fixture
    def far_east_tz(self, monkeypatch):
        if not hasattr(time, "tzset"):
            pytest.skip("time.tzset unavailable")
        monkeypatch.setenv("TZ", "Etc/GMT-14")   # UTC+14
        time.tzset()
        yield
        monkeypatch.undo()
        time.tzset()

    def test_generated_at_is_timezone_aware_utc(self, far_east_tz):
        from datetime import datetime, timedelta
        stamp = cf.generate_forecast({}).generated_at
        dt = datetime.fromisoformat(stamp)
        assert dt.utcoffset() == timedelta(0), stamp

    def test_predicted_date_is_the_utc_date(self, far_east_tz):
        # now = 2026-01-01T12:00:00Z；300→400、每天 +10 → 10 天後觸頂，即
        # 2026-01-11T12:00Z：UTC 日期 01-11，UTC+14 的本機日期卻是 01-12。
        now = 1767225600.0 + 12 * 3600
        day = cf.SECONDS_PER_DAY
        ts = [(now - 10 * day + i * day, 300.0 + i * 10.0) for i in range(11)]
        with patch.object(cf.time, "time", return_value=now):
            f = cf.analyze_tenant("t-alpha", ts, limit=500, warn_days=7)
        assert f.days_to_limit == 10.0, f
        assert f.predicted_date == "2026-01-11", f.predicted_date
