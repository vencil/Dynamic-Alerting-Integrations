"""Tests for federation_check.py — Multi-cluster federation integration verification."""
from __future__ import annotations

import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

_TOOLS_DIR = os.path.join(os.path.dirname(__file__), '..', '..', 'scripts', 'tools', 'ops')
sys.path.insert(0, _TOOLS_DIR)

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
                    {"metric": {"cluster": "edge-1"}, "value": [1, "3"]},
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
        {"metric": {"cluster": f"c{i}"}, "value": [1, v]} for i, v in enumerate(samples)]}},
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
        return _vector() if q == 'count by(cluster) (up{tenant!=""})' else _vector("1")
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
