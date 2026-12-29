"""Tests for federation_check.py — Multi-cluster federation integration verification."""
from __future__ import annotations

import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest


import federation_check as fc  # noqa: E402
from _lib_exitcodes import CallerError, emit_result, exit_on_crash  # noqa: E402  (#3216: in-process main() → exit status)


def _exit_code(main, *args):
    """`main()`'s exit the way `run()` ends it (#3216): a returned Report's
    document is written and its status is the code, a `SystemExit` gives
    its own, and a `CallerError` (#3617: a run that answered nothing) is the
    caller-error code with its line on stderr and stdout empty."""
    try:
        return emit_result(main(*args))
    except SystemExit as exc:
        return exc.code
    except CallerError as exc:
        try:
            exit_on_crash(exc)
        except SystemExit as done:
            return done.code
import _lib_prometheus  # noqa: E402
from _lib_exitcodes import EXIT_CALLER_ERROR  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _mock_http_get_json(mapping):
    """Return a mock for http_get_json that returns based on URL patterns."""
    def _get(url, **_kw):
        for pattern, val in mapping.items():
            if pattern in url:
                return val
        return (None, "mock: no matching pattern")
    return _get


def _mock_query_prometheus(mapping):
    """Return a mock for query_prometheus that extracts results from the mapping.

    The mapping values are (data_dict, error) tuples in http_get_json format.
    This helper converts them to query_prometheus's (results, error) format.
    """
    def _query(prom_url, promql):
        for pattern, (data, err) in mapping.items():
            if pattern in promql:
                if err:
                    return None, err
                if data and data.get("status") == "success":
                    return data.get("data", {}).get("result", []), None
                return [], None
        return None, "mock: no matching pattern"
    return _query


def _mock_urlopen_ok():
    """Return a mock urlopen context manager that succeeds."""
    mock_resp = MagicMock()
    mock_resp.read.return_value = b"OK"
    mock_resp.__enter__ = lambda s: s
    mock_resp.__exit__ = MagicMock(return_value=False)
    return mock_resp


# ---------------------------------------------------------------------------
# query_prometheus
# ---------------------------------------------------------------------------
class TestQueryPrometheus:
    """Tests via monkeypatch — query_prometheus is an alias to _lib_prometheus.instant_or_error."""

    def test_success(self, monkeypatch):
        fake = lambda prom_url, promql: ([{"metric": {}, "value": [1, "42"]}], None)
        monkeypatch.setattr(fc, "query_prometheus", fake)
        results, err = fc.query_prometheus("http://prom:9090", "up")
        assert err is None
        assert len(results) == 1

    def test_error(self, monkeypatch):
        fake = lambda prom_url, promql: (None, "timeout")
        monkeypatch.setattr(fc, "query_prometheus", fake)
        results, err = fc.query_prometheus("http://prom:9090", "up")
        assert results is None
        assert "timeout" in err

    def test_non_success_status(self, monkeypatch):
        fake = lambda prom_url, promql: (None, "parse error")
        monkeypatch.setattr(fc, "query_prometheus", fake)
        results, err = fc.query_prometheus("http://prom:9090", "bad{")
        assert results is None
        assert "parse error" in err


