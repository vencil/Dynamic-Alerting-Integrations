#!/usr/bin/env python3
"""Tests for alert_correlate.py — 告警關聯分析引擎。"""

import json
import os
import sys
import time

import pytest

# ---------------------------------------------------------------------------
TESTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(TESTS_DIR)
sys.path.insert(0, os.path.join(REPO_ROOT, "scripts", "tools", "ops"))

import alert_correlate as ac  # noqa: E402
from _lib_exitcodes import emit_result, encode_json  # noqa: E402  (#3216: run()'s step, its encoder)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _make_alert(name="TestAlert", tenant="db-a", severity="warning",
                namespace="db-a", starts_at=1000.0, ends_at=1300.0,
                labels=None):
    """Helper to create AlertEvent."""
    return ac.AlertEvent(
        alertname=name, tenant=tenant, severity=severity,
        namespace=namespace, starts_at=starts_at, ends_at=ends_at,
        labels=labels or {},
    )


@pytest.fixture
def sample_alerts():
    """Create a realistic set of alerts for testing."""
    base = 1700000000.0
    return [
        _make_alert("MariaDB_HighConnections", "db-a", "warning",
                     "db-a", base, base + 600),
        _make_alert("MariaDB_SlowQueries", "db-a", "warning",
                     "db-a", base + 60, base + 600),
        _make_alert("MariaDB_HighConnections", "db-b", "critical",
                     "db-b", base + 30, base + 600),
        # Unrelated alert far in the future
        _make_alert("Redis_MemoryHigh", "db-c", "warning",
                     "db-c", base + 7200, base + 7500),
    ]


# ---------------------------------------------------------------------------
# TestAlertEvent
# ---------------------------------------------------------------------------

class TestAlertEvent:
    def test_basic_construction(self):
        a = _make_alert()
        assert a.alertname == "TestAlert"
        assert a.tenant == "db-a"
        assert a.severity == "warning"

    def test_from_alertmanager(self):
        raw = {
            "labels": {
                "alertname": "HighCPU",
                "tenant": "db-a",
                "severity": "critical",
                "namespace": "db-a",
            },
            "startsAt": "2026-03-15T10:00:00Z",
            "endsAt": "2026-03-15T10:05:00Z",
        }
        alert = ac.AlertEvent.from_alertmanager(raw)
        assert alert.alertname == "HighCPU"
        assert alert.tenant == "db-a"
        assert alert.severity == "critical"
        assert alert.starts_at > 0

    def test_from_alertmanager_missing_fields(self):
        raw = {"labels": {}}
        alert = ac.AlertEvent.from_alertmanager(raw)
        assert alert.alertname == "unknown"
        assert alert.tenant == ""

    def test_from_alertmanager_namespace_fallback(self):
        """When tenant is missing, fall back to namespace."""
        raw = {
            "labels": {"alertname": "X", "namespace": "my-ns"},
            "startsAt": "",
        }
        alert = ac.AlertEvent.from_alertmanager(raw)
        assert alert.tenant == "my-ns"


# ---------------------------------------------------------------------------
# TestParseIsoTimestamp
# ---------------------------------------------------------------------------

class TestParseIsoTimestamp:
    def test_utc_z(self):
        ts = ac._parse_iso_timestamp("2026-03-15T10:00:00Z")
        assert ts > 0

    def test_with_offset(self):
        ts = ac._parse_iso_timestamp("2026-03-15T10:00:00+08:00")
        assert ts > 0

    def test_with_fractional(self):
        ts = ac._parse_iso_timestamp("2026-03-15T10:00:00.123456Z")
        assert ts > 0

    def test_empty_string(self):
        assert ac._parse_iso_timestamp("") == 0.0

    def test_invalid_string(self):
        assert ac._parse_iso_timestamp("not-a-date") == 0.0


# ---------------------------------------------------------------------------
# TestTimeOverlap
# ---------------------------------------------------------------------------