# ---------------------------------------------------------------------------
# check_edge
# ---------------------------------------------------------------------------
class TestCheckEdge:
    def test_unreachable(self):
        with patch("urllib.request.urlopen", side_effect=OSError("refused")):
            checks = fc.check_edge("http://edge:9090")
        assert len(checks) == 1
        assert checks[0]["status"] == "fail"
        assert checks[0]["check"] == "edge_prometheus_reachable"

    def test_all_pass(self):
        mock_resp = _mock_urlopen_ok()
        mock_federate = MagicMock()
        mock_federate.read.return_value = b"metric1{} 1\nmetric2{} 2\n"
        mock_federate.__enter__ = lambda s: s
        mock_federate.__exit__ = MagicMock(return_value=False)

        def mock_urlopen(req, **kwargs):
            url = req.full_url if hasattr(req, 'full_url') else str(req)
            if "federate" in url:
                return mock_federate
            return mock_resp

        http_mapping = {
            "config": ({"status": "success", "data": {"yaml": "global:\n  external_labels:\n    cluster: edge-1"}}, None),
        }
        prom_mapping = {
            "tenant": (
                {"status": "success", "data": {"result": [
                    {"metric": {"tenant": "db-a"}, "value": [1, "1"]},
                ]}}, None),
        }

        with patch("urllib.request.urlopen", side_effect=mock_urlopen):
            with patch.object(_lib_prometheus, "http_get_json", side_effect=_mock_http_get_json(http_mapping)):
                with patch.object(fc, "query_prometheus", side_effect=_mock_query_prometheus(prom_mapping)):
                    checks = fc.check_edge("http://edge:9090")

        statuses = {c["check"]: c["status"] for c in checks}
        assert statuses["edge_prometheus_reachable"] == "pass"
        assert statuses["edge_external_labels"] == "pass"
        assert statuses["edge_tenant_label"] == "pass"
        assert statuses["edge_federate_endpoint"] == "pass"

    def test_no_external_labels(self):
        mock_resp = _mock_urlopen_ok()

        http_mapping = {
            "config": ({"status": "success", "data": {"yaml": "global:\n  scrape_interval: 15s"}}, None),
        }
        prom_mapping = {
            "tenant": ({"status": "success", "data": {"result": []}}, None),
        }

        with patch("urllib.request.urlopen", return_value=mock_resp):
            with patch.object(_lib_prometheus, "http_get_json", side_effect=_mock_http_get_json(http_mapping)):
                with patch.object(fc, "query_prometheus", side_effect=_mock_query_prometheus(prom_mapping)):
                    checks = fc.check_edge("http://edge:9090")

        ext_check = next(c for c in checks if c["check"] == "edge_external_labels")
        assert ext_check["status"] == "fail"

    def test_external_labels_without_cluster(self):
        mock_resp = _mock_urlopen_ok()

        http_mapping = {
            # `da_cluster` in a scrape job is not the external `cluster` label
            "config": ({"status": "success", "data": {"yaml": (
                "global:\n  external_labels:\n    env: prod\n"
                "scrape_configs:\n  - job_name: tenant-exporters\n    relabel_configs:\n"
                "      - target_label: da_cluster\n        replacement: edge-1\n")}}, None),
        }
        prom_mapping = {
            "tenant": ({"status": "success", "data": {"result": []}}, None),
        }

        with patch("urllib.request.urlopen", return_value=mock_resp):
            with patch.object(_lib_prometheus, "http_get_json", side_effect=_mock_http_get_json(http_mapping)):
                with patch.object(fc, "query_prometheus", side_effect=_mock_query_prometheus(prom_mapping)):
                    checks = fc.check_edge("http://edge:9090")

        ext_check = next(c for c in checks if c["check"] == "edge_external_labels")
        assert ext_check["status"] == "warn"
        # … and it is not the cluster identity either: that is an external label
        identity = next(c for c in checks if c["check"] == "edge_cluster_identity")
        assert identity["status"] == "fail"

    @pytest.mark.parametrize("config, cluster, identity", [
        ("global:\n  scrape_interval: 15s\n  external_labels:\n    cluster: edge-1\n"
         "    da_cluster: edge-1\nscrape_configs: []\n", "pass", "pass"),
        ("global:\n  external_labels:\n    cluster: edge-1\n", "pass", "fail"),
        ("global:\n  external_labels:\n    da_cluster: edge-1\n", "warn", "pass"),
        ("global:\n  external_labels:\n    da_cluster: \"\"\n", "warn", "fail"),
        # a `cluster` / `da_cluster` key somewhere else in the file is not an external label
        ("global:\n  external_labels:\n    env: prod\nscrape_configs:\n  - job_name: es\n"
         "    static_configs:\n      - targets: [\"es:9114\"]\n        labels:\n"
         "          cluster: es-prod\n          da_cluster: edge-1\n", "warn", "fail"),
        ("global:\n  scrape_interval: 15s\n", "fail", "fail"),
    ], ids=["both", "cluster-only", "identity-only", "empty-identity", "elsewhere-in-the-file", "none"])
    def test_external_labels_are_read_from_their_own_mapping(self, config, cluster, identity):
        http_mapping = {"config": ({"status": "success", "data": {"yaml": config}}, None)}
        prom_mapping = {"tenant": ({"status": "success", "data": {"result": []}}, None)}
        with patch("urllib.request.urlopen", return_value=_mock_urlopen_ok()):
            with patch.object(_lib_prometheus, "http_get_json", side_effect=_mock_http_get_json(http_mapping)):
                with patch.object(fc, "query_prometheus", side_effect=_mock_query_prometheus(prom_mapping)):
                    checks = {c["check"]: c["status"] for c in fc.check_edge("http://edge:9090")}
        assert (checks["edge_external_labels"], checks["edge_cluster_identity"]) == (cluster, identity)

    @pytest.mark.parametrize("config, expected", [
        # Prometheus 3 prints UTF-8 label names; the key after one is still read
        ("global:\n  external_labels:\n    cluster.name: a\n    da_cluster: edge-1\n", "pass"),
        # a multi-line value is a block scalar: its lines are not keys …
        ("global:\n  external_labels:\n    aa: |-\n      line1\n      line2\n"
         "    da_cluster: edge-1\n", "pass"),
        # … whatever they look like
        ("global:\n  external_labels:\n    aa: |-\n      note: 1\n      da_cluster: fake\n"
         "    zz: x\n", "fail"),
        ("global:\r\n  external_labels:\r\n    da_cluster: edge-1\r\n", "pass"),
        # blank is not a value (it used to pass)
        ("global:\n  external_labels:\n    da_cluster: '  '\n", "fail"),
    ], ids=["utf8-key", "block-value-before", "crafted-block-value", "crlf", "blank"])
    def test_the_shared_reader_decides_the_identity(self, config, expected):
        http_mapping = {"config": ({"status": "success", "data": {"yaml": config}}, None)}
        prom_mapping = {"tenant": ({"status": "success", "data": {"result": []}}, None)}
        with patch("urllib.request.urlopen", return_value=_mock_urlopen_ok()):
            with patch.object(_lib_prometheus, "http_get_json", side_effect=_mock_http_get_json(http_mapping)):
                with patch.object(fc, "query_prometheus", side_effect=_mock_query_prometheus(prom_mapping)):
                    checks = {c["check"]: c for c in fc.check_edge("http://edge:9090")}
        assert checks["edge_cluster_identity"]["status"] == expected, checks["edge_cluster_identity"]
        assert "caller_error" not in checks["edge_cluster_identity"]

    @pytest.mark.parametrize("config", ["", "scrape_configs: []\n"], ids=["empty", "no-global"])
    def test_a_text_that_is_not_a_config_rendering_was_not_read(self, config):
        """It used to read as "No external_labels configured" (exit 1): now a
        caller error on the config read, and no identity verdict at all."""
        http_mapping = {"config": ({"status": "success", "data": {"yaml": config}}, None)}
        prom_mapping = {"tenant": ({"status": "success", "data": {"result": []}}, None)}
        with patch("urllib.request.urlopen", return_value=_mock_urlopen_ok()):
            with patch.object(_lib_prometheus, "http_get_json", side_effect=_mock_http_get_json(http_mapping)):
                with patch.object(fc, "query_prometheus", side_effect=_mock_query_prometheus(prom_mapping)):
                    checks = {c["check"]: c for c in fc.check_edge("http://edge:9090")}
        c = checks["edge_external_labels"]
        assert (c["status"], c.get("caller_error")) == ("fail", True), c
        assert c["detail"].startswith("Config API failed: no top-level `global:`"), c
        assert "edge_cluster_identity" not in checks

    @pytest.mark.parametrize("config, expected", [
        ("global:\n  external_labels:\n    da_cluster: edge-1\n    tenant: db-a\n", "fail"),
        ("global:\n  external_labels:\n    da_cluster: edge-1\n", "pass"),
        ("global:\n  external_labels:\n    da_cluster: edge-1\n    tenant: ''\n", "pass"),
    ], ids=["set", "absent", "empty-is-no-label"])
    def test_external_labels_may_not_write_tenant(self, config, expected):
        """#4434: an external label is on every alert the edge sends."""
        http_mapping = {"config": ({"status": "success", "data": {"yaml": config}}, None)}
        prom_mapping = {"tenant": ({"status": "success", "data": {"result": []}}, None)}
        with patch("urllib.request.urlopen", return_value=_mock_urlopen_ok()):
            with patch.object(_lib_prometheus, "http_get_json", side_effect=_mock_http_get_json(http_mapping)):
                with patch.object(fc, "query_prometheus", side_effect=_mock_query_prometheus(prom_mapping)):
                    checks = {c["check"]: c for c in fc.check_edge("http://edge:9090")}
        assert checks["edge_external_tenant"]["status"] == expected, checks["edge_external_tenant"]
        assert checks["edge_reserved_series"]["check"] == "edge_reserved_series"

    def test_the_identity_label_is_the_one_the_rules_group_on(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "cci", os.path.join(os.path.dirname(fc.__file__), "..", "lint", "check_cluster_identity.py"))
        assert f'CLUSTER_LABEL = "{fc.CLUSTER_IDENTITY_LABEL}"' in open(spec.origin, encoding="utf-8").read()