class TestTimeOverlap:
    def test_full_overlap(self):
        """Identical ranges = 1.0."""
        assert ac._time_overlap(100, 200, 100, 200) == 1.0

    def test_no_overlap(self):
        """Non-overlapping ranges = 0.0."""
        assert ac._time_overlap(100, 200, 300, 400) == 0.0

    def test_partial_overlap(self):
        """50% overlap."""
        score = ac._time_overlap(100, 200, 150, 250)
        assert 0.4 <= score <= 0.6

    def test_zero_start(self):
        """Zero start time returns 0.0."""
        assert ac._time_overlap(0, 200, 100, 200) == 0.0

    def test_zero_length_treated_as_firing(self):
        """Zero-length (end==start) is treated as still-firing → uses now."""
        # When end <= start, the code substitutes datetime.now(),
        # so the interval is actually [100, now] which overlaps [100, 200].
        result = ac._time_overlap(100, 100, 100, 200)
        assert result > 0.0  # overlap exists because "still firing"


# ---------------------------------------------------------------------------
# TestTimeWindowCluster
# ---------------------------------------------------------------------------

class TestTimeWindowCluster:
    def test_empty_input(self):
        assert ac.time_window_cluster([]) == []

    def test_single_alert(self):
        """Single alert creates no cluster (need 2+)."""
        alerts = [_make_alert(starts_at=100)]
        assert ac.time_window_cluster(alerts) == []

    def test_two_overlapping(self):
        """Two alerts within window form one cluster."""
        alerts = [
            _make_alert("A", starts_at=100, ends_at=200),
            _make_alert("B", starts_at=200, ends_at=400),
        ]
        clusters = ac.time_window_cluster(alerts, window_secs=300)
        assert len(clusters) == 1
        assert clusters[0].alert_count == 2

    def test_two_non_overlapping(self):
        """Two alerts far apart form no cluster."""
        alerts = [
            _make_alert("A", starts_at=100, ends_at=200),
            _make_alert("B", starts_at=10000, ends_at=10100),
        ]
        clusters = ac.time_window_cluster(alerts, window_secs=300)
        assert len(clusters) == 0

    def test_three_chained(self):
        """Three alerts where A→B→C chain within window."""
        alerts = [
            _make_alert("A", starts_at=100),
            _make_alert("B", starts_at=200),
            _make_alert("C", starts_at=350),
        ]
        clusters = ac.time_window_cluster(alerts, window_secs=300)
        assert len(clusters) == 1
        assert clusters[0].alert_count == 3

    def test_sample_alerts(self, sample_alerts):
        """Realistic alerts: 3 MariaDB close together, 1 Redis far away."""
        clusters = ac.time_window_cluster(sample_alerts, window_secs=300)
        assert len(clusters) == 1
        assert clusters[0].alert_count == 3


# ---------------------------------------------------------------------------
# TestCorrelationScore
# ---------------------------------------------------------------------------

def _pair_score(a, b):
    """The score `score_cluster` gives the pair (a, b) — W4 folded the
    per-pair function into the pair loop."""
    cluster = ac.CorrelationCluster(cluster_id=0, window_start=0, window_end=0,
                                    alerts=[a, b])
    ac.score_cluster(cluster, min_score=0.0)
    return cluster.correlation_scores["0-1"]


class TestCorrelationScore:
    def test_identical_alerts(self):
        a = _make_alert("X", "db-a", "warning", "db-a", 100, 200)
        score = _pair_score(a, a)
        assert score >= 0.8

    def test_same_namespace_diff_name(self):
        a = _make_alert("A", "db-a", "warning", "ns-1", 100, 200)
        b = _make_alert("B", "db-a", "warning", "ns-1", 100, 200)
        score = _pair_score(a, b)
        # time overlap + namespace + severity = 0.4 + 0.3 + 0.1 = 0.8
        assert score >= 0.7

    def test_different_everything(self):
        a = _make_alert("X", "db-a", "warning", "ns-1", 100, 200)
        b = _make_alert("Y", "db-b", "critical", "ns-2", 5000, 5100)
        score = _pair_score(a, b)
        assert score < 0.3

    def test_same_prefix(self):
        """Alerts with same prefix score higher."""
        a = _make_alert("MariaDB_High", "db-a", "warning", "ns-1", 100, 200)
        b = _make_alert("MariaDB_Slow", "db-a", "warning", "ns-1", 100, 200)
        score = _pair_score(a, b)
        assert score >= 0.8  # overlap + ns + prefix + severity

    def test_score_range(self):
        """Score is always in [0, 1]."""
        a = _make_alert(starts_at=100, ends_at=200)
        b = _make_alert(starts_at=100, ends_at=200)
        score = _pair_score(a, b)
        assert 0.0 <= score <= 1.0