# ---------------------------------------------------------------------------
# check_central
# ---------------------------------------------------------------------------
class TestCheckCentral:
    def test_unreachable(self):
        with patch("urllib.request.urlopen", side_effect=OSError("refused")):
            checks = fc.check_central("http://central:9090")
        assert len(checks) == 1
        assert checks[0]["status"] == "fail"

    def test_all_pass(self):
        mock_resp = _mock_urlopen_ok()

        prom_mapping = {
            "cluster": (
                {"status": "success", "data": {"result": [
                    {"metric": {"da_cluster": "edge-1"}, "value": [1, "3"]},
                    {"metric": {"da_cluster": "edge-2"}, "value": [1, "2"]},
                ]}}, None),
            "user_threshold": (
                {"status": "success", "data": {"result": [
                    {"value": [1, "10"]},
                ]}}, None),
            "tenant:": (
                {"status": "success", "data": {"result": [
                    {"value": [1, "5"]},
                ]}}, None),
        }
        http_mapping = {
            "rules": (
                {"status": "success", "data": {"groups": [
                    {"name": "test-alerts", "rules": [
                        {"name": "TestAlert", "alerts": [{"labels": {}}]},
                    ]},
                ]}}, None),
        }

        with patch("urllib.request.urlopen", return_value=mock_resp):
            with patch.object(_lib_prometheus, "http_get_json", side_effect=_mock_http_get_json(http_mapping)):
                with patch.object(fc, "query_prometheus", side_effect=_mock_query_prometheus(prom_mapping)):
                    checks = fc.check_central("http://central:9090")

        statuses = {c["check"]: c["status"] for c in checks}
        assert statuses["central_prometheus_reachable"] == "pass"
        assert statuses["central_edge_metrics"] == "pass"
        detail = next(c["detail"] for c in checks if c["check"] == "central_edge_metrics")
        assert detail == "Metrics from 2 cluster(s): edge-1, edge-2"

    def test_no_cluster_label_fallback(self):
        mock_resp = _mock_urlopen_ok()

        def mock_query(prom_url, promql):
            if "cluster" in promql:
                return [], None
            if "count" in promql and "up" in promql:
                return [{"value": [1, "5"]}], None
            if "user_threshold" in promql:
                return [], None
            if "tenant" in promql:
                return [], None
            return None, "no match"

        http_mapping = {
            "rules": ({"status": "success", "data": {"groups": []}}, None),
        }

        with patch("urllib.request.urlopen", return_value=mock_resp):
            with patch.object(_lib_prometheus, "http_get_json", side_effect=_mock_http_get_json(http_mapping)):
                with patch.object(fc, "query_prometheus", side_effect=mock_query):
                    checks = fc.check_central("http://central:9090")

        edge_check = next(c for c in checks if c["check"] == "central_edge_metrics")
        assert edge_check["status"] == "warn"
        assert "single-cluster" in edge_check["detail"]

    def test_clusters_are_counted_by_the_label_the_rules_read(self):
        """Edges that set `da_cluster` but not `cluster` used to be one passing
        cluster called "local" on a real central."""
        def answer(names):
            rows = [{"metric": {"da_cluster": n} if n else {}, "value": [1, "2"]} for n in names]
            return _central(lambda q: (
                {"status": "success", "data": {"resultType": "vector", "result": rows}}, None)
                if q == 'count by(da_cluster) (up{tenant!=""})' else _vector("2"))["central_edge_metrics"]
        both = answer(["edge-1", "edge-2"])
        assert (both["status"], both["detail"]) == ("pass", "Metrics from 2 cluster(s): edge-1, edge-2")
        # an unlabelled row is not a cluster, but it is said
        mixed = answer(["", "edge-1"])
        assert mixed["status"] == "pass"
        assert mixed["detail"].startswith("Metrics from 1 cluster(s): edge-1; some targets have no da_cluster")
        # and alone it reaches the warning
        assert answer([""])["status"] == "warn"


# ---------------------------------------------------------------------------
# check_e2e
# ---------------------------------------------------------------------------
class TestCheckE2E:
    def test_combines_edge_and_central(self):
        with patch("urllib.request.urlopen", side_effect=OSError("refused")):
            with patch.object(_lib_prometheus, "http_get_json", return_value=(None, "refused")):
                with patch.object(fc, "query_prometheus", return_value=(None, "refused")):
                    checks = fc.check_e2e("http://central:9090", ["http://edge-1:9090"])

        check_names = [c["check"] for c in checks]
        # Should have edge checks with prefixed names
        assert any("edge(" in n for n in check_names)
        # Should have central checks
        assert any("central" in n for n in check_names)

    def test_skips_empty_urls(self):
        with patch("urllib.request.urlopen", side_effect=OSError("refused")):
            with patch.object(_lib_prometheus, "http_get_json", return_value=(None, "refused")):
                with patch.object(fc, "query_prometheus", return_value=(None, "refused")):
                    checks = fc.check_e2e("http://central:9090", ["", "  "])

        # Should only have central checks (empty edge URLs skipped)
        check_names = [c["check"] for c in checks]
        assert not any("edge(" in n for n in check_names)


# ---------------------------------------------------------------------------
# format_output
# ---------------------------------------------------------------------------
class TestFormatOutput:
    def test_text_output(self, capsys):
        checks = [
            {"check": "test_pass", "status": "pass", "detail": "ok"},
            {"check": "test_fail", "status": "fail", "detail": "bad"},
            {"check": "test_warn", "status": "warn", "detail": "maybe"},
        ]
        fc.format_output("edge", checks)
        captured = capsys.readouterr()
        assert "EDGE" in captured.out
        assert "1/3 passed" in captured.out
        assert "✓" in captured.out
        assert "✗" in captured.out
        assert "⚠" in captured.out


# ---------------------------------------------------------------------------
# main (CLI)
# ---------------------------------------------------------------------------
class TestMain:
    def test_edge_json(self, capsys):
        with patch("urllib.request.urlopen", side_effect=OSError("refused")):
            with patch("sys.argv", ["federation_check.py", "edge", "--json"]):
                rc = _exit_code(fc.main)
        # #452/#737: unreachable edge Prometheus = transport caller-error.
        # #3617: no check answered, so no document — stdout empty, stderr
        # names every unanswered check.
        assert rc == EXIT_CALLER_ERROR
        out = capsys.readouterr()
        assert out.out == ""
        assert "ERROR: nothing was answered: edge_prometheus_reachable" in out.err, out.err

    def test_central_json(self, capsys):
        with patch("urllib.request.urlopen", side_effect=OSError("refused")):
            with patch("sys.argv", ["federation_check.py", "central", "--json"]):
                rc = _exit_code(fc.main)
        # #452/#737: unreachable central Prometheus = transport caller-error
        assert rc == EXIT_CALLER_ERROR

    def test_e2e_requires_edge_urls(self, capsys):
        with patch("sys.argv", ["federation_check.py", "e2e"]):
            rc = _exit_code(fc.main)
        assert rc == EXIT_CALLER_ERROR
        assert "edge-urls" in capsys.readouterr().err.lower()

    def test_e2e_with_urls(self, capsys):
        with patch("urllib.request.urlopen", side_effect=OSError("refused")):
            with patch.object(_lib_prometheus, "http_get_json", return_value=(None, "refused")):
                with patch("sys.argv", [
                    "federation_check.py", "e2e",
                    "--edge-urls", "http://e1:9090,http://e2:9090",
                    "--json",
                ]):
                    rc = _exit_code(fc.main)
        # #452/#737: unreachable edges / transport failures = caller-error.
        # #3617: no check answered, so no document — stdout empty, stderr
        # names every unanswered check.
        assert rc == EXIT_CALLER_ERROR
        out = capsys.readouterr()
        assert out.out == ""
        assert "ERROR: nothing was answered: edge(e1)/edge_prometheus_reachable" in out.err, out.err
        assert "e2e_cross_cluster_matching" in out.err, out.err