# ---------------------------------------------------------------------------
# TestRootCauseInference
# ---------------------------------------------------------------------------

class TestRootCauseInference:
    def test_earliest_critical_wins(self):
        c = ac.CorrelationCluster(
            cluster_id=0, window_start=100, window_end=400,
            alerts=[
                _make_alert("Late", severity="critical", starts_at=200),
                _make_alert("Early", severity="critical", starts_at=100),
                _make_alert("Warn", severity="warning", starts_at=50),
            ],
        )
        ac.infer_root_cause(c)
        assert c.root_cause.alertname == "Early"  # earliest critical

    def test_higher_severity_wins(self):
        c = ac.CorrelationCluster(
            cluster_id=0, window_start=100, window_end=400,
            alerts=[
                _make_alert("Warn", severity="warning", starts_at=100),
                _make_alert("Crit", severity="critical", starts_at=150),
            ],
        )
        ac.infer_root_cause(c)
        assert c.root_cause.alertname == "Crit"

    def test_empty_cluster(self):
        c = ac.CorrelationCluster(
            cluster_id=0, window_start=0, window_end=0)
        ac.infer_root_cause(c)
        assert c.root_cause is None


# ---------------------------------------------------------------------------
# TestAnalyzeAlerts
# ---------------------------------------------------------------------------

class TestAnalyzeAlerts:
    def test_full_pipeline(self, sample_alerts):
        clusters = ac.analyze_alerts(sample_alerts, window_secs=300)
        assert len(clusters) >= 1
        for c in clusters:
            assert c.root_cause is not None

    def test_no_alerts(self):
        clusters = ac.analyze_alerts([])
        assert clusters == []


# ---------------------------------------------------------------------------
# TestBuildReport
# ---------------------------------------------------------------------------

class TestBuildReport:
    def test_report_structure(self, sample_alerts):
        clusters = ac.analyze_alerts(sample_alerts)
        report = ac.build_report(clusters, len(sample_alerts))
        assert "timestamp" in report
        assert report["total_alerts"] == 4
        assert report["cluster_count"] >= 1
        assert isinstance(report["clusters"], list)

    def test_empty_report(self):
        report = ac.build_report([], 0)
        assert report["cluster_count"] == 0
        assert report["clusters"] == []

    def test_cluster_fields(self, sample_alerts):
        clusters = ac.analyze_alerts(sample_alerts)
        report = ac.build_report(clusters, len(sample_alerts))
        c = report["clusters"][0]
        assert "cluster_id" in c
        assert "alert_count" in c
        assert "tenant_count" in c
        assert "root_cause" in c
        assert "alerts" in c
        assert "avg_correlation" in c


# ---------------------------------------------------------------------------
# TestOutputFormatting
# ---------------------------------------------------------------------------

class TestOutputFormatting:
    @pytest.fixture
    def report(self, sample_alerts):
        clusters = ac.analyze_alerts(sample_alerts)
        return ac.build_report(clusters, len(sample_alerts))

    def test_text_format(self, report):
        text = ac.format_text_report(report)
        assert "Alert Correlation Report" in text
        assert "Cluster #" in text
        assert "Root Cause" in text

    def test_text_empty(self):
        report = ac.build_report([], 0)
        text = ac.format_text_report(report)
        assert "No correlated" in text

    def test_json_format(self, report):
        text = encode_json(report)
        data = json.loads(text)
        assert data["cluster_count"] >= 1

    def test_markdown_format(self, report):
        text = ac.format_markdown_report(report)
        assert "# Alert Correlation Report" in text
        assert "| Severity |" in text


# ---------------------------------------------------------------------------
# TestLoadAlerts
# ---------------------------------------------------------------------------

class TestLoadAlerts:
    def test_load_from_json_array(self, tmp_path):
        data = [
            {"labels": {"alertname": "A", "tenant": "db-a"},
             "startsAt": "2026-03-15T10:00:00Z",
             "endsAt": "2026-03-15T10:05:00Z"},
        ]
        alerts = ac.alerts_from_document(data)
        assert len(alerts) == 1
        assert alerts[0].alertname == "A"

    def test_load_from_json_wrapped(self, tmp_path):
        data = {"data": [
            {"labels": {"alertname": "B"}, "startsAt": ""},
        ]}
        alerts = ac.alerts_from_document(data)
        assert len(alerts) == 1

    def test_load_from_json_invalid(self, tmp_path):
        # An object with no `data` holds no alerts; a top level that is
        # neither is refused before this (#3445: the CLI rows in
        # tests/shared/test_caller_paths.py).
        alerts = ac.alerts_from_document({"unexpected": True})
        assert alerts == []


# ---------------------------------------------------------------------------
# TestCLI
# ---------------------------------------------------------------------------

class TestCLI:
    def test_parser_defaults(self):
        parser = ac.build_parser()
        args = parser.parse_args([])
        assert args.window == "5m"
        assert args.min_score == 0.3

    def test_main_with_input_file(self, monkeypatch, capsys, tmp_path, cli_argv):
        data = [
            {"labels": {"alertname": "A", "tenant": "db-a", "severity": "warning",
                         "namespace": "db-a"},
             "startsAt": "2026-03-15T10:00:00Z",
             "endsAt": "2026-03-15T10:05:00Z"},
            {"labels": {"alertname": "B", "tenant": "db-a", "severity": "warning",
                         "namespace": "db-a"},
             "startsAt": "2026-03-15T10:01:00Z",
             "endsAt": "2026-03-15T10:06:00Z"},
        ]
        p = tmp_path / "alerts.json"
        p.write_text(json.dumps(data), encoding="utf-8")
        cli_argv("alert_correlate", "--input", str(p), "--json")
        emit_result(ac.main())
        out = capsys.readouterr().out
        report = json.loads(out)
        assert report["total_alerts"] == 2

    def test_main_an_empty_input_is_refused_not_a_live_query(self, monkeypatch, cli_argv):
        """`--input ''` names no file: it was taken for "no --input", so the
        tool queried Alertmanager / Prometheus instead and could report rc
        0 (#3445 review). Now it reaches `_lib_input.document`: refused."""
        from _lib_exitcodes import CallerError
        cli_argv("alert_correlate", "--input", "", "--json")
        monkeypatch.setattr(ac, "load_alerts_from_alertmanager",
                            lambda *a, **k: pytest.fail("queried instead of refusing"))
        with pytest.raises(CallerError) as exc:
            emit_result(ac.main())
        assert str(exc.value).startswith("--input ''"), str(exc.value)

    def test_main_no_alerts(self, monkeypatch, capsys, cli_argv):
        cli_argv("alert_correlate", "--prometheus", "http://fake:9090")
        monkeypatch.setattr(ac, "load_alerts_from_alertmanager",
                            lambda *a, **k: [])
        emit_result(ac.main())
        out = capsys.readouterr().out
        assert "No correlated" in out

    def test_main_prom_env_fallback(self, monkeypatch, capsys, cli_argv):
        """--prometheus 省略時讀 $PROMETHEUS_URL。"""
        monkeypatch.setenv("PROMETHEUS_URL", "http://env-prom:9090")
        cli_argv("alert_correlate")
        captured = []
        monkeypatch.setattr(ac, "load_alerts_from_alertmanager",
                            lambda url, *a, **k: (captured.append(url), [])[1])
        emit_result(ac.main())
        assert captured[0] == "http://env-prom:9090"

    def test_main_empty_env_falls_back_to_localhost(self, monkeypatch, capsys,
                                                    cli_argv):
        """PROMETHEUS_URL 設定但為空字串（如 ConfigMap 缺鍵）→ 回退 localhost。

        回歸鎖：os.environ.get(key, default) 對 present-but-empty 會回空字串
        （key 存在），把空 URL 送進請求。
        """
        monkeypatch.setenv("PROMETHEUS_URL", "")
        cli_argv("alert_correlate")
        captured = []
        monkeypatch.setattr(ac, "load_alerts_from_alertmanager",
                            lambda url, *a, **k: (captured.append(url), [])[1])
        emit_result(ac.main())
        assert captured[0] == "http://localhost:9090"

    def test_main_invalid_window(self, monkeypatch, cli_argv):
        cli_argv("alert_correlate", "--window", "invalid")
        with pytest.raises(SystemExit) as exc_info:
            emit_result(ac.main())
        assert exc_info.value.code == 2  # EXIT_CALLER_ERROR (#452: bad --window arg)

    def test_main_ci_mode_critical(self, monkeypatch, tmp_path, cli_argv):
        """CI mode exits 1 when critical root cause found."""
        data = [
            {"labels": {"alertname": "A", "tenant": "db-a",
                         "severity": "critical", "namespace": "ns"},
             "startsAt": "2026-03-15T10:00:00Z",
             "endsAt": "2026-03-15T10:05:00Z"},
            {"labels": {"alertname": "B", "tenant": "db-b",
                         "severity": "critical", "namespace": "ns"},
             "startsAt": "2026-03-15T10:01:00Z",
             "endsAt": "2026-03-15T10:06:00Z"},
        ]
        p = tmp_path / "alerts.json"
        p.write_text(json.dumps(data), encoding="utf-8")
        cli_argv("alert_correlate", "--input", str(p), "--ci")
        assert emit_result(ac.main()) == 1  # #3216: returned, as run() exits with it

    def test_main_markdown(self, monkeypatch, capsys, tmp_path, cli_argv):
        data = [
            {"labels": {"alertname": "A", "tenant": "db-a"},
             "startsAt": "2026-03-15T10:00:00Z", "endsAt": ""},
            {"labels": {"alertname": "B", "tenant": "db-a"},
             "startsAt": "2026-03-15T10:01:00Z", "endsAt": ""},
        ]
        p = tmp_path / "alerts.json"
        p.write_text(json.dumps(data), encoding="utf-8")
        cli_argv("alert_correlate", "--input", str(p), "--markdown")
        emit_result(ac.main())
        out = capsys.readouterr().out
        assert "# Alert Correlation Report" in out