# ---------------------------------------------------------------------------
# --prometheus env-var fallback (add_prometheus_arg / README §6.1)
# ---------------------------------------------------------------------------
class TestPrometheusEnvFallback:
    """`--prometheus` falls back to $PROMETHEUS_URL (#3528: resolved by the
    tool where it queries, `_lib_io.prometheus_url`; check_edge receives the
    resolved URL).

    federation-check was previously hardcoded to http://localhost:9090, so a
    standalone run (`python3 federation_check.py ...`) ignored $PROMETHEUS_URL
    entirely. The same env-var now works standalone and via da-tools (which
    injects nothing).
    """

    def _run_main_capture_url(self, monkeypatch, argv):
        captured = {}

        def fake_check_edge(prom_url):
            captured["url"] = prom_url
            return [{"check": "x", "status": "pass", "detail": ""}]

        monkeypatch.setattr(fc, "check_edge", fake_check_edge)
        monkeypatch.setattr(sys, "argv", argv)
        _exit_code(fc.main)
        return captured["url"]

    def test_uses_env_when_flag_absent(self, monkeypatch):
        """--prometheus omitted + $PROMETHEUS_URL set → uses the env value."""
        monkeypatch.setenv("PROMETHEUS_URL", "http://test:1234")
        url = self._run_main_capture_url(
            monkeypatch, ["federation_check.py", "edge"])
        assert url == "http://test:1234"

    def test_falls_back_to_localhost_when_env_unset(self, monkeypatch):
        """--prometheus omitted + env unset → byte-identical old default."""
        monkeypatch.delenv("PROMETHEUS_URL", raising=False)
        url = self._run_main_capture_url(
            monkeypatch, ["federation_check.py", "edge"])
        assert url == "http://localhost:9090"

    def test_explicit_flag_overrides_env(self, monkeypatch):
        """Explicit --prometheus always wins over $PROMETHEUS_URL."""
        monkeypatch.setenv("PROMETHEUS_URL", "http://test:1234")
        url = self._run_main_capture_url(
            monkeypatch,
            ["federation_check.py", "edge", "--prometheus", "http://cli:9099"])
        assert url == "http://cli:9099"


# ---------------------------------------------------------------------------
# #3133: answers are read by the lib — only HTTP is faked, so the shape check
# and the count reading run for real; a query not answered is a failed check.
# ---------------------------------------------------------------------------
def _vector(*samples):
    return ({"status": "success", "data": {"resultType": "vector", "result": [
        {"metric": {"da_cluster": f"c{i}"}, "value": [1, v]} for i, v in enumerate(samples)]}},
        None)


def _central(answer_for):
    """check_central with every query answered by ``answer_for(promql)``."""
    import contextlib
    import urllib.parse as up
    import _lib_prometheus

    def _get(url, **_kw):
        if "/api/v1/rules" in url:
            return {"status": "success", "data": {"groups": []}}, None
        return answer_for(up.parse_qs(up.urlsplit(url).query).get("query", [""])[0])
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch("urllib.request.urlopen", return_value=_mock_urlopen_ok()))
        stack.enter_context(patch.object(_lib_prometheus, "http_get_json", side_effect=_get))
        stack.enter_context(patch.object(_lib_prometheus, "http_get_json", side_effect=_get))
        return {c["check"]: c for c in fc.check_central("http://prom:9090")}


class TestQueryNotAnsweredIsACheck:
    def test_the_fallback_query_error_is_a_caller_error(self):
        """No cluster label, then the fallback errors: it used to be dropped
        and read as "No tenant-labeled metrics found" — a finding, rc 1."""
        c = _central(lambda q: (None, "HTTP 503") if q == 'count(up{tenant!=""})'
                     else _vector())["central_edge_metrics"]
        assert (c["status"], c.get("caller_error")) == ("fail", True)
        assert c["detail"] == "Query failed: HTTP 503"

    def test_the_recording_rules_query_error_is_a_check(self):
        """It used to append nothing."""
        c = _central(lambda q: (None, "HTTP 503") if "tenant:.*" in q
                     else _vector("1"))["central_recording_rules"]
        assert (c["status"], c.get("caller_error")) == ("fail", True)

    @pytest.mark.parametrize("value", ["NaN", "+Inf"])
    def test_a_count_that_is_not_finite_is_a_caller_error(self, value):
        """It used to crash on int(float('nan'))."""
        c = _central(lambda q: _vector(value) if q == fc.THRESHOLD_ROWS_QUERY
                     else _vector("1"))["central_threshold_exporter"]
        assert (c["status"], c.get("caller_error")) == ("fail", True)

    def test_a_malformed_answer_is_a_caller_error(self):
        bad = ({"status": "success", "data": {"resultType": "matrix", "result": []}}, None)
        c = _central(lambda q: bad if q == fc.THRESHOLD_ROWS_QUERY
                     else _vector("1"))["central_threshold_exporter"]
        assert (c["status"], c.get("caller_error")) == ("fail", True)
        assert "resultType is 'matrix'" in c["detail"]

    def test_the_cross_cluster_query_error_is_a_check(self):
        """e2e: it used to append nothing."""
        with patch.object(fc, "check_edge", return_value=[]), \
                patch.object(fc, "check_central", return_value=[]), \
                patch.object(fc, "query_prometheus", return_value=(None, "HTTP 503")):
            checks = fc.check_e2e("http://prom:9090", ["http://edge:9090"])
        assert checks == [{"check": "e2e_cross_cluster_matching", "status": "fail",
                           "caller_error": True, "detail": "Query failed: HTTP 503"}]

    def test_the_fallback_error_ends_the_run_at_rc2(self, monkeypatch):
        """Was rc 1 (#3133)."""
        monkeypatch.setattr(sys, "argv", ["federation_check", "central", "--json"])
        with patch.object(fc, "check_central", return_value=list(_central(
                lambda q: (None, "HTTP 503") if q == 'count(up{tenant!=""})'
                else _vector()).values())):
            rc = _exit_code(fc.main)
        assert rc == EXIT_CALLER_ERROR