# ── #3133: the loader reads through the lib ──────────────────────────────
def _route(am, prom):
    """http_get_json fake: Alertmanager's /api/v2/alerts gets *am*,
    Prometheus's /api/v1/alerts gets *prom* (each an (data, err) pair)."""
    def get(url, **_kw):
        return am if "/api/v2/alerts" in url else prom
    return get


_PROM_OK = ({"status": "success", "data": {"alerts": [
    {"labels": {"alertname": "A", "tenant": "t"}, "startsAt": "2026-10-23T00:00:00Z"}]}}, None)


class TestLoaderReadsThroughTheLib:
    def test_alertmanager_answers(self, monkeypatch, capsys):
        import _lib_prometheus as lp
        monkeypatch.setattr(lp, "http_get_json", _route(([{"labels": {"alertname": "B"}}], None),
                                                         (None, "unused")))
        alerts = ac.load_alerts_from_alertmanager("http://prom:9090")
        assert [a.alertname for a in alerts] == ["B"]
        assert "NOTICE" not in capsys.readouterr().err

    @pytest.mark.parametrize("am", [(None, "refused"), ({"alerts": []}, None)],
                             ids=["unreachable", "not-a-list"])
    def test_a_derived_alertmanager_that_does_not_answer_falls_back_with_a_notice(
            self, monkeypatch, capsys, am):
        """Optional source (owner 2026-10-23): its URL is derived, not given."""
        import _lib_prometheus as lp
        monkeypatch.setattr(lp, "http_get_json", _route(am, _PROM_OK))
        alerts = ac.load_alerts_from_alertmanager("http://prom:9090")
        assert [a.alertname for a in alerts] == ["A"]
        err = capsys.readouterr().err
        assert "NOTICE: Alertmanager at http://prom:9093 (derived from --prometheus)" in err

    @pytest.mark.parametrize("prom", [
        (None, "refused"),
        ({"status": "error", "error": "bad"}, None),
        ({"status": "success", "data": {}}, None),
    ], ids=["unreachable", "error-status", "no-alerts-key"])
    def test_prometheus_not_answering_raises(self, monkeypatch, prom):
        """It used to WARN and return [] — an empty analysis at rc 0."""
        import _lib_prometheus as lp
        monkeypatch.setattr(lp, "http_get_json", _route((None, "refused"), prom))
        with pytest.raises(lp.QueryError):
            ac.load_alerts_from_alertmanager("http://prom:9090")

    def test_prometheus_not_answering_is_rc2(self, monkeypatch):
        import _lib_prometheus as lp
        monkeypatch.setattr(lp, "http_get_json", _route((None, "refused"), (None, "refused")))
        monkeypatch.setattr(sys, "argv", ["alert_correlate", "--prometheus", "http://prom:9090"])
        with pytest.raises(lp.QueryError):
            emit_result(ac.main())  # uncaught here; run() turns it into rc 2 (test_query_error pins that)


# ── 重構 W2：Prometheus 形狀、--lookback、Alertmanager URL ────────────────
def _iso(ts):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class TestPrometheusAlertsCarryTheirStartTime:
    """Prometheus 的 /api/v1/alerts 用 ``activeAt``，不是 Alertmanager 的
    ``startsAt``：以前退回讀 Prometheus 時每筆的開始時間都是 0，
    `_time_overlap` 因而對全部回 0、什麼都分不成群。"""

    def test_the_prometheus_fallback_reads_active_at(self, monkeypatch, capsys):
        import _lib_prometheus as lp
        now = time.time()
        prom = ({"status": "success", "data": {"alerts": [
            {"labels": {"alertname": "A", "tenant": "t1"}, "state": "firing",
             "activeAt": _iso(now - 60)}]}}, None)
        monkeypatch.setattr(lp, "http_get_json", _route((None, "refused"), prom))
        alerts = ac.load_alerts_from_alertmanager("http://prom:9090")
        assert len(alerts) == 1 and abs(alerts[0].starts_at - (now - 60)) < 2, alerts

    def test_an_input_that_is_a_prometheus_api_answer_is_read(self):
        """``{"data": {"alerts": [...]}}``（Prometheus API 回應原樣存檔）以前
        迭代到 dict 的 key、`str.get` 直接 AttributeError 崩潰。"""
        doc = {"status": "success", "data": {"alerts": [
            {"labels": {"alertname": "A", "tenant": "t1"},
             "activeAt": "2026-03-15T10:00:00.123456789Z"}]}}
        alerts = ac.alerts_from_document(doc)
        assert [a.alertname for a in alerts] == ["A"]
        assert alerts[0].starts_at == pytest.approx(1773568800.0, abs=1)

    @pytest.mark.parametrize("doc", [{"data": {"unexpected": 1}},
                                     {"data": "nope"},
                                     [1, 2],
                                     {"data": {"alerts": ["x"]}}],
                             ids=["object-without-alerts", "scalar-data",
                                  "non-object-entries", "non-object-alert"])
    def test_an_unreadable_shape_is_a_named_caller_error(self, doc):
        from _lib_exitcodes import CallerError
        with pytest.raises(CallerError):
            ac.alerts_from_document(doc)


class TestLookbackIsApplied:
    """``--lookback`` 以前解析了但沒有任何地方用它。"""

    def test_live_alerts_older_than_the_lookback_are_dropped(self, monkeypatch, capsys):
        import _lib_prometheus as lp
        now = time.time()
        am = ([{"labels": {"alertname": "Old"}, "startsAt": _iso(now - 7200)},
               {"labels": {"alertname": "New"}, "startsAt": _iso(now - 600)}], None)
        monkeypatch.setattr(lp, "http_get_json", _route(am, (None, "unused")))
        alerts = ac.load_alerts_from_alertmanager("http://prom:9090", lookback_secs=3600)
        assert [a.alertname for a in alerts] == ["New"]

    def test_main_passes_the_parsed_lookback(self, monkeypatch, cli_argv):
        seen = []
        monkeypatch.setattr(ac, "load_alerts_from_alertmanager",
                            lambda url, lookback_secs=None, **k: (seen.append(lookback_secs), [])[1])
        cli_argv("alert_correlate", "--prometheus", "http://p:9090", "--lookback", "2h")
        emit_result(ac.main())
        assert seen == [7200]

    def test_an_unusable_lookback_is_rc2(self, cli_argv):
        cli_argv("alert_correlate", "--prometheus", "http://p:9090", "--lookback", "banana")
        with pytest.raises(SystemExit) as exc:
            emit_result(ac.main())
        assert exc.value.code == 2