@pytest.mark.parametrize("query,check", [
    (fc.THRESHOLD_ROWS_QUERY, "central_threshold_exporter"),
    ('count(count by(__name__) ({__name__=~"tenant:.*"}))', "central_recording_rules"),
    ('count(up{tenant!=""})', "central_edge_metrics"),
], ids=["threshold-exporter", "recording-rules", "fallback"])
@pytest.mark.parametrize("value", ["NaN", "+Inf"])
def test_every_count_refuses_a_non_finite_count(query, check, value):
    """#3133: each count position is a named caller_error, not a crash. The
    fallback is asked only when the cluster query answered empty."""
    def answer(q):
        if q == query:
            return _vector(value)
        if q == 'count by(da_cluster) (up{tenant!=""})':
            return _vector()
        return _vector("1")
    c = _central(answer)[check]
    assert (c["status"], c.get("caller_error")) == ("fail", True)


@pytest.mark.parametrize("value", ["NaN", "+Inf"])
def test_the_cross_cluster_count_refuses_a_non_finite_count(value):
    with patch.object(fc, "check_edge", return_value=[]), \
            patch.object(fc, "check_central", return_value=[]), \
            patch.object(fc, "query_prometheus",
                         return_value=([{"metric": {}, "value": [1, value]}], None)):
        checks = fc.check_e2e("http://prom:9090", ["http://edge:9090"])
    assert (checks[0]["status"], checks[0].get("caller_error")) == ("fail", True)


# ---------------------------------------------------------------------------
# #3133 batch 4: status/config and the alert rules are read by the lib
# ---------------------------------------------------------------------------
class TestBatch4AnswersReadByTheLib:
    @staticmethod
    def _checks(fn, http_mapping, federate=b"m{} 1\n"):
        ok = _mock_urlopen_ok()
        fed = _mock_urlopen_ok()
        fed.read.return_value = federate

        def urlopen(req, **_kw):
            return fed if "federate" in getattr(req, "full_url", str(req)) else ok
        with patch("urllib.request.urlopen", side_effect=urlopen):
            with patch.object(_lib_prometheus, "http_get_json",
                              side_effect=_mock_http_get_json(http_mapping)):
                with patch.object(fc, "query_prometheus", side_effect=_mock_query_prometheus({})):
                    return {c["check"]: c for c in fn("http://p:9090")}

    @pytest.mark.parametrize("answer", [
        {"status": "error", "error": "bad_data"},
        {"status": "success", "data": None},
        {"status": "success", "data": {"yaml": 5}},
        [],
    ], ids=["status-error", "data-null", "yaml-int", "list-body"])
    def test_status_config_not_read_is_a_caller_error(self, answer):
        """An error status used to read as "no external_labels" (exit 1); the
        malformed answers crashed (internal error)."""
        by = self._checks(fc.check_edge, {"status/config": (answer, None)})
        c = by["edge_external_labels"]
        assert (c["status"], c.get("caller_error")) == ("fail", True), c
        assert "malformed Prometheus response" in c["detail"] or "bad_data" in c["detail"], c

    @pytest.mark.parametrize("answer", [
        {"status": "error", "error": "bad_data"},
        {"status": "success", "data": {}},
        {"status": "success", "data": {"groups": ["x"]}},
        [],
    ], ids=["status-error", "no-groups", "group-not-object", "list-body"])
    def test_alert_rules_not_read_are_a_caller_error(self, answer):
        """An error status or no groups used to read as "0 alert rules"
        (warn, exit 0); the malformed answers crashed."""
        by = self._checks(fc.check_central, {"rules": (answer, None)})
        c = by["central_alert_rules"]
        assert (c["status"], c.get("caller_error")) == ("fail", True), c
        assert "malformed Prometheus response" in c["detail"] or "bad_data" in c["detail"], c

    def test_alert_rules_are_asked_for_by_type(self):
        seen = []

        def get(url, **_kw):
            seen.append(url)
            return {"status": "success", "data": {"groups": []}}, None
        with patch("urllib.request.urlopen", return_value=_mock_urlopen_ok()):
            with patch.object(_lib_prometheus, "http_get_json", side_effect=get):
                with patch.object(fc, "query_prometheus", side_effect=_mock_query_prometheus({})):
                    fc.check_central("http://p:9090")
        assert "http://p:9090/api/v1/rules?type=alert" in seen

    def test_federate_probe_failure_stays_a_warn(self):
        """A probe: not reaching /federate is the finding (warn), not a
        caller error — unchanged by batch 4."""
        ok = _mock_urlopen_ok()

        def urlopen(req, **_kw):
            if "federate" in getattr(req, "full_url", str(req)):
                raise OSError("refused")
            return ok
        good = {"status/config": ({"status": "success", "data": {"yaml": "external_labels: {cluster: c}"}}, None)}
        with patch("urllib.request.urlopen", side_effect=urlopen):
            with patch.object(_lib_prometheus, "http_get_json", side_effect=_mock_http_get_json(good)):
                with patch.object(fc, "query_prometheus", side_effect=_mock_query_prometheus({})):
                    by = {c["check"]: c for c in fc.check_edge("http://p:9090")}
        c = by["edge_federate_endpoint"]
        assert c["status"] == "warn" and "caller_error" not in c, c