class TestAlertmanagerUrl:
    """以前一律 ``prom_url.replace(":9090", ":9093")``：URL 沒有 :9090 時
    「Alertmanager」就是 Prometheus 自己，字串出現在別處也會被換掉。"""

    def _record(self, monkeypatch, am, prom=_PROM_OK):
        import _lib_prometheus as lp
        urls = []

        def get(url, **kw):
            urls.append(url)
            return _route(am, prom)(url, **kw)
        monkeypatch.setattr(lp, "http_get_json", get)
        return urls

    def test_no_port_9090_means_no_guessed_alertmanager(self, monkeypatch, capsys):
        urls = self._record(monkeypatch, (None, "refused"))
        ac.load_alerts_from_alertmanager("https://prom.example.com")
        assert not any("/api/v2/alerts" in u for u in urls), urls
        assert "--alertmanager" in capsys.readouterr().err

    def test_only_the_port_is_swapped(self, monkeypatch, capsys):
        urls = self._record(monkeypatch, ([], None))
        ac.load_alerts_from_alertmanager("http://h:9090/sub:9090x")
        assert urls[0] == "http://h:9093/sub:9090x/api/v2/alerts", urls

    def test_a_zero_padded_port_still_gives_a_well_formed_url(self):
        assert ac.derive_alertmanager_url("http://prom:09090") == "http://prom:9093"

    def test_ipv6_and_userinfo_survive_the_swap(self):
        assert (ac.derive_alertmanager_url("http://u:p@[::1]:9090/x")
                == "http://u:p@[::1]:9093/x")

    def test_an_explicit_alertmanager_is_used_and_must_answer(self, monkeypatch):
        import _lib_prometheus as lp
        urls = self._record(monkeypatch, (None, "refused"))
        with pytest.raises(lp.QueryError):
            ac.load_alerts_from_alertmanager("http://prom:9090", am_url="http://am.example:80")
        assert urls == ["http://am.example:80/api/v2/alerts"], urls

    def test_the_flag_reaches_the_loader(self, monkeypatch, cli_argv):
        seen = []
        monkeypatch.setattr(ac, "load_alerts_from_alertmanager",
                            lambda url, *a, **k: (seen.append(k.get("am_url")), [])[1])
        cli_argv("alert_correlate", "--prometheus", "http://p:9090",
                 "--alertmanager", "http://am:9093")
        emit_result(ac.main())
        assert seen == ["http://am:9093"]


class TestPendingAlertsAreNotIncidents:
    """Prometheus /api/v1/alerts 同時列 `pending` 與 `firing`。起點讀得到之後，
    pending 告警會被分群，`--ci` 因此 rc 1——它們還沒觸發。"""

    def _doc(self, state):
        return {"data": {"alerts": [
            {"labels": {"alertname": n, "tenant": "t", "severity": "critical"},
             "state": state, "activeAt": "2026-01-01T00:00:00Z"}
            for n in ("A", "B")]}}

    def test_pending_alerts_are_dropped(self):
        assert ac.alerts_from_document(self._doc("pending")) == []

    def test_firing_alerts_are_kept(self):
        assert len(ac.alerts_from_document(self._doc("firing"))) == 2

    def test_alertmanager_status_objects_are_kept(self):
        doc = [{"labels": {"alertname": "A"}, "status": {"state": "active"},
                "startsAt": "2026-01-01T00:00:00Z"}]
        assert len(ac.alerts_from_document(doc)) == 1