# ---------------------------------------------------------------------------
# #5089: the central series the edge's recording rules read (§8.4)
# ---------------------------------------------------------------------------
class TestEdgeCentralInputs:
    SCOPED = "sum by(namespace) (kube_pod_info and on(namespace) tenant:namespace_declared:info)"
    SCOPE = "max by(tenant) (last_over_time(tenant_metadata_info[5m]))"
    PARTITION = 'max by(tenant) (da_partition_owner{tablespace!=""})'

    @staticmethod
    def _run(exprs, rows, rules=None, expected=None, health="ok"):
        """*rows*: {(url, metric): [tenant, ...] | "error text"}."""
        def query(url, q):
            for (u, metric), answer in rows.items():
                if u == url and q == f'group by(tenant) ({metric}{{tenant!=""}})':
                    if isinstance(answer, str):
                        return None, answer
                    return [{"metric": {"tenant": t}, "value": [1, "1"]} for t in answer], None
            raise AssertionError(f"unexpected query {q} at {url}")
        groups = [{"name": "g", "rules": [{"type": "recording", "name": f"r{i}", "query": e,
                                           "health": health} for i, e in enumerate(exprs)]}]
        with patch.object(fc, "query_prometheus", side_effect=query), \
                patch.object(fc, "prometheus_rules", side_effect=rules, return_value=groups) as asked:
            checks = fc.check_edge_central_inputs("central", "edge", expected)
        assert asked.call_args.kwargs["rule_type"] == "record"  # the recordings, not the alerts
        return checks

    def test_an_edge_that_evaluates_nothing_needs_nothing(self):
        for exprs in ([], [self.SCOPED], ["sum by(tenant) (mysql_up)"]):
            [c] = self._run(exprs, {})
            assert (c["check"], c["status"]) == ("edge_central_inputs", "pass")

    def test_a_tenant_the_edge_lacks_is_named(self):
        [c] = self._run([self.SCOPE, self.SCOPED], {
            ("central", "tenant_metadata_info"): ["db-a", "db-b"],
            ("edge", "tenant_metadata_info"): ["db-a"]})
        assert (c["check"], c["status"]) == ("edge_central_inputs/tenant_metadata_info", "fail")
        assert "caller_error" not in c
        assert "db-b" in c["detail"] and "db-a" not in c["detail"]

    def test_an_edge_with_no_row_at_all_fails(self):
        [c] = self._run([self.SCOPE], {
            ("central", "tenant_metadata_info"): ["db-a"], ("edge", "tenant_metadata_info"): []})
        assert c["status"] == "fail"

    def test_each_series_the_rules_read_is_judged(self):
        checks = self._run([self.SCOPE, self.PARTITION], {
            ("central", "tenant_metadata_info"): ["db-a"], ("edge", "tenant_metadata_info"): ["db-a"],
            ("central", "da_partition_owner"): ["db-a"], ("edge", "da_partition_owner"): []})
        assert {c["check"]: c["status"] for c in checks} == {
            "edge_central_inputs/tenant_metadata_info": "pass",
            "edge_central_inputs/da_partition_owner": "fail"}

    @pytest.mark.parametrize("metric, status", [
        ("tenant_metadata_info", "fail"), ("da_tenant_namespace", "warn")])
    def test_a_series_the_exporter_always_serves_is_missed_on_central(self, metric, status):
        """An older threshold-exporter serves no da_tenant_namespace: a warning."""
        [c] = self._run([f"max by(tenant) ({metric})"], {("central", metric): [], ("edge", metric): []})
        assert c["status"] == status and f"central has no {metric}" in c["detail"]

    def test_a_series_nobody_declares_passes(self):
        [c] = self._run([self.PARTITION], {
            ("central", "da_partition_owner"): [], ("edge", "da_partition_owner"): []})
        assert c["status"] == "pass"

    def test_a_tenant_central_no_longer_has_is_a_warn(self):
        [c] = self._run([self.SCOPE], {
            ("central", "tenant_metadata_info"): ["db-a"],
            ("edge", "tenant_metadata_info"): ["db-a", "db-old"]})
        assert c["status"] == "warn" and "db-old" in c["detail"]

    @pytest.mark.parametrize("side", ["central", "edge"])
    def test_a_query_not_answered_is_a_caller_error(self, side):
        rows = {("central", "tenant_metadata_info"): ["db-a"], ("edge", "tenant_metadata_info"): ["db-a"]}
        rows[(side, "tenant_metadata_info")] = "HTTP 503"
        [c] = self._run([self.SCOPE], rows)
        assert (c["status"], c.get("caller_error")) == ("fail", True)
        assert side in c["detail"]

    def test_rules_not_read_are_a_caller_error(self):
        [c] = self._run([], {}, rules=_lib_prometheus.QueryError("HTTP 503"))
        assert (c["status"], c.get("caller_error")) == ("fail", True)

    def test_an_edge_without_recording_rules_says_so(self):
        [none] = self._run([], {})
        [other] = self._run(["sum by(tenant) (mysql_up)"], {})
        assert "loaded no recording rule" in none["detail"] and "--edge-rules" in none["detail"]
        assert "loaded no recording rule" not in other["detail"]

    @pytest.mark.parametrize("metric, expr, status", [
        ("tenant_metadata_info", SCOPE, "fail"),
        ("user_threshold", 'max by(tenant) (user_threshold{component="custom"})', "warn"),
    ])
    def test_a_series_central_lost_is_not_the_same_zero_tenants(self, metric, expr, status):
        [c] = self._run([expr], {("central", metric): [], ("edge", metric): []})
        assert c["status"] == status and "central has no" in c["detail"], c

    def test_a_rule_the_parser_refuses_is_named_and_the_rest_judged(self):
        checks = self._run(["limitk(3, up)", self.SCOPE], {
            ("central", "tenant_metadata_info"): ["db-a"], ("edge", "tenant_metadata_info"): []})
        by = {c["check"]: c for c in checks}
        assert by["edge_central_inputs/unread_rules"]["status"] == "warn"
        assert "r0" in by["edge_central_inputs/unread_rules"]["detail"]
        assert by["edge_central_inputs/tenant_metadata_info"]["status"] == "fail"

    @pytest.mark.parametrize("expr", [
        'max by(tenant) ({__name__=~"tenant_metadata_info|user_threshold"})',
        'count by(__name__) ({__name__=~".+"})'])
    def test_a_series_selected_by_a_name_pattern_is_not_read_as_none_needed(self, expr):
        by = {c["check"]: c for c in self._run([expr], {})}
        assert by["edge_central_inputs/unread_rules"]["status"] == "warn"
        assert "r0" in by["edge_central_inputs/unread_rules"]["detail"]

    def test_a_name_pattern_that_selects_no_central_series_is_judged(self):
        [c] = self._run(['sum by(tenant) ({__name__=~"mysql_.+"})'], {})
        assert (c["check"], c["status"]) == ("edge_central_inputs", "pass")

    def test_edge_rules_not_loaded_are_named(self):
        rows = {("central", "tenant_metadata_info"): ["db-a"], ("edge", "tenant_metadata_info"): ["db-a"]}

        def loaded(exprs, expected, **kw):
            return next(c for c in self._run(exprs, rows, expected=expected, **kw)
                        if c["check"] == "edge_rules_loaded")
        assert loaded([self.SCOPE], {"r0"})["status"] == "pass"
        missing = loaded([self.SCOPE], {"r0", "tenant:x:y"})
        assert missing["status"] == "fail" and "tenant:x:y" in missing["detail"]
        assert loaded([], {"r0"})["status"] == "fail"
        err = loaded([self.SCOPE], {"r0"}, health="err")
        assert err["status"] == "fail" and "r0" in err["detail"]
        assert loaded([self.SCOPE], {"r0"}, health="unknown")["status"] == "warn"

    def test_an_absence_verdict_left_on_the_edge_is_named(self):
        old = "custom:absence__hb__absent__w10m__for1m:critical:core"
        c = fc._judge_edge_rules_loaded([{"name": n, "health": "ok"} for n in ("r0", old)], {"r0"})
        assert c["status"] == "fail" and old in c["detail"]
        c = fc._judge_edge_rules_loaded([{"name": old, "health": "ok"}], {old})
        assert c["status"] == "fail", "a directory split from the older pack excuses nothing"

    def test_edge_rules_of_an_older_pack_are_refused(self, tmp_path, capsys):
        (tmp_path / "rule-pack-custom-alerts.yaml").write_text(
            "groups:\n- name: x\n  rules:\n"
            "  - {record: 'custom:absence__hb__absent__w10m__for1m:critical:core', expr: x}\n",
            encoding="utf-8")
        with patch("sys.argv", ["federation_check.py", "e2e", "--edge-urls", "http://e:9090",
                                "--edge-rules", str(tmp_path)]), pytest.raises(SystemExit) as exc:
            fc.main()
        assert exc.value.code == 2 and "recompile" in capsys.readouterr().err

    def test_edge_rules_without_a_recording_rule_is_refused(self, tmp_path, capsys):
        (tmp_path / "rule-pack-x.yaml").write_text("groups: []\n", encoding="utf-8")
        with patch("sys.argv", ["federation_check.py", "e2e", "--edge-urls", "http://e:9090",
                                "--edge-rules", str(tmp_path)]), pytest.raises(SystemExit) as exc:
            fc.main()
        assert exc.value.code == 2 and "no recording rule" in capsys.readouterr().err

    def test_edge_rules_reads_the_split_directory(self, tmp_path):
        (tmp_path / "rule-pack-x.yaml").write_text(
            "groups:\n- name: x-normalization\n  rules:\n  - {record: 'tenant:x:sum', expr: x}\n",
            encoding="utf-8")
        for argv, want in ((["e2e", "--edge-urls", "http://e:9090"], {"tenant:x:sum"}),):
            with patch("sys.argv", ["federation_check.py", *argv, "--edge-rules", str(tmp_path)]), \
                    patch.object(fc, "check_e2e", return_value=[
                        {"check": "c", "status": "pass", "detail": ""}]) as e2e, \
                    pytest.raises(SystemExit) as exc:
                fc.main()
            assert (exc.value.code, e2e.call_args.args[2]) == (0, want)

    def test_edge_rules_is_refused_outside_e2e(self, tmp_path):
        with patch("sys.argv", ["federation_check.py", "edge", "--edge-rules", str(tmp_path)]), \
                pytest.raises(SystemExit) as exc:
            fc.main()
        assert exc.value.code == 2

    def test_e2e_asks_a_reachable_edge_only(self):
        def edge(status):
            return [{"check": "edge_prometheus_reachable", "status": status, "detail": ""}]
        for status, asked in (("pass", 1), ("fail", 0)):
            with patch.object(fc, "check_edge", return_value=edge(status)), \
                    patch.object(fc, "check_central", return_value=[]), \
                    patch.object(fc, "query_prometheus", return_value=([], None)), \
                    patch.object(fc, "check_edge_central_inputs", return_value=[]) as inputs:
                fc.check_e2e("http://central:9090", ["http://edge:9090"])
            assert inputs.call_count == asked
            if asked:
                assert inputs.call_args.args == ("http://central:9090", "http://edge:9090", None)
